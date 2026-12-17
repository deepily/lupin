"""
A seat's listener id belongs to the account the seat's bridge names, connected or not.

A listener is away for a few seconds at every server bounce. Any signed-in user could take its
`cc-listener-` id in that gap. The seat was then refused, and its messages went to the stranger while
the server reported them as delivered.

The owner is now read from the bridge's `user_id`, the account the listener signs in with. The AGY
inbox has no bridge, so its account is a configuration key. An owner nobody can name changes nothing,
because a seat that cannot be woken is as bad as a stolen one.

Venue: :7999 (in-process TestClient, a private manager, no server and no database).
"""

import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.websockets import WebSocketDisconnect

from cosa.config.configuration_manager import ConfigurationManager
from cosa.rest import websocket_manager
from cosa.rest.routers import websocket as websocket_router
from lupin_cli.agy_inbox import INBOX_TAG
from lupin_cli.claude_code.hooks.lib import session_bridge
from lupin_cli.claude_code.hooks.lib.cc_notification_listener import CCNotificationListener
from tests.unit.test_websocket_session_claims_and_admin_routes import (  # noqa: F401 (page and world are fixtures)
    ADMIN, ALICE, ALICES, BOB, QUEUE, _sign_in, page, world
)
from tests.unit.test_websocket_session_takeover import (  # noqa: F401 (_admin_can_sign_in is a fixture)
    EVENT, OTHERS, SOCKETS, _admin_can_sign_in, _ask, _open, _path, _refusal
)

SEAT     = "a1b2c3d4"
SEATS    = f"cc-listener-{SEAT}"
INBOX    = f"cc-listener-{INBOX_TAG}"
AGY_KEY  = "websocket agy listener account email"
IN_USE   = ( 4005, "session_id_in_use" )


@pytest.fixture
def bridges( tmp_path, monkeypatch ):
    """Write one seat's bridge file; call it with the fields, or with text for a broken file."""
    monkeypatch.setattr( session_bridge, "SESSION_DIR", tmp_path )

    def write( content, name="cc-4242.json", age=0 ):
        path = tmp_path / name
        if isinstance( content, dict ): content = json.dumps( { "stable_session_id": f"{SEAT}-1111-2222-3333-444444444444", **content } )
        path.write_text( content )
        os.utime( path, ( path.stat().st_mtime - age, ) * 2 )
    return write


def _connect( manager, session_id, user, **fields ):
    socket       = MagicMock()
    socket.close = AsyncMock()
    manager.connect( socket, session_id, user[ "uid" ], email=user.get( "email" ), **fields )
    return socket


def _deliver( page, world, tag=SEAT, user_id=None ):
    """Send a message to a listener as the server does, and return its account of the delivery."""
    world.manager.main_loop = page.run( asyncio.get_running_loop )
    return world.manager.emit_to_user_or_listener_sync( user_id, tag, EVENT, { "notification": { "message": "hello" } } )


# ---- a known owner ----

@OTHERS
@SOCKETS
def test_a_stranger_cannot_take_a_seats_id_while_the_seat_is_away( world, page, bridges, kind, user ):
    bridges( { "user_id": ALICE[ "uid" ] } )
    with page.socket( _path( kind, SEATS ) ) as theirs:
        _open( theirs, kind )
        _ask( theirs, SEATS, user )
        assert _refusal( theirs ) == IN_USE

    assert SEATS not in world.manager.active_connections
    with page.socket( _path( "queue", SEATS ) ) as seat:
        _sign_in( seat, SEATS )


def test_the_owner_gets_the_id_back_and_the_wrong_holder_is_closed( world, page, bridges ):
    with page.socket( _path( "queue", SEATS ) ) as stranger:
        _sign_in( stranger, SEATS, token="token-bob", subscribed_events=[ EVENT ] )      # before the seat has a bridge
        assert stranger.receive_json()[ "type" ] == "connect"
        bridges( { "user_id": ALICE[ "uid" ] } )
        assert not _deliver( page, world )[ "any_delivered" ], "the wrong holder is sent nothing"

        with page.socket( _path( "queue", SEATS ) ) as seat:
            _sign_in( seat, SEATS, subscribed_events=[ EVENT ] )
            assert seat.receive_json()[ "type" ] == "connect"
            assert _refusal( stranger ) == IN_USE
            assert _deliver( page, world )[ "listener_delivered" ]
            assert seat.receive_json()[ "type" ] == EVENT
            assert world.manager.session_to_user[ SEATS ] == ALICE[ "uid" ]
            assert SEATS not in world.manager.user_sessions.get( BOB[ "uid" ], [] )


