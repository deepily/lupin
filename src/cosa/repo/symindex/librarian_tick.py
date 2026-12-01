"""
The daily wiki-librarian tick: lint the wiki, queue the findings, export the misses.

One run builds or reuses the symbol index and lints the wiki against it. It then brings the store's
wiki-librarian rows in step with the findings and exports the miss records. A run is due once per
local day, from 10:00 on. A host that was off at ten catches up on its first tick after boot.
The state file records the day of the last run that finished.

The tick is off until the configuration switch `wiki librarian tick enabled` is true.
No existing tick reads a fleet pause, so this switch is the pause. A tick that is off logs
one line and exits before it builds anything or reads the store.

Installing the cron lines goes through the shared crontab lock and nothing else. Without that
lock module the installer refuses and writes nothing.

A run belongs to a job row, named by LUPIN_JOB_NAME. A run with no name is Lupin's row, and one
with no name against another repo is refused. The project, owner, manager and wiki folder come from the
repo context, and the correlation key and title prefix from the row. Another repo's run exports no
misses, checks no vectors and reads no second corpus.

Lupin's own run also lints a second corpus, the lupin-mobile wiki, once its repo root is set in the
configuration (`wiki librarian mobile repo root`). It freshens that repo's Dart index and lints
`src/docs/wiki` against it. Its rollup rows go under their own correlation key, owned by the
mobile wiki's owner persona. The mobile repo is only read: nothing is committed, staged or written
inside it, and its index lives in the fleet data folder. Once the switch `cron job wiki-librarian-lupin-mobile
enabled` reads true, that job owns the mobile wiki and Lupin's tick leaves it alone. Until then the
tick indexes the mobile app by detection and does not read the app's `index` keys.

The tick also carries the vector set's staleness verdict (vector_status.py) on its report. It does so
whether or not the daily vector refresh job is switched on.

Only one tick of a repo runs at a time. A second one, such as a second Run now press, logs one line,
writes no job record and leaves the store alone.

Exit 0 means nothing was due, another tick was running, or the run finished and nothing is held.
Exit 1 means the run could not finish, or an install was refused.
Exit 2 means the run finished and some rows are held in the pending file.
Exit 3 means the tick is switched off.
"""
import argparse
import datetime
import fcntl
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import build as build_mod
from cosa.repo.symindex import paths
from cosa.repo.symindex import spec as spec_mod
from cosa.repo.symindex.librarian_queue import CORRELATION_KEY, MOBILE_CORRELATION_KEY, MOBILE_ROLLUP_PREFIX, ROLLUP_PREFIX, Librarian
from cosa.repo.symindex.task_store_adapter import TaskStoreAdapter
from cosa.repo.symindex.wiki_lint import queue
from cosa.rest import cron_job_switches
from cosa.rest import job_registry as jr
from cosa.utils.atomic_json import load_json_dict
from cosa.utils.flag_text import is_flag_on
from cosa.utils.polling import wait_for_server
from lupin_mcp import job_summary as js
from lupin_mcp import job_summary_adapters as jsa
from lupin_mcp.cron_switch_read import read_switch, switch_key
from lupin_mcp.persona_normalization import canonical_persona_key

CRON_TAG         = "# wiki-librarian-tick-lupin"
CRON_SCHEDULE    = "17 10 * * *"
FIRST_HOUR       = 10
ACTOR            = "wiki-librarian tick"
JOB_NAME         = "wiki-librarian-lupin"               # Lupin's row in the job registry
STATE_NAME       = "tick-state.json"
PENDING_NAME     = "pending.jsonl"
LOG_NAME         = "librarian.log"
LOCK_NAME        = "run.lock"                           # held by the one tick of this repo that is running
DEFAULT_API_BASE = "http://localhost:7999"
CAP_KEY          = "wiki librarian max creates per tick"
CAP_ENV          = "WIKI_LIBRARIAN_MAX_CREATES"
ENABLED_KEY      = "wiki librarian tick enabled"
DEFAULT_CAP      = 10
WIKI_SUBPATH     = os.path.join( "src", "docs", "wiki" )

MOBILE_ROOT_KEY     = "wiki librarian mobile repo root"
MOBILE_INDEX_KEY    = "wiki librarian mobile index dir"
MOBILE_OWNER_KEY    = "wiki librarian mobile owner persona"
MOBILE_MANAGER_KEY  = "wiki librarian mobile accountable manager"
MOBILE_PENDING_NAME = "pending-lupin-mobile.jsonl"
MOBILE_PERSONA      = "tiffany"
MOBILE_REPO_NAME    = "lupin-mobile"
MOBILE_JOB_NAME     = "wiki-librarian-lupin-mobile"        # while this job's switch is on, it lints the mobile wiki and Lupin's tick does not

MISSES_NAME      = "misses.jsonl"
PAGE_LIMIT       = 500
EXIT_DISABLED    = 3


class InstallRefused( RuntimeError ):
    """The installer would have had to write without the shared crontab lock."""


