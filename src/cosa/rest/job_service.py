"""
The service behind /api/jobs.

`build_response` is pure given a `Deps` object, so every path is testable with a fake clock and fake inputs. `LiveDeps` is the
real thing: boot time from /proc/stat, a systemd unit's state, a non-blocking flock probe, and the task store's row counts.
`run_now` starts one run of a job outside its schedule. It is the only management action Rick allowed.
A server in a container cannot run a host job, so there it asks the host watcher, bounce-watcher.sh, to run it.
"""
import datetime
import fcntl
import os
import pathlib
import subprocess
import threading

from cosa.repo import code_health_settings as chs
from cosa.utils.container_env import running_in_container
from cosa.utils.testing_server import in_testing_server
import cosa.rest.job_health as jh
import cosa.rest.job_registry as jr
from cosa.rest.task_store_rules import TERMINAL_STATUSES
from lupin_mcp import host_snapshot as hs
from lupin_mcp.fleet_cap_ini_io import BLOCK_ENV as CONFIG_ENV
from lupin_mcp import job_summary as js
from lupin_mcp.reuse_needset.stage_c_score import lowest

SCHEMA          = "jobs-summary/1"
HOST_BLOCK_ENV  = "LUPIN_HOST_CONFIG_BLOCK"        # the settings block this host runs its jobs under
MARK_PREFIX     = "prefix:"
RUN_NOW_LOG     = "io/jobs/run-now.log"
NOT_RUNNABLE    = "not_runnable"
LOCK_HELD       = "lock_held"
UNKNOWN_JOB     = "unknown_job"
LAUNCH_FAILED   = "launch_failed"
SENT_TO_HOST    = "sent_to_host"
HOST_DIR        = "io/bounce"                       # the folder bounce-watcher.sh reads; ./io is mounted into the server


def boot_time_from( stat_text ):
    """
    Read the machine's boot time out of /proc/stat text.

    Requires:
        - stat_text has a line "btime <epoch seconds>"
    Ensures:
        - returns an aware datetime in the host's time zone
    Raises:
        - ValueError when there is no btime line
    """
    for line in stat_text.splitlines():
        if line.startswith( "btime " ): return datetime.datetime.fromtimestamp( int( line.split()[ 1 ] ) ).astimezone()
    raise ValueError( "no btime line in /proc/stat" )


def store_counts_from_rows( rows, now, days ):
    """
    Count a job's own rows in the store.

    Requires:
        - rows are every row carrying the job's mark, terminal ones included (each with status, created_ts, updated_ts, aware)
    Ensures:
        - open_now counts rows not done or dropped
        - opened_in_window counts rows created in the last days; closed_in_window counts terminal rows last updated in that window
        - open_at_window_start counts rows created before the window that were not yet closed then
    """
    start = now - datetime.timedelta( days=days )
    closed = lambda r: r.status in TERMINAL_STATUSES
    return { "open_now": sum( not closed( r ) for r in rows ),
             "opened_in_window": sum( r.created_ts >= start for r in rows ),
             "closed_in_window": sum( closed( r ) and r.updated_ts >= start for r in rows ),
             "open_at_window_start": sum( r.created_ts < start and ( not closed( r ) or r.updated_ts >= start ) for r in rows ) }


