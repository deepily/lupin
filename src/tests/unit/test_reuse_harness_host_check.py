"""
Unit tests of the host check script.

Docker and the database never start here.
The ports are the real adapters over the simulators of the driver tests, in a real git repository.
The repository gains the two host test files.
A stub pytest writes the junit report and fails the tests it is told to.
So each step of the script runs, the host-only tree is cut for real, and nothing is spent.
"""
import datetime
import json
import os
import runpy
import sys

import pytest

from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import driver
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import freeze
from lupin_mcp.reuse_harness import gitrepo
from lupin_mcp.reuse_harness import host_check
from lupin_mcp.reuse_harness import worktree
from tests.unit.test_reuse_harness_driver import StubSession, git_in, repo, wire   # repo is a fixture, imported by name

ACCOUNTS = 'import pytest\n\n@pytest.mark.feature( "F01" )\ndef test_register():\n    pass\n\n@pytest.mark.feature( "F03" )\ndef test_login():\n    pass\n'
SESSION  = 'import pytest\n\n@pytest.mark.feature( "F05" )\ndef test_profile_needs_a_session():\n    pass\n'
HOST_IDS = [ f"{freeze.TEST_DIR}/test_accounts.py::test_register", f"{freeze.TEST_DIR}/test_accounts.py::test_login",
             f"{freeze.TEST_DIR}/test_session.py::test_profile_needs_a_session" ]
MOMENT   = datetime.datetime( 2026, 12, 11, 23, 5, 9, tzinfo=datetime.timezone.utc )


@pytest.fixture
def host_repo( repo ):
    """The driver's repository plus the two host test files, committed."""
    for name, text in ( ( "test_accounts.py", ACCOUNTS ), ( "test_session.py", SESSION ) ): ( repo[ "root" ] / freeze.TEST_DIR / name ).write_text( text )
    git_in( repo[ "root" ], "add", "." )
    git_in( repo[ "root" ], "commit", "-q", "-m", "host tests" )
    return dict( repo, commit=git_in( repo[ "root" ], "rev-parse", "HEAD" ) )


def pytest_runner( failing=() ):
    """Return a runner that reports every host test and fails the named ones; its build fails."""
    def runner( argv, env=None, cwd=None, timeout=None ):
        if "pytest" not in argv: return 1, "no package.json"
        cases = ""
        for test_id in HOST_IDS:
            module, name = test_id.split( "::" )
            cases += f'<testcase classname="{module[ :-3 ].replace( "/", "." )}" name="{name}">{"<failure/>" if name in failing else ""}</testcase>'
        open( [ word for word in argv if word.startswith( "--junitxml=" ) ][ 0 ].split( "=", 1 )[ 1 ], "w" ).write( f"<testsuites><testsuite>{cases}</testsuite></testsuites>" )
        return ( 1 if failing else 0 ), ""
    return runner


def factory_of( host_repo, tmp_path, runner, seen_ports=None ):
    """Return a ports factory over the simulators whose acceptance port uses the given runner."""
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        ports, docker, databases, run_dir = wire( host_repo, spec, StubSession(), tmp_path )
        ports.boot_tests.runner = runner
        ports.boot_tests.commit = spec[ "server_commit" ]
        if seen_ports is not None: seen_ports.append( ( spec, ports, docker, databases, image, mcp_config ) )
        return ports
    return factory


def argv_of( host_repo, *extra ):
    """Return the command line of one host check."""
    return [ "--repo-root", str( host_repo[ "root" ] ), "--data-root", str( host_repo[ "data" ] ), "--commit", host_repo[ "commit" ], *extra ]


def test_host_spec_holds_the_host_tests_alone_and_starts_no_session( host_repo ):
    spec = host_check.host_spec( gitrepo.GitRepo( str( host_repo[ "root" ] ) ), host_repo[ "commit" ][ :10 ], "hostcheck-x" )
    assert spec == { "run_id" : "hostcheck-x", "arm" : arms.ARM_WITH, "model_id" : host_check.NO_MODEL, "server_commit" : host_repo[ "commit" ],
                     "cap_working_days" : None, "test_ids" : HOST_IDS }


