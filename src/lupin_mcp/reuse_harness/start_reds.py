"""
Measure the unit tests a run's starting tree reddens, and write the run's deselect list.

The start tree removes the client, the records and, in one arm, the reuse tools. Tests of those parts then fail for every seat.
The list is measured, never typed. The unit tier runs twice in each arm's start tree.
Then the files of the tests that were red there run twice in a plain tree at the same commit.
A test is listed when it fails in an arm on both runs and passes in that plain tree on both.
So a test that is flaky in a start tree never makes the list.
The plain tree never runs the whole tier, so a test that fails only in a full plain run could now be listed.
The union over the arms is listed, so every arm leaves out the same tests.

Run it with: python -m lupin_mcp.reuse_harness.start_reds --repo-root <checkout> --data-root <folder> --frozen-sha <sha>
"""
import argparse
import json
import os
import sys
import xml.etree.ElementTree as ElementTree

from cosa.repo.doc_lint import pool_builder
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import commands
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import start_tree
from lupin_mcp.reuse_harness import worktree

RUNNER       = "src/tests/run-unit-tests.sh"
TIER_TIMEOUT = 3600
ROOT_TOKEN   = "<ROOT>"
RUNS         = 2

# The causes, in the order their paths are put back. A test that turns green at a step is counted under it.
CAUSES = ( ( "client",  ( worktree.CLIENT_ROOT, ) + start_tree.CLIENT_PATHS ),
           ( "records", start_tree.RECORD_PATHS ),
           ( "harness", start_tree.EXPERIMENT_PATHS ),
           ( "tools",   arms.NO_TOOLS_PATHS ) )
OTHER  = "other"


def list_path( data_root, sha ):
    """Return the path of the list measured at a commit."""
    return os.path.join( data_root, f"start-reds-{sha}.json" )


def node_id( case ):
    """
    Return the pytest node id of one testcase element of an xunit1 report.

    Requires:
        - case has the attributes file, classname and name, as pytest writes them with junit_family=xunit1

    Ensures:
        - returns the file, then each test class, then the name, joined by "::"
    """
    path, classname, name = case.get( "file" ), case.get( "classname" ) or "", case.get( "name" )
    module = path.removesuffix( ".py" ).replace( "/", "." )
    rest   = classname[ len( module ): ].strip( "." ) if classname.startswith( module ) else ""
    return "::".join( [ path, *( rest.split( "." ) if rest else [] ), name ] )


def red_ids( xml_text, tree ):
    """
    Return the ids of the tests an xunit1 report shows failing or erroring.

    Requires:
        - tree is the absolute path of the tree the report came from

    Ensures:
        - each id has the tree's path replaced by ROOT_TOKEN, so two trees give one test one id

    Raises:
        - HarnessError TESTS_NOT_RUN when a module failed to import, since no node id can leave it out
    """
    found = set()
    for case in ElementTree.fromstring( xml_text ).iter( "testcase" ):
        if not any( child.tag in ( "failure", "error" ) for child in case ): continue
        if not case.get( "file" ): raise err.HarnessError( err.TESTS_NOT_RUN, f"{case.get( 'name' )!r} failed to import in {tree}" )
        found.add( node_id( case ).replace( tree, ROOT_TOKEN ) )
    return found


def run_tier( tree, report, runner=commands.run_command, environ=None ):
    """
    Run the unit tier of one tree and return the ids that are red.

    Requires:
        - tree holds the runner and a provisioned venv; report is a path outside it

    Raises:
        - HarnessError TESTS_NOT_RUN when the runner did not finish with a pass or fail code, or wrote no report
    """
    env = dict( os.environ if environ is None else environ, LUPIN_ROOT=tree, PYTHONPATH=f"{tree}/src", PYTHON=f"{tree}/.venv/bin/python" )
    return reported_reds( [ os.path.join( tree, RUNNER ) ], tree, report, env, runner, "the unit tier of" )


