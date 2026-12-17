"""
The harness's side of the seat wrapper: run one verb as the seat account.

What comes back is the seat's own output, so it is read under a size cap and only a clean exit counts.
A wrapper that exits with anything but 0 has not done what was asked, whatever it printed.
"""
import subprocess
import tempfile
import threading

from lupin_mcp.reuse_harness import built_files
from lupin_mcp.reuse_harness import errors as err

WRAPPER        = "/usr/local/lib/reuse-seat/seat_wrapper.py"
COMMAND        = ( "sudo", "-n", "-u", "lupin-seat", "/usr/bin/python3", "-I", WRAPPER )
EXIT_NOT_BUILT = 3
MIB            = 1024 * 1024
# The most each verb may write back. A bundle holds the repository's history, which packs to about 170 MiB (measured 16 December 2026).
LIMITS         = { "put-start" : 4096, "commits" : 512 * MIB, "transcript" : 256 * MIB, "stop-all" : 4096, "test" : 16 * MIB, "build" : built_files.MAX_BYTES + MIB }
SECONDS        = { "put-start" : 600, "commits" : 600, "transcript" : 600, "stop-all" : 120, "test" : 2400, "build" : 1500 }
TAIL           = 600


class NotBuilt( Exception ):
    """The wrapper ran and the client did not install or build."""


class SeatClient:
    """Runs the wrapper's verbs as the seat account."""

    def __init__( self, command=COMMAND, popen=subprocess.Popen, limits=None, seconds=None ):
        """
        Remember how to reach the wrapper.

        Requires:
            - command is the argument list that runs the wrapper up to its verb
            - popen has the signature of subprocess.Popen

        Ensures:
            - nothing is run yet; the size and time limits default to the module's tables
        """
        self.command = tuple( command )
        self.popen   = popen
        self.limits  = LIMITS if limits is None else limits
        self.seconds = SECONDS if seconds is None else seconds

    def call( self, verb, arguments=(), data=b"" ):
        """
        Run one verb and return the bytes it wrote.

        Requires:
            - verb is a key of limits and seconds; arguments are strings; data is bytes for the verb's input

        Ensures:
            - returns the output only when the wrapper exited 0 and wrote at most the verb's limit
            - a wrapper still running after the verb's seconds is killed, and then every process of the account is stopped

        Raises:
            - HarnessError OUTPUT_TOO_BIG when it writes more than the limit; the account's processes are stopped first
            - NotBuilt when it exits 3, which build uses for a client that did not build
            - HarnessError SEAT_WRAPPER for any other exit, or when it cannot be started or runs out of time
        """
        limit = self.limits[ verb ]
        with tempfile.TemporaryFile() as errors:
            try:
                child = self.popen( [ *self.command, verb, *arguments ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors )
            except OSError as error:
                raise err.HarnessError( err.SEAT_WRAPPER, f"{verb}: the wrapper could not be started: {error}" ) from error
            fired = threading.Event()
            timer = threading.Timer( self.seconds[ verb ], lambda: ( fired.set(), child.kill() ) )
            timer.start()
            try:
                self._send( child, data )
                output = child.stdout.read( limit + 1 )
                if len( output ) > limit:
                    child.kill()
                    child.wait()
                    self._stop_what_the_kill_missed( verb )
                    raise err.HarnessError( err.OUTPUT_TOO_BIG, f"{verb} wrote more than {limit} bytes" )
                code = child.wait()
            finally:
                timer.cancel()
                child.stdout.close()
            end = errors.seek( 0, 2 )
            errors.seek( max( 0, end - TAIL ) )
            why = errors.read().decode( "utf-8", "replace" ).strip()
        if fired.is_set():
            self._stop_what_the_kill_missed( verb )
            raise err.HarnessError( err.SEAT_WRAPPER, f"{verb} ran past {self.seconds[ verb ]} seconds and was killed" )
        if code == EXIT_NOT_BUILT and verb == "build": raise NotBuilt( why )
        if code != 0: raise err.HarnessError( err.SEAT_WRAPPER, f"{verb} answered {code}: {why}" )
        return output

    def _stop_what_the_kill_missed( self, verb ):
        """Stop the account's processes after a kill, which reaches only sudo."""
        if verb == "stop-all": return
        try:
            self.stop_all()
        except err.HarnessError:
            pass    # the refusal already being raised is the one to report

    def _send( self, child, data ):
        """Write the input and close the stream; a wrapper that quits reading is judged by output."""
        try:
            child.stdin.write( data )
            child.stdin.close()
        except BrokenPipeError:
            pass

    def put_start( self, run_id, bundle ):
        """Make the run's tree in the seat's home from a start commit given as a git bundle."""
        self.call( "put-start", ( run_id, ), bundle )

    def commits( self, run_id ):
        """Return the run branch as a git bundle."""
        return self.call( "commits", ( run_id, ) )

    def transcript( self, run_id, session_id ):
        """Return one session's transcript."""
        return self.call( "transcript", ( run_id, session_id ) )

    def build( self, run_id, number ):
        """Return the tar of client files built on a copy of tree number; NotBuilt if not built."""
        return self.call( "build", ( run_id, str( number ) ) )

    def test( self, run_id, number, port, key ):
        """Return the junit report of the tests run on a fresh copy of tree number, the key on input."""
        return self.call( "test", ( run_id, str( number ), str( port ) ), key.encode( "utf-8" ) )

    def stop_all( self ):
        """
        Stop every process of the seat account.

        Raises:
            - HarnessError SEATS_NOT_STOPPED unless the wrapper answered that none is left
        """
        if self.call( "stop-all" ) != b"NO_PROCESS_LEFT\n": raise err.HarnessError( err.SEATS_NOT_STOPPED, "the wrapper did not answer NO_PROCESS_LEFT" )
