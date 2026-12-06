"""
Tests of cosa.utils.local_port, the shared "is anything listening on this port" probe.

Each test binds its own listener on an ephemeral loopback port, or stubs the socket, so no shared port is touched.
"""
import socket

from cosa.utils import local_port as lp


def test_a_listening_port_is_not_free_and_a_closed_one_is():
    server = socket.socket()
    server.bind( ( "127.0.0.1", 0 ) )
    server.listen( 1 )
    port = server.getsockname()[ 1 ]
    assert lp.port_is_free( port ) is False
    server.close()
    assert lp.port_is_free( port ) is True


def test_the_probe_uses_the_timeout_and_counts_a_socket_error_as_free( monkeypatch ):
    seen = []
    class Probe:
        """A socket whose connect fails at the OS level, recording the timeout it was given."""
        def __init__( self, *args ): pass
        def __enter__( self ): return self
        def __exit__( self, *args ): return False
        def settimeout( self, t ): seen.append( t )
        def connect_ex( self, address ): raise OSError( "unreachable" )
    monkeypatch.setattr( lp.socket, "socket", Probe )
    assert lp.port_is_free( 1, timeout=0.25 ) is True and seen == [ 0.25 ]
    assert lp.port_is_free( 1 ) is True and seen[ -1 ] == lp.DEFAULT_TIMEOUT_SECONDS
