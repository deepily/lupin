"""
The :8000 per-repo gate job: its settings, its runner, and the job and door that call it.

Every repository, data folder and run folder is temporary. The doclint and reuse runs are real.
They use the real linters on a git diff, and the real reuse gate on a call log copied from a seat.
Nothing calls a model.
"""
import asyncio
import io
import json
import pathlib
import shutil
import subprocess
import sys
import types

import pytest

import cosa.utils.util as cu
from cosa.agents.test_suite import job as job_mod
from cosa.agents.test_suite import repo_gates as rg
from cosa.agents.test_suite import v2_client
from cosa.agents.test_suite.job import TestSuiteJob, _expand_all, repo_merge_gates, repo_suite_refusal
from cosa.repo import code_health_settings as chs
from lupin_mcp import reuse_refusals as rr
from tests.unit.test_reuse_merge_gate import commit_doc, git
from tests.unit.test_reuse_refusals import GOOD, NOT_IN_LOG, REAL_LOG, REAL_RECORD, SID

LUPIN = cu.get_project_root()


def fake_config( values ):
    """Ensures: a configuration stand-in that answers from values and names a time zone."""
    return types.SimpleNamespace( get=lambda key, default="", silent=True, return_type="string": values.get( key, default ),
                                  get_required=lambda key, **kwargs: "America/New_York", config_block_id="Lupin:+Stub" )


def settings( name, checkout, gates="doclint,reuse", command="" ):
    """Ensures: the per-repo values the runner reads for one repo."""
    return fake_config( { chs.repo_key( name, chs.CHECKOUT_PATH_WORD ) : str( checkout ),
                          chs.repo_key( name, chs.MERGE_GATES_KIND )   : gates,
                          chs.repo_key( name, chs.MERGE_COMMAND_KIND ) : command } )


@pytest.fixture
def checkout( tmp_path ):
    """Ensures: a repo `demo` with one commit on main, and HEAD on a new branch `feat`."""
    path = tmp_path / "projects" / "demo"
    path.mkdir( parents=True )
    git( path, "init", "-q", "-b", "main" )
    ( path / "README.md" ).write_text( "# demo\n\nA plain page.\n", encoding="utf-8" )
    git( path, "add", "README.md" )
    git( path, "commit", "-q", "-m", "base" )
    git( path, "checkout", "-q", "-b", "feat" )
    return path


def commit_page( repo, name, text ):
    """Ensures: commits one Markdown page on the current branch and returns the new sha."""
    ( repo / name ).write_text( text, encoding="utf-8" )
    git( repo, "add", name )
    git( repo, "commit", "-q", "-m", f"add {name}" )
    return git( repo, "rev-parse", "HEAD" ).strip()


def worktree_count( repo ):
    """Ensures: the number of worktrees git lists for repo, the main one included."""
    return git( repo, "worktree", "list", "--porcelain" ).count( "worktree " )


# ── settings ──────────────────────────────────────────────────────────────

def test_merge_gates_reads_the_menu_entries_in_order_and_blank_means_none():
    assert chs.merge_gates( fake_config( {} ), "demo" ) == []
    assert chs.merge_gates( settings( "demo", "/x", gates="reuse, doclint" ), "demo" ) == [ "reuse", "doclint" ]


@pytest.mark.parametrize( "gates, command, message", [
    ( "doclint,unit",       "",     "unit is not on the menu" ),
    ( "reuse,reuse",        "",     "a gate is listed twice" ),
    ( "repo-command",       "",     "repo-command is listed and external repo demo merge gate command is blank" ),
] )
def test_merge_gates_refuses_with_the_key_named( gates, command, message ):
    with pytest.raises( chs.CodeHealthSettingError, match="external repo demo merge gates" ) as e:
        chs.merge_gates( settings( "demo", "/x", gates=gates, command=command ), "demo" )
    assert message in str( e.value )


def test_repo_command_with_a_command_is_accepted_and_the_command_is_read_as_text():
    config = settings( "demo", "/x", gates="repo-command", command="  make gate {base}  " )
    assert chs.merge_gates( config, "demo" ) == [ "repo-command" ]
    assert chs.merge_gate_command( config, "demo" ) == "make gate {base}"


def test_the_shipped_ini_gives_lupin_no_gates_and_the_mobile_app_doclint_and_reuse():
    from cosa.config.configuration_manager import ConfigurationManager
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    assert chs.merge_gates( config, "lupin" ) == []
    assert chs.merge_gates( config, "lupin-mobile" ) == [ "doclint", "reuse" ]
    assert chs.merge_gate_command( config, "lupin-mobile" ) == ""


# ── the runner: doclint, real linters on a real diff ───────────────────────

def test_doclint_refuses_a_broken_link_the_branch_adds_and_names_the_commit_it_measured( checkout, tmp_path ):
    sha = commit_page( checkout, "page.md", "# Page\n\nSee [the guide](missing-guide.md).\n" )
    git( checkout, "checkout", "-q", "main" )                                   # the live checkout is elsewhere; the copy is what is measured
    out  = io.StringIO()
    code = rg.run_gate( settings( "demo", checkout ), "demo", "doclint", tmp_path / "run", ref="feat", lupin_root=LUPIN, out=out )
    text = out.getvalue()
    assert code == rg.EXIT_FAILED
    assert f"measured {sha}" in text and "missing-guide.md" in text
    assert ( "Total Tests: 2", "Passed: 1", "Failed: 1" ) == tuple( text.splitlines()[ -3: ] )
    assert not ( tmp_path / "run" / rg.COPY_NAME ).exists() and worktree_count( checkout ) == 1, "the copy is removed"