def data_dir( root=None ):
    """
    Name the folder that holds the pending file, the log and the state.

    Requires:
        - root is a repo root path, or None for the project root

    Ensures:
        - returns <fleet data root>/reuse-review/librarian
        - nothing is created
    """
    from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
    return os.path.join( str( fleet_data_root( root ) ), "reuse-review", "librarian" )


def read_value( key, reader=None, errors=None ):
    """
    Read one value from the configuration file, fresh.

    Requires:
        - reader is a callable ( key ) returning a string or None, or None for the live disk reader

    Ensures:
        - returns the raw string, or None when the key is absent or unreadable
        - a read failure appends its message to errors when errors is a list
        - never raises
    """
    try:
        if reader is not None: return reader( key )
        from lupin_mcp import fleet_cap_ini_io, fleet_size_cap
        return fleet_cap_ini_io.read_value_from_disk( fleet_size_cap.config_file_path(), key )
    except Exception as error:
        if errors is not None: errors.append( str( error ) )
        return None


def read_create_cap( environ, reader=None ):
    """
    Read how many rows one tick may create.

    Ensures:
        - returns the environment value when it is a positive integer
        - otherwise returns the configuration file's value when that is a positive integer
        - otherwise returns DEFAULT_CAP
        - never raises
    """
    raw = environ.get( CAP_ENV, "" ).strip()
    if raw.isdigit() and int( raw ) > 0: return int( raw )
    value = ( read_value( CAP_KEY, reader ) or "" ).strip()
    return int( value ) if value.isdigit() and int( value ) > 0 else DEFAULT_CAP


def read_enabled( reader=None, errors=None, key=ENABLED_KEY ):
    """
    Read the switch that turns a tick on.

    Requires:
        - key is the configuration key of the switch; the default is the librarian's

    Ensures:
        - returns True only when the key reads true, 1, yes or on, in any case
        - an absent key, an unreadable file or any other text returns False
        - a read failure appends its message to errors when errors is a list
        - never raises
    """
    return is_flag_on( read_value( key, reader, errors ) )


def read_persona( key, default, reader=None ):
    """
    Read a persona name from the configuration file.

    Ensures:
        - returns the stripped value, or default when the key is absent or blank
        - never raises
    """
    return ( read_value( key, reader ) or "" ).strip() or default


def read_mobile_corpus( reader=None, lupin_root=None ):
    """
    Read the settings of the lupin-mobile corpus.

    Requires:
        - reader is a callable ( key ) returning a string or None, or None for the live disk reader
        - lupin_root is the lupin checkout path, or None for cu.get_project_root()

    Ensures:
        - a blank or absent `wiki librarian mobile repo root` defaults to the lupin-mobile folder beside the lupin checkout
        - returns None when that default folder does not exist, which skips the corpus; a configured root is taken as given
        - otherwise returns a dict with root, wiki_dir ( <root>/src/docs/wiki ), index_dir, owner and manager
        - index_dir is the configured folder, or None when the key is blank, which means the default folder beside the fleet data
        - owner defaults to MOBILE_PERSONA, and manager defaults to the owner
        - never raises
    """
    root = ( read_value( MOBILE_ROOT_KEY, reader ) or "" ).strip()
    if not root:
        import cosa.utils.util as cu
        root = os.path.join( os.path.dirname( os.path.abspath( lupin_root or cu.get_project_root() ) ), MOBILE_REPO_NAME )
        if not os.path.isdir( root ): return None
    owner = read_persona( MOBILE_OWNER_KEY, MOBILE_PERSONA, reader )
    return { "root": root, "wiki_dir": os.path.join( root, WIKI_SUBPATH ), "owner": owner,
             "index_dir": ( read_value( MOBILE_INDEX_KEY, reader ) or "" ).strip() or None,
             "manager": read_persona( MOBILE_MANAGER_KEY, owner, reader ) }


def due( now, state ):
    """
    Decide whether a run is due.

    Requires:
        - now is a datetime in local time
        - state is the dict read_state returned

    Ensures:
        - returns True when it is FIRST_HOUR or later and the last finished run was on another day
        - returns False before FIRST_HOUR, and False after a run that finished today
    """
    if now.hour < FIRST_HOUR: return False
    return state.get( "last_run_date" ) != now.date().isoformat()


def read_state( path ):
    """
    Read the state file.

    Ensures:
        - returns the dict in the file, or an empty dict when the file is absent or unreadable
    """
    return load_json_dict( path )


def write_state( path, state ):
    """
    Write the state file by temporary name and rename.

    Requires:
        - state is a JSON-serializable dict
    """
    os.makedirs( os.path.dirname( path ), exist_ok=True )
    temp = path + ".tmp"
    with open( temp, "w", encoding="utf-8" ) as handle: json.dump( state, handle, sort_keys=True )
    os.replace( temp, path )