class LiveDeps:
    """The real inputs: the machine, systemd, the lock files and the task store."""

    def __init__( self, root, data ):
        """
        Hold the two folders the live inputs read from.

        Requires:
            - root is the Lupin root; data is the reuse-review data folder

        Ensures:
            - holds both paths; reads nothing yet
        """
        self.root = pathlib.Path( root )
        self.data = pathlib.Path( data )
        self.zone = None

    def boot_time( self ):
        """Ensures: returns the machine's boot time."""
        return boot_time_from( pathlib.Path( "/proc/stat" ).read_text() )

    def crontab_text( self ):
        """
        Read the installed crontab, from the host snapshot when this process cannot ask.

        Ensures:
            - returns the text of crontab -l when it can be run (the host), else the copy a host job wrote, if that is fresh
            - returns None when neither answers, or the snapshot names no time zone: the card then says its schedule is unverified
        """
        direct = hs.crontab_text()
        self.zone = None
        if direct is not None: return direct
        snap = hs.read_snapshot( self.data, datetime.datetime.now().astimezone() )
        self.zone = snap[ "zone" ]
        return snap[ "crontab" ] if self.zone is not None else None            # hours with no zone cannot be read: schedule unverified

    def host_zone( self ):
        """
        Name the zone the crontab's hours are written in.

        Ensures:
            - returns the host's tzinfo when the crontab came from the snapshot (the container runs in UTC), else None: the clock is already local
            - answers for the last crontab_text call, so call that first
        """
        return self.zone

    def unit_state( self, unit, health_url=None ):
        """
        Say whether a service is up.

        The sources are systemd, then the host tick's snapshot, then the service's health endpoint.

        Ensures:
            - returns "active", "inactive" or "not-loaded"; None when no source answers (the container has no systemctl)
        """
        direct = hs.unit_state( unit )
        if direct is not None: return direct
        units = hs.read_snapshot( self.data, datetime.datetime.now().astimezone() )[ "units" ]
        if units is not None and units.get( unit ) is not None: return units[ unit ]
        return hs.health_ok( health_url ) if health_url else None

    def lock_held( self, path ):
        """
        Say whether a live process holds a flock on a file.

        Ensures:
            - returns True when a shared lock cannot be taken at once; the probe releases at once, so it never blocks the job
            - returns False when the file is missing, unreadable or free
            - opens for reading only, so a lock in a folder mounted read-only is still seen, and a missing file is not created
        """
        try:
            with open( path, "rb" ) as handle:
                try: fcntl.flock( handle, fcntl.LOCK_SH | fcntl.LOCK_NB )
                except BlockingIOError: return True
                fcntl.flock( handle, fcntl.LOCK_UN )
                return False
        except OSError:
            return False

    def lock_since( self, path ):
        """
        Say when the holder of job_run's lock took it.

        Ensures:
            - returns the file's last change time as an aware local datetime; job_run stamps it when it takes the lock
            - returns None when the file is missing or unreadable
        """
        try: return datetime.datetime.fromtimestamp( os.stat( path ).st_mtime ).astimezone()
        except OSError: return None

    def in_container( self ):
        """Ensures: returns True when this server is in a container and cannot run a host job."""
        return running_in_container()

    def host_runner_alive( self, now ):
        """
        Say whether the host watcher will pick up a Run now request.

        Ensures:
            - uses the bounce button's own stamp reader and limits, so the two buttons never disagree about the watcher
            - returns True when the heartbeat, or the stamp of a bounce the watcher is running, is within its limit
            - returns False when both stamps are missing, not a number, or too old
        """
        from cosa.rest.routers.system import _BOUNCE_HEARTBEAT_STALE_SECS, _BOUNCE_INPROGRESS_MAX_SECS, _read_epoch
        for name, limit in ( ( "watcher-heartbeat", _BOUNCE_HEARTBEAT_STALE_SECS ), ( "bounce.inprogress", _BOUNCE_INPROGRESS_MAX_SECS ) ):
            stamp = _read_epoch( self.root / HOST_DIR / name )
            if stamp is not None and now.timestamp() - stamp <= limit: return True
        return False

    def store_counts( self, key, now, days, project=chs.DEFAULT_REPO ):
        """
        Count the rows that carry a job's own mark.

        Requires:
            - key is "prefix:<text>": every row the job files has a correlation_key starting with <text> (the key is per finding or per run, so only its start names the job)

        Ensures:
            - reads only rows in the given project, the job row's repo, whose correlation_key starts with <text>
            - returns the store_counts_from_rows dict, terminal rows included
            - returns None when the store cannot be reached: the page then says "open rows: not reported", never zero
        """
        try:
            from cosa.rest.db.database import get_db
            from cosa.rest.db.repositories.task_repository import TaskRepository
            with get_db() as session:
                rows = TaskRepository( session ).query_tasks( project=project, correlation_key_prefix=key.split( MARK_PREFIX, 1 )[ 1 ], include_terminal=True, limit=500 )
                return store_counts_from_rows( rows, now, days )
        except Exception:                                              # the store is an outside service; any failure is "not reported"
            return None


