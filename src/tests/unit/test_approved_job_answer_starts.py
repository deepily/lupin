"""
The answer door starts an approved-job card's job, tested at the hook and end to end.

The hook tests drive `start_after_answer` with an injected start. The end-to-end tests drive the
assembled application. The real ask door writes the card. The real answer door stores the answer
and fires the hook. The hook's thread then runs the real start function. The fakes are the
notification table, the spent-card database (a SQLite file) and the job queue, stubbed at
flow.submit. The periodic pass is not running: TestClient is used without its lifespan, so only the
answer door can start a card here.
"""

import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from cosa.rest import approved_jobs as aj
from cosa.rest import job_persistence
from cosa.rest import podcast_proxy as pp
from cosa.rest import user_service
from cosa.rest.job_state import FOLLOW_BUSY_REFUSAL, JobState
from cosa.rest.queue_util import emit_job_state_transition
from cosa.rest.middleware.api_key_auth import authenticated_account_email, require_api_key_or_jwt
from cosa.rest.postgres_models import Notification, PodcastProxySpentCard
from cosa.rest.routers import approved_jobs as door
from cosa.rest.routers import docs_files
from cosa.rest.routers import notifications as answer_door
from cosa.rest.routers._scope_registry import ScopeConfig
from tests.helpers.fake_database import fake_no_forecast_row
from tests.unit.test_demo_jobs_survive_a_restart import job_table  # noqa: F401  (a fixture)
from tests.unit.test_follow_lane import USER, FollowerJob, follow, rq  # noqa: F401  (rq is a fixture)

NOW        = datetime.now( timezone.utc ).replace( microsecond=0 )
RECIPIENT  = uuid.UUID( "cccccccc-cccc-4ccc-8ccc-cccccccccccc" )
EMAIL      = "person@example.com"
SESSION_ID = "b9537836"
ACTOR      = f"sam {SESSION_ID}"
PERSONA    = { "name": "Sam", "icon": "x", "voice_id": "v1" }
PERSON     = { "id": str( RECIPIENT ), "email": EMAIL, "roles": [ "user" ], "is_active": True }


# ---- the hook (AC 2-2) ----

def test_a_card_of_another_kind_never_calls_the_start():
    calls = [ ]
    for kind in ( None, "podcast_proxy_start", "something_else" ):
        assert aj.start_after_answer( "card-1", kind, start=calls.append ) == { "queued": False, "reason": "not_approved_job" }
    assert calls == [ ]


def test_an_approved_card_calls_the_start_once_on_its_own_thread():
    seen, done = [ ], threading.Event()
    def start( card_id ):
        seen.append( ( card_id, threading.current_thread() is not threading.main_thread() ) )
        done.set()
        return { "started": True, "code": None, "job_id": "pg-1" }
    assert aj.start_after_answer( "card-1", aj.APPROVED_CARD_KIND, start=start ) == { "queued": True, "reason": "queued" }
    assert done.wait( 5 )
    assert seen == [ ( "card-1", True ) ]


def test_the_hook_returns_before_a_slow_start_finishes():
    release, finished = threading.Event(), threading.Event()
    def slow( card_id ):
        release.wait( 5 )
        finished.set()
        return { "started": True, "code": None, "job_id": "pg-1" }
    assert aj.start_after_answer( "card-1", aj.APPROVED_CARD_KIND, start=slow )[ "queued" ] is True
    assert not finished.is_set()
    release.set()
    assert finished.wait( 5 )


def test_a_start_that_raises_prints_one_line_naming_the_card( capsys ):
    def broken( card_id ): raise RuntimeError( "the database is down" )
    thread_done = threading.Event()
    original    = aj._start_and_report
    def watched( card_id, start ):
        original( card_id, start )
        thread_done.set()
    aj._start_and_report = watched
    try:
        aj.start_after_answer( "card-77", aj.APPROVED_CARD_KIND, start=broken )
        assert thread_done.wait( 5 )
    finally:
        aj._start_and_report = original
    lines = [ line for line in capsys.readouterr().out.splitlines() if "card-77" in line ]
    assert len( lines ) == 1 and "the database is down" in lines[ 0 ]


def test_the_default_start_is_the_start_function( monkeypatch ):
    done = threading.Event()
    monkeypatch.setattr( aj, "start_approved_card", lambda card_id: done.set() or { "started": False, "code": "spent", "job_id": None } )
    aj.start_after_answer( "card-1", aj.APPROVED_CARD_KIND )
    assert done.wait( 5 )