def test_doclint_passes_a_clean_page( checkout, tmp_path ):
    commit_page( checkout, "page.md", "# Page\n\nA plain sentence about the page.\n" )
    out  = io.StringIO()
    code = rg.run_gate( settings( "demo", checkout ), "demo", "doclint", tmp_path / "run", lupin_root=LUPIN, out=out )
    assert code == rg.EXIT_OK and out.getvalue().splitlines()[ -3: ] == [ "Total Tests: 2", "Passed: 2", "Failed: 0" ]


def test_doclint_reads_the_word_list_root_from_lupin_root_when_none_is_given( checkout, tmp_path, monkeypatch ):
    commit_page( checkout, "page.md", "# Page\n\nA plain sentence about the page.\n" )
    seen = []
    from code_health.doc_lint import cli
    monkeypatch.setattr( cli, "run_linter", lambda *a, **k: seen.append( k[ "words_root" ] ) or 0 )
    monkeypatch.setenv( "LUPIN_ROOT", "/a/lupin" )
    assert rg.run_gate( settings( "demo", checkout ), "demo", "doclint", tmp_path / "run", out=io.StringIO() ) == rg.EXIT_OK
    assert seen == [ "/a/lupin", "/a/lupin" ]


# ── the runner: reuse, the real gate on the real call log ──────────────────

@pytest.fixture
def fleet( tmp_path, checkout, monkeypatch ):
    """Ensures: a temporary fleet whose demo folder holds the real call log and search record."""
    root = tmp_path / "fleet"
    data = root / "demo" / "reuse-review"
    ( data / "call-log" ).mkdir( parents=True )
    ( data / "call-log" / "real.jsonl" ).write_text( REAL_LOG.read_text( encoding="utf-8" ), encoding="utf-8" )
    ( data / "search-records" ).mkdir()
    ( data / "search-records" / f"{SID}.json" ).write_text( REAL_RECORD.read_text( encoding="utf-8" ), encoding="utf-8" )
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( root ) )
    monkeypatch.delenv( "LUPIN_REUSE_DATA_SUBDIR", raising=False )
    return data


def test_reuse_judges_the_branch_against_the_repos_own_call_log_and_writes_only_the_run_folder( checkout, fleet, tmp_path ):
    commit_doc( checkout, "review.md", GOOD, NOT_IN_LOG )
    fleet.chmod( 0o555 )                                                          # read-only, as the test container mounts it
    try:
        out  = io.StringIO()
        code = rg.run_gate( settings( "demo", checkout ), "demo", "reuse", tmp_path / "run", out=out )
    finally: fleet.chmod( 0o755 )
    assert code == rg.EXIT_FAILED and "REFUSED review.md" in out.getvalue()
    assert len( ( tmp_path / "run" / rr.REFUSALS_NAME ).read_text( encoding="utf-8" ).splitlines() ) == 2
    assert not ( fleet / rr.REFUSALS_NAME ).exists()


def test_reuse_passes_a_good_line_and_passes_the_base_through( checkout, fleet, tmp_path ):
    commit_doc( checkout, "review.md", GOOD )
    out = io.StringIO()
    assert rg.run_gate( settings( "demo", checkout ), "demo", "reuse", tmp_path / "run", base="main", out=out ) == rg.EXIT_OK
    assert "REUSE GATE PASSED" in out.getvalue()


# ── the runner: repo-command ──────────────────────────────────────────────

def test_repo_command_runs_in_the_copy_with_the_merge_base_and_passes_on_exit_0( checkout, tmp_path ):
    commit_page( checkout, "page.md", "# Page\n" )
    base   = git( checkout, "rev-parse", "main" ).strip()
    script = f"import os, sys; print( 'cwd', os.getcwd() ); print( 'base', sys.argv[ 1 ] )"
    config = settings( "demo", checkout, gates="repo-command", command=f"{sys.executable} -c \"{script}\" {{base}}" )
    out    = io.StringIO()
    assert rg.run_gate( config, "demo", "repo-command", tmp_path / "run", out=out ) == rg.EXIT_OK
    text = out.getvalue()
    assert f"cwd {tmp_path / 'run' / rg.COPY_NAME}" in text and f"base {base}" in text
    assert text.splitlines()[ -3: ] == [ "Total Tests: 1", "Passed: 1", "Failed: 0" ]


def test_repo_command_that_exits_non_zero_fails( checkout, tmp_path ):
    config = settings( "demo", checkout, gates="repo-command", command=f"{sys.executable} -c \"raise SystemExit( 2 )\"" )
    commit_page( checkout, "page.md", "# Page\n" )
    out = io.StringIO()
    assert rg.run_gate( config, "demo", "repo-command", tmp_path / "run", out=out ) == rg.EXIT_FAILED
    assert "merge gate command exited 2" in out.getvalue() and out.getvalue().splitlines()[ -1 ] == "Failed: 1"


def test_repo_command_that_cannot_be_split_is_not_checked( checkout, tmp_path ):
    commit_page( checkout, "page.md", "# Page\n" )
    out = io.StringIO()
    assert rg.main( [ "--repo", "demo", "--gate", "repo-command", "--run-dir", str( tmp_path / "run" ) ], out=out,
                    config=settings( "demo", checkout, gates="repo-command", command="make \"unclosed" ) ) == rg.EXIT_NOT_CHECKED
    assert "cannot be split" in out.getvalue() and "Total Tests" not in out.getvalue()
    assert worktree_count( checkout ) == 1


