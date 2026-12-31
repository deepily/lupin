"""
The daily duplicate check: judge the new definitions of main against the rest of the tree.

The window runs from the last successful run to now. The pool and the new definitions come from a detached worktree
at the window's end commit. The pool leaves out every earlier version of a new definition. Judge calls are capped per run.
What the cap leaves is left to judge on the next run. It is the daily check of the third remediation plan.
With --ceiling the cap is the number left to judge plus the day's inflow, up to the ceiling. With --baseline the new definitions are every
definition of the tree, and the ones left to judge are drained over several runs. A left-to-judge count that rises on several daily runs in a row alerts Rick.
"""
import argparse
import contextlib
import datetime
import functools
import json
import math
import os
import pathlib
import shlex
import subprocess
import sys
import time

from cosa.config.app_timezone import format_app_time
import cosa.utils.util as cu
from cosa.config import app_timezone
from cosa.repo import code_health_settings as chs
from cosa.repo.doc_lint import model_transport
from cosa.repo.duplicate_check import cluster, extract, judge, pipeline
from cosa.repo.duplicate_check import config as cfg_mod
from cosa.repo.duplicate_check import errors as err
from cosa.repo.duplicate_check.proof import label_prep, proof_cli
from cosa.repo.symindex import librarian_tick as lt
from cosa.repo.symindex import model_server_power as msp
from cosa.repo.symindex import paths as sx_paths
from cosa.repo.symindex import spec as symindex_spec
from cosa.repo.symindex.candidates import vector_build
from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
from cosa.rest import job_registry as jr
from cosa.utils.polling import wait_for_server
from lupin_mcp import duplicate_check_audit as audit
from lupin_mcp import duplicate_check_filing as filing
from lupin_mcp import duplicate_check_history as history
from lupin_mcp import duplicate_check_status as status_mod
from lupin_mcp import job_run
from lupin_mcp import job_summary as job_summary_mod
from lupin_mcp import reuse_behaviour as behaviour
from lupin_mcp import reuse_exit_gate as eg
from lupin_mcp import reuse_outcome
from lupin_mcp import reuse_shadow as rs
from lupin_mcp import reuse_tie as tie_mod
from lupin_mcp import reuse_tools as rt
from lupin_mcp.reuse_needset import source_at

FOLDER            = ( "duplicate-check-daily", )
LAST_SUCCESS      = "last-success.json"
MANIFEST          = "interim-judge-manifest.jsonl"      # one line per judged definition: which model ruled on it, under which configuration, in which run
RUN_LOCK          = "run.lock"        # held by the one run in flight; a boot near 10:00 starts the cron line and the reboot line together
VECTORS_DIR       = "vectors"
WORKTREE_PREFIX   = "duplicate-check-daily-"
WINDOW_HOURS      = 24
BRANCH            = "main"
BRANCH_AUTO       = "auto"            # --branch auto: the newest local branch matching the glob below, else main
WORKING_GLOB      = "wip-*"
TRIGGERS          = ( "cron", "reboot", "hand" )
CARRIED_CODES     = ( err.JUDGE_CAP_REACHED, err.JUDGE_CALL_FAILED )
PREREQ_EMBEDDINGS = "embedding_endpoint"
PREREQ_BINARY     = "claude_binary"
PREREQ_FROZEN     = "frozen_config"
STAGE_JUDGING     = "judging"                                   # the stage named in a result file when the pool build, the embeddings or the judge failed
UNREADABLE        = "unreadable"
CRON_TAG          = "# duplicate-check-daily-lupin"
CRON_SCHEDULE     = "0 10 * * *"      # 10:00 every day, weekends included; nothing runs after last call, when the server is turned off
HOURLY_SCHEDULE   = "0 10-22 * * *"   # the adaptive slots: every hour from 10:00 to 22:00, while the host is on
HOUR_SECONDS      = 3600
HOUR_FILL         = 0.8               # share of an hour a chunk of judge calls is sized to fill, so a run ends before the next slot
SECONDS_PER_CALL  = 3.5               # wall-clock seconds a judge call took on 6 Nov at parallel 4, until the history gives a better figure
MIN_BASELINE_CALLS = 20               # the baseline gets what the daily work leaves of the chunk only when that is at least this many calls
ADAPTIVE_RISE_LIMIT = 6               # hourly runs in a row with a larger left-to-judge count before Rick is told
BACKOFF_SECONDS   = 5400              # after a rate limit the next slot is skipped: no run starts until this long has passed
SKIPPED           = "skipped"
ALL_FAILED_CALLS  = 20                # a run that made this many calls and judged none is a broken run, not a quiet one
ROW_SCAN_LIMIT    = 50000             # rows the store count reads before it gives up and reports nothing
TERMINAL          = ( "done", "dropped", "wont_fix" )
BASELINE_SCHEDULE = "7 11 * * *"      # 11:07, an hour after the daily run and 30 minutes before the 11:37 shadow audit drain; a morning slot, never after last call
RISE_LIMIT        = 3                 # daily runs in a row with a larger left-to-judge count before Rick is told
INSTALLED_LINES   = ( 2, 3 )          # the daily slot and the reboot line, with the baseline line when it was asked for
BASELINE          = "baseline.json"
BASELINE_DONE     = "complete"
BASELINE_OPEN     = "in_progress"
BOOT_DELAY        = 300               # seconds the host waits after a boot before the reboot line runs
LOG_NAME          = "daily.log"
LOCK_OWNER        = "duplicate-check-daily"
DM_SENDER         = ( "duplicate-check-daily", "duplicate check", "🔁" )     # who a message to another repo's triage owner comes from: sender id, persona, icon
STALE_DAYS        = 3                 # a pinned branch whose tip is this old, with a newer branch beside it, is refused
STALE_BRANCH      = "stale_branch"
MISSING_BRANCH    = "missing_branch"
BRANCH_CHANGED    = "branch_changed"      # the recorded progress belongs to another branch than the one chosen now
COMMIT_NOT_ON_BRANCH = "commit_not_on_branch"
CONTINUITY        = ( BRANCH_CHANGED, COMMIT_NOT_ON_BRANCH )
CARRY_NO_RECORD   = "no_record"                  # a carry found neither last-success.json nor baseline.json to move
CARRY_UNKNOWN     = "unknown_recorded_commit"    # the recorded commit is not in this checkout, so its tree cannot be compared
CARRY_TREE        = "tree_differs"               # the recorded commit's tree is not the target commit's tree
CARRY_LINEAGE     = "baseline_off_lineage"       # the baseline's end commit is not an ancestor of the commit last judged
CARRY_TARGET      = "target_not_on_branch"       # the target commit is not an ancestor of the branch tip, so the next run's continuity guard would refuse it
CARRY_RUNNING     = "run_in_flight"              # another run holds the run lock
STAGE_GUARD       = "branch_guard"
STAGE_BASELINE    = "baseline"        # the stage named in a result file when the baseline part of an hourly slot raised after the daily part had finished
STAGE_SETUP       = "setup"           # the stage named in a result file when the configuration, the window or the worktree failed
STAGE_SERVER      = "server_wait"     # the stage named in a result file when the server never answered, so nothing ran
REFUSED_EXIT      = 3                 # distinct from 0 ok, 1 failed and argparse's 2
UNREACHED         = ( "window", "judged", "left_to_judge", "advanced_to", "clusters", "findings", "unreadable", "backlog_total", "usage", "rate_limited", "backoff_until", "pairs" )     # keys a run that stopped early never measured; filing and audit stay absent without a hook
CARRIED           = behaviour.CARRIED     # names copied into the cron lines from the installer's environment
ERRORS_KEPT       = 3                 # distinct judge call errors a run records
ERROR_CHARS       = 200               # characters kept of each; the error line carries them into the alert


class SpendRefused( Exception ):
    """Raised when a model's daily call budget is spent; run turns it into a skipped slot."""


class Counting:
    """A judge backend that counts its calls and keeps what the first failed ones said."""

    def __init__( self, backend ):
        self.backend, self.calls, self.limited, self.failed = backend, 0, 0, 0
        self.login_dead                        = False
        self.errors                            = []
        self.server_label                      = backend.server_label

    async def complete( self, model, system_prompt, user_prompt ):
        """
        Count the call and return the backend's answer.

        Ensures:
            - a call the service refuses for a rate or usage limit is counted in limited and in failed, and raised again
            - any other call that raises a ModelCallError is counted in failed and raised again
            - errors holds the first ERRORS_KEPT distinct "type: message" texts of the counted failures, each on one line and cut to ERROR_CHARS
            - a call that fails on an expired Claude login is counted in failed, not limited
            - every later call of the run raises at once without reaching the service, whether it was limited or the login was dead
        """
        if self.limited: raise model_transport.ModelRateLimited( "the service rate-limited an earlier call of this run; no further call is made" )
        if self.login_dead: raise model_transport.ModelLoginExpired( "the Claude login failed an earlier call of this run; no further call is made" )
        self.calls += 1
        try: return await self.backend.complete( model, system_prompt, user_prompt )
        except model_transport.ModelCallError as e:
            self.failed += 1
            if isinstance( e, model_transport.ModelRateLimited ): self.limited += 1
            if isinstance( e, model_transport.ModelLoginExpired ): self.login_dead = True
            text = " ".join( f"{type( e ).__name__}: {e}".split() )[ :ERROR_CHARS ]
            if text not in self.errors and len( self.errors ) < ERRORS_KEPT: self.errors.append( text )
            raise


def git( root, *args ):
    """
    Run one git command in root.

    Ensures:
        - returns the stripped stdout

    Raises:
        - RuntimeError naming the command when git fails
    """
    out = label_prep._git( root, *args )
    if out is None: raise RuntimeError( f"git {' '.join( args )} failed in {root}" )
    return out


def read_last_success( folder ):
    """Ensures: returns the parsed last-success.json of the folder, or None when there is none."""
    path = pathlib.Path( folder ) / LAST_SUCCESS
    return json.loads( path.read_text( encoding="utf-8" ) ) if path.exists() else None


def resolve_branch( root, name ):
    """
    Turn the --branch argument into a branch name.

    Ensures:
        - returns name unchanged unless it is auto
        - for auto returns the local branch matching the working glob whose tip commit is newest, ties by name, else main
    """
    if name != BRANCH_AUTO: return name
    listed = git( root, "for-each-ref", "--format=%(refname:short) %(committerdate:unix)", f"refs/heads/{WORKING_GLOB}" )
    rows   = sorted( ( ( line.split()[ 0 ], int( line.split()[ 1 ] ) ) for line in listed.splitlines() ), key=lambda row: ( -row[ 1 ], row[ 0 ] ) )
    return rows[ 0 ][ 0 ] if rows else BRANCH


def backoff_until( folder, now ):
    """
    Say whether a rate limit still holds the check back.

    Ensures:
        - looks at the newest run that was not itself skipped
        - returns its backoff_until, an ISO time, when that is later than now; None otherwise or with no history
    """
    for line in reversed( history.read_lines( folder ) ):
        if line[ "status" ] == SKIPPED: continue
        until = line.get( "backoff_until" )
        return until if until is not None and datetime.datetime.fromisoformat( until ) > now else None
    return None


def usage_since( before, after, calls=0 ):
    """
    Work out what the calls between two usage tallies used.

    Ensures:
        - returns the difference of the tallies, the cost rounded to 4 places
        - returns None when calls were made and the SDK reported none of them, as under the agy transport: the tokens are unknown, not zero
    """
    used = { k: round( after[ k ] - before[ k ], 4 ) if k == "cost_usd" else after[ k ] - before[ k ] for k in after }
    return None if calls and not used[ "calls" ] else used


