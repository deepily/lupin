"""
reuse-harness-watcher: the VM host's service that starts and stops runs for the queue job.

It takes two requests from the shared folder, answers each in the status folder and writes a heartbeat. The job's
container can write requests and nothing else, so every value is checked here and the roots and safety flags are added
here. It runs from a root-owned copy, with the settings file the installer wrote.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import time

from cosa.utils import host_run_files as files
from lupin_mcp.reuse_harness import unit_start

POLL_SECONDS = 2
# The free gigabytes harness-run also asks for: the runs and their databases, and the disk of the live server.
NEED_GB      = 20
NEED_ROOT_GB = 2
CONFIG_KEYS  = ( "experiment_dir", "bridge_dir", "hold_dir", "workflow_stamp", "models", "sheet_freeze", "stop_seconds" )
# Why an accepted stop request needs nothing more from the job.
STOPPING     = "stopping"
CLEANING     = "cleaning"
NOTHING_LEFT = "nothing_left"


def load_config( path ):
    """
    Read the installer's settings file.

    Raises:
        - ValueError when a key is missing or not known, so a half-written install does not run
    """
    with open( path, encoding="utf-8" ) as f: config = json.load( f )
    wrong = sorted( set( config ) ^ set( CONFIG_KEYS ) )
    if wrong: raise ValueError( f"{path} has keys missing or not known: {wrong}" )
    return config


def free_gb( path ):
    """Return the whole gigabytes free for a user on the disk of path."""
    return shutil.disk_usage( path ).free // 2 ** 30


def now_utc():
    """Return the current moment, with its offset."""
    return datetime.datetime.now( datetime.timezone.utc )


def log( text ):
    """Say one thing in the service's journal."""
    print( f"[reuse-harness-watcher] {text}", flush=True )


