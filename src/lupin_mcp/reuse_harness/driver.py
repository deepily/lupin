"""
The driver of the run harness: build the ports of one run, run it or dry-run its arm.

It writes what the scorer reads.

A run lives in <data root>/<arm label>/<run id>/, so no folder name says which arm made it.
That folder holds the log, the junit reports
and result.json, which is the file the semantic scorer reads. The run id is chosen by the caller and must not name the arm.
"""
import argparse
import json
import os
import secrets
import types

import yaml

from cosa.config import app_timezone
from lupin_mcp import run_profile
from lupin_mcp.reuse_harness import acceptance
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import databases
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import freeze
from lupin_mcp.reuse_harness import gitrepo
from lupin_mcp.reuse_harness import hold
from lupin_mcp.reuse_harness import log
from lupin_mcp.reuse_harness import mcp_config
from lupin_mcp.reuse_harness import measure
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import seat_acceptance
from lupin_mcp.reuse_harness import seat_client
from lupin_mcp.reuse_harness import seat_fleet
from lupin_mcp.reuse_harness import seat_fleet_client
from lupin_mcp.reuse_harness import server
from lupin_mcp.reuse_harness import session
from lupin_mcp.reuse_harness import sheet_config
from lupin_mcp.reuse_harness import start_reds
from lupin_mcp.reuse_harness import status as run_status
from lupin_mcp.reuse_harness import stopping
from lupin_mcp.reuse_harness import worktree

COMPOSE_FILE   = "docker-compose.yml"
# A scored run needs its commit on main. Nothing is frozen yet (ruled 7 Dec), so an unscored run needs it on the clone's own HEAD.
SCORED_REF     = "main"
UNSCORED_REF   = "HEAD"
SERVER_SERVICE = "lupin-rest-test"
RESULT_FILE    = "result.json"
PROFILE_FILE   = "run-profile.json"
LAUNCHER       = "src/scripts/start-cc-with-tmux.sh"
SEAT_HOME      = "/home/lupin-seat"
# The two files every seat of a run starts with. Root owns them, in the wrapper's own folder; the sources leave out the user's.
SEAT_FILES     = { "settings_file" : "/usr/local/lib/reuse-seat/seat-settings.json", "mcp_file" : "/usr/local/lib/reuse-seat/seat-mcp.json", "setting_sources" : [ "project", "local" ] }
KEY_BYTES      = 48
TEST_ROOT      = "/mnt/lupin-data/reuse-experiment/test-trees"
EXIT_DONE      = 0
EXIT_REFUSED   = 2
EXIT_STOPPED   = 3


def image_of( compose_text, service=SERVER_SERVICE ):
    """
    Read the image the test server runs from the compose file.

    Requires:
        - compose_text is the text of docker-compose.yml

    Ensures:
        - returns the image of the named service

    Raises:
        - HarnessError BAD_SPEC if the service or its image is missing
    """
    found = ( yaml.safe_load( compose_text ).get( "services" ) or {} ).get( service, {} ).get( "image" )
    if not found: raise err.HarnessError( err.BAD_SPEC, f"{COMPOSE_FILE} names no image for {service}" )
    return found


def run_dir_of( data_root, spec ):
    """Return the folder of a run, named by the arm's label and the run id."""
    return os.path.join( data_root, arms.ARM_LABELS[ spec[ "arm" ] ], spec[ "run_id" ] )


def make_key():
    """Return a fresh sender key in the format the server's keys have."""
    return f"ck_live_{secrets.token_urlsafe( KEY_BYTES )}"


def make_password():
    """Return a fresh sign-in password for the run's account, which dies with the run's database."""
    return secrets.token_urlsafe( KEY_BYTES )


def local_sessions( spec, key, run_dir, repo_root, mcp_config, environ, status=None ):
    """Return the session port whose seats are this account's, for a machine without one."""
    return session.FleetSessions( spec[ "arm" ], spec[ "run_id" ], os.path.join( run_dir, PROFILE_FILE ), session.FleetLauncher( os.path.join( repo_root, LAUNCHER ) ),
                                  session.Sessions( key, mcp_config=mcp_config, environ=environ ), answer_sheet=spec.get( "answer_sheet" ), model_route=spec.get( "model_route" ),
                                  status=status )