def make_logger( path ):
    """
    Build a function that appends one stamped line to the librarian log.

    Ensures:
        - the folder is created on the first line
        - a line that cannot be written is dropped, never raised
    """
    def log( line ):
        stamp = datetime.datetime.now().astimezone().isoformat( timespec="seconds" )
        try:
            os.makedirs( os.path.dirname( path ), exist_ok=True )
            with open( path, "a", encoding="utf-8" ) as handle: handle.write( f"{stamp} {line}\n" )
        except OSError: pass
    return log


class LiveStore( TaskStoreAdapter ):
    """
    The store adapter the tick uses: the task-store HTTP client behind three calls.

    Requires:
        - settings is the dict load_task_store_settings returns
        - api_key is the outbound key string
        - client is the task_store_client module, or a stand-in with the same functions

    Ensures:
        - a create is filed by the row's manager persona with the tick named in brackets, "cheech (wiki-librarian tick)",
          under the standing authority; an amend carries the tick as its actor and the same authority
    """

    create_extra = { "authority": "standing" }
    filer_tool   = ACTOR
    amend_extra  = { "actor": ACTOR, "authority": "standing" }

    def _pages( self, correlation_key, extra ):
        """
        Read every page of one filtered query.

        Ensures:
            - returns ( True, status, { "tasks": rows } ) holding every row, following offsets while the store says more remain
            - returns ( False, status, body ) for a failed page
            - a page the store cut short for size ("truncated") is followed to the next offset, since has_more stays true and the cut page holds at least one row
        """
        rows, offset = [], 0
        while True:
            params = { "correlation_key": correlation_key, "limit": PAGE_LIMIT, "offset": offset, **extra }
            ok, status, body = self.client.query_tasks( self.settings, self.api_key, params )
            if not ok: return False, status, body
            page  = body.get( "tasks", [] )
            rows += page
            if not body.get( "has_more" ) or not page: return True, status, { "tasks": rows }
            offset += len( page )

    def _merged( self, correlation_key, passes ):
        """Run each filtered query and merge the rows by id; the first failure is returned as it is."""
        seen = {}
        for extra in passes:
            ok, status, body = self._pages( correlation_key, extra )
            if not ok: return ok, status, body
            for row in body[ "tasks" ]: seen[ row[ "id" ] ] = row
        return True, 200, { "tasks": list( seen.values() ) }

    def query( self, correlation_key ):
        """Return ( ok, status, body ) for open, parked and held rows."""
        return self._merged( correlation_key, ( { "hide_parked": "false" }, { "status": "not_approved" } ) )

    def query_all( self, correlation_key ):
        """Return ( ok, status, body ) for every row, done and dropped included."""
        return self._merged( correlation_key, ( { "include_terminal": "true", "hide_parked": "false" }, { "status": "not_approved" } ) )


def notify_owner( persona, text, environ, post=None, api_key=None, project=chs.DEFAULT_REPO, sender=( "wiki-librarian-tick", "wiki librarian tick", "📚" ) ):
    """
    Send one direct message to the persona that owns the librarian rows.

    Requires:
        - persona is a non-empty persona name
        - post is a callable ( base, key, path, payload ) returning ( status, text ), or None for the live one
        - project is the repo the rows belong to, sent as the notice's sender project
        - sender is ( sender id, sender persona, icon ), the librarian's by default

    Ensures:
        - returns True when the server answered 201
        - never raises: a missing key or a failed post returns False
    """
    from cosa.utils import hook_link_tick as hlt
    post = post or hlt.post_json
    base = environ.get( "LUPIN_API_BASE", DEFAULT_API_BASE ).rstrip( "/" )
    try: key = ( api_key or hlt._api_key )()
    except Exception: return False
    status, _ = post( base, key, "/api/dm/send", { "sender_session_id": sender[ 0 ], "sender_persona": sender[ 1 ],
                                                    "sender_icon": sender[ 2 ], "sender_project": project, "recipient_persona": persona, "body": text } )
    return status == 201


def run_mobile( corpus, librarian, log ):
    """
    Lint the lupin-mobile wiki against its Dart index and sync its rollup rows.

    Requires:
        - corpus is the dict read_mobile_corpus returned
        - librarian is a Librarian built with the mobile correlation key and title prefix

    Ensures:
        - returns ( ok, summary ); summary holds findings and the sync counts when ok, and a reason when not
        - the index is freshened, or built, in the configured index folder, or the default folder for that repo
        - the files indexed are the detected ones; the mobile app's `external repo lupin-mobile index *` keys are for its own job
        - a wiki with no capability page, or an index with no symbols, is refused before the sync so an empty lint read cannot clear the rollups
        - a store that could not be read returns not ok with the reason
        - nothing is committed or written inside the mobile repo
    """
    wiki_dir = corpus[ "wiki_dir" ]
    if not list( ( pathlib.Path( wiki_dir ) / "capabilities" ).glob( "*.md" ) ):
        log( f"lupin-mobile corpus refused: no capability page under {wiki_dir}; an empty lint read would clear every open rollup" )
        return False, { "reason": "no capability page" }
    gen    = build_mod.ensure( corpus[ "root" ], corpus[ "index_dir" ] or paths.default_out_dir( corpus[ "root" ] ), spec_mod.detected_spec( corpus[ "root" ] ) )
    header = build_mod.read_header( gen )
    if not header[ "counts" ][ "symbols" ]:
        log( "lupin-mobile corpus refused: the Dart index holds no symbols; an empty lint read would clear every open rollup" )
        return False, { "reason": "no symbols in the index" }
    findings = queue( pathlib.Path( wiki_dir ), gen )
    try: counts = librarian.sync( findings, header[ "symbols_sha" ] )
    except RuntimeError as error:
        log( f"lupin-mobile corpus could not finish: {error}" )
        return False, { "reason": str( error ) }
    return True, { "findings": len( findings ), **counts }