def window_of( root, last, now, branch=BRANCH, hours=WINDOW_HOURS ):
    """
    Choose the commits a run judges.

    Requires:
        - last is read_last_success's answer; now is a timezone-aware datetime
    Ensures:
        - returns { start, end, commits }: end is the tip of the branch, start the last good commit or, with none, the newest commit older than hours before now
        - with no commit that old, start is the first commit of the branch
        - commits are those after start up to end on the first-parent line, oldest first
    """
    end   = git( root, "rev-parse", branch )
    start = last[ "commit" ] if last is not None else git( root, "rev-list", "-1", f"--before={( now - datetime.timedelta( hours=hours ) ).isoformat()}", branch )
    if not start: start = git( root, "rev-list", "--max-parents=0", branch ).split()[ -1 ]
    listed = git( root, "rev-list", "--reverse", "--first-parent", f"{start}..{end}" )
    return { "start": start, "end": end, "commits": listed.split() if listed else [] }


def changes( root, window ):
    """
    Read what the window added, changed or renamed.

    Requires:
        - window is window_of's answer
    Ensures:
        - returns [ ( old path, new path ) ] for every added, modified or renamed file; old path is None for an added file and equals the new path for a modified one
        - a rename is what git detects (`-M`, the default similarity), so a file renamed and edited maps to the path it had at the window's start
        - a deleted file is not listed
    """
    out = git( root, "diff", "-z", "--name-status", "-M", "--diff-filter=AMR", window[ "start" ], window[ "end" ] ).split( "\0" )
    pairs, i = [], 0
    while i < len( out ) and out[ i ]:
        status = out[ i ][ 0 ]
        if status == "R": pairs.append( ( out[ i + 1 ], out[ i + 2 ] ) ); i += 3
        else: pairs.append( ( None if status == "A" else out[ i + 1 ], out[ i + 1 ] ) ); i += 2
    return pairs


def is_test_code( file, name ):
    """
    Say whether a definition is test code, which the check neither judges nor offers.

    Requires:
        - file is a repository-relative path with forward slashes; name is the definition's dotted name
    Ensures:
        - returns True where symindex.spec.is_test_path is: a directory of the path is named tests (src/tests/, src/cosa/tests/, agents/x/tests/)
        - returns True for a file named conftest.py, *.test.ts or *.test.js
        - for a .dart file only, returns True for *_test.dart and for a file under a directory named test or integration_test
        - returns True for any definition inside a quick_smoke_test (the function and its locals) in any module
        - a file name beginning test_ is not matched on its own, so production files such as test_runner.py are judged
        - returns False for everything else
    """
    if symindex_spec.is_test_path( file ) or file.endswith( ( "/conftest.py", ".test.ts", ".test.js", "_test.dart" ) ) or file == "conftest.py": return True
    if file.endswith( ".dart" ) and { "test", "integration_test" } & set( file.split( "/" )[ :-1 ] ): return True
    return "quick_smoke_test" in name.split( "." )


def without_test_code( defs ):
    """Ensures: returns ( the definitions that are not test code; the number left out )."""
    kept = [ d for d in defs if not is_test_code( d[ "file" ], d[ "name" ] ) ]
    return kept, len( defs ) - len( kept )


def changed_files( root, window, config=None ):
    """
    List the files of the repo's judged languages that the window added, changed or renamed.

    Requires:
        - config has a ConfigurationManager `get` method, or is None to build the process's own

    Ensures:
        - returns the sorted new paths; blank `duplicate check languages` keeps Python and script
        - with `index source dirs`, `index exclude` or `index exclude files` set, keeps only the files the symbol index holds; blank keys keep all
    """
    config, name = symindex_spec.repo_keys( root, config )
    judged       = chs.duplicate_check_languages( config, name )
    suffixes     = tuple( suffix for suffix, lang in symindex_spec.SUFFIX_LANG.items() if lang in judged )
    files        = sorted( new for old, new in changes( root, window ) if new.endswith( suffixes ) )
    if not ( chs.relative_paths( config, name, chs.SOURCE_DIRS_KIND ) or chs.index_exclude( config, name ) or chs.index_exclude_files( config, name ) ): return files
    return [ f for f in files if reuse_outcome.is_indexed( f, root, config, name ) ]


def old_paths( root, window ):
    """
    Map each renamed file to the path it had at the window's start.

    Ensures:
        - returns { new path: old path }
        - a file that kept its path is not in it
    """
    return { new: old for old, new in changes( root, window ) if old is not None and old != new }


def definitions_held_at_start( root, window, files, start_sha, path, key ):
    """
    List the definitions of the changed files that an earlier commit already held.

    Requires:
        - files are the window's changed files at its end; path is a free place for a detached worktree at start_sha
        - key( file, definition ) gives the part of a definition the caller compares: the file is the one it has now

    Ensures:
        - returns the set of key( file, definition ) over the definitions found at start_sha
        - a renamed file is read under the path it had at start_sha, and a file absent there lists nothing
        - the worktree is removed whether the read ends or fails
    """
    was  = old_paths( root, window )
    back = { was.get( f, f ): f for f in files }
    old  = source_at.ensure_worktree( root, start_sha, path )
    try: return { key( back[ d[ "file" ] ], d ) for d in extract.extract_tree( old, [ pathlib.Path( old ) / o for o in back if ( pathlib.Path( old ) / o ).exists() ], "new", sx_paths.data_dir( root ) )[ "definitions" ] }
    finally: release( root, old )


def new_definitions( tree, root, window, config=None ):
    """
    List the definitions the window added or changed, oldest commit first.

    Requires:
        - tree is a worktree at the window's end commit
    Ensures:
        - returns { defs, commit_of, test_dropped }: new-origin definitions of the changed files, in the order of the first-parent commit that last touched their file, then file and line
        - commit_of maps a definition id to that commit
        - a definition whose file, name and text the window's start already held is left out, so only a function that changed or is new is judged
        - a renamed file is compared with the path it had at the start, so a rename alone leaves its functions out
        - test code (is_test_code) is left out, and test_dropped counts the definitions it removed

    Raises:
        - DuplicateCheckError EXTRACT_INCOMPLETE naming a changed Dart file that did not parse or whose account does not close
    """
    files  = changed_files( root, window, config )
    report = extract.extract_tree( tree, [ pathlib.Path( tree ) / f for f in files ], "new", sx_paths.data_dir( root ) ) if files else None
    if report: extract.completeness( { **report, "skipped_script": [], "script_accounts": [] } )          # Dart only: script keeps its lenient daily reading
    found  = report[ "definitions" ] if report else []
    held  = definitions_held_at_start( root, window, files, window[ "start" ], pathlib.Path( tree ).parent / f"{pathlib.Path( tree ).name}-start", lambda f, d: ( f, d[ "name" ], d[ "text" ] ) ) if files else set()
    rank  = { c: i for i, c in enumerate( window[ "commits" ] ) }
    touch = { f: git( root, "log", "-1", "--first-parent", "--format=%H", f"{window[ 'start' ]}..{window[ 'end' ]}", "--", f ) for f in files }
    fresh, dropped = without_test_code( [ d for d in found if ( d[ "file" ], d[ "name" ], d[ "text" ] ) not in held ] )
    fresh.sort( key=lambda d: ( rank.get( touch[ d[ "file" ] ], len( rank ) ), d[ "file" ], d[ "line" ] ) )
    return { "defs": fresh, "commit_of": { d[ "id" ]: touch[ d[ "file" ] ] for d in fresh }, "test_dropped": dropped }


def release( root, tree ):
    """Ensures: the detached worktree is unlocked and removed, and nothing is raised."""
    source_at.unlock( root, tree )
    subprocess.run( [ "git", "-C", str( root ), "worktree", "remove", "--force", str( tree ) ], capture_output=True, text=True )


def pool_without_earlier_versions( tree, fresh, dropped=None, config=None ):
    """
    Build the server pool of a tree without the earlier versions of the new definitions.

    Ensures:
        - returns the tree's server and client definitions, less every one whose file and name a new definition shares
        - so no new definition can be paired with its own earlier version
        - test code (is_test_code) is left out, so a definition is never paired with a test fake; when dropped is a list, the number left out is appended to it
    """
    parts = label_prep.tree_definitions( tree, config )
    taken = { ( d[ "file" ], d[ "name" ] ) for d in fresh }
    kept, left = without_test_code( [ *parts[ "server_defs" ], *parts[ "client_defs" ] ] )
    if dropped is not None: dropped.append( left )
    return [ d for d in kept if ( d[ "file" ], d[ "name" ] ) not in taken ]


def progress( defs, commit_of, unjudged, window ):
    """
    Say how far the window was judged.

    Requires:
        - defs are in commit order; unjudged is judge_run's list
    Ensures:
        - returns { advanced_to, carried }: advanced_to is the last commit before the first one that has a carried definition, the window's start when that is the first commit or a commit the window does not list
        - a definition left unjudged by the cap or a failed call is carried; an unreadable reply was ledgered and is not carried
        - with nothing carried, advanced_to is the window's end
    """
    carried = sorted( u[ "id" ] for u in unjudged if u[ "code" ] in CARRIED_CODES )
    if not carried: return { "advanced_to": window[ "end" ], "carried": [] }
    rank    = { c: i for i, c in enumerate( window[ "commits" ] ) }
    first   = min( rank.get( commit_of[ i ], -1 ) for i in carried )
    return { "advanced_to": window[ "start" ] if first <= 0 else window[ "commits" ][ first - 1 ], "carried": carried }


def baseline_window( root, branch=BRANCH ):
    """
    Choose the whole tree as a run's window.

    Requires:
        - branch names a branch of the checkout at root
    Ensures:
        - returns { start, end, commits }: end is the tip of the branch, start its first commit, commits an empty list
    """
    return { "start": git( root, "rev-list", "--max-parents=0", branch ).split()[ -1 ], "end": git( root, "rev-parse", branch ), "commits": [] }


def baseline_definitions( tree, window, config=None ):
    """
    List every definition of the files the pool is built from.

    Requires:
        - tree is a worktree at the window's end commit
    Ensures:
        - returns { defs, commit_of } like new_definitions: new-origin definitions in file and line order, each mapped to the window's end commit
        - the files are those label_prep.tree_definitions reads for the pool, so a file the pool cannot read is not asked for
        - test code (is_test_code) is left out, and test_dropped counts the definitions it removed
    """
    parts = label_prep.tree_definitions( tree, config )
    files = sorted( { d[ "file" ] for d in [ *parts[ "server_defs" ], *parts[ "client_defs" ] ] } )
    found, dropped = without_test_code( extract.extract_tree( tree, [ pathlib.Path( tree ) / f for f in files ], "new", sx_paths.data_dir( tree ) )[ "definitions" ] if files else [] )
    found.sort( key=lambda d: ( d[ "file" ], d[ "line" ] ) )
    return { "defs": found, "commit_of": { d[ "id" ]: window[ "end" ] for d in found }, "test_dropped": dropped }


def read_baseline( folder ):
    """Ensures: returns the parsed baseline.json of the folder, or None when there is none."""
    path = pathlib.Path( folder ) / BASELINE
    return json.loads( path.read_text( encoding="utf-8" ) ) if path.exists() else None