def test_a_caller_with_no_user_is_not_the_owner( world, bridges ):
    bridges( { "user_id": ALICE[ "uid" ] } )
    with pytest.raises( websocket_manager.SessionHeldByAnotherUser ):
        world.manager.connect( MagicMock(), SEATS )


def test_the_newest_bridge_of_a_resumed_seat_decides( world, bridges ):
    bridges( { "user_id": BOB[ "uid" ] }, age=60 )
    bridges( { "user_id": ALICE[ "uid" ] }, name="cc-4343.json" )

    _connect( world.manager, SEATS, ALICE )
    with pytest.raises( websocket_manager.SessionHeldByAnotherUser ): _connect( world.manager, SEATS, BOB )


def test_a_listener_that_signed_in_as_the_owner_is_not_looked_up_again( world, page, bridges, monkeypatch ):
    bridges( { "user_id": ALICE[ "uid" ] } )
    _connect( world.manager, SEATS, ALICE )
    look_up = MagicMock( side_effect=AssertionError( "every message would scan the bridge folder" ) )
    monkeypatch.setattr( session_bridge, "find_session_by_id", look_up )

    assert world.manager.reachable_listener( SEAT ) == SEATS


def test_a_confirmed_owner_is_forgotten_when_the_socket_goes( world, bridges ):
    bridges( { "user_id": ALICE[ "uid" ] } )
    _connect( world.manager, SEATS, ALICE )
    world.manager.disconnect( SEATS )

    assert world.manager.confirmed_listeners == set()


# ---- an unknown owner ----

@pytest.mark.parametrize( "bridge", [ None, { }, { "user_id": "" }, { "session_ids": [ 7 ] }, "{ not json" ],
                          ids=[ "no bridge", "no user_id", "empty user_id", "malformed", "unreadable" ] )
def test_a_listener_with_an_unknown_owner_connects_as_before_and_is_logged_once( world, bridges, capsys, bridge ):
    if bridge is not None: bridges( bridge )
    _connect( world.manager, SEATS, BOB )

    assert world.manager.reachable_listener( SEAT ) == SEATS
    with pytest.raises( websocket_manager.SessionHeldByAnotherUser ): _connect( world.manager, SEATS, ALICE )
    said = [ line for line in capsys.readouterr().out.splitlines() if "owner is not known" in line ]
    assert len( said ) == 2 and all( SEATS in line for line in said ), "one line for each sign-in, none for a delivery"


def test_a_browser_session_never_reads_a_bridge( world, monkeypatch ):
    monkeypatch.setattr( session_bridge, "find_session_by_id", MagicMock( side_effect=AssertionError( "read" ) ) )
    _connect( world.manager, "brave lion", BOB )


# ---- the AGY inbox ----

def _pin( world, monkeypatch, email ):
    monkeypatch.setattr( world.manager, "agy_listener_email", email )


@pytest.fixture( autouse=True )
def _no_agy_account_unless_pinned( world, monkeypatch ):
    """
    Starts every test with no AGY listener account, whatever lupin-app.ini ships.

    Ensures:
        - a test that wants an account names it with _pin, so the shipped value never decides a result
    """
    _pin( world, monkeypatch, "" )


def test_the_agy_inbox_belongs_to_the_configured_account( world, monkeypatch ):
    _pin( world, monkeypatch, "Alice@Example.com" )
    alice, bob = ( { **user, "email": f"{name}@example.com" } for user, name in ( ( ALICE, "alice" ), ( BOB, "bob" ) ) )

    for stranger in ( bob, { **BOB, "email": None } ):
        with pytest.raises( websocket_manager.SessionHeldByAnotherUser ): _connect( world.manager, INBOX, stranger )
    _connect( world.manager, INBOX, alice )
    assert world.manager.reachable_listener( INBOX_TAG ) == INBOX


def test_a_message_for_the_agy_inbox_does_not_go_to_another_account( world, monkeypatch ):
    _connect( world.manager, INBOX, { **BOB, "email": "bob@example.com" } )
    assert world.manager.reachable_listener( INBOX_TAG ) == INBOX, "nobody is configured"

    _pin( world, monkeypatch, "alice@example.com" )
    assert world.manager.reachable_listener( INBOX_TAG ) is None


def test_the_configuration_key_exists_and_is_explained():
    assert ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ).exists( AGY_KEY )


