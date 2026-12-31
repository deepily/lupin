"""
Unit tests of the measured list of start reds.

They cover what is listed, how it is counted, and how a run's tree leaves it out.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import start_reds
from lupin_mcp.reuse_harness import start_tree
from lupin_mcp.reuse_harness import worktree
from tests import start_state_deselect

SHA  = "a" * 40
ROOT = pathlib.Path( cu.get_project_root() )


def report( *cases ):
    """Return an xunit1 report of ( file, classname, name, tag ) cases; a tag of None is a pass."""
    body = "".join( f'<testcase file="{f}" classname="{c}" name="{n}">{"" if t is None else f"<{t}/>"}</testcase>' if f else f'<testcase classname="{c}" name="{n}"><error/></testcase>'
                    for f, c, n, t in cases )
    return f"<testsuites><testsuite>{body}</testsuite></testsuites>"


def code_of( call ):
    """Return the code of the HarnessError a call raises."""
    with pytest.raises( err.HarnessError ) as caught: call()
    return caught.value.code


def git( path, *args ):
    """Run git in a folder and return its output."""
    return subprocess.run( [ "git", "-C", str( path ), "-c", "user.name=t", "-c", "user.email=t@t", *args ], capture_output=True, text=True, check=True ).stdout


def test_a_node_id_is_the_file_each_class_and_the_name():
    xml = report( ( "src/tests/unit/test_a.py", "src.tests.unit.test_a", "test_x[1]", "failure" ),
                  ( "src/tests/unit/test_a.py", "src.tests.unit.test_a.Outer.Inner", "test_y", "error" ),
                  ( "src/tests/unit/test_a.py", "elsewhere", "test_z", "failure" ),
                  ( "src/tests/unit/test_a.py", "src.tests.unit.test_a", "test_passes", None ) )
    assert start_reds.red_ids( xml, "/tree" ) == { "src/tests/unit/test_a.py::test_x[1]", "src/tests/unit/test_a.py::Outer::Inner::test_y", "src/tests/unit/test_a.py::test_z" }


def test_an_id_that_holds_the_tree_path_is_the_same_in_two_trees():
    one = start_reds.red_ids( report( ( "src/t.py", "src.t", "test_x[/a/tree/f]", "failure" ) ), "/a/tree" )
    two = start_reds.red_ids( report( ( "src/t.py", "src.t", "test_x[/b/tree/f]", "failure" ) ), "/b/tree" )
    assert one == two == { "src/t.py::test_x[<ROOT>/f]" }


def test_a_module_that_failed_to_import_stops_the_measurement():
    assert code_of( lambda: start_reds.red_ids( report( ( None, "", "src.tests.unit.test_b", "error" ) ), "/tree" ) ) == err.TESTS_NOT_RUN


def test_a_flaky_test_and_a_control_red_never_make_the_list():
    steady, flaky, control_red, other_arm = "f::steady", "f::flaky", "f::control_red", "f::other_arm"
    arm_runs = { "one" : [ { steady, flaky, control_red }, { steady, control_red } ], "two" : [ { other_arm }, { other_arm } ] }
    assert start_reds.settled( arm_runs, [ set(), { control_red } ] ) == ( [ other_arm, steady ], [ flaky ] )


class Runner:
    """Stands in for the command runner: writes the report it was given and returns the code."""

    def __init__( self, xml, code=1 ):
        self.xml, self.code, self.calls = xml, code, []

    def __call__( self, argv, env=None, cwd=None, timeout=None ):
        self.calls.append( ( argv, env, cwd ) )
        target = next( a for a in argv if a.startswith( "--junitxml=" ) ).split( "=", 1 )[ 1 ]
        if self.xml is not None: pathlib.Path( target ).write_text( self.xml )
        return self.code, "out"


def test_the_tier_runs_in_its_own_tree_and_a_stale_report_is_not_read( tmp_path ):
    out = tmp_path / "r.xml"; out.write_text( "stale" )
    runner = Runner( report( ( "src/t.py", "src.t", "test_x", "failure" ) ) )
    assert start_reds.run_tier( "/tree", str( out ), runner=runner, environ={} ) == { "src/t.py::test_x" }
    argv, env, cwd = runner.calls[ 0 ]
    assert argv[ 0 ] == "/tree/src/tests/run-unit-tests.sh" and cwd == "/tree"
    assert env == { "LUPIN_ROOT" : "/tree", "PYTHONPATH" : "/tree/src", "PYTHON" : "/tree/.venv/bin/python" }


@pytest.mark.parametrize( "xml, code", [ ( None, 1 ), ( report(), 2 ) ] )
def test_a_tier_that_did_not_finish_is_refused( tmp_path, xml, code ):
    out = tmp_path / "r.xml"; out.write_text( "stale" )
    assert code_of( lambda: start_reds.run_tier( "/tree", str( out ), runner=Runner( xml, code ), environ={} ) ) == err.TESTS_NOT_RUN
    assert code_of( lambda: start_reds.run_some( str( tmp_path ), str( out ), { "a.py::t" }, runner=Runner( xml, code ), environ={} ) ) == err.TESTS_NOT_RUN


def test_a_rerun_takes_only_the_files_that_exist_and_only_the_asked_ids( tmp_path ):
    ( tmp_path / "a.py" ).write_text( "" )
    runner = Runner( report( ( "a.py", "a", "test_x", "failure" ), ( "a.py", "a", "test_unasked", "failure" ) ) )
    got = start_reds.run_some( str( tmp_path ), str( tmp_path / "r.xml" ), { "a.py::test_x", "a.py::test_y", "gone.py::test_z" }, runner=runner, environ={} )
    argv = runner.calls[ 0 ][ 0 ]
    assert got == { "a.py::test_x" } and argv[ 3 ] == "a.py" and "gone.py" not in argv
    assert runner.calls[ 0 ][ 1 ][ "LUPIN_UNIT_NETWORK" ] == "block"


def test_restore_puts_back_the_files_under_an_entry_and_nothing_else( tmp_path ):
    git( tmp_path, "init", "-q" )
    for name in ( "client/a.js", "records/[x].md" ):
        target = tmp_path / name; target.parent.mkdir( exist_ok=True ); target.write_text( name )
    git( tmp_path, "add", "-A" ); git( tmp_path, "commit", "-qm", "c" )
    sha = git( tmp_path, "rev-parse", "HEAD" ).strip()
    shutil.rmtree( tmp_path / "client" ); shutil.rmtree( tmp_path / "records" )
    start_reds.restore( str( tmp_path ), sha, ( "nothing-here", ) )
    assert not ( tmp_path / "client" ).exists()
    start_reds.restore( str( tmp_path ), sha, ( "records", ) )
    assert ( tmp_path / "records" / "[x].md" ).read_text() == "records/[x].md" and not ( tmp_path / "client" ).exists()


def test_each_listed_test_is_counted_under_the_first_part_that_turns_it_green():
    # A test goes green once its part is back; "stuck" never does; "two" is red only in the second tree.
    needs = { "c" : "src/lupin_app/static", "r" : "TODO.md", "h" : start_tree.EXPERIMENT_PATHS[ 0 ], "t" : arms.SKILL_PATH, "stuck" : "never", "two" : "TODO.md" }
    back  = {}
    def put_back( tree, sha, entries ): back.setdefault( tree, set() ).update( entries )
    def run_ids( tree, report_path, ids ):
        only = { "two" : "second" }
        return { i for i in ids if only.get( i, tree ) == tree and needs[ i ] not in back.get( tree, set() ) }
    got = start_reds.causes_of( list( needs ), { "a" : "first", "b" : "second" }, SHA, "r", run_ids, put_back=put_back )
    assert got == { "client" : 1, "records" : 2, "harness" : 1, "tools" : 1, "other" : 1 } and sum( got.values() ) == len( needs )


def test_counting_an_empty_list_runs_nothing():
    def never( *args ): raise AssertionError( "ran" )
    assert start_reds.causes_of( [], { "a" : "t" }, SHA, "r", never, put_back=never ) == { "client" : 0, "records" : 0, "harness" : 0, "tools" : 0, "other" : 0 }


class Trees:
    """A worktree port that records what was cut and removed."""

    def __init__( self ): self.cut, self.removed, self.plain = [], [], []

    def create_plain( self, run_id, sha ): self.plain.append( run_id ); return run_id

    def create( self, run_id, sha, remove_paths, start ): self.cut.append( ( run_id, remove_paths ) ); return run_id

    def remove( self, path ): self.removed.append( path )


def test_the_measurement_runs_each_tree_twice_and_writes_the_list_of_the_commit( tmp_path ):
    trees, runs = Trees(), []
    def tier( tree, report_path ):
        runs.append( tree )
        return { "f::shared" } if tree.endswith( arms.ARM_LABELS[ arms.ARM_EVERYTHING ] ) else { "f::shared", "f::second" }
    def rerun( tree, report_path, ids ):
        runs.append( ( tree, tuple( ids ) ) )
        return set()
    got = start_reds.measure( trees, SHA, str( tmp_path / "data" ), tier=tier, count=lambda ids, *rest: { "other" : len( ids ) }, rerun=rerun )
    first, second = ( arms.ARM_LABELS[ arm ] for arm in arms.FIRST_PAIR )
    assert got == { "frozen_sha" : SHA, "ids" : [ "f::second", "f::shared" ], "per_arm" : { first : 1, second : 2 }, "counts" : { "other" : 2 }, "unsettled" : [] }
    assert json.loads( pathlib.Path( start_reds.list_path( str( tmp_path / "data" ), SHA ) ).read_text() ) == got
    arm_trees = [ f"start-reds-{arms.ARM_LABELS[ arm ]}" for arm in arms.FIRST_PAIR ]
    assert runs == [ name for name in arm_trees for _ in range( 2 ) ] + [ ( "start-reds-control", ( "f::second", "f::shared" ) ) ] * 2
    assert trees.removed == [ *arm_trees, "start-reds-control" ]
    assert [ remove for _, remove in trees.cut ] == [ arms.start_of( arm )[ "remove_paths" ] for arm in arms.FIRST_PAIR ]


def test_the_trees_are_removed_when_a_run_fails( tmp_path ):
    trees = Trees()
    def tier( tree, report_path ): raise err.HarnessError( err.TESTS_NOT_RUN, "x" )
    assert code_of( lambda: start_reds.measure( trees, SHA, str( tmp_path ), tier=tier ) ) == err.TESTS_NOT_RUN
    assert trees.removed == [ f"start-reds-{arms.ARM_LABELS[ arms.FIRST_PAIR[ 0 ] ]}" ] and trees.plain == []


def test_a_test_that_fails_in_the_plain_tree_too_is_left_out( tmp_path ):
    got = start_reds.measure( Trees(), SHA, str( tmp_path ), tier=lambda tree, path: { "f::theirs", "f::broken" },
                              count=lambda ids, *rest: {}, rerun=lambda tree, path, ids: { "f::broken" } )
    assert got[ "ids" ] == [ "f::theirs" ]


def test_with_nothing_red_in_the_start_trees_no_plain_tree_is_cut( tmp_path ):
    trees = Trees()
    got   = start_reds.measure( trees, SHA, str( tmp_path ), tier=lambda tree, path: set(), count=lambda ids, *rest: {}, rerun=None )
    assert got[ "ids" ] == [] and trees.plain == []


@pytest.mark.parametrize( "text", [ None, "{", '{"ids": []}', "[]", json.dumps( { "frozen_sha" : "b" * 40, "ids" : [] } ) ] )
def test_a_list_that_is_missing_broken_or_of_another_commit_is_refused( tmp_path, text ):
    path = tmp_path / "l.json"
    if text is not None: path.write_text( text )
    assert code_of( lambda: start_reds.load( str( path ), SHA ) ) == err.NO_START_REDS


def test_the_list_of_the_commit_loads( tmp_path ):
    path = tmp_path / "l.json"; path.write_text( json.dumps( { "frozen_sha" : SHA, "ids" : [ "f::t" ] } ) )
    assert start_reds.load( str( path ), SHA ) == [ "f::t" ]


def test_main_prints_the_counts_or_the_refusal( tmp_path, capsys ):
    argv = [ "--repo-root", "/r", "--data-root", str( tmp_path ), "--frozen-sha", SHA ]
    found = { "counts" : { "client" : 1 }, "per_arm" : { "x" : 1 }, "ids" : [ "a" ], "unsettled" : [] }
    assert start_reds.main( argv, factory=lambda root: root, run=lambda trees, sha, data: found ) == 0
    assert json.loads( capsys.readouterr().out ) == { "counts" : { "client" : 1 }, "per_arm" : { "x" : 1 }, "listed" : 1, "list" : start_reds.list_path( str( tmp_path ), SHA ), "unsettled" : 0 }
    def refuse( *args ): raise err.HarnessError( err.TESTS_NOT_RUN, "x" )
    assert start_reds.main( argv, factory=lambda root: root, run=refuse ) == 2 and capsys.readouterr().out.startswith( "REFUSED TESTS_NOT_RUN" )


def planted_tree( tmp_path ):
    """Make a tree with the real conftest, a test of a removed file and a passing test beside it."""
    tree = tmp_path / "tree"; tests = tree / "src" / "tests"; tests.mkdir( parents=True )
    shutil.copy( ROOT / "src" / "conftest.py", tree / "src" / "conftest.py" )
    for name in ( "start_state_deselect.py", "worktree_tree_guard.py" ): shutil.copy( ROOT / "src" / "tests" / name, tests / name )
    ( tree / "pytest.ini" ).write_text( "[pytest]\n" )
    ( tests / "test_planted.py" ).write_text( "import os\n\ndef test_reads_a_removed_file():\n    assert os.path.exists( 'removed-subject.txt' )\n\ndef test_beside_it_passes():\n    pass\n" )
    return tree


@pytest.mark.parametrize( "arm", arms.ARMS )
def test_in_every_arm_the_listed_planted_test_is_left_out_and_the_one_beside_it_runs( tmp_path, arm ):
    tree = planted_tree( tmp_path )
    start = arms.start_of( arm )[ "start" ]
    start[ "deselect" ] = [ "src/tests/test_planted.py::test_reads_a_removed_file" ]
    worktree.Worktrees( str( tree ) )._write( str( tree ), start_tree.DESELECTED_FILE, "".join( f"{n}\n" for n in start[ "deselect" ] ).encode( "utf-8" ) )
    env = dict( os.environ, LUPIN_ROOT=str( tree ), PYTHONPATH=f"{tree}/src{os.pathsep}{ROOT}/src" )
    done = subprocess.run( [ sys.executable, "-m", "pytest", "src/tests/test_planted.py", "-v", "-p", "no:cacheprovider" ], cwd=tree, env=env, capture_output=True, text=True )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "test_beside_it_passes PASSED" in done.stdout and "1 passed, 1 deselected" in done.stdout and "test_reads_a_removed_file" not in done.stdout


class Items:
    """A stand-in for the config and hook that leave_out is given."""

    def __init__( self, root ):
        self.rootpath, self.gone = root, []
        self.hook = self

    def pytest_deselected( self, items ): self.gone.extend( items )


class Item:
    def __init__( self, nodeid ): self.nodeid = nodeid


def test_leave_out_reads_the_tree_path_token_and_does_nothing_without_a_file_or_a_match( tmp_path ):
    config = Items( tmp_path )
    items  = [ Item( f"f::t[{tmp_path}/x]" ), Item( "f::kept" ) ]
    start_state_deselect.leave_out( config, items, tmp_path / "none.txt" )
    ( tmp_path / "other.txt" ).write_text( "g::t\n" )
    start_state_deselect.leave_out( config, items, tmp_path / "other.txt" )
    assert len( items ) == 2 and config.gone == []
    ( tmp_path / "l.txt" ).write_text( "f::t[<ROOT>/x]\n" )
    start_state_deselect.leave_out( config, items, tmp_path / "l.txt" )
    assert [ i.nodeid for i in items ] == [ "f::kept" ] and len( config.gone ) == 1