def rising_guard( folder, doc, now, runs, notifier, repo=chs.DEFAULT_REPO ):
    """
    Tell Rick when the count left to judge has risen on several daily runs in a row.

    Requires:
        - doc is the finished result document of a daily run; notifier takes ( spoken, abstract ) and returns whether it was sent, or is None
        - repo is the repo the run judged, named in the alert and in its status page link
    Ensures:
        - returns None unless this run's left-to-judge count, with the history's, rose on each of the last runs measured daily runs
        - otherwise returns { runs, series, notified }; a notifier that is missing or raises gives notified False
        - alerts on the first run that crosses the line only: while the count keeps rising, the later runs return repeat True and notified False, until a fall resets it
    """
    past   = history.read_lines( folder )
    probe  = history.line_of( { **doc, "started_at": now.isoformat() }, "" )
    rising = history.rising_run( [ *past, probe ], runs )
    if rising is None: return None
    if history.rising_run( past, runs ) is not None: return { **rising, "notified": False, "repeat": True }
    shown  = ", ".join( str( n ) for n in rising[ "series" ] )
    sent   = False
    if notifier is not None:
        try: sent = notifier( f"The daily duplicate check on {repo} is falling behind: its count left to judge rose on {runs} runs in a row, to {rising[ 'series' ][ -1 ]}.",
                              f"Definitions left to judge, oldest run first: {shown}. Raise the ceiling or add a slot; the history is `python -m lupin_mcp.duplicate_check_history`.\n\n[Open the status page](/app/duplicate-check?repo={repo})" )
        except Exception: sent = False       # a broken notifier must not stop the run from advancing
    return { **rising, "notified": sent }


def write_json( path, doc ):
    """Ensures: writes the document to the path, making the folder, and returns the path."""
    path = pathlib.Path( path )
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( json.dumps( doc, indent=2, sort_keys=True ), encoding="utf-8" )
    return path


def append_manifest( folder, judged, cfg, run_file, now, reused=None ):
    """
    Append one line per judged definition to the interim judge manifest.

    Requires:
        - folder is the daily check's data folder; judged are the definition records the run ruled on
        - cfg is the verified frozen configuration; run_file names the run's result file; now is a timezone-aware datetime
        - reused is None, or judge_run's { definition id: model ids } of the definitions ruled from saved rulings

    Ensures:
        - appends through history.append_line to <folder>/interim-judge-manifest.jsonl, making the folder, one line of { id, file, run_file, model_id, config_sha, time } for each judged definition, in order; a definition ruled from saved rulings has model_id of the model that ruled and reused_from_model, the same ids joined by "+"
        - writes nothing, and does not create the file, when judged is empty
    """
    reused = reused or {}
    for d in judged:
        line = { "id": d[ "id" ], "file": d[ "file" ], "run_file": run_file, "model_id": cfg[ "model_id" ], "config_sha": cfg[ "config_sha" ], "time": now.isoformat() }
        if d[ "id" ] in reused: line.update( model_id="+".join( reused[ d[ "id" ] ] ), reused_from_model="+".join( reused[ d[ "id" ] ] ) )
        history.append_line( folder, line, name=MANIFEST )


def record( folder, stem, doc, now ):
    """
    Write a run's result file and append its line to the run history.

    Requires:
        - doc is the result document; stem is the file name without its extension; now is the run's start time
    Ensures:
        - the document gains schema_version and started_at, and None for each measure the run did not reach, so a failed run has the keys of a successful one
        - writes <folder>/<stem>.json, appends one line to runs.jsonl
        - returns the document
    """
    doc.update( schema_version=history.SCHEMA_VERSION, started_at=now.isoformat() )
    for key in UNREACHED: doc.setdefault( key, None )
    write_json( folder / f"{stem}.json", doc )
    history.append_line( folder, history.line_of( doc, f"{stem}.json" ) )
    return doc


def finding_judges( finding, verdicts, run_model ):
    """
    Name the models whose rulings made a finding, from its verdict rows.

    Requires:
        - finding is findings_of's { id, others, ... }; verdicts are judge_run's rows; run_model is the model this run judges with

    Ensures:
        - returns { judge_model }: the sorted model ids of the rows that flag a pair inside the finding's cluster, joined by "+"; run_model when no such row names one
        - adds reused_from_model, the sorted model ids of the flagging rows that were reused, joined by "+", when any was, so a ruling read from saved Fable rulings is never filed as the run's model
    """
    members = { finding[ "id" ], *( o[ "id" ] for o in finding[ "others" ] ) }
    rows    = [ v for v in verdicts if v[ "id" ] in members and v[ "candidate" ] in members and v[ "verdict" ] in judge.FLAG_VERDICTS ]
    judges  = sorted( { v[ "model" ] for v in rows } ) or [ run_model ]
    reused  = sorted( { v[ "reused_from_model" ] for v in rows if "reused_from_model" in v } )
    return { "judge_model": "+".join( judges ), **( { "reused_from_model": "+".join( reused ) } if reused else {} ) }


def pair_counts( verdicts ):
    """
    Count a run's own pair verdicts for each model, for the drift report.

    Requires:
        - verdicts are judge_run's rows, each with model and verdict

    Ensures:
        - returns { model id: { rows, flagged } }, where rows is the pair verdicts that model ruled and flagged those with a verdict in judge.FLAG_VERDICTS
        - a row with reused_from_model is left out, so a saved ruling of another model is never counted as this run's
        - returns {} when no row remains
    """
    counts = {}
    for v in verdicts:
        if "reused_from_model" in v: continue
        row = counts.setdefault( v[ "model" ], { "rows": 0, "flagged": 0 } )
        row[ "rows" ]   += 1
        row[ "flagged" ] += 1 if v[ "verdict" ] in judge.FLAG_VERDICTS else 0
    return counts


def findings_of( groups, fresh, pool, window, parts, commit_of=None, settled=() ):
    """
    Turn the duplicate clusters into one finding per cluster that holds a new definition.

    Requires:
        - groups are the clusters of more than one definition; fresh and pool are the definitions of the run
        - parts may hold session_of, a function from a definition to the writing seat's session id or None
        - commit_of, when given, maps a definition id to the commit that added it
        - settled is the set of correlation keys that already have a verdict line, settled_keys' answer
    Ensures:
        - returns { id, name, file, line, text, session_id, commit, others, window } for each cluster that holds a new definition, in the order of the groups
        - a cluster is left out when the correlation key of any of its new definitions is settled, so a verdict on either side of a pair settles the pair
        - the finding is the cluster's new definition with the lowest id, whichever side the judge ruled from, so a pair of new definitions that repeat each other is one finding
        - others is the rest of the cluster, the other new definitions included
        - without session_of the session is None, so the finding is unresolved to a seat
        - the correlation keys carry parts' key_prefix, the job row's, or Lupin's when parts has none
    """
    prefix = parts[ "key_prefix" ] if "key_prefix" in parts else filing.KEY_PREFIX
    by_id  = { d[ "id" ]: d for d in [ *fresh, *pool ] }
    new    = { d[ "id" ] for d in fresh }
    keyed  = { i: filing.correlation_key( i, by_id[ i ][ "text" ], prefix ) for i in new }
    return [ { "id": i, "name": by_id[ i ][ "name" ], "file": by_id[ i ][ "file" ], "line": by_id[ i ][ "line" ], "text": by_id[ i ][ "text" ],
               "session_id": parts[ "session_of" ]( by_id[ i ] ) if "session_of" in parts else None, "commit": commit_of[ i ] if commit_of is not None else None, "window": window,
               "others": [ { "id": o, "name": by_id[ o ][ "name" ], "file": by_id[ o ][ "file" ] } for o in g if o != i ] }
             for g in groups for i in [ min( [ m for m in g if m in new ], default=None ) ] if i is not None and not any( keyed[ m ] in settled for m in g if m in new ) ]


def failed_prerequisite( client, cli_path, verify, version_fn ):
    """
    Check the three prerequisites in order.

    Ensures:
        - returns None when all hold, else { prerequisite, detail } for the first that does not, with error_type when it failed on an exception: the embedding endpoint answers or its model server is switched off, the binary reports a version, the frozen configuration matches the live one; a judge model with no frozen file fails the third
    """
    try: client.info()
    except msp.ServerOff: pass                                             # off is normal here: the run switches it on only if it has a text to embed
    except Exception as e: return { "prerequisite": PREREQ_EMBEDDINGS, "detail": f"{type( e ).__name__}: {e}", "error_type": type( e ).__name__ }
    version = version_fn( cli_path )
    if cli_path is None or version in ( None, UNREADABLE ): return { "prerequisite": PREREQ_BINARY, "detail": f"the binary {cli_path!r} reports no version" }
    try: verify()
    except err.DuplicateCheckError as e: return { "prerequisite": PREREQ_FROZEN, "detail": f"{e.code}: {e.detail}", "error_type": e.code }
    except FileNotFoundError as e: return { "prerequisite": PREREQ_FROZEN, "detail": f"no frozen file for the selected judge model: {e.filename}", "error_type": type( e ).__name__ }
    return None


def other_branches( root, branch ):
    """
    List the local branches the guard compares the pinned one with.

    Ensures:
        - returns [ ( name, tip commit time as epoch seconds ) ] for every ref under refs/heads except main and the pinned branch, newest first, ties by name
    """
    listed = git( root, "for-each-ref", "--format=%(refname:short) %(committerdate:unix)", "refs/heads" )
    rows   = [ line.split() for line in listed.splitlines() ]
    return sorted( ( ( name, int( at ) ) for name, at in rows if name not in ( BRANCH, branch ) ), key=lambda row: ( -row[ 1 ], row[ 0 ] ) )


def branch_guard( root, branch, now, days=STALE_DAYS ):
    """
    Refuse a pinned branch that work has left, so a branch change never fails silently.

    Requires:
        - now is a timezone-aware datetime
    Ensures:
        - returns None when the pinned branch resolves and is either younger than days or has no newer local branch beside it
        - returns { refusal: stale_branch, branch, idle_days, newest, newest_at } when its tip is days old or older and another local branch has a newer commit
        - returns { refusal: missing_branch, branch, newest, newest_at } when the pinned name resolves to no commit; newest is the newest other local branch, or None when there is none
        - main is never the newest branch named
    """
    try: tip = int( git( root, "log", "-1", "--format=%ct", f"{branch}^{{commit}}" ) )
    except RuntimeError: tip = None
    newer = [ row for row in other_branches( root, branch ) if tip is None or row[ 1 ] > tip ]
    where = { "newest": newer[ 0 ][ 0 ], "newest_at": datetime.datetime.fromtimestamp( newer[ 0 ][ 1 ], datetime.timezone.utc ).isoformat() } if newer else { "newest": None, "newest_at": None }
    if tip is None: return { "refusal": MISSING_BRANCH, "branch": branch, **where }
    idle = now.timestamp() - tip
    if newer and idle >= days * 86400: return { "refusal": STALE_BRANCH, "branch": branch, "idle_days": round( idle / 86400, 1 ), **where }
    return None


def continuity_guard( root, branch, previous, commit ):
    """
    Refuse a run that would carry another branch's progress onto this one.

    Requires:
        - previous is the branch the last run recorded, or None for a record written before branches were kept; commit is the last judged commit, or None
    Ensures:
        - returns None when there is no record, or the branch is the recorded one and the commit is an ancestor of its tip
        - returns { refusal: branch_changed, branch, previous, newest: None } when the recorded branch differs from this one
        - returns { refusal: commit_not_on_branch, branch, previous, newest: None } when the commit is not an ancestor of the branch tip
    """
    if previous is not None and previous != branch: return { "refusal": BRANCH_CHANGED, "branch": branch, "previous": previous, "newest": None }
    if commit is None: return None
    try: git( root, "merge-base", "--is-ancestor", commit, branch )
    except RuntimeError: return { "refusal": COMMIT_NOT_ON_BRANCH, "branch": branch, "previous": previous, "newest": None }
    return None


def carry_refusal( reason, **detail ):
    """Ensures: returns { carried: False, refusal: reason } with the detail keys beside it."""
    return { "carried": False, "refusal": reason, **detail }


