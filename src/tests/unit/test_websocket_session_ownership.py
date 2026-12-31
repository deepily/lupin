"""
A plain user may read or disconnect only a WebSocket session of their own.

`DELETE /api/websocket-sessions/{session_id}` asked for a signed-in user and
nothing more, so any account could drop any other account's live session. The detail route
beside it, `GET /api/websocket-sessions/{session_id}`, told any account who owned a session.

The requests go through the assembled app, because a direct call skips the route table and
the dependencies. The manager is a real WebSocketManager, so ownership is what `connect`
records and not what a fake was told to answer.

Venue: :7999 (in-process TestClient, a private manager, no server and no database).
"""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from cosa.rest.auth import get_current_user
from cosa.rest.routers.websocket_admin import get_websocket_manager
from cosa.rest.websocket_manager import WebSocketManager
from lupin_app import main

ALICE     = { "uid": "uid-alice", "email": "alice@example.com", "roles": [ "user" ] }
BOB       = { "uid": "uid-bob",   "email": "bob@example.com",   "roles": [ "user" ] }
ADMIN     = { "uid": "uid-admin", "email": "admin@example.com", "roles": [ "admin" ] }
NO_ROLES  = { "uid": "uid-bob",   "email": "bob@example.com" }

ALICES    = "wise penguin"
BOBS      = "happy cat"
OWNERLESS = "quiet otter"
UNKNOWN   = "absent badger"


@pytest.fixture
def manager():
    """
    Build a manager holding one session each for Alice and Bob, and one with no owner.

    Ensures:
        - returns a real WebSocketManager that shares nothing with the app's own
    """
    made = WebSocketManager()
    made.connect( MagicMock(), ALICES, ALICE[ "uid" ] )
    made.connect( MagicMock(), BOBS, BOB[ "uid" ] )
    made.connect( MagicMock(), OWNERLESS )                  # an audio socket before its first speech request
    assert set( made.active_connections ) == { ALICES, BOBS, OWNERLESS }
    return made


@pytest.fixture
def send( manager, monkeypatch ):
    """
    Give a function that sends one request to the assembled app as a given user.

    Ensures:
        - the app's dependency overrides are put back when the test ends
    """
    def _send( method, session_id, user ):
        monkeypatch.setitem( main.app.dependency_overrides, get_websocket_manager, lambda: manager )
        monkeypatch.setitem( main.app.dependency_overrides, get_current_user, lambda: user )
        return TestClient( main.app ).request( method, f"/api/websocket-sessions/{session_id}" )
    return _send


def test_a_plain_user_disconnects_their_own_session( send, manager ):
    response = send( "DELETE", ALICES, ALICE )

    assert response.status_code == 200
    assert response.json()[ "session_id" ] == ALICES
    assert response.json()[ "status" ] == "disconnected"
    assert set( manager.active_connections ) == { BOBS, OWNERLESS }


@pytest.mark.parametrize( "user", [ BOB, NO_ROLES ], ids=[ "user role", "no roles" ] )
@pytest.mark.parametrize( "session_id", [ ALICES, OWNERLESS ] )
def test_a_plain_user_cannot_disconnect_a_session_that_is_not_theirs( send, manager, session_id, user ):
    response = send( "DELETE", session_id, user )

    assert response.status_code == 404
    assert set( manager.active_connections ) == { ALICES, BOBS, OWNERLESS }


@pytest.mark.parametrize( "session_id", [ ALICES, BOBS, OWNERLESS ] )
def test_an_admin_disconnects_any_session( send, manager, session_id ):
    response = send( "DELETE", session_id, ADMIN )

    assert response.status_code == 200
    assert set( manager.active_connections ) == { ALICES, BOBS, OWNERLESS } - { session_id }


def test_an_admin_gets_404_for_an_unknown_session( send, manager ):
    assert send( "DELETE", UNKNOWN, ADMIN ).status_code == 404
    assert send( "GET", UNKNOWN, ADMIN ).status_code == 404
    assert len( manager.active_connections ) == 3


@pytest.mark.parametrize( "method", [ "GET", "DELETE" ] )
def test_another_users_session_and_an_unknown_one_answer_alike( send, method ):
    theirs  = send( method, ALICES, BOB )
    unknown = send( method, UNKNOWN, BOB )

    assert theirs.status_code == 404
    assert ( theirs.status_code, theirs.content ) == ( unknown.status_code, unknown.content )
    assert theirs.headers.keys() == unknown.headers.keys()


def test_a_plain_user_reads_their_own_session( send ):
    response = send( "GET", ALICES, ALICE )

    assert response.status_code == 200
    assert ( response.json()[ "session_id" ], response.json()[ "user_id" ] ) == ( ALICES, ALICE[ "uid" ] )


@pytest.mark.parametrize( "session_id", [ ALICES, OWNERLESS ] )
def test_a_plain_user_cannot_read_a_session_that_is_not_theirs( send, session_id ):
    assert send( "GET", session_id, BOB ).status_code == 404


def test_an_admin_reads_any_session( send ):
    assert send( "GET", ALICES, ADMIN ).json()[ "user_id" ] == ALICE[ "uid" ]
    assert send( "GET", OWNERLESS, ADMIN ).json()[ "user_id" ] is None


@pytest.mark.parametrize( "method", [ "GET", "DELETE" ] )
def test_a_caller_who_is_not_signed_in_is_refused( manager, monkeypatch, method ):
    monkeypatch.setitem( main.app.dependency_overrides, get_websocket_manager, lambda: manager )

    assert TestClient( main.app ).request( method, f"/api/websocket-sessions/{ALICES}" ).status_code == 401
    assert ALICES in manager.active_connections
