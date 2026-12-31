"""
Speech cannot claim another user's session, and server-wide session routes need an admin.

Two routes act on every session at once: the cleanup and the single-session policy. Both took any
signed-in user, so `max_age_hours=0` let a plain user drop every live session.

A speech request registered the session id it named to its caller before checking anything. A user
who knew another session's id could claim it, then read it, speak into it and disconnect it.

A page's audio socket connects a moment before it signs in. Speech asked for in that moment waits
for the sign-in, at most three seconds, so a spoken notification is not lost after a reconnect.

The requests go through the assembled app with a real WebSocketManager. The speech streamers are
replaced, so no test reaches a speech provider.

Venue: :7999 (in-process TestClient, a private manager, no server and no database).
"""

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from anyio.from_thread import start_blocking_portal
from fastapi.testclient import TestClient

from cosa.rest import auth, auth_middleware
from cosa.rest.routers import speech, websocket as websocket_router
from cosa.rest.websocket_manager import WebSocketManager
import lupin_app
from lupin_app import main

ALICE     = { "uid": "uid-alice", "email": "alice@example.com", "roles": [ "user" ] }
BOB       = { "uid": "uid-bob",   "email": "bob@example.com",   "roles": [ "user" ] }
ADMIN     = { "uid": "uid-admin", "email": "admin@example.com", "roles": [ "admin" ] }

ALICES    = "wise penguin"
BOBS      = "happy cat"
OWNERLESS = "quiet otter"
UNKNOWN   = "absent badger"

EVERYONES = { ALICES, BOBS, OWNERLESS }
CLEANUP   = "/api/websocket-sessions/cleanup"
POLICY    = "/api/websocket-sessions/single-session-policy"
DOORS     = [ "/api/get-speech", "/api/get-speech-elevenlabs" ]


class World:
    """
    The assembled app over a private manager.

    Ensures:
        - call( method, path, user ) sends one request as that user, or as nobody for None
    """

    def __init__( self, manager, monkeypatch ):
        self.manager     = manager
        self.monkeypatch = monkeypatch

    def call( self, method, path, user, **kwargs ):
        # Two functions are named get_current_user: the plain routes use one, require_admin the other.
        for dependency in ( auth.get_current_user, auth_middleware.get_current_user ):
            if user is None: self.monkeypatch.delitem( main.app.dependency_overrides, dependency, raising=False )
            else:            self.monkeypatch.setitem( main.app.dependency_overrides, dependency, lambda: user )
        return TestClient( main.app ).request( method, path, **kwargs )

    def speak( self, door, session_id, user ):
        return self.call( "POST", door, user, json={ "session_id": session_id, "text": "hello" } )


@pytest.fixture
def world( monkeypatch ):
    """
    Build a world with one session each for Alice and Bob, and one with no owner.

    Ensures:
        - the app's manager, tasks and dependency overrides are put back when the test ends
    """
    manager = WebSocketManager()
    manager.connect( MagicMock(), ALICES, ALICE[ "uid" ] )
    manager.connect( MagicMock(), BOBS, BOB[ "uid" ] )
    manager.connect( MagicMock(), OWNERLESS )               # an audio socket that has not signed in yet
    assert set( manager.active_connections ) == EVERYONES

    async def stream( *args, **kwargs ): pass

    # The suite's conftest takes the main module out of reach for each test, and the routes import it by name.
    monkeypatch.setitem( sys.modules, "lupin_app.main", main )
    monkeypatch.setattr( lupin_app, "main", main, raising=False )
    monkeypatch.setattr( main, "websocket_manager", manager )
    monkeypatch.setattr( main, "active_tasks", { } )
    monkeypatch.setattr( speech, "stream_tts_hybrid", stream )
    monkeypatch.setattr( speech, "stream_tts_elevenlabs", stream )
    monkeypatch.setattr( speech, "in_testing_server", lambda: False )
    monkeypatch.setattr( speech, "SIGN_IN_CHECK_SECONDS", 0.01, raising=False )
    return World( manager, monkeypatch )


# ---- cleanup: admin only ----

@pytest.mark.parametrize( "age", [ "0", "-1", "24" ] )
def test_a_plain_user_cannot_clean_up_sessions( world, age ):
    response = world.call( "POST", f"{CLEANUP}?max_age_hours={age}", BOB )

    assert response.status_code == 403
    assert set( world.manager.active_connections ) == EVERYONES


def test_a_caller_who_is_not_signed_in_cannot_clean_up_sessions( world ):
    assert world.call( "POST", f"{CLEANUP}?max_age_hours=0", None ).status_code == 401
    assert set( world.manager.active_connections ) == EVERYONES


def test_an_admin_cleans_up_every_session_with_an_age_of_zero( world ):
    response = world.call( "POST", f"{CLEANUP}?max_age_hours=0", ADMIN )

    assert response.status_code == 200
    assert ( response.json()[ "sessions_cleaned" ], response.json()[ "max_age_hours" ] ) == ( 3, 0 )
    assert world.manager.active_connections == { }


