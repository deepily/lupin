"""
The shared writer of the job-summary/1 record a job leaves after every run.

One small file per job, rewritten whole by rename, so a reader never sees half a file. The record carries two debts
(work not yet looked at, rows filed and still open) and two times (last attempt, last finished run).
It carries no health field. The reader computes health from the registry, this record and the clock,
because a dead job cannot write "I am dead". Null means "not reported", never zero. Design: planning-is-prompting
src/rnd/2026.11.07-background-job-reporting-format.md section 1.

`green_days` reads a job's run lines and counts the days on which a scheduled run finished without a crash.
From the command line, `python -m lupin_mcp.job_summary --job <registry name>` prints that count.
"""
import argparse
import datetime
import json
import os
import pathlib
import sys
import zoneinfo

from cosa.utils.atomic_json import write_json_atomic

SCHEMA          = "job-summary/1"
MAX_POINTS      = 14
OUTCOMES        = ( "clean", "warned", "carried", "failed", "auth_failed", "skipped", "disabled" )     # disabled: the job's INI switch was off, so the run did nothing
FINISHED        = ( "clean", "warned", "carried" )                    # outcomes that count as "ran to the end"; warned: it did, and a person was told something
FAILURES        = ( "failed", "auth_failed" )                         # outcomes that count as a failure; auth_failed: the model service refused the login
TRIGGERS        = ( "cron", "boot", "hand", "landing" )
ATTEMPT_KEYS    = ( "started_at", "finished_at", "trigger", "outcome", "stage", "failure", "evidence", "mode" )
MAX_RECENT      = 7
TRIGGER_ENV     = "LUPIN_JOB_TRIGGER"                                 # set to "hand" by the Run now endpoint
JOB_NAME_ENV    = "LUPIN_JOB_NAME"                                    # the registry row's job name, set by job_service.run_command and job_run
SCAN_KEYS       = ( "unit", "count", "never_checked", "drained_last_run", "arrived_last_interval", "freshness" )
FIX_KEYS        = ( "unit", "own_mark", "unfiled", "opened_in_run", "kind", "open_reported" )
RUNS_FILE       = "runs.jsonl"
GREEN_RULES     = ( "duplicate_check", "librarian", "vector_refresh" )   # a registry row's green_rule
SCHEDULED       = ( "cron", "boot", "reboot" )                          # the duplicate check's ledger calls a boot run reboot
DUPLICATE_CHECK_FINISHED = ( "ok", "carried" )                       # the duplicate check's statuses whose outcome, in duplicate_check_status.OUTCOME, is clean or carried


def iso_now( now=None ):
    """
    Format a time, or the current local time, as ISO-8601 with an offset, to the second.

    Requires:
        - now is None or a timezone-aware datetime
    Ensures:
        - returns the string form
    """
    if now is None: now = datetime.datetime.now().astimezone()
    return now.replace( microsecond=0 ).isoformat()


def read_summary( path ):
    """
    Read a summary file.

    Requires:
        - path names a file or nothing
    Ensures:
        - returns the parsed record, or None when the file is missing, unreadable or not a record of this schema
    """
    try:
        doc = json.loads( pathlib.Path( path ).read_text() )
    except ( OSError, ValueError ):
        return None
    return doc if isinstance( doc, dict ) and doc.get( "schema" ) == SCHEMA else None


def check_attempt( attempt ):
    """
    Check an attempt against the record's rules.

    Requires:
        - attempt is a dict
    Ensures:
        - returns the attempt with every key in ATTEMPT_KEYS present, absent ones None
    Raises:
        - ValueError when the outcome or trigger is not one of the listed values, or a start time is missing
    """
    if attempt.get( "outcome" ) not in OUTCOMES: raise ValueError( f"outcome must be one of {OUTCOMES}, got {attempt.get( 'outcome' )!r}" )
    if attempt.get( "trigger" ) not in TRIGGERS: raise ValueError( f"trigger must be one of {TRIGGERS}, got {attempt.get( 'trigger' )!r}" )
    if not attempt.get( "started_at" ): raise ValueError( "an attempt needs a started_at" )
    return { key: attempt.get( key ) for key in ATTEMPT_KEYS }


def trigger_from_env( default, environ=None ):
    """
    Say how this run was started.

    Requires:
        - default is one of the listed triggers (cron, boot, hand, landing)
    Ensures:
        - returns the value of LUPIN_JOB_TRIGGER when it names a trigger (Run now sets it to hand), else default
    """
    value = ( os.environ if environ is None else environ ).get( TRIGGER_ENV )
    return value if value in TRIGGERS else default


