"""
Hold the outbound-network guard's state in one copy, however often a conftest loads.

The guard used to keep its state in `src/conftest.py` itself. That file is loaded twice
as two separate module objects. So `pytest_runtest_setup` recorded a test's
`allows_outbound_network` marker into one copy's dict. The installed socket patch
read a different dict that nothing wrote to. Every such marker was inert on a
whole-directory run. Also `outbound_attempts` recorded `<collection>` for every dial,
so the census could not name which test made it. The same test class errored when run with
the whole unit directory and passed when run from its own file.

Why the conftest loads twice is not established. One hypothesis was tested and rejected:
`src/` and `src/tests/unit/` both lack `__init__.py`, so their conftests might collide
on the module name "conftest". Adding the package marker changed nothing.

This module makes the cause irrelevant instead of removing it. A module under `cosa/` is
imported through the ordinary machinery and lives at one key in `sys.modules`. However
many times a conftest loads, every copy binds the same dict and the same list. This is
the same reasoning as `cosa.utils.tree_state`: one implementation, many callers, because
two copies of one contract drift.

`arm()` is idempotent for the same reason. A double-loaded conftest calling it twice
would otherwise wrap the socket patch around itself.

Venue: :7999-eligible. It uses no network of its own and mutates nothing outside this
process.
"""
import errno
import os
import socket
import traceback

from cosa.utils.testing_server import in_testing_server
from cosa.utils.unit_db_guard import is_unit_path


# THREE MODES, chosen by LUPIN_UNIT_NETWORK — see `src/conftest.py` for the full account of
# why `count` exists and why the escape hatch is a marker rather than an environment default.
#   off     — inert. Unset means off, except for a test or module under a unit-tier path, which is blocked (see dial_mode)
#   count           — record and ALLOW, printing a summary
#   block           — record and RAISE, naming the test, the address and the frames
NETWORK_MODE_RAW  = os.environ.get( "LUPIN_UNIT_NETWORK" )
NETWORK_MODE      = ( NETWORK_MODE_RAW or "off" ).strip().lower()
LOOPBACK_HOSTS    = { "127.0.0.1", "::1", "localhost", "0.0.0.0", "" }

outbound_attempts = []                         # (test id, address, formatted frames)
current_test      = { "id": "<collection>", "exempt": False }

_real_socket_connect    = socket.socket.connect
_real_socket_connect_ex = socket.socket.connect_ex
_armed                  = False

path_state = { "unit": False, "seen_unit": False }


def set_current_path( path ):
    """
    Record whether the test or module in flight belongs to a unit tier.

    Requires:
        - path is the absolute path of what is being collected or run

    Ensures:
        - mutates the module's own dict, and remembers that a unit path was ever seen
    """
    path_state[ "unit" ]      = is_unit_path( path )
    path_state[ "seen_unit" ] = path_state[ "seen_unit" ] or path_state[ "unit" ]


def _resolve( unit ):
    """Return the chosen mode, or block for a unit path when nobody set the variable."""
    return "block" if NETWORK_MODE_RAW is None and unit else NETWORK_MODE


def dial_mode():
    """
    Say how to treat a dial made now.

    Ensures:
        - an explicit LUPIN_UNIT_NETWORK wins, off included, so that is the opt-out
        - unset, a unit-tier path in flight is blocked and anything else is off
    """
    return _resolve( path_state[ "unit" ] )


def run_mode():
    """
    Say how to report and judge the whole run.

    Ensures:
        - as dial_mode, but block once any unit-tier path was seen, here or in a worker
    """
    return _resolve( path_state[ "seen_unit" ] )


LIVE_SERVER_PORTS = frozenset( { 7999, 8000, 8001 } )   # dev server, test server, arbiter
live_refusals     = []                                  # (test id, address, formatted frames)


class LiveServerRefused( ConnectionRefusedError ):
    """
    A unit test's dial to a running fleet server, refused before it left the process.

    It is the socket's own "nothing is listening" error, so code that survives a server being down survives this too.
    """


def is_live_server( address ):
    """
    Say whether a connect address is one of the fleet's running servers on this host.

    Ensures:
        - True for a local address on a port in LIVE_SERVER_PORTS
        - False for every other port, so a throwaway server on its own port is untouched
        - False for port 7999 inside the testing server, which listens there in its own container
    """
    if not ( isinstance( address, tuple ) and len( address ) > 1 and address[ 1 ] in LIVE_SERVER_PORTS and is_loopback( address ) ):
        return False
    return not ( address[ 1 ] == 7999 and in_testing_server() )


def live_summary_lines():
    """
    Report the refused live-server dials, one line per test and port, the zero case included.

    Ensures:
        - the first line gives the number of attempts
        - empty when the guard is off
    """
    mode = run_mode()
    if mode not in ( "count", "block" ): return []
    verb  = "refused" if mode == "block" else "seen"
    lines = [ f"[unit-network:{mode}] live-server connections {verb}: {len( live_refusals )}" ]
    for test_id, port in sorted( { ( test_id, address[ 1 ] ) for test_id, address, _ in live_refusals } ):
        lines.append( f"  {test_id} -> port {port}" )
    return lines