def run_tick( root, wiki_dir, out_dir, librarian, export_fn, misses_path, state_path, now, force=False, log=print, vector_check=None, mobile=None ):
    """
    Run one tick.

    Requires:
        - librarian is a Librarian
        - export_fn is a callable ( rows, path ) returning an object with written and skipped, as miss_record.export_report does
        - now is a datetime in local time
        - vector_check is a callable () returning the vector status dict, or None to skip the check
        - mobile is a callable () returning ( ok, summary ) as run_mobile does, or None when there is no second corpus

    Ensures:
        - returns ( exit_code, summary dict ); a run that finished names the librarian's project under repo and counts the capability pages it linted under pages
        - nothing is done and 0 is returned when the run is not due and force is False
        - a wiki folder with no capability page, or an index with no symbols, returns 1 before the sync and leaves the store and state untouched
        - the index sha from the index header goes to the librarian for its clear notices
        - the export reads every row of the librarian's own correlation key, done and dropped included
        - the state file records today's date only when the sync finished
        - a store that could not be read returns 1 and leaves the state and pending file as they were
        - a miss export that raises ValueError or OSError returns 1 and leaves the state as it was
        - every block the export could not read is logged with its row title and reason
        - a vector_check that answers puts its stale flag and reasons in the summary under vector_status
        - a vector_check that raises OSError or ValueError is logged, leaves the summary without vector_status and does not fail the tick
        - a mobile corpus runs after the lupin export and before the state is written, and its summary goes under lupin_mobile
        - a mobile corpus that is not ok returns 1 and leaves the state as it was, so the next tick runs both corpora again
        - held mobile rows make the exit code 2, like held lupin rows
    """
    state = read_state( state_path )
    if not force and not due( now, state ): return 0, { "ran": False, "reason": "not due" }
    pages = list( ( pathlib.Path( wiki_dir ) / "capabilities" ).glob( "*.md" ) )
    if not pages:
        log( f"tick refused: no capability page under {wiki_dir}; an empty lint read would clear every open rollup" )
        return 1, { "ran": False, "reason": "no capability page" }
    gen    = build_mod.ensure( root, out_dir )
    header = build_mod.read_header( gen )
    if not header[ "counts" ][ "symbols" ]:
        log( "tick refused: the symbol index holds no symbols; an empty lint read would clear every open rollup" )
        return 1, { "ran": False, "reason": "no symbols in the index" }
    findings = queue( pathlib.Path( wiki_dir ), gen )
    try:
        counts = librarian.sync( findings, header[ "symbols_sha" ] )
        ok, status, body = librarian.store.query_all( librarian.correlation_key )
    except RuntimeError as error:
        log( f"tick could not finish: {error}" )
        return 1, { "ran": False, "reason": str( error ) }
    if not ok:
        log( f"tick could not read rows to export: status {status}" )
        return 1, { "ran": False, "reason": f"export query failed: {status}" }
    try:
        os.makedirs( os.path.dirname( os.path.abspath( misses_path ) ), exist_ok=True )
        report = export_fn( body.get( "tasks", [] ), misses_path )
    except ( ValueError, OSError ) as error:
        log( f"tick could not write the misses file: {error}; if the empty export is right, move {misses_path} aside and run again" )
        return 1, { "ran": False, "reason": str( error ) }
    for item in report.skipped: log( f"miss block skipped: {item[ 'title' ]}: {item[ 'reason' ]}" )
    exported = report.written
    mobile_summary = None
    if mobile is not None:
        mobile_ok, mobile_summary = mobile()
        if not mobile_ok: return 1, { "ran": False, "reason": f"lupin-mobile: {mobile_summary[ 'reason' ]}" }
    write_state( state_path, { "last_run_date": now.date().isoformat(), "findings": len( findings ), **counts, "misses": exported } )
    summary = { "ran": True, "repo": librarian.project, "pages": len( pages ), "findings": len( findings ), "misses": exported, **counts }
    if mobile_summary is not None: summary[ "lupin_mobile" ] = mobile_summary
    if vector_check is not None:
        try:
            verdict = vector_check()
            summary[ "vector_status" ] = { "stale": verdict[ "stale" ], "reasons": verdict[ "reasons" ] }
        except ( OSError, ValueError ) as error:
            log( f"vector status check failed: {error}" )
    log( "tick finished: " + json.dumps( summary, sort_keys=True ) )
    held = counts[ "pending" ] or ( mobile_summary is not None and mobile_summary[ "pending" ] )
    return ( 2 if held else 0 ), summary


