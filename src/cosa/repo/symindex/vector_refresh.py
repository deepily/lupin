"""
The daily job that keeps the stored vector set current.

A run is due once per local day, from 10:00 on, next to the wiki-librarian tick. It ensures the index,
writes the missing purpose lines and rebuilds the vectors. It does nothing when three things hold.
The live set was built from the current index. Its engines still match the server. No pin lacks a purpose line.

Otherwise it rebuilds through candidate_build.run. That swaps the new set in by rename, straight into
the shared reuse-review vectors folder. Rick approved that write in design section 5.4.

A job that dies leaves the live set and the stored purpose lines as they were. A purpose-line batch
that times out is retried once, and a second timeout ends the run with the failure named.

A run that leaves the set fresh drops the open stale-set row, as the daily tick does.

Exit 0 means nothing was due, the set was already fresh, or the set was rebuilt.
Exit 1 means the run could not finish, or an install was refused.
Exit 2 means a named candidate-stage error stopped the run.
Exit 3 means the job is switched off.
Exit 4 means another build holds the build lock.
"""
import argparse
import datetime
import json
import os
import pathlib
import subprocess
import sys

from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import build as sx_build
from cosa.repo.symindex import candidate_build as cb
from cosa.repo.symindex import librarian_tick as lt
from cosa.repo.symindex import model_server_power as msp
from cosa.repo.symindex.candidates import freshness as fr
from cosa.repo.symindex.candidates import purpose_lines as pl
from cosa.repo.symindex.candidates import storage_paths as sp
from cosa.repo.symindex.candidates import vector_store as vs
from cosa.repo.symindex.candidates.errors import CandidateError, BUILD_LOCK_HELD
from cosa.repo.symindex.paths import data_dir, default_out_dir
from cosa.rest import job_registry as jr
from lupin_mcp import job_summary as js
from lupin_mcp import job_summary_adapters as jsa

CRON_TAG       = "# reuse-vector-refresh-lupin"
CRON_SCHEDULE  = "47 10 * * *"
ENABLED_KEY    = "reuse vector refresh enabled"
FOLDER         = "refresh"
SCRIPT_NAME    = "reuse-vector-refresh.sh"
STATE_NAME     = "refresh-state.json"
LOG_NAME       = "refresh.log"
ENV_FILE_REL   = ".lupin/reuse-vector-refresh.env"
LOCK_OWNER     = "reuse-vector-refresh"
CARRIED_ENV    = ( "DEEPILY_DATA_DIR", "PLANNING_IS_PROMPTING_ROOT" )
ATTEMPTS       = 2
EXIT_OK        = 0
EXIT_FAILED    = 1
EXIT_NAMED     = 2
EXIT_DISABLED  = 3
EXIT_LOCK_HELD = 4


def refresh_dir( root ):
    """
    Name the folder that holds the job's state file and log.

    Requires:
        - root is the main checkout

    Ensures:
        - returns <reuse-review data dir>/refresh; nothing is created
    """
    return data_dir( root ) / FOLDER


def missing_purpose_lines( entries, purpose_store, screen, settled=() ):
    """
    Count the sendable pins that have no stored purpose line.

    Requires:
        - entries are the public symbols of an index generation
        - screen is a Screen from purpose_lines.default_screen
        - settled are pins the last build for this index could not get a line for

    Ensures:
        - returns the number of distinct pins the screen lets through that purpose_store holds no line for
        - a settled pin is not counted, so a pin the writer never answers is not rebuilt for every day
    """
    stored      = pl.load_lines( purpose_store )
    skipped     = set( settled )
    sendable, _ = screen.sendable( entries )
    return len( { e[ "pin" ] for e in sendable if e[ "pin" ] not in stored and e[ "pin" ] not in skipped } )


def check_fresh( live, header, entries, purpose_store, client, screen ):
    """
    Say whether the live vector set needs no work.

    Requires:
        - header is the parsed header.json of the ensured index; entries are its public symbols
        - client has info()
        - screen is a Screen from purpose_lines.default_screen

    Ensures:
        - returns ( True, "fresh" ) only when the set records an index manifest equal to the index's,
          its manifest is readable, its engines match what the server reports, and every sendable pin
          has a stored purpose line or is listed in the set's settled_pins for this index
        - otherwise returns ( False, reason ) with the first reason found
        - an engine mismatch or an engine that is not loaded is a reason, not an error
        - a switched-off model server leaves the engines unchecked and is never switched on here
    """
    info = fr.read_build_info( live )
    if info is None: return False, "the live set has no build info"
    if info[ "index_manifest" ] != fr.index_manifest( header ): return False, "the index changed since the set was built"
    manifest = fr.read_manifest( live )
    if manifest is None: return False, "the live set's manifest cannot be read"
    try:
        vs.check_engines( manifest, client.info() )
    except msp.ServerOff:
        pass                                                           # a fresh check never switches the server on
    except CandidateError as e:
        return False, f"engines: {e.code}"
    missing = missing_purpose_lines( entries, purpose_store, screen, info.get( "settled_pins", [] ) )
    if missing: return False, f"{missing} pins have no purpose line"
    return True, "fresh"