def carry_progress( root, folder, branch, commit, now, allow_tree_change=False ):
    """
    Move the recorded progress to another branch and commit, as after a squash merge.

    Requires:
        - branch names a branch of the checkout at root, and commit a commit on it
        - now is a timezone-aware datetime
        - the caller holds the run lock, so no run is writing the two files

    Ensures:
        - returns { carried: False, refusal } and writes nothing when there is no last-success.json and no baseline.json (no_record)
        - the same when the target commit is not an ancestor of the branch tip (target_not_on_branch), or the commit last judged, or the baseline's end commit when there is no last judgment, is not in this checkout (unknown_recorded_commit): no flag overrides these three
        - the same when that recorded commit's tree differs from the target commit's tree (tree_differs), unless allow_tree_change; a squash merge leaves the tree as it was, so equal trees mean nothing has gone unjudged
        - the same when both files exist and the baseline's end commit is not an ancestor of, or equal to, the commit last judged (baseline_off_lineage), unless allow_tree_change; the baseline's coverage then does not lie under the daily frontier
        - that check is skipped when the baseline holds carried_from and the same branch as last-success.json: an earlier carry moved both, and the end stays on the old lineage
        - otherwise last-success.json holds { commit: the target's full sha, at, branch, carried_from }, baseline.json keeps its status, end and left_to_judge and takes the new branch and carried_from, and the result is { carried: True, branch, commit, carried_from, overridden }
        - carried_from is { branch, commit } of the record that was moved, so the move can be read afterwards
        - a refusal changes neither file
    """
    last, held = read_last_success( folder ), read_baseline( folder )
    if last is None and held is None: return carry_refusal( CARRY_NO_RECORD )
    try: target = git( root, "rev-parse", f"{commit}^{{commit}}" )
    except RuntimeError: return carry_refusal( CARRY_TARGET, commit=commit, branch=branch )
    try: git( root, "merge-base", "--is-ancestor", target, branch )
    except RuntimeError: return carry_refusal( CARRY_TARGET, commit=target, branch=branch )
    frontier = last[ "commit" ] if last is not None else held[ "end" ]
    try: seen = git( root, "rev-parse", f"{frontier}^{{tree}}" )
    except RuntimeError: return carry_refusal( CARRY_UNKNOWN, commit=frontier )
    wanted     = git( root, "rev-parse", f"{target}^{{tree}}" )
    overridden = []
    if seen != wanted:
        if not allow_tree_change: return carry_refusal( CARRY_TREE, recorded=frontier, target=target )
        overridden.append( CARRY_TREE )
    moved = held is not None and last is not None and "carried_from" in held and held[ "branch" ] == last.get( "branch" )     # an earlier carry moved both files, and end stays on the old lineage
    if last is not None and held is not None and not moved:
        try: git( root, "merge-base", "--is-ancestor", held[ "end" ], last[ "commit" ] )
        except RuntimeError:
            if not allow_tree_change: return carry_refusal( CARRY_LINEAGE, baseline_end=held[ "end" ], judged=last[ "commit" ] )
            overridden.append( CARRY_LINEAGE )
    origin = { "branch": ( last or held ).get( "branch" ), "commit": frontier }
    if last is not None: write_json( pathlib.Path( folder ) / LAST_SUCCESS, { "commit": target, "at": now.isoformat(), "branch": branch, "carried_from": origin } )
    if held is not None: write_json( pathlib.Path( folder ) / BASELINE, { **held, "branch": branch, "carried_from": origin } )
    return { "carried": True, "branch": branch, "commit": target, "carried_from": origin, "overridden": overridden }


def carry_mode( root, parts, branch, commit, now, allow_tree_change, out ):
    """
    Run the carry command: take the run lock, move the progress, print the answer.

    Requires:
        - parts is the run's parts, holding data_dir

    Ensures:
        - prints the answer as JSON, and returns 0 when the progress moved, else REFUSED_EXIT
        - answers { carried: False, refusal: run_in_flight } and writes nothing when another run holds the run lock
    """
    folder = pathlib.Path( parts[ "data_dir" ] ).joinpath( *FOLDER )
    with run_lock( parts[ "data_dir" ] ) as held:
        doc = carry_progress( root, folder, branch, commit, now, allow_tree_change ) if held else carry_refusal( CARRY_RUNNING )
    out( json.dumps( doc, indent=2, sort_keys=True ) )
    return 0 if doc[ "carried" ] else REFUSED_EXIT


def limit_flag( cap, ceiling ):
    """Ensures: returns --ceiling and its number when a ceiling is given, else --cap and the cap."""
    return f"--ceiling {ceiling}" if ceiling is not None else f"--cap {cap}"


def ceiling_note( config=None, repo=chs.DEFAULT_REPO ):
    """
    Say where the duplicate check's judge-call ceiling comes from.

    Requires:
        - config is None, or an object with the ConfigurationManager get method
        - repo is the target repo's name, the one whose ceiling a run reads

    Ensures:
        - returns one sentence naming the INI key; the registry holds no ceiling
        - with a config, the sentence also says the key's current value, or that it is blank or invalid and a run with no --ceiling refuses
        - without a config, no value is printed, so the text can never go stale
    """
    head = f"The judge-call ceiling is not in the registry: it is the INI key `{chs.repo_key( repo, chs.CEILING_KIND )}` in src/conf/lupin-app.ini"
    if config is None: return head + "."
    try: value = chs.duplicate_check_ceiling( config, repo )
    except chs.CodeHealthSettingError: return head + ", which is blank or invalid now, so a run with no --ceiling refuses until it is set."
    return head + f" and is {value} now."


def reinstall_command( root, python, cap, cli_path, branch, ceiling=None, with_baseline=False, config=None, repo=chs.DEFAULT_REPO, job=status_mod.JOB ):
    """
    Say how to move the check to another branch.

    Ensures:
        - returns the registry edit, the generator command and the ceiling note; the limit, binary and baseline arguments are kept so callers need no change, because the registry now holds them
        - the cron lines read the job's registry entry when they run, so the branch edit needs no reinstall; the generator command is for a changed schedule
        - the ceiling is named as the INI key of repo, never printed as a literal flag (see ceiling_note)
        - job is the name of the registry entry to edit, Lupin's by default
    """
    return ( f"In {root}/src/conf/job-registry.json, set \"--branch\" to {shlex.quote( branch )} in the {job} entry's run.argv; the cron lines read it at run time.\n"
             f"If the schedule changed too, run: {lt.install_command( root )}\n"
             f"{ceiling_note( config, repo )}" )


def refusal_message( refusal, command, repo=chs.DEFAULT_REPO, job=status_mod.JOB, root=None ):
    """
    Say what a refusal means and what to run.

    Ensures:
        - returns ( spoken, abstract ): spoken is short, names the repo and holds no path; abstract names the branch and carries the registry edit, or says no other branch exists
        - job is the registry entry the abstract says to edit; root is the judged checkout, added to the carry command for a repo other than Lupin
    """
    name  = refusal[ "branch" ]
    where = "" if repo == chs.DEFAULT_REPO else f" --root {shlex.quote( str( root ) )}"
    link  = f"[Open the status page](/app/duplicate-check?repo={repo})"
    if refusal[ "refusal" ] in CONTINUITY:
        what = f"it last judged `{refusal['previous']}` and now chooses `{name}`" if refusal[ "refusal" ] == BRANCH_CHANGED else f"its last judged commit is not on `{name}`"
        return ( f"The duplicate check on {repo} refused to run: {what.replace('`', '')}.",
                 f"Progress is recorded per branch, and {what}.\n\nTo keep going on the old branch, set `--branch {refusal['previous']}` on the {job} entry in src/conf/job-registry.json. To carry the recorded progress to `{name}` when the content is unchanged, as after a squash merge, run `python -m lupin_mcp.duplicate_check_daily --carry-progress --branch {name} --to-commit <commit>{where}`; it refuses unless that commit's tree equals the last judged commit's tree. To start `{name}` fresh instead, delete last-success.json and baseline.json in the check's folder.\n\n{link}" )
    if refusal[ "refusal" ] == STALE_BRANCH: spoken, why = f"The daily duplicate check on {repo} refused to run: its branch {name} has been idle {refusal[ 'idle_days' ]} days.", f"Pinned branch `{name}` has not moved in {refusal[ 'idle_days' ]} days and `{refusal[ 'newest' ]}` has a newer commit ({format_app_time( refusal[ 'newest_at' ] )})."
    else:                                      spoken, why = f"The daily duplicate check on {repo} refused to run: its branch {name} no longer exists.", f"Pinned branch `{name}` does not resolve to a commit."
    fix = f"Move the check to the newest branch:\n\n    {command}" if command is not None else "No other local branch exists, so there is nothing to reinstall for; restore the branch or pin another."
    return spoken, f"{why}\n\n{fix}\n\n{link}"


def baseline_installed( cmd=None ):
    """
    Say whether the crontab holds this job's baseline line.

    Requires:
        - cmd is the crontab command as a list, or None for LUPIN_CRONTAB, the DUPLICATE_CHECK_DAILY_CRONTAB variable or crontab
    Ensures:
        - returns True when a line ending with CRON_TAG runs with --baseline
        - returns False when there is no crontab or the command cannot run
    """
    try: read = subprocess.run( [ *( cmd or lt.crontab_command( os.environ, "DUPLICATE_CHECK_DAILY_CRONTAB" ) ), "-l" ], capture_output=True, text=True )
    except OSError: return False
    return read.returncode == 0 and any( line.rstrip().endswith( CRON_TAG ) and " --baseline" in line for line in read.stdout.splitlines() )


def live_notifier( message, abstract, environ=None, query=None, api_key=None, target_of=None, priority="high", kind="alert", repo=chs.DEFAULT_REPO, job="duplicate-check-daily" ):
    """
    Send Rick one notification, a high-priority alert unless told otherwise.

    Requires:
        - query is a callable ( base, key, path, params ) returning ( status, text ), or None for the live one; api_key and target_of likewise
    Ensures:
        - returns True when the server answered 200
        - the sender names the repo the run judged, Lupin by default, and the job, the duplicate check by default
        - never raises: no key, no recipient or a failed post returns False
    """
    from cosa.utils import hook_link_tick as hlt
    environ = os.environ if environ is None else environ
    try: base, key, target = hlt.notify_route( environ, "LUPIN_API_BASE", lt.DEFAULT_API_BASE, api_key=api_key, target_of=target_of )
    except Exception: return False
    status, _ = hlt.send_notify( base, key, target, message, abstract, f"claude.code@{repo}.deepily.ai#{job}", priority=priority, kind=kind, query=query or hlt.post_query )
    return status == 200


def live_urgent( message, abstract, **kwargs ):
    """Ensures: sends the message as an urgent alert, with live_notifier's answer."""
    return live_notifier( message, abstract, priority="urgent", **kwargs )


def live_noter( message, abstract, **kwargs ):
    """Ensures: sends the message as a low-priority progress note, with live_notifier's answer."""
    return live_notifier( message, abstract, priority="low", kind="progress", **kwargs )


def live_owner_notice( message, abstract, root, repo, priority=None ):
    """
    Send another repo's notice to its triage owner, and a failure to Rick too.

    Requires:
        - root is that repo's checkout; repo is its name; priority is None for the low note, else the priority of Rick's alert
    Ensures:
        - the owner gets one direct message, the spoken line then the abstract, from the duplicate check, as the project repo
        - with a priority, Rick also gets one alert at it, from the repo's sender
        - returns True when everything asked for was delivered; a failed send to one does not stop the other
        - never raises: a repo with no readable owner counts as not delivered
    """
    rick = priority is None or live_notifier( message, abstract, priority=priority, repo=repo )
    try: owner = chs.repo_context( root )[ "triage_owner" ]
    except Exception: return False
    return lt.notify_owner( owner, f"{message}\n{abstract}", os.environ, project=repo, sender=DM_SENDER ) and rick


def settings_of( parts ):
    """Ensures: returns parts' config, else the process's own, its banner on stderr."""
    return app_timezone.process_config_mgr( parts.get( "config" ) )