def test_repo_command_that_cannot_start_fails_with_the_error_printed( checkout, tmp_path ):
    commit_page( checkout, "page.md", "# Page\n" )
    out = io.StringIO()
    assert rg.run_gate( settings( "demo", checkout, gates="repo-command", command="no-such-program-for-the-gate --x" ),
                        "demo", "repo-command", tmp_path / "run", out=out ) == rg.EXIT_FAILED
    assert "FileNotFoundError" in out.getvalue() and "merge gate command exited 127" in out.getvalue()


# ── the runner: refusals before and around the copy ───────────────────────

def test_a_gate_the_repo_does_not_list_is_refused_before_any_copy( checkout, tmp_path ):
    out = io.StringIO()
    assert rg.main( [ "--repo", "demo", "--gate", "repo-command", "--run-dir", str( tmp_path / "run" ) ], out=out,
                    config=settings( "demo", checkout ) ) == rg.EXIT_NOT_CHECKED
    assert "'repo-command' is not in external repo demo merge gates (doclint, reuse)" in out.getvalue()
    assert not ( tmp_path / "run" ).exists()


def test_a_repo_with_no_gates_says_blank( checkout, tmp_path ):
    with pytest.raises( rg.RepoGateError, match=r"\(blank\)" ):
        rg.run_gate( settings( "demo", checkout, gates="" ), "demo", "doclint", tmp_path / "run" )


def test_an_unknown_commit_is_not_checked_and_makes_no_copy( checkout, tmp_path ):
    out = io.StringIO()
    assert rg.main( [ "--repo", "demo", "--gate", "doclint", "--run-dir", str( tmp_path / "run" ), "--ref", "nosuchref" ], out=out,
                    config=settings( "demo", checkout ) ) == rg.EXIT_NOT_CHECKED
    assert "no commit 'nosuchref'" in out.getvalue() and worktree_count( checkout ) == 1


def test_a_left_over_folder_where_the_copy_goes_is_not_checked( checkout, tmp_path ):
    ( tmp_path / "run" / rg.COPY_NAME ).mkdir( parents=True )
    ( tmp_path / "run" / rg.COPY_NAME / "left-over" ).write_text( "x", encoding="utf-8" )
    out = io.StringIO()
    assert rg.main( [ "--repo", "demo", "--gate", "doclint", "--run-dir", str( tmp_path / "run" ) ], out=out, config=settings( "demo", checkout ) ) == rg.EXIT_NOT_CHECKED
    assert "is not at" in out.getvalue() and worktree_count( checkout ) == 1


def test_the_copy_is_locked_while_the_gate_runs( checkout, tmp_path, monkeypatch ):
    commit_page( checkout, "page.md", "# Page\n" )
    seen = []
    monkeypatch.setattr( rg, "run_doclint", lambda copy, *a: seen.append( git( checkout, "worktree", "list", "--porcelain" ) ) or 0 )
    assert rg.run_gate( settings( "demo", checkout ), "demo", "doclint", tmp_path / "run" ) == rg.EXIT_OK
    assert "locked" in seen[ 0 ] and worktree_count( checkout ) == 1


def test_no_merge_base_with_the_named_branch_is_not_checked_and_the_copy_is_removed( checkout, tmp_path ):
    with pytest.raises( rg.RepoGateError, match="has no merge base with nosuchbranch" ):
        rg.run_gate( settings( "demo", checkout ), "demo", "doclint", tmp_path / "run", base="nosuchbranch" )
    assert worktree_count( checkout ) == 1


def test_no_merge_base_with_the_default_branches_names_them( tmp_path ):
    lone = tmp_path / "lone"
    lone.mkdir()
    git( lone, "init", "-q", "-b", "trunk" )
    ( lone / "a.md" ).write_text( "# a\n", encoding="utf-8" )
    git( lone, "add", "a.md" )
    git( lone, "commit", "-q", "-m", "a" )
    with pytest.raises( rg.RepoGateError, match="has no merge base with main, origin/main" ):
        rg.run_gate( settings( "lone", lone ), "lone", "doclint", tmp_path / "run" )


def test_main_reads_the_process_configuration_and_prints_to_standard_output( checkout, tmp_path, monkeypatch, capsys ):
    commit_page( checkout, "page.md", "# Page\n\nA plain sentence about the page.\n" )
    import cosa.config.configuration_manager as cm
    monkeypatch.setattr( cm, "ConfigurationManager", lambda env_var_name: settings( "demo", checkout ) )
    monkeypatch.setenv( "LUPIN_ROOT", LUPIN )
    assert rg.main( [ "--repo", "demo", "--gate", "doclint", "--run-dir", str( tmp_path / "run" ) ] ) == rg.EXIT_OK
    assert "Passed: 2" in capsys.readouterr().out