def set_counts( root, config=None, environ=None, screen=None ):
    """
    Count the rows of the live vector set and of the index, from disk.

    Requires:
        - root is the checkout whose set is meant
    Ensures:
        - returns { vector_rows, index_rows }: the live manifest's row count, and the distinct ids of the current index that pass the screen
        - a count that cannot be read is None; nothing is built, written or raised
    """
    out = { "vector_rows": None, "index_rows": None }
    try:
        manifest           = fr.read_manifest( sp.candidate_dir( "vectors", data_dir( root ), config, environ ) )
        out[ "vector_rows" ] = None if manifest is None else manifest.get( "rows" )
        gen                = sx_build.current_generation( default_out_dir( root ) )
        screen             = screen if screen is not None else pl.default_screen()
        if gen is not None: out[ "index_rows" ] = len( { e[ "id" ] for e in screen.sendable( sx_build.read_searchable( gen ) )[ 0 ] } )
    except ( CandidateError, OSError, ValueError, KeyError ) as error:
        print( f"vector refresh could not count its rows: {error}", file=sys.stderr )
    return out


def _finish( state_path, state, now ):
    """Write the state file with the attempt time, and return the dict written."""
    state = { **state, "last_attempt_at": now.isoformat( timespec="seconds" ) }
    lt.write_state( state_path, state )
    return state


def run_refresh( root, writer, client, state_path, now, force=False, log=print, config=None, environ=None, screen=None, run_fn=None ):
    """
    Run one refresh.

    Requires:
        - root is the main checkout; writer takes ids and returns { id: purpose }; client has embed and info
        - now is a datetime in local time
        - run_fn stands in for candidate_build.run, or is None

    Ensures:
        - returns ( exit_code, summary dict )
        - nothing is done and 0 is returned when the run is not due and force is False
        - a fresh set ends the run with outcome "fresh" and the day recorded
        - a rebuild is attempted up to the module's attempt count, and only a TimeoutError is retried
        - last_run_date is recorded only for a fresh set or a finished build, so a failed day is due again at the next tick
        - a failure records last_outcome "failed" and last_error, and keeps the previous last_run_date and built_at
        - an info reply of the wrong shape (KeyError or TypeError) is such a failure and returns EXIT_FAILED
        - a held build lock returns EXIT_LOCK_HELD and leaves the state file untouched
    """
    state = lt.read_state( state_path )
    if not force and not lt.due( now, state ): return EXIT_OK, { "ran": False, "reason": "not due" }
    screen   = screen if screen is not None else pl.default_screen()
    run_fn   = run_fn if run_fn is not None else cb.run
    try:
        data      = data_dir( root )
        live      = sp.candidate_dir( "vectors", data, config, environ )
        purpose   = sp.candidate_dir( "purpose", data, config, environ )
        gen       = sx_build.ensure( root )
        header    = sx_build.read_header( gen )
        entries   = sx_build.read_searchable( gen )
        fresh, why = check_fresh( live, header, entries, purpose / "purpose.jsonl", client, screen )
        if fresh:
            summary = { "ran": True, "outcome": "fresh", "reason": why }
            _finish( state_path, { "last_run_date": now.date().isoformat(), "last_outcome": "fresh", "last_error": None,
                                   "built_at": ( fr.read_build_info( live ) or {} ).get( "built_at" ) }, now )
            log( "refresh finished: " + json.dumps( summary, sort_keys=True ) )
            return EXIT_OK, summary
        log( f"refresh needed: {why}" )
        last_error = None
        for attempt in range( 1, ATTEMPTS + 1 ):
            try:
                report = run_fn( root, writer, client, screen=screen, config=config, environ=environ )
                break
            except TimeoutError as e:
                last_error = f"TimeoutError: {e}"
                log( f"refresh attempt {attempt} of {ATTEMPTS} timed out: {e}" )
        else:
            return _fail( state_path, state, now, last_error, log, EXIT_FAILED )
    except CandidateError as e:
        if e.code == BUILD_LOCK_HELD:
            log( f"refresh skipped: {e}" )
            return EXIT_LOCK_HELD, { "ran": False, "reason": e.code }
        return _fail( state_path, state, now, str( e ), log, EXIT_NAMED )
    except ( RuntimeError, ValueError, OSError, KeyError, TypeError ) as e:
        return _fail( state_path, state, now, f"{type( e ).__name__}: {e}", log, EXIT_FAILED )
    summary = { "ran": True, "outcome": "built", "reason": why, "rows": report[ "rows" ], "manifest_hash": report[ "manifest_hash" ],
                "purposes_written": report[ "purposes" ][ "written" ], "seconds": report[ "seconds" ], "built_at": report[ "built_at" ],
                "vectors": report[ "vectors" ] }
    _finish( state_path, { "last_run_date": now.date().isoformat(), "last_outcome": "built", "last_error": None, "built_at": report[ "built_at" ],
                           "last_seconds": report[ "seconds" ], "rows": report[ "rows" ], "manifest_hash": report[ "manifest_hash" ] }, now )
    log( "refresh finished: " + json.dumps( summary, sort_keys=True ) )
    return EXIT_OK, summary


