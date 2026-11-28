"""
The test suite job reads a run that did not finish as red, whatever it counted.

A collection error, an interrupted session, a killed process and a conftest that fails the run each end
with a non-zero exit. The junit file can still hold only passes, and a verdict read from counts alone is
then green. Most tests replace the runner with a fake process; one runs a real pytest session.
"""

import shlex
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from cosa.agents.test_suite import job as job_mod
from cosa.agents.test_suite.job import TestSuiteJob


@pytest.fixture( autouse=True )
def _artifacts_under_tmp( tmp_path, monkeypatch ):
    """Keep the job's logs and junit file out of the real artifact folder."""
    monkeypatch.setattr( TestSuiteJob, "_ARTIFACT_DIR", str( tmp_path ) )
    monkeypatch.setattr( TestSuiteJob, "_log_symlink_path", classmethod( lambda cls, suite_type: str( tmp_path / f"{suite_type}-latest.log" ) ) )


def _suite_result( tmp_path, monkeypatch, exit_code, passed=0, failed=0, errors=0, skipped=0 ):
    """Run _run_suite for integration on a fake runner; return the parsed result and verdict."""
    script = tmp_path / job_mod.SUITE_SCRIPTS[ "integration" ]
    script.parent.mkdir( parents=True, exist_ok=True )
    script.write_text( "#!/usr/bin/env bash\n" )

    class NoOutput:
        def readline( self ): return ""
        def read( self ): return ""

    class FakeProc:
        def __init__( self ):
            self.stdout     = NoOutput()
            self.returncode = exit_code
        def poll( self ): return exit_code
        def wait( self, timeout=None ): return exit_code
        def terminate( self ): pass
        def kill( self ): pass

    def fake_popen( cmd, **kwargs ):
        path  = next( arg.split( "=", 1 )[ 1 ] for arg in cmd if arg.startswith( "--junit-xml=" ) )
        total = passed + failed + errors + skipped
        with open( path, "w" ) as handle:
            handle.write( f'<testsuites><testsuite tests="{total}" failures="{failed}" errors="{errors}" skipped="{skipped}"></testsuite></testsuites>' )
        return FakeProc()

    monkeypatch.setattr( job_mod.subprocess, "Popen", fake_popen )
    job    = TestSuiteJob( test_types=[ "integration" ], user_id="u", user_email="t@example.com", session_id="s" )
    result = job._run_suite( "integration", str( tmp_path ) )
    verdict = TestSuiteJob._classify_outcome(
        result[ "passed" ], result[ "failed" ], result[ "errors" ], result[ "skipped" ],
        collection_error=result[ "collection_diagnosis" ] is not None and result[ "failed" ] + result[ "errors" ] == 0 )
    return result, verdict


def test_a_collection_error_turns_the_gate_red( tmp_path, monkeypatch ):
    result, verdict = _suite_result( tmp_path, monkeypatch, exit_code=2, errors=3 )
    assert ( result[ "errors" ], verdict ) == ( 3, "FAILED" )


@pytest.mark.parametrize( "exit_code", [ 2, 3, 4, 137, -9 ] )
def test_a_session_that_aborts_after_some_passes_is_red( tmp_path, monkeypatch, exit_code ):
    result, verdict = _suite_result( tmp_path, monkeypatch, exit_code=exit_code, passed=5 )
    assert ( result[ "passed" ], result[ "errors" ], verdict ) == ( 5, 1, "FAILED" )
    assert f"exit {exit_code}" in result[ "error" ]


def test_a_session_that_aborts_after_only_skips_is_red( tmp_path, monkeypatch ):
    result, verdict = _suite_result( tmp_path, monkeypatch, exit_code=2, skipped=2 )
    assert ( result[ "errors" ], verdict ) == ( 1, "FAILED" )


def test_a_session_that_exits_0_with_only_passes_stays_green( tmp_path, monkeypatch ):
    result, verdict = _suite_result( tmp_path, monkeypatch, exit_code=0, passed=5 )
    assert ( result[ "errors" ], verdict ) == ( 0, "PASSED" )