def target_folders( ent, root, data, target=None ):
    """
    Say which checkout a job works on, and where that checkout's reuse-review data is.

    The tools always run from the Lupin root; this is the other half, the repo they look at.

    Requires:
        - ent is a registry job; root is the Lupin root; data is the Lupin reuse-review data folder
        - target is None, or a checkout named on the command line, which wins over the row

    Ensures:
        - with no target, a Lupin job returns ( root, data ) unchanged
        - another repo's job returns its row's repo_root and that checkout's data folder
        - a target returns ( target, its data folder )

    Raises:
        - ValueError naming the job when it names another repo and has no repo_root
    """
    if target is None:
        if chs.repo_of( ent ) == chs.DEFAULT_REPO: return root, data
        target = ent.get( "repo_root" )
        if not target: raise ValueError( f"job {ent[ 'job' ]} names repo {chs.repo_of( ent )} but has no repo_root" )
    from cosa.repo.symindex.paths import data_dir
    return target, data_dir( target )


def expand( value, root, data, home, pip, deepily_data, target=None, python=None ):
    """
    Fill the placeholders of a run command.

    Ensures:
        - returns value with {root}, {data}, {home}, {pip}, {deepily_data}, {code_health} and {python} replaced, inside lists and dicts too
        - {code_health} is the target checkout's folder when target is given, else root's; {root} is always root's
        - {python} is python when given, else root's .venv
    """
    if isinstance( value, str ):
        if "{code_health}" in value: value = value.replace( "{code_health}", str( chs.data_dir( root if target is None else target ) ) )
        for name, real in ( ( "root", root ), ( "data", data ), ( "home", home ), ( "pip", pip ), ( "deepily_data", deepily_data ), ( "python", python or f"{root}/.venv/bin/python" ) ):
            value = value.replace( "{" + name + "}", str( real ) )
        return value
    if isinstance( value, list ): return [ expand( v, root, data, home, pip, deepily_data, target, python ) for v in value ]
    if isinstance( value, dict ): return { k: expand( v, root, data, home, pip, deepily_data, target, python ) for k, v in value.items() }
    return value


def home_and_pip( root ):
    """Ensures: returns ( home, planning-is-prompting root ) from the environment, with defaults."""
    return os.environ.get( "HOME", "/root" ), os.environ.get( "PLANNING_IS_PROMPTING_ROOT", f"{pathlib.Path( root ).parent}/planning-is-prompting" )


def paths_of( root, data ):
    """
    Work out the placeholder values for run commands.

    Ensures:
        - home, the planning-is-prompting root and the deepily data folder come from the environment
    """
    home, pip = home_and_pip( root )
    return root, data, home, pip, os.environ.get( "DEEPILY_DATA_DIR", str( pathlib.Path( data ).parents[ 1 ] ) )


def assess_read( merged, target, summary, defaults, ctx ):
    """
    Ask the live inputs what one summary needs, then assess it.

    Requires:
        - merged is the effective entry with the target's own keys; summary is a record or None
    Ensures:
        - the run lock is probed only for a job that has reported, and the store only for a job with a mark that has reported
        - the run locks are job_run's WRAPPER_LOCK beside the summary and the entry's lock_path; either one held makes the run live
        - a held WRAPPER_LOCK is aged from the time job_run stamped on it (lock_since); a held lock_path from the record's last start
        - an entry's own lock_stale_seconds replaces the default for that job, so a run known to last hours is not called stale
        - returns the JobEntry dict from job_health.assess
    Raises:
        - KeyError, TypeError, ValueError or AttributeError when the record is missing a field or holds a wrong type
    """
    root, now, deps = ctx[ "root" ], ctx[ "now" ], ctx[ "deps" ]
    checkout, data  = target_folders( merged, root, ctx[ "data" ] )
    live  = merged.get( "liveness" )
    lock  = None
    if summary is not None:
        wrapper = pathlib.Path( jr.resolve_path( merged[ "summary_path" ], root, data, checkout ) ).parent / jr.WRAPPER_LOCK
        wrapped = deps.lock_held( wrapper )
        since   = deps.lock_since( wrapper ) if wrapped else None                # the record still names the last run; the lock names this one
        if since is None and ( wrapped or ( merged.get( "lock_path" ) and deps.lock_held( jr.resolve_path( merged[ "lock_path" ], root, data, checkout ) ) ) ):
            since = jh.parse_time( summary[ "last_attempt" ][ "started_at" ] )
        if since is not None: lock = ( now - since ).total_seconds()
    if merged.get( "lock_stale_seconds" ): defaults = { **defaults, "lock_stale_seconds": merged[ "lock_stale_seconds" ] }
    store = deps.store_counts( merged[ "fix_debt_key" ], now, defaults[ "window_days" ], project=chs.repo_of( merged ) ) if merged.get( "fix_debt" ) and merged.get( "fix_debt_key" ) and summary is not None else None
    return jh.assess( merged, summary, now, deps.boot_time(), defaults, store=store, lock_age=lock,
                      unit_state=deps.unit_state( live[ "unit" ], live.get( "health_url" ) ) if live else None, target=target[ "target" ] if target else None )