def history_folders( folder, config ):
    """
    List the run-history folders of every registered repo, this run's own first.

    One model account serves every repo, so the day's budget and the rate-limit back-off are read across all of them.
    Each repo still writes only its own folder.

    Requires:
        - folder is this repo's check folder, <fleet data>/<repo>/<code-health subdir>/duplicate-check-daily
        - config has a ConfigurationManager `get` method

    Ensures:
        - returns [ folder ], then for each other name in `external repos` the folder of the same shape beside it; one that does not exist reads as no history
    """
    folder = pathlib.Path( folder )
    repo   = folder.parent.parent
    others = [ n for n in chs.read_entries( config, "external repos" ) if n != repo.name ]
    return [ folder, *( repo.parent / n / folder.parent.name / folder.name for n in others ) ]


def calls_left( folder, parts, model, now ):
    """
    Say how many judge calls the day's budget and the repo's cap leave for one model.

    Requires:
        - folder is this repo's check folder; model is the judge model id; now is the run's start time
        - parts may hold config, an object with the ConfigurationManager get method; without it the process's own manager is built

    Ensures:
        - the shared budget is the model's `duplicate check daily call budget` minus the calls started today on it in every registered repo's history
        - the repo's cap is its `external repo <name> duplicate check daily cap` minus every call its own history shows started today; a blank key is no cap
        - returns the smaller of the two, at least 1
        - the history counts every call started, failed or not, and a line that names no model counts against every model

    Raises:
        - SpendRefused naming the model, the calls used and the budget when the day's budget is spent, or naming the repo, its calls and the cap key when the cap is spent
        - CodeHealthSettingError naming the key when the budget key is blank or malformed or lists no budget for the model, or the cap key is not a positive whole number
    """
    config = settings_of( parts )
    day    = now.date().isoformat()
    budget = chs.daily_call_budget( config, model )
    used   = sum( history.calls_on( history.read_lines( f ), day, model ) for f in history_folders( folder, config ) )
    if used >= budget: raise SpendRefused( f"the daily call budget for {model} is spent: {used} calls started today of {budget}; the key `{chs.DAILY_BUDGET_KEY}` sets it, and the count restarts at midnight" )
    repo   = pathlib.Path( folder ).parent.parent.name
    cap    = chs.duplicate_check_daily_cap( config, repo )
    if cap is None: return budget - used
    own    = sum( line[ "judge_calls" ] or 0 for line in history.read_lines( folder ) if line[ "started_at" ][ :10 ] == day )
    if own >= cap: raise SpendRefused( f"the daily cap for {repo} is spent: {own} calls started today of {cap}; the key `{chs.repo_key( repo, chs.DAILY_CAP_KIND )}` sets it, and the count restarts at midnight" )
    return min( budget - used, cap - own )


def run( root, now, trigger, cap, cli_path, parts, branch=BRANCH, parallel=proof_cli.DEFAULT_PARALLEL, clock=time.monotonic, ceiling=None, baseline=False, rise_limit=RISE_LIMIT ):
    """
    Run the daily check once.

    Requires:
        - root is the main checkout; now is a timezone-aware datetime; trigger is cron, reboot or hand; cap is a whole number of judge calls, at least 0, or None when ceiling is given
        - ceiling, when given, is the most judge calls a run may make; the run's cap is then the number of definitions it has to judge, up to the ceiling
        - baseline judges every definition of the tree instead of the window's new ones; rise_limit is the number of rising daily runs that raises the alarm
        - parts holds client, backend, structural ( a function taking the tree and the frozen configuration and giving judge_all's structural_pairs ), verify, version_fn and data_dir
    Ensures:
        - writes <data_dir>/duplicate-check-daily/<date>-<time>-<trigger>.json: the verdicts' clusters, the window, the judge calls and elapsed_seconds
        - the judge ledger is bound to the binary path, backend and server, not the Claude Code version, so an update keeps every earlier ruling; each new ruling records the version that wrote it
        - before anything else, continuity_guard refuses a branch other than the one last-success.json or baseline.json recorded, or a recorded commit that is not on the branch: that file gets status failed, stage branch_guard and the refusal, and the urgent hook is told
        - a continuity refusal that repeats the previous run's is recorded with repeat true and sends no second alert, until a run ends differently
        - then branch_guard runs: a pinned branch that is stale or gone writes that file with status failed, stage branch_guard, the refusal, the reinstall command and notified (the notifier hook's answer, False without one); nothing else changes and last-success does not move
        - a failed prerequisite writes that file with status failed, the prerequisite named, and changes nothing else
        - a rate limit recorded by any registered repo's history holds this run back, and the result file is written in this repo's folder only
        - the target repo's `duplicate check same language only` key goes to the judging pipeline; a bad word fails the run at stage setup naming the key
        - after the frozen configuration is verified and before any pool, embedding or worktree work, calls_left checks the judge model's daily call budget and the repo's daily cap: a spent budget writes that file with status skipped, a note, judge_calls 0 and judge_model, and nothing else changes; a missing or malformed budget fails the run at stage setup naming the key; otherwise the run's cap is lowered to the calls left
        - once judging has begun, the file holds judge_errors, Counting's errors; when every new call failed without a rate limit, the error line ends with them
        - an exception while building the pool, embedding or judging writes that file with status failed, stage judging and the error, and last-success does not move
        - an exception while reading the frozen configuration, choosing the window or making the worktree writes that file with status failed, stage setup and the error, removes a worktree it began, and moves nothing
        - the result holds backlog_total, the new definitions the run was given, and left_to_judge, the ids of those it did not reach (a result file before schema 3 called them owed and carried)
        - the result holds test_code_dropped { backlog, pool }: how many test-code definitions (is_test_code) were left out of the backlog and of the comparison pool
        - every definition the run judged gets one line in interim-judge-manifest.jsonl, and each finding carries the model or models that ruled it as judge_model, and reused_from_model when a saved ruling made it
        - last-success.json advances to the last commit fully judged; definitions the cap left are left to judge on the next run
        - a baseline run leaves last-success alone and writes baseline.json: status complete when nothing is left to judge, else in_progress; once complete, a baseline run judges nothing
        - a daily run whose left-to-judge count, with the history's, rose on the last rise_limit measured daily runs records that as rising and alerts through the notifier
        - a filer that raises is caught: the result holds filing { error } and the run ends as if it had filed nothing
        - the same holds for an auditor, whose answer is kept as audit
        - the detached worktrees are removed whether the run ends or fails
        - returns the result document
    Raises:
        - ValueError for a trigger that is not cron, reboot or hand
    """
    if trigger not in TRIGGERS: raise ValueError( f"trigger must be one of {TRIGGERS}, got {trigger!r}" )
    started = clock()
    repo    = parts[ "repo" ] if "repo" in parts else chs.DEFAULT_REPO
    prefix  = parts[ "key_prefix" ] if "key_prefix" in parts else filing.KEY_PREFIX
    folder  = pathlib.Path( parts[ "data_dir" ] ).joinpath( *FOLDER )
    stem    = f"{now.date().isoformat()}-{now.strftime( '%H%M%S' )}-{trigger}"
    base    = { "date": now.date().isoformat(), "trigger": trigger, "cap": cap, "ceiling": ceiling, "mode": history.MODE_BASELINE if baseline else history.MODE_DAILY, "branch": branch }
    last    = read_last_success( folder )
    marked  = read_baseline( folder ) if baseline else None
    refused = branch_guard( root, branch, now ) or ( continuity_guard( root, branch, marked.get( "branch" ), None ) if marked else continuity_guard( root, branch, last.get( "branch" ), last[ "commit" ] ) if last and not baseline else None )
    if refused is not None:
        again   = baseline or ( "cron_has_baseline" in parts and parts[ "cron_has_baseline" ]() )       # the reinstall replaces every tagged line, so it must name the baseline line
        job     = parts[ "job" ] if "job" in parts else status_mod.JOB
        command = reinstall_command( root, sys.executable, cap, cli_path, refused[ "newest" ], ceiling, again, repo=fleet_data_root( root ).name, job=job ) if refused[ "newest" ] is not None else None
        sent    = False
        hook    = "urgent" if refused[ "refusal" ] in CONTINUITY else "notifier"
        before  = ( history.read_lines( folder ) or [ { "failure": None } ] )[ -1 ][ "failure" ]
        repeated = refused[ "refusal" ] in CONTINUITY and before == f"{STAGE_GUARD}: {refused[ 'refusal' ]}"       # the same refusal as the last slot's: Rick was told then
        if hook in parts and not repeated:
            try: sent = parts[ hook ]( *refusal_message( refused, command, repo, job, root ) )
            except Exception: sent = False       # a broken notifier must not hide the refusal: the file and the exit code still say it
        doc = { **base, "status": "failed", "stage": STAGE_GUARD, **refused, "reinstall": command, "notified": sent, "repeat": repeated, "judge_calls": 0, "elapsed_seconds": round( clock() - started, 3 ) }
        return record( folder, stem, doc, now )
    if baseline and ( read_baseline( folder ) or { } ).get( "status" ) == BASELINE_DONE:
        return record( folder, stem, { **base, "status": "ok", "note": "baseline complete", "judged": 0, "judge_calls": 0, "left_to_judge": [], "elapsed_seconds": round( clock() - started, 3 ) }, now )
    held     = [ backoff_until( f, now ) for f in history_folders( folder, settings_of( parts ) ) ]       # one account: a limit any repo hit holds every repo
    until    = max( ( h for h in held if h is not None ), key=datetime.datetime.fromisoformat, default=None )
    if until is not None:
        return record( folder, stem, { **base, "status": SKIPPED, "note": f"backing off after a rate limit until {format_app_time( until )}", "judge_calls": 0, "elapsed_seconds": round( clock() - started, 3 ) }, now )
    miss    = failed_prerequisite( parts[ "client" ], cli_path, parts[ "verify" ], parts[ "version_fn" ] )
    if miss is not None:
        doc = { **base, "status": "failed", **miss, "judge_calls": 0, "elapsed_seconds": round( clock() - started, 3 ) }
        return record( folder, stem, doc, now )
    doc, target = base, None
    try:
        cfg    = parts[ "verify" ]()
        budget_left = calls_left( folder, parts, cfg[ "model_id" ], now )
        same_only   = chs.duplicate_check_same_language_only( settings_of( parts ), fleet_data_root( root ).name )
        window = baseline_window( root, branch ) if baseline else window_of( root, last, now, branch )
        doc    = { **base, "judge_model": cfg[ "model_id" ], "window": { "start": window[ "start" ], "end": window[ "end" ], "commits": len( window[ "commits" ] ) } }
        target = pathlib.Path( root ) / source_at.WORKTREES / f"{WORKTREE_PREFIX}{window[ 'end' ][ :9 ]}"
        tree   = source_at.ensure_worktree( root, window[ "end" ], target )
    except SpendRefused as spent:          # the model's day is spent: skip the slot the way a rate limit does, with nothing made and nothing moved
        doc = { **base, "judge_model": cfg[ "model_id" ], "status": SKIPPED, "note": str( spent ), "judge_calls": 0, "elapsed_seconds": round( clock() - started, 3 ) }
        return record( folder, stem, doc, now )
    except Exception as exc:               # the frozen configuration, the window or the worktree failed: leave a record and change nothing else
        if target is not None: release( root, target )
        doc = { **doc, "status": "failed", "stage": STAGE_SETUP, "error": f"{type( exc ).__name__}: {exc}", "error_type": type( exc ).__name__, "judge_calls": 0, "elapsed_seconds": round( clock() - started, 3 ) }
        return record( folder, stem, doc, now )
    count = Counting( parts[ "backend" ] )
    spend = parts.get( "usage", model_transport.claude_usage_summary )
    used0 = spend()
    try:
        config = settings_of( parts )
        if not baseline: doc[ "changed_files" ] = changed_files( root, window, config )       # an empty list proves a quiet window; the history line carries it
        fresh  = baseline_definitions( tree, window, config ) if baseline else new_definitions( tree, root, window, config )
        doc[ "backlog_total" ] = len( fresh[ "defs" ] )
        left  = []
        pool  = pool_without_earlier_versions( tree, fresh[ "defs" ], left, config )
        doc[ "test_code_dropped" ] = { "backlog": fresh[ "test_dropped" ], "pool": left[ 0 ] }
        if ceiling is not None: cap = min( ceiling, len( fresh[ "defs" ] ) )
        cap = min( cap, budget_left )        # the day's budget bounds the run, not only the start of it
        out   = { "verdicts": [], "unjudged": [], "dropped": { "count": 0, "ids": [] } }
        if fresh[ "defs" ]:
            ledger = proof_cli.daily_ledger( parts[ "data_dir" ], cli_path, parts[ "backend" ], FOLDER )
            wiring = { **proof_cli.base_wiring( folder / VECTORS_DIR, parts[ "structural" ]( tree, cfg ), parallel, parts[ "client" ] ), "backend": count, "ledger": ledger, "redact_tools": True, "same_language_only": same_only }
            out    = pipeline.judge_all( fresh[ "defs" ], [ *fresh[ "defs" ], *pool ], cfg, wiring, 0, max_calls=cap, skip_breaching=True )
    except Exception as exc:               # the pool build, the embeddings or the judge failed: leave a record and change nothing else
        doc.update( status="failed", stage=STAGE_JUDGING, error=f"{type( exc ).__name__}: {exc}", error_type=type( exc ).__name__, judge_calls=count.calls, judge_errors=count.errors, usage=usage_since( used0, spend(), count.calls ), rate_limited=count.limited, elapsed_seconds=round( clock() - started, 3 ) )
        return record( folder, stem, doc, now )
    finally:
        release( root, tree )
    ids    = [ d[ "id" ] for d in [ *fresh[ "defs" ], *pool ] if d[ "id" ] not in set( out[ "dropped" ][ "ids" ] ) ]
    groups = [ g for g in cluster.clusters( ids, cluster.join_pairs( out[ "verdicts" ] ) ) if len( g ) > 1 ]
    moved  = progress( fresh[ "defs" ], fresh[ "commit_of" ], out[ "unjudged" ], window )
    doc.update( usage=usage_since( used0, spend(), count.calls ), rate_limited=count.limited, backoff_until=( now + datetime.timedelta( seconds=BACKOFF_SECONDS ) ).isoformat() if count.limited else None )
    doc.update( judge_failed=count.failed, judge_errors=count.errors, status="carried" if moved[ "carried" ] else "ok", judged=len( fresh[ "defs" ] ) - len( moved[ "carried" ] ), judge_calls=count.calls,
                left_to_judge=moved[ "carried" ], advanced_to=moved[ "advanced_to" ], clusters=groups, pairs=pair_counts( out[ "verdicts" ] ), unreadable=[ u for u in out[ "unjudged" ] if u[ "code" ] not in CARRIED_CODES ],
                elapsed_seconds=round( clock() - started, 3 ) )
    if count.calls and count.failed == count.calls and not count.limited:       # every new call failed without a limit to explain it (a limit already backs off and alerts): a ruling replayed from the ledger is not a judgment of this run, so judged cannot hide it
        doc.update( status="failed", stage=STAGE_JUDGING, error=f"all {count.calls} new judge calls failed; the {doc[ 'judged' ]} judged were replayed from the ledger or earlier: {' | '.join( count.errors )}" )
    unjudged_ids = { u[ "id" ] for u in out[ "unjudged" ] }
    append_manifest( folder, [ d for d in fresh[ "defs" ] if d[ "id" ] not in unjudged_ids ], cfg, f"{stem}.json", now, out.get( "reused" ) )
    try: settled = behaviour.settled_keys( folder )                    # a cluster the triage seat already ruled on, from either side, stays out of the record and the row until its code changes
    except ValueError as e: settled, doc[ "settled_error" ] = set(), str( e )       # a damaged verdicts file must not lose the judged run, so nothing is left out and the record says why
    found = findings_of( groups, fresh[ "defs" ], pool, doc[ "window" ], parts, fresh[ "commit_of" ], settled )
    found = [ { **f, "day": doc[ "date" ], "run_file": f"{stem}.json", **finding_judges( f, out[ "verdicts" ], cfg[ "model_id" ] ) } for f in found ]       # the row names the run's day and the file that lists every finding
    doc[ "findings" ] = [ filing.for_record( f, prefix ) for f in found ]       # kept on every run, filer or not: the weekly page counts them, and duplicate_check_refile files them again after a filing error
    for hook, key in ( ( "filer", "filing" ), ( "auditor", "audit" ) ):
        if hook not in parts: continue
        try: doc[ key ] = parts[ hook ]( found, folder )
        except Exception as e: doc[ key ] = { "error": f"{type( e ).__name__}: {e}" }       # a broken store client or config must not stop last-success, or the next run re-judges and re-spends the cap
    if baseline: write_json( folder / BASELINE, { "status": BASELINE_OPEN if moved[ "carried" ] else BASELINE_DONE, "end": window[ "end" ], "left_to_judge": len( moved[ "carried" ] ), "at": now.isoformat(), "branch": branch } )
    else:
        write_json( folder / LAST_SUCCESS, { "commit": moved[ "advanced_to" ], "at": now.isoformat(), "branch": branch } )
        rising = rising_guard( folder, doc, now, rise_limit, parts.get( "notifier" ), repo )
        if rising is not None: doc[ "rising" ] = rising
    doc[ "cap" ] = cap
    return record( folder, stem, doc, now )