def test_a_session_that_exits_1_with_only_passes_is_red( tmp_path, monkeypatch ):
    result, verdict = _suite_result( tmp_path, monkeypatch, exit_code=1, passed=5 )
    assert ( result[ "errors" ], verdict ) == ( 1, "FAILED" )


def test_the_real_pytest_runner_reads_a_conftest_that_fails_the_run( tmp_path ):
    """Real bash, real pytest: every test passes and the conftest sets exit status 1."""
    suite = tmp_path / "suite"
    suite.mkdir()
    ( suite / "conftest.py" ).write_text( "def pytest_sessionfinish( session, exitstatus ): session.exitstatus = 1\n" )
    ( suite / "test_passes.py" ).write_text( "def test_one(): pass\ndef test_two(): pass\n" )
    ( suite / "pytest.ini" ).write_text( "[pytest]\n" )
    script = tmp_path / job_mod.SUITE_SCRIPTS[ "integration" ]
    script.parent.mkdir( parents=True, exist_ok=True )
    script.write_text( f'#!/usr/bin/env bash\nexec "{sys.executable}" -m pytest "{suite}" -c "{suite}/pytest.ini" -p no:cacheprovider "$@"\n' )
    job    = TestSuiteJob( test_types=[ "integration" ], user_id="u", user_email="t@example.com", session_id="s" )
    result = job._run_suite( "integration", str( tmp_path ) )
    verdict = TestSuiteJob._classify_outcome( result[ "passed" ], result[ "failed" ], result[ "errors" ], result[ "skipped" ] )
    assert ( result[ "passed" ], result[ "failed" ], result[ "exit_code" ], verdict ) == ( 2, 0, 1, "FAILED" )


def test_a_failing_session_keeps_its_own_counts( tmp_path, monkeypatch ):
    result, verdict = _suite_result( tmp_path, monkeypatch, exit_code=2, passed=4, failed=1 )
    assert ( result[ "failed" ], result[ "errors" ], verdict ) == ( 1, 0, "FAILED" )


def test_a_run_with_no_counts_at_all_gains_no_error( tmp_path, monkeypatch ):
    result, verdict = _suite_result( tmp_path, monkeypatch, exit_code=2 )
    assert result[ "errors" ] == 0 and verdict != "PASSED"


def _counted( tmp_path, monkeypatch, suite_type, exit_code, **counts ):
    """Run one suite's _run_suite with its parsers answering `counts`; return result and verdict."""
    script = tmp_path / job_mod.SUITE_SCRIPTS[ suite_type ]
    script.parent.mkdir( parents=True, exist_ok=True )
    script.write_text( "#!/usr/bin/env bash\n" )
    answer = dict( { "passed": 0, "failed": 0, "errors": 0, "skipped": 0, "not_executed": 0, "failures": [] }, **counts )
    junit  = suite_type in job_mod.SUITES_SUPPORTING_JUNIT_XML
    empty  = dict( answer, passed=0, failed=0, errors=0, skipped=0, not_executed=0 )
    monkeypatch.setattr( TestSuiteJob, "_parse_junit_xml", staticmethod( lambda path: dict( answer if junit else empty ) ) )
    monkeypatch.setattr( TestSuiteJob, "_parse_non_pytest_stdout", staticmethod( lambda suite, stdout: dict( answer ) ) )
    proc = MagicMock( returncode=exit_code )
    proc.stdout.readline.return_value = ""
    proc.stdout.read.return_value     = ""
    proc.poll.return_value            = exit_code
    proc.wait.return_value            = exit_code
    monkeypatch.setattr( job_mod.subprocess, "Popen", lambda cmd, **kwargs: proc )
    job    = TestSuiteJob( test_types=[ suite_type ], user_id="u", user_email="t@example.com", session_id="s" )
    result = job._run_suite( suite_type, str( tmp_path ) )
    return result, TestSuiteJob._classify_outcome(
        result[ "passed" ], result[ "failed" ], result[ "errors" ], result[ "skipped" ], result.get( "not_executed", 0 ),
        coverage_miss=bool( result.get( "coverage_threshold_failures" ) ) )


