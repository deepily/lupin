"""
The cron wrapper that gives a shell job a job-summary/1 record.

Put it in front of a cron command: `python -m lupin_mcp.job_run --job io-tmp-sweep -- sweep-io-tmp.sh --apply`.
It runs the command, passes its output through, and writes one record from the exit code.
Two optional patterns read counts from the output. The first group of --count-re is the scan debt.
The first group of --drained-re is what the run drained. A job that already writes its own record does not need it.

Four things go wrong on a morning after the host was off, and each has its own answer here:
- a run that finds another run of the job in flight records a skipped outcome and a run line, never nothing;
- with --catch-up-hours, an hourly slot runs a daily job only when its last success is older than that, as anacron does;
- a refused model login ends the run at once, is recorded as outcome auth_failed, and files one row asking for a new login;
- that row is queued for the next run when the store cannot be reached, and the run is recorded all the same.
"""
import argparse
import contextlib
import datetime
import fcntl
import importlib
import io
import os
import pathlib
import re
import subprocess
import sys
import threading
import types

import cosa.rest.job_registry as jr
from lupin_mcp import host_snapshot as hs
from lupin_mcp import job_summary as js
from lupin_mcp.cron_switch_read import parse_switch

EXIT_NO_JOB      = 64
EXIT_AUTH_FAILED = 77                       # EX_NOPERM: the model service refused the login; only a person's new login fixes it
LOCK_FILE        = jr.WRAPPER_LOCK          # beside the job's summary, so each job and each target repo has its own; the jobs page probes it
HELD_REASON      = "another run holds the lock"
AUTH_FAILED      = "auth_failed"            # the outcome of a run the model service refused for its login
AUTH_MARKERS     = ( "ModelLoginExpired", "authentication_error", "refused the request with status 401" )     # added to sdk_error_result.LOGIN_MARKERS
AUTH_ROW_KEY     = "epic:job-run-login-refused"     # one key for every job, so a lapsed login is one row however many jobs hit it
RUNTIME_MODULES  = ( "cosa.rest.job_service", "cosa.repo.symindex.paths", "cosa.config.configuration_manager" )     # imported only once a job is found; cron-job.sh picks its interpreter by them (row 264a6318)
TRIGGER_WORDS = { "cron": "cron", "boot": "reboot", "hand": "hand", "landing": "landing" }  # the cron entry script says cron, boot, hand or landing; duplicate-check's own flag calls a boot "reboot"


def load_runtime():
    """
    Import the modules a registered run needs beyond this file's own imports.

    cron-job.sh calls this through each candidate interpreter and runs the job with the first that returns.
    So what main imports chooses the interpreter, not which venv exists. On the test VM the checkout's
    .venv is the arbiter venv, which runs but lacks requests.

    Requires:
        - src is on sys.path
    Ensures:
        - returns a namespace with job_service, paths and configuration_manager, one per RUNTIME_MODULES entry
    Raises:
        - ImportError (ModuleNotFoundError) when this interpreter cannot import one of them
    """
    return types.SimpleNamespace( **{ name.rsplit( ".", 1 )[ 1 ]: importlib.import_module( name ) for name in RUNTIME_MODULES } )


def last_int( pattern, text ):
    """
    Read the last integer a pattern captures.

    Requires:
        - pattern is a regex with one group, or None
    Ensures:
        - returns the int in the first group of the last match, with commas removed
        - returns None for no pattern, no match or a group that is not a number
    """
    if pattern is None: return None
    found = re.findall( pattern, text )
    if not found: return None
    digits = found[ -1 ] if isinstance( found[ -1 ], str ) else found[ -1 ][ 0 ]
    return int( digits.replace( ",", "" ) ) if digits.replace( ",", "" ).isdigit() else None


