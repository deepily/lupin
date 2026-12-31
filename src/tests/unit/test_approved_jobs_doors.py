"""
The approved-job ask and card doors, driven through the assembled application.

The notification table is an in-memory fake that holds the real query's conditions. Those are the
card kind, the job kind when given, the path, the bytes, the open state and not expired. The new
door and the old podcast proxy door share it, so the two can be shown not to block each other. The doc viewer's file check runs for
real on a scratch scope. The recipient lookup runs for real except where a test replaces it.
"""

import hashlib
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from cosa.rest import approved_jobs as aj
from cosa.rest import user_service
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.middleware.api_key_auth import authenticated_account_email, require_api_key_or_jwt
from cosa.rest.postgres_models import Notification
from cosa.rest.routers import approved_jobs as door
from cosa.rest.routers import docs_files
from cosa.rest.routers._scope_registry import ScopeConfig

NOW        = datetime( 2026, 12, 2, 20, 0, tzinfo=timezone.utc )
RECIPIENT  = uuid.UUID( "cccccccc-cccc-4ccc-8ccc-cccccccccccc" )
SESSION_ID = "b9537836"
ACTOR      = f"sam {SESSION_ID}"
PERSONA    = { "name": "Sam", "icon": "🎙️", "voice_id": "v1" }
REAL_GET_USER_BY_EMAIL = user_service.get_user_by_email
PERSON     = { "id": str( RECIPIENT ), "email": "person@example.com", "roles": [ "user" ], "is_active": True }
# The keys a card of the old podcast door stored, before that door was deleted.
OLD_PAYLOAD_KEYS = ( "command", "scope_path", "server_path", "name", "size", "sha256", "asked_by", "asked_by_session" )


class Cards:
    """The notification table, holding the real waiting-card conditions over rows kept in memory."""
    def __init__( self ): self.rows, self.asked = { }, [ ]
    def __call__( self, session ): return self
    def find_live_podcast_card( self, kind, scope_path, sha256, now, job_kind ):
        self.asked.append( ( kind, job_kind ) )
        def live( card ):
            payload = card.payload or { }
            return ( payload.get( "kind" ) == kind and payload.get( "scope_path" ) == scope_path and payload.get( "sha256" ) == sha256
                     and payload.get( "job_kind" ) == job_kind
                     and card.state in ( "created", "delivered" ) and card.expires_at > now )
        return next( ( c for c in self.rows.values() if live( c ) ), None )
    def create_notification( self, **fields ):
        card = Notification( id=uuid.uuid4(), created_at=NOW, state="created", **fields )
        self.rows[ card.id ] = card
        return card
    def update_state( self, card_id, state ): self.rows[ card_id ].state = state
    def get_by_id( self, card_id ): return self.rows.get( card_id )


class Spent:
    """The spent-card table: empty unless a test files a claim."""
    rows = { }
    def __init__( self, session ): pass
    def get( self, card_id ): return Spent.rows.get( card_id )


class Queue:
    def __init__( self ): self.pushed, self.fail = [ ], False
    def push_notification( self, **fields ):
        if self.fail: raise RuntimeError( "the queue is down" )
        self.pushed.append( fields )


