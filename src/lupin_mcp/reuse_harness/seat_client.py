"""
The harness's side of the seat wrapper: run one verb as the seat account.

What comes back is the seat's own output, so it is read under a size cap and only a clean exit counts.
A wrapper that exits with anything but 0 has not done what was asked, whatever it printed.
"""
import json
import os
import subprocess
import tempfile
import threading
import time

from lupin_mcp.reuse_harness import built_files
from lupin_mcp.reuse_harness import errors as err

WRAPPER        = "/usr/local/lib/reuse-seat/seat_wrapper.py"
COMMAND        = ( "sudo", "-n", "-u", "lupin-seat", "/usr/bin/python3", "-I", WRAPPER )
EXIT_NOT_BUILT = 3
MIB            = 1024 * 1024
# The most each verb may write back. A bundle holds the repository's history, which packs to about 170 MiB (measured 16 December 2026).
LIMITS         = { "put-start" : 4096, "commits" : 512 * MIB, "transcript" : 256 * MIB, "usage" : 4096, "stop-all" : 4096, "records" : 256 * MIB, "drop-records" : 4096, "test" : 16 * MIB, "build" : built_files.MAX_BYTES + MIB,
                   "start" : 4096, "seats" : MIB, "wake" : 4096, "dismiss" : 4096, "probe" : 16 * MIB, "locked" : 4096 }
SECONDS        = { "put-start" : 600, "commits" : 600, "transcript" : 600, "usage" : 90, "stop-all" : 120, "records" : 600, "drop-records" : 300, "test" : 2400, "build" : 1500,
                   "start" : 420, "seats" : 120, "wake" : 120, "dismiss" : 420, "probe" : 520, "locked" : 300 }
TAIL           = 2000
USAGE_KEYS     = ( "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens", "replies" )
# The only two commands the harness runs as root. The admin user already holds the sudo right, and no sudoers line is added for them.
MANAGER        = "user@2001.service"
SYSTEMCTL      = ( "sudo", "-n", "/usr/bin/systemctl" )
MANAGER_SECONDS = 60
RUNTIME_FOLDER = "/run/user/2001"
RUNTIME_SECONDS = 30    # for systemd to remove that folder, which it does after the stop command has returned


class NotBuilt( Exception ):
    """The wrapper ran and the client did not install or build."""