# ---- what delivery reports ----

def test_nobody_connected_is_not_reachable( world, bridges ):
    assert world.manager.reachable_listener( SEAT ) is None


def test_the_senders_own_fan_out_is_not_a_delivery_to_a_listener_they_took( world, page, bridges ):
    _connect( world.manager, SEATS, BOB )
    bridges( { "user_id": ALICE[ "uid" ] } )
    sent = _deliver( page, world, user_id=BOB[ "uid" ] )

    assert ( sent[ "user_delivered" ], sent[ "listener_delivered" ] ) == ( True, False )


# ---- the seat's own side ----

def test_a_refused_listener_stamps_its_account_again_before_it_starts_over( monkeypatch ):
    """The bridge can hold an account the project no longer uses; the listener corrects it."""
    listener = CCNotificationListener( email="a@example.com", password="p", session_id_hash=SEAT, buffer_path="/nonexistent/b" )
    order    = [ ]
    for name in ( "_setup_logging", "_stamp_owner_user_id_on_bridge", "_print_stats", "_log", "_log_central" ):
        monkeypatch.setattr( listener, name, MagicMock() )
    monkeypatch.setattr( listener, "_stamp_user_id_on_bridge", lambda: order.append( "stamp" ) )

    async def exhausted( self ):
        order.append( "connect" )
        if order.count( "connect" ) == 2: self._running = False

    from lupin_cli.claude_code.hooks.lib import cc_notification_listener as module
    monkeypatch.setattr( module.BaseWebSocketListener, "run", exhausted )
    monkeypatch.setattr( module.asyncio, "sleep", AsyncMock() )
    asyncio.run( listener.run() )

    assert order == [ "stamp", "connect", "stamp", "connect" ]


# ---- a socket that no longer holds its id ----

def test_a_replaced_queue_socket_cannot_act_on_the_id_of_its_next_user( world, page ):
    with page.socket( _path( "queue", QUEUE ) ) as first:
        _sign_in( first, QUEUE )
        assert first.receive_json()[ "type" ] == "connect"
        with page.socket( _path( "queue", QUEUE ) ) as second: _sign_in( second, QUEUE )
        with page.socket( _path( "queue", QUEUE ) ) as admin:
            _sign_in( admin, QUEUE, token="token-admin", subscribed_events=[ EVENT ] )
            assert admin.receive_json()[ "type" ] == "connect"

            first.send_json( { "type": "update_subscriptions", "events": [ "sys_ping" ] } )
            assert _refusal( first ) == IN_USE
            assert world.manager.session_subscriptions[ QUEUE ] == [ EVENT ]
            assert world.manager.session_to_user[ QUEUE ] == ADMIN[ "uid" ]


def test_a_replaced_queue_socket_cannot_watch_a_transcript_as_an_admin( world, page, monkeypatch ):
    watch = AsyncMock()
    monkeypatch.setattr( websocket_router, "handle_cc_transcript_verb", watch )
    with page.socket( _path( "queue", QUEUE ) ) as first:
        _sign_in( first, QUEUE )
        assert first.receive_json()[ "type" ] == "connect"
        world.manager.disconnect( QUEUE )
        _connect( world.manager, QUEUE, ADMIN, roles=[ "admin" ] )
        first.send_json( { "type": "cc_transcript_watch", "cc_session_id": SEAT } )
        assert _refusal( first ) == IN_USE

    watch.assert_not_called()


@pytest.mark.parametrize( "failure", [ WebSocketDisconnect( 1006 ), RuntimeError( "gone" ) ], ids=[ "disconnect", "error" ] )
def test_a_queue_socket_that_dies_before_its_welcome_is_not_left_registered( world, monkeypatch, failure ):
    async def verify( token ): return ALICE
    monkeypatch.setattr( websocket_router, "_compute_undelivered_count", lambda user_id: 0 )
    monkeypatch.setattr( "cosa.rest.auth.verify_token", verify )
    socket = MagicMock( accept=AsyncMock(), close=AsyncMock( side_effect=failure ), send_json=AsyncMock( side_effect=failure ),
                        receive_json=AsyncMock( return_value={ "type": "auth_request", "token": "t", "session_id": QUEUE } ) )
    asyncio.run( websocket_router.websocket_queue_endpoint( socket, QUEUE ) )

    assert socket.send_json.await_count, "the welcome was tried"
    assert QUEUE not in world.manager.active_connections
    assert world.manager.user_sessions[ ALICE[ "uid" ] ] == [ ALICES ]