def assess_target( ent, target, defaults, ctx ):
    """
    Assess one job, or one target of a job.

    Requires:
        - ent is an effective registry entry; target is a dict { target, summary_path?, liveness? } or None
        - ctx is { root, data, now, deps }
    Ensures:
        - returns the JobEntry dict from job_health.assess
        - the summary and the lock are read under the checkout the job works on (target_folders)
        - a target without its own summary_path reads <job summary folder>/<target>/job-summary.json
        - an unreadable or foreign-schema summary file reads as unknown, with its own reason
    """
    root   = ctx[ "root" ]
    merged = { **ent, **( { k: v for k, v in target.items() if k != "target" } if target else {} ) }
    checkout, data = target_folders( merged, root, ctx[ "data" ] )
    path   = jr.resolve_path( merged[ "summary_path" ], root, data, checkout )
    if target and "summary_path" not in target: path = path.parent / target[ "target" ] / path.name
    summary = js.read_summary( path )
    try:
        got = assess_read( merged, target, summary, defaults, ctx )
    except ( KeyError, TypeError, ValueError, AttributeError ):          # a record with the right schema but a missing or wrong-typed field
        got, summary = assess_read( merged, target, None, defaults, ctx ), None
        got[ "unknown_reason" ] = "unreadable"
    if summary is None and not merged.get( "liveness" ) and path.exists(): got[ "unknown_reason" ] = "unreadable"
    return got


def worst( entries ):
    """
    Pick the worst state among entries.

    Ensures:
        - returns the first of unknown, silent, failing, behind, healthy that any entry has
    """
    return lowest( ( e[ "state" ] for e in entries ), jh.STATE_ORDER )


def assess_job( ent, defaults, ctx ):
    """
    Assess a registry job, with its targets drawn under it when it has some.

    Ensures:
        - a job with targets takes the worst state of its targets, lists their reasons with the target name in front, and carries each as an entry of its own
        - a job without targets is one entry
    """
    if not ent.get( "targets" ): return assess_target( ent, None, defaults, ctx )
    kids = [ assess_target( ent, t, defaults, ctx ) for t in ent[ "targets" ] ]
    base = dict( kids[ 0 ] )
    base.update( target=None, state=worst( kids ), running=any( k[ "running" ] for k in kids ), machine_was_off=any( k[ "machine_was_off" ] for k in kids ),
                 reasons=[ { **r, "text": f"{k[ 'target' ]}: {r[ 'text' ]}" } for k in kids for r in k[ "reasons" ] ], unknown_reason="a target has not reported" if any( k[ "state" ] == "unknown" for k in kids ) else None,
                 targets=kids )
    return base


def build_response( root, data, now, deps, run_off=None ):
    """
    Build the GET /api/jobs/summary response.

    Requires:
        - root holds src/conf/job-registry.json; now is aware; deps offers boot_time, crontab_text, host_zone, unit_state, lock_held and store_counts
    Ensures:
        - run_now_off carries run_off: the sentence saying why this host has no Run now, or None where it has one
        - returns { schema, generated_at, jobs, reporting_off, reporting_off_line, run_now_off }, one entry per registry job whose reporting is on, worst state first and then by title
        - a job with "reporting": "off" is left out of jobs; reporting_off counts those jobs and reporting_off_line says so in one sentence (None when none are off)
        - cron times are read in the zone of the crontab, so a UTC container agrees with the host
        - a job with a cron_tag takes the schedule of its installed crontab lines, else the registry's
        - the registry's overrides file is read on this call, so a changed grace or notification interval applies at once
    Raises:
        - ValueError or OSError when the registry itself is unreadable or invalid: the page cannot say anything honest then
    """
    registry  = jr.load_registry( root )
    overrides = jr.load_overrides( root )
    cron      = deps.crontab_text()
    zone      = deps.host_zone()
    if zone is not None: now = now.astimezone( zone )                    # cron hours are in the host's zone, whatever zone this process runs in
    ctx       = { "root": root, "data": data, "now": now, "deps": deps }
    shown     = [ j for j in registry[ "jobs" ] if jr.reporting_on( j ) ]
    off       = len( registry[ "jobs" ] ) - len( shown )
    jobs      = [ assess_job( jr.with_installed_schedule( jr.effective( j, registry[ "defaults" ], overrides ), cron ), registry[ "defaults" ], ctx ) for j in shown ]
    jobs.sort( key=lambda e: ( jh.STATE_ORDER.index( e[ "state" ] ), e[ "title" ] ) )
    line      = None if off == 0 else f"{off} {'job has' if off == 1 else 'jobs have'} reporting switched off"
    return { "schema": SCHEMA, "generated_at": now.isoformat(), "jobs": jobs, "reporting_off": off, "reporting_off_line": line, "run_now_off": run_off }