CRONTAB_OVERRIDE    = "LUPIN_CRONTAB"                              # one variable every crontab writer honors, so a scratch crontab is safe for all of them
GENERATED_BLOCK_TAG = "# lupin-cron-generated"                      # ends the header comment of the block lupin_mcp.cron_generate writes


def crontab_command( environ, own_variable=None ):
    """
    Pick the crontab command a tool reads and writes through.

    Requires:
        - environ maps names to values; own_variable names the tool's older override, or is None
    Ensures:
        - returns [ environ[ LUPIN_CRONTAB ] ] when that is set and not empty, so one scratch crontab covers every tool
        - else returns [ the tool's own variable ] when it is set, else [ "crontab" ]
    """
    if environ.get( CRONTAB_OVERRIDE ): return [ environ[ CRONTAB_OVERRIDE ] ]
    return [ environ.get( own_variable, "crontab" ) ] if own_variable else [ "crontab" ]


def install_command( root ):
    """
    Say the one shell command that writes every Lupin cron line.

    Requires:
        - root is the main checkout path
    Ensures:
        - returns the cd, environment and cron_generate --install line, with no leading space and no newline
    """
    return f"cd {root} && LUPIN_ROOT={root} PYTHONPATH={root}/src .venv/bin/python -m lupin_mcp.cron_generate --install"


def install_moved_text( root ):
    """
    Say where the cron installer went.

    Requires:
        - root is the main checkout path
    Ensures:
        - returns the text a retired --install prints: one tool writes every cron line, and the exact command that runs it
    """
    return ( "--install is retired: one tool writes every Lupin cron line from src/conf/job-registry.json. From the main checkout, with PLANNING_IS_PROMPTING_ROOT set, run:\n"
             f"  {install_command( root )}" )


def cron_lines_for( run, schedule, boot_delay_seconds ):
    """
    Pair a daily cron line with a slow-start reboot line for one command.

    Requires:
        - run is the full shell command, already ending with its cron tag
        - schedule is a five-field cron schedule; boot_delay_seconds is a non-negative integer

    Ensures:
        - returns [ daily line, reboot line ]
        - the daily line is the schedule, a space, then run
        - the reboot line is "@reboot sleep <boot_delay_seconds> && " then run
    """
    return [ f"{schedule} {run}", f"@reboot sleep {boot_delay_seconds} && {run}" ]


def cron_lines( root, python, log_path ):
    """
    Build the two cron lines.

    Requires:
        - root is the main checkout path; python is the interpreter path

    Ensures:
        - returns [ daily line, reboot line ], each ending with CRON_TAG
        - the reboot line gives a slow start 120 seconds before the run
    """
    run = f"cd {root} && LUPIN_ROOT={root} PYTHONPATH={root}/src {python} -m cosa.repo.symindex.librarian_tick >> {log_path} 2>&1 {CRON_TAG}"
    return cron_lines_for( run, CRON_SCHEDULE, 120 )


def merge_lines( current, lines, tag=CRON_TAG, legacy=() ):
    """
    Replace every tagged line of a crontab text with lines.

    Requires:
        - current is the crontab text; lines is the list from cron_lines or an empty list
        - tag is the comment that ends each line of one tool, or a tuple of such comments; the default is the librarian's
        - legacy is a tuple of substrings: an old line holding one of them, whatever its ending, is a hand-written copy of a line being replaced

    Ensures:
        - lines that do not carry the tag, and hold no legacy substring, keep their text and order
        - the tagged lines end the text, once each
    """
    kept = [ line for line in current.splitlines() if not line.rstrip().endswith( tag ) and not any( word in line for word in legacy ) ]
    return "\n".join( kept + list( lines ) ) + "\n"


def load_crontab_lock( environ ):
    """
    Load the shared crontab lock context manager from the planning-is-prompting repo.

    Requires:
        - environ names PLANNING_IS_PROMPTING_ROOT

    Ensures:
        - returns the crontab_lock context manager function
        - raises InstallRefused when the variable is unset or the module file is absent
    """
    home = environ.get( "PLANNING_IS_PROMPTING_ROOT" )
    if not home: raise InstallRefused( "PLANNING_IS_PROMPTING_ROOT is not set, so the shared crontab lock cannot be found" )
    path = os.path.join( home, "workflow", "scripts", "crontab_lock.py" )
    if not os.path.isfile( path ): raise InstallRefused( f"{path} does not exist, so the shared crontab lock cannot be loaded" )
    spec   = importlib.util.spec_from_file_location( "crontab_lock", path )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    return module.crontab_lock


