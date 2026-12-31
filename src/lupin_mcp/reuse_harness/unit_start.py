"""
Start a run of the harness, or its cleanup, as a systemd user unit on the VM host.

harness-run of lupin-vm.sh runs this file from the experiment clone, and the watcher imports a root-owned copy, so a
run has one command line. All runs share one seat account, so a second run is refused while one is active or holds
the VM. Standard library only.
"""
import argparse
import contextlib
import fcntl
import os
import subprocess
import sys

RUN_PREFIX     = "reuse-run-"
CLEANUP_PREFIX = "reuse-cleanup-"
# Unit states in which nothing of a unit is running any more.
OVER           = ( "inactive", "failed" )
EXIT_REFUSED   = 3


class StartRefused( Exception ):
    """Nothing was started; the text says why."""


def status_dir_of( bridge_dir, experiment_dir ):
    """
    Return the shared status folder if this user can write it, else the experiment's.

    A deploy without the watcher's installer leaves a root-owned shared folder, which only the installer hands over.
    """
    shared = os.path.join( bridge_dir, "status" )
    return shared if os.path.isdir( shared ) and os.access( shared, os.W_OK ) else os.path.join( experiment_dir, "status" )


def user_environ( environ, uid ):
    """Return environ with the variable that lets systemctl --user find the user's manager."""
    return { "XDG_RUNTIME_DIR" : f"/run/user/{uid}", **environ }


def active_units( prefix, run=subprocess.run ):
    """
    List the run ids of the units with a prefix that have something running.

    Ensures:
        - a unit that is starting, running or still cleaning up counts; a finished or failed one does not

    Raises:
        - OSError or subprocess.SubprocessError when systemd cannot be asked, which is never taken for no units
    """
    listed = run( [ "systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", f"{prefix}*.service" ],
                  capture_output=True, text=True, check=True, timeout=30, env=user_environ( os.environ, os.getuid() ) )
    found = set()
    for line in listed.stdout.splitlines():
        words = line.split()
        if len( words ) > 2 and words[ 2 ] not in OVER: found.add( words[ 0 ][ len( prefix ): ].removesuffix( ".service" ) )
    return found


def held_runs( hold_dir ):
    """Return the sorted names of the hold files; a hold folder that is not there yet holds none."""
    try:
        return sorted( os.listdir( hold_dir ) )
    except FileNotFoundError:
        return []


@contextlib.contextmanager
def start_lock( status_dir ):
    """Let one starter at a time look and start, so two cannot both find the VM free."""
    os.makedirs( status_dir, exist_ok=True )
    with open( os.path.join( status_dir, ".start.lock" ), "a" ) as f:
        fcntl.flock( f, fcntl.LOCK_EX )
        yield


def unit_words( experiment_dir ):
    """Return the systemd-run words that give a unit the experiment's variables and clone."""
    clone = os.path.join( experiment_dir, "lupin" )
    return [ f"--property=EnvironmentFile={experiment_dir}/variables.env", f"--property=EnvironmentFile={experiment_dir}/run-container.env",
             f"--working-directory={clone}", f"--setenv=LUPIN_ROOT={clone}", f"--setenv=PYTHONPATH={clone}/src", "--property=UMask=0022" ]


def cleanup_words( run_id, experiment_dir, hold_dir, status_dir ):
    """Return the command that removes what a dead run left and records its end."""
    return [ f"{experiment_dir}/lupin/.venv/bin/python", "-m", "lupin_mcp.reuse_harness.cleanup", "--run-id", run_id,
             "--hold-dir", hold_dir, "--status-dir", status_dir ]