def seat_sessions( spec, key, password, client, run_dir, status=None ):
    """
    Return the session port of a run whose seats are the seat account's.

    Ensures:
        - the profile goes to the folder the seat account can read and not write, named by the run id
        - the profile names the seat account's own tree and the two root-owned files its seats start with
        - the probes, the seats, the heads of the commits, the transcripts and the token figures all reach the seat account only through the client
        - token figures are read only when status writes a file
    """
    fleet = seat_fleet_client.SeatFleet( client, spec[ "run_id" ], key, password )
    usage = ( lambda session_id : client.usage( spec[ "run_id" ], session_id ) ) if isinstance( status, run_status.RunStatus ) else None
    return session.FleetSessions( spec[ "arm" ], spec[ "run_id" ], os.path.join( seat_fleet.PROFILE_ROOT, f"{spec[ 'run_id' ]}.json" ), fleet,
                                  seat_fleet_client.SeatProbes( client, spec[ "run_id" ] ), head=fleet.head, stamp=fleet.stamp, read_events=fleet.read_events,
                                  answer_sheet=spec.get( "answer_sheet" ), model_route=spec.get( "model_route" ), seat=SEAT_FILES,
                                  run_tree=f"{SEAT_HOME}/runs/{spec[ 'run_id' ]}/tree", status=status, usage=usage )


def build_ports( spec, repo_root, data_root, image, mcp_config=None, environ=None, zone=None, local_seats=False, status_dir=None ):
    """
    Build the real ports of one run.

    Requires:
        - spec passes check_spec; image names the server image; the test-role database login exists
        - zone is an IANA zone name, or None to read the `app timezone` key of the process configuration

    Ensures:
        - the run's folder exists and nothing else is created or started
        - one fresh sender key is shared by the server, the tests and the session, and appears nowhere on disk or in an argument
        - the environment gains a JWT secret for the run's server when it has none
        - the clock counts working days in zone
        - the session port starts the run's first seat as a real fleet seat (plan 3, section 13.2) under the launcher of repo_root;
          its run profile goes to PROFILE_FILE in the run's folder, outside every tree, and the arm is probed with headless sessions
        - the profile holds spec's answer_sheet when it has one
        - unless local_seats, the seats are the seat account's, started and probed through the wrapper, and the run's account has its own random password
        - with status_dir the ports hold a status port that writes <status_dir>/<run id>.json, shared with the session port

    Raises:
        - HarnessError DB_UNAVAILABLE if there is no test-role login
    """
    environ = dict( os.environ if environ is None else environ )
    if zone is None: zone = app_timezone.get_app_timezone( app_timezone.process_config_mgr( None ) )
    if not environ.get( "JWT_SECRET_KEY" ): environ[ "JWT_SECRET_KEY" ] = secrets.token_urlsafe( KEY_BYTES )
    run_dir = run_dir_of( data_root, spec )
    os.makedirs( os.path.join( run_dir, "reports" ) )
    key      = make_key()
    password = None if local_seats else make_password()
    client   = seat_client.SeatClient()
    config  = arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )
    removed = config[ "remove_paths" ]
    clock   = measure.Clock( zone )
    status  = run_status.NoStatus() if status_dir is None else run_status.RunStatus( status_dir, spec[ "run_id" ], config[ "arm_label" ], clock )
    return types.SimpleNamespace(
        status   = status,
        worktree = worktree.Worktrees( repo_root ),
        server   = server.Servers( databases.Databases( databases.maintenance_url() ), image, key, sender_password=password, environ=environ, model_route=spec.get( "model_route" ) ),
        session  = ( local_sessions( spec, key, run_dir, repo_root, mcp_config, environ, status ) if local_seats else seat_sessions( spec, key, password, client, run_dir, status ) ),
        tests    = seat_acceptance.SeatAcceptance( spec[ "server_commit" ], key, os.path.join( run_dir, "reports" ), client, spec[ "run_id" ], TEST_ROOT,
                                                   removed=removed, keep_records=arms.SHAPES[ spec[ "arm" ] ][ "tools" ] ),
        boot_tests = acceptance.Acceptance( spec[ "server_commit" ], key, os.path.join( run_dir, "reports" ), environ=environ, removed=removed ),
        meter    = measure.Meter(),
        clock    = clock,
        log      = log.RunLog( run_dir ) )


def execute( spec, ports, run_dir ):
    """
    Run one arm to its stop and write result.json beside the log.

    Requires:
        - run_dir is the run's folder and holds no result.json yet

    Ensures:
        - returns the result of run_one; result.json holds the same dict
        - a failed run writes no result.json

    Raises:
        - HarnessError from run_one
        - FileExistsError if the folder already holds a result
    """
    result = harness.run_one( spec, ports )
    with open( os.path.join( run_dir, RESULT_FILE ), "x", encoding="utf-8" ) as f: json.dump( result, f, indent=2, sort_keys=True )
    return result


