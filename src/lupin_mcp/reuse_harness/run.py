"""
One run of the reuse experiment (plan 3, section 7.3).

A run gets a worktree of the frozen server whose client folder holds only the host (see worktree). It gets its own server container and throwaway
database, the arm's session configuration and the pinned model. The session works in slices. After each slice the
acceptance tests give a verdict. A scored run stops when every test passes or its cap in working days is used up.
The cap counts working days of the clock, not seat-hours (plan 3, section 13.2). A run of five seats and a run of one reach it together.
The pilot has no cap (its cap is None); it stops when every test passes or at the 10-working-day guard.
Each verdict records the working days used, the seat-hours, the CPU, the peak memory and the seats (see measure).

Only the tests of SCORED_FILES are scored (Rick, 12 December 2026; the queue file since 31 December 2026). The host tests must still pass for a run to reach all_pass,
and their count is kept in fields of its own.

Everything outside the process comes in through five ports, so the harness is proven with stubs:
- worktree.create( run_id, commit, remove_paths ) returns a path
- worktree.client_files( path ) returns the sorted files of the client folder
- worktree.exists( path, relative ) returns a bool
- server.start( run_id, path ) returns a handle { url, container, db_name }
- server.db_is_fresh( handle ) returns a bool
- server.seed( handle ) gives the run's database the account that owns the sender key, after the fresh check
- server.stop( handle ) drops the database and the container
- session.bind( path, handle ) ties the sessions to the run's worktree and server
- session.probe( config, surface ) returns a bool
- server.sample( handle ) returns { mem_bytes, cpu_percent } for the run's container, or None when it cannot be read
- server.hit_memory_limit( handle ) returns True or False for the container's memory limit, or None when it cannot be read
- session.work( config, path, handle, remaining_hours ) returns { seat_hours, finished, seats }; remaining_hours are working hours of the clock left under the cap or the guard
- a session port that has note_result( summary ) is told each test run's result, which the seat port gives as `summary`
- session.close() dismisses every seat the session port started, and is safe to call twice
- tests.run( handle, path, test_ids ) returns { results: { test_id: bool }, client_builds: bool } and, from the seat test port, report_sha256, build_seconds and test_seconds
- a tests port that also has stop_seats() and finish( handle, path, test_ids ) gets one more run after the session is closed: the final run names the score
- meter.read() returns { cpu_seconds, peak_rss_bytes } for the commands the harness has finished
- clock.now() returns the current timezone-aware moment; clock.zone names the zone working days are counted in
- log.write( record ) keeps one record
- status, which a ports object may leave out, is a status.RunStatus: it is told each change of phase and each new figure
"""
import hashlib
import re

from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import measure
from lupin_mcp.reuse_harness import status as run_status
from lupin_mcp.reuse_harness.worktree import HOST_FILES

STOP_ALL_PASS      = "all_pass"
STOP_CAP           = "cap"
STOP_GUARD         = "guard_working_days"
STOP_SESSION_ENDED = "session_ended"
STOP_FINAL_NOT_ALL_PASS = "final_not_all_pass"

SPEC_KEYS   = ( "run_id", "arm", "model_id", "server_commit", "cap_working_days", "test_ids" )
SCORED_FILES = ( "src/tests/experiment_acceptance/test_notifications.py", "src/tests/experiment_acceptance/test_queue.py" )


def db_name( run_id ):
    """
    Name the throwaway database of a run.

    Requires:
        - run_id is a non-empty string

    Ensures:
        - the name is a valid unquoted Postgres identifier: lowercase letters, digits and underscores, under 63 characters
        - the same run_id gives the same name, and two run_ids give two names
    """
    return "rrun_" + hashlib.sha1( run_id.encode( "utf-8" ) ).hexdigest()[ :16 ]


def container_name( run_id ):
    """
    Name the server container of a run.

    Requires:
        - run_id is a non-empty string

    Ensures:
        - the name carries the database name's hash, so a container and its database name the same run
    """
    return "rrun-server-" + db_name( run_id )[ len( "rrun_" ): ]


def workflow_sha( path ):
    """
    Read the commit that push-repo stamped beside the workflow documents, or None.

    Requires:
        - path names the stamp file, "<commit> <utc time> push-repo"

    Ensures:
        - returns the full commit id when the file's first word is one, else None, also when it cannot be read
    """
    try:
        with open( path, encoding="utf-8" ) as f: words = f.read().split()
    except ( OSError, UnicodeDecodeError ):
        return None
    return words[ 0 ] if words and re.fullmatch( r"[0-9a-f]{40,64}", words[ 0 ] ) else None