@pytest.fixture
def world( monkeypatch, tmp_path ):
    from lupin_app.main import app
    root = tmp_path / "repo"
    ( root / "io" / "tmp" ).mkdir( parents=True )
    cfg   = ScopeConfig( name="demo", root=str( root ), allowed_prefixes=( "io/", ) )
    cards, queue = Cards(), Queue()
    users = { "person@example.com": dict( PERSON ) }
    monkeypatch.setattr( docs_files, "_get_scope_registry", lambda: { "demo": cfg } )
    @contextmanager
    def fake_db():
        yield MagicMock()
    clock = type( "Clock", ( ), { "now": staticmethod( lambda tz=None: NOW ) } )
    for module in ( door, ):
        monkeypatch.setattr( module, "NotificationRepository", cards )
        monkeypatch.setattr( module, "PodcastProxySpentRepository", Spent )
        monkeypatch.setattr( module, "get_db", fake_db )
        monkeypatch.setattr( module, "get_voice_persona", lambda sid: PERSONA if sid == SESSION_ID else None )
        monkeypatch.setattr( module, "find_session_by_id", lambda sid, check_pid=True: { "sender_id": f"claude.code@lupin.deepily.ai#{sid}" } if sid == SESSION_ID else None )
        monkeypatch.setattr( module, "datetime", clock )
    monkeypatch.setattr( aj, "get_job_by_id_hash", lambda job_id: None )     # no job record: a queued job reads started
    lookups = [ ]
    def by_email( email ):
        lookups.append( email )
        return users.get( email )
    monkeypatch.setattr( user_service, "get_user_by_email", by_email )
    monkeypatch.setattr( "lupin_cli.notifications.notification_models.resolve_target_user", lambda *a, **k: "person@example.com" )
    Spent.rows = { }
    app.dependency_overrides[ require_api_key_or_jwt ]      = lambda: "test-user"
    app.dependency_overrides[ authenticated_account_email ] = lambda: None
    app.dependency_overrides[ door.get_notification_queue ] = lambda: queue
    app.dependency_overrides[ door.get_websocket_manager ]  = lambda: SimpleNamespace( is_user_connected=lambda user_id: True )
    ( root / "io" / "tmp" / "summary.md" ).write_text( "# A summary\n\nSome words, enough to hear.\n" )
    yield SimpleNamespace( client=TestClient( app ), cards=cards, queue=queue, users=users, lookups=lookups, root=root )
    app.dependency_overrides.clear()


def _ask( world, **override ):
    body = { "kind": "podcast", "path": "demo/io/tmp/summary.md", "recipient": "person@example.com", "actor": ACTOR }
    body.update( override )
    return world.client.post( "/api/approved-jobs/ask", json=body )


def _refusal( answer ): return answer.json()[ "detail" ][ "code" ]


# ---- the ask door (AC 1-2a) ----

def test_the_ask_returns_the_card_id_and_expiry_at_once_and_stores_both_kinds( world ):
    answer = _ask( world, options={ "script_type": "status_report" } )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert set( body ) == { "card_id", "expires_at" }
    assert body[ "expires_at" ] == ( NOW + timedelta( seconds=60 ) ).isoformat()
    card = world.cards.rows[ uuid.UUID( body[ "card_id" ] ) ]
    digest = hashlib.sha256( ( world.root / "io" / "tmp" / "summary.md" ).read_bytes() ).hexdigest()
    assert card.payload[ "kind" ] == "approved_job" and card.payload[ "job_kind" ] == "podcast"
    assert card.payload[ "sha256" ] == digest and card.payload[ "script_type" ] == "status_report"
    assert card.recipient_id == RECIPIENT and card.response_default == "yes" and card.timeout_seconds == 60
    assert card.state == "delivered" and card.title == "Make a podcast"
    assert world.queue.pushed[ 0 ][ "user_id" ] == str( RECIPIENT ) and world.queue.pushed[ 0 ][ "id" ] == body[ "card_id" ]
    assert world.lookups == [ "person@example.com" ]


def test_a_host_run_card_defaults_to_no_stays_open_ten_minutes_and_says_only_a_yes_starts_it( world ):
    ( world.root / "io" / "tmp" / "order.json" ).write_text( '{ "arm": "nothing" }\n' )
    answer = _ask( world, kind="host_run", path="demo/io/tmp/order.json" )
    assert answer.status_code == 200, answer.text
    assert answer.json()[ "expires_at" ] == ( NOW + timedelta( seconds=600 ) ).isoformat()
    card   = world.cards.rows[ uuid.UUID( answer.json()[ "card_id" ] ) ]
    pushed = world.queue.pushed[ 0 ]
    assert ( card.response_default, card.timeout_seconds ) == ( "no", 600 )
    assert ( pushed[ "response_default" ], pushed[ "timeout_seconds" ] ) == ( "no", 600 )
    assert "Only your yes starts it" in card.abstract and "silence" not in card.abstract


def test_an_unknown_recipient_is_no_recipient_and_writes_no_card( world ):
    answer = _ask( world, recipient="nobody@example.com" )
    assert ( answer.status_code, _refusal( answer ) ) == ( 404, "no_recipient" )
    assert world.cards.rows == { } and world.queue.pushed == [ ]


