"""
The one program the harness runs as lupin-seat, through one sudoers line.

It takes a fixed verb and checked ids, never a path, a prompt or a shell string. It uses the standard library only,
because an installed copy runs outside the repo.
"""
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RUN_ID         = re.compile( r"[a-z0-9][a-z0-9-]{0,39}" )
SESSION_ID     = re.compile( r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}" )
NUMBER         = re.compile( r"[0-9]{1,5}" )
BRANCH         = "run"
TEST_ROOT      = Path( "/mnt/lupin-data/reuse-experiment/test-trees" )
TEST_DIR       = "src/tests/experiment_acceptance"
PYTHON         = "/mnt/lupin-data/reuse-experiment/venv/bin/python"
TEST_SECONDS   = 1800
CLIENT_ROOT    = "src/lupin_app/static"
BUILD_SECONDS  = 600
STOP_SECONDS   = 30
LINGER_DIR     = Path( "/var/lib/systemd/linger" )
# git reads no system or user file and runs no hook, whatever the seat left in its home.
GIT            = [ "git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always" ]
GIT_ENV        = { "PATH" : "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM" : "1", "GIT_CONFIG_GLOBAL" : "/dev/null" }


class Refused( Exception ):
    """The wrapper will not do what was asked."""


def check_id( pattern, value, name ):
    """
    Return value when the whole of it matches pattern.

    Raises:
        - Refused if it does not
    """
    if not pattern.fullmatch( value ): raise Refused( f"not a {name}: {value!r}" )
    return value


def home_of_caller():
    """Return the home folder of the running account, as the password file names it."""
    return Path( pwd.getpwuid( os.getuid() ).pw_dir )


def tree_of( home, run_id ):
    """Return the run's tree in the seat account's home."""
    return home / "runs" / check_id( RUN_ID, run_id, "run id" ) / "tree"


def run_git( tree, args, **kwargs ):
    """
    Run one git command in a tree, with no hook and no settings file but the tree's own.

    Raises:
        - Refused if git fails
    """
    done = subprocess.run( GIT + [ "-C", str( tree ) ] + args, env=GIT_ENV, capture_output=True, **kwargs )
    if done.returncode != 0: raise Refused( f"git {args[ 0 ]} failed: {done.stderr.decode( 'utf-8', 'replace' ).strip()}" )
    return done.stdout


def put_start( home, run_id, source, sink ):
    """
    Make the run's tree from the start commit, which arrives as a git bundle on source.

    Raises:
        - Refused if the run already has a tree, or the bundle cannot be fetched
    """
    tree = tree_of( home, run_id )
    if tree.exists(): raise Refused( f"run {run_id} already has a tree" )
    tree.mkdir( parents=True )
    run_git( tree, [ "init", "-q" ] )
    bundle = tree.parent / "start.bundle"
    with open( bundle, "wb" ) as f: shutil.copyfileobj( source, f )
    run_git( tree, [ "fetch", "-q", str( bundle ), "HEAD" ] )
    run_git( tree, [ "checkout", "-q", "-b", BRANCH, "FETCH_HEAD" ] )
    bundle.unlink()


def commits( home, run_id, source, sink ):
    """Write the run branch to sink as a git bundle."""
    sink.write( run_git( tree_of( home, run_id ), [ "bundle", "create", "-", BRANCH ] ) )


def transcript( home, run_id, session_id, source, sink ):
    """
    Write one session's transcript to sink.

    Raises:
        - Refused if there is no one regular file of that session
    """
    check_id( RUN_ID, run_id, "run id" )
    check_id( SESSION_ID, session_id, "session id" )
    found = [ path for path in ( home / ".claude" / "projects" ).glob( f"*/{session_id}.jsonl" ) if path.is_file() and not path.is_symlink() ]
    if len( found ) != 1: raise Refused( f"{len( found )} transcripts of session {session_id}" )
    with open( found[ 0 ], "rb" ) as f: shutil.copyfileobj( f, sink )


def processes_of( uid, keep, proc=None ):
    """Return the ids of a user's living processes, leaving out keep and ended ones."""
    found = []
    for entry in ( Path( "/proc" ) if proc is None else proc ).iterdir():
        if not entry.name.isdigit() or int( entry.name ) in keep: continue
        try:
            lines = dict( line.split( ":", 1 ) for line in ( entry / "status" ).read_text().splitlines() if ":" in line )
        except OSError:
            continue
        if str( uid ) in lines[ "Uid" ].split() and lines[ "State" ].split()[ 0 ] != "Z": found.append( int( entry.name ) )
    return found