def job_name_from_env( default, environ=None ):
    """
    Say which registry row this run belongs to.

    Requires:
        - default is the job name a run without a runner is recorded under
    Ensures:
        - returns the value of LUPIN_JOB_NAME when it is set and not empty, else default
    """
    return ( os.environ if environ is None else environ ).get( JOB_NAME_ENV ) or default


def trimmed( points ):
    """Ensures: returns the newest MAX_POINTS entries of points."""
    return points[ -MAX_POINTS: ]


def scan_block( given, previous, attempt, as_of ):
    """
    Build the scan-debt block.

    Requires:
        - given is a dict of SCAN_KEYS entries, or None when the job has no scan debt to report this run
        - previous is the block of the last record, or None
    Ensures:
        - a run that gave no block, or did not finish, returns the previous block (None when there is none)
        - a failed, skipped or disabled run carries the previous block forward with its old as_of: the count is stale, not zero
        - a finished run gets a new as_of and appends one point when it reported a count
        - a job whose count fell gets drained = max( reported, the fall ): 168 to 3 drained 165, and 24 to 2 with a reported 10 drained 22, so arrived can never be negative (a job whose debt others clear reports 0 or too little)
        - a reported figure above the fall is kept, and none stays none when the count did not fall, because a missing figure is not a zero
        - arrived_last_interval is derived (count now - count before + drained) only when the job left it null and a previous count exists
    """
    if given is None or attempt[ "outcome" ] not in FINISHED: return previous
    block  = { key: given.get( key ) for key in SCAN_KEYS }
    points = list( previous[ "points" ] ) if previous is not None else []
    if block[ "count" ] is not None and points and points[ -1 ][ "count" ] is not None and points[ -1 ][ "count" ] > block[ "count" ]:
        block[ "drained_last_run" ] = max( block[ "drained_last_run" ] or 0, points[ -1 ][ "count" ] - block[ "count" ] )
    if block[ "arrived_last_interval" ] is None and block[ "count" ] is not None and block[ "drained_last_run" ] is not None and points:
        block[ "arrived_last_interval" ] = block[ "count" ] - points[ -1 ][ "count" ] + block[ "drained_last_run" ]
    if block[ "count" ] is not None: points.append( { "at": as_of, "count": block[ "count" ], "drained": block[ "drained_last_run" ] } )
    block[ "as_of" ]  = as_of
    block[ "points" ] = trimmed( points )
    return block


def fix_block( given, previous, attempt, as_of ):
    """
    Build the fix-debt block.

    Requires:
        - given is a dict of FIX_KEYS entries, or None
        - previous is the block of the last record, or None
    Ensures:
        - a run that gave no block, or did not finish, returns the previous block (None when there is none)
        - a failed, skipped or disabled run carries the previous block forward unchanged
        - a finished run appends one point whose opened_total is the previous total plus opened_in_run
    """
    if given is None or attempt[ "outcome" ] not in FINISHED: return previous
    block  = { key: given.get( key ) for key in FIX_KEYS }
    if block[ "kind" ] is None: block[ "kind" ] = "rows"
    points = list( previous[ "points" ] ) if previous is not None else []
    if block[ "opened_in_run" ] is not None:
        before = points[ -1 ][ "opened_total" ] if points else 0
        points.append( { "at": as_of, "opened_total": before + block[ "opened_in_run" ] } )
    block[ "points" ] = trimmed( points )
    return block


def build_summary( job, attempt, scan_debt=None, fix_debt=None, previous=None, work_found_last_run=None, now=None, target=None ):
    """
    Build the next record from this run and the last record.

    Requires:
        - job is the registry's job id
        - attempt passes check_attempt
        - previous is the last record of this job (and target), or None
    Ensures:
        - returns a dict with schema job-summary/1 and no health field
        - recent holds the last MAX_RECENT attempts as { at, outcome, mode }, oldest first
        - last_finished moves only on a clean, warned or carried attempt
        - consecutive_failures grows on failed and auth_failed, resets on those three, and holds on skipped and disabled
        - work_found_last_run holds its previous value on a failed, skipped or disabled run
    Raises:
        - ValueError from check_attempt
    """
    attempt = check_attempt( attempt )
    written = iso_now( now )
    as_of   = attempt[ "finished_at" ] or written
    prev    = previous or {}
    if attempt[ "outcome" ] in FINISHED:
        last_finished = { "started_at": attempt[ "started_at" ], "outcome": attempt[ "outcome" ], "evidence": attempt[ "evidence" ] }
        failures      = 0
        found         = work_found_last_run
    else:
        last_finished = prev.get( "last_finished" )
        failures      = prev.get( "consecutive_failures", 0 ) + ( 1 if attempt[ "outcome" ] in FAILURES else 0 )
        found         = prev.get( "work_found_last_run" )
    recent = list( prev.get( "recent" ) or [] ) + [ { "at": attempt[ "started_at" ], "outcome": attempt[ "outcome" ], "mode": attempt[ "mode" ] } ]
    return {
        "schema"               : SCHEMA,
        "job"                  : job,
        "target"               : target,
        "written_at"           : written,
        "last_attempt"         : attempt,
        "last_finished"        : last_finished,
        "consecutive_failures" : failures,
        "work_found_last_run"  : found,
        "scan_debt"            : scan_block( scan_debt, prev.get( "scan_debt" ), attempt, as_of ),
        "fix_debt"             : fix_block( fix_debt, prev.get( "fix_debt" ), attempt, as_of ),
        "recent"               : recent[ -MAX_RECENT: ],
    }