def test_the_shell_runner_turns_an_unknown_exit_into_not_checked_and_passes_gate_codes_through( tmp_path ):
    """The real run-repo-gate.sh, run beside a stub module, maps every exit code."""
    tree = tmp_path / "tree"
    ( tree / "src" / "tests" ).mkdir( parents=True )
    ( tree / "src" / "scripts" / "lib" ).mkdir( parents=True )
    shutil.copy( pathlib.Path( LUPIN ) / "src" / "tests" / "run-repo-gate.sh", tree / "src" / "tests" )
    ( tree / "src" / "scripts" / "lib" / "resolve-venv-pytest.sh" ).write_text( f"resolve_venv_python() {{ VENV_PYTHON={sys.executable}; }}\n", encoding="utf-8" )
    module = tree / "src" / "cosa" / "agents" / "test_suite"
    module.mkdir( parents=True )
    for folder in ( tree / "src" / "cosa", tree / "src" / "cosa" / "agents", module ): ( folder / "__init__.py" ).write_text( "", encoding="utf-8" )
    ( module / "repo_gates.py" ).write_text( "import sys\nsys.exit( int( sys.argv[ 1 ] ) )\n", encoding="utf-8" )
    for given, expected in ( ( "0", 0 ), ( "1", 1 ), ( "3", 3 ), ( "7", 3 ) ):
        done = subprocess.run( [ "bash", str( tree / "src" / "tests" / "run-repo-gate.sh" ), given ], capture_output=True, text=True )
        assert done.returncode == expected, ( given, done.stdout, done.stderr )
    assert "the repo gate exited 7, which is not a gate result" in done.stdout


# ── the job ───────────────────────────────────────────────────────────────

def test_repo_suite_refusal_accepts_listed_gates_and_all_and_names_what_it_refuses():
    assert repo_suite_refusal( "demo", [ "all", "reuse" ], [ "doclint", "reuse" ] ) is None
    assert repo_suite_refusal( "demo", [ "unit", "doclint" ], [ "doclint", "reuse" ] ) == "unit is not a merge gate of demo. Its gates are doclint, reuse, or all"
    assert "demo lists no merge gates" in repo_suite_refusal( "demo", [ "all" ], [] )


def test_expand_all_replaces_all_with_the_given_gates_in_place_and_drops_repeats():
    names = [ "reuse", "all", "doclint" ]
    assert _expand_all( names, components=[ "doclint", "reuse", "repo-command" ] ) == [ "reuse", "doclint", "repo-command" ]
    assert names == [ "reuse", "all", "doclint" ]


def make_job( **overrides ):
    """Ensures: a per-repo TestSuiteJob for demo, overrides winning."""
    kwargs = dict( test_types=[ "all" ], user_id="u", user_email="u@example.com", session_id="s", repo="demo" )
    kwargs.update( overrides )
    return TestSuiteJob( **kwargs )


def test_a_job_defaults_to_lupin_at_head_with_no_base():
    job = TestSuiteJob( test_types=[ "unit" ], user_id="u", user_email="u@example.com", session_id="s" )
    assert ( job.repo, job.repo_ref, job.repo_base ) == ( "lupin", "HEAD", None )


def test_the_repo_gate_command_names_the_runner_the_gate_the_commit_and_a_run_folder_of_its_own( tmp_path, monkeypatch ):
    monkeypatch.setattr( TestSuiteJob, "_ARTIFACT_DIR", str( tmp_path ) )
    job      = make_job( repo_ref="abc123", repo_base="develop" )
    cmd, xml = job._repo_gate_command( "reuse", "/proj" )
    assert xml is None
    assert cmd == [ "bash", "/proj/src/tests/run-repo-gate.sh", "--repo", "demo", "--gate", "reuse",
                    "--run-dir", str( tmp_path / f"{job.id_hash}-demo-reuse" ), "--ref", "abc123", "--base", "develop" ]
    assert "--base" not in make_job()._repo_gate_command( "doclint", "/proj" )[ 0 ]


def test_repo_merge_gates_reads_a_registered_repo_and_refuses_another( monkeypatch ):
    from cosa.repo.symindex import paths as sym_paths
    import cosa.config.configuration_manager as cm
    monkeypatch.setattr( cm, "ConfigurationManager", lambda env_var_name: settings( "demo", "/x", gates="reuse" ) )
    monkeypatch.setattr( sym_paths, "registered_repo_names", lambda config=None: [ "lupin", "demo" ] )
    assert repo_merge_gates( "demo" ) == [ "reuse" ]
    with pytest.raises( ValueError, match="other is not a registered repo" ): repo_merge_gates( "other" )


class FakeProcess:
    """Ensures: a Popen stand-in that yields the lines and exits with the code."""
    def __init__( self, lines, code ):
        self.stdout, self.returncode, self.pid = io.StringIO( "".join( lines ) ), code, 4242
    def poll( self ): return self.returncode
    def wait( self, timeout=None ): return self.returncode


def test_run_suite_runs_a_repo_gate_with_no_pytest_args_and_reads_its_summary_block( tmp_path, monkeypatch ):
    monkeypatch.setattr( TestSuiteJob, "_ARTIFACT_DIR", str( tmp_path ) )
    seen = []
    def popen( cmd, **kwargs ):
        seen.append( cmd )
        return FakeProcess( [ "repo demo gate repo-command: measured x\n", "Total Tests: 1\n", "Passed: 0\n", "Failed: 1\n" ], 1 )
    monkeypatch.setattr( job_mod.subprocess, "Popen", popen )
    job = make_job( pytest_args=[ "-v" ] )
    res = job._run_suite( "repo-command", "/proj" )
    assert seen[ 0 ][ :2 ] == [ "bash", "/proj/src/tests/run-repo-gate.sh" ] and "-v" not in seen[ 0 ]
    assert not any( a.startswith( "--junit-xml" ) for a in seen[ 0 ] )
    assert ( res[ "passed" ], res[ "failed" ], res[ "exit_code" ] ) == ( 0, 1, 1 )