def start( run_id, driver_args, experiment_dir, hold_dir, status_dir, stamp, sheet_freeze, stop_seconds, run=subprocess.run ):
    """
    Start one run as a detached user unit.

    Requires:
        - run_id has passed the run id pattern of the caller; driver_args are the driver's arguments the caller chooses
        - the folders are on this host; stop_seconds is the time a stopped run gets for its own cleanup

    Ensures:
        - the roots, the hold folder, the status folder, the sheet settings and the safety flags follow driver_args, so these win
        - systemd stops the unit with SIGINT to the harness alone, and runs the cleanup after it however it ended

    Raises:
        - StartRefused when another run is active or holds the VM; nothing was started
        - OSError or subprocess.SubprocessError when systemd cannot be asked or refuses
    """
    clone = os.path.join( experiment_dir, "lupin" )
    with start_lock( status_dir ):
        try:
            held = held_runs( hold_dir )
        except OSError as error:
            raise StartRefused( f"could not look for hold files in {hold_dir}, so nothing was started: {error}" ) from error
        if held:
            raise StartRefused( f"a run holds the VM, so nothing was started: {', '.join( os.path.join( hold_dir, name ) for name in held )}" )
        active = sorted( active_units( RUN_PREFIX, run ) )
        if active:
            raise StartRefused( f"a run is active, so nothing was started: {', '.join( active )}" )
        run( [ "systemd-run", "--user", "--collect", f"--unit={RUN_PREFIX}{run_id}", *unit_words( experiment_dir ),
               "--property=KillSignal=SIGINT", "--property=KillMode=mixed", f"--property=TimeoutStopSec={stop_seconds}",
               f"--property=ExecStopPost={' '.join( cleanup_words( run_id, experiment_dir, hold_dir, status_dir ) )}",
               f"{clone}/.venv/bin/python", "-m", "lupin_mcp.reuse_harness", *driver_args, "--run-id", run_id, "--repo-root", clone,
               "--data-root", f"{experiment_dir}/runs", "--hold-dir", hold_dir, "--keep-hold-on-failure", "--status-dir", status_dir,
               "--workflow-stamp", stamp, "--sheet-config", f"{experiment_dir}/sheet-config.json", "--sheet-freeze", sheet_freeze,
               "--require-metadata-blocked" ], check=True, timeout=60, env=user_environ( os.environ, os.getuid() ) )


def clean_up( run_id, experiment_dir, hold_dir, status_dir, stop_seconds, wait=False, run=subprocess.run ):
    """
    Start the cleanup of a run as a unit of its own.

    Ensures:
        - with wait the call lasts as long as the cleanup, shows its output and returns its exit code; else it returns 0 at once

    Raises:
        - OSError or subprocess.SubprocessError when systemd cannot be asked, or without wait refuses
    """
    waiting = [ "--wait", "--pipe" ] if wait else []
    done = run( [ "systemd-run", "--user", *waiting, "--collect", f"--unit={CLEANUP_PREFIX}{run_id}", *unit_words( experiment_dir ),
                  f"--property=RuntimeMaxSec={stop_seconds}", *cleanup_words( run_id, experiment_dir, hold_dir, status_dir ) ],
                check=not wait, timeout=None if wait else 60, env=user_environ( os.environ, os.getuid() ) )
    return done.returncode if wait else 0


def main( argv, run=subprocess.run ):
    """
    Serve harness-run and harness-cleanup of lupin-vm.sh.

    Ensures:
        - the driver's arguments are what follows the first "--"
        - returns 0 when started, 3 when a start is refused, else the cleanup's own code
    """
    cut = argv.index( "--" ) if "--" in argv else len( argv )
    parser = argparse.ArgumentParser( prog="unit_start.py", description="Start a harness run or its cleanup as a user unit." )
    parser.add_argument( "verb", choices=( "start", "cleanup" ) )
    for flag in ( "--run-id", "--experiment-dir", "--hold-dir", "--bridge-dir" ): parser.add_argument( flag, required=True )
    parser.add_argument( "--stop-seconds", required=True, type=int )
    parser.add_argument( "--stamp" )
    parser.add_argument( "--sheet-freeze" )
    args = parser.parse_args( argv[ :cut ] )
    status_dir = status_dir_of( args.bridge_dir, args.experiment_dir )
    if args.verb == "cleanup": return clean_up( args.run_id, args.experiment_dir, args.hold_dir, status_dir, args.stop_seconds, wait=True, run=run )
    if not ( args.stamp and args.sheet_freeze ): parser.error( "start needs --stamp and --sheet-freeze" )
    try:
        start( args.run_id, argv[ cut + 1: ], args.experiment_dir, args.hold_dir, status_dir, args.stamp, args.sheet_freeze, args.stop_seconds, run=run )
    except StartRefused as refused:
        print( str( refused ), file=sys.stderr )
        return EXIT_REFUSED
    return 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