def test_host_spec_takes_a_commit_main_does_not_hold( host_repo ):
    root = host_repo[ "root" ]
    git_in( root, "checkout", "-q", "--detach" )
    ( root / "side.txt" ).write_text( "x" )
    git_in( root, "add", "." )
    git_in( root, "commit", "-q", "-m", "side" )
    side = git_in( root, "rev-parse", "HEAD" )
    assert host_check.host_spec( gitrepo.GitRepo( str( root ) ), side, "hostcheck-x" )[ "server_commit" ] == side


@pytest.mark.parametrize( "commit_key, code", [ ( None, err.NOT_FROZEN ), ( "commit", err.BAD_SPEC ) ] )
def test_host_spec_refuses_an_unknown_commit_and_one_without_the_host_tests( repo, commit_key, code ):
    commit = "0" * 40 if commit_key is None else repo[ commit_key ]
    with pytest.raises( err.HarnessError ) as caught: host_check.host_spec( gitrepo.GitRepo( str( repo[ "root" ] ) ), commit, "hostcheck-x" )
    assert caught.value.code == code


def test_without_execute_it_prints_the_plan_and_builds_no_ports( host_repo, capsys ):
    def factory( *args ): raise AssertionError( "a plan must not build ports" )
    code = host_check.main( argv_of( host_repo ), factory=factory )
    text = capsys.readouterr().out
    assert code == driver.EXIT_DONE and text.startswith( "PLAN (nothing has been started):" )
    assert f"--commit {host_repo[ 'commit' ]} --execute" in text and "no tokens are spent" in text


def test_a_passing_check_runs_on_a_host_only_tree_removes_everything_and_writes_its_summary( host_repo, tmp_path, capsys ):
    seen_cwd, seen_ports = [], []
    runner = pytest_runner()
    def tracking( argv, env=None, cwd=None, timeout=None ):
        if "pytest" in argv: seen_cwd.append( sorted( worktree.Worktrees( str( host_repo[ "root" ] ) ).client_files( cwd ) ) )
        return runner( argv, env=env, cwd=cwd, timeout=timeout )
    code = host_check.main( argv_of( host_repo, "--execute" ), factory=factory_of( host_repo, tmp_path, tracking, seen_ports ), now=MOMENT )
    printed = json.loads( capsys.readouterr().out )
    spec, ports, docker, databases, image, mcp_config = seen_ports[ 0 ]
    assert code == driver.EXIT_DONE and printed[ "passing" ] == 3 and printed[ "total" ] == 3 and printed[ "failing" ] == []
    assert seen_cwd[ 0 ] == list( worktree.HOST_FILES )
    assert spec[ "run_id" ] == "hostcheck-20261211t230509" and image == "lupin:9.9.9-test" and mcp_config is None
    assert os.path.exists( os.path.join( str( host_repo[ "root" ] ), worktree.BASE_DIR, spec[ "run_id" ] ) ) is False
    assert databases.dbs == {} and docker.containers == set() and any( call[ 0 ][ 1 ] == "rm" for call in docker.calls )
    with open( os.path.join( driver.run_dir_of( str( host_repo[ "data" ] ), spec ), host_check.SUMMARY_FILE ) ) as f: assert json.load( f ) == printed


def test_a_failing_host_test_exits_one_and_names_it( host_repo, tmp_path, capsys ):
    code = host_check.main( argv_of( host_repo, "--execute" ), factory=factory_of( host_repo, tmp_path, pytest_runner( failing=( "test_login", ) ) ), now=MOMENT )
    printed = json.loads( capsys.readouterr().out )
    assert code == host_check.EXIT_FAILED and printed[ "failing" ] == [ HOST_IDS[ 1 ] ] and printed[ "passing" ] == 2