def test_an_inactive_recipient_is_no_recipient( world ):
    world.users[ "person@example.com" ][ "is_active" ] = False
    answer = _ask( world )
    assert ( answer.status_code, _refusal( answer ) ) == ( 404, "no_recipient" )
    assert world.cards.rows == { }


def test_a_lookup_that_fails_reads_as_no_recipient_and_writes_no_card( world, monkeypatch ):
    def broken():
        raise RuntimeError( "the database is down" )
    monkeypatch.setattr( user_service, "get_user_by_email", REAL_GET_USER_BY_EMAIL )
    monkeypatch.setattr( user_service, "get_db", broken )
    answer = _ask( world )
    assert ( answer.status_code, _refusal( answer ) ) == ( 404, "no_recipient" )
    assert world.cards.rows == { } and world.cards.asked == [ ]


def test_a_second_ask_for_the_same_kind_file_and_bytes_is_waiting_card( world ):
    first  = _ask( world )
    second = _ask( world )
    assert second.status_code == 409 and _refusal( second ) == "waiting_card"
    assert second.json()[ "detail" ][ "card_id" ] == first.json()[ "card_id" ]
    assert world.cards.asked[ -1 ] == ( "approved_job", "podcast" )


def _old_card_for_the_same_file( world ):
    """
    Swap one ask's waiting card for an old-door card of the same file and bytes.

    The old door is gone, but its cards stay in the database: same path and hash, kind podcast_proxy_start, no job_kind.
    """
    new     = world.cards.rows.pop( uuid.UUID( _ask( world ).json()[ "card_id" ] ) )
    payload = { key: value for key, value in new.payload.items() if key in OLD_PAYLOAD_KEYS }
    old     = Notification( id=uuid.uuid4(), created_at=NOW, state="created", response_requested=True,
                            expires_at=new.expires_at, payload={ **payload, "kind": "podcast_proxy_start" } )
    world.cards.rows[ old.id ] = old
    return old


def test_a_waiting_card_of_the_old_door_does_not_block_the_new_door( world ):
    old = _old_card_for_the_same_file( world )
    new = _ask( world )
    assert new.status_code == 200, new.text
    assert new.json()[ "card_id" ] != str( old.id ) and old.id in world.cards.rows
    assert world.cards.asked[ -1 ] == ( "approved_job", "podcast" )


@pytest.mark.parametrize( "override,code", [ ( { "kind": "presentation" }, "unknown_kind" ), ( { "options": { "voice": "deep" } }, "unknown_option" ),
                                            ( { "options": { "length": "epic" } }, "bad_option" ), ( { "actor": "sam" }, "bad_actor" ),
                                            ( { "path": "demo/io/tmp/missing.md" }, "not_found" ) ] )
def test_a_bad_request_is_refused_by_code_before_any_lookup( world, override, code ):
    answer = _ask( world, **override )
    assert ( answer.status_code, _refusal( answer ) ) == ( 400, code )
    assert world.lookups == [ ] and world.cards.rows == { }


def test_a_failed_push_still_returns_the_saved_card( world, capsys ):
    world.queue.fail = True
    answer = _ask( world )
    assert answer.status_code == 200 and uuid.UUID( answer.json()[ "card_id" ] ) in world.cards.rows
    assert "saved but the push failed" in capsys.readouterr().out


def test_a_session_the_bridge_does_not_know_still_gets_a_card( world ):
    answer = _ask( world, actor="ghost 0a1b2c3d" )
    assert answer.status_code == 200
    card = world.cards.rows[ uuid.UUID( answer.json()[ "card_id" ] ) ]
    assert card.payload[ "asked_by" ] == "an unrecognized session (0a1b2c3d)" and card.sender_persona is None


def test_the_door_never_looks_up_an_operator( world, monkeypatch ):
    def forbidden( *_a, **_k ): raise AssertionError( "an operator lookup was made" )
    monkeypatch.setattr( user_service, "resolve_operator_account", forbidden )
    monkeypatch.setattr( "lupin_cli.notifications.notification_models.resolve_target_user", forbidden )
    assert _ask( world ).status_code == 200


# ---- the card door (AC 1-2b) ----