def test_the_cleanup_age_is_24_hours_when_none_is_given( world ):
    response = world.call( "POST", CLEANUP, ADMIN )

    assert ( response.json()[ "sessions_cleaned" ], response.json()[ "max_age_hours" ] ) == ( 0, 24 )
    assert set( world.manager.active_connections ) == EVERYONES


def test_a_negative_cleanup_age_is_refused( world ):
    assert world.call( "POST", f"{CLEANUP}?max_age_hours=-1", ADMIN ).status_code == 422
    assert set( world.manager.active_connections ) == EVERYONES


# ---- the single-session policy: admin only ----

def test_a_plain_user_cannot_change_the_single_session_policy( world ):
    before = world.manager.single_session_per_user

    assert world.call( "PUT", f"{POLICY}?enabled={not before}", BOB ).status_code == 403
    assert world.call( "PUT", f"{POLICY}?enabled={not before}", None ).status_code == 401
    assert world.manager.single_session_per_user is before


def test_an_admin_changes_the_single_session_policy( world ):
    for enabled in ( True, False ):
        response = world.call( "PUT", f"{POLICY}?enabled={enabled}", ADMIN )
        assert response.status_code == 200
        assert response.json()[ "single_session_policy" ] is enabled
        assert world.manager.single_session_per_user is enabled


@pytest.mark.parametrize( "method,path", [ ( "post", CLEANUP ), ( "put", POLICY ) ] )
def test_the_api_description_declares_the_refusals( method, path ):
    declared = main.app.openapi()[ "paths" ][ path ][ method ][ "responses" ]

    assert { "401", "403" } <= set( declared )


# ---- speech: only into a session of your own ----

@pytest.mark.parametrize( "door", DOORS )
def test_a_user_speaks_into_their_own_session( world, door ):
    response = world.speak( door, ALICES, ALICE )

    assert response.status_code == 200, response.text
    assert set( main.active_tasks ) == { ALICES }
    assert world.manager.session_to_user[ ALICES ] == ALICE[ "uid" ]


@pytest.mark.parametrize( "door", DOORS )
@pytest.mark.parametrize( "user", [ BOB, ADMIN ], ids=[ "plain user", "admin" ] )
def test_nobody_speaks_into_or_claims_another_users_session( world, door, user ):
    response = world.speak( door, ALICES, user )

    assert response.status_code == 404
    assert main.active_tasks == { }
    assert world.manager.session_to_user[ ALICES ] == ALICE[ "uid" ]
    assert ALICES not in world.manager.user_sessions.get( user[ "uid" ], [] )


@pytest.mark.parametrize( "door", DOORS )
def test_a_refused_speech_request_does_not_open_the_session_to_a_disconnect( world, door ):
    world.speak( door, ALICES, BOB )

    assert world.call( "GET", f"/api/websocket-sessions/{ALICES}", BOB ).status_code == 404
    assert world.call( "DELETE", f"/api/websocket-sessions/{ALICES}", BOB ).status_code == 404
    assert ALICES in world.manager.active_connections


@pytest.mark.parametrize( "door", DOORS )
@pytest.mark.parametrize( "session_id", [ OWNERLESS, UNKNOWN ] )
def test_naming_a_session_with_no_owner_does_not_claim_it( world, door, session_id ):
    assert world.speak( door, session_id, BOB ).status_code == 404
    assert session_id not in world.manager.session_to_user
    assert world.manager.user_sessions[ BOB[ "uid" ] ] == [ BOBS ]


@pytest.mark.parametrize( "door", DOORS )
def test_another_users_session_and_an_unknown_one_answer_a_speech_request_alike( world, door ):
    theirs  = world.speak( door, ALICES, BOB )
    unknown = world.speak( door, UNKNOWN, BOB )

    assert ( theirs.status_code, theirs.content ) == ( unknown.status_code, unknown.content )


# ---- speech asked for before the socket has signed in ----

AUDIO     = "cc-audio-1"
QUEUE     = "cc-queue-1"
PEOPLE    = { "token-alice": ALICE, "token-bob": BOB }


@pytest.fixture
def page( world, monkeypatch ):
    """
    A page's sockets and requests, all on one event loop as on a real server.

    Ensures:
        - socket( path ) opens a WebSocket, and speak( door, user ) posts from another thread
        - asked is set once a speech request has reached the session check
        - a started stream sends one audio frame to the session's own socket
    """
    async def verify( token ): return PEOPLE[ token ]

    async def stream( session_id, *args, **kwargs ):
        await world.manager.active_connections[ session_id ].send_bytes( b"spoken" )

    asked        = threading.Event()
    is_connected = world.manager.is_connected

    def noted_is_connected( session_id ):
        asked.set()
        return is_connected( session_id )

    monkeypatch.setattr( auth, "verify_token", verify )
    monkeypatch.setattr( speech, "stream_tts_hybrid", stream )
    monkeypatch.setattr( speech, "stream_tts_elevenlabs", stream )
    monkeypatch.setattr( speech, "SIGN_IN_CHECK_SECONDS", 0.2, raising=False )
    monkeypatch.setattr( websocket_router, "_compute_undelivered_count", lambda user_id: 0 )
    monkeypatch.setattr( world.manager, "is_connected", noted_is_connected )

    with start_blocking_portal() as portal, ThreadPoolExecutor( 1 ) as pool:
        client        = TestClient( main.app )
        client.portal = portal

        class Page:
            def socket( self, path ): return client.websocket_connect( path )

            def run( self, function, *args ): return portal.call( function, *args )

            def notify( self, user ):
                data = { "notification": { "message": "hello" } }
                assert portal.call( world.manager.emit_to_user, user[ "uid" ], "notification_queue_update", data )

            def speak( self, door, user ):
                monkeypatch.setitem( main.app.dependency_overrides, auth.get_current_user, lambda: user )
                reply = pool.submit( client.post, door, json={ "session_id": AUDIO, "text": "hello" } )
                assert asked.wait( 5 ), "the speech request never reached the session check"
                return reply

        yield Page()