def _fail( state_path, previous, now, error, log, code ):
    """
    Record a failed run and build its answer.

    Ensures:
        - the state keeps the previous last_run_date and built_at, and gains last_outcome failed and last_error
        - returns ( code, summary )
    """
    log( f"refresh could not finish: {error}" )
    kept = { k: previous[ k ] for k in ( "last_run_date", "built_at" ) if k in previous }
    _finish( state_path, { **kept, "last_outcome": "failed", "last_error": error }, now )
    return code, { "ran": False, "outcome": "failed", "reason": error }


def env_file_path( environ ):
    """
    Name the owner-only file that holds the test login for this host.

    Requires:
        - environ maps names to values; the home folder entry may be absent

    Ensures:
        - returns the absolute path under the home folder, ENV_FILE_REL
        - the verb push-test-mock-login of lupin-vm.sh writes the same path
    """
    return os.path.join( environ.get( "HOME" ) or os.path.expanduser( "~" ), ENV_FILE_REL )


def carried_env( environ ):
    """
    Pick the host settings a cron run needs and cron's bare environment lacks.

    Requires:
        - environ maps names to values

    Ensures:
        - returns { name: value } for each name in CARRIED_ENV that is set and not empty
        - DEEPILY_DATA_DIR decides where the vector set lives; PLANNING_IS_PROMPTING_ROOT finds the crontab lock
    """
    return { name: environ[ name ] for name in CARRIED_ENV if environ.get( name ) }


def cron_lines( root, python, log_path, env_path, carried=None ):
    """
    Build the two cron lines.

    Requires:
        - root is the main checkout path; python is the interpreter path
        - env_path is the credential file, from env_file_path
        - carried is None or { name: value }, from carried_env

    Ensures:
        - returns [ daily line, reboot line ], each ending with CRON_TAG
        - each line sets REUSE_VECTOR_REFRESH_ENV to env_path
        - each line sets every name in carried to its value, so a run sees the same data folder the install saw
        - the daily line is inside the 10:00 to 13:00 window
        - each line runs the wrapper script, which sources the credential file named in REUSE_VECTOR_REFRESH_ENV
        - the reboot line gives a slow start 240 seconds before the run, after the librarian's 120
    """
    extra = "".join( f"{name}={value} " for name, value in ( carried or {} ).items() )
    run = f"cd {root} && LUPIN_ROOT={root} {extra}REUSE_VECTOR_REFRESH_PYTHON={python} REUSE_VECTOR_REFRESH_ENV={env_path} {root}/src/scripts/{SCRIPT_NAME} >> {log_path} 2>&1 {CRON_TAG}"
    return lt.cron_lines_for( run, CRON_SCHEDULE, 240 )


