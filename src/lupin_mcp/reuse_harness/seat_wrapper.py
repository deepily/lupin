"""
The one program the harness runs as lupin-seat, through one sudoers line.

It takes a fixed verb and checked ids, never a path, a prompt or a shell string. It uses the standard library only,
because an installed copy runs outside the repo.
"""
import ctypes
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

RUN_ID         = re.compile( r"[a-z0-9][a-z0-9-]{0,39}" )
SESSION_ID     = re.compile( r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}" )
NUMBER         = re.compile( r"[0-9]{1,5}" )
BRANCH         = "run"
SHARED_DATA    = Path( "/mnt/lupin-data/projects-data" )
LIVE_CHECKOUT  = "/mnt/lupin-data/lupin"    # the live server's checkout: the original client and jscpd, closed to the seat account by the lockout
RECORDS_FOLDER = "reuse-review"    # the INI key `reuse review data subdir`; this program reads no settings
RUN_RECORDS    = ".git/reuse-run"  # in a run's tree, where that run's own lookups write
TEST_ROOT      = Path( "/mnt/lupin-data/reuse-experiment/test-trees" )
TEST_DIR       = "src/tests/experiment_acceptance"
PYTHON         = "/mnt/lupin-data/reuse-experiment/lupin/.venv/bin/python"
BROWSERS       = "/mnt/lupin-data/reuse-experiment/browsers"
TEST_SECONDS   = 1800
CLIENT_ROOT    = "src/lupin_app/static"
# What the seat account must not read during a run. reuse-seat-lockout.sh closes these.
SEAT_MAY_ENTER = ( "lupin", "browsers", "uv-python", "uv-cache", "profiles", "test-trees" )    # of the experiment folder; every other entry is closed
IN_CHECKOUT    = ( ".venv", "src", "node_modules" )    # of the harness's checkout; every other entry is closed
IN_PACKAGES    = ( "typescript", )    # of its node_modules; every other package is closed, the duplicate detector jscpd among them
CLOSED_IN_SRC  = ( CLIENT_ROOT, "src/tests" )
PICTURES       = ( ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4" )
BUNDLE         = Path( "/mnt/lupin-data/lupin-wip.bundle" )
NAMED_AT_MOST  = 10
BUILD_SECONDS  = 600
BUILD_TAIL      = 1500    # bytes of a failed build step's output passed back to the harness
STOP_SECONDS   = 30
DUMPABLE       = 4    # prctl's PR_SET_DUMPABLE
SUBREAPER      = 36   # prctl's PR_SET_CHILD_SUBREAPER
SEAT_USER      = "lupin-seat"
LINGER_DIR     = Path( "/var/lib/systemd/linger" )
# What stays in the home between runs: Rick's two login files, and the folders the account keeps its programs and runs in.
KEEP           = frozenset( { ".claude/.credentials.json", ".claude.json", ".venvs", ".local", ".cache", "rights-clone", "runs" } )
MOVE_ALWAYS    = ( ".local/share/systemd", )
# The fleet verbs run a module of the harness's own checkout, which the seat account cannot write, as the seat account.
CHECKOUT       = "/mnt/lupin-data/reuse-experiment/lupin"
FLEET_MODULE   = "lupin_mcp.reuse_harness.seat_fleet"
SURFACE        = re.compile( r"check_exists|fetch_similar|read_capability|reuse-reviewer|crew" )
INPUT_BYTES    = 40 * 1024
USAGE_FIELDS   = ( "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens" )
USAGE_SECONDS  = 60    # the usage verb ends itself, because a kill from the harness reaches only sudo
LINE_BYTES     = 16 * 1024 * 1024
FLEET_SECONDS  = { "start" : 300, "seats" : 60, "wake" : 60, "dismiss" : 300, "probe" : 400 }
# git reads no system or user file and runs no hook, whatever the seat left in its home.
GIT            = [ "git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always" ]
GIT_ENV        = { "PATH" : "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM" : "1", "GIT_CONFIG_GLOBAL" : "/dev/null" }


class Refused( Exception ):
    """The wrapper will not do what was asked."""


class NotBuilt( Exception ):
    """The client did not install or build."""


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


def check_no_records( home ):
    """
    Refuse when this account can already read records of an earlier lookup.

    Requires:
        - the program runs as the seat account, so a folder it cannot open holds nothing the seat can read

    Ensures:
        - looks in <repo>/reuse-review of the projects-data folder beside the run folders, and of the shared one
        - looks in the records folder of every earlier run's tree
        - an empty folder is not a record

    Raises:
        - Refused naming every folder that holds a file
    """
    found = [ *( home / "runs" / "projects-data" ).glob( f"*/{RECORDS_FOLDER}" ), *SHARED_DATA.glob( f"*/{RECORDS_FOLDER}" ), *( home / "runs" ).glob( f"*/tree/{RUN_RECORDS}" ) ]
    held  = [ str( folder ) for folder in sorted( found ) if any( names for _, _, names in os.walk( folder ) ) ]
    if held: raise Refused( f"the seat account can read earlier lookup records; run reuse-seat-lockout.sh first, which closes the shared folder to it and moves earlier runs: {', '.join( held )}" )


def put_start( home, run_id, source, sink ):
    """
    Make the run's tree from the start commit, which arrives as a git bundle on source.

    Raises:
        - Refused if the run already has a tree, the account can read earlier lookup records, or the bundle cannot be fetched
    """
    tree = tree_of( home, run_id )
    check_no_records( home )
    if tree.exists(): raise Refused( f"run {run_id} already has a tree" )
    tree.mkdir( parents=True )
    run_git( tree, [ "init", "-q" ] )
    bundle = tree.parent / "start.bundle"
    with open( bundle, "wb" ) as f: shutil.copyfileobj( source, f )
    run_git( tree, [ "fetch", "-q", str( bundle ), "HEAD" ] )
    run_git( tree, [ "checkout", "-q", "-b", BRANCH, "FETCH_HEAD" ] )
    bundle.unlink()


def records( home, run_id, source, sink ):
    """
    Write the run's lookup records to sink as a tar; write nothing when the run made none.

    Raises:
        - Refused if the records folder is a link
    """
    folder = tree_of( home, run_id ) / RUN_RECORDS
    if folder.is_symlink(): raise Refused( f"{folder} is a link" )
    if not folder.is_dir(): return
    with tarfile.open( fileobj=sink, mode="w|" ) as tar: tar.add( folder, arcname="lookup-records" )


def drop_records( home, run_id, source, sink ):
    """
    Remove the run's lookup records, already copied, so that no later seat reads them.

    Raises:
        - Refused if the records folder is a link or cannot be removed
    """
    folder = tree_of( home, run_id ) / RUN_RECORDS
    try: shutil.rmtree( folder )
    except FileNotFoundError: return
    except OSError as error: raise Refused( f"{folder} could not be removed: {error}" ) from None


def commits( home, run_id, source, sink ):
    """Write the run branch to sink as a git bundle."""
    sink.write( run_git( tree_of( home, run_id ), [ "bundle", "create", "-", BRANCH ] ) )


def find_transcript( home, run_id, session_id ):
    """
    Return the one transcript file of a session.

    Raises:
        - Refused if there is no one regular file of that session
    """
    check_id( RUN_ID, run_id, "run id" )
    check_id( SESSION_ID, session_id, "session id" )
    found = [ path for path in ( home / ".claude" / "projects" ).glob( f"*/{session_id}.jsonl" ) if path.is_file() and not path.is_symlink() ]
    if len( found ) != 1: raise Refused( f"{len( found )} transcripts of session {session_id}" )
    return found[ 0 ]


def transcript( home, run_id, session_id, source, sink ):
    """
    Write one session's transcript to sink.

    Raises:
        - Refused if there is no one regular file of that session
    """
    with open( find_transcript( home, run_id, session_id ), "rb" ) as f: shutil.copyfileobj( f, sink )


def total_usage( lines ):
    """
    Add up a transcript's tokens, counting each reply once.

    Requires:
        - lines yields the transcript's lines as bytes

    Ensures:
        - a transcript repeats a reply's usage on several lines, so the last usage of each message id is kept and then summed
        - returns the four USAGE_FIELDS sums and replies, the number of message ids counted
        - a line that is not JSON, is no assistant message with an id and a usage, or holds a count that is not a whole number of 0 or more, adds nothing for it
    """
    last = {}
    for line in lines:
        try:
            row = json.loads( line )
        except ( ValueError, RecursionError ):
            continue
        message = row.get( "message" ) if isinstance( row, dict ) else None
        if not isinstance( message, dict ) or message.get( "role" ) != "assistant": continue
        if isinstance( message.get( "id" ), str ) and isinstance( message.get( "usage" ), dict ): last[ message[ "id" ] ] = message[ "usage" ]
    totals = { field : sum( used[ field ] for used in last.values() if type( used.get( field ) ) is int and used[ field ] >= 0 ) for field in USAGE_FIELDS }
    return dict( totals, replies=len( last ) )


def usage( home, run_id, session_id, source, sink, seconds=USAGE_SECONDS ):
    """
    Write one session's token totals to sink as JSON, inside a time limit of its own.

    Requires:
        - this runs on the main thread, where a signal handler may be set

    Ensures:
        - the process is ended by SIGALRM after seconds, whatever it is doing, so a reader the harness gave up on does not stay
        - reads line by line, at most LINE_BYTES at a time, and keeps one usage per reply
        - the alarm is off and the old handler is back when it returns

    Raises:
        - Refused if there is no one regular file of that session
    """
    before = signal.signal( signal.SIGALRM, signal.SIG_DFL )
    signal.alarm( seconds )
    try:
        with open( find_transcript( home, run_id, session_id ), "rb" ) as f:
            totals = total_usage( iter( lambda: f.readline( LINE_BYTES ), b"" ) )
        sink.write( json.dumps( totals ).encode( "utf-8" ) )
        sink.flush()
    finally:
        signal.alarm( 0 )
        signal.signal( signal.SIGALRM, before )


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


def name_of_caller():
    """Return the name of the account running this program, as the password file has it."""
    return pwd.getpwuid( os.getuid() ).pw_name


def check_seat_account( caller, target ):
    """
    Refuse to signal processes or remove a crontab unless both accounts are the seat account.

    Raises:
        - Refused if the running account or the one acted on is another
    """
    if caller != SEAT_USER or target != SEAT_USER:
        raise Refused( f"only {SEAT_USER} may stop its own processes: run by {caller}, aimed at {target}" )


def leave_behind( home, run_id, keep=KEEP, move_always=MOVE_ALWAYS, stamp=None ):
    """
    Move what is not on the keep list into the run's left-behind folder; delete nothing.

    Requires:
        - run_id has been checked against the run id pattern

    Ensures:
        - a name on the keep list stays; a name that only holds a kept path is entered and its other entries are moved
        - the paths in move_always are moved even when they sit inside a kept folder
        - a link is moved as a link and never followed, and the two login files are never touched
        - returns the folder the things were moved into, or None when nothing moved
    """
    target = home / "runs" / run_id / "left-behind" / ( f"{time.strftime( '%Y%m%dT%H%M%S' )}-{time.monotonic_ns()}" if stamp is None else stamp )
    moved  = []

    def move( path ):
        destination = target / path.relative_to( home )
        destination.parent.mkdir( parents=True, exist_ok=True )
        os.rename( path, destination )
        moved.append( path )

    for relative in move_always:
        if os.path.lexists( home / relative ): move( home / relative )

    def sweep( folder, prefix ):
        for entry in sorted( folder.iterdir() ):
            relative = prefix + entry.name
            if relative in keep: continue
            holds = any( name.startswith( relative + "/" ) for name in keep )
            if holds and entry.is_dir() and not entry.is_symlink(): sweep( entry, relative + "/" )
            else: move( entry )

    sweep( home, "" )
    return target if moved else None


def queued_jobs( run ):
    """
    Return the queued at jobs, one per line; a host without atq has none.

    Raises:
        - whatever else the run call raises; only a missing program means no jobs
    """
    try:
        return run( [ "atq" ], capture_output=True, text=True ).stdout
    except FileNotFoundError:
        return ""


def stop_all( home, run_id, source, sink, find=processes_of, kill=os.kill, clock=time.monotonic, sleep=time.sleep, run=subprocess.run, linger=LINGER_DIR, caller=name_of_caller, home_keep=KEEP, move_always=MOVE_ALWAYS ):
    """
    Stop the seat account's other processes, and answer only when none remains.

    Ensures:
        - nothing is touched unless the running account and the home's account are both lupin-seat
        - the account's crontab and queued jobs are removed first, so neither starts a process again; a host without atq has no queued jobs
        - a failure while removing them does not stop the kill; the processes are stopped, then it refuses
        - once no process is left, everything in the home off the keep list is moved to runs/<run id>/left-behind/, never deleted
        - NO_PROCESS_LEFT is written only after a look finds no process, crontab, queued job or lingering

    Raises:
        - Refused if a process is still there after STOP_SECONDS, if the crontab or queued jobs could not be cleared, or something could start one later
    """
    # Nothing below runs for any other account: it removes a crontab and signals every process it may.
    check_seat_account( caller(), home.name )
    # A failure here must not stop the kill below: the processes go first, and the refusal follows.
    unclear = None
    try:
        run( [ "crontab", "-r" ], capture_output=True )
        for line in queued_jobs( run ).split( "\n" ):
            if line.split(): run( [ "atrm", line.split()[ 0 ] ], capture_output=True )
    except Exception as error:
        unclear = f"the crontab or queued jobs could not be cleared: {type( error ).__name__}: {error}"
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
    if unclear is not None: raise Refused( f"every process is stopped, but {unclear}" )
    leave_behind( home, check_id( RUN_ID, run_id, "run id" ), home_keep, move_always )
    table = run( [ "crontab", "-l" ], capture_output=True, text=True )
    later = [ name for name, there in ( ( "crontab", table.returncode == 0 and table.stdout.strip() ),
                                        ( "at jobs", queued_jobs( run ).strip() ),
                                        ( "lingering", ( linger / home.name ).exists() ) ) if there ]
    if later: raise Refused( f"something could start a process later: {', '.join( later )}" )
    sink.write( b"NO_PROCESS_LEFT\n" )


def check_tree( root, run_id, number ):
    """
    Return the harness's copy of one fetched commit.

    Raises:
        - Refused if an id is wrong or the copy is missing
    """
    tree = root / f"{check_id( RUN_ID, run_id, 'run id' )}-{check_id( NUMBER, number, 'number' )}"
    if not tree.is_dir(): raise Refused( f"no test tree {tree}" )
    return tree


def copy_into( source_tree, scratch ):
    """
    Copy a tree into a scratch folder, and build an environment to run it in.

    Ensures:
        - returns ( the copy, an environment holding nothing of the caller's )
    """
    tree = scratch / "tree"
    shutil.copytree( source_tree, tree, symlinks=True )
    ( scratch / "home" ).mkdir()
    env = { "PATH" : "/usr/bin:/bin", "HOME" : str( scratch / "home" ), "PYTHONNOUSERSITE" : "1", "LUPIN_ROOT" : str( tree ),
            "PYTHONPATH" : str( tree / "src" ) }
    return tree, env


def test( home, run_id, number, port, source, sink, run=subprocess.run, root=TEST_ROOT ):
    """
    Run the acceptance tests on a copy of the harness's tree and write the junit report.

    Requires:
        - root/<run id>-<number> is the harness's copy of the fetched commit; the seat account cannot write it
        - source holds the seat account's own sender key

    Ensures:
        - the tests run on a fresh copy, with a fresh empty home folder, no user site folder and a cleared environment

    Raises:
        - Refused if the copy is missing, or pytest wrote no report
    """
    source_tree = check_tree( root, run_id, number )
    url         = f"http://127.0.0.1:{check_id( NUMBER, port, 'port' )}"
    key         = source.read( 4096 ).decode( "utf-8" ).strip()
    with tempfile.TemporaryDirectory( prefix="reuse-test-" ) as scratch:
        tree, env = copy_into( source_tree, Path( scratch ) )
        report    = Path( scratch ) / "junit.xml"
        env.update( { "EXPERIMENT_SERVER_URL" : url, "EXPERIMENT_NOTIFY_API_KEY" : key, "PLAYWRIGHT_BROWSERS_PATH" : BROWSERS } )
        done = run( [ PYTHON, "-m", "pytest", TEST_DIR, f"--junitxml={report}", "-q", "-p", "no:cacheprovider" ],
                    cwd=str( tree ), env=env, capture_output=True, timeout=TEST_SECONDS )
        if done.returncode not in ( 0, 1 ) or not report.is_file():
            raise Refused( f"pytest answered {done.returncode} with no report" )
        sink.write( report.read_bytes() )


def run_step( argv, cwd, env, output=subprocess.DEVNULL, popen=subprocess.Popen, killpg=os.killpg ):
    """
    Run one build step in its own group, output to a file or discarded, and return its code.

    Ensures:
        - no pipe or stream of this program is handed to the step
        - a step past BUILD_SECONDS has its whole group killed, and returns None; so does one that cannot start
    """
    try:
        child = popen( argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT if output != subprocess.DEVNULL else subprocess.DEVNULL, start_new_session=True )
    except OSError:
        return None
    try:
        return child.wait( timeout=BUILD_SECONDS )
    except subprocess.TimeoutExpired:
        killpg( child.pid, signal.SIGKILL )
        child.wait()
        return None


def tail_of( log ):
    """Return the last BUILD_TAIL bytes of an open build log as text."""
    size = log.seek( 0, os.SEEK_END )
    log.seek( max( 0, size - BUILD_TAIL ) )
    return log.read().decode( "utf-8", "replace" ).strip()


def stamps_of( folder ):
    """Return the size and time of each regular file of a folder, packages left out."""
    found = {}
    for where, folders, names in os.walk( folder ):
        folders[ : ] = [ name for name in folders if name != "node_modules" ]
        for name in names:
            path  = Path( where ) / name
            about = path.lstat()
            if stat.S_ISREG( about.st_mode ): found[ str( path.relative_to( folder ) ) ] = ( about.st_size, about.st_mtime_ns )
    return found


def descendants_of( pid, proc=None ):
    """Return the ids of the living processes under pid, at any depth."""
    parents, ended = {}, set()
    for entry in ( Path( "/proc" ) if proc is None else proc ).iterdir():
        if not entry.name.isdigit(): continue
        try:
            lines = dict( line.split( ":", 1 ) for line in ( entry / "status" ).read_text().splitlines() if ":" in line )
        except OSError:
            continue
        parents[ int( entry.name ) ] = int( lines[ "PPid" ] )
        if lines[ "State" ].split()[ 0 ] == "Z": ended.add( int( entry.name ) )
    under, frontier = [], { pid }
    while frontier:
        frontier = { child for child, parent in parents.items() if parent in frontier }
        under.extend( sorted( frontier - ended ) )
    return under


def reap():
    """Collect every ended child, so none stays behind as an entry."""
    try:
        while os.waitpid( -1, os.WNOHANG )[ 0 ]: pass
    except ChildProcessError:
        pass


def end_descendants( find=descendants_of, kill=os.kill, collect=reap, clock=time.monotonic, sleep=time.sleep ):
    """
    Stop every process under this one, and return when none lives.

    Requires:
        - this program adopts orphans, so a process that left its parent is still under it

    Raises:
        - Refused if one still lives after STOP_SECONDS
    """
    deadline = clock() + STOP_SECONDS
    while True:
        collect()
        alive = find( os.getpid() )
        if not alive: return
        if clock() >= deadline: raise Refused( f"the build left processes running: {alive}" )
        for pid in alive:
            try:
                kill( pid, signal.SIGKILL )
            except ProcessLookupError:
                pass
        sleep( 0.1 )


def build( home, run_id, number, source, sink, step=run_step, end=None, root=TEST_ROOT ):
    """
    Build the client from its lockfile on a copy of the tree, and write what it made.

    Ensures:
        - every process the build started is stopped before anything is written, one that left its group included
        - writes a tar of the regular files the build made or changed under the client folder, packages left out
        - the packages are those the committed lockfile names, and no install script of theirs runs

    Raises:
        - Refused if the copy is missing
        - NotBuilt when either step fails, cannot start or runs past BUILD_SECONDS, ending with the last BUILD_TAIL characters the step wrote
    """
    source_tree = check_tree( root, run_id, number )
    with tempfile.TemporaryDirectory( prefix="reuse-build-" ) as scratch:
        tree, env = copy_into( source_tree, Path( scratch ) )
        for args in ( "ci --ignore-scripts", "run build" ):
            if args.startswith( "ci" ): before = stamps_of( tree / CLIENT_ROOT )
            with open( Path( scratch ) / "step.log", "w+b" ) as log:
                code = step( [ "npm", "--prefix", CLIENT_ROOT, *args.split() ], str( tree ), env, output=log )
                ( end_descendants if end is None else end )()
                if code != 0:
                    raise NotBuilt( f"npm {args} failed: {tail_of( log )}" )
        client = tree / CLIENT_ROOT
        with tarfile.open( fileobj=sink, mode="w|" ) as tar:
            for name, stamp in sorted( stamps_of( client ).items() ):
                if before.get( name ) != stamp: tar.add( client / name, arcname=f"{CLIENT_ROOT}/{name}", recursive=False )


def readable( path ):
    """Return True when the running account can read a file, or list or enter a folder."""
    return os.access( path, os.R_OK ) or ( os.path.isdir( path ) and os.access( path, os.X_OK ) )


def open_to_seat( home, run_id, checkout, root, bundle, live ):
    """
    List what a run must not read and the running account still can.

    Ensures:
        - every entry of the experiment folder, the checkout's parent, but those in SEAT_MAY_ENTER
        - every entry of the checkout but those in IN_CHECKOUT, the folders CLOSED_IN_SRC, and pictures outside .venv and node_modules
        - every entry of node_modules but those in IN_PACKAGES, and node_modules itself when it can be entered and not listed
        - the pushed git bundle, every copy of a tree under root that is not this run's, and every other run in the home
        - the old full checkout in the home, and the live checkout
    """
    closed  = [ path for path in sorted( checkout.parent.iterdir() ) if path.name not in SEAT_MAY_ENTER ]
    closed += [ path for path in sorted( checkout.iterdir() ) if path.name not in IN_CHECKOUT ]
    closed += [ checkout / name for name in CLOSED_IN_SRC ] + [ bundle, home / "rights-clone", Path( live ) ]
    packages = checkout / "node_modules"
    if os.access( packages, os.R_OK ): closed += [ path for path in sorted( packages.iterdir() ) if path.name not in IN_PACKAGES ]
    elif os.access( packages, os.X_OK ): closed.append( packages )
    found   = [ path for path in closed if readable( path ) ]
    for where, folders, names in os.walk( checkout ):
        folders[ : ] = sorted( name for name in folders if name not in ( ".venv", "node_modules" ) and Path( where, name ) not in found )
        found += [ Path( where, name ) for name in sorted( names ) if name.lower().endswith( PICTURES ) and readable( Path( where, name ) ) ]
    own = re.compile( rf"{re.escape( run_id )}-{NUMBER.pattern}" )
    for folder, mine in ( ( root, own.fullmatch ), ( home / "runs", run_id.__eq__ ) ):
        if not os.access( folder, os.R_OK ): continue
        found += [ path for path in sorted( folder.iterdir() ) if not mine( path.name ) and readable( path ) ]
    return found


def locked( home, run_id, source, sink, checkout=CHECKOUT, root=TEST_ROOT, bundle=BUNDLE, live=LIVE_CHECKOUT ):
    """
    Answer that the account is locked out only when it can read nothing a run must not read.

    Raises:
        - Refused if the folder the reuse server runs from cannot be read, so the answer would prove nothing
        - Refused naming what is still open
    """
    check_id( RUN_ID, run_id, "run id" )
    checkout = Path( checkout )
    if not readable( checkout / "src" / "lupin_mcp" ): raise Refused( f"{checkout}/src/lupin_mcp cannot be read, so this check proves nothing" )
    found = open_to_seat( home, run_id, checkout, root, bundle, live )
    if found:
        named = ", ".join( str( path ) for path in found[ :NAMED_AT_MOST ] )
        raise Refused( f"the seat account can read {len( found )} path(s) it must not; run reuse-seat-lockout.sh: {named}" )
    sink.write( b"LOCKED\n" )


def run_fleet( action, args, home, source, sink, run=subprocess.run ):
    """
    Run one fleet verb of the checkout as this account, with a built environment.

    Ensures:
        - the program, the module and the environment are fixed here; the caller supplies only checked ids and the verb's input
        - the module's own refusal is passed on; any other failure says only that it failed, so no file body or path leaks

    Raises:
        - Refused if the module refuses, fails, or runs past the verb's seconds
    """
    env = { "PATH" : "/usr/bin:/bin", "HOME" : str( home ), "PYTHONNOUSERSITE" : "1", "LUPIN_ROOT" : CHECKOUT, "PYTHONPATH" : f"{CHECKOUT}/src" }
    try:
        done = run( [ PYTHON, "-s", "-B", "-m", FLEET_MODULE, action, *args ], cwd=CHECKOUT, env=env, input=source.read( INPUT_BYTES ),
                    capture_output=True, timeout=FLEET_SECONDS[ action ] )
    except subprocess.TimeoutExpired:
        raise Refused( f"{action} ran past {FLEET_SECONDS[ action ]} seconds" ) from None
    if done.returncode == 2 and done.stderr.startswith( b"REFUSED: " ): raise Refused( done.stderr.decode( "utf-8", "replace" ).strip()[ 9 : 509 ] )
    if done.returncode != 0: raise Refused( f"{action} failed with {done.returncode}" )
    sink.write( done.stdout )


def fleet_verb( action, patterns ):
    """
    Make the verb that runs one fleet action.

    Ensures:
        - each argument must whole-match its pattern before anything runs; the patterns are run id, number, session id or surface, in the order the verb takes them
    """
    def verb( home, *given ):
        *args, source, sink = given
        for pattern, value in zip( patterns, args ): check_id( pattern, value, "value" )
        run_fleet( action, args, home, source, sink )
    return verb


def check_seat_caller( caller=name_of_caller, uid=os.getuid ):
    """
    Refuse to run as root or as any account but the seat account.

    Raises:
        - Refused if the user id is 0 or the account is not lupin-seat, so a sudoers line that named another account stops the program instead of using it
    """
    if uid() == 0 or caller() != SEAT_USER: raise Refused( f"this program runs only as {SEAT_USER}" )


def hide_from_own_account( libc=None ):
    """
    Make this process non-dumpable, and the parent of any orphan under it.

    A program of the same account then cannot open its streams or trace it, and none can leave it.

    Raises:
        - Refused if the kernel will not do it
    """
    libc = ctypes.CDLL( None, use_errno=True ) if libc is None else libc
    if libc.prctl( DUMPABLE, 0, 0, 0, 0 ) != 0: raise Refused( "this process could not be made non-dumpable" )
    if libc.prctl( SUBREAPER, 1, 0, 0, 0 ) != 0: raise Refused( "this process could not adopt orphans" )


VERBS = { "records" : ( records, 1 ), "drop-records" : ( drop_records, 1 ), "put-start" : ( put_start, 1 ), "commits" : ( commits, 1 ), "transcript" : ( transcript, 2 ), "usage" : ( usage, 2 ), "stop-all" : ( stop_all, 1 ), "test" : ( test, 3 ), "build" : ( build, 2 ), "locked" : ( locked, 1 ),
          "start" : ( fleet_verb( "start", ( RUN_ID, NUMBER ) ), 2 ), "seats" : ( fleet_verb( "seats", ( RUN_ID, ) ), 1 ),
          "wake" : ( fleet_verb( "wake", ( RUN_ID, SESSION_ID, NUMBER ) ), 3 ), "dismiss" : ( fleet_verb( "dismiss", ( RUN_ID, SESSION_ID ) ), 2 ),
          "probe" : ( fleet_verb( "probe", ( RUN_ID, SURFACE, NUMBER ) ), 3 ) }


def main( argv, source=None, sink=None, home=None, verbs=None, isolated=None, hide=hide_from_own_account, check_caller=check_seat_caller ):
    """
    Run one verb.

    Ensures:
        - nothing runs unless Python was started with -I, so no file in the account's home is loaded into this program
        - nothing runs as root or as any account but lupin-seat
        - returns 0 when it ran; 3 when the client did not build; 2 with a message when the verb or the count of its arguments is wrong, or it refused
    """
    source = sys.stdin.buffer if source is None else source
    sink   = sys.stdout.buffer if sink is None else sink
    home   = home_of_caller() if home is None else home
    isolated = sys.flags.isolated if isolated is None else isolated
    verbs    = VERBS if verbs is None else verbs
    try:
        if not isolated: raise Refused( "start this program with python3 -I" )
        check_caller()
        # Before anything of the seat's runs as a child of this program.
        hide()
        if not argv or argv[ 0 ] not in verbs: raise Refused( f"the verbs are {', '.join( verbs )}" )
        function, count = verbs[ argv[ 0 ] ]
        if len( argv ) != count + 1: raise Refused( f"{argv[ 0 ]} takes {count} arguments" )
        function( home, *argv[ 1: ], source, sink )
    except NotBuilt as failure:
        print( f"NOT_BUILT: {failure}", file=sys.stderr )
        return 3
    except Refused as refusal:
        print( f"REFUSED: {refusal}", file=sys.stderr )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