@pytest.fixture
def quiet_voice( monkeypatch ):
    """Ensures: the job's notifications go nowhere."""
    from unittest.mock import AsyncMock, Mock
    import cosa.agents.test_suite.voice_io as vio
    import cosa.agents.test_suite.cosa_interface as ci
    monkeypatch.setattr( vio, "notify", AsyncMock() )
    for name in ( "reconfigure", "set_job_id", "clear_job_id" ): monkeypatch.setattr( vio, name, Mock() )
    monkeypatch.setattr( ci, "_get_sender_id", lambda suffix=None: "t@x#1" )


def test_execute_runs_the_repos_gates_in_order_with_no_reset_between_them( tmp_path, monkeypatch, quiet_voice ):
    monkeypatch.setattr( TestSuiteJob, "_ARTIFACT_DIR", str( tmp_path ) )
    monkeypatch.setattr( job_mod.cu, "get_project_root", lambda: str( tmp_path ) )
    job  = make_job()
    ran  = []
    monkeypatch.setattr( job_mod, "repo_merge_gates", lambda repo: [ "doclint", "reuse" ] )
    monkeypatch.setattr( job, "_preflight_assert_exclusive_test_db", lambda: None )
    monkeypatch.setattr( job, "_issue_suite_token", lambda suites: None )
    monkeypatch.setattr( job, "_reset_state_between_suites", lambda prev, nxt: ( _ for _ in () ).throw( AssertionError( "a reset ran" ) ) )
    def run( suite, root ):
        ran.append( suite )
        return { "passed": 1, "failed": 0, "skipped": 0, "errors": 0, "exit_code": 0, "log_path": None, "duration": 0.1 }
    monkeypatch.setattr( job, "_run_suite", run )
    asyncio.run( job._execute() )
    assert ran == [ "doclint", "reuse" ] and job.suites_not_run == {}


# ── the submit door, the client and the script ─────────────────────────────

def build( args_dict, monkeypatch, gates=( "doclint", "reuse" ), registered=( "lupin", "demo" ) ):
    """Ensures: runs the door's test-suite builder over faked repo settings and returns the job."""
    from cosa.rest import agentic_job_factory as factory
    from cosa.repo.symindex import paths as sym_paths
    import cosa.config.configuration_manager as cm
    monkeypatch.setattr( cm, "ConfigurationManager", lambda env_var_name: settings( "demo", "/x", gates=",".join( gates ) ) )
    monkeypatch.setattr( sym_paths, "registered_repo_names", lambda config=None: list( registered ) )
    monkeypatch.setattr( factory, "_finish", lambda job, *a: job )
    return factory._build_test_suite( "agent router go to test suite", args_dict, "u", "u@example.com", "s", False, False, None, True, None )


def test_the_door_builds_a_per_repo_job_with_its_ref_and_base( monkeypatch ):
    job = build( { "test_types": "all", "repo": "demo", "repo_ref": "abc123", "repo_base": "develop" }, monkeypatch )
    assert ( job.repo, job.repo_ref, job.repo_base, job.test_types, job.pytest_args ) == ( "demo", "abc123", "develop", [ "all" ], [] )
    job = build( { "test_types": "reuse", "repo": "demo" }, monkeypatch )
    assert ( job.repo_ref, job.repo_base ) == ( "HEAD", None )


def test_the_door_refuses_a_gate_the_repo_does_not_list_and_an_unregistered_repo( monkeypatch ):
    with pytest.raises( ValueError, match="unit is not a merge gate of demo" ):
        build( { "test_types": "unit", "repo": "demo" }, monkeypatch )
    with pytest.raises( ValueError, match="demo is not a registered repo" ):
        build( { "test_types": "all", "repo": "demo" }, monkeypatch, registered=( "lupin", ) )


def test_the_door_keeps_lupin_on_the_suite_names( monkeypatch ):
    job = build( { "test_types": "typecheck", "repo": "lupin" }, monkeypatch )
    assert ( job.repo, job.test_types ) == ( "lupin", [ "typecheck" ] )


def test_the_client_sends_the_repo_fields_only_when_set():
    assert "repo" not in v2_client.submit_body( "all" )[ "args" ]
    args = v2_client.submit_body( "all", repo="demo", repo_ref="abc", repo_base="develop" )[ "args" ]
    assert ( args[ "repo" ], args[ "repo_ref" ], args[ "repo_base" ] ) == ( "demo", "abc", "develop" )


def test_the_submit_script_passes_the_repo_flags_through():
    import importlib.util
    spec   = importlib.util.spec_from_file_location( "submit_test_suite_3c", pathlib.Path( LUPIN ) / "src" / "scripts" / "submit-test-suite.py" )
    script = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( script )
    body = script.build_payload( script.parse_args( [ "--test-types", "all", "--repo", "lupin-mobile", "--repo-ref", "abc", "--repo-base", "main" ] ) )
    assert ( body[ "args" ][ "repo" ], body[ "args" ][ "repo_ref" ], body[ "args" ][ "repo_base" ] ) == ( "lupin-mobile", "abc", "main" )