def write_summary( path, job, attempt, scan_debt=None, fix_debt=None, work_found_last_run=None, now=None, target=None, err=None, keep_failed=False ):
    """
    Write the summary of a run.

    Call it from a finally block at the end of every run, whatever the outcome.

    Requires:
        - path is where the registry says this job's summary lives
        - attempt passes check_attempt
    Ensures:
        - returns the record that was written
        - with keep_failed, a stored last_attempt whose outcome is failed or auth_failed stays as last_attempt while the new attempt still joins recent, so the job reads failing and not silent
        - returns None, and says why on err, when the file could not be written: a write failure never fails the job (rule 8)
        - the reader then sees an old written_at and calls the job silent
    Raises:
        - ValueError when the attempt itself is malformed: that is a bug in the caller, not a write failure
    """
    check_attempt( attempt )
    try:
        previous = read_summary( path )
        doc      = build_summary( job, attempt, scan_debt, fix_debt, previous, work_found_last_run, now, target )
        if keep_failed and previous is not None and previous[ "last_attempt" ][ "outcome" ] in FAILURES: doc[ "last_attempt" ] = previous[ "last_attempt" ]
        write_json_atomic( path, doc, indent=2, trailing_newline=True )
        return doc
    except OSError as error:
        print( f"job-summary: could not write {path}: {error}", file=sys.stderr if err is None else err )
        return None


def append_run( runs_path, attempt, extra=None ):
    """
    Append one line for a run to the job's own runs.jsonl.

    The line has the shape of the duplicate check's ledger.

    Requires:
        - attempt passes check_attempt
    Ensures:
        - returns True when the line was appended, False when the file could not be written (never raises for I/O)
    """
    line = { "schema_version": 1, **check_attempt( attempt ), **( extra or {} ) }
    from lupin_mcp.duplicate_check_history import append_line
    try:
        path = pathlib.Path( runs_path )
        append_line( path.parent, line, path.name )
        return True
    except OSError:
        return False


def unproved( line, rule ):
    """
    Say why one run line does not count toward a green day.

    A scheduled run counts when it finished without a crash, whatever it found, by Rick's ruling of 2 Dec 2026.
    What it did is not checked: a duplicate check that judged nothing and a refresh whose counts disagree both count.

    Requires:
        - line is a dict from a job's runs.jsonl; rule is one of GREEN_RULES
    Ensures:
        - returns [] for a cron or boot run, not backfilled and not skipped as not due, that finished
        - otherwise returns the conditions it failed, in words; a hand, backfilled or not-due run names only that
        - duplicate_check: finished means status ok or carried, the two that duplicate_check_status.OUTCOME maps to
          clean and carried, with no failure; failed and skipped (a rate-limit or spend backoff) do not count
        - librarian and vector_refresh: finished means outcome clean or carried; job_summary_adapters.outcome_of
          writes failed for a run that did not finish and skipped for one that was not due, switched off or held by a lock,
          and a skipped run's failure field holds that reason, so the failure field is not read for these rules
    """
    if line.get( "backfilled" ): return [ "backfilled line" ]
    if line.get( "trigger" ) not in SCHEDULED: return [ f"{line.get( 'trigger' )} run" ]
    if line.get( "reason" ) == "not due": return [ "not due" ]
    failed = []
    if rule == "duplicate_check":
        if line.get( "status" ) not in DUPLICATE_CHECK_FINISHED: failed.append( f"status {line.get( 'status' )}" )
        if line.get( "failure" ): failed.append( f"failure: {line[ 'failure' ]}" )
        return failed
    if line.get( "outcome" ) not in FINISHED: failed.append( f"outcome {line.get( 'outcome' )}" )
    return failed