def _rewrite( lines, crontab_cmd, backup_dir, now, tag=CRON_TAG, legacy=(), on_backup=None ):
    """
    Do the read, backup and write of one crontab edit; the caller holds the lock.

    Ensures:
        - returns ( new text, None ) on success and ( None, failure text ) on any failed step
        - nothing is written after a failed read or a failed backup
        - the backup is a new file, crontab-<stamp>.txt, or crontab-<stamp>_2.txt and up when that name is taken; no backup is ever overwritten
        - on_backup, when given, is called with the backup's path once it is written
    """
    read = subprocess.run( [ *crontab_cmd, "-l" ], capture_output=True, text=True )
    if read.returncode not in ( 0, 1 ): return None, f"crontab -l failed: {read.stderr.strip()}"
    old = read.stdout if read.returncode == 0 else ""
    try:
        os.makedirs( backup_dir, exist_ok=True )
        stem = os.path.join( backup_dir, f"crontab-{now.strftime( '%Y%m%d-%H%M%S' )}" )
        path, number, handle = f"{stem}.txt", 1, None
        while handle is None:
            try: handle = open( path, "x", encoding="utf-8" )               # exclusive create: a second run in the same second takes the next name
            except FileExistsError: number, path = number + 1, f"{stem}_{number + 1}.txt"
        with handle: handle.write( old )
    except OSError as error: return None, f"no backup, so no write: {error}"
    if on_backup is not None: on_backup( path )
    new   = merge_lines( old, lines, tag, legacy )
    write = subprocess.run( [ *crontab_cmd, "-" ], input=new, capture_output=True, text=True )
    if write.returncode != 0: return None, f"crontab write failed: {write.stderr.strip()}"
    return new, None


def edit_crontab( lines, environ, crontab_cmd, backup_dir, now, tag=CRON_TAG, owner="wiki-librarian-tick", legacy=(), on_backup=None ):
    """
    Read, back up and rewrite the crontab under the shared lock.

    Requires:
        - lines is the list to install, or an empty list to remove ours
        - crontab_cmd is the command list, for example [ "crontab" ]
        - tag and owner name the tool: its line tag (or a tuple of tags) and the owner the lock records; the defaults are the librarian's
        - legacy is passed to merge_lines
        - on_backup is None, or a callable that takes the path of the backup written

    Ensures:
        - the whole read and write sit inside the lock
        - a timestamped backup of the old text is written first; no backup means no write
        - returns the new crontab text
        - raises InstallRefused when the lock module is missing, and RuntimeError when a crontab call or the backup fails
    """
    lock = load_crontab_lock( environ )
    with lock( owner=owner ):
        new, failure = _rewrite( lines, crontab_cmd, backup_dir, now, tag, legacy, on_backup )
    if failure is not None: raise RuntimeError( failure )
    return new


def status_text( crontab_text, tag=CRON_TAG, expected=2 ):
    """
    Describe the tagged lines found in a crontab text.

    Requires:
        - tag is the comment that ends each line of one tool; the default is the librarian's
        - expected is the number of lines a full install writes, or a tuple of the numbers that count as full

    Ensures:
        - returns "installed: n lines" when n is expected, "partly installed: n lines" for any other n above 0, or "not installed"
    """
    count = sum( 1 for line in crontab_text.splitlines() if line.rstrip().endswith( tag ) )
    if count == 0: return "not installed"
    full = expected if isinstance( expected, tuple ) else ( expected, )
    return f"installed: {count} lines" if count in full else f"partly installed: {count} lines"


def manage_cron( args, root, environ, now, out, err, cmd, backup_dir, tag, owner, expected, label, print_text ):
    """
    Run one per-job cron verb: print, retired install, uninstall or status.

    Requires:
        - args has install, status and uninstall flags; none set means --print-install
        - cmd is the crontab command list; backup_dir is where uninstall backs up first; tag, owner and expected are the job's own
        - print_text is a callable returning the text --print-install shows; label starts an error line; out and err take one line
    Ensures:
        - --install is retired: install_moved_text goes to err and 1 is returned, with the crontab untouched
        - --status reports through status_text; --uninstall goes through edit_crontab with tag and owner, after a backup, then says "uninstalled"
        - otherwise print_text() goes to out and nothing changes
        - returns 0, or 1 with "label: reason" on err when the install is refused or the crontab call fails
    """
    if args.install:
        err( install_moved_text( root ) )
        return 1
    try:
        if args.status:
            read = subprocess.run( [ *cmd, "-l" ], capture_output=True, text=True )
            out( status_text( read.stdout if read.returncode == 0 else "", tag, expected ) )
            return 0
        if args.uninstall:
            edit_crontab( [], environ, cmd, backup_dir, now, tag=tag, owner=owner )
            out( "uninstalled" )
            return 0
        out( print_text() )
        return 0
    except ( InstallRefused, RuntimeError ) as error:
        err( f"{label}: {error}" )
        return 1


def _live_store( store_class=None ):
    """
    Build the store adapter over the live task-store client.

    Requires:
        - store_class is None for LiveStore, or a class that takes LiveStore's arguments

    Ensures:
        - returns one store_class over the configured server, the outbound key and the hooks' client
    """
    from lupin_cli.claude_code.hooks.lib import task_store_client as client
    from lupin_cli.claude_code.hooks.lib.task_store_settings import load_task_store_settings
    return ( store_class or LiveStore )( load_task_store_settings(), client.read_api_key(), client )