def check_spec( spec ):
    """
    Refuse a run spec that cannot start a run.

    Requires:
        - spec is a dict

    Ensures:
        - returns None when spec holds every key of SPEC_KEYS, a positive cap in working days or None (the pilot) and a non-empty list of distinct test ids
        - a spec with no test of SCORED_FILES passes, since the host check runs the host tests alone; run_one refuses it

    Raises:
        - HarnessError BAD_ARM if the arm is neither the with arm nor the without arm
        - HarnessError BAD_SPEC naming the missing key, the empty field, the cap or the repeated test id
    """
    missing = [ key for key in SPEC_KEYS if key not in spec ]
    if missing: raise err.HarnessError( err.BAD_SPEC, f"the spec lacks {missing}" )
    if spec[ "arm" ] not in arms.ARMS: raise err.HarnessError( err.BAD_ARM, f"{spec[ 'arm' ]!r} is not one of {list( arms.ARMS )}" )
    empty = [ key for key in ( "run_id", "model_id", "server_commit" ) if not spec[ key ] ]
    if empty: raise err.HarnessError( err.BAD_SPEC, f"{empty} is empty" )
    if spec[ "cap_working_days" ] is not None and spec[ "cap_working_days" ] <= 0:
        raise err.HarnessError( err.BAD_SPEC, f"the cap must be a positive number of working days, or None for the pilot, got {spec[ 'cap_working_days' ]}" )
    if not spec[ "test_ids" ]: raise err.HarnessError( err.BAD_SPEC, "test_ids is empty" )
    if len( set( spec[ "test_ids" ] ) ) != len( spec[ "test_ids" ] ): raise err.HarnessError( err.BAD_SPEC, "test_ids repeats an id" )


def check_worktree( spec, config, path, worktree ):
    """
    Check the worktree holds only the host as client, and the arm's skill folder state.

    Raises:
        - HarnessError CLIENT_NOT_HOST naming the extra and the missing files when the client folder holds other than HOST_FILES
        - HarnessError SURFACE_REACHABLE if a path the arm removes is still there
        - HarnessError SURFACE_MISSING if the arm with the tools lacks the skill folder
    """
    files = worktree.client_files( path )
    if files != list( HOST_FILES ):
        extra, missing = sorted( set( files ) - set( HOST_FILES ) ), sorted( set( HOST_FILES ) - set( files ) )
        raise err.HarnessError( err.CLIENT_NOT_HOST, f"the client folder holds {extra} beyond the host and lacks {missing}" )
    for relative in config[ "remove_paths" ]:
        if worktree.exists( path, relative ): raise err.HarnessError( err.SURFACE_REACHABLE, f"{relative} is still in the worktree of the arm without it" )
    if spec[ "arm" ] == arms.ARM_WITH and not worktree.exists( path, arms.SKILL_PATH ):
        raise err.HarnessError( err.SURFACE_MISSING, f"{arms.SKILL_PATH} is not in the worktree of the arm with the tools" )


def check_own_database( spec, handle, server ):
    """
    Check the server and database are this run's own and hold nothing yet.

    Raises:
        - HarnessError DB_NOT_OWN if the container or database name is not the one derived from the run id
        - HarnessError DB_NOT_FRESH if the database already holds rows
    """
    if handle[ "db_name" ] != db_name( spec[ "run_id" ] ) or handle[ "container" ] != container_name( spec[ "run_id" ] ):
        raise err.HarnessError( err.DB_NOT_OWN, f"got {handle[ 'container' ]} and {handle[ 'db_name' ]} for run {spec[ 'run_id' ]}" )
    if not server.db_is_fresh( handle ): raise err.HarnessError( err.DB_NOT_FRESH, f"{handle[ 'db_name' ]} already holds rows" )


def split_tests( test_ids ):
    """
    Split a run's test ids into the scored tests and the host tests.

    Requires:
        - test_ids are "<file>::<function>" ids

    Ensures:
        - returns ( scored, host ): scored holds the ids whose file is in SCORED_FILES, host holds the rest, each in the order given
        - every id lands in exactly one of the two
    """
    scored = [ test_id for test_id in test_ids if test_id.split( "::", 1 )[ 0 ] in SCORED_FILES ]
    host   = [ test_id for test_id in test_ids if test_id.split( "::", 1 )[ 0 ] not in SCORED_FILES ]
    return scored, host