@pytest.mark.parametrize( "suite_type", sorted( job_mod.SUITE_SCRIPTS ) )
def test_an_aborted_run_reads_as_failed_in_every_suite( suite_type, tmp_path, monkeypatch ):
    result, verdict = _counted( tmp_path, monkeypatch, suite_type, exit_code=2, passed=5 )
    assert ( result[ "errors" ], verdict ) == ( 1, "FAILED" )


def test_a_suite_with_no_junit_file_is_red_on_exit_1( tmp_path, monkeypatch ):
    result, verdict = _counted( tmp_path, monkeypatch, "websocket", exit_code=1, passed=5 )
    assert ( result[ "errors" ], verdict ) == ( 1, "FAILED" )


def test_a_tier_that_did_not_run_keeps_its_own_verdict( tmp_path, monkeypatch ):
    result, verdict = _counted( tmp_path, monkeypatch, "websocket", exit_code=2, passed=5, not_executed=1 )
    assert ( result[ "errors" ], verdict ) == ( 0, "NOT EXECUTED" )


def _whole_job( tmp_path, monkeypatch, second ):
    """Run a two-suite job whose first suite passes; `second` is the other suite's result."""
    passing = { "passed": 5, "failed": 0, "skipped": 0, "errors": 0, "exit_code": 0, "log_path": None, "duration": 0.1 }
    results = { "integration": passing, "e2e": dict( { "passed": 0, "failed": 0, "skipped": 0, "errors": 0, "log_path": None, "duration": 0.1 }, **second ) }
    monkeypatch.setattr( job_mod.cu, "get_project_root", lambda: str( tmp_path ) )
    monkeypatch.setattr( TestSuiteJob, "_preflight_assert_exclusive_test_db", lambda self: None )
    monkeypatch.setattr( TestSuiteJob, "_run_suite", lambda self, suite_type, root: dict( results[ suite_type ] ) )
    monkeypatch.setattr( TestSuiteJob, "_reset_state_between_suites", lambda self, before, after: None )
    voice = MagicMock()
    voice.notify = AsyncMock()
    monkeypatch.setattr( "cosa.agents.test_suite.voice_io", voice )
    job = TestSuiteJob( test_types=[ "integration", "e2e" ], user_id="u", user_email="t@example.com", session_id="s" )
    job.do_all()
    return job


@pytest.mark.parametrize( "exit_code", [ 137, 3, 0 ] )
def test_a_suite_that_counted_nothing_blocks_all_passed_beside_a_passing_one( exit_code, tmp_path, monkeypatch ):
    job = _whole_job( tmp_path, monkeypatch, { "exit_code": exit_code } )
    assert job.cost_summary[ "all_passed" ] is False
    assert job.suite_results[ "e2e" ][ "not_executed" ] == 1


def test_two_suites_that_both_pass_still_read_all_passed( tmp_path, monkeypatch ):
    job = _whole_job( tmp_path, monkeypatch, { "passed": 2, "exit_code": 0 } )
    assert job.cost_summary[ "all_passed" ] is True


# Each pyramid member's success output: the last lines its real runner prints, or None for a pytest runner,
# which reports through the junit file the job asks for.
_SUCCESS_OUTPUT = {
    "typecheck"    : "Total Tests: 3\nPassed: 3\nFailed: 0",
    "stylelint"    : "Total Tests: 9\nPassed: 9\nFailed: 0",
    "doclint"      : "Total Tests: 12\nPassed: 12\nFailed: 0",
    "reuse"        : "Passed: 2241\nFailed: 0",
    "unit"         : None,
    "cosa"         : None,
    "coverage"     : "COVERAGE GATE PASSED",
    "typescript"   : "# tests 4\n# pass 4\n# fail 0\n# skipped 0",
    "smoke"        : None,
    "docker_smoke" : "Total Tests: 48\nPassed: 48\nFailed: 0\nSkipped: 0",
    "websocket"    : "Total Tests: 10\nPassed: 10\nFailed: 0",
    "integration"  : None,
    "e2e_a"        : None,
    "e2e_b"        : None,
}

