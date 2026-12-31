"""
The approved-job door's start function, its judge, and the state words it leaves.

The notification table is a fake that holds prepared cards. The spent-card record is the real repository on
a SQLite file, so the primary key really decides. The doc viewer's check runs for real on a scratch scope.
The job queue is stubbed at flow.submit, so nothing here buys audio. Every stored answer is built with the
answer door's own writers, `_answered_by` and `_stored_response_dict`, never written by hand.
"""

import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from cosa.rest import approved_jobs as aj
from cosa.rest import podcast_proxy as pp
from cosa.rest.postgres_models import Notification, PodcastProxySpentCard
from cosa.rest.routers import docs_files
from cosa.rest.routers._scope_registry import ScopeConfig
from cosa.rest.routers.notifications import _answered_by, _stored_response_dict

NOW       = datetime( 2026, 12, 2, 21, 0, tzinfo=timezone.utc )
MADE_AT   = NOW - timedelta( seconds=30 )
RECIPIENT = uuid.UUID( "cccccccc-cccc-4ccc-8ccc-cccccccccccc" )
OTHER     = uuid.UUID( "dddddddd-dddd-4ddd-8ddd-dddddddddddd" )
EMAIL     = "person@example.com"
MAX_AGE   = 900
PERSON    = { "id": str( RECIPIENT ), "email": EMAIL, "roles": [ "user" ], "is_active": True }
SERVICE   = { "id": str( RECIPIENT ), "email": "svc@example.com", "roles": [ "service_account" ], "is_active": True }


class _Cards:
    def __init__( self ): self.rows = { }
    def __call__( self, session ): return self
    def get_by_id( self, card_id ): return self.rows.get( card_id )


class _Flow:
    """Stands in for the v2 submit path: records every submit and answers like a queued job."""
    def __init__( self ):
        self.calls, self.answer, self.raises = [ ], { "status": "waiting", "job_id": "pg-1a2b3c4d", "queue_position": 3 }, None
    def submit( self, **kwargs ):
        self.calls.append( kwargs )
        if self.raises: raise self.raises
        return dict( self.answer )


@pytest.fixture
def world( monkeypatch, tmp_path ):
    root = tmp_path / "repo"
    ( root / "io" / "tmp" ).mkdir( parents=True )
    cfg    = ScopeConfig( name="demo", root=str( root ), allowed_prefixes=( "io/", ) )
    engine = create_engine( f"sqlite:///{tmp_path / 'spent.db'}", connect_args={ "timeout": 10 } )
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
    cards, flow = _Cards(), _Flow()
    monkeypatch.setattr( docs_files, "_get_scope_registry", lambda: { "demo": cfg } )
    monkeypatch.setattr( aj, "NotificationRepository", cards )
    monkeypatch.setattr( aj, "get_db", fake_db )
    monkeypatch.setattr( aj, "get_job_by_id_hash", lambda job_id: None )     # no job record: a queued job reads started
    monkeypatch.setattr( aj, "copy_directory", lambda: str( tmp_path / "copies" ) )
    monkeypatch.setattr( pp, "max_age_seconds", lambda config_mgr=None: MAX_AGE )
    monkeypatch.setattr( pp, "dry_run_enabled", lambda config_mgr=None: False )
    world = { "cards": cards, "flow": flow, "sessions": sessions, "copies": tmp_path / "copies", "registry": { "demo": cfg } }
    world[ "path" ] = root / "io" / "tmp" / "summary.md"
    world[ "path" ].write_text( "# A summary\n\nSome words, enough to hear.\n" )
    return world


def _card( world, answer=None, default="yes", created_at=MADE_AT, payload=None, **options ):
    """
    A card the ask door would have written for the scratch file.

    Requires:
        - answer is ( word, user_id, account_email, x_api_key ), or None for an open card
    """
    facts = pp.check_source( "demo/io/tmp/summary.md", world[ "registry" ] )
    card  = Notification( id=uuid.uuid4(), sender_id="x", recipient_id=RECIPIENT, message="m", type="custom", priority="high",
                          response_requested=True, response_type="yes_no", response_default=default, state="delivered",
                          created_at=created_at, expires_at=created_at + timedelta( seconds=60 ),
                          payload=payload or aj.approved_card_payload( facts, "Maya (b9537836)", "b9537836", aj.REGISTRY[ "podcast" ], options ) )
    if answer is not None:
        word, user_id, account_email, x_api_key = answer
        card.response_value = _stored_response_dict( word, answered_by=_answered_by( user_id, account_email, x_api_key ) )
        card.state, card.responded_at = "responded", created_at + timedelta( seconds=5 )
    world[ "cards" ].rows[ card.id ] = card
    return card