@pytest.mark.parametrize( "gate, target", [ ( "doclint", "run_doclint" ), ( "reuse", "run_reuse" ) ] )
def test_a_gate_that_raises_is_not_checked_and_still_removes_the_copy( checkout, tmp_path, monkeypatch, gate, target ):
    commit_page( checkout, "page.md", "# Page\n" )
    def boom( *a, **k ): raise RuntimeError( "git diff failed" )
    monkeypatch.setattr( rg, target, boom )
    out = io.StringIO()
    assert rg.main( [ "--repo", "demo", "--gate", gate, "--run-dir", str( tmp_path / "run" ) ], out=out, config=settings( "demo", checkout ) ) == rg.EXIT_NOT_CHECKED
    assert "REFUSING: git diff failed. Nothing was checked." in out.getvalue()
    assert worktree_count( checkout ) == 1


def test_repo_merge_gates_uses_a_given_configuration( monkeypatch ):
    from cosa.repo.symindex import paths as sym_paths
    monkeypatch.setattr( sym_paths, "registered_repo_names", lambda config=None: [ "demo" ] )
    assert repo_merge_gates( "demo", settings( "demo", "/x", gates="doclint" ) ) == [ "doclint" ]


# ── the markdown scope file ──────────────────────────────────────────────────

SCOPE_REL = "tool/data/markdown_scope.txt"
DATED     = "# Log\n\n- 2026-12-04: row 3fc1300d landed.\n"


def scoped( name, checkout, scope=SCOPE_REL ):
    """Ensures: the per-repo values with doclint listed and the scope file set."""
    return fake_config( { chs.repo_key( name, chs.CHECKOUT_PATH_WORD )  : str( checkout ),
                          chs.repo_key( name, chs.MERGE_GATES_KIND )    : "doclint",
                          chs.repo_key( name, chs.MARKDOWN_SCOPE_KIND ) : scope } )


def scope_on_main( checkout, text ):
    """Ensures: the scope file is committed on main, the merge base, and HEAD is back on feat."""
    git( checkout, "checkout", "-q", "main" )
    ( checkout / "tool" / "data" ).mkdir( parents=True, exist_ok=True )
    ( checkout / SCOPE_REL ).write_text( text, encoding="utf-8" )
    git( checkout, "add", SCOPE_REL )
    git( checkout, "commit", "-q", "-m", "scope" )
    git( checkout, "checkout", "-q", "feat" )
    git( checkout, "merge", "-q", "--ff-only", "main" )


def test_markdown_scope_file_reads_a_relative_path_and_blank_means_none():
    assert chs.markdown_scope_file( fake_config( {} ), "demo" ) is None
    assert chs.markdown_scope_file( scoped( "demo", "/x" ), "demo" ) == SCOPE_REL
    with pytest.raises( chs.CodeHealthSettingError, match="external repo demo markdown scope file" ): chs.markdown_scope_file( scoped( "demo", "/x", "/etc/x.txt" ), "demo" )


def test_the_shipped_ini_names_the_mobile_apps_scope_file_and_none_for_lupin():
    from cosa.config.configuration_manager import ConfigurationManager
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    assert chs.markdown_scope_file( config, "lupin-mobile" ) == SCOPE_REL
    assert chs.markdown_scope_file( config, "lupin" ) is None


def test_doclint_holds_record_and_exempt_pages_to_the_scope_file_the_merge_base_has( checkout, tmp_path ):
    scope_on_main( checkout, "exempt        history/\nrecord-lines  history.md\nrecord-lines  TODO.md\n" )
    commit_page( checkout, "TODO.md", DATED )
    commit_page( checkout, "history.md", DATED )
    ( checkout / "history" ).mkdir()
    commit_page( checkout, "history/old.md", "# Old\n\nSee [the guide](missing-guide.md).\n" )
    out  = io.StringIO()
    code = rg.run_gate( settings( "demo", checkout, gates="doclint" ), "demo", "doclint", tmp_path / "unscoped", lupin_root=LUPIN, out=out )
    assert code == rg.EXIT_FAILED and "missing-guide.md" in out.getvalue() and ": iso-date:" in out.getvalue(), "without the setting every page is reference"
    out  = io.StringIO()
    code = rg.run_gate( scoped( "demo", checkout ), "demo", "doclint", tmp_path / "scoped", lupin_root=LUPIN, out=out )
    assert code == rg.EXIT_OK, out.getvalue()
    assert out.getvalue().splitlines()[ -3: ] == [ "Total Tests: 2", "Passed: 2", "Failed: 0" ]


def test_doclint_with_no_scope_file_at_the_merge_base_says_so_and_judges_every_page_as_reference( checkout, tmp_path ):
    commit_page( checkout, "TODO.md", DATED )
    out  = io.StringIO()
    code = rg.run_gate( scoped( "demo", checkout ), "demo", "doclint", tmp_path / "run", lupin_root=LUPIN, out=out )
    assert code == rg.EXIT_FAILED and f"NOTICE  {SCOPE_REL} is not in " in out.getvalue() and ": iso-date:" in out.getvalue()


def test_doclint_with_a_malformed_scope_file_is_not_checked( checkout, tmp_path ):
    scope_on_main( checkout, "loud  history.md\n" )
    commit_page( checkout, "TODO.md", DATED )
    out = io.StringIO()
    assert rg.main( [ "--repo", "demo", "--gate", "doclint", "--run-dir", str( tmp_path / "run" ) ], out=out, config=scoped( "demo", checkout ) ) == rg.EXIT_NOT_CHECKED
    assert "REFUSING:" in out.getvalue() and "expected a class" in out.getvalue() and worktree_count( checkout ) == 1


