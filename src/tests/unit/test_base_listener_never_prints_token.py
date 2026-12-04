"""
The proxy listener never prints the bearer token it signs in with.

An accepted connect used to print the whole token in its banner. Anyone who could read the
console, a journal or a transcript could then act as the account until the token expired.
"""

import asyncio
import inspect
import json

import cosa.agents.utils.proxy_agents.base_listener as base_listener
from cosa.agents.utils.proxy_agents.base_listener import BaseWebSocketListener

SENTINEL_JWT = "".join( [ "sentinel", "-jwt-", "7f3c9a" ] )


class _FakeSocket:
    """
    A server that accepts the sign-in and then closes.

    Ensures:
        - recv() answers one auth_success shaped like the server's, which carries no token
        - iterating yields nothing, so the receive loop ends at once
        - every sent frame is kept in `sent`
    """

    def __init__( self ):
        self.sent = []

    async def __aenter__( self ):
        return self

    async def __aexit__( self, *exc ):
        return False

    async def send( self, frame ):
        self.sent.append( frame )

    async def recv( self ):
        return json.dumps( { "type": "auth_success", "user_id": "user-1", "session_id": "test proxy" } )

    def __aiter__( self ):
        return self

    async def __anext__( self ):
        raise StopAsyncIteration


def _accepted_connect( monkeypatch, capsys, debug ):
    """
    Run one accepted connect against the fake server and return ( listener, socket, stdout ).

    Requires:
        - debug is a bool; True also turns on verbose, so the auth-response debug line runs
    """
    sock = _FakeSocket()
    monkeypatch.setattr( base_listener.websockets, "connect", lambda uri: sock )
    listener = BaseWebSocketListener(
        email             = "tester@example.com",
        password          = "".join( [ "fake", "-pass" ] ),
        session_id        = "test proxy",
        on_event          = None,
        subscribed_events = [ "*" ],
        debug             = debug,
        verbose           = debug,
    )
    monkeypatch.setattr( listener, "_login", lambda: SENTINEL_JWT )
    listener._running = True
    asyncio.run( listener._connect_and_listen() )
    return listener, sock, capsys.readouterr().out


def test_an_accepted_connect_prints_no_token( monkeypatch, capsys ):
    listener, sock, out = _accepted_connect( monkeypatch, capsys, debug=False )
    assert listener.is_connected                           # the connect was accepted, so the banner ran
    assert "Authenticated" in out
    assert SENTINEL_JWT in sock.sent[ 0 ]                  # the token did go to the server
    assert SENTINEL_JWT not in out


def test_a_debug_connect_prints_no_token( monkeypatch, capsys ):
    listener, sock, out = _accepted_connect( monkeypatch, capsys, debug=True )
    assert "Auth response" in out                          # the debug line ran
    assert SENTINEL_JWT not in out


def test_the_banner_keeps_the_address( monkeypatch, capsys ):
    _, _, out = _accepted_connect( monkeypatch, capsys, debug=False )
    assert "tester@example.com" in out


def test_the_source_prints_no_token():
    source = inspect.getsource( BaseWebSocketListener )
    printed = [ line for line in source.splitlines() if "print(" in line and "_token" in line ]
    assert printed == []