def _answer( world, card_id, value, method="jwt", user_id=RECIPIENT, source="ui" ):
    card = world.cards.rows[ uuid.UUID( card_id ) ]
    card.state, card.responded_at = "responded", NOW + timedelta( seconds=5 )
    card.response_value = { "value": value, "source": source, "answered_by": { "user_id": str( user_id ), "method": method,
                                                                                "account_email": "person@example.com" if method == "jwt" else None } }


def _status( world, card_id ): return world.client.get( f"/api/approved-jobs/card/{card_id}" )


def test_a_yes_on_the_recipients_own_login_reads_waiting( world ):
    card_id = _ask( world ).json()[ "card_id" ]
    _answer( world, card_id, "yes" )
    body = _status( world, card_id ).json()
    assert ( body[ "state" ], body[ "code" ] ) == ( "waiting", None )
    assert body[ "job_kind" ] == "podcast" and body[ "scope_path" ] == "demo/io/tmp/summary.md"
    assert body[ "spent" ] is False and body[ "job_id" ] is None


@pytest.mark.parametrize( "value", [ "no", "neither" ] )
def test_a_no_and_a_neither_read_declined( world, value ):
    card_id = _ask( world ).json()[ "card_id" ]
    _answer( world, card_id, value )
    assert _status( world, card_id ).json()[ "state" ] == "declined"


def test_a_yes_on_an_api_key_reads_refused_api_key_yes( world ):
    card_id = _ask( world ).json()[ "card_id" ]
    _answer( world, card_id, "yes", method="api_key" )
    body = _status( world, card_id ).json()
    assert ( body[ "state" ], body[ "code" ] ) == ( "refused", "api_key_yes" )


def test_a_dismissed_card_reads_expired_swept_or_not( world ):
    card_id = _ask( world ).json()[ "card_id" ]
    card = world.cards.rows[ uuid.UUID( card_id ) ]
    card.state, card.response_value = "expired", { "source": "dismissed" }
    assert _status( world, card_id ).json()[ "state" ] == "expired"
    card.state, card.response_default = "delivered", None
    card.expires_at = NOW - timedelta( seconds=1 )
    assert _status( world, card_id ).json()[ "state" ] == "expired"


def test_a_spent_record_is_reported_beside_the_state( world ):
    card_id = _ask( world ).json()[ "card_id" ]
    Spent.rows[ uuid.UUID( card_id ) ] = SimpleNamespace( job_id="pg-12345678" )
    body = _status( world, card_id ).json()
    assert body[ "spent" ] is True and body[ "job_id" ] == "pg-12345678"


def test_an_unknown_card_and_an_old_podcast_card_are_no_card( world ):
    assert _refusal( _status( world, uuid.uuid4() ) ) == "no_card"
    old    = str( _old_card_for_the_same_file( world ).id )
    answer = _status( world, old )
    assert ( answer.status_code, _refusal( answer ) ) == ( 404, "no_card" )


def test_a_card_with_no_expiry_reports_none( world ):
    card_id = _ask( world ).json()[ "card_id" ]
    world.cards.rows[ uuid.UUID( card_id ) ].expires_at = None
    assert _status( world, card_id ).json()[ "expires_at" ] is None


# ---- the waiting-card query ----

def _compiled( job_kind ):
    session = MagicMock()
    NotificationRepository( session ).find_live_podcast_card( "approved_job", "demo/a.md", "abc", NOW, job_kind=job_kind )
    filters = session.query.return_value.filter.call_args.args
    return " ".join( str( f.compile( dialect=postgresql.dialect(), compile_kwargs={ "literal_binds": True } ) ) for f in filters ), len( filters )


def test_the_waiting_card_query_always_filters_on_the_job_kind():
    with_kind, count_with = _compiled( "podcast" )
    assert "'job_kind'" in with_kind and "'podcast'" in with_kind and "'approved_job'" in with_kind and count_with == 8


# ---- the assembled application ----

def test_the_assembled_application_serves_both_doors():
    from lupin_app.main import app
    verbs = { }
    for route in app.routes:
        path = getattr( route, "path", "" )
        if path.startswith( "/api/approved-jobs/" ): verbs[ path ] = set( route.methods )
    assert verbs == { "/api/approved-jobs/ask": { "POST" }, "/api/approved-jobs/card/{card_id}": { "GET" },
                      "/api/approved-jobs/from-viewer": { "POST" }, "/api/approved-jobs/from-viewer/check": { "GET" } }