# ---- the assembled app ----

class Cards:
    """
    The notification table.

    The ask door creates a row, the answer door updates it, and the card door and the start read it.
    """
    def __init__( self ): self.rows = { }
    def __call__( self, session ): return self
    def find_live_podcast_card( self, kind, scope_path, sha256, now, job_kind ): return None
    def create_notification( self, **fields ):
        card = Notification( id=uuid.uuid4(), created_at=NOW, state="created", **fields )
        self.rows[ card.id ] = card
        return card
    def update_state( self, card_id, state ): self.rows[ card_id ].state = state
    def get_by_id( self, card_id ): return self.rows.get( uuid.UUID( str( card_id ) ) )
    def update_response( self, card_id, response_value, expected_state=None ):
        card = self.get_by_id( card_id )
        card.state, card.responded_at, card.response_value = "responded", NOW + timedelta( seconds=5 ), response_value
        return card


class Flow:
    """The v2 submit path, recorded and never run."""
    def __init__( self ): self.calls = [ ]
    def submit( self, **kwargs ):
        self.calls.append( kwargs )
        return { "status": "waiting", "job_id": f"pg-{len( self.calls ):08d}", "queue_position": 1 }


class Queue:
    def push_notification( self, **fields ): pass


class Ws:
    def is_user_connected( self, user_id ): return True
    def emit_to_user_or_listener_sync( self, **kwargs ): pass


@pytest.fixture
def world( monkeypatch, tmp_path ):
    yield from _world( monkeypatch, tmp_path )


def _world( monkeypatch, tmp_path ):
    from lupin_app.main import app
    # NOW is read when the file is imported, but a card's expiry comes from the live clock. A run that
    # reaches this file more than max_age (900 s) after collection would read every card as too old.
    monkeypatch.setattr( sys.modules[ __name__ ], "NOW", datetime.now( timezone.utc ).replace( microsecond=0 ) )
    for _ in fake_no_forecast_row( monkeypatch ):
        root = tmp_path / "repo"
        ( root / "io" / "tmp" ).mkdir( parents=True )
        ( root / "io" / "tmp" / "summary.md" ).write_text( "# A summary\n\nSome words, enough to hear.\n" )
        cfg    = ScopeConfig( name="demo", root=str( root ), allowed_prefixes=( "io/", ) )
        engine = create_engine( f"sqlite:///{tmp_path / 'spent.db'}", connect_args={ "timeout": 10, "check_same_thread": False } )
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE podcast_proxy_spent_cards ( card_id CHAR(32) PRIMARY KEY, spent_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "started_by VARCHAR(255) NOT NULL, scope_path TEXT NOT NULL, sha256 VARCHAR(64) NOT NULL, job_id VARCHAR(64) )" )
        sessions = sessionmaker( engine )
        @contextmanager
        def fake_db():
            session = sessions()
            try:
                yield session
                session.commit()
            except BaseException:
                session.rollback()
                raise
            finally:
                session.close()
        cards, flow, finished = Cards(), Flow(), [ ]
        monkeypatch.setattr( docs_files, "_get_scope_registry", lambda: { "demo": cfg } )
        for module in ( door, answer_door, aj ):
            monkeypatch.setattr( module, "NotificationRepository", cards )
            monkeypatch.setattr( module, "get_db", fake_db )
        import lupin_app.main as main_module
        def setting( key, default=None, return_type=None ): return True if key == "notification capture fields enabled" else default
        monkeypatch.setattr( main_module, "config_mgr", SimpleNamespace( get=setting, get_required=lambda key, **kw: "America/New_York" ) )
        monkeypatch.setattr( answer_door, "get_local_timestamp", lambda: NOW.isoformat() )
        monkeypatch.setattr( door, "get_voice_persona", lambda sid: PERSONA )
        monkeypatch.setattr( door, "find_session_by_id", lambda sid, check_pid=True: { "sender_id": f"claude.code@lupin.deepily.ai#{sid}" } )
        monkeypatch.setattr( user_service, "get_user_by_email", lambda email: dict( PERSON ) if email == EMAIL else None )
        monkeypatch.setattr( user_service, "get_user_by_id", lambda user_id: dict( PERSON ) if user_id == str( RECIPIENT ) else None )
        monkeypatch.setattr( aj, "get_job_by_id_hash", lambda job_id: None )     # no job record: a queued job reads started
        monkeypatch.setattr( pp, "max_age_seconds", lambda config_mgr=None: 900 )
        monkeypatch.setattr( pp, "dry_run_enabled", lambda config_mgr=None: False )
        monkeypatch.setattr( aj, "copy_directory", lambda: str( tmp_path / "copies" ) )
        import cosa.rest.routers.v2_ask as v2_ask
        monkeypatch.setattr( v2_ask, "get_ask_flow", lambda: flow )
        original = aj._start_and_report
        def watched( card_id, start ):
            original( card_id, start )
            finished.append( card_id )
        monkeypatch.setattr( aj, "_start_and_report", watched )
        app.dependency_overrides[ require_api_key_or_jwt ]                = lambda: str( RECIPIENT )
        app.dependency_overrides[ door.get_notification_queue ]           = lambda: Queue()
        app.dependency_overrides[ door.get_websocket_manager ]            = lambda: Ws()
        app.dependency_overrides[ answer_door.get_websocket_manager ]     = lambda: Ws()
        try:
            yield SimpleNamespace( client=TestClient( app ), app=app, cards=cards, flow=flow, sessions=sessions, finished=finished )
        finally:
            app.dependency_overrides.clear()