def on_host_block( values, environ ):
    """
    Put the host's settings block into the configuration arguments of a job's environment.

    The registry names the Development block. A host that runs its jobs under another block says so in
    LUPIN_HOST_CONFIG_BLOCK, in its cron.env.

    Requires:
        - values and environ are mappings of environment names to strings
    Ensures:
        - with LUPIN_HOST_CONFIG_BLOCK set in environ and configuration arguments in values, returns a
          copy of values whose arguments name that block as config_block_id, the rest unchanged
        - otherwise returns values itself
    """
    block = environ.get( HOST_BLOCK_ENV, "" ).strip()
    if not block or CONFIG_ENV not in values: return values
    kept = [ part for part in values[ CONFIG_ENV ].split() if not part.startswith( "config_block_id=" ) ]
    return { **values, CONFIG_ENV: " ".join( [ *kept, f"config_block_id={block}" ] ) }


def run_command( registry, ent, root, data, trigger, base_env=None, target=None, python=None ):
    """
    Build the argv and the environment of one run of a registry job.

    Requires:
        - ent is a registry job with a run block; trigger is cron, boot, hand or landing
        - target is None, or a checkout named on the command line, which wins over the row
    Ensures:
        - returns ( argv, env ): argv is run.argv expanded; env is base_env (default os.environ), then the registry's run_env, then the job's run.env, then LUPIN_JOB_TRIGGER set to trigger and LUPIN_JOB_NAME to the row's job
        - a LUPIN_HOST_CONFIG_BLOCK in that environment decides the settings block, over the registry's
        - {data} and {code_health} are the target repo's folders (target_folders); {root} and {home} stay Lupin's
        - {python} is python when given, else Lupin's .venv: job_run gives the interpreter cron-job.sh chose for it
        - argv ends with --root and the checkout for a named target, else for a row that has a repo_root; a Lupin row has none, so its argv is unchanged
        - this is the one place Run now and the cron entry script both read a job's command from
    """
    checkout, target_data = target_folders( ent, root, data, target )
    _root, _data, home, pip, deepily = paths_of( root, data )
    values = ( root, target_data, home, pip, deepily, checkout, python )
    env    = { **( os.environ if base_env is None else base_env ), **expand( registry[ "defaults" ][ "run_env" ], *values ), **expand( ent[ "run" ].get( "env", {} ), *values ),
               js.TRIGGER_ENV: trigger, js.JOB_NAME_ENV: ent[ "job" ] }
    env  = on_host_block( env, env )
    flag = target if target is not None else ent.get( "repo_root" )
    argv = expand( ent[ "run" ][ "argv" ], *values )
    return argv if flag is None else [ *argv, "--root", flag ], env


def bootstrap_env( registry, root, environ=None ):
    """
    Pick the registry settings a process needs before it can find the data folder.

    Requires:
        - registry is the dict load_registry returns; root is the Lupin root
    Ensures:
        - returns the defaults.run_env entries whose value names neither {data} nor {deepily_data}, expanded with the root, home and planning-is-prompting paths
        - these are the settings (for example LUPIN_CONFIG_MGR_CLI_ARGS) the configuration manager reads when data_dir runs, so cron needs no copy of them in the shell
        - a LUPIN_HOST_CONFIG_BLOCK in environ (default os.environ) decides the settings block
    """
    home, pip = home_and_pip( root )
    values    = { name: expand( value, root, "", home, pip, "" ) for name, value in registry[ "defaults" ][ "run_env" ].items() if "{data}" not in value and "{deepily_data}" not in value }
    return on_host_block( values, os.environ if environ is None else environ )