class SeatClient:
    """Runs the wrapper's verbs as the seat account."""

    def __init__( self, command=COMMAND, popen=subprocess.Popen, limits=None, seconds=None, run=subprocess.run, exists=os.path.exists, clock=time.monotonic, sleep=time.sleep ):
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
        self.run     = run
        self.run_id  = None
        self.exists  = exists
        self.clock   = clock
        self.sleep   = sleep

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

    def records( self, run_id ):
        """Return the tar of the run's lookup records, empty when it made none."""
        return self.call( "records", ( run_id, ) )

    def drop_records( self, run_id ):
        """Remove the run's lookup records from the seat account."""
        self.call( "drop-records", ( run_id, ) )

    def read_only( self, verb, arguments=() ):
        """
        Run one verb that only reads, and give up on it without touching the seat account.

        Requires:
            - verb is a key of limits and seconds; arguments are strings; the verb takes no input and ends itself

        Ensures:
            - returns the output only when the wrapper exited 0 and wrote at most the verb's limit
            - never stops the account's processes, never starts or stops its manager, whatever goes wrong
            - a wrapper still running after the verb's seconds is killed, which reaches only sudo
            - output goes to a file, so a process still holding it cannot keep this waiting

        Raises:
            - HarnessError OUTPUT_TOO_BIG when it wrote more than the limit
            - HarnessError SEAT_WRAPPER for any other exit, or when it cannot be run or runs out of time
        """
        limit = self.limits[ verb ]
        try:
            with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
                child = self.popen( [ *self.command, verb, *arguments ], stdin=subprocess.DEVNULL, stdout=output, stderr=errors )
                try:
                    code = child.wait( timeout=self.seconds[ verb ] )
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    raise err.HarnessError( err.SEAT_WRAPPER, f"{verb} ran past {self.seconds[ verb ]} seconds and was given up" ) from None
                output.seek( 0 )
                answer = output.read( limit + 1 )
                end    = errors.seek( 0, 2 )
                errors.seek( max( 0, end - TAIL ) )
                why    = errors.read().decode( "utf-8", "replace" ).strip()
        except OSError as error:
            raise err.HarnessError( err.SEAT_WRAPPER, f"{verb}: the wrapper could not be run: {error}" ) from error
        if len( answer ) > limit: raise err.HarnessError( err.OUTPUT_TOO_BIG, f"{verb} wrote more than {limit} bytes" )
        if code != 0: raise err.HarnessError( err.SEAT_WRAPPER, f"{verb} answered {code}: {why}" )
        return answer

    def locked( self, run_id ):
        """
        Have the seat account prove it cannot read what a run must not.

        Raises:
            - HarnessError SEAT_WRAPPER naming what is still open, or when the check itself could not run
        """
        answer = self.read_only( "locked", ( run_id, ) )
        if answer != b"LOCKED\n": raise err.HarnessError( err.SEAT_WRAPPER, f"locked answered something else: {answer[ :200 ]!r}" )

    def usage( self, run_id, session_id ):
        """
        Return one session's token totals, read without any way of stopping the run.

        Ensures:
            - returns a dict of USAGE_KEYS to whole numbers
            - a failed read raises and changes nothing; the caller keeps its last totals

        Raises:
            - HarnessError SEAT_WRAPPER or OUTPUT_TOO_BIG as read_only does, and SEAT_WRAPPER if the answer is not those totals
        """
        answer = self.read_only( "usage", ( run_id, session_id ) )
        try:
            totals = json.loads( answer )
            found  = { key : totals[ key ] for key in USAGE_KEYS }
        except ( ValueError, KeyError, TypeError, RecursionError ) as error:
            raise err.HarnessError( err.SEAT_WRAPPER, f"usage answered something that is not token totals: {error!r}" ) from error
        if any( type( value ) is not int or value < 0 for value in found.values() ): raise err.HarnessError( err.SEAT_WRAPPER, f"usage answered counts that are not whole numbers: {found}" )
        return found

    def build( self, run_id, number ):
        """Return the tar of client files built on a copy of tree number; NotBuilt if not built."""
        return self.call( "build", ( run_id, str( number ) ) )

    def test( self, run_id, number, port, key ):
        """Return the junit report of the tests run on a fresh copy of tree number, the key on input."""
        return self.call( "test", ( run_id, str( number ), str( port ) ), key.encode( "utf-8" ) )

    def stop_all( self, run_id=None ):
        """
        Stop every process of the seat account.

        Raises:
            - HarnessError SEATS_NOT_STOPPED unless the wrapper answered that none is left
        """
        if self.call( "stop-all", ( run_id or self.run_id or "none", ) ) != b"NO_PROCESS_LEFT\n": raise err.HarnessError( err.SEATS_NOT_STOPPED, "the wrapper did not answer NO_PROCESS_LEFT" )
        self.manager( "stop" )
        # stop-all's kill takes the manager with it, so the stop returns at once, while the folder is still being removed.
        until = self.clock() + RUNTIME_SECONDS
        while self.exists( RUNTIME_FOLDER ) and self.clock() < until: self.sleep( 0.2 )
        if self.exists( RUNTIME_FOLDER ): raise err.HarnessError( err.SEATS_NOT_STOPPED, f"{RUNTIME_FOLDER} is still there after the manager stopped" )

    def manager( self, action ):
        """
        Start or stop the seat account's own systemd manager, which carries the account's limits.

        Requires:
            - action is start or stop

        Raises:
            - HarnessError SEAT_FAILED when the command does not finish with exit 0
        """
        done = self.run( [ *SYSTEMCTL, action, MANAGER ], capture_output=True, text=True, timeout=MANAGER_SECONDS )
        if done.returncode != 0: raise err.HarnessError( err.SEAT_FAILED, f"{action} of {MANAGER} failed: {( done.stderr or '' ).strip()[ :TAIL ]}" )

    def start( self, run_id, port, key, password, brief ):
        """
        Start the run's first seat as the seat account, and return its tmux session name.

        The key, the run account's password and the brief travel on input, one line each for the first two; none is ever an argument.
        """
        if self.exists( RUNTIME_FOLDER ): raise err.HarnessError( err.SEAT_FAILED, f"{RUNTIME_FOLDER} is there before the manager starts, so a past run left it" )
        self.manager( "start" )
        self.run_id = run_id
        return self.call( "start", ( run_id, str( port ) ), f"{key}\n{password}\n{brief}".encode( "utf-8" ) ).decode( "utf-8" ).strip()

    def seats( self, run_id ):
        """
        Return ( the run's live seats, how many claude processes the seat account runs ).

        Raises:
            - HarnessError SEAT_WRAPPER if the answer is not the JSON the verb prints
        """
        try:
            answer = json.loads( self.call( "seats", ( run_id, ) ) )
            return list( answer[ "seats" ] ), int( answer[ "claude_processes" ] )
        except ( ValueError, KeyError, TypeError ) as error:
            raise err.HarnessError( err.SEAT_WRAPPER, f"seats answered something that is not a seat list: {error!r}" ) from error

    def wake( self, run_id, session_id, port, result="" ):
        """Have the fixed resume prompt, then the test result, typed into a live seat of the run."""
        self.call( "wake", ( run_id, session_id, str( port ) ), result.encode( "utf-8" ) )

    def dismiss( self, run_id, session_id ):
        """Dismiss one live seat of the run."""
        self.call( "dismiss", ( run_id, session_id ) )

    def probe( self, run_id, surface, port ):
        """Return the stream-json of a short session that tried one surface; the seat's claim."""
        return self.call( "probe", ( run_id, surface, str( port ) ) ).decode( "utf-8", "replace" )

    def transcript_text( self, run_id, session_id ):
        """Return one session's transcript as text."""
        return self.transcript( run_id, session_id ).decode( "utf-8", "replace" )
