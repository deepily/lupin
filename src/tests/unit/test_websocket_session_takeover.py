"""
A signed-in user cannot take over another user's live WebSocket session.

The server keeps one socket per session id. Any signed-in user could open the queue socket on
somebody else's id and receive their events. The audio socket did the same with no login at all.
The session list gave every id and its owner to any signed-in user.

An id that is connected under one user is now refused to everybody else, with close code 4005.
No `auth_error` comes first, because a client answers that with a token refresh or a sign-out.

The requests and sockets go through the assembled app with a real WebSocketManager.

Venue: :7999 (in-process TestClient, a private manager, no server and no database).
"""

import asyncio
import json
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.websockets import WebSocketDisconnect

from cosa.rest import auth, websocket_manager
from cosa.rest.routers import speech
from cosa.rest.routers import websocket as websocket_router
from lupin_app import main
from tests.unit import test_websocket_session_claims_and_admin_routes as claims
from tests.unit.test_websocket_session_claims_and_admin_routes import (  # noqa: F401 (page and world are fixtures)
    ADMIN, ALICE, ALICES, AUDIO, BOB, BOBS, DOORS, OWNERLESS, QUEUE, _sign_in, page, world
)

ADMINS   = "calm eagle"
LIST     = "/api/websocket-sessions"
TOKENS   = { "uid-alice": "token-alice", "uid-bob": "token-bob", "uid-admin": "token-admin" }
OTHERS   = pytest.mark.parametrize( "user", [ BOB, ADMIN ], ids=[ "plain user", "admin" ] )
SOCKETS  = pytest.mark.parametrize( "kind", [ "queue", "audio" ] )
EVENT    = "notification_queue_update"


@pytest.fixture( autouse=True )
def _admin_can_sign_in( monkeypatch ):
    monkeypatch.setitem( claims.PEOPLE, "token-admin", ADMIN )


def _path( kind, session_id ): return f"/ws/{kind}/{session_id}"


def _open( socket, kind ):
    """Read what the audio socket says before anybody signs in; the queue socket says nothing."""
    if kind == "audio": assert socket.receive_json()[ "type" ] == "audio_streaming_status"


def _ask( socket, session_id, user, **fields ):
    socket.send_json( { "type": "auth_request", "token": TOKENS[ user[ "uid" ] ], "session_id": session_id, **fields } )


def _refusal( socket ):
    """The close code and reason of a refused sign-in, which says nothing else before it."""
    with pytest.raises( WebSocketDisconnect ) as closed:
        pytest.fail( f"the sign-in was answered with {socket.receive_json()}" )
    return closed.value.code, closed.value.reason


# ---- another user's live session ----

@OTHERS
@SOCKETS
def test_another_users_live_session_is_refused_and_stays_theirs( world, page, kind, user ):
    with page.socket( _path( "queue", QUEUE ) ) as hers:
        _sign_in( hers, QUEUE, subscribed_events=[ EVENT ] )
        assert hers.receive_json()[ "type" ] == "connect"
        registered = world.manager.active_connections[ QUEUE ]

        with page.socket( _path( kind, QUEUE ) ) as theirs:
            _open( theirs, kind )
            _ask( theirs, QUEUE, user )
            assert _refusal( theirs ) == ( 4005, "session_id_in_use" )

        assert world.manager.active_connections[ QUEUE ] is registered
        assert world.manager.session_to_user[ QUEUE ] == ALICE[ "uid" ]
        assert QUEUE not in world.manager.user_sessions.get( user[ "uid" ], [] )
        page.notify( ALICE )
        assert hers.receive_json()[ "type" ] == EVENT, "her socket still works"


@OTHERS
def test_a_refusal_tells_nothing_about_who_holds_the_session( world, user ):
    with pytest.raises( websocket_manager.SessionHeldByAnotherUser ) as refusal:
        world.manager.connect( MagicMock(), ALICES, user[ "uid" ] )

    assert str( refusal.value ) == "session_id_in_use"


def test_a_caller_with_no_user_does_not_get_a_held_session( world ):
    with pytest.raises( websocket_manager.SessionHeldByAnotherUser ):
        world.manager.connect( MagicMock(), ALICES )

    assert world.manager.session_to_user[ ALICES ] == ALICE[ "uid" ]


def test_an_owner_left_behind_by_a_socket_that_is_gone_does_not_hold_the_id( world ):
    del world.manager.active_connections[ ALICES ]
    world.manager.connect( MagicMock(), ALICES, BOB[ "uid" ] )

    assert world.manager.session_to_user[ ALICES ] == BOB[ "uid" ]


def test_a_refused_audio_sign_in_ends_the_endpoint( world, monkeypatch ):
    """The socket is not read after its close; a second read would be a second sign-in."""
    async def verify( token ): return BOB
    monkeypatch.setattr( auth, "verify_token", verify )
    ask    = json.dumps( { "type": "auth_request", "token": "t", "session_id": ALICES } )
    socket = MagicMock( accept=AsyncMock(), close=AsyncMock(), send_json=AsyncMock(),
                        receive_text=AsyncMock( side_effect=[ ask, ask, WebSocketDisconnect( 1006 ) ] ) )
    asyncio.run( websocket_router.websocket_audio_endpoint( socket, ALICES ) )

    socket.close.assert_awaited_once_with( code=4005, reason="session_id_in_use" )
    assert socket.receive_text.await_count == 1


