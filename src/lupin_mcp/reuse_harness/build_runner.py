"""
Work through a written list of reuse experiment builds on the test VM, one at a time.

It runs on the VM as the login that runs harness-run.
So it needs neither this computer nor a Google login.
For each build it locks the seat account out and does a trial start, whose answers it checks.
It then arms a stop timer, starts the build, watches its tokens, checks its end and closes.
It goes on only after a clean end. After anything else it stops and leaves everything as it is.
A clean end that did not pass everything is a result. Two of those in a row stop the list.
It changes nothing in the harness or in what a builder sees.
The start command is on the wiki page reuse-run-harness-build-runner.

The list is a JSON object. Its key end_after is a time with its offset, and nothing starts at or after it.
The key frozen_sha is the commit the builds start from. The key harness_sha is the commit the experiment clone must be at.
The key model_id is the model. The key builds is a list, each with run_id, arm and hours.
The arm is nothing, crew or everything, and hours sets the stop timer.
The list must sit in a folder of the experiment folder that the seat lockout closes, so no builder reads it.
A pause file, named as the list plus .pause, holds the runner before its next build.
Each step is one JSON line in the status file. A build whose closed line is there is not built again.
"""
import argparse
import datetime
import getpass
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

from cosa.utils import host_run_files
from cosa.utils.polling import poll_until
from lupin_mcp.reuse_harness import seat_wrapper
from lupin_mcp.reuse_harness import unit_start

# The places harness-run of lupin-vm.sh names; a test holds these equal to the shell's.
EXPERIMENT_DIR = "/mnt/lupin-data/reuse-experiment"
BRIDGE_DIR     = "/mnt/lupin-data/projects-data/lupin/reuse-harness"
STAMP          = "/mnt/lupin-data/planning-is-prompting.source-ref"
SHEET_FREEZE   = "F1"
STOP_SECONDS   = 900
NEED_GB        = { EXPERIMENT_DIR : 20, "/" : 2 }

TOOLS_ARM      = "everything"
# The build with a crew and a plan review but no reuse tools.
CREW_ARM       = "crew"
ARMS           = ( "nothing", CREW_ARM, TOOLS_ARM )
# The four surfaces a trial start answers for; the arm with the tools must have all, the others none.
SURFACES       = ( "check_exists", "fetch_similar", "read_capability", "reuse-reviewer" )
SEAT_USER      = "lupin-seat"
SERVICES       = ( "reuse-jev-proxy", "reuse-key-proxy" )
RUNNING        = ( "active", "activating", "deactivating" )
POLL_SECONDS   = 60
EARLY_SECONDS  = 185
UNKNOWN_LIMIT  = 8
PASSED         = "all_pass"
# This many clean ends in a row without a full pass stop the list.
SHORT_LIMIT    = 2
RUN_ID         = re.compile( r"[a-z0-9][a-z0-9-]{0,35}" )


class Stop( Exception ):
    """The runner may not go on; the text says why. Nothing is cleaned up after it."""


def load_list( path ):
    """
    Read and check the list of builds.

    Ensures:
        - returns the list as a dict, with end_after as an aware datetime
        - every run id is distinct and leaves room for the trial start's "-dry"

    Raises:
        - Stop for a file that cannot be read or a value that is missing or not usable
    """
    try:
        with open( path, encoding="utf-8" ) as f: data = json.load( f )
        data[ "end_after" ] = datetime.datetime.fromisoformat( data[ "end_after" ] )
        if data[ "end_after" ].tzinfo is None: raise ValueError( "end_after has no offset" )
        for key in ( "frozen_sha", "harness_sha" ):
            if not re.fullmatch( r"[0-9a-f]{40}", data[ key ] ): raise ValueError( f"{key} is not a full commit id" )
        if not re.fullmatch( r"[A-Za-z0-9._-]+", data[ "model_id" ] ): raise ValueError( "model_id is not a model name" )
        seen = set()
        for build in data[ "builds" ]:
            if not RUN_ID.fullmatch( build[ "run_id" ] ) or build[ "run_id" ] in seen: raise ValueError( f"run id {build[ 'run_id' ]!r} is repeated or not usable" )
            seen.add( build[ "run_id" ] )
            if build[ "arm" ] not in ARMS: raise ValueError( f"arm {build[ 'arm' ]!r} is not one of {', '.join( ARMS )}" )
            if not 0 < build[ "hours" ] <= 24: raise ValueError( f"hours of {build[ 'run_id' ]} must be over 0 and at most 24" )
        if not seen: raise ValueError( "no builds" )
    except ( OSError, ValueError, KeyError, TypeError ) as error:
        raise Stop( f"the list {path} is not usable: {error}" ) from error
    return data


