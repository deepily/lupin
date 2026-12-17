"""
Speech cannot claim another user's session, and server-wide session routes need an admin.

Two routes act on every session at once: the cleanup and the single-session policy. Both took any
signed-in user, so `max_age_hours=0` let a plain user drop every live session.

A speech request registered the session id it named to its caller before checking anything. A user
who knew another session's id could claim it, then read it, speak into it and disconnect it.

The requests go through the assembled app with a real WebSocketManager. The speech streamers are
replaced, so no test reaches a speech provider.

Venue: :7999 (in-process TestClient, a private manager, no server and no database).
"""

import sys
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from cosa.rest import auth, auth_middleware
from cosa.rest.routers import speech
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


@pytest.mark.parametrize( "door", DOORS )
def test_an_audio_socket_that_signs_in_may_speak_as_every_client_does( world, door, monkeypatch ):
    async def verify( token ): return ALICE
    monkeypatch.setattr( auth, "verify_token", verify )

    with TestClient( main.app ).websocket_connect( "/ws/audio/cc-audio-1" ) as socket:
        assert socket.receive_json()[ "type" ] == "audio_streaming_status"
        assert world.speak( door, "cc-audio-1", ALICE ).status_code == 404
        socket.send_json( { "type": "auth_request", "token": "Bearer t", "session_id": "cc-audio-1" } )
        assert socket.receive_json()[ "type" ] == "auth_success"
        assert world.speak( door, "cc-audio-1", ALICE ).status_code == 200
        assert world.speak( door, "cc-audio-1", BOB ).status_code == 404