def chunk_for( folder, ceiling, fill=HOUR_FILL ):
    """
    Size one hourly run's judge calls.

    Requires:
        - ceiling is the most calls a run may make, at least 1
    Ensures:
        - returns the number of calls that fill fill of an hour at the seconds a call took on the latest sizeable runs (SECONDS_PER_CALL without such a run), at least 1 and at most ceiling
    """
    per = status_mod.median_seconds_per_call( history.read_lines( folder ) ) or SECONDS_PER_CALL
    return max( 1, min( ceiling, int( HOUR_SECONDS * fill / per ) ) )


def announce( parts, folder, docs, now, zero_before ):
    """
    Tell Rick what the hourly run did.

    Requires:
        - docs are the result documents the run wrote; zero_before is the projected zero date before the run, or None
    Ensures:
        - a failed run gets one urgent alert naming its failure, unless the branch guard already sent its own
        - the run's judge_errors are listed in that alert's abstract and left off the end of its spoken line
        - a run that failed on an exception speaks only the stage or prerequisite and the record's error_type; the whole error goes in the abstract
        - a run that hit the rate limit, or made twenty calls and judged none, gets an urgent alert; a skipped slot's note says it is backing off and until when
        - a projected zero date that moved later by more than a day gets one urgent alert
        - a run that did something, or left a backlog, gets one low-priority note; a quiet run gets none
        - every notice names the folder's repo, and every link opens that repo's status page
        - a missing hook sends nothing and a hook that raises is ignored, so a broken notifier never changes a run's outcome
    """
    snap = status_mod.snapshot( folder, now )
    send = lambda hook, spoken, abstract: parts[ hook ]( spoken, abstract ) if hook in parts else None
    repo = snap[ "repo" ]
    link = f"[Open the status page](/app/duplicate-check?repo={repo})\n\n{snap[ 'backlog' ][ 'total' ]} definitions left; health {snap[ 'health' ]}."
    todo = []
    for doc in docs:
        line = history.line_of( doc, "" )
        if line[ "failure" ] is not None and "refusal" not in doc:
            errors = doc.get( "judge_errors" ) or [ ]
            said   = line[ "failure" ].removesuffix( f": {' | '.join( errors )}" )       # the notify server drops a long spoken message whole, so the causes go in the abstract
            causes = "\n\nJudge call errors:\n" + "\n".join( f"- {e}" for e in errors ) if errors else ""
            if "error_type" in doc:      # an exception's message has no length limit
                said, causes = f"{doc.get( 'stage' ) or doc[ 'prerequisite' ]}: {doc[ 'error_type' ]}", f"\n\nError:\n{doc.get( 'error' ) or doc[ 'detail' ]}{causes}"
            todo.append( ( "urgent", f"The duplicate check {line[ 'mode' ]} run on {repo} failed: {said}.", link + causes ) )
        if line[ "rate_limited" ]: todo.append( ( "urgent", f"The duplicate check {line[ 'mode' ]} run on {repo} hit the rate limit; it is backing off until {datetime.datetime.fromisoformat( line[ 'backoff_until' ] ).strftime( '%H:%M' )}.", link ) )
        elif ( line[ "judge_calls" ] or 0 ) >= ALL_FAILED_CALLS and not line[ "judged" ]: todo.append( ( "urgent", f"The duplicate check {line[ 'mode' ]} run on {repo} made {line[ 'judge_calls' ]} calls and judged none.", link ) )
        note = f"Duplicate check on {repo}: slot skipped: {doc[ 'note' ]}." if line[ "status" ] == SKIPPED else status_mod.note_of( line, snap )
        if note is not None: todo.append( ( "noter", note, link ) )
    if status_mod.slipped( zero_before, snap[ "projected_zero" ] ): todo.append( ( "urgent", f"The duplicate check backlog of {repo} now reaches zero on {str( snap[ 'projected_zero' ] ).replace( '-', '.' )}, after {str( zero_before ).replace( '-', '.' )}.", link ) )
    for hook, spoken, abstract in todo:
        try: send( hook, spoken, abstract )
        except Exception: pass       # a broken notifier must not change what the run recorded


def adaptive_run( root, now, trigger, cli_path, parts, branch, parallel, ceiling, rise_limit=ADAPTIVE_RISE_LIMIT, clock=time.monotonic ):
    """
    Run one hourly slot, the day's new definitions first and then the baseline.

    Requires:
        - ceiling is the most judge calls the slot may make, at least 1; the other arguments are run's
    Ensures:
        - the chunk is chunk_for( ceiling ): what fits in the hour at the measured speed
        - a daily run takes the chunk; when it judges every new definition (status ok) and the baseline is not complete, a baseline run takes what the daily run left, if at least MIN_BASELINE_CALLS
        - with no new definition the daily run exits in seconds without a judge call
        - a daily run that was backed off, failed or left definitions to judge is not followed by a baseline run
        - announce is called once, after both runs
        - a baseline run that raises is recorded as its own failed run (stage baseline, the error, judge_calls None); the daily run's record and last-success stand, announce and the caller's summary still happen, and exit_code reads 1
        - returns the result documents, daily first
    """
    folder = pathlib.Path( parts[ "data_dir" ] ).joinpath( *FOLDER )
    before = status_mod.snapshot( folder, now )[ "projected_zero" ]
    chunk  = chunk_for( folder, ceiling )
    docs   = [ run( root, now, trigger, None, cli_path, parts, branch, parallel, clock, ceiling=chunk, rise_limit=rise_limit ) ]
    left   = chunk - ( docs[ 0 ][ "judge_calls" ] or 0 )
    if docs[ 0 ][ "status" ] == "ok" and left >= MIN_BASELINE_CALLS and ( read_baseline( folder ) or { } ).get( "status" ) != BASELINE_DONE:
        later = now + datetime.timedelta( seconds=max( 1, math.ceil( docs[ 0 ][ "elapsed_seconds" ] ) ) )       # a distinct second, so the two result files have distinct names
        began = clock()
        try: docs.append( run( root, later, trigger, None, cli_path, parts, branch, parallel, clock, ceiling=left, baseline=True ) )
        except Exception as exc:       # a baseline crash must not take the daily part's finished record with it: write its own failed record, then announce and summarise as usual
            doc = { "date": later.date().isoformat(), "trigger": trigger, "cap": None, "ceiling": left, "mode": history.MODE_BASELINE, "branch": branch, "status": "failed", "stage": STAGE_BASELINE,
                    "error": f"{type( exc ).__name__}: {exc}", "error_type": type( exc ).__name__, "judge_calls": None, "elapsed_seconds": round( clock() - began, 3 ) }
            docs.append( record( folder, f"{later.date().isoformat()}-{later.strftime( '%H%M%S' )}-{trigger}", doc, later ) )
    announce( parts, folder, docs, now + datetime.timedelta( seconds=1 ), before )
    return docs