def live_closer( root, environ, log ):
    """
    Build the Librarian that can close one repo's stale row in the live store.

    Requires:
        - root is a registered repo's main checkout or worktree

    Ensures:
        - returns ( librarian, other_title_prefix ) for the repo's wiki-librarian registry row
        - other_title_prefix is None for Lupin and the repo's title prefix otherwise

    Raises:
        - ValueError for an unregistered repo, a bad repo setting or a missing registry row
    """
    import cosa.utils.util as cu
    context = chs.repo_context( root )
    name    = context[ "name" ]
    row     = jr.row_of_run( jr.load_registry( cu.get_project_root() ), lt.JOB_NAME, f"wiki-librarian-{name}", None )
    pending = os.path.join( lt.data_dir( root ), lt.PENDING_NAME )
    return lt._live_librarian( environ, pending, log, context, row ), None if name == chs.DEFAULT_REPO else context[ "title_prefix" ]


def write_status( root, now, environ, log, closer_factory=None ):
    """
    Write vector-status.json beside the state file and close an outdated stale row.

    Requires:
        - log is a callable taking one line
        - closer_factory is live_closer or a stand-in with its arguments and answer, or None to close nothing

    Ensures:
        - calls vector_status.check with no librarian, so the status file is rewritten and no store row is filed
        - a closer that cannot be built is logged and the status file is still written
        - an OSError, ValueError or CandidateError from the check is logged and never raised
    """
    from cosa.repo.symindex import vector_status                       # imported here because vector_status imports this module
    closer, other = None, None
    if closer_factory is not None:
        try: closer, other = closer_factory( root, environ, log )
        except ( OSError, ValueError, RuntimeError ) as error: log( f"the stale row cannot be closed: {error}" )
    try: vector_status.check( root, now, environ=environ, log=log, closer=closer, other_title_prefix=other )
    except ( OSError, ValueError, RuntimeError, CandidateError ) as error: log( f"vector status check failed: {error}" )