# ── the repo's own reuse start commits (row 9369bc30) ──────────────────────

def started( checkout, kind, sha ):
    """Ensures: the demo repo's per-repo values with one start commit set."""
    return fake_config( { chs.repo_key( "demo", chs.CHECKOUT_PATH_WORD ) : str( checkout ),
                          chs.repo_key( "demo", chs.MERGE_GATES_KIND )   : "doclint,reuse",
                          chs.repo_key( "demo", kind )                   : sha } )


def test_the_repos_shortlist_start_commit_turns_the_check_on_and_blank_leaves_it_off( checkout, fleet, tmp_path ):
    ( fleet / "receipts" ).mkdir()
    ( fleet / "receipts" / "5d37236290c7d93f.json" ).write_text( json.dumps( { "tool": "check_exists", "shortlist": [ { "id": "lupin_mcp.reuse_shadow.sweep_of" } ] } ), encoding="utf-8" )
    commit_doc( checkout, "review.md", GOOD, rulings=False )
    start = git( checkout, "rev-parse", "HEAD" ).strip()
    ( checkout / "late.md" ).write_text( f"RULING demo:pkg.late :: DUPLICATE :: reuse-receipt: 5d37236290c7d93f\nSEARCHED demo:pkg.late :: {SID} :: none :: nothing near it\n", encoding="utf-8" )
    git( checkout, "add", "late.md" )
    git( checkout, "commit", "-q", "-m", "late" )
    off = io.StringIO()
    rg.run_gate( settings( "demo", checkout ), "demo", "reuse", tmp_path / "off", out=off )
    assert "Total Tests" in off.getvalue() and "is on the shortlist" not in off.getvalue(), "the control: blank leaves the check off"
    config = started( checkout, chs.SHORTLIST_SINCE_KIND, start )
    on = io.StringIO()
    assert rg.run_gate( config, "demo", "reuse", tmp_path / "on", out=on ) == rg.EXIT_FAILED
    assert "demo:pkg.late: lupin_mcp.reuse_shadow.sweep_of is on the shortlist" in on.getvalue()


def test_the_repos_since_commit_exempts_the_lines_before_it( checkout, fleet, tmp_path ):
    commit_doc( checkout, "review.md", GOOD, NOT_IN_LOG )
    start = git( checkout, "rev-parse", "HEAD" ).strip()
    config = started( checkout, chs.REUSE_SINCE_KIND, start )
    out = io.StringIO()
    assert rg.run_gate( config, "demo", "reuse", tmp_path / "run", out=out ) == rg.EXIT_OK and "REFUSED" not in out.getvalue()


@pytest.mark.parametrize( "kind, reader", [ ( chs.REUSE_SINCE_KIND, chs.reuse_merge_gate_since ), ( chs.SHORTLIST_SINCE_KIND, chs.reuse_shortlist_since ) ] )
def test_a_start_commit_setting_reads_blank_as_off_and_refuses_a_value_that_is_not_a_commit( kind, reader ):
    assert reader( fake_config( {} ), "demo" ) is None
    assert reader( fake_config( { chs.repo_key( "demo", kind ): " abc1234 " } ), "demo" ) == "abc1234"
    with pytest.raises( chs.CodeHealthSettingError, match=f"external repo demo {kind}: 'main' is not a commit" ):
        reader( fake_config( { chs.repo_key( "demo", kind ): "main" } ), "demo" )


def test_the_shipped_ini_starts_the_mobile_reuse_gate_at_tiffanys_commit_and_leaves_the_rest_off():
    from cosa.config.configuration_manager import ConfigurationManager
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    assert [ chs.reuse_merge_gate_since( config, n ) for n in ( "lupin", "lupin-mobile" ) ] == [ None, "464287fdbe27d98c8ee580da65f5740f303004f6" ]
    assert [ chs.reuse_shortlist_since( config, n ) for n in ( "lupin", "lupin-mobile" ) ] == [ None, None ]


# ── the runner: docstring-presence ────────────────────────────────────────

def docstring_settings( checkout, source_dirs="src", test_dirs="", exclude="", exclude_files="" ):
    """Ensures: the per-repo values of a repo that lists only the docstring-presence gate."""
    return fake_config( { chs.repo_key( "demo", chs.CHECKOUT_PATH_WORD ) : str( checkout ),
                          chs.repo_key( "demo", chs.MERGE_GATES_KIND )   : "docstring-presence",
                          chs.repo_key( "demo", chs.SOURCE_DIRS_KIND )   : source_dirs,
                          chs.repo_key( "demo", chs.TEST_DIRS_KIND )     : test_dirs,
                          chs.repo_key( "demo", chs.EXCLUDE_KIND )       : exclude,
                          chs.repo_key( "demo", chs.EXCLUDE_FILES_KIND ) : exclude_files } )


def commit_source( repo, files ):
    """Ensures: writes the given repo-relative files and commits them on the current branch."""
    for rel, text in files.items():
        ( repo / rel ).parent.mkdir( parents=True, exist_ok=True )
        ( repo / rel ).write_text( text, encoding="utf-8" )
    git( repo, "add", "." )
    git( repo, "commit", "-q", "-m", "source" )