def green_days( lines, rule, zone=None ):
    """
    Count the days on which a scheduled run of a job finished without a crash.

    Requires:
        - lines are run lines, each with an ISO-8601 started_at; rule is one of GREEN_RULES
        - when zone is None, LUPIN_CONFIG_MGR_CLI_ARGS names a loadable configuration
    Ensures:
        - a day is a calendar day in zone, or in the configured `app timezone` when zone is None
        - returns { green, judged_green, not_green }
        - green counts each calendar day in zone with at least one run unproved passes; two such runs count once
        - days need not be consecutive, and no gap restarts the count
        - judged_green counts the green days on which a passing run judged a definition, and is None for the other rules
        - not_green maps each day that had runs and was not green to the failed conditions, from its scheduled runs when it had any
    Raises:
        - ValueError for a rule that is not one of GREEN_RULES
    """
    if rule not in GREEN_RULES: raise ValueError( f"green rule must be one of {GREEN_RULES}, got {rule!r}" )
    if zone is None:
        from cosa.config.app_timezone import get_app_zone
        from cosa.config.configuration_manager import ConfigurationManager
        where = get_app_zone( ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) )
    else:
        where = zoneinfo.ZoneInfo( zone )
    days  = {}
    for line in lines:
        day = datetime.datetime.fromisoformat( line[ "started_at" ] ).astimezone( where ).date().isoformat()
        days.setdefault( day, [] ).append( line )
    green, judged, not_green = 0, 0, {}
    for day, found in sorted( days.items() ):
        passed = [ line for line in found if not unproved( line, rule ) ]
        if passed:
            green  += 1
            judged += any( line.get( "judged" ) for line in passed )
            continue
        scheduled = [ line for line in found if line.get( "trigger" ) in SCHEDULED and not line.get( "backfilled" ) ]
        not_green[ day ] = list( dict.fromkeys( why for line in scheduled or found for why in unproved( line, rule ) ) )
    return { "green": green, "judged_green": judged if rule == "duplicate_check" else None, "not_green": not_green }


def runs_folder( job, root ):
    """
    Find the folder that holds a registry job's run lines, and its green rule.

    Requires:
        - root is the Lupin root
    Ensures:
        - returns ( folder, rule ): the folder of the row's summary_path under the repo the row works on, and its green_rule
    Raises:
        - ValueError when the registry has no such job, or its row has no green_rule
    """
    import cosa.rest.job_registry as jr
    from cosa.rest.job_service import bootstrap_env, target_folders
    from cosa.repo.symindex.paths import data_dir
    registry = jr.load_registry( root )
    entry    = next( ( j for j in registry[ "jobs" ] if j[ "job" ] == job ), None )
    if entry is None: raise ValueError( f"no job {job} in the registry" )
    if not entry.get( "green_rule" ): raise ValueError( f"job {job} has no green_rule, so no day of it can be counted" )
    for name, value in bootstrap_env( registry, root ).items(): os.environ.setdefault( name, value )
    checkout, data = target_folders( entry, root, data_dir( root ) )
    return jr.resolve_path( entry[ "summary_path" ], root, data, checkout ).parent, entry[ "green_rule" ]


def main( argv=None, out=print ):
    """
    Print how many days of one job were green.

    Requires:
        - argv holds --job with a registry job name
    Ensures:
        - prints the count of green days, for the duplicate check how many of them judged a definition, then each day with runs that was not green and why
        - prints the numbers of any unreadable run lines
        - returns 0, or 1 with the reason for a job that cannot be counted
    """
    parser = argparse.ArgumentParser( description="Count a job's green days from its run lines." )
    parser.add_argument( "--job", required=True )
    parser.add_argument( "--root", default=None, help="the Lupin checkout; the default is LUPIN_ROOT" )
    args = parser.parse_args( argv )
    from lupin_mcp.duplicate_check_history import read_history
    import cosa.utils.util as cu
    try: folder, rule = runs_folder( args.job, args.root or cu.get_project_root() )
    except ValueError as error:
        out( f"job-summary: {error}" )
        return 1
    read = read_history( folder )
    got  = green_days( read[ "lines" ], rule )
    out( f"{args.job}: {got[ 'green' ]} green days, from {folder / RUNS_FILE}" )
    if got[ "judged_green" ] is not None: out( f"green days that judged at least one definition: {got[ 'judged_green' ]}" )
    for day, why in got[ "not_green" ].items(): out( f"not green {day}: {'; '.join( why )}" )
    if read[ "bad" ]: out( f"skipped unreadable line(s): {', '.join( str( n ) for n in read[ 'bad' ] )}" )
    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