def _login_yes( user_id=RECIPIENT ): return ( "yes", str( user_id ), EMAIL, None )


def _start( world, card, now=NOW, lookup=lambda user_id: PERSON, flow_getter=None ):
    return aj.start_approved_card( card.id, now=now, lookup=lookup, flow_getter=flow_getter or ( lambda: world[ "flow" ] ) )


def _spent( world ):
    with world[ "sessions" ]() as session: return session.query( PodcastProxySpentCard ).all()


def _state( world, card, now=NOW, lookup=lambda user_id: PERSON ):
    rows  = _spent( world )
    spent = rows[ 0 ] if rows else None
    return aj.approved_card_state( card, now, spent=spent, max_age=MAX_AGE, lookup=lookup )


# ---- the starts (R6, R7) ----

def test_a_login_yes_starts_one_job_as_that_account_with_the_cards_options( world ):
    card    = _card( world, answer=_login_yes(), script_type="explainer" )
    outcome = _start( world, card )
    assert outcome == { "card_id": str( card.id ), "started": True, "code": None, "job_id": "pg-1a2b3c4d" }
    [ call ] = world[ "flow" ].calls
    assert call[ "user_id" ] == str( RECIPIENT ) and call[ "user_email" ] == EMAIL
    assert call[ "command" ] == pp.COMMAND and call[ "args" ][ "script_type" ] == "explainer"
    assert open( call[ "args" ][ "research" ] ).read() == world[ "path" ].read_text()
    [ row ] = _spent( world )
    assert row.started_by == f"answer:{RECIPIENT}" and row.job_id == "pg-1a2b3c4d"
    assert _state( world, card ) == ( "started", None )


def test_a_card_started_job_is_submitted_with_interactive_false( world ):
    # Row ae40d7a0: Rick already answered the card, so the job must ask him nothing more.
    _start( world, _card( world, answer=_login_yes() ) )
    [ call ] = world[ "flow" ].calls
    assert call[ "args" ][ "interactive" ] is False


def test_a_due_default_yes_starts_as_the_cards_recipient( world ):
    card    = _card( world )
    outcome = _start( world, card, now=MADE_AT + timedelta( seconds=61 ) )
    assert outcome[ "started" ] is True
    [ call ] = world[ "flow" ].calls
    assert call[ "user_id" ] == str( RECIPIENT ) and call[ "user_email" ] == EMAIL
    [ row ] = _spent( world )
    assert row.started_by == f"timeout:{RECIPIENT}"


# ---- R4: a yes on an API key starts nothing ----

@pytest.mark.parametrize( "account_email", [ None, EMAIL ] )
def test_a_yes_posted_with_an_api_key_starts_nothing_and_writes_nothing( world, account_email ):
    card    = _card( world, answer=( "yes", str( RECIPIENT ), account_email, "key-123" ) )
    outcome = _start( world, card )
    assert outcome == { "card_id": str( card.id ), "started": False, "code": "api_key_yes", "job_id": None }
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]
    assert _state( world, card ) == ( "refused", "api_key_yes" )


# ---- R10: a timeout to a service account starts nothing ----

@pytest.mark.parametrize( "is_active", [ False, None ] )
def test_a_due_default_to_a_deactivated_recipient_starts_nothing_and_writes_nothing( world, is_active ):
    # Mr. Radio's ruling of 2 December 2026: the timeout acts in the person's name, so a deactivated person blocks it.
    inactive = dict( PERSON, is_active=is_active )
    card     = _card( world )
    later    = MADE_AT + timedelta( seconds=61 )
    outcome  = _start( world, card, now=later, lookup=lambda user_id: inactive )
    assert outcome[ "started" ] is False and outcome[ "code" ] == "recipient_inactive"
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]
    assert _state( world, card, now=later, lookup=lambda user_id: inactive ) == ( "refused", "recipient_inactive" )


def test_a_due_default_to_a_service_account_starts_nothing_and_writes_nothing( world ):
    card    = _card( world )
    later   = MADE_AT + timedelta( seconds=61 )
    outcome = _start( world, card, now=later, lookup=lambda user_id: SERVICE )
    assert outcome[ "started" ] is False and outcome[ "code" ] == "timeout_needs_person"
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]
    assert _state( world, card, now=later, lookup=lambda user_id: SERVICE ) == ( "refused", "timeout_needs_person" )


# ---- answers that start nothing ----