def live_rows_by_mark( settings=None, api_key=None, client=None, max_rows=ROW_SCAN_LIMIT, project=chs.DEFAULT_REPO, prefix=filing.KEY_PREFIX ):
    """
    Count the rows in the store that carry the job's mark.

    Requires:
        - the mark is a project and a correlation_key starting with prefix; the creator is "<persona> (duplicate-check-daily)"
    Ensures:
        - a row of another project is not counted, even when its key starts with prefix
        - returns { found, open }: found counts every row the mark names, held ones included; open those not done, dropped or wont_fix
        - returns None when the store cannot be read in full: any failed read, a board longer than max_rows, or a held
          page that says has_more with no rows is no answer, never a short count
        - the held rows are read through the shared pager, task_store_client.query_all_pages, over client's query_tasks
    """
    try:
        from lupin_cli.claude_code.hooks.lib import task_store_client as client_mod, task_store_settings
        client   = client or client_mod
        settings = settings or task_store_settings.load_task_store_settings()
        token    = client.read_api_key() if api_key is None else api_key
        board, cut = client.fetch_board( settings, token, max_rows )
        ok, _status, page = client_mod.query_all_pages( settings, token, { "status": "not_approved", "project": project }, query=client.query_tasks )
    except Exception: return None
    if cut or not ok or page[ "stalled_at" ] is not None: return None
    held = page[ "tasks" ]
    mine = { r[ "id" ]: r for r in [ *board, *held ] if r[ "project" ] == project and ( r[ "correlation_key" ] or "" ).startswith( prefix ) }
    return { "found": len( mine ), "open": sum( 1 for r in mine.values() if r[ "status" ] not in TERMINAL ) }


def finish( parts, folder, now ):
    """
    Rewrite the job summary after a run.

    Ensures:
        - the rows hook, when parts has one, supplies the store count; a hook that raises gives no count
        - a failed write is printed and changes nothing, so a summary problem never fails the job
    """
    try: rows = parts[ "rows_by_mark" ]() if "rows_by_mark" in parts else None
    except Exception: rows = None
    try: status_mod.write_job_summary( folder, now, rows, own_mark=f"prefix:{parts[ 'key_prefix' ] if 'key_prefix' in parts else filing.KEY_PREFIX}" )
    except Exception as exc: print( f"duplicate-check-daily: the job summary was not written: {type( exc ).__name__}: {exc}", file=sys.stderr )


def exit_code( docs ):
    """Ensures: returns 3 for a refusal, else 1 when any run failed, else 0."""
    return REFUSED_EXIT if any( "refusal" in d for d in docs ) else 1 if any( d[ "status" ] == "failed" for d in docs ) else 0


def cron_lines( root, python, log_path, cap, cli_path, carried=None, branch=BRANCH, ceiling=None, baseline=False, adaptive=False ):
    """
    Build the cron lines of the daily check.

    Requires:
        - root is the main checkout path; python is the interpreter path; cli_path is the Claude Code binary
        - cap is a whole number of judge calls, or None when ceiling is given
        - carried maps environment names to values, copied into every line and shell-quoted
        - branch is the branch the check judges
    Ensures:
        - returns [ daily line, reboot line ], plus a baseline line before the reboot line when baseline is set; each ends with CRON_TAG
        - with adaptive, returns [ hourly line, reboot line ] only: both run with --adaptive, the hourly one at HOURLY_SCHEDULE, and the baseline drains inside the slots, so baseline adds nothing
        - the daily line runs at CRON_SCHEDULE (10:00, every day) with trigger cron, the baseline line at BASELINE_SCHEDULE (11:07) with --baseline, the reboot line BOOT_DELAY seconds after a boot with trigger reboot; no line runs after last call
        - the reboot line is the catch-up: it reads the window from the last successful run, so a day the host was off is covered at the next boot
        - every line runs from root with LUPIN_ROOT and PYTHONPATH set, appends to log_path, and carries the limit (--cap, or --ceiling when given) and the binary
        - a branch other than the default is added as --branch, shell-quoted, after the trigger; the default adds nothing
    """
    extra = "".join( f"{name}={shlex.quote( value )} " for name, value in ( carried or {} ).items() )
    named = "" if branch == BRANCH else f" --branch {shlex.quote( branch )}"

    def run( trigger, more="" ):
        """Ensures: returns the shell command of one line, its trigger named."""
        return ( f"cd {root} && LUPIN_ROOT={root} PYTHONPATH={root}/src {extra}{python} -m lupin_mcp.duplicate_check_daily "
                 f"{limit_flag( cap, ceiling )} --claude-cli-path {cli_path} --trigger {trigger}{more}{named} >> {log_path} 2>&1 {CRON_TAG}" )

    if adaptive: return [ lt.cron_lines_for( run( "cron", " --adaptive" ), HOURLY_SCHEDULE, BOOT_DELAY )[ 0 ], lt.cron_lines_for( run( "reboot", " --adaptive" ), HOURLY_SCHEDULE, BOOT_DELAY )[ 1 ] ]
    lines = [ lt.cron_lines_for( run( "cron" ), CRON_SCHEDULE, BOOT_DELAY )[ 0 ] ]
    if baseline: lines.append( lt.cron_lines_for( run( "cron", " --baseline" ), BASELINE_SCHEDULE, BOOT_DELAY )[ 0 ] )
    return [ *lines, lt.cron_lines_for( run( "reboot" ), CRON_SCHEDULE, BOOT_DELAY )[ 1 ] ]


def install_mode( args, environ, now, out, err, crontab_cmd ):
    """
    Print, install, remove or report the cron lines.

    Requires:
        - args holds the parsed flags; exactly one of print_install, install, uninstall or status is set; out and err take one line of text
    Ensures:
        - --print-install prints the lines and changes nothing; --uninstall goes through the librarian's locked crontab editor with this job's tag and owner; --install is retired: it prints where the installer went on err and returns 1
        - --status says whether the lines are present
        - returns 0, or 1 with the reason on err when the install is refused or the crontab call fails
    """
    root    = args.root or environ.get( "LUPIN_ROOT" ) or str( pathlib.Path.cwd() )
    log_dir = f"{chs.data_dir( root )}/{FOLDER[ 0 ]}"
    cmd     = crontab_cmd or lt.crontab_command( environ, "DUPLICATE_CHECK_DAILY_CRONTAB" )
    carried = { n: environ[ n ] for n in CARRIED if environ.get( n ) }
    return lt.manage_cron( args, root, environ, now, out, err, cmd, f"{log_dir}/crontab-backups", CRON_TAG, LOCK_OWNER, INSTALLED_LINES, "duplicate-check-daily",
                           lambda: "\n".join( cron_lines( root, args.python, f"{log_dir}/{LOG_NAME}", args.cap, args.claude_cli_path, carried, args.branch, args.ceiling, args.with_baseline, args.adaptive ) ) )


def live_parts( root=None, row=None ):
    """
    Build the parts a real run uses.

    Requires:
        - root is None for the project root, or the checkout the run judges
        - row is the job registry row of the run, or None for Lupin's names

    Ensures:
        - the data root is that checkout's code-health folder, and the auditor reads and writes that checkout's lookup data
        - returns the embedding client, the judge backend of the checkout's `model transport` setting, the staged structural source, verify_frozen over the live file, cli_version, the data root and the filer
        - returns the row's repo, job and key_prefix; a Lupin row with no correlation_key keeps the filer's KEY_PREFIX
        - the filer files the run's one triage row over HTTP; it builds its store client, reads the roster and the repo's settings only when it is called
        - for a repo other than Lupin the note goes to its triage owner, and each alert to Rick and to that owner
        - the auditor queues known-miss audits in the lookup tool's data folder, reading it only when it is called
        - server_wait waits for the server the filer and the notices call
        - the notifier sends the branch guard's alert, urgent the failure and slip alerts and noter the note after a run, each only when it is called
        - cron_has_baseline reads the crontab, only when a branch guard refusal needs the reinstall command
        - writes nothing and makes no call
    Raises:
        - ValueError for a row of a repo other than Lupin that has no correlation_key, so it cannot file under Lupin's keys
    """
    repo   = chs.DEFAULT_REPO if row is None else chs.repo_of( row )
    prefix = row[ "correlation_key" ] if row is not None and "correlation_key" in row and row[ "correlation_key" ] else None
    if prefix is None:
        if repo != chs.DEFAULT_REPO: raise ValueError( f"the job row {row[ 'job' ]!r} names the repo {repo!r} and has no correlation_key" )
        prefix = filing.KEY_PREFIX
    client = msp.wrap( vector_build.EndpointClient() )
    base   = proof_cli.base_wiring( ".", lambda defs: [], 1, client, root=root )
    mine   = repo == chs.DEFAULT_REPO and prefix == filing.KEY_PREFIX
    parts  = { "client": base[ "client" ], "backend": base[ "backend" ], "data_dir": base[ "data_dir" ], "version_fn": model_transport.cli_version,
               "repo": repo, "job": status_mod.JOB if row is None else row[ "job" ], "key_prefix": prefix,
               "verify": lambda: cfg_mod.verify_frozen( base[ "frozen_path" ], base[ "live" ] ),
               "structural": lambda tree, cfg: proof_cli.structural_source( tree, {}, cfg ),
               "filer": live_filer if root is None and mine else functools.partial( live_filer, root=root, prefix=prefix ),
               "auditor": live_auditor if root is None else functools.partial( live_auditor, root=root ),
               "notifier": live_notifier, "urgent": live_urgent, "noter": live_noter, "server_wait": wait_for_server,
               "rows_by_mark": live_rows_by_mark if mine else functools.partial( live_rows_by_mark, project=repo, prefix=prefix ), "cron_has_baseline": baseline_installed }
    if repo != chs.DEFAULT_REPO:
        send = functools.partial( live_owner_notice, root=root, repo=repo )
        parts.update( notifier=functools.partial( send, priority="high" ), urgent=functools.partial( send, priority="urgent" ), noter=send )
    return parts


def live_filer( findings, folder, root=None, prefix=filing.KEY_PREFIX ):
    """
    File the run's one triage row in the live store.

    Requires:
        - the environment holds LUPIN_ROOT, the configuration manager's argument and the checked repo's declared manager roster
        - root is the checkout that was checked, or None for the project root; prefix is the job row's key prefix
    Ensures:
        - returns file_findings' answer, made with the HTTP store, the repo context's triage owner and roster, and the prefix
        - the row's project, title prefix and accountable manager are that context's
    Raises:
        - ValueError when no root is given and folder is the check folder of another registered repo, so its findings are never filed as Lupin's
        - NoTriageOwner when there are findings and the owner is not on the roster; the findings stay in the run's result file for a refile; run records that as the filer's error
        - CodeHealthSettingError naming the key for a blank triage owner or accountable manager
    """
    from cosa.config.configuration_manager import ConfigurationManager
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    if root is None:
        path = pathlib.Path( folder )
        if path.name == FOLDER[ 0 ] and len( path.parents ) > 1 and path.parents[ 1 ].name != chs.DEFAULT_REPO and path.parents[ 1 ].name in chs.read_entries( config, "external repos" ):
            raise ValueError( f"{path} holds the findings of the repo {path.parents[ 1 ].name!r}; file them through that repo's run, with its root and key prefix" )
    context = chs.repo_context( root or cu.get_project_root(), config )
    return filing.file_findings( findings, folder, filing.LiveStore(), context[ "triage_owner" ], context[ "manager_roster" ], context=context, prefix=prefix )