def _ask( world ):
    answer = world.client.post( "/api/approved-jobs/ask", json={ "kind": "podcast", "path": "demo/io/tmp/summary.md", "recipient": EMAIL, "actor": ACTOR } )
    assert answer.status_code == 200, answer.text
    return answer.json()[ "card_id" ]


def _answer( world, card_id, value="yes", login=True, input_route=None ):
    """Answer the card through the real answer door, on the recipient's login or on an API key."""
    world.app.dependency_overrides[ authenticated_account_email ] = ( lambda: EMAIL ) if login else ( lambda: None )
    body    = { "notification_id": card_id, "response_value": value }
    if input_route: body[ "input_route" ] = input_route
    headers = { } if login else { "X-API-Key": "key-123" }
    answer  = world.client.post( "/api/notify/response", json=body, headers=headers )
    assert answer.status_code == 200, answer.text
    deadline = time.monotonic() + 5
    while card_id not in world.finished and time.monotonic() < deadline: time.sleep( 0.01 )
    assert card_id in world.finished, "the hook's start never finished"
    return answer


def _spent( world ):
    with world.sessions() as session: return session.query( PodcastProxySpentCard ).all()


def _status( world, card_id ):
    answer = world.client.get( f"/api/approved-jobs/card/{card_id}" )
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_a_login_yes_starts_one_job_as_that_account_and_the_card_reads_started( world ):
    card_id = _ask( world )
    _answer( world, card_id )
    [ call ] = world.flow.calls
    assert call[ "user_id" ] == str( RECIPIENT ) and call[ "user_email" ] == EMAIL
    [ row ] = _spent( world )
    assert row.started_by == f"answer:{RECIPIENT}"
    status = _status( world, card_id )
    assert ( status[ "state" ], status[ "code" ], status[ "job_id" ] ) == ( "started", None, call and "pg-00000001" )


def test_a_voice_yes_on_the_same_login_also_starts_one_job( world ):
    card_id = _ask( world )
    _answer( world, card_id, input_route="voice" )
    assert len( world.flow.calls ) == 1
    assert _status( world, card_id )[ "state" ] == "started"


def _post( world, card_id, value, login ):
    """Post an answer through the real answer door and return the response, whatever its status."""
    world.app.dependency_overrides[ authenticated_account_email ] = ( lambda: EMAIL ) if login else ( lambda: None )
    headers = { } if login else { "X-API-Key": "key-123" }
    return world.client.post( "/api/notify/response", json={ "notification_id": card_id, "response_value": value }, headers=headers )


@pytest.mark.parametrize( "value", [ "yes", "Yes [comment: go ahead]", { "value": "yes" } ] )
def test_a_yes_on_an_api_key_is_refused_at_the_answer_door_and_stores_nothing( world, value ):
    card_id = _ask( world )
    before  = world.cards.get_by_id( card_id ).state
    answer  = _post( world, card_id, value, login=False )
    assert answer.status_code == 403
    assert answer.json()[ "detail" ][ "code" ] == "api_key_yes_refused"
    card = world.cards.get_by_id( card_id )
    assert ( card.state, card.response_value, card.responded_at ) == ( before, None, None )
    assert world.flow.calls == [ ] and _spent( world ) == [ ] and world.finished == [ ]
    assert ( _status( world, card_id )[ "state" ], _status( world, card_id )[ "code" ] ) == ( "waiting", None )