def stream_run( command, env=None, stop_on=None, **_ignored ):
    """
    Run a command and pass its output through as it arrives, keeping a copy.

    Requires:
        - command is a non-empty argv list
        - stop_on is None or a function of one line that answers a reason string to stop, or None to go on
    Ensures:
        - each line of stdout and stderr reaches this process's own stdout and stderr, flushed, while the command runs, so a log holds the run up to a crash or a reboot
        - returns a stand-in with returncode, stdout, stderr and stopped_on, the shape subprocess.run returns plus stopped_on
        - the first line stop_on answers for ends the command at once (terminate), and its answer is stopped_on; stopped_on is None otherwise
        - raises OSError when the command cannot start, as subprocess.run does
    """
    proc  = subprocess.Popen( command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env )
    kept  = { "out": [], "err": [], "stopped_on": None }

    def pump( pipe, sink, key ):
        """Ensures: copies each line to sink and kept; stops the command when stop_on answers."""
        for line in pipe:
            kept[ key ].append( line )
            sink.write( line ); sink.flush()
            reason = stop_on( line ) if stop_on is not None and kept[ "stopped_on" ] is None else None
            if reason is not None:
                kept[ "stopped_on" ] = reason
                proc.terminate()

    pumps = [ threading.Thread( target=pump, args=( proc.stdout, sys.stdout, "out" ) ), threading.Thread( target=pump, args=( proc.stderr, sys.stderr, "err" ) ) ]
    for t in pumps: t.start()
    for t in pumps: t.join()
    return types.SimpleNamespace( returncode=proc.wait(), stdout="".join( kept[ "out" ] ), stderr="".join( kept[ "err" ] ), stopped_on=kept[ "stopped_on" ] )


def auth_failure( text ):
    """
    Find the line that says the model service refused the login.

    Requires:
        - text is a string, one line or many
    Ensures:
        - returns the first line, stripped, that carries a LOGIN_MARKERS entry (the Claude CLI's 401 and its failed authentication) or an AUTH_MARKERS entry
          (the duplicate check's ModelLoginExpired, the API's authentication_error, Jev's 401 refusal); fixed strings, so "judged 401 definitions" is not one
        - returns None when no line does
    """
    from cosa.agents.shared.sdk_error_result import LOGIN_MARKERS
    markers = ( *LOGIN_MARKERS, *AUTH_MARKERS )
    return next( ( line.strip() for line in text.splitlines() if any( m in line for m in markers ) ), None )


@contextlib.contextmanager
def job_lock( summary_path, name=LOCK_FILE ):
    """
    Hold the job's run lock for one run, or say another run holds it.

    Requires:
        - summary_path is where the job's summary lives; the lock file goes beside it
        - name is the lock file's name, LOCK_FILE unless a command run under job_run takes a second lock of its own in the same folder
    Ensures:
        - yields True when this process took an exclusive lock on the file called name, and keeps it until the block ends
        - yields False, holding nothing, when another process holds it
        - yields True, with one line on stderr, when the lock file cannot be opened: before the lock existed the job ran, and a lock that cannot be taken must not stop it
        - the operating system drops the lock when its holder ends, so a killed run leaves nothing behind; the file is never removed
        - the file's change time is set to now when the lock is taken, so the jobs page can tell how long this run has held it; a time that cannot be set is skipped
    """
    folder = pathlib.Path( summary_path ).parent
    try:
        folder.mkdir( parents=True, exist_ok=True )
        handle = open( folder / name, "a" )
    except OSError as error:
        print( f"job_run: could not open {folder / name} ({error}); running without the lock", file=sys.stderr )
        yield True
        return
    with handle:
        try: fcntl.flock( handle, fcntl.LOCK_EX | fcntl.LOCK_NB )
        except BlockingIOError:
            yield False
            return
        try: os.utime( handle.fileno() )
        except OSError: pass        # the page then ages the run from the record, as it did before the lock existed
        try: yield True
        finally: fcntl.flock( handle, fcntl.LOCK_UN )


def catch_up_due( summary_path, hours, now=None ):
    """
    Say whether a daily job should run at this hourly slot, as anacron decides.

    Requires:
        - hours is a positive number; now is None or an aware datetime
    Ensures:
        - returns True when the summary is missing or unreadable, records no success, or its last success began at least hours before now
        - returns False when the last success is more recent
    """
    doc  = js.read_summary( summary_path )
    last = ( doc or {} ).get( "last_finished" ) or {}
    try: began = datetime.datetime.fromisoformat( last[ "started_at" ] )
    except ( KeyError, TypeError, ValueError ): return True
    now = datetime.datetime.now().astimezone() if now is None else now
    return now - began >= datetime.timedelta( hours=hours )


def live_store():
    """Ensures: returns the live store the duplicate check files through; build errors propagate."""
    from lupin_mcp.duplicate_check_filing import LiveStore
    return LiveStore()