def test_the_docstring_gate_is_on_the_menu_and_the_runner_accepts_it():
    assert "docstring-presence" in chs.MERGE_GATE_MENU
    assert chs.merge_gates( fake_config( { chs.repo_key( "demo", chs.MERGE_GATES_KIND ): "doclint,docstring-presence" } ), "demo" ) == [ "doclint", "docstring-presence" ]


def test_run_gate_refuses_a_new_undocumented_function_under_the_source_dirs_and_removes_the_copy( checkout, tmp_path ):
    commit_source( checkout, { "src/pkg/mod.py": "def bare():\n    return 1\n", "other/loose.py": "def outside():\n    return 2\n" } )
    out = io.StringIO()
    assert rg.run_gate( docstring_settings( checkout ), "demo", "docstring-presence", tmp_path / "run", out=out ) == rg.EXIT_FAILED
    text = out.getvalue()
    assert "src/pkg/mod.py:1: bare has no docstring" in text and "outside" not in text
    assert text.splitlines()[ -3: ] == [ "Total Tests: 2", "Passed: 1", "Failed: 1" ]
    assert worktree_count( checkout ) == 1


def test_run_gate_passes_documented_definitions_and_skips_the_configured_test_dirs( checkout, tmp_path ):
    commit_source( checkout, { "src/pkg/mod.py": 'def doc():\n    """Ensures: one."""\n    return 1\n', "src/checks/helper.py": "def bare():\n    return 1\n" } )
    out = io.StringIO()
    assert rg.run_gate( docstring_settings( checkout, test_dirs="src/checks" ), "demo", "docstring-presence", tmp_path / "run", out=out ) == rg.EXIT_OK
    assert out.getvalue().splitlines()[ -3: ] == [ "Total Tests: 2", "Passed: 2", "Failed: 0" ]


def test_with_the_builders_settings_a_helper_under_the_excluded_tests_folder_is_not_checked( checkout, tmp_path ):
    # the builder's onboarding: test dirs blank, `index exclude = tests`; the helper's name matches no test_* pattern
    commit_source( checkout, { "src/uhw_kernel/tests/fakes/fake_engine.py": "def fake():\n    return 1\n",
                               "src/uhw_kernel/core.py"                  : "def bare():\n    return 2\n" } )
    out      = io.StringIO()
    settings = docstring_settings( checkout, source_dirs="src/uhw_kernel", exclude="tests" )
    assert rg.run_gate( settings, "demo", "docstring-presence", tmp_path / "run", out=out ) == rg.EXIT_FAILED
    text = out.getvalue()
    assert "src/uhw_kernel/core.py:1: bare has no docstring" in text
    assert "fake_engine" not in text
    assert text.endswith( "Total Tests: 2\nPassed: 1\nFailed: 1\n" )


def test_a_non_blank_exclude_replaces_the_built_in_names_and_exclude_files_skips_by_path( checkout, tmp_path ):
    # `index exclude = fixtures` replaces the built-in names, so a tests/ helper is read again; the glob skips gen/
    commit_source( checkout, { "src/pkg/tests/helper.py"   : "def helper():\n    return 1\n",
                               "src/pkg/fixtures/data.py"  : "def data():\n    return 2\n",
                               "src/pkg/gen/made.py"       : "def made():\n    return 3\n" } )
    out      = io.StringIO()
    settings = docstring_settings( checkout, exclude="fixtures", exclude_files="src/pkg/gen/*.py" )
    assert rg.run_gate( settings, "demo", "docstring-presence", tmp_path / "run", out=out ) == rg.EXIT_FAILED
    text = out.getvalue()
    assert "src/pkg/tests/helper.py:1: helper has no docstring" in text
    assert "data" not in text.split( "Total Tests" )[ 0 ] and "made" not in text.split( "Total Tests" )[ 0 ]
    assert text.endswith( "Total Tests: 2\nPassed: 1\nFailed: 1\n" )


def test_the_docstring_gate_with_blank_source_dirs_is_not_checked_and_prints_no_summary( checkout, tmp_path ):
    commit_source( checkout, { "src/pkg/mod.py": "def bare():\n    return 1\n" } )
    out = io.StringIO()
    assert rg.main( [ "--repo", "demo", "--gate", "docstring-presence", "--run-dir", str( tmp_path / "run" ) ], out=out,
                    config=docstring_settings( checkout, source_dirs="" ) ) == rg.EXIT_NOT_CHECKED
    assert "no source dirs are set" in out.getvalue() and "Total Tests" not in out.getvalue()
    assert worktree_count( checkout ) == 1


def test_the_job_reads_the_docstring_gates_summary_block():
    counts = TestSuiteJob._parse_non_pytest_stdout( "docstring-presence", "x\nTotal Tests: 3\nPassed: 2\nFailed: 1\n" )
    assert ( counts[ "passed" ], counts[ "failed" ] ) == ( 2, 1 )


def test_a_path_that_is_not_a_folder_here_is_named_as_such( tmp_path ):
    out = io.StringIO()
    code = rg.main( [ "--repo", "demo", "--gate", "doclint", "--run-dir", str( tmp_path / "run" ) ], out=out,
                    config=settings( "demo", "/var/external-projects/no-such-repo" ) )
    assert code == rg.EXIT_NOT_CHECKED
    assert "/var/external-projects/no-such-repo is not a folder on this machine" in out.getvalue()
    assert "external repo demo path holds the path inside the test server" in out.getvalue()
    assert "no commit" not in out.getvalue() and "Total Tests" not in out.getvalue() and not ( tmp_path / "run" ).exists()
