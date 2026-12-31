"""The after-deploy check of one background job, against the shipped registry."""
import datetime
import json
import os
import runpy
import stat
import subprocess
import sys
import zoneinfo

import pytest

import cosa.rest.job_service as jsvc
from cosa.config.app_timezone import format_app_time
from cosa.repo.symindex.candidates.errors import CandidateError
from lupin_mcp import job_check as jchk
from lupin_mcp import job_summary as js

ROOT   = os.environ[ "LUPIN_ROOT" ]
LIB    = f"{ROOT}/src/scripts/lib/preflight-vm-lib.sh"
PREFLT = f"{ROOT}/src/scripts/preflight-vm.sh"
NY     = zoneinfo.ZoneInfo( "America/New_York" )
NOW    = datetime.datetime( 2026, 12, 8, 10, 35, tzinfo=NY )
JOB    = "context-tick"


class Deps( jsvc.LiveDeps ):
    """The live inputs with this machine's boot time and crontab held still."""

    def boot_time( self ):
        return NOW - datetime.timedelta( days=3 )

    def crontab_text( self ):
        return ""


@pytest.fixture
def root( tmp_path ):
    """A project root holding a copy of the shipped registry and nothing else."""
    conf = tmp_path / "src" / "conf"
    conf.mkdir( parents=True )
    ( conf / "job-registry.json" ).write_text( open( f"{ROOT}/src/conf/job-registry.json" ).read() )
    return tmp_path


def _report( root, minutes_ago, outcome="clean", **over ):
    """Write the summary job_run would leave for one attempt that began `minutes_ago`."""
    when    = ( NOW - datetime.timedelta( minutes=minutes_ago ) ).isoformat()
    attempt = { "started_at": when, "finished_at": when, "trigger": "cron", "outcome": outcome, "mode": None, **over }
    folder  = root / "io" / "jobs" / JOB
    folder.mkdir( parents=True, exist_ok=True )
    ( folder / "job-summary.json" ).write_text( json.dumps( js.build_summary( JOB, attempt, None, None, None ) ) )
    return when


def _check( root, capsys, job=JOB ):
    code = jchk.main( [ "--job", job, "--root", str( root ) ], now=NOW, deps=Deps( root, root / "data" ) )
    return code, capsys.readouterr().out


def test_a_tick_that_ran_minutes_ago_is_healthy_and_says_when( root, capsys ):
    when = _report( root, 6 )
    assert _check( root, capsys ) == ( 0, f"healthy: {JOB} last ran {format_app_time( when )} (clean)\n" )


def test_a_tick_that_stopped_two_days_ago_is_silent( root, capsys ):
    _report( root, 2 * 24 * 60 )
    code, out = _check( root, capsys )
    assert code == 1 and out.startswith( f"silent: {JOB}: Due " ) and "nothing since" in out


def test_a_tick_whose_last_run_failed_is_failing_and_names_the_failure_on_one_line( root, capsys ):
    _report( root, 6, "failed", stage="command", failure="exit 2\nthe sensor answered" )
    code, out = _check( root, capsys )
    assert code == 1 and out.startswith( f"failing: {JOB}: " ) and "exit 2 the sensor answered" in out and out.count( "\n" ) == 1


def test_a_tick_that_never_reported_is_unknown_not_healthy( root, capsys ):
    assert _check( root, capsys ) == ( 2, f"unknown: {JOB}: never reported\n" )


def test_a_job_the_registry_does_not_name_is_unknown( root, capsys ):
    assert _check( root, capsys, job="no-such-job" ) == ( 2, "unknown: the registry names no job 'no-such-job'\n" )


def test_an_unreadable_registry_is_unknown( tmp_path, capsys ):
    code, out = _check( tmp_path, capsys )
    assert code == 2 and out.startswith( "unknown: cannot read the job registry or settings: " )


def test_run_as_a_module_it_takes_the_root_clock_and_live_inputs_from_the_host( monkeypatch, capsys ):
    monkeypatch.setattr( os, "environ", os.environ.copy() )                 # the run settings it loads stay in this test
    monkeypatch.setattr( sys, "argv", [ "job_check", "--job", "no-such-job" ] )
    monkeypatch.delitem( sys.modules, "lupin_mcp.job_check" )
    with pytest.raises( SystemExit ) as done:
        runpy.run_module( "lupin_mcp.job_check", run_name="__main__" )
    assert done.value.code == 2 and capsys.readouterr().out.endswith( "unknown: the registry names no job 'no-such-job'\n" )