def is_loopback( address ):
    """
    Say whether a connect address is local, so only routed dials are guarded.

    Ensures:
        - returns True for anything that is not a routed address, so AF_UNIX and
          in-process transports are never touched
        - returns True for loopback: TestClient and the real-socket arms in
          test_model_server_liveness.py bind 127.0.0.1, and a guard that
          breaks legitimate tests gets switched off, which is worse than no guard
        - returns True for "0.0.0.0" and "": on Linux a connect to the wildcard address
          reaches this host (the peer reads 127.0.0.1), so they are local, not routed
    """
    if not isinstance( address, tuple ) or not address:
        return True
    host = address[ 0 ]
    if host in LOOPBACK_HOSTS:
        return True
    return isinstance( host, str ) and host.startswith( "127." )


def caller_frames():
    """Return the repo frames beneath the connect, so a report names the caller, not the library."""
    frames = [ f for f in traceback.extract_stack()[ :-2 ]
               if "/site-packages/" not in f.filename and "/lib/python" not in f.filename ]
    return [ f"{f.filename}:{f.lineno} in {f.name}" for f in frames[ -6: ] ]


def set_current_test( node_id, exempt ):
    """
    Record which test is in flight and whether it declared the marker.

    Mutates the module's own dict in place rather than rebinding it. A rebind would give
    a caller holding `from ... import current_test` a stale object, which brings back
    the two-copies defect this module exists to remove.
    """
    current_test[ "id" ]     = node_id
    current_test[ "exempt" ] = exempt


def worker_records():
    """
    Give an xdist worker's two records in a form its channel to the controller can carry.

    Ensures:
        - returns a dict holding copies of both dial lists, and whether a unit path was seen
    """
    return { "outbound": list( outbound_attempts ), "live": list( live_refusals ), "seen_unit": path_state[ "seen_unit" ] }


def take_worker_records( records ):
    """
    Add a finished xdist worker's records to this process's two lists.

    Requires:
        - records is what worker_records returned, or an empty dict for a worker that crashed first
    """
    path_state[ "seen_unit" ] = path_state[ "seen_unit" ] or records.get( "seen_unit", False )
    for target, key in ( ( outbound_attempts, "outbound" ), ( live_refusals, "live" ) ):
        target.extend( ( test_id, tuple( address ), list( frames ) ) for test_id, address, frames in records.get( key, [ ] ) )


def network_guard( real, returns_errno=False ):
    """
    Wrap a socket method so a guarded dial is recorded, and refused in block mode.

    Requires:
        - real is the unpatched socket method
        - returns_errno is True when real is connect_ex, which reports failure as a number

    Ensures:
        - a dial to a live fleet server never reaches real in block mode, and no marker exempts it
        - a routed dial from a non-exempt test raises RuntimeError in block mode
    """
    def wrapper( self, address, *args, **kwargs ):
        mode = dial_mode()
        if mode in ( "count", "block" ) and is_live_server( address ):
            live_refusals.append( ( current_test[ "id" ], address, caller_frames() ) )
            if mode == "block":
                if returns_errno: return errno.ECONNREFUSED
                raise LiveServerRefused( errno.ECONNREFUSED,
                    f"LIVE SERVER REFUSED in a unit test (row a268d43a): {current_test[ 'id' ]} dialled {address}. "
                    f"Use a fake client or a TestClient, or serve from your own port." )
        if mode in ( "count", "block" ) and not is_loopback( address ) \
           and not current_test[ "exempt" ]:
            frames = caller_frames()
            outbound_attempts.append( ( current_test[ "id" ], address, frames ) )
            if mode == "block":
                raise RuntimeError(
                    f"OUTBOUND NETWORK BLOCKED in a unit test (row 7c84b8b8).\n"
                    f"  test    : {current_test[ 'id' ]}\n"
                    f"  address : {address}\n"
                    f"  from    :\n    " + "\n    ".join( frames ) + "\n"
                    f"  A unit test that dials out passes or fails on whether a server "
                    f"happened to be up. Inject the seam, or mark the test with "
                    f"@pytest.mark.allows_outbound_network if it genuinely needs the network."
                )
        return real( self, address, *args, **kwargs )
    return wrapper


def arm():
    """
    Install the socket patches, at most once per process.

    Requires:
        - nothing; safe to call from a conftest that is loaded more than once.

    Ensures:
        - patches unless the mode was set to something other than count or block; an unset run
          is patched and guards only unit-tier paths, so other tiers keep the network
        - is idempotent: a second call is a no-op. Without that, a double-loaded conftest
          wraps the guard around itself, every dial is recorded twice, and the block-mode
          summary reports a count nobody could reconcile against the run
        - returns True when this call did the arming, False when it was already armed,
          so a test can assert the second call was a no-op rather than infer it

    Call it at import, not in a fixture. A dial-out can sit in a
    `@pytest.mark.skipif( not _mistral_reachable(), ... )` argument, which Python
    evaluates at collection, before any fixture exists to catch it.
    """
    global _armed
    if _armed or ( NETWORK_MODE_RAW is not None and NETWORK_MODE not in ( "count", "block" ) ):
        return False
    socket.socket.connect    = network_guard( _real_socket_connect )
    socket.socket.connect_ex = network_guard( _real_socket_connect_ex, returns_errno=True )
    _armed = True
    return True