@pytest.mark.parametrize( "word", [ "no", "neither" ] )
def test_a_no_or_a_neither_starts_nothing( world, word ):
    card = _card( world, answer=( word, str( RECIPIENT ), EMAIL, None ) )
    assert _start( world, card )[ "code" ] == "declined"
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]
    assert _state( world, card ) == ( "declined", None )


@pytest.mark.parametrize( "answer", [ _login_yes( OTHER ), ( "yes", str( RECIPIENT ), None, None ) ] )
def test_a_yes_not_on_the_recipients_own_login_starts_nothing( world, answer ):
    card = _card( world, answer=answer )
    assert _start( world, card )[ "code" ] == "not_recipient"
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


def test_an_open_card_starts_nothing_and_waits( world ):
    card = _card( world )
    assert _start( world, card )[ "code" ] == "not_answered"
    assert _state( world, card ) == ( "waiting", None )
    assert _state( world, card, now=MADE_AT + timedelta( seconds=61 ), lookup=lambda user_id: PERSON ) == ( "waiting", None )


def test_a_card_with_no_default_yes_expires_after_its_minute( world ):
    card = _card( world, default=None )
    assert _state( world, card, now=MADE_AT + timedelta( seconds=61 ) ) == ( "expired", None )


def test_no_card_and_a_card_of_the_old_kind_start_nothing( world ):
    assert aj.start_approved_card( uuid.uuid4(), now=NOW )[ "code" ] == "no_card"
    old = _card( world, answer=_login_yes() )
    facts = pp.check_source( "demo/io/tmp/summary.md", world[ "registry" ] )
    old.payload = { "kind": "podcast_proxy_start", "command": pp.COMMAND, "scope_path": f"{facts[ 'scope' ]}/{facts[ 'rel' ]}",
                    "server_path": facts[ "server_path" ], "name": facts[ "name" ], "size": facts[ "size" ],
                    "sha256": facts[ "sha256" ], "asked_by": "Maya (b9537836)", "asked_by_session": "b9537836" }
    assert _start( world, old )[ "code" ] == "bad_card"
    not_asked = _card( world, answer=_login_yes() )
    not_asked.response_requested = False
    assert _start( world, not_asked )[ "code" ] == "bad_card"
    assert world[ "flow" ].calls == [ ]



def test_a_card_id_given_as_text_starts_the_job_as_a_uuid_would( world ):
    # The answer door passes the id as the posted text; the spent table needs a UUID.
    card    = _card( world, answer=_login_yes() )
    outcome = aj.start_approved_card( str( card.id ), now=NOW, lookup=lambda user_id: PERSON, flow_getter=lambda: world[ "flow" ] )
    assert outcome[ "started" ] is True and outcome[ "card_id" ] == str( card.id )
    assert len( _spent( world ) ) == 1


def test_a_card_id_that_is_not_a_uuid_starts_nothing_and_reads_no_card( world ):
    assert aj.start_approved_card( "not-a-card", now=NOW ) == { "card_id": "not-a-card", "started": False, "code": "no_card", "job_id": None }
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


# ---- once only ----

def test_a_spent_card_starts_no_second_job( world ):
    card = _card( world, answer=_login_yes() )
    assert _start( world, card )[ "started" ] is True
    again = _start( world, card )
    assert again == { "card_id": str( card.id ), "started": False, "code": "spent", "job_id": "pg-1a2b3c4d" }
    assert len( world[ "flow" ].calls ) == 1 and len( _spent( world ) ) == 1


def test_a_lost_claim_race_answers_spent( world, monkeypatch ):
    card = _card( world, answer=_login_yes() )
    monkeypatch.setattr( aj.PodcastProxySpentRepository, "claim", lambda self, *args: False )
    assert _start( world, card ) == { "card_id": str( card.id ), "started": False, "code": "spent", "job_id": None }
    assert world[ "flow" ].calls == [ ]


# ---- the age of the card ----

def test_a_login_yes_older_than_the_max_age_is_too_old_and_writes_nothing( world ):
    old  = NOW - timedelta( seconds=MAX_AGE + 1 )
    card = _card( world, answer=_login_yes(), created_at=old )
    assert _start( world, card )[ "code" ] == "too_old"
    assert _spent( world ) == [ ]
    assert _state( world, card ) == ( "refused", "too_old" )


def test_a_due_default_past_the_max_age_with_no_spent_row_reads_too_old( world ):
    card = _card( world, created_at=NOW - timedelta( seconds=MAX_AGE + 1 ) )
    assert _state( world, card ) == ( "refused", "too_old" )
    card.created_at = None
    assert _start( world, card )[ "code" ] == "too_old"