class Runner:
    """One pass through a list of builds."""

    def __init__( self, list_path, experiment_dir=EXPERIMENT_DIR, bridge_dir=BRIDGE_DIR, run=subprocess.run, sleep=time.sleep, now=None, disk=shutil.disk_usage ):
        """
        Read the list and remember where things are.

        Requires:
            - run, sleep, now and disk stand for subprocess.run, time.sleep, an aware clock and shutil.disk_usage

        Raises:
            - Stop when the list is not usable, or sits where the lockout would not hide it from the seat account
        """
        inside = os.path.relpath( os.path.dirname( os.path.realpath( list_path ) ), os.path.realpath( experiment_dir ) ).split( os.sep )[ 0 ]
        if inside in ( ".", ".." ) or inside in seat_wrapper.SEAT_MAY_ENTER:
            raise Stop( f"put the list in a folder of {experiment_dir} that the seat lockout closes, not at {list_path}" )
        self.short      = 0    # clean ends in a row that did not pass everything
        self.data       = load_list( list_path )
        self.status     = f"{list_path}.status.jsonl"
        self.pause_file = f"{list_path}.pause"
        self.root       = experiment_dir
        self.clone      = os.path.join( experiment_dir, "lupin" )
        self.hold_dir   = os.path.join( experiment_dir, "HOLD.d" )
        self.status_dir = unit_start.status_dir_of( bridge_dir, experiment_dir )
        self._run       = run
        self.sleep      = sleep
        self.now        = now or ( lambda: datetime.datetime.now( datetime.timezone.utc ) )
        self.disk       = disk

    def say( self, build, step, detail="" ):
        """Append one status line, and print it."""
        line = json.dumps( { "at" : self.now().isoformat( timespec="seconds" ), "build" : build, "step" : step, "detail" : detail } )
        with open( self.status, "a", encoding="utf-8" ) as f: f.write( line + "\n" )
        print( line, flush=True )

    def command( self, words, check=True, timeout=120 ):
        """
        Run one command on this host and return what it printed.

        Raises:
            - Stop when it cannot be run, takes too long, or with check does not return 0
        """
        try:
            done = self._run( words, capture_output=True, text=True, timeout=timeout, cwd=self.clone, env=unit_start.user_environ( os.environ, os.getuid() ) )
        except ( OSError, subprocess.SubprocessError ) as error:
            raise Stop( f"{' '.join( words )}: {error}" ) from error
        if check and done.returncode != 0: raise Stop( f"{' '.join( words )}: exit {done.returncode}: {( done.stderr or done.stdout )[ -400: ]}" )
        return done.stdout.strip()

    def check_free( self ):
        """
        Refuse unless the VM is free and the clone is the commit the list names.

        Raises:
            - Stop with the reason
        """
        held = unit_start.held_runs( self.hold_dir )
        if held: raise Stop( f"a run holds the VM: {', '.join( held )}" )
        active = unit_start.active_units( unit_start.RUN_PREFIX, self._run )
        if active: raise Stop( f"a run is active: {', '.join( sorted( active ) )}" )
        head = self.command( [ "git", "-C", self.clone, "rev-parse", "HEAD" ] )
        if head != self.data[ "harness_sha" ]: raise Stop( f"the experiment clone is at {head}, not at the list's {self.data[ 'harness_sha' ]}" )

    def lock_out( self ):
        """Close to the seat account what a build must not read; Stop unless the script says it did."""
        out = self.command( [ "sudo", "bash", "src/scripts/lib/reuse-seat-lockout.sh" ], timeout=600 )
        if not out.splitlines()[ -1:] or not out.splitlines()[ -1 ].startswith( "SEAT_LOCKED_OUT " ): raise Stop( f"the seat account is not locked out: {out[ -400: ]}" )

    def start( self, run_id, build, extra ):
        """Start one harness run as harness-run does, and say so if the start is refused."""
        args = [ "--arm", build[ "arm" ], "--model-id", self.data[ "model_id" ], "--frozen-sha", self.data[ "frozen_sha" ], "--pilot",
                 "--start-reds", os.path.join( self.root, "runs", f"start-reds-{self.data[ 'frozen_sha' ]}.json" ), *extra ]
        try:
            unit_start.start( run_id, args, self.root, self.hold_dir, self.status_dir, STAMP, SHEET_FREEZE, STOP_SECONDS, run=self._run )
        except ( unit_start.StartRefused, OSError, subprocess.SubprocessError ) as error:
            raise Stop( f"{run_id} was not started: {error}" ) from error

    def wait_for_end( self, run_id, limit_seconds ):
        """
        Wait until the run's unit has nothing running.

        Raises:
            - Stop when systemd cannot be asked several times in a row, or the unit outlives limit_seconds
        """
        unknown = 0

        def over():
            """Answer True once the unit has ended, counting the answers that say nothing."""
            nonlocal unknown
            state = self.command( [ "systemctl", "--user", "is-active", f"{unit_start.RUN_PREFIX}{run_id}" ], check=False )
            if state in unit_start.OVER: return True
            unknown = 0 if state in RUNNING else unknown + 1
            if unknown >= UNKNOWN_LIMIT: raise Stop( f"the state of {run_id} could not be read: {state!r}" )
            return False

        if poll_until( over, limit_seconds, POLL_SECONDS, sleep=self.sleep, clock=lambda: self.now().timestamp() ) is None:
            raise Stop( f"{run_id} is still running past its stop timer" )

    def ended_well( self, run_id ):
        """
        Refuse unless systemd and the cleanup step both record a good end and nothing is left.

        Raises:
            - Stop with the first thing that is wrong
        """
        try:
            end = host_run_files.read_end( self.status_dir, run_id )
        except host_run_files.HostRunFileError as error:
            raise Stop( f"the end record of {run_id} is not usable: {error}" ) from error
        if end is None: raise Stop( f"no end record of {run_id}" )
        got = ( end.get( "service_result" ), end.get( "exit_status" ), end.get( "cleanup" ), end.get( "problems" ) )
        if got != ( "success", "0", "not_needed", [] ): raise Stop( f"{run_id} did not end cleanly: {json.dumps( end )}" )
        held = unit_start.held_runs( self.hold_dir )
        if held: raise Stop( f"{run_id} left the VM held: {', '.join( held )}" )
        seats = self.command( [ "ps", "-u", SEAT_USER, "-o", "pid=" ], check=False )
        if seats: raise Stop( f"{run_id} left seat processes: {' '.join( seats.split() )}" )
        names = self.command( [ "sudo", "docker", "ps", "--format", "{{.Names}}" ] )
        left  = [ name for name in names.split() if run_id in name ]
        if left: raise Stop( f"{run_id} left containers: {', '.join( left )}" )

    def trial_start( self, build ):
        """
        Lock out, do a trial start, check its answers, and lock out again.

        Raises:
            - Stop when the trial does not pass
        """
        run_id, trial = build[ "run_id" ], f"{build[ 'run_id' ]}-dry"
        self.check_free()
        self.lock_out()
        if build[ "arm" ] == TOOLS_ARM:
            for service in SERVICES: self.command( [ "systemctl", "is-active", service ] )
        if build[ "arm" ] != "nothing":    # a crew is started through the seat account's own manager
            self.command( [ "sudo", "systemctl", "start", "user@2001.service" ] )
            self.command( [ "sudo", "ls", "/run/user/2001/bus" ] )
        self.say( run_id, "trial_starting" )
        since = f"@{int( self.now().timestamp() )}"
        self.start( trial, build, [ "--dry-run" ] )
        self.wait_for_end( trial, 55 * 15 + STOP_SECONDS )
        journal = self.command( [ "journalctl", "--user", "-u", f"{unit_start.RUN_PREFIX}{trial}", "--since", since, "--no-pager", "-o", "cat" ] )
        answers = None
        for line in journal.splitlines():
            if not line.startswith( "{" ): continue
            try: row = json.loads( line )
            except ValueError: continue
            if "metadata_server_reachable" in row: answers = row
        if answers is None: raise Stop( f"the trial start of {run_id} gave no answers: {journal[ -600: ]}" )
        wanted = build[ "arm" ] == TOOLS_ARM
        wrong  = [ name for name in SURFACES if answers.get( name ) is not wanted ]
        crew   = { TOOLS_ARM : "crew_lookup", CREW_ARM : "crew" }.get( build[ "arm" ] )
        if crew and not str( answers.get( crew, "" ) ).startswith( "yes" ): wrong.append( crew )
        if answers[ "metadata_server_reachable" ] is not False: wrong.append( "metadata_server_reachable" )
        if wrong: raise Stop( f"the trial start of {run_id} answered wrongly for {', '.join( wrong )}" )
        self.ended_well( trial )
        self.lock_out()
        self.say( run_id, "trial_passed" )

    def build( self, build ):
        """
        Take one build from trial start to close.

        Ensures:
            - returns True for a closed build, and False when the end time came during the trial start, so the run was not started
            - short counts the clean ends in a row whose stop is not all_pass

        Raises:
            - Stop at the first step that does not go as it should; nothing after it is done
        """
        run_id = build[ "run_id" ]
        for name in ( run_id, f"{run_id}-dry" ):
            if os.path.exists( os.path.join( self.status_dir, f"{name}.end.json" ) ) or glob.glob( os.path.join( self.root, "runs", "*", name, "result.json" ) ):
                raise Stop( f"the run id {name} has been used; give the build a new one" )
        for at, need in NEED_GB.items():
            path = self.root if at == EXPERIMENT_DIR else at
            free = self.disk( path ).free // 2**30
            if free < need: raise Stop( f"not enough free space on the disk of {path}: {free} GB free, {need} GB needed" )
        self.trial_start( build )
        if self.now() >= self.data[ "end_after" ]: return False
        timer = f"reuse-stop-{run_id}"
        self.command( [ "systemd-run", "--user", f"--unit={timer}", f"--on-active={int( build[ 'hours' ] * 3600 )}s", "systemctl", "--user", "stop", f"{unit_start.RUN_PREFIX}{run_id}" ] )
        if f"{timer}.timer" not in self.command( [ "systemctl", "--user", "list-timers", "--no-pager", "reuse-stop-*" ] ): raise Stop( f"no stop timer for {run_id}, so it was not started" )
        self.start( run_id, build, [] )
        self.say( run_id, "started", f"stop timer {build[ 'hours' ]} h" )
        self.command( [ "systemd-run", "--user", "--collect", f"--unit=reuse-tokens-{run_id}", f"--property=EnvironmentFile={self.root}/start-reds.env",
                        f"--working-directory={self.clone}", f"{self.clone}/.venv/bin/python", "-u", f"{self.root}/token-watch/token_watch.py", run_id, f"{self.root}/token-watch/{run_id}" ] )
        self.sleep( EARLY_SECONDS )
        self.say( run_id, "first_check", self.command( [ "systemctl", "--user", "is-active", f"{unit_start.RUN_PREFIX}{run_id}" ], check=False ) )
        self.wait_for_end( run_id, build[ "hours" ] * 3600 + 2 * STOP_SECONDS )
        self.ended_well( run_id )
        results = glob.glob( os.path.join( self.root, "runs", "*", run_id, "result.json" ) )
        if len( results ) != 1: raise Stop( f"{run_id} ended without one result.json" )
        try:
            with open( results[ 0 ], encoding="utf-8" ) as f: result = json.load( f )
            detail = { key : result[ key ] for key in ( "stop", "passing_tests", "scored_tests", "host_passing_tests", "host_tests", "seat_hours" ) }
        except ( OSError, ValueError, KeyError ) as error:
            raise Stop( f"the result of {run_id} could not be read: {error}" ) from error
        self.say( run_id, "ended", detail )
        self.short = 0 if detail[ "stop" ] == PASSED else self.short + 1
        self.command( [ "systemctl", "--user", "stop", f"{timer}.timer", f"reuse-tokens-{run_id}" ], check=False )
        self.check_free()
        self.lock_out()
        self.say( run_id, "closed" )
        return True

    def work( self ):
        """
        Build everything on the list that is not closed yet.

        Ensures:
            - returns 0 when the list is done or its end time has come, and 1 after a stop, with the reason in the status file
            - an earlier build that has status lines but no closed line stops the runner before anything is started
        """
        current = None
        try:
            steps = {}
            if os.path.exists( self.status ):
                with open( self.status, encoding="utf-8" ) as f:
                    for line in f:
                        row = json.loads( line )
                        # A stop before anything ran uses nothing up, so the build may be tried again.
                        if row[ "build" ] and row[ "step" ] != "stopped": steps.setdefault( row[ "build" ], set() ).add( row[ "step" ] )
            linger = self.command( [ "loginctl", "show-user", getpass.getuser(), "--property=Linger" ] )
            if linger != "Linger=yes": raise Stop( "this login does not linger, so its units would stop with the connection: sudo loginctl enable-linger it" )
            for build in self.data[ "builds" ]:
                current = build[ "run_id" ]
                if "closed" in steps.get( current, () ): continue
                if current in steps: raise Stop( f"{current} was begun earlier and not closed; look at it, then take it off the list or give it a new run id" )
                if os.path.exists( self.pause_file ):
                    self.say( None, "paused", f"before {current}; remove {self.pause_file} to go on" )
                    while os.path.exists( self.pause_file ): self.sleep( POLL_SECONDS )
                    self.say( None, "resumed" )
                if self.now() >= self.data[ "end_after" ] or not self.build( build ):
                    self.say( None, "finished", f"the end time has come; {current} and what follows were not started" )
                    return 0
                if self.short >= SHORT_LIMIT: raise Stop( f"{self.short} builds in a row ended without passing everything, the last {current}" )
        except ( Stop, OSError, ValueError, KeyError, subprocess.SubprocessError ) as error:
            self.say( current, "stopped", f"{type( error ).__name__}: {error}" )
            return 1
        self.say( None, "finished", "every build on the list is closed" )
        return 0


def main( argv, runner=Runner ):
    """
    Work through the list named on the command line.

    Ensures:
        - returns the code of Runner.work, or 2 for a list that is not usable
    """
    parser = argparse.ArgumentParser( prog="build_runner.py", description="Work through a list of reuse experiment builds on the test VM." )
    parser.add_argument( "list" )
    args = parser.parse_args( argv )
    try:
        one = runner( os.path.abspath( args.list ) )
    except Stop as stop:
        print( str( stop ), file=sys.stderr )
        return 2
    return one.work()


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