def _sign_in( socket, session_id, token="token-alice", **fields ):
    socket.send_json( { "type": "auth_request", "token": token, "session_id": session_id, **fields } )
    assert socket.receive_json()[ "type" ] == "auth_success"


@pytest.mark.parametrize( "door", DOORS )
def test_speech_asked_for_before_the_audio_socket_signs_in_is_played( world, page, door ):
    with page.socket( f"/ws/audio/{AUDIO}" ) as audio:
        assert audio.receive_json()[ "type" ] == "audio_streaming_status"
        reply = page.speak( door, ALICE )
        assert AUDIO not in world.manager.session_to_user
        _sign_in( audio, AUDIO )

        assert reply.result( 5 ).status_code == 200
        assert audio.receive_bytes() == b"spoken"


def test_after_a_server_bounce_a_notification_that_beats_the_audio_sign_in_is_played( world, page ):
    with page.socket( f"/ws/audio/{AUDIO}" ) as audio, page.socket( f"/ws/queue/{QUEUE}" ) as queue:
        assert audio.receive_json()[ "type" ] == "audio_streaming_status"
        _sign_in( queue, QUEUE, subscribed_events=[ "notification_queue_update" ] )
        assert queue.receive_json()[ "type" ] == "connect"
        page.notify( ALICE )
        assert queue.receive_json()[ "type" ] == "notification_queue_update"

        reply = page.speak( "/api/get-speech-elevenlabs", ALICE )
        _sign_in( audio, AUDIO )

        assert reply.result( 5 ).status_code == 200
        assert audio.receive_bytes() == b"spoken"


def test_speech_waits_through_a_page_replacing_its_refused_audio_socket( world, page ):
    with page.socket( f"/ws/audio/{AUDIO}" ) as refused:
        assert refused.receive_json()[ "type" ] == "audio_streaming_status"
        refused.send_json( { "type": "auth_request", "token": "token-expired", "session_id": AUDIO } )
        assert refused.receive_json()[ "type" ] == "auth_error"
        reply = page.speak( "/api/get-speech-elevenlabs", ALICE )
    with page.socket( f"/ws/audio/{AUDIO}" ) as audio:
        assert audio.receive_json()[ "type" ] == "audio_streaming_status"
        _sign_in( audio, AUDIO )

        assert reply.result( 5 ).status_code == 200
        assert audio.receive_bytes() == b"spoken"


def test_speech_is_refused_when_somebody_else_signs_the_waiting_socket_in( world, page ):
    with page.socket( f"/ws/audio/{AUDIO}" ) as audio:
        assert audio.receive_json()[ "type" ] == "audio_streaming_status"
        reply = page.speak( "/api/get-speech-elevenlabs", ALICE )
        _sign_in( audio, AUDIO, token="token-bob" )

        assert reply.result( 5 ).status_code == 404
        assert world.manager.session_to_user[ AUDIO ] == BOB[ "uid" ]
        assert AUDIO not in world.manager.user_sessions[ ALICE[ "uid" ] ]


def test_the_wait_for_a_sign_in_is_three_seconds_checked_a_few_times_a_second():
    assert speech.SIGN_IN_CHECKS * speech.SIGN_IN_CHECK_SECONDS == pytest.approx( 3 )
    assert 0.1 <= speech.SIGN_IN_CHECK_SECONDS <= 0.5


@pytest.mark.parametrize( "door", DOORS )
def test_only_a_connected_session_with_no_owner_is_waited_for( world, door, monkeypatch ):
    monkeypatch.setattr( speech, "SIGN_IN_CHECKS", 4, raising=False )
    monkeypatch.setattr( speech, "SIGN_IN_CHECK_SECONDS", 0.25, raising=False )
    took = { }
    for session_id in ( OWNERLESS, UNKNOWN, ALICES, BOBS ):
        started = time.monotonic()
        status  = world.speak( door, session_id, BOB ).status_code
        took[ session_id ] = ( status, time.monotonic() - started > 0.9 )

    assert took == { OWNERLESS: ( 404, True ), UNKNOWN: ( 404, False ), ALICES: ( 404, False ), BOBS: ( 200, False ) }