def file_login_row( job, line, store=None ):
    """
    Ask for a new login in one store row, shared by every job.

    Requires:
        - job is the job that hit the refusal; line is the refusal's text; store is None or has query and create as duplicate_check_filing.send_row needs
    Ensures:
        - returns send_row's outcome word: filed, already_filed (the key AUTH_ROW_KEY has a row in any state, so no second row), queued_for_retry or refused
        - returns queued_for_retry when the store cannot be built or the call raises: the next refused run files it, and the run is never failed by the store
    """
    from lupin_mcp.duplicate_check_filing import QUEUED, send_row
    payload = { "item_class": "task", "title": "[LUPIN] Scheduled jobs: the model service refused the login; log in again", "project": "lupin",
                "created_by": f"job-run ({job})", "priority": "P2", "correlation_key": AUTH_ROW_KEY,
                "body": ( f"Why this row exists: the scheduled job {job} was refused by the model service ({line[ :200 ]}).\n"
                          "What to do: Rick logs in again (claude /login on the host, or in the container the job uses). "
                          "Each job retries at its next slot by itself; nothing else needs doing. Close this row once a run is clean.\n"
                          f"Correlation: one row for every job, key {AUTH_ROW_KEY}; later refusals do not file another." ) }
    try: return send_row( payload, live_store() if store is None else store )[ "outcome" ]
    except Exception as error:      # any failure to reach the store must leave the run recorded, so the row waits for the next run
        print( f"job_run: the login row was not filed ({type( error ).__name__}: {error}); the next refused run tries again", file=sys.stderr )
        return QUEUED


def mark_auth_failed( summary_path, line ):
    """
    Name the refused login as the cause on a failed record the job wrote itself.

    Requires:
        - the job wrote its own record during this run
    Ensures:
        - a last_attempt whose outcome is failed becomes auth_failed in place, with the same entry of recent; no second failure is counted
        - its failure is kept, or set to line when it has none
        - any other record, and a file that cannot be read or written, is left as it is
    """
    doc = js.read_summary( summary_path )
    if doc is None or doc[ "last_attempt" ].get( "outcome" ) != "failed": return
    last = doc[ "last_attempt" ]
    for item in doc.get( "recent" ) or []:
        if item.get( "at" ) == last[ "started_at" ] and item.get( "outcome" ) == "failed": item[ "outcome" ] = AUTH_FAILED
    last[ "outcome" ], last[ "failure" ] = AUTH_FAILED, last.get( "failure" ) or line
    from cosa.utils.atomic_json import write_json_atomic
    try: write_json_atomic( summary_path, doc, indent=2, trailing_newline=True )
    except OSError: return


def record_skipped( summary_path, job, trigger, environ, mode, lines, reason ):
    """
    Record a run that did nothing because another run holds the lock.

    Requires:
        - lines is the job's green rule or None
    Ensures:
        - the summary gets a skipped attempt whose evidence is the reason; consecutive_failures holds
        - a run line is added beside the summary: the duplicate check's history shape for its rule, a job_summary line with the reason for any other
    """
    now     = js.iso_now()
    attempt = { "started_at": now, "finished_at": now, "trigger": js.trigger_from_env( trigger, environ ), "outcome": "skipped", "stage": None, "failure": None, "evidence": reason, "mode": mode }
    js.write_summary( summary_path, job, attempt )
    folder  = pathlib.Path( summary_path ).parent
    if lines != "duplicate_check":
        js.append_run( folder / js.RUNS_FILE, attempt, { "job": job, "reason": reason } )
        return
    from lupin_mcp import duplicate_check_history as history
    doc = { "status": "skipped", "trigger": attempt[ "trigger" ], "started_at": now, "note": reason }
    try: history.append_line( folder, { **history.line_of( doc, None ), "reason": reason } )
    except OSError: return


def recorded_since( summary_path, started ):
    """
    Say whether a job's own record was written during this run.

    Requires:
        - started is the aware time the run began
    Ensures:
        - returns True when the file holds a record whose last attempt finished at or after started, to the second, because records are stamped to the second
        - returns False for a missing, unreadable or foreign file and for a finish time that cannot be read
    """
    doc = js.read_summary( summary_path )
    try: return doc is not None and datetime.datetime.fromisoformat( doc[ "last_attempt" ][ "finished_at" ] ) >= started.replace( microsecond=0 )
    except ( KeyError, TypeError, ValueError ): return False