def _verdict( spec, scored, host, outcome ):
    """
    Count the passing scored tests and the passing host tests of one test run.

    Ensures:
        - returns ( scored passing, host passing )

    Raises:
        - HarnessError BAD_SPEC if the results name other tests than the run's
    """
    results = outcome[ "results" ]
    if set( results ) != set( scored ) | set( host ): raise err.HarnessError( err.BAD_SPEC, f"run {spec[ 'run_id' ]}: the results name other tests than the run's" )
    return sum( 1 for test_id in scored if results[ test_id ] ), sum( 1 for test_id in host if results[ test_id ] )


def _counts( passing, scored, host_passing, host ):
    """Build the last test counts as the status file holds them."""
    return { "passing" : passing, "total" : len( scored ), "host_passing" : host_passing, "host_total" : len( host ) }


def _peak( current, sample, key ):
    """Return the larger of the peak so far and a new reading; None leaves the peak alone."""
    if sample is None: return current
    return sample[ key ] if current is None else max( current, sample[ key ] )


def _record( spec, config, event, **fields ):
    """Build one log record of a run, with the keys every record carries."""
    return { "event" : event, "run" : spec[ "run_id" ], "arm_label" : config[ "arm_label" ], **fields }


def _stop_seats_after_failure( tests ):
    """Stop the seat account's processes after a failed run, without hiding the first error."""
    try:
        tests.stop_seats()
    except err.HarnessError:
        pass


def run_one( spec, ports ):
    """
    Run one arm of the experiment from a fresh worktree and database to its stop.

    Requires:
        - spec holds run_id, arm, model_id, server_commit, cap_working_days (a positive number, or None for the pilot) and test_ids (the distinct acceptance tests of the frozen build, among them tests of SCORED_FILES)
        - ports has worktree, server, session, tests, meter, clock and log as described in the module docstring

    Ensures:
        - the order is: worktree, own server and database, sender key seeded after the fresh check, session bound to both, arm proof, then slices of work each followed by a verdict
        - the session never starts before the arm is proven and the database is the run's own and fresh
        - the clock starts after the arm proof, so the time measured is the time to build, not to set up
        - a slice is given the working hours of the clock that remain under the cap, or for a pilot under the guard; the number of seats does not change them
        - one log record per verdict, with the run, arm label, model id, server commit, seat hours so far, the scored and host pass counts and the measurements so far, and one stop record that also names working_zone and the notes of measure.NOTES
        - the run stops at the first verdict where every test passes, scored and host (all_pass), else for a pilot when GUARD_WORKING_DAYS are used (guard_working_days), else for a scored run when the working days reach the cap (cap), else when the session reports it has finished (session_ended)
        - the session port's seats are closed, then the server and its database are stopped, on every exit, including a failure
        - ports.status, when there, is told each phase from preparing to closing, then finished with the stop, or failed with the error's code or type
        - returns { run, passing_tests, pass_rate, scored_tests, host_passing_tests, host_tests, client_builds, stop, seat_hours, pilot, working_days, time_to_all_pass_working_days, wall_hours, cpu_seconds, peak_rss_bytes, server_peak_rss_bytes, server_peak_cpu_percent, server_hit_memory_limit, peak_seats }
          the first three and client_builds being what the scorer reads; passing_tests and pass_rate count only the tests of SCORED_FILES, and the host count is host_passing_tests of host_tests
        - time_to_all_pass_working_days is None unless the stop is all_pass
        - when the spec names workflow_stamp, each verdict, the stop record and the result hold workflow_sha as the file said at that verdict, or None
        - server_hit_memory_limit is True once any reading says so, False when readings say not, and None when none could be read
        - when the spec names model_route, each verdict, the stop record and the result hold it as server_model_route
        - a figure that could not be read is None, never a guess

    Raises:
        - HarnessError for each cause named in errors, including NO_PROGRESS when a slice reports no seat hours and has not finished
        - HarnessError BAD_SPEC, before anything is made, when the spec holds no test of SCORED_FILES
    """
    check_spec( spec )
    test_ids     = list( spec[ "test_ids" ] )
    scored, host = split_tests( test_ids )
    if not scored: raise err.HarnessError( err.BAD_SPEC, f"run {spec[ 'run_id' ]}: the spec holds no test of {' or '.join( SCORED_FILES )}, so nothing would be scored" )
    status   = ports.status if hasattr( ports, "status" ) else run_status.NoStatus()
    try:
        result = _drive( spec, ports, status, test_ids, scored, host )
    except BaseException as error:
        status.phase( run_status.PHASE_FAILED, error=error.code if isinstance( error, err.HarnessError ) else type( error ).__name__ )
        raise
    status.phase( run_status.PHASE_FINISHED, stop=result[ "stop" ] )
    return result