def test_a_login_no_after_a_refused_api_key_yes_is_stored_and_stops_the_job( world ):
    card_id = _ask( world )
    assert _post( world, card_id, "yes", login=False ).status_code == 403
    _answer( world, card_id, value="no" )
    assert world.cards.get_by_id( card_id ).response_value[ "answered_by" ][ "method" ] != "api_key"
    expiry = world.cards.get_by_id( card_id ).expires_at
    outcome = aj.start_approved_card( card_id, now=expiry + timedelta( seconds=1 ) )
    assert outcome[ "started" ] is False and world.flow.calls == [ ] and _spent( world ) == [ ]
    assert _status( world, card_id )[ "state" ] == "declined"


def test_a_refused_api_key_yes_then_silence_starts_at_the_timeout( world ):
    card_id = _ask( world )
    assert _post( world, card_id, "yes", login=False ).status_code == 403
    expiry  = world.cards.get_by_id( card_id ).expires_at
    assert aj.start_approved_card( card_id, now=expiry - timedelta( seconds=1 ) )[ "started" ] is False
    outcome = aj.start_approved_card( card_id, now=expiry + timedelta( seconds=1 ) )
    assert outcome[ "started" ] is True
    [ call ] = world.flow.calls
    assert call[ "user_id" ] == str( RECIPIENT ) and call[ "user_email" ] == EMAIL
    [ row ] = _spent( world )
    assert row.started_by == f"timeout:{RECIPIENT}"


def test_a_no_on_an_api_key_is_stored_and_declines( world ):
    card_id = _ask( world )
    _answer( world, card_id, value="no", login=False )
    assert world.cards.get_by_id( card_id ).response_value[ "answered_by" ][ "method" ] == "api_key"
    assert world.flow.calls == [ ] and _spent( world ) == [ ]
    assert _status( world, card_id )[ "state" ] == "declined"


@pytest.mark.parametrize( "card_kind, value, answered_by", [
    ( "podcast_card", "yes", { "method": "api_key" } ),
    ( None, "yes", { "method": "api_key" } ),
    ( aj.APPROVED_CARD_KIND, "yes", { "method": "jwt" } ),
    ( aj.APPROVED_CARD_KIND, "yes", None ),
    ( aj.APPROVED_CARD_KIND, "no", { "method": "api_key" } ),
    ( aj.APPROVED_CARD_KIND, "neither", { "method": "api_key" } ),
    ( aj.APPROVED_CARD_KIND, { "value": "no" }, { "method": "api_key" } ),
] )
def test_the_answer_door_check_lets_every_other_answer_through( card_kind, value, answered_by ):
    assert aj.answer_door_refusal( card_kind, value, answered_by ) is None


def test_the_answer_door_check_names_its_code_for_an_api_key_yes():
    refusal = aj.answer_door_refusal( aj.APPROVED_CARD_KIND, "yes", { "method": aj.API_KEY_METHOD_NAME } )
    assert refusal[ "code" ] == aj.API_KEY_YES_REFUSED == "api_key_yes_refused"
    assert "recipient decides" in refusal[ "message" ]


def test_a_no_through_the_real_doors_starts_nothing( world ):
    card_id = _ask( world )
    _answer( world, card_id, value="no" )
    assert world.flow.calls == [ ] and _spent( world ) == [ ]
    assert _status( world, card_id )[ "state" ] == "declined"


def test_a_start_that_raises_still_lets_the_answer_return_200( world, monkeypatch, capsys ):
    def broken( card_id ): raise RuntimeError( "the start blew up" )
    monkeypatch.setattr( aj, "start_approved_card", broken )
    card_id = _ask( world )
    _answer( world, card_id )
    lines = [ line for line in capsys.readouterr().out.splitlines() if card_id in line and "the start blew up" in line ]
    assert len( lines ) == 1


def test_a_hook_that_cannot_be_reached_is_printed_and_the_answer_still_returns_200( world, monkeypatch, capsys ):
    def unreachable( card_id, card_kind ): raise RuntimeError( "no hook" )
    monkeypatch.setattr( aj, "start_after_answer", unreachable )
    card_id = _ask( world )
    world.app.dependency_overrides[ authenticated_account_email ] = lambda: EMAIL
    answer = world.client.post( "/api/notify/response", json={ "notification_id": card_id, "response_value": "yes" } )
    assert answer.status_code == 200
    assert any( card_id in line and "no hook" in line for line in capsys.readouterr().out.splitlines() )
    assert world.flow.calls == [ ]