def reported_reds( command, tree, report, env, runner, what ):
    """
    Run one test command in a tree and return the ids its report shows red.

    Requires:
        - command is the argv up to the report options; what names the run in the refusal, before the tree

    Ensures:
        - a report already at the path is removed first, so an old one is never read

    Raises:
        - HarnessError TESTS_NOT_RUN when the command did not finish with a pass or fail code, or wrote no report
    """
    if os.path.exists( report ): os.remove( report )
    argv = [ *command, "-q", "-p", "no:cacheprovider", "-o", "junit_family=xunit1", f"--junitxml={report}" ]
    code, output = runner( argv, env=env, cwd=tree, timeout=TIER_TIMEOUT )
    if code not in ( 0, 1 ) or not os.path.isfile( report ):
        raise err.HarnessError( err.TESTS_NOT_RUN, f"{what} {tree} ended with {code}: {output[ -500: ]}" )
    with open( report, encoding="utf-8" ) as f: return red_ids( f.read(), tree )


def settled( arm_runs, control_runs ):
    """
    Choose the tests to leave out.

    Requires:
        - arm_runs maps an arm to the red sets of its runs; control_runs holds one red set for each run of the plain tree

    Ensures:
        - returns ( listed, unsettled ): listed ids are red in every run of some arm and in no control run
        - unsettled ids are the other ids red in an arm and in no control run; both lists are sorted
    """
    control = set().union( *control_runs )
    steady  = set().union( *[ set.intersection( *runs ) for runs in arm_runs.values() ] )
    seen    = set().union( *[ set().union( *runs ) for runs in arm_runs.values() ] )
    return sorted( steady - control ), sorted( seen - control - steady )


def restore( tree, sha, entries ):
    """
    Put back, from a commit, every tracked file under some entry.

    Ensures:
        - does nothing when no file of the commit falls under an entry
    """
    tracked = pool_builder.run_git( tree, [ "ls-tree", "-r", "-z", "--name-only", sha ] ).decode( "utf-8" ).split( "\0" )[ :-1 ]
    files   = start_tree.removed_paths( tracked, entries, () )
    if files: pool_builder.run_git( tree, [ "--literal-pathspecs", "checkout", "-q", sha, "--", *files ] )


def causes_of( ids, trees, sha, report, run_ids, put_back=restore ):
    """
    Count the listed tests by the removed part that each one needs.

    Requires:
        - trees maps each arm to its start tree; run_ids( tree, report, ids ) returns the ids still red among ids

    Ensures:
        - in each tree the removed parts of each cause are put back one at a time, and a test that turns green is counted under that part
        - a test counted in one arm is not counted again; one that no part turns green is counted under "other"
        - the counts add up to the number of ids
        - the trees are changed
    """
    counts = { name : 0 for name, _ in CAUSES }
    left   = set( ids )
    for tree in trees.values():
        red = run_ids( tree, report, left ) if left else set()
        for name, entries in CAUSES:
            if not red: break
            put_back( tree, sha, entries )
            still = run_ids( tree, report, red )
            counts[ name ] += len( red - still )
            left -= red - still
            red = still
    counts[ OTHER ] = len( left )
    return counts


def run_some( tree, report, ids, runner=commands.run_command, environ=None ):
    """
    Run only the files of the given ids in a tree and return the ids still red.

    Raises:
        - HarnessError TESTS_NOT_RUN when pytest did not finish with a pass or fail code, or wrote no report
    """
    env   = dict( os.environ if environ is None else environ, LUPIN_ROOT=tree, PYTHONPATH=f"{tree}/src" )
    env.setdefault( "LUPIN_UNIT_NETWORK", "block" )    # as the tier's runner sets it
    files = sorted( { name.split( "::", 1 )[ 0 ] for name in ids if os.path.isfile( os.path.join( tree, name.split( "::", 1 )[ 0 ] ) ) } )
    command = [ f"{tree}/.venv/bin/python", "-m", "pytest", *files, "-n", "4" ]
    return reported_reds( command, tree, report, env, runner, "the rerun in" ) & set( ids )


