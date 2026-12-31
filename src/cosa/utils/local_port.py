"""
Ask whether a TCP port on this host has a listener.

The reuse harness asks before it binds a server's port. The VM access helpers ask before they open a
tunnel, and again while they wait for the tunnel to come up.
"""
import socket

DEFAULT_TIMEOUT_SECONDS = 1.0


def port_is_free( port, host="127.0.0.1", timeout=DEFAULT_TIMEOUT_SECONDS ):
    """
    Say whether nothing on the host accepts a TCP connection on the port.

    Requires:
        - port is an int in 1..65535; timeout is a positive number of seconds

    Ensures:
        - returns False when a connection succeeds within timeout seconds
        - returns True when the connection is refused, times out or fails in any other way
    """
    with socket.socket( socket.AF_INET, socket.SOCK_STREAM ) as probe:
        probe.settimeout( timeout )
        try: return probe.connect_ex( ( host, port ) ) != 0
        except OSError: return True