@SOCKETS
def test_a_session_whose_user_has_left_is_free( world, page, kind ):
    with page.socket( _path( kind, QUEUE ) ) as hers:
        _open( hers, kind )
        _sign_in( hers, QUEUE )
    with page.socket( _path( kind, QUEUE ) ) as his:
        _open( his, kind )
        _sign_in( his, QUEUE, token="token-bob" )
        assert world.manager.session_to_user[ QUEUE ] == BOB[ "uid" ]


@pytest.mark.parametrize( "policy", [ True, False ] )
def test_a_refusal_changes_nothing_under_the_single_session_policy( world, policy ):
    world.manager.single_session_per_user = policy
    with pytest.raises( websocket_manager.SessionHeldByAnotherUser ):
        world.manager.connect( MagicMock(), ALICES, BOB[ "uid" ] )

    assert { ALICES, BOBS } <= set( world.manager.active_connections ), "his own session is not closed either"


def test_a_signed_in_audio_socket_cannot_change_hands( world, page ):
    with page.socket( _path( "audio", AUDIO ) ) as audio:
        _open( audio, "audio" )
        _sign_in( audio, AUDIO )
        _ask( audio, AUDIO, BOB )
        assert _refusal( audio )[ 0 ] == 4005

    assert AUDIO not in world.manager.user_sessions.get( BOB[ "uid" ], [] )


# ---- the audio socket before it signs in ----

def test_an_audio_socket_that_has_not_signed_in_touches_nobodys_session( world, page ):
    speaking = MagicMock()
    main.active_tasks[ QUEUE ] = speaking
    with page.socket( _path( "queue", QUEUE ) ) as hers:
        _sign_in( hers, QUEUE, subscribed_events=[ EVENT ] )
        assert hers.receive_json()[ "type" ] == "connect"
        registered = world.manager.active_connections[ QUEUE ]

        with page.socket( _path( "audio", QUEUE ) ) as stranger:
            _open( stranger, "audio" )
            assert world.manager.active_connections[ QUEUE ] is registered
            page.notify( ALICE )
            assert hers.receive_json()[ "type" ] == EVENT

        assert world.manager.active_connections[ QUEUE ] is registered
        assert main.active_tasks == { QUEUE: speaking }
        speaking.cancel.assert_not_called()


def test_an_unsigned_audio_socket_is_registered_nowhere_and_leaves_nothing_behind( world, page ):
    before = set( world.manager.active_connections )
    with page.socket( _path( "audio", AUDIO ) ) as audio:
        _open( audio, "audio" )
        assert set( world.manager.active_connections ) == before
        assert list( world.manager.sockets_awaiting_sign_in.values() ) == [ AUDIO ]

    assert world.manager.sockets_awaiting_sign_in == { }
    assert AUDIO not in world.manager.session_to_user


@pytest.mark.parametrize( "asked", [ { }, { "subscribed_events": [ ] } ], ids=[ "no list", "empty list" ] )
def test_an_audio_socket_that_names_no_events_gets_the_audio_events_only( world, page, asked ):
    with page.socket( _path( "audio", AUDIO ) ) as audio:
        _open( audio, "audio" )
        _sign_in( audio, AUDIO, **asked )
        assert world.manager.session_subscriptions[ AUDIO ] == [ "audio_streaming_status", "audio_streaming_complete", "sys_ping" ]
        assert world.manager.sockets_awaiting_sign_in == { }


@pytest.mark.parametrize( "door", DOORS )
def test_a_stranger_waiting_on_her_session_does_not_slow_her_speech( world, page, door ):
    with page.socket( _path( "audio", AUDIO ) ) as hers, page.socket( _path( "audio", AUDIO ) ) as stranger:
        _open( hers, "audio" )
        _open( stranger, "audio" )
        _sign_in( hers, AUDIO )
        started = time.monotonic()
        assert page.speak( door, ALICE ).result( 5 ).status_code == 200
        assert time.monotonic() - started < speech.SIGN_IN_CHECKS * speech.SIGN_IN_CHECK_SECONDS / 2
        assert hers.receive_bytes() == b"spoken"


# ---- the same user again ----

@SOCKETS
def test_the_same_user_replaces_their_own_socket( world, page, kind ):
    with page.socket( _path( kind, QUEUE ) ) as first:
        _open( first, kind )
        _sign_in( first, QUEUE )
        old = world.manager.active_connections[ QUEUE ]
        with page.socket( _path( kind, QUEUE ) ) as second:
            _open( second, kind )
            _sign_in( second, QUEUE )
            new = world.manager.active_connections[ QUEUE ]
            assert new is not old
            first.close()
            second.send_json( { "type": "sys_ping" } )
            assert world.manager.active_connections[ QUEUE ] is new, "the old socket's end leaves the new one alone"