_JUNIT_RUNNER = """for arg in "$@"; do case "$arg" in --junit-xml=*)
echo '<testsuites><testsuite tests="2" failures="0" errors="0" skipped="0"></testsuite></testsuites>' > "${arg#*=}";; esac; done
"""


def _runner( root, suite_type, output, exit_code=0 ):
    """Write a bash runner for a suite that prints `output`, or the junit file when None."""
    script = root / job_mod.SUITE_SCRIPTS[ suite_type ]
    script.parent.mkdir( parents=True, exist_ok=True )
    body = _JUNIT_RUNNER if output is None else f"printf '%s\\n' {shlex.quote( output )}\n"
    script.write_text( f"#!/usr/bin/env bash\n{body}exit {exit_code}\n" )


@pytest.mark.parametrize( "suite_type", job_mod.ALL_SUITE_COMPONENTS )
def test_every_pyramid_member_counts_something_when_it_succeeds( suite_type, tmp_path ):
    _runner( tmp_path, suite_type, _SUCCESS_OUTPUT[ suite_type ] )
    job    = TestSuiteJob( test_types=[ suite_type ], user_id="u", user_email="t@example.com", session_id="s" )
    result = job._run_suite( suite_type, str( tmp_path ) )
    assert result[ "passed" ] > 0
    assert ( result[ "failed" ], result[ "errors" ], result.get( "not_executed", 0 ) ) == ( 0, 0, 0 )


@pytest.mark.parametrize( "exit_code, last_line, counts, all_passed", [
    ( 0, "COVERAGE GATE PASSED",                                ( 1, 0, 0 ), True ),
    ( 1, "COVERAGE GATE FAILED  (frame_exit=$FRAME_EXIT floor_exit=$FLOOR_EXIT)", ( 0, 1, 0 ), False ),
    ( 2, "COVERAGE GATE INCONCLUSIVE  (no data)",               ( 0, 0, 1 ), False ),
    ( 3, "",                                                    ( 0, 0, 1 ), False ),
    ( 4, "COVERAGE GATE REFUSED - THE TREE MOVED WHILE THIS RUN WAS MEASURING IT.", ( 0, 0, 1 ), False ),
    ( 6, "",                                                    ( 0, 0, 1 ), False ),
] )
def test_the_coverage_gate_is_counted_from_its_exit_code_beside_a_passing_suite( exit_code, last_line, counts, all_passed, tmp_path, monkeypatch ):
    gate = Path( __file__ ).resolve().parents[ 1 ] / "run-coverage-gate.sh"
    assert last_line in gate.read_text()
    _runner( tmp_path, "integration", None )
    _runner( tmp_path, "coverage", last_line, exit_code )
    monkeypatch.setattr( job_mod.cu, "get_project_root", lambda: str( tmp_path ) )
    monkeypatch.setattr( TestSuiteJob, "_preflight_assert_exclusive_test_db", lambda self: None )
    monkeypatch.setattr( TestSuiteJob, "_reset_state_between_suites", lambda self, before, after: None )
    monkeypatch.setattr( TestSuiteJob, "_attest_tier_run", lambda self, suite_type, result, started_at: None )
    voice = MagicMock()
    voice.notify = AsyncMock()
    monkeypatch.setattr( "cosa.agents.test_suite.voice_io", voice )
    job = TestSuiteJob( test_types=[ "integration", "coverage" ], user_id="u", user_email="t@example.com", session_id="s" )
    job.do_all()
    result = job.suite_results[ "coverage" ]
    assert ( result[ "passed" ], result[ "failed" ], result.get( "not_executed", 0 ) ) == counts
    assert result[ "errors" ] == 0
    assert job.cost_summary[ "all_passed" ] is all_passed