def test_a_refusal_exits_two_and_names_its_code( repo, tmp_path, capsys ):
    code = host_check.main( [ "--repo-root", str( repo[ "root" ] ), "--data-root", str( repo[ "data" ] ), "--commit", repo[ "commit" ], "--execute" ],
                            factory=factory_of( repo, tmp_path, pytest_runner() ), now=MOMENT )
    assert code == driver.EXIT_REFUSED and capsys.readouterr().out.startswith( f"REFUSED {err.BAD_SPEC}" )


def test_a_test_run_that_raises_still_removes_the_container_the_database_and_the_tree( host_repo, tmp_path ):
    spec  = host_check.host_spec( gitrepo.GitRepo( str( host_repo[ "root" ] ) ), host_repo[ "commit" ], "hostcheck-raise" )
    tree  = os.path.join( str( host_repo[ "root" ] ), worktree.BASE_DIR, "hostcheck-raise" )
    seen, held = [], []
    def raising( argv, env=None, cwd=None, timeout=None ):
        if "pytest" not in argv: return 1, "no package.json"
        _, _, docker, databases, _, _ = seen[ 0 ]
        held.append( ( len( docker.containers ), len( databases.dbs ), os.path.isdir( tree ) ) )
        raise RuntimeError( "the test run broke" )
    ports = factory_of( host_repo, tmp_path, raising, seen )( spec, None, None, None, None, None )
    with pytest.raises( RuntimeError, match="the test run broke" ): host_check.check( spec, ports )
    _, _, docker, databases, _, _ = seen[ 0 ]
    assert held == [ ( 1, 1, True ) ]                       # all three existed when the run broke
    assert docker.containers == set() and databases.dbs == {} and os.path.exists( tree ) is False


def test_a_tree_that_is_not_the_host_stops_before_a_server_starts_and_is_removed( host_repo, tmp_path ):
    spec  = host_check.host_spec( gitrepo.GitRepo( str( host_repo[ "root" ] ) ), host_repo[ "commit" ], "hostcheck-extra" )
    seen  = []
    ports = factory_of( host_repo, tmp_path, pytest_runner(), seen )( spec, None, None, None, None, None )
    docker = seen[ 0 ][ 2 ]
    made  = ports.worktree.create
    def create_with_a_leftover( run_id, commit, remove_paths, start ):
        path = made( run_id, commit, remove_paths, start )
        open( os.path.join( path, worktree.CLIENT_ROOT, "left.js" ), "w" ).close()
        return path
    ports.worktree.create = create_with_a_leftover
    with pytest.raises( err.HarnessError ) as caught: host_check.check( spec, ports )
    assert caught.value.code == err.CLIENT_NOT_HOST and "left.js" in caught.value.detail
    assert [ call for call in docker.calls if call[ 0 ][ 1 ] == "run" ] == []
    assert os.path.exists( os.path.join( str( host_repo[ "root" ] ), worktree.BASE_DIR, "hostcheck-extra" ) ) is False


def test_the_default_run_id_comes_from_the_clock_when_none_is_given( host_repo, tmp_path, capsys ):
    seen = []
    host_check.main( argv_of( host_repo, "--execute" ), factory=factory_of( host_repo, tmp_path, pytest_runner(), seen ) )
    assert seen[ 0 ][ 0 ][ "run_id" ].startswith( "hostcheck-" + datetime.datetime.now( datetime.timezone.utc ).strftime( "%Y%m%d" ) )


def test_the_module_entry_point_exits_with_the_checks_code( host_repo, monkeypatch, capsys ):
    monkeypatch.setattr( sys, "argv", [ "host_check", *argv_of( host_repo ) ] )
    monkeypatch.delitem( sys.modules, "lupin_mcp.reuse_harness.host_check" )
    with pytest.raises( SystemExit ) as caught: runpy.run_module( "lupin_mcp.reuse_harness.host_check", run_name="__main__" )
    assert caught.value.code == 0 and "PLAN" in capsys.readouterr().out