# ---- final refusals are recorded, not released ----

def _assert_recorded( world, card, outcome, code, capsys ):
    assert outcome == { "card_id": str( card.id ), "started": False, "code": code, "job_id": f"refused:{code}" }
    [ row ] = _spent( world )
    assert row.job_id == f"refused:{code}"
    lines = [ line for line in capsys.readouterr().out.splitlines() if str( card.id ) in line ]
    assert len( lines ) == 1 and code in lines[ 0 ]
    assert _state( world, card ) == ( "refused", code )
    assert _start( world, card )[ "code" ] == "spent"


def test_a_file_edited_after_the_ask_is_recorded_as_hash_mismatch( world, capsys ):
    card = _card( world, answer=_login_yes() )
    world[ "path" ].write_text( "# A different summary\n" )
    _assert_recorded( world, card, _start( world, card ), "hash_mismatch", capsys )
    assert world[ "flow" ].calls == [ ]


def test_a_deleted_file_is_recorded_as_not_found( world, capsys ):
    card = _card( world, answer=_login_yes() )
    world[ "path" ].unlink()
    _assert_recorded( world, card, _start( world, card ), "not_found", capsys )


def test_a_file_that_no_longer_decodes_is_recorded_as_unreadable( world, capsys, monkeypatch ):
    card = _card( world, answer=_login_yes() )
    world[ "path" ].write_bytes( b"\xff\xfe not text" )
    _assert_recorded( world, card, _start( world, card ), "unreadable", capsys )


def test_a_queue_that_raises_is_recorded_as_queue_failed_and_its_copy_removed( world, capsys ):
    card = _card( world, answer=_login_yes() )
    world[ "flow" ].raises = RuntimeError( "the queue is down" )
    _assert_recorded( world, card, _start( world, card ), "queue_failed", capsys )
    assert not ( world[ "copies" ] / str( card.id ) ).exists()


def test_a_queue_that_answers_without_a_job_is_recorded_as_queue_failed( world, capsys ):
    card = _card( world, answer=_login_yes() )
    world[ "flow" ].answer = { "status": "failed", "error": "no route" }
    _assert_recorded( world, card, _start( world, card ), "queue_failed", capsys )


def test_the_flow_switch_off_is_recorded_as_queue_failed( world, capsys ):
    card = _card( world, answer=_login_yes() )
    def off(): raise HTTPException( status_code=503, detail="CJ Flow v2 is disabled (v2 flow enabled = False)." )
    _assert_recorded( world, card, _start( world, card, flow_getter=off ), "queue_failed", capsys )


def test_the_default_flow_getter_is_the_servers_ask_flow( world, monkeypatch ):
    import cosa.rest.routers.v2_ask as v2_ask
    monkeypatch.setattr( v2_ask, "get_ask_flow", lambda: world[ "flow" ] )
    card = _card( world, answer=_login_yes() )
    assert aj.start_approved_card( card.id, now=NOW, lookup=lambda user_id: PERSON )[ "started" ] is True
    assert len( world[ "flow" ].calls ) == 1


def test_the_dry_run_switch_claims_and_queues_nothing( world, monkeypatch ):
    monkeypatch.setattr( pp, "dry_run_enabled", lambda config_mgr=None: True )
    card    = _card( world, answer=_login_yes() )
    outcome = _start( world, card )
    assert outcome[ "started" ] is True and outcome[ "job_id" ] == f"dry-run-{str( card.id )[ :8 ]}"
    assert world[ "flow" ].calls == [ ] and not world[ "copies" ].exists()
    [ row ] = _spent( world )
    assert row.job_id == outcome[ "job_id" ]


# ---- a late no, after the start, still reads started (B3, R7 unchanged) ----

def test_a_late_no_after_the_default_started_the_job_still_reads_started( world ):
    card  = _card( world )
    later = MADE_AT + timedelta( seconds=61 )
    assert _start( world, card, now=later )[ "started" ] is True
    card.response_value = _stored_response_dict( "no", answered_by=_answered_by( str( RECIPIENT ), EMAIL, None ) )
    card.state, card.responded_at = "responded", later + timedelta( seconds=30 )
    assert _state( world, card, now=later + timedelta( seconds=31 ) ) == ( "started", None )


# ---- a recipient lookup that returns None fails closed ----