def stop_all( home, source, sink, find=processes_of, kill=os.kill, clock=time.monotonic, sleep=time.sleep, run=subprocess.run, linger=LINGER_DIR ):
    """
    Stop the seat account's other processes, and answer only when none remains.

    Ensures:
        - the account's crontab and queued jobs are removed first, so neither starts a process again
        - NO_PROCESS_LEFT is written only after a look finds no process, crontab, queued job or lingering

    Raises:
        - Refused if a process is still there after STOP_SECONDS, or something could start one later
    """
    run( [ "crontab", "-r" ], capture_output=True )
    queued = run( [ "atq" ], capture_output=True, text=True ).stdout.split( "\n" )
    for line in queued:
        if line.split(): run( [ "atrm", line.split()[ 0 ] ], capture_output=True )
    keep     = { os.getpid(), os.getppid() }
    deadline = clock() + STOP_SECONDS
    while True:
        # One signal to every process this account may signal, so none can start another between a look and its end.
        try:
            kill( -1, signal.SIGKILL )
        except ProcessLookupError:
            pass
        alive = find( os.getuid(), keep )
        if not alive: break
        if clock() >= deadline: raise Refused( f"still running after {STOP_SECONDS} seconds: {alive}" )
        sleep( 0.2 )
    table = run( [ "crontab", "-l" ], capture_output=True, text=True )
    later = [ name for name, there in ( ( "crontab", table.returncode == 0 and table.stdout.strip() ),
                                        ( "at jobs", run( [ "atq" ], capture_output=True, text=True ).stdout.strip() ),
                                        ( "lingering", ( linger / home.name ).exists() ) ) if there ]
    if later: raise Refused( f"something could start a process later: {', '.join( later )}" )
    sink.write( b"NO_PROCESS_LEFT\n" )


def builds( tree, env, run ):
    """
    Say whether the client installs from its lockfile and builds, in the tested copy.

    Ensures:
        - the packages are those the committed lockfile names, and no install script of theirs runs
        - false when either step fails or runs past BUILD_SECONDS
    """
    for step in ( "ci --ignore-scripts", "run build" ):
        try:
            done = run( [ "npm", "--prefix", CLIENT_ROOT, *step.split() ], cwd=str( tree ), env=env, capture_output=True, timeout=BUILD_SECONDS )
        except ( OSError, subprocess.TimeoutExpired ):
            return False
        if done.returncode != 0: return False
    return True


def test( home, run_id, number, port, source, sink, run=subprocess.run, root=TEST_ROOT, clock=time.monotonic ):
    """
    Run the tests and the client build on a copy of the harness's tree.

    Requires:
        - root/<run id>-<number> is the harness's copy of the fetched commit; the seat account cannot write it
        - source holds the seat account's own sender key

    Ensures:
        - writes one JSON object, { client_builds, build_seconds, junit }
        - the tests run on a fresh copy, with a fresh empty home folder, no user site folder and a cleared environment

    Raises:
        - Refused if the copy is missing, or pytest wrote no report
    """
    source_tree = root / f"{check_id( RUN_ID, run_id, 'run id' )}-{check_id( NUMBER, number, 'number' )}"
    url         = f"http://127.0.0.1:{check_id( NUMBER, port, 'port' )}"
    if not source_tree.is_dir(): raise Refused( f"no test tree {source_tree}" )
    key = source.read( 4096 ).decode( "utf-8" ).strip()
    with tempfile.TemporaryDirectory( prefix="reuse-test-" ) as scratch:
        scratch = Path( scratch )
        tree    = scratch / "tree"
        shutil.copytree( source_tree, tree, symlinks=True )
        ( scratch / "home" ).mkdir()
        report = scratch / "junit.xml"
        env    = { "PATH" : "/usr/bin:/bin", "HOME" : str( scratch / "home" ), "PYTHONNOUSERSITE" : "1", "LUPIN_ROOT" : str( tree ),
                   "PYTHONPATH" : str( tree / "src" ), "EXPERIMENT_SERVER_URL" : url, "EXPERIMENT_NOTIFY_API_KEY" : key }
        done = run( [ PYTHON, "-m", "pytest", TEST_DIR, f"--junitxml={report}", "-q", "-p", "no:cacheprovider" ],
                    cwd=str( tree ), env=env, capture_output=True, timeout=TEST_SECONDS )
        if done.returncode not in ( 0, 1 ) or not report.is_file():
            raise Refused( f"pytest answered {done.returncode} with no report" )
        junit = report.read_text( encoding="utf-8", errors="replace" )
        # The build gets no sender key.
        env = { name : value for name, value in env.items() if name != "EXPERIMENT_NOTIFY_API_KEY" }
        # The build is timed apart from the tests.
        started = clock()
        built   = builds( tree, env, run )
        sink.write( json.dumps( { "client_builds" : built, "build_seconds" : clock() - started, "junit" : junit } ).encode( "utf-8" ) )


VERBS = { "put-start" : ( put_start, 1 ), "commits" : ( commits, 1 ), "transcript" : ( transcript, 2 ), "stop-all" : ( stop_all, 0 ), "test" : ( test, 3 ) }


def main( argv, source=None, sink=None, home=None, verbs=None, isolated=None ):
    """
    Run one verb.

    Ensures:
        - nothing runs unless Python was started with -I, so no file in the account's home is loaded into this program
        - returns 0 when it ran; 2 with a message when the verb or the count of its arguments is wrong, or it refused
    """
    source = sys.stdin.buffer if source is None else source
    sink   = sys.stdout.buffer if sink is None else sink
    home   = home_of_caller() if home is None else home
    isolated = sys.flags.isolated if isolated is None else isolated
    verbs    = VERBS if verbs is None else verbs
    try:
        if not isolated: raise Refused( "start this program with python3 -I" )
        if not argv or argv[ 0 ] not in verbs: raise Refused( f"the verbs are {', '.join( verbs )}" )
        function, count = verbs[ argv[ 0 ] ]
        if len( argv ) != count + 1: raise Refused( f"{argv[ 0 ]} takes {count} arguments" )
        function( home, *argv[ 1: ], source, sink )
    except Refused as refusal:
        print( f"REFUSED: {refusal}", file=sys.stderr )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