def _live_librarian( environ, pending_path, log, context, row ):
    """
    Build the Librarian of one repo's run with the live store and the owner notice.

    Requires:
        - context is code_health_settings.repo_context's answer; row is the run's job registry row

    Ensures:
        - rows carry the context's task project, and its triage owner and accountable manager as persona keys
        - the correlation key and title prefix are the row's, or Lupin's defaults for a Lupin row without them
        - the notice goes to the accountable manager from the repo's project

    Raises:
        - ValueError for another repo's row that lacks correlation_key or rollup_prefix, which would take Lupin's
    """
    key, prefix = row.get( "correlation_key" ), row.get( "rollup_prefix" )
    if context[ "name" ] != chs.DEFAULT_REPO and not ( key and prefix ):
        raise ValueError( f"the job row {row[ 'job' ]!r} needs correlation_key and rollup_prefix; without them its run would take Lupin's rows" )
    manager = canonical_persona_key( context[ "accountable_manager" ] )
    return Librarian( _live_store(), pending_path, log, notify=lambda text: notify_owner( manager, text, environ, project=context[ "name" ] ),
                      project=context[ "task_project" ], owner=canonical_persona_key( context[ "triage_owner" ] ), manager=manager,
                      max_creates=read_create_cap( environ ), correlation_key=key or CORRELATION_KEY, rollup_prefix=prefix or ROLLUP_PREFIX )


def _live_mobile_librarian( corpus, environ, pending_path, log ):
    """
    Build the Librarian for the lupin-mobile corpus, through _live_librarian.

    Requires:
        - corpus is the dict read_mobile_corpus returned

    Ensures:
        - its rows carry project lupin-mobile, the mobile correlation key and the mobile title prefix
        - the owner and manager of the corpus are used as persona keys
        - its pending file is separate from lupin's, set by the caller
    """
    context = { "name": MOBILE_REPO_NAME, "task_project": MOBILE_REPO_NAME, "triage_owner": corpus[ "owner" ], "accountable_manager": corpus[ "manager" ] }
    row     = { "job": MOBILE_JOB_NAME, "correlation_key": MOBILE_CORRELATION_KEY, "rollup_prefix": MOBILE_ROLLUP_PREFIX }
    return _live_librarian( environ, pending_path, log, context, row )


def _live_export():
    """Return the report-giving miss exporter from miss_record."""
    from cosa.repo.symindex.miss_record import export_report
    return export_report