@SOCKETS
def test_the_same_user_replaces_a_socket_that_is_half_dead( world, page, kind ):
    half_dead = world.manager.active_connections[ ALICES ]        # a mock: it never answers and never closes
    with page.socket( _path( kind, ALICES ) ) as again:
        _open( again, kind )
        _sign_in( again, ALICES )
        assert world.manager.active_connections[ ALICES ] is not half_dead
        assert world.manager.user_sessions[ ALICE[ "uid" ] ] == [ ALICES ]


def test_an_audio_socket_may_reuse_the_queue_session_id_of_the_same_user( world, page ):
    with page.socket( _path( "queue", QUEUE ) ) as queue, page.socket( _path( "audio", QUEUE ) ) as audio:
        _sign_in( queue, QUEUE, client_type="mobile" )
        _open( audio, "audio" )
        _sign_in( audio, QUEUE )
        assert world.manager.session_to_user[ QUEUE ] == ALICE[ "uid" ]
        assert world.manager.session_client_types[ QUEUE ] == "mobile"


def test_the_audio_socket_does_not_close_the_queue_socket_under_the_single_session_policy( world, page ):
    world.manager.single_session_per_user = True
    with page.socket( _path( "queue", QUEUE ) ) as queue, page.socket( _path( "audio", AUDIO ) ) as audio:
        _sign_in( queue, QUEUE, token="token-admin" )
        _open( audio, "audio" )
        _sign_in( audio, AUDIO, token="token-admin" )
        assert { QUEUE, AUDIO } <= set( world.manager.active_connections )


# ---- two users at once ----

@SOCKETS
def test_two_users_racing_for_one_id_cannot_both_get_it( world, page, monkeypatch, kind ):
    verified = [ ]

    async def verify_together( token ):
        verified.append( token )
        while len( verified ) < 2: await asyncio.sleep( 0.01 )
        return claims.PEOPLE[ token ]

    monkeypatch.setattr( auth, "verify_token", verify_together )
    with page.socket( _path( kind, QUEUE ) ) as hers, page.socket( _path( kind, QUEUE ) ) as his:
        for socket, user in ( ( hers, ALICE ), ( his, BOB ) ):
            _open( socket, kind )
            _ask( socket, QUEUE, user )
        answers = { }
        for socket, user in ( ( hers, ALICE ), ( his, BOB ) ):
            try:                               answers[ user[ "uid" ] ] = socket.receive_json()[ "type" ]
            except WebSocketDisconnect as end: answers[ user[ "uid" ] ] = end.code

        assert sorted( map( str, answers.values() ) ) == [ "4005", "auth_success" ]
        assert answers[ world.manager.session_to_user[ QUEUE ] ] == "auth_success"


def test_the_check_and_the_registration_are_one_synchronous_step():
    assert not asyncio.iscoroutinefunction( websocket_manager.WebSocketManager.connect )


# ---- the session list ----

def _listed( world, user ):
    reply = world.call( "GET", LIST, user )
    assert reply.status_code == 200
    return reply.json()


def test_a_plain_user_sees_only_their_own_sessions( world ):
    world.manager.connect( MagicMock(), "brave lion", BOB[ "uid" ] )
    told = _listed( world, BOB )

    assert { session[ "session_id" ] for session in told[ "sessions" ] } == { BOBS, "brave lion" }
    assert ( told[ "total_sessions" ], told[ "unique_users" ], told[ "users_with_multiple_sessions" ] ) == ( 2, 1, 1 )
    assert { session[ "session_id" ] for session in _listed( world, ALICE )[ "sessions" ] } == { ALICES }


def test_an_admin_sees_every_session( world ):
    world.manager.connect( MagicMock(), ADMINS, ADMIN[ "uid" ] )
    told = _listed( world, ADMIN )

    assert { session[ "session_id" ] for session in told[ "sessions" ] } == { ALICES, BOBS, OWNERLESS, ADMINS }
    assert ( told[ "total_sessions" ], told[ "unique_users" ] ) == ( 4, 3 )


def test_a_caller_who_is_not_signed_in_sees_no_list( world ):
    assert world.call( "GET", LIST, None ).status_code == 401


# ---- a seat's listener ----

def test_a_message_for_a_seat_reaches_its_listener_whichever_account_it_uses( world, page ):
    """The listener signs in with the project's service account, and the sender is somebody else."""
    listener_id = "cc-listener-a1b2c3d4"
    with page.socket( _path( "queue", listener_id ) ) as listener:
        _sign_in( listener, listener_id, token="token-bob", subscribed_events=[ EVENT ] )
        assert listener.receive_json()[ "type" ] == "connect"
        world.manager.main_loop = page.run( asyncio.get_running_loop )
        sent = world.manager.emit_to_user_or_listener_sync( ALICE[ "uid" ], "a1b2c3d4", EVENT, { "notification": { "message": "hello" } } )
        assert sent[ "listener_delivered" ]
        assert listener.receive_json()[ "type" ] == EVENT