def run_and_report( summary_path, job, command, mode=None, count_re=None, drained_re=None, environ=None, runner=stream_run, write_record=True, clean_codes=( 0, ), trigger="cron", lines=None, store=None, catch_up=False ):
    """
    Run a command and write the record of the run.

    Requires:
        - command is a non-empty argv list
        - store is None (the live store, built only when a login row is filed) or a stand-in with query and create
    Ensures:
        - returns the command's exit code, and passes its stdout and stderr through
        - an exit code in clean_codes (default only 0) is clean, any other code is failed with the code as the failure; a command that cannot start is failed with exit 127
        - the scan debt and drained figures come from the patterns, when they match
        - with write_record false (a job that writes its own record) nothing is written when the command was clean or the job wrote its own record during the run
        - a job that writes its own record and exits with a failing code before writing it still gets a failed record, so a crash never leaves the old record standing
        - such a crash also gets a run line when lines names the job's green rule: a history line for the duplicate check, a job_summary line for the others
        - trigger is recorded when the environment names none
        - the run holds the job's lock (job_lock); when another run holds it, the command never starts, record_skipped writes a skipped record and run line, and 0 is returned
        - with catch_up, a held lock writes nothing: the run in flight is the catch-up, and an hours-long run must not leave a skipped entry every hour
        - a failing run whose output names a refused login (auth_failure), or one the runner stopped on it, returns EXIT_AUTH_FAILED: its record has outcome auth_failed,
          one login row is filed under AUTH_ROW_KEY (queued for the next run when the store cannot be reached), and the evidence names the row's outcome
        - the streaming runner ends the command at the first refused-login line, so a run spends no more calls after the refusal
    """
    with job_lock( summary_path ) as held:
        if not held and catch_up:
            print( f"job_run: job {job}: a run is already in flight, so this catch-up slot has nothing to do and records nothing" )
            return 0
        if not held:
            print( f"job_run: job {job}: {HELD_REASON}; this run is skipped" )
            record_skipped( summary_path, job, trigger, environ, mode, lines, HELD_REASON )
            return 0
        return locked_run( summary_path, job, command, mode, count_re, drained_re, environ, runner, write_record, clean_codes, trigger, lines, store )


def locked_run( summary_path, job, command, mode, count_re, drained_re, environ, runner, write_record, clean_codes, trigger, lines, store ):
    """Ensures: does run_and_report's work once the lock is held; see run_and_report."""
    started = datetime.datetime.now().astimezone()
    stopped = None
    try:
        done = runner( command, capture_output=True, text=True, env=environ, stop_on=auth_failure )
        code, out, err = done.returncode, done.stdout, done.stderr
        stopped = done.stopped_on if hasattr( done, "stopped_on" ) else None      # a runner stand-in without the stop rule has no stopped_on
    except OSError as error:
        code, out, err = 127, "", f"job_run: could not start {command[ 0 ]}: {error}\n"
    if runner is not stream_run: sys.stdout.write( out ); sys.stderr.write( err )      # stream_run has already passed the output through
    refused = stopped or ( auth_failure( out + err ) if code not in clean_codes else None )
    attempt = { "started_at": js.iso_now( started ), "finished_at": js.iso_now(), "trigger": js.trigger_from_env( trigger, environ ), "outcome": "clean" if code in clean_codes and not refused else "failed",
                "stage": None if code in clean_codes else "command", "failure": None if code in clean_codes else f"exit {code}", "evidence": None, "mode": mode }
    if refused:
        filed   = file_login_row( job, refused, store )
        attempt.update( outcome=AUTH_FAILED, stage="command", failure=refused, evidence=f"login row: {filed} ({AUTH_ROW_KEY})" )
        print( f"job_run: job {job}: the model service refused the login; the run stopped and retries at its next slot (login row: {filed})", file=sys.stderr )
    count, drained = last_int( count_re, out + err ), last_int( drained_re, out + err )
    scan = { "unit": "items", "count": count, "drained_last_run": drained } if count is not None else None
    own     = not write_record and recorded_since( summary_path, started )
    crashed = not write_record and attempt[ "outcome" ] in js.FAILURES and not own
    if write_record or crashed: js.write_summary( summary_path, job, attempt, scan, None, count )
    if refused and own: mark_auth_failed( summary_path, refused )
    if crashed and lines is not None: add_run_line( pathlib.Path( summary_path ).parent, job, lines, attempt )
    hs.refresh_best_effort( environ )                                  # leave the container a fresh copy of the crontab
    return EXIT_AUTH_FAILED if refused else code