def dry_run( spec, ports ):
    """
    Prove the arm switch without building anything.

    Cuts the tree, binds a session, probes the four surfaces and removes the tree.

    Requires:
        - spec passes check_spec; the ports are the run's own

    Ensures:
        - no server and no database are started
        - with seats of the seat account, its tree is made before the probes, and its processes are stopped and its leftovers moved aside at the end
        - the run profile the probes needed and the worktree are removed whether or not the proof holds
        - when stopping the seat account fails, the refusal also says what the proof gave
        - returns { surface : answered } as verify_arm does; for an arm with a crew also "yes" or "no: " and why, under crew_lookup where the arm
          has the tools, and under crew where it has none and the yes says that a crew member started and its lookup did not answer

    Raises:
        - HarnessError SURFACE_REACHABLE or SURFACE_MISSING from the arm proof
    """
    harness.check_spec( spec )
    config = arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )
    path   = ports.worktree.create( spec[ "run_id" ], spec[ "server_commit" ], config[ "remove_paths" ], config[ "start" ] )
    given  = False
    proof  = "was never reached"
    try:
        if hasattr( ports.tests, "prepare" ):    # the seat test port: the probes run in the seat account's own tree, as in a real run
            given = True
            ports.tests.prepare( path )
        ports.session.bind( path, { "url" : "http://127.0.0.1:0", "container" : harness.container_name( spec[ "run_id" ] ), "db_name" : harness.db_name( spec[ "run_id" ] ) } )
        answers = arms.verify_arm( spec[ "arm" ], config, ports.session )
        shape   = arms.SHAPES[ spec[ "arm" ] ]
        if ( shape[ "team" ] or shape[ "review" ] ) and hasattr( ports.session, "probe_crew" ):
            crew = ports.session.probe_crew( config )
            if crew is not None: answers[ "crew_lookup" if shape[ "tools" ] else "crew" ] = crew
        proof   = f"answered {answers}"
        return answers
    except Exception as error:
        proof = f"failed with {type( error ).__name__}: {error}"
        raise
    finally:
        try:
            if given: ports.tests.stop_seats()
        except err.HarnessError as stop_failure:
            raise err.HarnessError( stop_failure.code, f"{stop_failure.detail}; the arm proof {proof}" ) from stop_failure
        finally:
            try:
                if hasattr( ports.session, "discard_profile" ): ports.session.discard_profile()
            finally:
                ports.worktree.remove( path )


def parse( argv ):
    """Read the command line of the driver."""
    parser = argparse.ArgumentParser( prog="python -m lupin_mcp.reuse_harness", description="Run one arm of the reuse experiment." )
    parser.add_argument( "--repo-root", required=True )
    parser.add_argument( "--data-root", required=True )
    parser.add_argument( "--run-id", required=True )
    parser.add_argument( "--arm", required=True, choices=arms.ARMS )
    parser.add_argument( "--model-id", required=True )
    parser.add_argument( "--frozen-sha", required=True )
    cap = parser.add_mutually_exclusive_group( required=True )
    cap.add_argument( "--cap-working-days", type=float, help="the cap of a scored run, in working days of the clock whatever the number of seats" )
    cap.add_argument( "--pilot", action="store_true", help="the unscored pilot: no cap, stopped by the 10-working-day guard" )
    parser.add_argument( "--mcp-config" )
    parser.add_argument( "--status-dir", help="keep <run id>.json there, saying how the run is doing; it must exist" )
    parser.add_argument( "--hold-dir", help=f"keep a hold file there while the run or dry run lasts; on the test VM it is {hold.VM_FOLDER}" )
    parser.add_argument( "--keep-hold-on-failure", action="store_true", help="leave the hold file of a run that failed or was stopped, for the cleanup that harness-run starts after it" )
    parser.add_argument( "--workflow-stamp", help="the file push-repo wrote beside the workflow documents; its commit is recorded at each verdict" )
    parser.add_argument( "--sheet-config", help="the answer sheet settings both arms of a pair share; without it the run answers from no sheet" )
    parser.add_argument( "--sheet-freeze", help="the answer sheet freeze point of this run; it replaces any the sheet config names" )
    parser.add_argument( "--start-reds", help="the list start_reds measured at the frozen sha; a run is refused without it, a dry run needs none" )
    parser.add_argument( "--model-route", choices=run_profile.MODEL_ROUTES, default=run_profile.MODEL_ROUTES[ 0 ],
                         help="how the run's server calls a model; only vertex gives its container the Vertex variables, and seats are not moved" )
    parser.add_argument( "--require-metadata-blocked", action="store_true", help="refuse the run unless a container on its network cannot reach the metadata server; harness-run always sets it" )
    parser.add_argument( "--local-seats", action="store_true", help="start the seats as this account, for a machine with no seat account; the test VM never uses it" )
    parser.add_argument( "--dry-run", action="store_true" )
    return parser.parse_args( argv )