def test_settings_that_cannot_be_read_are_unknown_not_a_traceback( root, monkeypatch, capsys ):
    def no_settings( _root ):
        raise CandidateError( "DEPENDENCY_MISSING", "no ConfigurationManager in this process" )
    monkeypatch.setattr( os, "environ", os.environ.copy() )
    monkeypatch.setattr( jchk, "data_dir", no_settings )
    code = jchk.main( [ "--job", JOB, "--root", str( root ) ], now=NOW )
    assert code == 2 and capsys.readouterr().out == "unknown: cannot read the job registry or settings: DEPENDENCY_MISSING: no ConfigurationManager in this process\n"


def _lib( tmp_path, body ):
    """Run pfv_job_health with a stand-in interpreter whose script is `body`."""
    fake = tmp_path / "python"
    fake.write_text( "#!/bin/bash\n" + body )
    fake.chmod( fake.stat().st_mode | stat.S_IEXEC )
    done = subprocess.run( [ "bash", "-c", f'source "{LIB}"; pfv_job_health "{fake}" /srv/lupin {JOB}' ], capture_output=True, text=True, timeout=30 )
    return done.stdout, done.returncode


@pytest.mark.parametrize( "line,rc", [ ( "healthy: ran", 0 ), ( "silent: stopped", 1 ), ( "failing: broke", 1 ), ( "behind: slow", 1 ), ( "unknown: never reported", 2 ) ] )
def test_the_lib_passes_the_verdict_and_its_code_through( tmp_path, line, rc ):
    assert _lib( tmp_path, f"echo '{line}'; exit {rc}\n" ) == ( line, rc )


@pytest.mark.parametrize( "body", [ "exit 1\n", "echo 'Traceback: boom' >&2; exit 1\n", "echo 'healthy: ran'; exit 1\n", "echo 'silent: x'; exit 0\n" ] )
def test_the_lib_never_reads_a_crash_or_a_mismatch_as_a_verdict( tmp_path, body ):
    out, rc = _lib( tmp_path, body )
    assert rc == 2 and out.startswith( "unknown: " )


def test_the_lib_asks_the_module_about_that_root_and_job( tmp_path ):
    body = 'echo "healthy: $* root=$LUPIN_ROOT path=$PYTHONPATH"\n'
    assert _lib( tmp_path, body ) == ( f"healthy: -m lupin_mcp.job_check --job {JOB} root=/srv/lupin path=/srv/lupin/src", 0 )


@pytest.mark.parametrize( "answer,rc,tag,words", [
    ( "healthy: context-tick last ran now (clean)", 0, "[OK]",   "context tick is running: context-tick last ran now (clean)" ),
    ( "silent: context-tick: Due 10:29, nothing since.", 1, "[WARN]", "context tick is NOT healthy, so an over-budget session may warn nobody: silent: context-tick" ),
    ( "unknown: context-tick: never reported", 2, "[UNKN]", "cannot tell whether the context tick is running: context-tick: never reported" ),
] )
def test_preflight_prints_each_verdict_as_its_own_line( tmp_path, answer, rc, tag, words ):
    """Runs the shipped context tick block with the lib's answer and report() stubbed."""
    text  = open( PREFLT ).read()
    block = text[ text.index( "# B15" ):text.index( "# B11" ) ]
    stubs = f"""pfv_job_health() {{ printf '%s' '{answer}'; return {rc}; }}
report() {{ case "$1:$2" in pass:*) t='[OK]' ;; fail:WARN) t='[WARN]' ;; unknown:WARN) t='[UNKN]' ;; *) t="[$1:$2]" ;; esac; printf '%s %s\\n' "$t" "$3"; }}
cron_py='OK:/venv/bin/python'; REPO_ROOT=/srv/lupin
"""
    done = subprocess.run( [ "bash", "-c", stubs + block ], capture_output=True, text=True, timeout=30 )
    assert done.stdout.startswith( f"{tag} " ) and words in done.stdout and done.stdout.count( "\n" ) == 1


def test_preflight_says_nothing_about_the_tick_when_no_interpreter_can_run_cron_jobs():
    """The interpreter check already blocks on that; a second line would only repeat it."""
    text  = open( PREFLT ).read()
    block = text[ text.index( "# B15" ):text.index( "# B11" ) ]
    done  = subprocess.run( [ "bash", "-c", "report() { echo called; }; cron_py='NONE:x'; REPO_ROOT=/srv\n" + block ], capture_output=True, text=True, timeout=30 )
    assert done.stdout == "" and done.returncode == 0