def add_run_line( folder, job, rule, attempt ):
    """
    Write the run line of a job that ended before it could write its own.

    Requires:
        - folder holds the job's run lines; rule is the row's green rule; attempt is a failed attempt
    Ensures:
        - the duplicate check gets a line in its history's shape, so its readers stay whole
        - any other job gets a job_summary run line whose reason is the failure
        - a line that cannot be written is dropped, and the run's exit code stands
    """
    if rule != "duplicate_check":
        js.append_run( folder / js.RUNS_FILE, attempt, { "job": job, "reason": attempt[ "failure" ] } )
        return
    from lupin_mcp import duplicate_check_history as history
    doc = { "status": "failed", "trigger": attempt[ "trigger" ], "started_at": attempt[ "started_at" ], "stage": attempt[ "stage" ], "error": attempt[ "failure" ] }
    try: history.append_line( folder, history.line_of( doc, None ) )
    except OSError: return


def with_trigger( argv, trigger ):
    """
    Put the cron trigger into a command that takes its own --trigger flag.

    Requires:
        - argv is a list of strings; trigger is cron, boot, hand or landing
    Ensures:
        - returns a copy of argv whose --trigger value is the trigger's word (cron, hand, landing, or reboot for boot)
        - returns an equal copy when argv has no --trigger flag, or the flag is last with no value
    """
    out = list( argv )
    for i, word in enumerate( out[ :-1 ] ):
        if word == "--trigger": out[ i + 1 ] = TRIGGER_WORDS[ trigger ]
    return out


def switched_on( entry, config ):
    """
    Read a registry job's run-time switch from the configuration.

    Requires:
        - entry is a registry job; config has get_required( key ), which answers the key's text
    Ensures:
        - returns True when the entry names no enabled_key: only the cron-managed jobs have a switch
        - otherwise returns True or False as `parse_switch` reads the key's text, the one rule every switch reader shares, with no default in code
    Raises:
        - MissingConfigKeyError when the entry names a key the INI has no value for, or a blank one
        - ValueError when the key holds a word that is neither true nor false, such as yes or 1
    """
    if not entry.get( "enabled_key" ): return True
    raw   = config.get_required( entry[ "enabled_key" ] )
    value = parse_switch( raw )
    if value is None: raise ValueError( f"INI key '{entry[ 'enabled_key' ]}' holds {raw!r}, which is neither true nor false" )
    return value