def _within_limit( ports, started, now, pilot, measured, spec ):
    """Ensures: True while neither the pilot's guard nor the run's cap has been reached."""
    if pilot: return not measure.guard_reached( started, now, ports.clock.zone )
    return measured[ "working_days" ] < spec[ "cap_working_days" ]


def _may_review( spec, ports, started, now, pilot, measured ):
    """Ensures: True for an arm with a final review, a session that can ask, and time left."""
    return arms.SHAPES[ spec[ "arm" ] ][ "final_review" ] and hasattr( ports.session, "ask_final_review" ) and _within_limit( ports, started, now, pilot, measured, spec )


def _drive( spec, ports, status, test_ids, scored, host ):
    """Run the checked spec from worktree to stop, as run_one says, telling status each phase."""
    config   = arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )
    status.phase( run_status.PHASE_PREPARING )
    pilot    = spec[ "cap_working_days" ] is None
    limit    = measure.GUARD_WORKING_DAYS if pilot else spec[ "cap_working_days" ]
    config[ "start" ][ "deselect" ] = list( spec.get( "deselect", [] ) )
    path     = ports.worktree.create( spec[ "run_id" ], spec[ "server_commit" ], config[ "remove_paths" ], config[ "start" ] )
    check_worktree( spec, config, path, ports.worktree )
    handle   = ports.server.start( spec[ "run_id" ], path )
    closed   = False
    stopped  = False
    try:
        check_own_database( spec, handle, ports.server )
        ports.server.seed( handle )
        if hasattr( ports.tests, "prepare" ): ports.tests.prepare( path )    # the seat test port gives the seat account its tree
        ports.session.bind( path, handle )
        status.phase( run_status.PHASE_PROVING_ARM )
        arms.verify_arm( spec[ "arm" ], config, ports.session )
        seat_hours = 0.0
        slices     = 0
        started    = ports.clock.now()
        review     = None                                   # the state at the first all-pass, once the seat has been asked to review its code
        status.start_clock( started )
        peaks      = { "server_rss" : None, "server_cpu" : None, "seats" : 0, "limit_hit" : None }
        while True:
            remaining   = ( limit * measure.SECONDS_PER_DAY - measure.working_seconds( started, ports.clock.now(), ports.clock.zone ) ) / 3600
            slices     += 1
            status.phase( run_status.PHASE_WORKING, slice=slices )
            work        = ports.session.work( config, path, handle, remaining )
            seat_hours += work[ "seat_hours" ]
            status.phase( run_status.PHASE_TESTING, seat_hours=seat_hours )
            peaks[ "seats" ] = max( peaks[ "seats" ], work[ "seats" ] )
            if work[ "seat_hours" ] <= 0 and not work[ "finished" ]: raise err.HarnessError( err.NO_PROGRESS, f"run {spec[ 'run_id' ]}: a slice used no seat hours and did not finish" )
            outcome     = ports.tests.run( handle, path, test_ids )
            passing, host_passing = _verdict( spec, scored, host, outcome )
            status.update( tests=_counts( passing, scored, host_passing, host ) )
            if hasattr( ports.session, "note_result" ): ports.session.note_result( outcome.get( "summary", "" ) )    # the seat cannot run the tests
            slice_times = { key : outcome[ key ] for key in ( "report_sha256", "build_seconds", "test_seconds", "client_builds" ) if key in outcome }
            now         = ports.clock.now()
            sample      = ports.server.sample( handle )
            peaks[ "server_rss" ] = _peak( peaks[ "server_rss" ], sample, "mem_bytes" )
            peaks[ "server_cpu" ] = _peak( peaks[ "server_cpu" ], sample, "cpu_percent" )
            hit         = ports.server.hit_memory_limit( handle )
            if hit is not None: peaks[ "limit_hit" ] = bool( peaks[ "limit_hit" ] ) or hit
            used        = ports.meter.read()
            documents   = { "workflow_sha" : workflow_sha( spec[ "workflow_stamp" ] ) } if "workflow_stamp" in spec else {}
            if "model_route" in spec: documents[ "server_model_route" ] = spec[ "model_route" ]
            measured    = { "working_days" : measure.working_days( started, now, ports.clock.zone ), "wall_hours" : ( now - started ).total_seconds() / 3600,
                            "cpu_seconds" : used[ "cpu_seconds" ], "peak_rss_bytes" : used[ "peak_rss_bytes" ],
                            "server_peak_rss_bytes" : peaks[ "server_rss" ], "server_peak_cpu_percent" : peaks[ "server_cpu" ], "peak_seats" : peaks[ "seats" ],
                            "server_hit_memory_limit" : peaks[ "limit_hit" ] }
            ports.log.write( _record( spec, config, "verdict", model_id=spec[ "model_id" ], server_commit=spec[ "server_commit" ], seat_hours=seat_hours,
                                      passing_tests=passing, total_tests=len( scored ), host_passing_tests=host_passing, host_tests=len( host ), **slice_times, **documents, **measured ) )
            all_pass = passing == len( scored ) and host_passing == len( host )
            if review is not None and not all_pass: ports.session.review = ""    # a failing result must not follow words that say every test passes
            if all_pass:
                stop = STOP_ALL_PASS
            elif pilot and measure.guard_reached( started, now, ports.clock.zone ):
                stop = STOP_GUARD
            elif not pilot and measured[ "working_days" ] >= spec[ "cap_working_days" ]:
                stop = STOP_CAP
            elif work[ "finished" ]:
                stop = STOP_SESSION_ENDED
            else:
                continue
            if stop == STOP_ALL_PASS and review is None and _may_review( spec, ports, started, now, pilot, measured ) and ports.session.ask_final_review():
                review = { "ready_sha" : ports.session.last_ready, "commit" : ports.tests.keep_save_point(), "seat_hours" : seat_hours, "working_days" : measured[ "working_days" ] }
                ports.log.write( _record( spec, config, "before_final_review", passing_tests=passing, total_tests=len( scored ), host_passing_tests=host_passing,
                                          host_tests=len( host ), **review ) )
                continue
            # A slice can end on its clock before the review is committed; the tests then still pass on the saved code.
            if stop == STOP_ALL_PASS and review is not None and not work[ "finished" ] and ports.session.last_ready == review[ "ready_sha" ] and _within_limit( ports, started, now, pilot, measured, spec ):
                continue
            break
        ports.session.close()
        closed = True
        status.update( live_seats=0 )
        # Read now: stopping the seat account's processes also moves its transcripts away.
        secrets = { "secret_path_calls" : ports.session.find_secret_calls() } if hasattr( ports.session, "find_secret_calls" ) else {}
        lookups = { "lookups" : ports.session.count_lookups() } if hasattr( ports.session, "count_lookups" ) else {}    # the report only: the log is read blind
        if hasattr( ports.session, "find_route_reads" ): secrets[ "open_route_reads" ] = ports.session.find_route_reads()
        if hasattr( ports.tests, "finish" ):    # the seat test port; a port without the final run scores the last slice
            ports.tests.stop_seats()
            stopped = True
            status.phase( run_status.PHASE_FINAL_TESTING )
            outcome = ports.tests.finish( handle, path, test_ids )
            passing, host_passing = _verdict( spec, scored, host, outcome )
            status.update( tests=_counts( passing, scored, host_passing, host ) )
            if stop == STOP_ALL_PASS and ( passing != len( scored ) or host_passing != len( host ) ): stop = STOP_FINAL_NOT_ALL_PASS
            ports.log.write( _record( spec, config, "final", passing_tests=passing, total_tests=len( scored ), host_passing_tests=host_passing, host_tests=len( host ),
                                      report_sha256=outcome[ "report_sha256" ], build_seconds=outcome[ "build_seconds" ], test_seconds=outcome[ "test_seconds" ],
                                      **( { "commit" : ports.tests.last_tip } if review is not None else {} ) ) )
        to_pass = ( review or measured )[ "working_days" ] if stop == STOP_ALL_PASS else None    # the first all-pass, when a review followed it
        ports.log.write( _record( spec, config, "stop", stop=stop, seat_hours=seat_hours, pilot=pilot, time_to_all_pass_working_days=to_pass,
                                  working_zone=ports.clock.zone, notes=list( measure.NOTES ), **secrets, **documents, **measured ) )
        return { "run" : spec[ "run_id" ], "passing_tests" : passing, "pass_rate" : passing / len( scored ), "scored_tests" : len( scored ),
                 "host_passing_tests" : host_passing, "host_tests" : len( host ), "client_builds" : outcome[ "client_builds" ],
                 "stop" : stop, "seat_hours" : seat_hours, "pilot" : pilot, "time_to_all_pass_working_days" : to_pass, **documents, **lookups, **measured }
    finally:
        status.phase( run_status.PHASE_CLOSING )
        try:
            if not closed:
                ports.session.close()
                status.update( live_seats=0 )
            if not stopped and hasattr( ports.tests, "stop_seats" ): _stop_seats_after_failure( ports.tests )
        finally:
            ports.server.stop( handle )