def measure( trees_port, sha, data_root, tier=run_tier, count=causes_of, rerun=run_some ):
    """
    Cut the trees, run the unit tier in the start trees and write the list of the commit.

    Requires:
        - trees_port is a worktree.Worktrees of the checkout; sha is a full commit sha; data_root is a folder

    Ensures:
        - one start tree per arm of FIRST_PAIR is cut, and the unit tier runs twice in each; the crew arm has the tree of nothing, and the other two that of everything
        - the files of every test red in any of those runs then run twice in a plain tree; with none red, no plain tree is cut
        - a test that fails only in a full plain run could be listed, since the plain tree runs only those files
        - writes list_path( data_root, sha ) with frozen_sha, ids, counts by cause, per_arm and the unsettled ids, and returns that dict
        - per_arm counts, by arm label, the listed ids red on every run of that arm
        - every tree it cut is removed, on every exit

    Raises:
        - HarnessError from the worktree port or the runner
    """
    os.makedirs( data_root, exist_ok=True )
    report = os.path.join( data_root, "start-reds-report.xml" )
    cut    = []
    try:
        trees, arm_runs = {}, {}
        for arm in arms.FIRST_PAIR:
            trees[ arm ] = trees_port.create( f"start-reds-{arms.ARM_LABELS[ arm ]}", sha, **arms.start_of( arm ) )
            cut.append( trees[ arm ] )
            arm_runs[ arm ] = [ tier( trees[ arm ], report ) for _ in range( RUNS ) ]
        red          = sorted( set().union( *[ one for runs in arm_runs.values() for one in runs ] ) )
        control_runs = [ set() ] * RUNS
        if red:
            control = trees_port.create_plain( "start-reds-control", sha )
            cut.append( control )
            control_runs = [ rerun( control, report, red ) for _ in range( RUNS ) ]
        ids, unsettled = settled( arm_runs, control_runs )
        per_arm = { arms.ARM_LABELS[ arm ] : len( set.intersection( *runs ).intersection( ids ) ) for arm, runs in arm_runs.items() }
        found = { "frozen_sha" : sha, "ids" : ids, "per_arm" : per_arm, "counts" : count( ids, trees, sha, report, rerun ), "unsettled" : unsettled }
    finally:
        for path in cut: trees_port.remove( path )
    with open( list_path( data_root, sha ), "w", encoding="utf-8" ) as f: json.dump( found, f, indent=2, sort_keys=True )
    return found


def load( path, sha ):
    """
    Read a list and return its ids.

    Raises:
        - HarnessError NO_START_REDS when the file is missing or unreadable, or was measured at another commit
    """
    try:
        with open( path, encoding="utf-8" ) as f: found = json.load( f )
        frozen, ids = found[ "frozen_sha" ], found[ "ids" ]
    except ( OSError, ValueError, KeyError, TypeError ) as error:
        raise err.HarnessError( err.NO_START_REDS, f"{path} is not a list of start reds: {error}" ) from error
    if frozen != sha: raise err.HarnessError( err.NO_START_REDS, f"{path} was measured at {frozen}, not at {sha}" )
    return list( ids )


def main( argv, factory=worktree.Worktrees, run=measure ):
    """
    Measure the list from the command line.

    Ensures:
        - returns 0 and prints the counts, or 2 for a refusal, printing its code
    """
    parser = argparse.ArgumentParser( prog="python -m lupin_mcp.reuse_harness.start_reds", description="Measure the unit tests the start trees redden." )
    for flag in ( "--repo-root", "--data-root", "--frozen-sha" ): parser.add_argument( flag, required=True )
    args = parser.parse_args( argv )
    try:
        found = run( factory( args.repo_root ), args.frozen_sha, args.data_root )
    except err.HarnessError as error:
        print( f"REFUSED {error}" )
        return 2
    print( json.dumps( { "counts" : found[ "counts" ], "per_arm" : found[ "per_arm" ], "listed" : len( found[ "ids" ] ), "list" : list_path( args.data_root, args.frozen_sha ),
                         "unsettled" : len( found[ "unsettled" ] ) }, sort_keys=True ) )
    return 0


if __name__ == "__main__":
    raise SystemExit( main( sys.argv[ 1: ] ) )