def main( argv=None, environ=None, runner=stream_run, config=None ):
    """
    Run the wrapper from the command line.

    Requires:
        - argv holds --job, then -- and the command
        - the job is in the registry under LUPIN_ROOT, by its name or by one of its former_names

    Ensures:
        - returns the command's exit code, or EXIT_NO_JOB when the job is not registered or no command was given
        - returns 0 after one line naming the INI key when the job's switch is false: it writes one record with outcome disabled, never starts the command; cron, boot and manual runs all pass here
        - a job whose registry entry has no enabled_key has no switch and runs as before
        - config is the ConfigurationManager the switch is read from; None builds one from LUPIN_CONFIG_MGR_CLI_ARGS
        - with --from-registry, the command ends with --root for --root's value, else for the row's repo_root (run_command)
        - a run with no --trigger is recorded as hand
        - the summary path, {data} and {code_health} follow --root, else the row's repo_root; {root} and {home} stay the Lupin root's
        - {python} is the interpreter running this process, the one cron-job.sh found able to import what a run needs
        - the command's environment names the job in LUPIN_JOB_NAME
        - a former name runs as the renamed job, under its new name, switch and record, so cron lines written before a rename still run
        - with --catch-up-hours, a job whose last success is newer than that returns 0 with one line and writes no record (an hourly slot that is not due is not a run); otherwise it runs
    """
    environ = os.environ if environ is None else environ
    parser  = argparse.ArgumentParser( description="Run a command and write its job-summary/1 record." )
    parser.add_argument( "--job", required=True )
    parser.add_argument( "--mode", default=None )
    parser.add_argument( "--count-re", default=None )
    parser.add_argument( "--drained-re", default=None )
    parser.add_argument( "--from-registry", action="store_true", help="take the command and its environment from the job's registry entry, as Run now does" )
    parser.add_argument( "--trigger", default="hand", choices=sorted( TRIGGER_WORDS ), help="how this run was started; the cron entry script always passes its word" )
    parser.add_argument( "--root", default=None, help="with --from-registry: the checkout to work on, in place of the row's repo_root; it reaches the command as --root" )
    parser.add_argument( "--catch-up-hours", type=float, default=None, help="run only when the last success is at least this many hours old; an hourly cron line with 24 makes a daily job catch up after the host was off" )
    parser.add_argument( "command", nargs=argparse.REMAINDER )
    args    = parser.parse_args( argv )
    command = args.command[ 1: ] if args.command[ :1 ] == [ "--" ] else args.command
    root    = environ.get( "LUPIN_ROOT" ) or os.getcwd()
    registry = jr.load_registry( root )
    entry    = next( ( j for j in registry[ "jobs" ] if j[ "job" ] == args.job ), None )
    if entry is None:
        entry = next( ( j for j in registry[ "jobs" ] if args.job in j.get( "former_names", [] ) ), None )
        if entry is not None:
            print( f"job_run: job {args.job} is now {entry[ 'job' ]}; reinstall the cron lines" )
            args.job = entry[ "job" ]
    if entry is None or not ( command or ( args.from_registry and entry.get( "run" ) ) ):
        print( f"job_run: {'no job ' + args.job + ' in the registry' if entry is None else 'no command given'}", file=sys.stderr )
        return EXIT_NO_JOB
    runtime     = load_runtime()
    bootstrap_env, run_command, target_folders = runtime.job_service.bootstrap_env, runtime.job_service.run_command, runtime.job_service.target_folders
    data_dir    = runtime.paths.data_dir
    if config is None:
        ConfigurationManager = runtime.configuration_manager.ConfigurationManager
        if "LUPIN_CONFIG_MGR_CLI_ARGS" not in environ: environ.update( bootstrap_env( registry, root, environ ) )
        environ.update( runtime.job_service.on_host_block( environ, environ ) )    # a cron line may carry the registry's block: the host's own wins, or its switch is never read
        with contextlib.redirect_stdout( io.StringIO() ):      # the manager prints a startup banner that silent=True does not cover, and it would fill every cron log
            config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", silent=True, mute_splainer=True )
    if not switched_on( entry, config ):
        now     = js.iso_now()
        attempt = { "started_at": now, "finished_at": now, "trigger": js.trigger_from_env( args.trigger, environ ), "outcome": "disabled", "stage": None, "failure": None,
                    "evidence": f"INI key '{entry[ 'enabled_key' ]}' is false", "mode": args.mode }
        checkout, target_data = target_folders( entry, root, data_dir( root ), args.root )
        js.write_summary( jr.resolve_path( entry[ "summary_path" ], root, target_data, checkout ), args.job, attempt )      # a disabled run is a run: the job reads as off, never overdue
        print( f"job_run: job {args.job} is switched off: INI key '{entry[ 'enabled_key' ]}' is false, so nothing ran" )
        return 0
    if args.from_registry and not command: environ.update( bootstrap_env( registry, root, environ ) )    # data_dir reads the configuration manager's settings, so they come first
    data = data_dir( root )
    checkout, target_data = target_folders( entry, root, data, args.root )
    if args.from_registry and not command:
        command, environ = run_command( registry, entry, root, data, args.trigger, environ, args.root, sys.executable )
        command = with_trigger( command, args.trigger )
    path    = jr.resolve_path( entry[ "summary_path" ], root, target_data, checkout )
    if args.catch_up_hours is not None and not catch_up_due( path, args.catch_up_hours ):
        print( f"job_run: job {args.job} is not due: its last success is under {args.catch_up_hours:g} hours old, so nothing ran and nothing was recorded" )
        return 0
    environ = { **environ, js.JOB_NAME_ENV: args.job }      # a copy: a command given after -- learns its row too, and this process's environment stays as it was
    return run_and_report( path, args.job, command, args.mode, args.count_re, args.drained_re, environ, runner, write_record=not entry.get( "own_summary" ), clean_codes=tuple( entry.get( "clean_exit_codes", [ 0 ] ) ),
                           trigger=args.trigger, lines=entry.get( "green_rule" ), catch_up=args.catch_up_hours is not None )


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
