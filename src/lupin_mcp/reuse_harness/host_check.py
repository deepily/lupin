"""
The host check of the run harness: the host's tests against a tree holding only the host.

Plan round 3, "Before the freeze", asks for test_accounts.py and test_session.py to pass before the freeze.
They must pass against a run tree whose client folder holds the host and nothing else.
They had never been run against the current pages.
This script cuts that tree the way a run does and boots a run server and a throwaway database on it.
It seeds the sender account, runs the acceptance tests and keeps the verdicts of the host's tests alone.
It starts no session, so it spends no tokens.

The check is taken before the freeze, so the commit need not be on main. Run with no flag it only prints its plan.
Nothing starts until --execute is given.
"""
import argparse
import datetime
import json
import os

from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import driver
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import freeze
from lupin_mcp.reuse_harness import gitrepo
from lupin_mcp.reuse_harness import run as harness

HOST_TESTS   = ( f"{freeze.TEST_DIR}/test_accounts.py", f"{freeze.TEST_DIR}/test_session.py" )
NO_MODEL     = "none: the host check starts no session"
SUMMARY_FILE = "host-check.json"
EXIT_FAILED  = 1


def host_spec( git, commit, run_id ):
    """
    Build the spec of a host check: the host's test ids at the commit, and no session.

    Requires:
        - git has resolve and file_at, as GitRepo does; run_id is new under the data root

    Ensures:
        - server_commit is the full sha; test_ids are the tests of HOST_TESTS at that commit, in file order
        - the arm is the arm with the tools, which removes nothing from the tree; model_id says no session is started
        - the result passes run.check_spec

    Raises:
        - HarnessError NOT_FROZEN if the commit names nothing
        - HarnessError FEATURE_MAP if a host test file holds a Test class
        - HarnessError BAD_SPEC if the commit lacks a host test file, or the files hold no test
    """
    try:
        full = git.resolve( commit )
    except RuntimeError as error:
        raise err.HarnessError( err.NOT_FROZEN, f"{commit} names no commit: {error}" ) from error
    try:
        sources = { path : git.file_at( full, path ) for path in HOST_TESTS }
    except RuntimeError as error:
        raise err.HarnessError( err.BAD_SPEC, f"{full} lacks a host test file: {error}" ) from error
    tests = freeze.collect_tests( sources )
    spec  = { "run_id" : run_id, "arm" : arms.ARM_EVERYTHING, "model_id" : NO_MODEL, "server_commit" : full, "cap_working_days" : None, "test_ids" : list( tests ) }
    harness.check_spec( spec )
    return spec


def check( spec, ports ):
    """
    Cut the host-only tree, boot its server, seed it, run the tests and remove all of it.

    Requires:
        - spec is a host_spec; ports are the real ports of that run

    Ensures:
        - the tree is checked as a run checks it, so a client folder holding other than the host stops the check before a server starts
        - the server, the database and the worktree are removed on every exit
        - returns { url, commit, passing, total, failing } where failing lists the host test ids that did not pass

    Raises:
        - HarnessError CLIENT_NOT_HOST, DB_NOT_OWN or DB_NOT_FRESH from the run's own checks, or any HarnessError of a port
    """
    config = arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )
    path   = ports.worktree.create( spec[ "run_id" ], spec[ "server_commit" ], config[ "remove_paths" ], config[ "start" ] )
    try:
        harness.check_worktree( spec, config, path, ports.worktree )
        handle = ports.server.start( spec[ "run_id" ], path )
        try:
            harness.check_own_database( spec, handle, ports.server )
            ports.server.seed( handle )
            outcome = ports.boot_tests.run( handle, path, list( spec[ "test_ids" ] ) )
        finally:
            ports.server.stop( handle )
    finally:
        ports.worktree.remove( path )
    results = outcome[ "results" ]
    return { "url" : handle[ "url" ], "commit" : spec[ "server_commit" ], "passing" : sum( results.values() ), "total" : len( results ),
             "failing" : [ test_id for test_id in spec[ "test_ids" ] if not results[ test_id ] ] }


def plan_text( args ):
    """
    Describe what --execute would do, with the exact command.

    Ensures:
        - names the command, the container and database it creates and removes, the tests it keeps and the file it writes
        - starts nothing
    """
    root    = os.path.abspath( args.repo_root )
    command = ( f"cd {root} && LUPIN_ROOT={root} PYTHONPATH={root}/src {root}/.venv/bin/python -m lupin_mcp.reuse_harness.host_check "
                f"--repo-root {root} --data-root {os.path.abspath( args.data_root )} --commit {args.commit} --execute" )
    return "\n".join( [ "PLAN (nothing has been started):", f"  command  : {command}",
                        "  sessions : none, so no tokens are spent",
                        "  container: one run server and one throwaway database, created, seeded, queried by the acceptance tests and removed",
                        "  worktree : one, whose client folder holds only the host, removed at the end",
                        f"  verdicts : kept for {', '.join( HOST_TESTS )} only; the notifications tests fail on a host-only tree and are not read",
                        f"  writes   : {SUMMARY_FILE} in the run's folder under the data root" ] )


def parse( argv ):
    """Read the command line of the host check."""
    parser = argparse.ArgumentParser( prog="python -m lupin_mcp.reuse_harness.host_check", description="Run the host's acceptance tests against a tree that holds only the host." )
    parser.add_argument( "--repo-root", required=True )
    parser.add_argument( "--data-root", required=True )
    parser.add_argument( "--commit", required=True )
    parser.add_argument( "--execute", action="store_true", help="start the container; without it only the plan is printed" )
    return parser.parse_args( argv )


def main( argv, factory=driver.build_ports, environ=None, now=None ):
    """
    Print the plan, or with --execute run the check and write its summary.

    Requires:
        - with --execute: docker and the test-role database login are available

    Ensures:
        - returns 0 for the plan alone or when every host test passed, 1 when one failed, and 2 for a refusal, printing its code
        - each check has its own run id, from the time it started, so a second check never meets the first one's folder or tree
        - the summary is written as SUMMARY_FILE in the run's folder and printed

    Raises:
        - nothing for a HarnessError, which becomes exit code 2
    """
    args = parse( argv )
    if not args.execute:
        print( plan_text( args ) )
        return driver.EXIT_DONE
    moment = now or datetime.datetime.now( datetime.timezone.utc )
    run_id = "hostcheck-" + moment.strftime( "%Y%m%dt%H%M%S" )
    try:
        spec    = host_spec( gitrepo.GitRepo( args.repo_root ), args.commit, run_id )
        with open( os.path.join( args.repo_root, driver.COMPOSE_FILE ), encoding="utf-8" ) as f: image = driver.image_of( f.read() )
        summary = check( spec, factory( spec, args.repo_root, args.data_root, image, None, environ ) )
    except err.HarnessError as error:
        print( f"REFUSED {error}" )
        return driver.EXIT_REFUSED
    with open( os.path.join( driver.run_dir_of( args.data_root, spec ), SUMMARY_FILE ), "w", encoding="utf-8" ) as f: json.dump( summary, f, indent=2, sort_keys=True )
    print( json.dumps( summary, sort_keys=True ) )
    return driver.EXIT_DONE if not summary[ "failing" ] else EXIT_FAILED


if __name__ == "__main__":
    import sys
    raise SystemExit( main( sys.argv[ 1: ] ) )