def main( argv=None, environ=None, now=None, out=sys.stdout, err=sys.stderr, crontab_cmd=None, writer_factory=None, client=None, enabled_fn=None, counts_fn=None, closer_factory=None, power_factory=None ):
    """
    Run the command line.

    Requires:
        - argv is a list of arguments, or None for sys.argv

    Ensures:
        - with no mode flag, runs one refresh and returns its exit code
        - a run started by hand (--force, or LUPIN_JOB_TRIGGER "hand" as Run now sets it) skips the not-due check
        - a job that is switched off logs one line and returns EXIT_DISABLED before the index is built
        - --print-install prints the cron lines and changes nothing
        - --install is retired: it prints the cron_generate command and returns 1
        - --uninstall and --status go through the librarian's locked crontab editor with this job's tag
        - an InstallRefused or a RuntimeError prints one line to err and returns 1
        - a worktree root or a missing credential prints the named error as JSON, records the failed run and returns EXIT_NAMED
        - every run record carries set_counts' row counts; counts_fn is a callable () standing in for it
        - with a Cloud Run model server configured, a setting left on by a dead build is repaired first, even when
          the job is switched off; a job whose app server embeds through it switches it on only at the first text to
          embed and restores it before the run is recorded; a restore that fails turns a 0 exit into EXIT_FAILED
        - power_factory is a callable ( log=log ) standing in for model_server_power.from_config
        - closer_factory is handed to write_status; the process entry point passes live_closer, and None closes nothing
        - writes vector-status.json beside the state file and files no row on every exit past the folder lookup: a run, a switched-off exit, a worktree or credential refusal, and a run_refresh exception (written before it is re-raised); a check that fails is logged and leaves the exit code alone
        - the one exit that writes nothing is a refresh_dir refusal, because the status file's folder is what failed
    """
    environ = os.environ if environ is None else environ
    now     = now or datetime.datetime.now()
    parser  = argparse.ArgumentParser( prog="python -m cosa.repo.symindex.vector_refresh", description=__doc__.split( "\n\n" )[ 0 ] )
    mode    = parser.add_mutually_exclusive_group()
    for flag in ( "--install", "--uninstall", "--status", "--print-install" ): mode.add_argument( flag, action="store_true" )
    parser.add_argument( "--force", action="store_true" )
    parser.add_argument( "--root" )
    parser.add_argument( "--python", default=sys.executable )
    parser.add_argument( "--base-url", default=environ.get( "LUPIN_APP_SERVER_URL", "http://localhost:7999" ) )
    args    = parser.parse_args( argv )
    root    = args.root or environ.get( "LUPIN_ROOT" ) or os.getcwd()
    cmd     = crontab_cmd or lt.crontab_command( environ, "REUSE_VECTOR_REFRESH_CRONTAB" )
    try:
        folder = refresh_dir( root )
    except CandidateError as e:
        print( json.dumps( { "error": e.code, "detail": e.detail } ), file=out )
        return EXIT_NAMED
    lines   = cron_lines( root, args.python, os.path.join( folder, LOG_NAME ), env_file_path( environ ), carried_env( environ ) )
    if args.print_install:
        print( "\n".join( lines ), file=out )
        return EXIT_OK
    if args.install:
        print( lt.install_moved_text( root ), file=err )                # every cron line is cron_generate's now; the VM runs it with --only vector-refresh-lupin
        return 1
    try:
        if args.uninstall:
            lt.edit_crontab( [], environ, cmd, os.path.join( folder, "crontab-backups" ), now, tag=CRON_TAG, owner=LOCK_OWNER )
            print( "uninstalled", file=out )
            return EXIT_OK
        if args.status:
            read = subprocess.run( [ *cmd, "-l" ], capture_output=True, text=True )
            print( lt.status_text( read.stdout if read.returncode == 0 else "", CRON_TAG ), file=out )
            return EXIT_OK
    except ( lt.InstallRefused, RuntimeError ) as error:
        print( f"reuse-vector-refresh: {error}", file=err )
        return EXIT_FAILED
    log         = lt.make_logger( os.path.join( folder, LOG_NAME ) )
    read_errors = []
    counted     = counts_fn or ( lambda: set_counts( root, environ=environ ) )
    enabled     = ( enabled_fn or ( lambda: lt.read_enabled( errors=read_errors, key=ENABLED_KEY ) ) )()
    try: power = ( power_factory or msp.from_config )( log=log )
    except msp.PowerError as error:
        print( f"reuse-vector-refresh: {error}", file=err )
        return EXIT_FAILED
    if power is not None: msp.restore( power.repair, log )
    if not enabled:
        log( f"refresh could not read {ENABLED_KEY}, so it stays off: {read_errors[ 0 ]}" if read_errors else f"refresh is switched off: {ENABLED_KEY} is not true" )
        print( json.dumps( { "ran": False, "reason": "switched off" }, sort_keys=True ), file=out )
        jsa.record_refresh( folder, { "ran": False, "reason": "switched off" }, EXIT_DISABLED, {}, now, environ, counted() )
        write_status( root, now, environ, log, closer_factory )
        return EXIT_DISABLED
    try:
        writer = ( writer_factory or ( lambda a: cb.make_writer( root, a.base_url, environ ) ) )( args )
    except ValueError as error:
        print( json.dumps( { "error": "WORKTREE_ROOT", "detail": str( error ) } ), file=out )
        jsa.record_refresh( folder, { "ran": False, "reason": f"WORKTREE_ROOT: {error}" }, EXIT_NAMED, lt.read_state( os.path.join( folder, STATE_NAME ) ), now, environ, counted() )
        write_status( root, now, environ, log, closer_factory )
        return EXIT_NAMED
    except CandidateError as error:
        print( json.dumps( { "error": error.code, "detail": error.detail } ), file=out )
        jsa.record_refresh( folder, { "ran": False, "reason": f"{error.code}: {error.detail}" }, EXIT_NAMED, lt.read_state( os.path.join( folder, STATE_NAME ) ), now, environ, counted() )
        write_status( root, now, environ, log, closer_factory )
        return EXIT_NAMED
    client = client if client is not None else cb.vb.EndpointClient()
    client = msp.PoweredClient( client, power, log=log )
    try:
        code, summary = run_refresh( root, writer, client,
                                     os.path.join( folder, STATE_NAME ), now, force=args.force or js.trigger_from_env( "cron", environ ) == "hand", log=log, environ=environ )
    except Exception as error:                                         # the job's own record says it failed; the exception still ends the run
        jsa.record_refresh( folder, { "ran": False, "reason": f"{type( error ).__name__}: {error}" }, EXIT_FAILED, lt.read_state( os.path.join( folder, STATE_NAME ) ), now, environ, counted() )
        write_status( root, now, environ, log, closer_factory )
        raise
    finally:
        stuck = None if power is None else msp.restore( power.release, log )
    if stuck is not None:
        summary = { **summary, "model_server": stuck }
        code    = code or EXIT_FAILED
    jsa.record_refresh( folder, summary, code, lt.read_state( os.path.join( folder, STATE_NAME ) ), now, environ, counted() )
    write_status( root, now, environ, log, closer_factory )
    print( json.dumps( summary, sort_keys=True ), file=out )
    return code


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main( closer_factory=live_closer ) )