# ---- the timed start pass through the assembled app (AC 2-1d, AC 2-1g) ----

SERVICE_ID    = uuid.UUID( "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee" )
SERVICE_EMAIL = "svc@example.com"
SERVICE       = { "id": str( SERVICE_ID ), "email": SERVICE_EMAIL, "roles": [ "service_account" ], "is_active": True }


def _run_pass( world, now ):
    """One tick of the real pass over the world's cards, with the real start function and judge."""
    return aj.run_start_pass( now=now, find=lambda session, now, max_age: list( world.cards.rows.values() ) )


def _ask_for( world, recipient ):
    answer = world.client.post( "/api/approved-jobs/ask", json={ "kind": "podcast", "path": "demo/io/tmp/summary.md", "recipient": recipient, "actor": ACTOR } )
    assert answer.status_code == 200, answer.text
    return answer.json()[ "card_id" ]


def _expire( world, card_id, seconds_ago ):
    """Move the card's expiry into the past, as if its minute had run out that long ago."""
    card = world.cards.get_by_id( card_id )
    card.expires_at = datetime.now( timezone.utc ) - timedelta( seconds=seconds_ago )
    return card


def test_a_due_card_to_a_service_account_starts_nothing_and_its_person_twin_starts_one_job( world, monkeypatch ):
    people = { EMAIL: PERSON, SERVICE_EMAIL: SERVICE }
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: dict( people[ email ] ) if email in people else None )
    monkeypatch.setattr( user_service, "get_user_by_id", lambda user_id: next( ( dict( u ) for u in people.values() if u[ "id" ] == user_id ), None ) )
    service_card = _ask_for( world, SERVICE_EMAIL )
    person_card  = _ask_for( world, EMAIL )
    for card_id in ( service_card, person_card ): _expire( world, card_id, 1 )
    later  = datetime.now( timezone.utc )
    result = _run_pass( world, later )
    assert ( result[ "scanned" ], result[ "ready" ], result[ "started" ] ) == ( 2, 1, 1 )
    [ call ] = world.flow.calls
    assert call[ "user_id" ] == str( RECIPIENT )
    [ row ] = _spent( world )
    assert str( row.card_id ).replace( "-", "" ) == person_card.replace( "-", "" ) and row.started_by == f"timeout:{RECIPIENT}"
    service = _status( world, service_card )
    assert ( service[ "state" ], service[ "code" ], service[ "job_id" ] ) == ( "refused", "timeout_needs_person", None )
    assert _status( world, person_card )[ "state" ] == "started"


def test_an_open_card_inside_its_minute_is_left_alone_by_the_pass( world ):
    card_id = _ask( world )
    assert _run_pass( world, datetime.now( timezone.utc ) )[ "ready" ] == 0
    assert world.flow.calls == [ ] and _spent( world ) == [ ]
    assert _status( world, card_id )[ "state" ] == "waiting"


def test_both_triggers_fired_at_one_answered_card_start_exactly_one_job( world, monkeypatch ):
    # Hold both triggers at the claim, so the spent table's primary key, not their timing, decides.
    from cosa.rest.db.repositories.podcast_proxy_spent_repository import PodcastProxySpentRepository
    barrier, original, claims = threading.Barrier( 2, timeout=5 ), PodcastProxySpentRepository.claim, [ ]
    def held_claim( self, *args, **kwargs ):
        barrier.wait()
        won = original( self, *args, **kwargs )
        claims.append( won )
        return won
    monkeypatch.setattr( PodcastProxySpentRepository, "claim", held_claim )
    card_id = _ask( world )
    world.app.dependency_overrides[ authenticated_account_email ] = lambda: EMAIL
    assert world.client.post( "/api/notify/response", json={ "notification_id": card_id, "response_value": "yes" } ).status_code == 200
    result = _run_pass( world, datetime.now( timezone.utc ) )
    deadline = time.monotonic() + 5
    while card_id not in world.finished and time.monotonic() < deadline: time.sleep( 0.01 )
    assert card_id in world.finished
    assert sorted( claims ) == [ False, True ]
    assert result[ "ready" ] == 1 and len( world.flow.calls ) == 1
    [ row ] = _spent( world )
    assert row.started_by == f"answer:{RECIPIENT}" and row.job_id == "pg-00000001"
    assert _status( world, card_id )[ "state" ] == "started"