def main( argv=None, environ=None, now=None, out=sys.stdout, err=sys.stderr, crontab_cmd=None, make_librarian=None, export_fn=None, enabled_fn=None,
          make_mobile_librarian=None, mobile_corpus_fn=None, wait_fn=None ):
    """
    Run the command line.

    Requires:
        - argv is a list of arguments, or None for sys.argv

    Ensures:
        - with no mode flag, runs one tick and returns its exit code
        - a tick started by hand (--force, or LUPIN_JOB_TRIGGER "hand" as Run now sets it) skips the not-due check
        - a tick that is switched off logs one line and returns EXIT_DISABLED before anything is built or read
        - while another tick of this repo runs, returns 0 without syncing the store or writing a job record
        - a switched-on tick waits for the server ( wait_fn, or polling.wait_for_server ) before it builds the librarian or reads the store
        - a server that never answers logs and records the seconds waited and returns 1
        - the run's job row is the one LUPIN_JOB_NAME names, else Lupin's; a refused row or repo prints one line to err and returns 1
        - Lupin's run also runs a configured lupin-mobile corpus; an unset one is logged and skipped
        - that corpus is skipped with a log line while the mobile librarian job's switch reads true; any other reading runs it
        - another repo's run reads no second corpus; it exports its own misses and checks its own vector set,
          and its stale row takes the repo's title prefix
        - the vector status check runs in every tick, whether or not the vector refresh switch is on, because a refresh that is off is when the set goes stale
        - --print-install prints the cron lines and changes nothing
        - --install, --uninstall and --status go through edit_crontab or read the crontab
        - an InstallRefused or a RuntimeError prints one line to err and returns 1
    """
    environ = os.environ if environ is None else environ
    now     = now or datetime.datetime.now()
    parser  = argparse.ArgumentParser( prog="python -m cosa.repo.symindex.librarian_tick", description=__doc__.split( "\n\n" )[ 0 ] )
    mode    = parser.add_mutually_exclusive_group()
    for flag in ( "--install", "--uninstall", "--status", "--print-install" ): mode.add_argument( flag, action="store_true" )
    parser.add_argument( "--force", action="store_true" )
    parser.add_argument( "--root" )
    parser.add_argument( "--misses-out", help="where misses.jsonl is written; the default is the librarian data folder" )
    parser.add_argument( "--python", default=sys.executable )
    args    = parser.parse_args( argv )
    root    = args.root or os.environ.get( "LUPIN_ROOT" ) or os.getcwd()
    folder  = data_dir( root )
    cmd     = crontab_cmd or crontab_command( environ, "WIKI_LIBRARIAN_CRONTAB" )
    lines   = cron_lines( root, args.python, os.path.join( folder, LOG_NAME ) )
    if args.print_install:
        print( "\n".join( lines ), file=out )
        return 0
    if args.install:
        print( install_moved_text( root ), file=err )
        return 1
    try:
        if args.uninstall:
            edit_crontab( [], environ, cmd, os.path.join( folder, "crontab-backups" ), now )
            print( "uninstalled", file=out )
            return 0
        if args.status:
            read = subprocess.run( [ *cmd, "-l" ], capture_output=True, text=True )
            print( status_text( read.stdout if read.returncode == 0 else "" ), file=out )
            return 0
    except ( InstallRefused, RuntimeError ) as error:
        print( f"wiki-librarian-tick: {error}", file=err )
        return 1
    log       = make_logger( os.path.join( folder, LOG_NAME ) )
    read_errors = []
    if not ( enabled_fn or ( lambda: read_enabled( errors=read_errors ) ) )():
        log( f"tick could not read {ENABLED_KEY}, so it stays off: {read_errors[ 0 ]}" if read_errors else f"tick is switched off: {ENABLED_KEY} is not true" )
        print( json.dumps( { "ran": False, "reason": "switched off" }, sort_keys=True ), file=out )
        jsa.record_librarian( folder, { "ran": False, "reason": "switched off" }, EXIT_DISABLED, now, environ )
        return EXIT_DISABLED
    pending   = os.path.join( folder, PENDING_NAME )
    answered, waited = ( wait_fn or wait_for_server )()
    if not answered:
        reason = f"the server did not answer: waited {waited} seconds"
        log( f"tick could not start: {reason}" )
        print( json.dumps( { "ran": False, "reason": reason }, sort_keys=True ), file=out )
        jsa.record_librarian( folder, { "ran": False, "reason": reason }, 1, now, environ )
        return 1
    try:
        import cosa.utils.util as cu
        row       = jr.row_of_run( jr.load_registry( cu.get_project_root() ), JOB_NAME, environ.get( "LUPIN_JOB_NAME" ), args.root )
        context   = chs.repo_context( root )
        librarian = make_librarian( environ, pending, log ) if make_librarian else _live_librarian( environ, pending, log, context, row )
    except ValueError as error:
        log( f"tick refused: {error}" )
        print( f"wiki-librarian-tick: {error}", file=err )
        jsa.record_librarian( folder, { "ran": False, "reason": str( error ) }, 1, now, environ )
        return 1
    wiki_dir = str( paths.wiki_root( root ) )
    from cosa.repo.symindex import vector_status
    mobile = None
    other  = None if context[ "name" ] == chs.DEFAULT_REPO else context[ "title_prefix" ]
    export = export_fn or _live_export()
    check  = lambda: vector_status.check( root, now, librarian=librarian, environ=environ, log=log, other_title_prefix=other )
    if other is None:
        corpus = ( mobile_corpus_fn or ( lambda: read_mobile_corpus( lupin_root=root ) ) )()
        if corpus is None: log( f"lupin-mobile corpus skipped: {MOBILE_ROOT_KEY} is not set and no {MOBILE_REPO_NAME} folder sits beside {root}" )
        elif read_switch( cron_job_switches.ini_path(), MOBILE_JOB_NAME ) is True:
            log( f"lupin-mobile corpus skipped: {switch_key( MOBILE_JOB_NAME )} is true, so that job lints it" )
        else:
            mobile_librarian = ( make_mobile_librarian or _live_mobile_librarian )( corpus, environ, os.path.join( folder, MOBILE_PENDING_NAME ), log )
            mobile           = lambda: run_mobile( corpus, mobile_librarian, log )
    os.makedirs( folder, exist_ok=True )
    with open( os.path.join( folder, LOCK_NAME ), "a" ) as lock:                  # closing it, or dying, frees the lock
        try: fcntl.flock( lock, fcntl.LOCK_EX | fcntl.LOCK_NB )
        except BlockingIOError:
            reason = "another tick is already running"                            # no job record: the running tick writes it
            log( f"tick refused: {reason}" )
            print( json.dumps( { "ran": False, "reason": reason }, sort_keys=True ), file=out )
            return 0
        try:
            code, summary = run_tick( root, wiki_dir, None, librarian, export, args.misses_out or os.path.join( folder, MISSES_NAME ),
                                      os.path.join( folder, STATE_NAME ), now, force=args.force or js.trigger_from_env( "cron", environ ) == "hand", log=log,
                                      vector_check=check, mobile=mobile )
        except Exception as error:                                         # the job's own record says it failed; the exception still ends the run
            jsa.record_librarian( folder, { "ran": False, "reason": f"{type( error ).__name__}: {error}" }, 1, now, environ )
            raise
        jsa.record_librarian( folder, summary, code, now, environ )
    print( json.dumps( summary, sort_keys=True ), file=out )
    return code


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