def main( argv, factory=build_ports, environ=None ):
    """
    Run or dry-run one arm from the command line.

    Requires:
        - argv holds the arguments of parse

    Ensures:
        - returns 0 for a run that reached a stop or a dry run that proved the arm, and 2 for a refusal, printing its code
        - returns 3 for a run stopped by SIGINT or SIGTERM, after its own cleanup has run; a second signal does not cut that cleanup short
        - a dry run prints the answers per surface and whether a container on the run's network reaches the VM's metadata server; a run prints its result
        - a scored run needs its commit on main; a pilot or a dry run needs it on the clone's own HEAD, and a clone with no main is refused with NOT_FROZEN
        - the run's profile, records and result name the model route; vertex is refused with exit 2 before anything is made
        - with --require-metadata-blocked a run starts only when a probe container on its network cannot reach the metadata server
        - without --mcp-config the sessions get the file mcp_config.write_config puts in the data root, whichever the arm
        - with --workflow-stamp the run's records hold the stamped commit; with --sheet-config the run profile holds the answer_sheet key
        - a stamp with no commit, or a sheet config sheet_config.load refuses, exits 2 before anything is made
        - with --hold-dir a hold file named by the run id is there from before the ports are built until the run or dry run ends; with --keep-hold-on-failure it stays after one that failed or was stopped
        - with --status-dir the run writes its status file there; a dry run writes none

    Raises:
        - nothing for a HarnessError, which becomes exit code 2
    """
    args = parse( argv )
    try:
        git     = gitrepo.GitRepo( args.repo_root )
        spec    = freeze.build_spec( git, args.run_id, args.arm, args.model_id, args.frozen_sha, None if args.pilot else args.cap_working_days,
                                  main_ref=UNSCORED_REF if args.pilot or args.dry_run else SCORED_REF )
        with open( os.path.join( args.repo_root, COMPOSE_FILE ), encoding="utf-8" ) as f: image = image_of( f.read() )
        if not args.dry_run:
            if not args.start_reds: raise err.HarnessError( err.NO_START_REDS, "a run needs --start-reds, the list start_reds measured at the frozen sha" )
            spec[ "deselect" ] = start_reds.load( args.start_reds, spec[ "server_commit" ] )
        if args.workflow_stamp:
            if harness.workflow_sha( args.workflow_stamp ) is None: raise err.HarnessError( err.BAD_SPEC, f"no commit in the workflow stamp {args.workflow_stamp}" )
            spec[ "workflow_stamp" ] = args.workflow_stamp
        if args.model_route in run_profile.REFUSED_ROUTES:
            raise err.HarnessError( err.BAD_SPEC, f"model route {args.model_route} is refused: {run_profile.REFUSED_ROUTES[ args.model_route ]}" )
        spec[ "model_route" ] = args.model_route
        if args.sheet_freeze and not args.sheet_config: raise err.HarnessError( err.BAD_SPEC, "--sheet-freeze needs --sheet-config" )
        if args.sheet_config:
            label = arms.build_session_config( args.arm, args.model_id )[ "arm_label" ]
            spec[ "answer_sheet" ] = sheet_config.load( args.sheet_config, args.repo_root, label, freeze=args.sheet_freeze )
        servers = args.mcp_config or mcp_config.write_config( args.repo_root, args.data_root, environ )
        with stopping.stops_once(), hold.held( args.hold_dir, args.run_id, keep_on_failure=args.keep_hold_on_failure ):
            options = {}
            if args.local_seats: options[ "local_seats" ] = True
            if args.status_dir and not args.dry_run: options[ "status_dir" ] = args.status_dir
            ports   = factory( spec, args.repo_root, args.data_root, image, servers, environ, **options )
            if args.dry_run: outcome = { **dry_run( spec, ports ), "metadata_server_reachable": ports.server.reaches_metadata( args.run_id ) }
            else:
                # Only a container that answered and could not connect is proof. No answer is not.
                if args.require_metadata_blocked and ports.server.reaches_metadata( args.run_id ) is not False:
                    raise err.HarnessError( err.METADATA_OPEN, "a container on the run's network was not shown to be cut off from the metadata server; run harness-provision again" )
                outcome = execute( spec, ports, run_dir_of( args.data_root, spec ) )
    except err.HarnessError as error:
        print( f"REFUSED {error}" )
        return EXIT_REFUSED
    except KeyboardInterrupt as stop:
        print( f"STOPPED by {stop or 'SIGINT'}" )
        return EXIT_STOPPED
    print( json.dumps( outcome, sort_keys=True ) )
    return EXIT_DONE