def send_to_host( root, job, target, deps, now ):
    """
    Ask the host watcher to run one job.

    Requires:
        - job is a registry job with a run command
    Ensures:
        - 422 { status: refused, reason: launch_failed, detail } in the testing server, which shares the folder but must not start host jobs
        - 422 { status: refused, reason: launch_failed, detail } when no host watcher is alive; detail names the command to run by hand
        - otherwise writes io/bounce/run-now.<job>.request in one rename and returns 200 { job, target, status: sent_to_host, trigger: hand, started_at }
        - a second press before the watcher claims the file replaces it, so the job runs once
        - a request file that cannot be written is 422 launch_failed, naming the cause
    """
    by_hand = f"Run it on the host: src/scripts/cron-job.sh {job} hand"
    if in_testing_server(): return 422, { "status": "refused", "reason": LAUNCH_FAILED, "detail": "Not started: the test server does not start host jobs. Press Run now on the dev server." }
    if not deps.host_runner_alive( now ): return 422, { "status": "refused", "reason": LAUNCH_FAILED, "detail": f"Not started: the host watcher (lupin-bounce-watcher) is not running. {by_hand}" }
    folder = pathlib.Path( root ) / HOST_DIR
    try:
        folder.mkdir( parents=True, exist_ok=True )
        staged = folder / f".run-now.{job}.tmp"
        staged.write_text( now.isoformat() )
        os.replace( staged, folder / f"run-now.{job}.request" )
    except OSError as error:
        return 422, { "status": "refused", "reason": LAUNCH_FAILED, "detail": f"Not started: the request could not be written ({error.strerror or error}). {by_hand}" }
    return 200, { "job": job, "target": target, "status": SENT_TO_HOST, "trigger": "hand", "started_at": now.isoformat() }


def run_now( root, data, job, target, deps, now, spawn=subprocess.Popen, run_off=None ):
    """
    Start one run of a job outside its schedule.

    Requires:
        - the caller has already proved the login is Rick's
        - spawn is subprocess.Popen, or a stand-in with the same call shape
    Ensures:
        - returns ( http status, body )
        - 404 { reason: unknown_job } when the registry has no such job
        - 422 { reason: not_runnable } when the job has no run command
        - 422 { reason: not_runnable, detail: run_off } when run_off says this host has no Run now; nothing is started or sent
        - 409 { status: refused, reason: lock_held } when its run lock is held: Run now never queues behind or jumps a live run
        - 422 { status: refused, reason: launch_failed, detail } when the command cannot be started (for example its script is not on this machine); detail names the path the operating system could not open, and nothing is left running
        - inside a container, returns what send_to_host answers and starts nothing here
        - 200 { job, target, status: started, trigger: hand, pid, started_at } otherwise; the run's output is appended to RUN_NOW_LOG
        - the child starts with LUPIN_JOB_TRIGGER=hand, so its summary records trigger hand
    """
    registry = jr.load_registry( root )
    ent = next( ( j for j in registry[ "jobs" ] if j[ "job" ] == job ), None )
    if ent is None: return 404, { "status": "refused", "reason": UNKNOWN_JOB }
    if not ent.get( "run" ): return 422, { "status": "refused", "reason": NOT_RUNNABLE }
    if run_off: return 422, { "status": "refused", "reason": NOT_RUNNABLE, "detail": run_off }
    checkout, target_data = target_folders( ent, root, data )
    if ent.get( "lock_path" ) and deps.lock_held( jr.resolve_path( ent[ "lock_path" ], root, target_data, checkout ) ): return 409, { "status": "refused", "reason": LOCK_HELD }
    if deps.in_container(): return send_to_host( root, job, target, deps, now )
    argv, env = run_command( registry, ent, root, data, "hand" )
    log    = pathlib.Path( root ) / RUN_NOW_LOG
    log.parent.mkdir( parents=True, exist_ok=True )
    try:
        with open( log, "a" ) as sink:
            proc = spawn( argv, env=env, cwd=str( root ), stdout=sink, stderr=sink, stdin=subprocess.DEVNULL, start_new_session=True )
    except OSError as error:
        missing = error.filename if error.filename is not None else argv[ 0 ]
        return 422, { "status": "refused", "reason": LAUNCH_FAILED, "detail": f"Not started: this server cannot launch {missing} ({error.strerror or error})." }
    threading.Thread( target=proc.wait, daemon=True ).start()           # reap the child when it ends, so Run now leaves no zombie
    return 200, { "job": job, "target": target, "status": "started", "trigger": "hand", "pid": proc.pid, "started_at": now.isoformat() }