class Watcher:
    """One pass over the requests folder at a time, with the heartbeat at its end."""

    def __init__( self, config, run=subprocess.run, now=now_utc, free=free_gb ):
        """
        Keep the settings.

        Requires:
            - config holds CONFIG_KEYS; run stands for subprocess.run, now for the clock and free for the free-space reading
        """
        self.config   = config
        self.run      = run
        self.now      = now
        self.free     = free
        self.requests = os.path.join( config[ "bridge_dir" ], files.REQUESTS_DIR )
        self.status   = os.path.join( config[ "bridge_dir" ], files.STATUS_DIR )
        self.runs_dir = os.path.join( config[ "experiment_dir" ], "runs" )

    def start_reds( self ):
        """Return the names of the start-reds lists a request may name."""
        try:
            names = os.listdir( self.runs_dir )
        except FileNotFoundError:
            return []
        return sorted( name for name in names if name.startswith( "start-reds-" ) and name.endswith( ".json" ) )

    def claim( self, name ):
        """
        Take one request file out of the requests folder.

        Ensures:
            - returns the checked request, with the file removed
            - returns None for a file that may not be acted on, after removing it and, when its name gives a run and a verb, answering refused
            - returns None and acts on nothing when the file cannot be removed
        """
        path = os.path.join( self.requests, name )
        try:
            request, problem = files.read_request( path ), None
        except FileNotFoundError:
            return None
        except files.HostRunFileError as error:
            request, problem = None, str( error )
        try:
            os.remove( path )
        except OSError as error:
            log( f"not claimed, so not acted on: {name!r}: {error}" )
            return None
        if problem is None: return request
        log( f"refused {name!r}: {problem}" )
        run_id, _, verb = name.removesuffix( ".request.json" ).rpartition( "." )
        if files.RUN_ID.fullmatch( run_id ) and verb in ( files.START, files.STOP ): self.answer( run_id, verb, files.REFUSED, problem )
        return None

    def answer( self, run_id, verb, outcome, reason=None, requested_at=None ):
        """
        Write an answer, except over the answer of a start that was accepted.

        Ensures:
            - an accepted start stays on record, so a later request for the same run id cannot make its job read a refusal
        """
        if verb == files.START:
            before = files.read_answer( self.status, run_id, files.START )
            if before is not None and before[ "outcome" ] == files.ACCEPTED:
                log( f"start of {run_id} already accepted; not answered again: {reason}" )
                return
        files.write_answer( self.status, run_id, verb, outcome, self.now(), requested_at=requested_at, reason=reason )

    def stop( self, request ):
        """
        Stop a run, or remove what a dead one left.

        Ensures:
            - an active run is asked to stop, which systemd forces after its time limit; the call does not wait
            - a run that is not active and still has its hold file gets a cleanup unit, once
            - the answer's reason is stopping, cleaning or nothing_left, or the error when systemd refused
        """
        run_id = request[ "run_id" ]
        try:
            # Looked at before the hold file: a cleanup drops that file a moment before it writes the end record.
            cleaning = run_id in unit_start.active_units( unit_start.CLEANUP_PREFIX, self.run )
            if run_id in unit_start.active_units( unit_start.RUN_PREFIX, self.run ):
                self.run( [ "systemctl", "--user", "stop", "--no-block", f"{unit_start.RUN_PREFIX}{run_id}.service" ], check=True, timeout=30,
                          env=unit_start.user_environ( os.environ, os.getuid() ) )
                reason = STOPPING
            elif cleaning:
                reason = CLEANING
            elif run_id in unit_start.held_runs( self.config[ "hold_dir" ] ):
                unit_start.clean_up( run_id, self.config[ "experiment_dir" ], self.config[ "hold_dir" ], self.status,
                                     self.config[ "stop_seconds" ], run=self.run )
                reason = CLEANING
            else:
                reason = NOTHING_LEFT
        except ( OSError, subprocess.SubprocessError ) as error:
            self.answer( run_id, files.STOP, files.REFUSED, f"the stop failed: {error}", request[ "requested_at" ] )
            return
        log( f"stop {run_id}: {reason}" )
        self.answer( run_id, files.STOP, files.ACCEPTED, reason, request[ "requested_at" ] )

    def refusal( self, request ):
        """Return why this host will not start the run a checked start request asks for, or None."""
        run_id = request[ "run_id" ]
        if files.is_expired( request, self.now() ): return f"the request is older than {files.START_SECONDS} seconds"
        if files.read_answer( self.status, run_id, files.STOP ) is not None: return "this run was cancelled"
        before = files.read_answer( self.status, run_id, files.START )
        if before is not None and before[ "outcome" ] == files.ACCEPTED: return "this run id was used before"
        if files.read_status( self.status, run_id ) is not None or files.read_end( self.status, run_id ) is not None: return "this run id was used before"
        if request[ "model_id" ] not in self.config[ "models" ]: return f"the model {request[ 'model_id' ]} is not allowed on this host"
        if request[ "start_reds" ] not in self.start_reds(): return f"there is no start-reds list named {request[ 'start_reds' ]}"
        for path, need in ( ( self.config[ "experiment_dir" ], NEED_GB ), ( "/", NEED_ROOT_GB ) ):
            have = self.free( path )
            if have < need: return f"not enough free space on the disk of {path}: {have} GB free, {need} GB needed"
        return None

    def start( self, request ):
        """Start the run a checked start request asks for, or answer why not."""
        run_id, asked = request[ "run_id" ], request[ "requested_at" ]
        try:
            why = self.refusal( request )
            if why is None:
                cap = [ "--pilot" ] if request[ "pilot" ] else [ "--cap-working-days", str( request[ "cap_working_days" ] ) ]
                unit_start.start( run_id, [ "--arm", request[ "arm" ], "--model-id", request[ "model_id" ], "--frozen-sha", request[ "frozen_sha" ], *cap,
                                            "--start-reds", os.path.join( self.runs_dir, request[ "start_reds" ] ) ],
                                  self.config[ "experiment_dir" ], self.config[ "hold_dir" ], self.status, self.config[ "workflow_stamp" ],
                                  self.config[ "sheet_freeze" ], self.config[ "stop_seconds" ], run=self.run )
        except ( unit_start.StartRefused, files.HostRunFileError ) as error:
            why = str( error )
        except ( OSError, subprocess.SubprocessError ) as error:
            why = f"the start failed: {error}"
        log( f"start {run_id}: {why or 'started'}" )
        self.answer( run_id, files.START, files.ACCEPTED if why is None else files.REFUSED, why, asked )

    def poll( self ):
        """
        Serve what is waiting, then say that the watcher is up.

        Ensures:
            - stop requests are served before start requests, and a start whose stop arrived with it is never run
            - a request that raises is logged and does not keep the ones after it from being served
            - the heartbeat is written only after systemd answered, so a watcher that cannot see the units reads as down

        Raises:
            - OSError or subprocess.SubprocessError when systemd cannot be asked; the requests then stay where they are
        """
        unit_start.active_units( unit_start.RUN_PREFIX, self.run )
        names = sorted( os.listdir( self.requests ) )
        for verb, serve in ( ( files.STOP, self.stop ), ( files.START, self.start ) ):
            for name in names:
                if not name.endswith( f".{verb}.request.json" ): continue
                try:
                    request = self.claim( name )
                    if request is not None: serve( request )
                except Exception as error:    # whatever one file does, the others, a stop among them, must still be served
                    log( f"ERROR serving {name!r}: {type( error ).__name__}: {error}" )
        # A run being cleaned up by hand still counts as there, so its job waits for the end record.
        busy = unit_start.active_units( unit_start.RUN_PREFIX, self.run ) | unit_start.active_units( unit_start.CLEANUP_PREFIX, self.run )
        files.write_heartbeat( self.status, self.now(), busy,
                               unit_start.held_runs( self.config[ "hold_dir" ] ), self.config[ "models" ], self.start_reds() )


def serve( watcher, sleep=time.sleep, passes=None ):
    """
    Poll until stopped.

    Ensures:
        - a pass that fails is logged once per distinct error and the next pass still runs
        - passes limits the number of passes; None is without end
    """
    said, done = None, 0
    while passes is None or done < passes:
        try:
            watcher.poll()
            said = None
        except ( OSError, ValueError, subprocess.SubprocessError ) as error:
            if str( error ) != said: log( f"ERROR: {error}" )
            said = str( error )
        done += 1
        sleep( POLL_SECONDS )


def main( argv, loop=serve ):
    """Run the service with the settings file the installer wrote."""
    parser = argparse.ArgumentParser( prog="reuse-harness-watcher", description="Start and stop harness runs for the queue job." )
    parser.add_argument( "--config", required=True )
    args = parser.parse_args( argv )
    watcher = Watcher( load_config( args.config ) )
    log( f"watching {watcher.requests}" )
    loop( watcher )
    return 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