def test_a_login_no_after_the_timeout_but_before_the_pass_declines_and_starts_nothing( world ):
    card_id = _ask( world )
    _expire( world, card_id, 2 )
    _answer( world, card_id, value="no" )
    assert _run_pass( world, datetime.now( timezone.utc ) )[ "ready" ] == 0
    assert world.flow.calls == [ ] and _spent( world ) == [ ]
    assert _status( world, card_id )[ "state" ] == "declined"


def test_a_login_yes_after_the_timeout_starts_as_the_answer_not_the_timeout( world ):
    card_id = _ask( world )
    _expire( world, card_id, 2 )
    _answer( world, card_id )
    second = _run_pass( world, datetime.now( timezone.utc ) )      # the world hands the pass every card, so the start's own spent check answers
    assert second[ "started" ] == 0 and second[ "outcomes" ][ 0 ][ "code" ] == "spent"
    [ row ] = _spent( world )
    assert row.started_by == f"answer:{RECIPIENT}" and len( world.flow.calls ) == 1


def test_a_login_no_after_the_pass_started_the_job_leaves_it_started( world ):
    card_id = _ask( world )
    _expire( world, card_id, 1 )
    assert _run_pass( world, datetime.now( timezone.utc ) )[ "started" ] == 1
    _answer( world, card_id, value="no" )
    assert len( world.flow.calls ) == 1
    [ row ] = _spent( world )
    assert row.started_by == f"timeout:{RECIPIENT}"
    assert _status( world, card_id )[ "state" ] == "started"


# ---- a queued job the follow lane turns away (row eaa7570b) ----

class LaneFlow( Flow ):
    """A submit that queues a real follower job on the real running queue, as the real flow does."""
    def __init__( self, queue ):
        super().__init__()
        self.queue = queue
    def submit( self, **kwargs ):
        self.calls.append( kwargs )
        job = FollowerJob()
        job_persistence.persist_job_created_from_metadata( job.id_hash, USER, { "agent_type": job.job_type, "question_text": job.last_question_asked } )
        emit_job_state_transition( self.queue.websocket_mgr, job.id_hash, JobState.QUEUED, JobState.RUNNING, USER, { "started_at": NOW.isoformat() } )
        self.queue.start( job )
        return { "status": "waiting", "job_id": job.id_hash, "queue_position": 1 }


@pytest.mark.parametrize( "lane_is_busy", [ True, False ] )
def test_a_yes_while_a_run_is_followed_reads_refused_with_the_reason_and_not_started( world, rq, monkeypatch, lane_is_busy ):
    first = follow( rq ) if lane_is_busy else None
    import cosa.rest.routers.v2_ask as v2_ask
    lane_flow = LaneFlow( rq )
    monkeypatch.setattr( v2_ask, "get_ask_flow", lambda: lane_flow )
    monkeypatch.setattr( aj, "get_job_by_id_hash", job_persistence.get_job_by_id_hash )     # this test reads the real job table
    card_id = _ask( world )
    _answer( world, card_id )
    status = _status( world, card_id )
    assert len( lane_flow.calls ) == 1 and status[ "job_id" ] is not None
    if lane_is_busy:
        assert ( status[ "state" ], status[ "code" ] ) == ( "refused", "follower_busy" )
        assert status[ "reason" ] == f"Refused: job {first.id_hash} {FOLLOW_BUSY_REFUSAL}"
    else:
        assert ( status[ "state" ], status[ "code" ], status[ "reason" ] ) == ( "started", None, None )


@pytest.mark.parametrize( "job, expected", [
    ( None, None ),
    ( { "status": "running", "error": None }, None ),
    ( { "status": "failed", "error": None }, None ),
    ( { "status": "failed", "error": "the run failed" }, None ),
    ( { "status": "completed", "error": f"Refused: job rh-1 {FOLLOW_BUSY_REFUSAL}" }, None ),
    ( { "status": "failed", "error": f"Refused: job rh-1 {FOLLOW_BUSY_REFUSAL}" }, f"Refused: job rh-1 {FOLLOW_BUSY_REFUSAL}" ),
] )
def test_only_a_job_the_follow_lane_refused_gives_a_refusal_reason( job, expected ):
    assert aj.follow_refusal_reason( "rh-2", lambda job_id: job ) == expected