def is_baseline_finding( finding ):
    """
    Say whether a finding came from a baseline sweep.

    Requires:
        - finding carries the run's window, as findings_of writes it: { start, end, commits } with commits a count
    Ensures:
        - returns True when the window holds no commits, which only baseline_window gives: a daily window with no commits adds no definition and so no finding
    """
    return finding[ "window" ][ "commits" ] == 0


def live_auditor( findings, folder, root=None ):
    """
    Queue a known-miss audit for each finding that ties to a lookup receipt.

    Requires:
        - the environment is the lookup tool's: its data folder holds the receipts, the call log and refusals.jsonl
        - root is None for the working directory's checkout, or the checkout the run judged
    Ensures:
        - returns queue_audits' answer, made with find_tie over the refusal pairs and the merged call logs
        - a baseline finding is tied by a ruling line only: its commit is the sweep's end, not the one that added the definition, so the heuristic would tie every one of them to one lookup
        - each finding is named by its id in the index the sweep reads (reuse_tools.prepare's entries), so a queued item's exclude_id is one the sweep knows
        - the audit queue and the receipts are read from and written to the lookup tool's own data folder
        - makes no model call
    """
    ctx = rt.context_from_environment( root )
    entries = rt.prepare( ctx )[ 1 ]
    records, _bad = eg.merge_call_logs( ctx.data / "call-log" )
    rows = behaviour.read_refusals( ctx.data )
    tie  = lambda finding: tie_mod.find_tie( finding[ "id" ], rows, records, ctx.root, finding[ "commit" ], heuristic=not is_baseline_finding( finding ) )
    return audit.queue_audits( findings, tie, lambda rid: rt.load_receipt( ctx, rid ), ctx.data, datetime.date.today().isoformat(), audit.index_id_finder( entries ),
                              max_pending=rs.pending_cap_for( ctx ) )


def run_lock( data_dir ):
    """
    Hold the run lock for the length of one run, or say another run holds it.

    Requires:
        - data_dir is the fleet data folder the result files go under

    Ensures:
        - returns job_run.job_lock on RUN_LOCK in the check's folder, so it yields True while this process holds it and False at once when another does
        - RUN_LOCK is not job_run's own lock file beside it: a cron run already holds that one, and the check it starts must still take this one
        - hand runs, the carry command and the self-consistency pass take only this lock, so it is the one that keeps them off a cron run
    """
    return job_run.job_lock( pathlib.Path( data_dir ).joinpath( *FOLDER, RUN_LOCK ), name=RUN_LOCK )


def resolve_ceiling( ceiling, cap, config=None, repo=chs.DEFAULT_REPO ):
    """
    Give the run its judge-call ceiling when the command line named no limit.

    Requires:
        - config is None for the live ConfigurationManager, or an object with the same get method
        - repo is the target repo's name

    Ensures:
        - returns ceiling unchanged when a ceiling or a cap was given, so a hand-run flag wins over the key
        - otherwise returns that repo's `duplicate check ceiling` key as a positive int

    Raises:
        - CodeHealthSettingError naming the key when the key is blank, missing or not a positive whole number
    """
    if ceiling is not None or cap is not None: return ceiling
    if config is None:
        from cosa.config.configuration_manager import ConfigurationManager
        config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return chs.duplicate_check_ceiling( config, repo )


def main( argv=None, parts=None, now=None, out=print, environ=None, err=None, crontab_cmd=None, config=None ):
    """
    Run the daily check from the command line.

    Requires:
        - argv holds at most one of --cap ( a fixed number of judge calls ) and --ceiling ( the most judge calls an adaptive run may make )
        - a run's job row is the one LUPIN_JOB_NAME names, or Lupin's duplicate-check-lupin row when the name and --root say Lupin
        - with neither, the ceiling is the `duplicate check ceiling` INI key of --root's repo, lupin's without --root, and a blank or missing key refuses the run naming the key
        - config is None for the live ConfigurationManager, or an object with the same get method
        - --adaptive ( with --ceiling ) runs the hourly slot: the day's new definitions, then the baseline with the rest of the chunk, then a note to Rick
        - --branch auto judges the newest local wip-* branch
        - argv also holds --claude-cli-path, and optionally --root, --trigger ( default hand ), --branch, --parallel, --baseline ( judge every definition of the tree ), --rise-limit ( default RISE_LIMIT ) and, with the cron modes, --with-baseline ( add the baseline line )
        - one of --print-install, --install, --uninstall or --status, with --python, works on the cron lines instead of running
        - --carry-progress with --branch and --to-commit ( and optionally --allow-tree-change ) moves the recorded progress to that branch and commit instead of running; it takes no limit and no Claude Code binary
    Ensures:
        - with --carry-progress prints carry_progress's answer as JSON and returns 0 when the progress moved, else REFUSED_EXIT; it makes no model call
        - prints the result document as JSON (a list of them, daily first, with --adaptive) and returns 0, REFUSED_EXIT (3) when the branch guard refused, or 1 when anything else failed
        - the cron modes never run the check
        - a run with no job name whose --root is another repo, or a row of another repo with no correlation_key, prints the reason on err, returns 1 and runs nothing; given parts are used as they are
        - after a run the job summary is rewritten beside the ledger, with the count of store rows that carry the job's mark
        - before the lock, a run waits for the server when parts has server_wait ( live parts do ); a server that never answers writes a failed result and history line naming the seconds waited, and returns 1 with nothing judged
        - a run takes run_lock first; when another run holds it, prints a skipped document and returns 0 without running anything, so a boot near 10:00 that starts the cron line and the reboot line together runs the check once
    """
    ap = argparse.ArgumentParser( description="Judge the day's new definitions for duplicates." )
    limit = ap.add_mutually_exclusive_group()
    limit.add_argument( "--cap", type=int, default=None )
    limit.add_argument( "--ceiling", type=int, default=None )
    ap.add_argument( "--baseline", action="store_true" )
    ap.add_argument( "--with-baseline", action="store_true" )
    ap.add_argument( "--adaptive", action="store_true" )
    ap.add_argument( "--rise-limit", type=int, default=None )
    ap.add_argument( "--claude-cli-path", default=None )
    ap.add_argument( "--root", default=None )
    ap.add_argument( "--trigger", default="hand", choices=TRIGGERS )
    ap.add_argument( "--branch", default=BRANCH )
    ap.add_argument( "--parallel", type=int, default=proof_cli.DEFAULT_PARALLEL )
    ap.add_argument( "--python", default=sys.executable )
    ap.add_argument( "--carry-progress", action="store_true" )
    ap.add_argument( "--to-commit", default=None )
    ap.add_argument( "--allow-tree-change", action="store_true" )
    mode = ap.add_mutually_exclusive_group()
    for flag in ( "--install", "--uninstall", "--status", "--print-install" ): mode.add_argument( flag, action="store_true" )
    args = ap.parse_args( argv )
    cron = args.install or args.uninstall or args.status or args.print_install
    if args.carry_progress and ( cron or args.adaptive or args.baseline or args.to_commit is None ): ap.error( "--carry-progress needs --to-commit and cannot be combined with a cron mode, --adaptive or --baseline" )
    if ( args.to_commit is not None or args.allow_tree_change ) and not args.carry_progress: ap.error( "--to-commit and --allow-tree-change belong to --carry-progress" )
    if not ( args.uninstall or args.status or args.carry_progress ):
        target = fleet_data_root( args.root ).name if args.root else chs.DEFAULT_REPO       # a worktree answers with its main repo's name
        try: args.ceiling = resolve_ceiling( args.ceiling, args.cap, config, target )
        except chs.CodeHealthSettingError as error: ap.error( str( error ) )
    if args.adaptive and ( args.ceiling is None or args.baseline ) and not ( args.uninstall or args.status ): ap.error( "--adaptive needs --ceiling and cannot be combined with --baseline: the slot drains the baseline itself" )
    if cron: return install_mode( args, os.environ if environ is None else environ, now or datetime.datetime.now(), out, err or ( lambda line: print( line, file=sys.stderr ) ), crontab_cmd )
    root = args.root or git( ".", "rev-parse", "--show-toplevel" )
    if args.carry_progress:
        with contextlib.redirect_stdout( sys.stderr ): parts = parts or live_parts( root )
        return carry_mode( root, parts, resolve_branch( root, args.branch ), args.to_commit, now or datetime.datetime.now().astimezone(), args.allow_tree_change, out )
    model_transport.configure( args.claude_cli_path )
    row = None
    if parts is None:
        try:
            name = ( os.environ if environ is None else environ ).get( job_summary_mod.JOB_NAME_ENV )
            row  = jr.row_of_run( jr.load_registry( cu.get_project_root() ), status_mod.JOB, name, args.root )
        except ValueError as error:
            ( err or ( lambda line: print( line, file=sys.stderr ) ) )( f"duplicate-check-daily: {error}" )
            return 1
    with contextlib.redirect_stdout( sys.stderr ):
        try: parts = parts or live_parts( root, row )
        except ValueError as error:
            ( err or ( lambda line: print( line, file=sys.stderr ) ) )( f"duplicate-check-daily: {error}" )
            return 1
        if "client" in parts: msp.repair( parts[ "client" ] )              # live parts do: a setting a dead job left on goes back first
        answered, waited = parts[ "server_wait" ]() if "server_wait" in parts else ( True, 0 )
        if not answered:
            when   = now or datetime.datetime.now().astimezone()
            folder = pathlib.Path( parts[ "data_dir" ] ).joinpath( *FOLDER )
            doc    = { "date": when.date().isoformat(), "trigger": args.trigger, "cap": args.cap, "ceiling": args.ceiling, "mode": history.MODE_BASELINE if args.baseline else history.MODE_DAILY, "branch": args.branch,
                       "status": "failed", "stage": STAGE_SERVER, "error": f"the server did not answer: waited {waited} seconds", "judge_calls": 0, "elapsed_seconds": waited }
            docs   = [ record( folder, f"{when.date().isoformat()}-{when.strftime( '%H%M%S' )}-{args.trigger}", doc, when ) ]
            finish( parts, folder, when )
            out( json.dumps( docs if args.adaptive else docs[ 0 ], indent=2, sort_keys=True ) )
            return exit_code( docs )
        with run_lock( parts[ "data_dir" ] ) as held:
            if not held:
                out( json.dumps( { "status": "skipped", "trigger": args.trigger, "note": "another run holds the run lock" }, indent=2, sort_keys=True ) )
                return 0
            branch = resolve_branch( root, args.branch )
            when   = now or datetime.datetime.now().astimezone()
            if args.adaptive: docs = adaptive_run( root, when, args.trigger, args.claude_cli_path, parts, branch, args.parallel, args.ceiling, ADAPTIVE_RISE_LIMIT if args.rise_limit is None else args.rise_limit )
            else:             docs = [ run( root, when, args.trigger, args.cap, args.claude_cli_path, parts, branch, args.parallel, ceiling=args.ceiling, baseline=args.baseline, rise_limit=RISE_LIMIT if args.rise_limit is None else args.rise_limit ) ]
    finish( parts, pathlib.Path( parts[ "data_dir" ] ).joinpath( *FOLDER ), when )
    out( json.dumps( docs if args.adaptive else docs[ 0 ], indent=2, sort_keys=True ) )
    return exit_code( docs )


if __name__ == "__main__":  # pragma: no cover - the entry only calls main
    raise SystemExit( main() )