def test_a_recipient_lookup_that_returns_none_starts_nothing_and_writes_nothing( world ):
    card  = _card( world )
    later = MADE_AT + timedelta( seconds=61 )
    assert _start( world, card, now=later, lookup=lambda user_id: None )[ "code" ] == "no_recipient"
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]
    edge = MADE_AT + timedelta( seconds=MAX_AGE )
    assert _state( world, card, now=edge - timedelta( seconds=1 ), lookup=lambda user_id: None ) == ( "waiting", None )
    assert _state( world, card, now=edge + timedelta( seconds=1 ), lookup=lambda user_id: None ) == ( "refused", "no_recipient" )


def test_a_lookup_that_fails_once_starts_the_job_on_the_next_pass( world ):
    card    = _card( world )
    later   = MADE_AT + timedelta( seconds=61 )
    answers = iter( [ None, PERSON ] )
    lookup  = lambda user_id: next( answers )
    assert _start( world, card, now=later, lookup=lookup )[ "code" ] == "no_recipient"
    assert _start( world, card, now=later + timedelta( seconds=10 ), lookup=lookup )[ "started" ] is True
    assert len( world[ "flow" ].calls ) == 1


def test_the_default_lookup_reads_get_user_by_id( world, monkeypatch ):
    monkeypatch.setattr( "cosa.rest.user_service.get_user_by_id", lambda user_id: SERVICE if user_id == str( RECIPIENT ) else None )
    card = _card( world )
    assert aj.approved_card_state( card, MADE_AT + timedelta( seconds=61 ), max_age=MAX_AGE ) == ( "refused", "timeout_needs_person" )


# ---- a start that died after its claim (AC 2-1f) ----

def test_a_claim_with_no_job_waits_until_the_max_age_then_reads_start_lost( world ):
    card     = _card( world, answer=_login_yes() )
    spent_at = NOW
    row      = SimpleNamespace( job_id=None, spent_at=spent_at )
    edge     = spent_at + timedelta( seconds=MAX_AGE )
    assert aj.approved_card_state( card, edge - timedelta( seconds=1 ), spent=row, max_age=MAX_AGE ) == ( "waiting", None )
    assert aj.approved_card_state( card, edge + timedelta( seconds=1 ), spent=row, max_age=MAX_AGE ) == ( "refused", "start_lost" )


def test_nothing_releases_a_claim_that_recorded_no_job( world ):
    card = _card( world, answer=_login_yes() )
    with world[ "sessions" ]() as session:
        session.add( PodcastProxySpentCard( card_id=card.id, started_by=f"answer:{RECIPIENT}", scope_path="demo/io/tmp/summary.md", sha256="x" ) )
        session.commit()
    assert _start( world, card ) == { "card_id": str( card.id ), "started": False, "code": "spent", "job_id": None }
    [ row ] = _spent( world )
    assert row.job_id is None and world[ "flow" ].calls == [ ]


def test_the_state_reads_the_ini_max_age_when_none_is_given( world ):
    card = _card( world, answer=_login_yes() )
    assert aj.approved_card_state( card, NOW ) == ( "waiting", None )


def test_copy_directory_is_io_podcast_proxy_under_the_project_root():
    import cosa.utils.util as cu
    assert aj.copy_directory() == os.path.join( cu.get_project_root(), "io", "podcast-proxy" )


# ---- a kind only a click starts (row a38f4c8b) ----

def _host_run_card( world, **kwargs ):
    facts = pp.check_source( "demo/io/tmp/summary.md", world[ "registry" ] )
    return _card( world, payload=aj.approved_card_payload( facts, "Maya (b9537836)", "b9537836", aj.REGISTRY[ "host_run" ], { } ), **kwargs )


@pytest.mark.parametrize( "default", [ "no", "yes" ] )
def test_silence_never_starts_a_host_run_whatever_default_the_card_holds( world, default ):
    card    = _host_run_card( world, default=default )
    outcome = _start( world, card )
    assert ( outcome[ "started" ], outcome[ "code" ] ) == ( False, "not_answered" )
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


def test_a_timed_out_host_run_card_with_a_stored_yes_starts_nothing( world ):
    card    = _host_run_card( world, default="yes" )
    outcome = _start( world, card, now=MADE_AT + timedelta( seconds=61 ) )
    assert ( outcome[ "started" ], outcome[ "code" ] ) == ( False, "not_answered" )
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


def test_a_login_yes_starts_a_host_run_with_the_order_file( world ):
    card    = _host_run_card( world, answer=_login_yes() )
    outcome = _start( world, card )
    [ call ] = world[ "flow" ].calls
    assert outcome[ "started" ] is True and call[ "command" ] == "agent router go to host run follower"
    assert set( call[ "args" ] ) == { "order", "interactive" } and open( call[ "args" ][ "order" ] ).read() == world[ "path" ].read_text()
