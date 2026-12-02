"""
The job rows, run lines and green days that let code health run on a second repo.

Venue: :7999-eligible. Every file is written under the test's temporary folder.
"""
import argparse
import contextlib
import datetime
import functools
import io
import json
import pathlib
import subprocess
import types
import zoneinfo

import pytest

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import librarian_tick as lt
from cosa.repo.symindex import spec as sp
from cosa.repo.symindex import vector_refresh as vr
from cosa.repo.symindex.candidates.errors import CandidateError
from cosa.rest import job_service as svc
from cosa.utils import polling
from lupin_mcp.cron_switch_read import parse_switch, switch_key
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import cron_generate as cg
from tests.unit.second_repo_helpers import LayeredSettings, mobile_index_keys_blank
from lupin_mcp import duplicate_check_history as history
from lupin_mcp import job_run
from lupin_mcp import job_summary as js
from lupin_mcp import job_summary_adapters as jsa

MOBILE      = "/mnt/DATA01/include/www.deepily.ai/projects/lupin-mobile"
ENTRY       = "/work/lupin/src/scripts/cron-job.sh"
DUPLICATES  = "duplicate-check-lupin-mobile"
LIBRARIAN   = "wiki-librarian-lupin-mobile"
VECTORS     = "vector-refresh-lupin-mobile"
CONFIG_ARGS = "LUPIN_CONFIG_MGR_CLI_ARGS='config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id=Lupin:+Development'"
AT          = "2026-11-29T10:30:00-05:00"
ON          = types.SimpleNamespace( get_required=lambda key, return_type="string": "true" )


@pytest.fixture
def registry( monkeypatch ):
    """Ensures: returns the committed registry, with this host's paths fixed."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", "/fleet" )
    monkeypatch.setenv( "HOME", "/home/someone" )
    return jr.load_registry( cu.get_project_root() )


def row( registry, name ):
    """Ensures: returns the registry row of one job."""
    return next( j for j in registry[ "jobs" ] if j[ "job" ] == name )


def picked( entry, *keys ):
    """Ensures: returns the values of those keys, None for an absent one."""
    return tuple( entry.get( k ) for k in keys )


def test_the_duplicate_check_row_of_the_mobile_app( registry ):
    entry = row( registry, DUPLICATES )
    assert picked( entry, "repo", "repo_root", "enabled_key", "owner", "cron_tag" ) == (
        "lupin-mobile", MOBILE, "cron job duplicate-check-lupin-mobile enabled", "tiffany", "duplicate-check-daily-lupin-mobile" )
    assert picked( entry, "correlation_key", "detail_link", "summary_path", "lock_path", "cron_log" ) == (
        "epic:dupcheck-lupin-mobile-", "/app/duplicate-check?repo=lupin-mobile", "{code_health}/duplicate-check-daily/job-summary.json",
        "{code_health}/duplicate-check-daily/run.lock", "{code_health}/duplicate-check-daily/daily.log" )
    assert entry[ "schedule" ] == [ { "cron": "30 10-22 * * *" }, { "after_boot_seconds": 600 } ]
    assert entry[ "run" ] == { "argv": row( registry, "duplicate-check-lupin" )[ "run" ][ "argv" ], "env": { "COSA_VOICE_MANAGERS__LUPIN_MOBILE": "tiffany" } }


def test_the_librarian_row_of_the_mobile_app( registry ):
    entry = row( registry, LIBRARIAN )
    assert picked( entry, "repo", "repo_root", "enabled_key", "owner", "cron_tag" ) == (
        "lupin-mobile", MOBILE, "cron job wiki-librarian-lupin-mobile enabled", "tiffany", "wiki-librarian-tick-lupin-mobile" )
    assert picked( entry, "correlation_key", "rollup_prefix", "summary_path", "cron_log", "detail_link" ) == (
        "epic:wiki-librarian-lupin-mobile", "[LUPIN] wiki-librarian rollup (lupin-mobile): ", "{data}/librarian/job-summary.json", "{data}/librarian/librarian.log", None )
    assert entry[ "schedule" ] == [ { "cron": "47 10 * * *" }, { "after_boot_seconds": 240 } ]
    assert entry[ "run" ] == { "argv": row( registry, "wiki-librarian-lupin" )[ "run" ][ "argv" ], "env": { "COSA_VOICE_MANAGERS__LUPIN_MOBILE": "tiffany" } }


def test_the_mobile_rows_generate_these_cron_lines( registry ):
    got = [ line for name in ( DUPLICATES, LIBRARIAN ) for line in cg.lines_for_job( row( registry, name ), "/work/lupin", "/fleet/lupin/reuse-review", {}, registry[ "defaults" ] ) if "--catch-up-hours" not in line ]
    daily, tick = "/fleet/lupin-mobile/code-health/duplicate-check-daily/daily.log", "/fleet/lupin-mobile/reuse-review/librarian/librarian.log"
    flag  = f"--root {MOBILE}"
    assert got == [
        f"30 10-22 * * * {CONFIG_ARGS} {ENTRY} {DUPLICATES} cron {flag} >> {daily} 2>&1 # duplicate-check-daily-lupin-mobile",
        f"@reboot sleep 600 && {CONFIG_ARGS} {ENTRY} {DUPLICATES} boot {flag} >> {daily} 2>&1 # duplicate-check-daily-lupin-mobile",
        f"47 10 * * * {CONFIG_ARGS} {ENTRY} {LIBRARIAN} cron {flag} >> {tick} 2>&1 # wiki-librarian-tick-lupin-mobile",
        f"@reboot sleep 240 && {CONFIG_ARGS} {ENTRY} {LIBRARIAN} boot {flag} >> {tick} 2>&1 # wiki-librarian-tick-lupin-mobile",
    ]


def test_each_mobile_job_has_a_switch_the_one_parse_rule_reads( registry ):
    """
    Each mobile row names its own switch, and its committed value parses.

    The rows shipped off. Rick switched them on, 30 Nov 2026 (8822e6dc2, 4994bf3ea), so the value is theirs.
    """
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    for name in ( DUPLICATES, LIBRARIAN, VECTORS ):
        assert row( registry, name )[ "enabled_key" ] == switch_key( name )
        assert parse_switch( config.get_required( switch_key( name ) ) ) in ( True, False ), name


def test_a_mobile_shaped_tree_with_blank_index_keys_gets_the_detected_spec( tmp_path ):
    """The committed mobile keys are blanked, so this reads detection."""
    root = tmp_path / "lupin-mobile"
    for folder in ( "lib", "tool", "src/scripts" ): ( root / folder ).mkdir( parents=True )
    ( root / "pubspec.yaml" ).write_text( "name: x\n" )
    spec     = sp.spec_for( root, LayeredSettings( mobile_index_keys_blank(), ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) ), "lupin-mobile" )
    detected = sp.detected_spec( root.resolve() )
    for field in ( "py_roots", "js_roots", "dart_roots", "skip_parts" ):
        assert getattr( spec, field ) == getattr( detected, field ), field
    assert root.resolve() / "tool" not in spec.py_roots


def test_the_vector_refresh_row_of_the_mobile_app( registry ):
    entry, lupins = row( registry, VECTORS ), row( registry, "vector-refresh-lupin" )
    assert picked( entry, "repo", "repo_root", "enabled_key", "owner", "cron_tag", "green_rule" ) == (
        "lupin-mobile", MOBILE, "cron job vector-refresh-lupin-mobile enabled", "tiffany", "reuse-vector-refresh-lupin-mobile", "vector_refresh" )
    assert picked( entry, "summary_path", "lock_path", "cron_log" ) == ( "{data}/refresh/job-summary.json", "{data}/vector-build.lock", "{data}/refresh/refresh.log" )
    assert entry[ "schedule" ] == [ { "cron": "17 11 * * *" }, { "after_boot_seconds": 360 } ]
    assert entry[ "run" ] == { "argv": lupins[ "run" ][ "argv" ], "env": { **lupins[ "run" ][ "env" ], "COSA_VOICE_MANAGERS__LUPIN_MOBILE": "tiffany" } }
    starts = [ s[ "cron" ] for j in registry[ "jobs" ] if j.get( "cron_managed" ) for s in j[ "schedule" ] if "cron" in s ]
    assert starts.count( "17 11 * * *" ) == 1, "no other cron job starts at the same minute"


def test_the_mobile_vector_row_generates_these_cron_lines( registry ):
    out = [ line for line in cg.lines_for_job( row( registry, VECTORS ), "/work/lupin", "/fleet/lupin/reuse-review", {}, registry[ "defaults" ] ) if "--catch-up-hours" not in line ]
    log = "/fleet/lupin-mobile/reuse-review/refresh/refresh.log"
    assert out == [
        f"17 11 * * * {CONFIG_ARGS} {ENTRY} {VECTORS} cron --root {MOBILE} >> {log} 2>&1 # reuse-vector-refresh-lupin-mobile",
        f"@reboot sleep 360 && {CONFIG_ARGS} {ENTRY} {VECTORS} boot --root {MOBILE} >> {log} 2>&1 # reuse-vector-refresh-lupin-mobile" ]


def test_the_refresh_script_lets_a_later_root_win( tmp_path ):
    """The script names its own root first, so the row's --root must come after it."""
    seen = tmp_path / "argv"
    fake = tmp_path / "python"
    fake.write_text( f'#!/usr/bin/env bash\n[ "$1" = "-c" ] || printf "%s\\n" "$@" > {seen}\n' )
    fake.chmod( 0o755 )
    env = { "PATH": "/usr/bin:/bin", "HOME": str( tmp_path ), "LUPIN_ROOT": str( tmp_path ), "REUSE_VECTOR_REFRESH_PYTHON": str( fake ), "REUSE_VECTOR_REFRESH_PATH": "/usr/bin:/bin" }
    script = pathlib.Path( cu.get_project_root(), "src/scripts/reuse-vector-refresh.sh" )
    subprocess.run( [ "bash", str( script ), "--root", MOBILE ], env=env, check=True, capture_output=True )
    argv  = seen.read_text().splitlines()
    roots = [ argv[ i + 1 ] for i, word in enumerate( argv ) if word == "--root" ]
    assert roots == [ str( tmp_path ), MOBILE ]
    parsed = argparse.ArgumentParser()
    parsed.add_argument( "--root" )
    assert parsed.parse_known_args( argv )[ 0 ].root == MOBILE


class Spawner:
    """A stand-in for Popen that keeps its call."""

    def __init__( self ): self.calls = []

    def __call__( self, argv, **kw ):
        """Ensures: records the call and returns a finished child."""
        self.calls.append( ( argv, kw ) )
        return types.SimpleNamespace( pid=1, wait=lambda: None )


@pytest.mark.parametrize( "name", [ DUPLICATES, LIBRARIAN, VECTORS ] )
def test_run_now_of_a_mobile_row_names_its_root_and_its_row( name, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "fleet" ) )
    root = tmp_path / "lupin"
    ( root / "src" / "conf" ).mkdir( parents=True )
    ( root / jr.REGISTRY_FILE ).write_text( pathlib.Path( cu.get_project_root(), jr.REGISTRY_FILE ).read_text() )
    deps, spawn = types.SimpleNamespace( lock_held=lambda path: False, in_container=lambda: False ), Spawner()
    status, _ = svc.run_now( str( root ), tmp_path / "data", name, None, deps, datetime.datetime.now().astimezone(), spawn )
    argv, kw = spawn.calls[ 0 ]
    assert status == 200 and argv[ -2: ] == [ "--root", MOBILE ]
    assert kw[ "env" ][ "LUPIN_JOB_NAME" ] == name and kw[ "env" ][ "LUPIN_JOB_TRIGGER" ] == "hand"


@pytest.mark.parametrize( "extra, root", [ ( [], MOBILE ), ( [ "--root", "/vm/mobile" ], "/vm/mobile" ) ] )
def test_a_typed_run_of_a_mobile_row_takes_its_root_once_and_records_hand( extra, root, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "fleet" ) )
    seen = {}
    def runner( command, **kw ):
        """Ensures: records the command and environment, then fails so a record is written."""
        seen.update( command=command, env=kw[ "env" ] )
        return types.SimpleNamespace( returncode=1, stdout="", stderr="" )
    env = { "LUPIN_ROOT": cu.get_project_root() }
    assert job_run.main( [ "--job", LIBRARIAN, "--from-registry", *extra ], env, runner, config=ON ) == 1
    assert seen[ "command" ].count( "--root" ) == 1 and seen[ "command" ][ -2: ] == [ "--root", root ]
    assert seen[ "env" ][ "LUPIN_JOB_NAME" ] == LIBRARIAN and seen[ "env" ][ "LUPIN_JOB_TRIGGER" ] == "hand"


def switch_config( name, value, live ):
    """Ensures: returns a configuration reading value for this switch, over a live value."""
    key  = switch_key( name )
    base = LayeredSettings( { key: live }, ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) )
    return LayeredSettings( { key: value }, base )


@pytest.mark.parametrize( "live", [ "true", "false" ] )
@pytest.mark.parametrize( "name", [ DUPLICATES, LIBRARIAN, VECTORS ] )
def test_a_mobile_row_whose_switch_is_false_records_a_disabled_run( name, live, tmp_path, monkeypatch ):
    """With the scratch switch off, a scheduled run of a mobile row starts nothing."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "fleet" ) )
    config, ran = switch_config( name, "false", live ), []
    env         = { "LUPIN_ROOT": cu.get_project_root() }
    assert job_run.main( [ "--job", name, "--trigger", "cron", "--from-registry" ], env, lambda command, **kw: ran.append( command ), config=config ) == 0
    record, = ( tmp_path / "fleet" ).rglob( "job-summary.json" )
    last    = js.read_summary( record )[ "last_attempt" ]
    assert ran == [] and ( last[ "outcome" ], last[ "trigger" ] ) == ( "disabled", "cron" )


def test_the_day_comes_from_the_configured_zone_when_none_is_named( monkeypatch ):
    lines = [ wiki( started_at="2026-11-30T04:59:00+00:00" ), wiki( started_at="2026-11-30T05:01:00+00:00" ) ]
    monkeypatch.setattr( "cosa.config.app_timezone.get_app_zone", lambda config: zoneinfo.ZoneInfo( "UTC" ) )
    assert js.green_days( lines, "librarian" )[ "green" ] == 1


def registry_tree( tmp_path, monkeypatch, **entry ):
    """Ensures: returns the environment of a root whose registry holds the one job j."""
    from cosa.repo.symindex import paths
    ( tmp_path / "src" / "conf" ).mkdir( parents=True )
    base = { "job": "j", "title": "J", "description": "Does a small thing.", "owner": "cheech", "summary_path": "{root}/out/job-summary.json" }
    ( tmp_path / jr.REGISTRY_FILE ).write_text( json.dumps( { "schema": "job-registry/1", "defaults": { "run_env": {} }, "jobs": [ { **base, **entry } ] } ) )
    monkeypatch.setattr( paths, "data_dir", lambda root: tmp_path / "data" )
    return { "LUPIN_ROOT": str( tmp_path ) }


def exits( code ):
    """Ensures: returns a runner that ends with the code."""
    return lambda command, **kw: types.SimpleNamespace( returncode=code, stdout="", stderr="" )


@pytest.mark.parametrize( "argv, trigger", [ ( [], "hand" ), ( [ "--trigger", "cron" ], "cron" ), ( [ "--trigger", "boot" ], "boot" ) ] )
def test_a_wrapped_command_records_the_trigger_it_was_given_else_hand( argv, trigger, tmp_path, monkeypatch ):
    env = registry_tree( tmp_path, monkeypatch )
    assert job_run.main( [ "--job", "j", *argv, "--", "echo" ], env, exits( 0 ), config=ON ) == 0
    assert js.read_summary( tmp_path / "out" / "job-summary.json" )[ "last_attempt" ][ "trigger" ] == trigger


@pytest.mark.parametrize( "rule", [ "librarian", "vector_refresh" ] )
def test_a_job_that_crashed_before_its_own_record_leaves_a_run_line( rule, tmp_path, monkeypatch ):
    env = registry_tree( tmp_path, monkeypatch, own_summary=True, green_rule=rule )
    assert job_run.main( [ "--job", "j", "--trigger", "boot", "--", "echo" ], env, exits( 9 ), config=ON ) == 9
    line, = history.read_lines( tmp_path / "out" )
    assert ( line[ "job" ], line[ "outcome" ], line[ "trigger" ], line[ "reason" ] ) == ( "j", "failed", "boot", "exit 9" )


def test_a_crashed_duplicate_check_leaves_a_line_in_its_history_shape( tmp_path, monkeypatch ):
    env = registry_tree( tmp_path, monkeypatch, own_summary=True, green_rule="duplicate_check" )
    assert job_run.main( [ "--job", "j", "--trigger", "cron", "--", "echo" ], env, exits( 9 ), config=ON ) == 9
    line, = history.read_lines( tmp_path / "out" )
    assert ( line[ "status" ], line[ "failure" ], line[ "trigger" ], line[ "mode" ] ) == ( "failed", "command: exit 9", "cron", "daily" )
    assert history.table( [ line ] ).splitlines()[ 1 ].split()[ :2 ]


def test_a_clean_run_and_a_run_with_no_green_rule_get_no_line_from_the_wrapper( tmp_path, monkeypatch ):
    env = registry_tree( tmp_path, monkeypatch, own_summary=True, green_rule="librarian" )
    assert job_run.main( [ "--job", "j", "--", "echo" ], env, exits( 0 ), config=ON ) == 0
    job_run.run_and_report( tmp_path / "plain" / "job-summary.json", "p", [ "x" ], environ={}, runner=exits( 2 ), write_record=False )
    assert not ( tmp_path / "out" / js.RUNS_FILE ).exists() and not ( tmp_path / "plain" / js.RUNS_FILE ).exists()


def test_a_history_line_that_cannot_be_written_leaves_the_exit_code( tmp_path ):
    blocked = tmp_path / "file"
    blocked.write_text( "x" )
    job_run.add_run_line( blocked, "j", "duplicate_check", { "trigger": "cron", "started_at": AT, "stage": "command", "failure": "exit 1" } )


NOW = datetime.datetime.fromisoformat( AT )


def lines_of( folder ):
    """Ensures: returns the run lines in a folder."""
    return history.read_lines( folder )


def test_a_librarian_tick_appends_its_trigger_counts_and_pages( tmp_path ):
    summary = { "ran": True, "pages": 7, "findings": 3, "pending": 2, "cleared": 0, "deferred": 0, "created": 1, "lupin_mobile": { "pending": 1 } }
    jsa.record_librarian( str( tmp_path ), summary, 2, NOW, { "LUPIN_JOB_TRIGGER": "boot", "LUPIN_JOB_NAME": LIBRARIAN } )
    line, = lines_of( tmp_path )
    assert ( line[ "job" ], line[ "trigger" ], line[ "outcome" ], line[ "carried_count" ], line[ "pages_linted" ], line[ "reason" ] ) == ( LIBRARIAN, "boot", "carried", 3, 7, None )


@pytest.mark.parametrize( "word", [ "cron", "boot", "hand" ] )
def test_each_trigger_word_reaches_the_line( word, tmp_path ):
    jsa.record_librarian( str( tmp_path ), { "ran": False, "reason": "not due" }, 0, NOW, { "LUPIN_JOB_TRIGGER": word } )
    assert lines_of( tmp_path )[ 0 ][ "trigger" ] == word


def test_a_run_outside_the_entry_script_is_hand_on_the_line_and_keeps_cron_on_the_snapshot( tmp_path ):
    jsa.record_librarian( str( tmp_path ), { "ran": False, "reason": "not due" }, 0, NOW, {} )
    line, = lines_of( tmp_path )
    assert ( line[ "trigger" ], line[ "outcome" ], line[ "reason" ], line[ "carried_count" ], line[ "pages_linted" ] ) == ( "hand", "skipped", "not due", None, None )
    assert js.read_summary( tmp_path / "job-summary.json" )[ "last_attempt" ][ "trigger" ] == "cron"


def test_the_reuse_behaviour_job_keeps_no_run_lines( tmp_path ):
    jsa.record_behaviour( str( tmp_path ), "clean", NOW, environ={} )
    assert not ( tmp_path / js.RUNS_FILE ).exists()


def test_a_vector_refresh_line_holds_the_rows_read_and_the_reason( tmp_path ):
    environ = { "LUPIN_JOB_TRIGGER": "cron" }
    jsa.record_refresh( str( tmp_path ), { "ran": True, "outcome": "fresh", "reason": "fresh" }, 0, {}, NOW, environ, { "vector_rows": 5, "index_rows": 5 } )
    jsa.record_refresh( str( tmp_path ), { "ran": False, "reason": "switched off" }, 3, {}, NOW, environ )
    first, second = lines_of( tmp_path )
    assert ( first[ "outcome" ], first[ "vector_rows" ], first[ "index_rows" ], first[ "reason" ] ) == ( "clean", 5, 5, "fresh" )
    assert ( second[ "vector_rows" ], second[ "index_rows" ], second[ "reason" ] ) == ( None, None, "switched off" )
    assert js.green_days( [ first ], "vector_refresh" )[ "green" ] == 1


def test_the_row_counts_are_read_from_the_manifest_and_the_current_index( tmp_path, monkeypatch ):
    monkeypatch.setattr( vr, "data_dir", lambda root: tmp_path )
    monkeypatch.setattr( vr.sp, "candidate_dir", lambda name, data, config=None, environ=None: tmp_path / name )
    monkeypatch.setattr( vr.sx_build, "current_generation", lambda out: tmp_path / "gen" )
    monkeypatch.setattr( vr.sx_build, "read_searchable", lambda gen: [ { "id": "a" }, { "id": "a" }, { "id": "b" }, { "id": "secret" } ] )
    screen = types.SimpleNamespace( sendable=lambda entries: ( [ e for e in entries if e[ "id" ] != "secret" ], [] ) )
    ( tmp_path / "vectors" ).mkdir()
    ( tmp_path / "vectors" / vr.fr.vs.MANIFEST_FILE ).write_text( json.dumps( { "rows": 2 } ) )
    assert vr.set_counts( tmp_path, screen=screen ) == { "vector_rows": 2, "index_rows": 2 }


def test_row_counts_that_cannot_be_read_are_none_and_say_why( tmp_path, monkeypatch, capsys ):
    monkeypatch.setattr( vr, "data_dir", lambda root: tmp_path )
    monkeypatch.setattr( vr.sp, "candidate_dir", lambda name, data, config=None, environ=None: tmp_path / name )
    monkeypatch.setattr( vr.sx_build, "current_generation", lambda out: None )
    assert vr.set_counts( tmp_path, screen=object() ) == { "vector_rows": None, "index_rows": None }
    def broken( out ): raise OSError( "no such disk" )
    monkeypatch.setattr( vr.sx_build, "current_generation", broken )
    assert vr.set_counts( tmp_path, screen=object() ) == { "vector_rows": None, "index_rows": None }
    assert "no such disk" in capsys.readouterr().err


def dup( **over ):
    """Ensures: returns a duplicate-check line of a finished cron run, with the changes."""
    return { "started_at": AT, "trigger": "cron", "status": "ok", "failure": None, "judged": 4, "changed_files": [ "a.py" ], "backfilled": False, **over }


def wiki( **over ):
    """Ensures: returns a librarian line of a finished cron run, with the changes."""
    return { "started_at": AT, "trigger": "cron", "outcome": "clean", "pages_linted": 3, "reason": None, **over }


def vec( **over ):
    """Ensures: returns a vector-refresh-lupin line of a finished cron run, with the changes."""
    return { "started_at": AT, "trigger": "cron", "outcome": "clean", "vector_rows": 8, "index_rows": 8, "reason": "fresh", **over }


@pytest.mark.parametrize( "rule, line, why", [
    ( "duplicate_check", dup(), [] ),
    ( "duplicate_check", dup( status="carried" ), [] ),
    ( "duplicate_check", dup( failure="filing: boom" ), [ "failure: filing: boom" ] ),
    ( "duplicate_check", dup( status="failed", failure="judging: CandidateError: SERVICE_SATURATED" ), [ "status failed", "failure: judging: CandidateError: SERVICE_SATURATED" ] ),
    ( "duplicate_check", dup( status="skipped", judged=None ), [ "status skipped" ] ),
    ( "duplicate_check", dup( judged=0, changed_files=[] ), [] ),
    ( "duplicate_check", dup( judged=0 ), [] ),
    ( "duplicate_check", dup( judged=0, changed_files=None ), [] ),
    ( "duplicate_check", dup( trigger="reboot" ), [] ),
    ( "duplicate_check", dup( trigger="boot" ), [] ),
    ( "duplicate_check", dup( trigger="hand" ), [ "hand run" ] ),
    ( "duplicate_check", dup( backfilled=True ), [ "backfilled line" ] ),
    ( "librarian", wiki(), [] ),
    ( "librarian", wiki( outcome="carried" ), [] ),
    ( "librarian", wiki( outcome="failed", failure="tick: boom" ), [ "outcome failed" ] ),
    ( "librarian", wiki( pages_linted=0 ), [] ),
    ( "librarian", wiki( pages_linted=None ), [] ),
    ( "librarian", wiki( outcome="skipped", reason="not due", failure="not due", pages_linted=None ), [ "not due" ] ),
    ( "librarian", wiki( outcome="skipped", reason="switched off", failure="switched off" ), [ "outcome skipped" ] ),
    ( "vector_refresh", vec(), [] ),
    ( "vector_refresh", vec( outcome="carried" ), [] ),
    ( "vector_refresh", vec( outcome="failed", failure="refresh: boom" ), [ "outcome failed" ] ),
    ( "vector_refresh", vec( vector_rows=0, index_rows=0 ), [] ),
    ( "vector_refresh", vec( vector_rows=None ), [] ),
    ( "vector_refresh", vec( index_rows=9 ), [] ),
] )
def test_a_scheduled_run_counts_when_it_finished_whatever_it_found( rule, line, why ):
    assert js.unproved( line, rule ) == why
    got = js.green_days( [ line ], rule )
    assert ( got[ "green" ], got[ "not_green" ] ) == ( ( 1, {} ) if not why else ( 0, { "2026-11-29": why } ) )


def test_the_duplicate_checks_finished_statuses_are_the_ones_its_status_map_calls_finished():
    from lupin_mcp import duplicate_check_status as dcs
    assert js.DUPLICATE_CHECK_FINISHED == tuple( status for status, outcome in dcs.OUTCOME.items() if outcome in js.FINISHED )
    assert js.DUPLICATE_CHECK_FINISHED == ( "ok", "carried" )


def test_the_two_real_lupin_mobile_refresh_lines_of_1_december_make_one_green_day():
    """Captured: a boot run skipped as not due, then a finished cron run with unequal counts."""
    lines = [ json.loads( text ) for text in (
        '{"evidence": null, "failure": "not due", "finished_at": "2026-12-01T09:26:58-05:00", "index_rows": 4465, "job": "vector-refresh-lupin-mobile", "mode": null, "outcome": "skipped", "reason": "not due", "schema_version": 1, "stage": null, "started_at": "2026-12-01T09:26:57-05:00", "trigger": "boot", "vector_rows": 3911}',
        '{"evidence": null, "failure": null, "finished_at": "2026-12-01T22:32:05-05:00", "index_rows": 4076, "job": "vector-refresh-lupin-mobile", "mode": null, "outcome": "clean", "reason": "the index changed since the set was built", "schema_version": 1, "stage": null, "started_at": "2026-12-01T11:17:02-05:00", "trigger": "cron", "vector_rows": 4180}' ) ]
    assert js.green_days( lines, "vector_refresh", zone="America/New_York" ) == { "green": 1, "judged_green": None, "not_green": {} }
    assert js.green_days( lines[ :1 ], "vector_refresh", zone="America/New_York" )[ "not_green" ] == { "2026-12-01": [ "not due" ] }


def test_two_green_runs_of_one_day_count_once_and_a_gap_does_not_restart_the_count():
    lines = [ dup(), dup( started_at="2026-11-29T22:00:00-05:00" ), dup( started_at="2026-12-09T10:30:00-05:00", judged=0, changed_files=[] ) ]
    assert js.green_days( lines, "duplicate_check" ) == { "green": 2, "judged_green": 1, "not_green": {} }
    assert js.green_days( lines, "librarian" )[ "judged_green" ] is None


def test_the_day_is_the_hosts_local_day_on_either_side_of_midnight():
    lines = [ wiki( started_at="2026-11-30T04:59:00+00:00" ), wiki( started_at="2026-11-30T05:01:00+00:00" ) ]
    assert js.green_days( lines, "librarian" )[ "green" ] == 2
    assert js.green_days( lines, "librarian", zone="UTC" )[ "green" ] == 1


def test_a_day_that_is_not_green_names_its_scheduled_runs_failures_once():
    lines = [ wiki( trigger="hand" ), wiki( outcome="failed" ), wiki( outcome="failed" ), wiki( started_at="2026-11-30T10:00:00-05:00", trigger="hand" ) ]
    assert js.green_days( lines, "librarian" )[ "not_green" ] == { "2026-11-29": [ "outcome failed" ], "2026-11-30": [ "hand run" ] }


def test_an_unknown_green_rule_is_refused():
    with pytest.raises( ValueError, match="nope" ): js.green_days( [], "nope" )


def test_a_line_captured_from_a_real_duplicate_check_run_counts( tmp_path ):
    real = ( '{"already_filed": 0, "backfilled": false, "backlog_total": 9, "backoff_until": null, "branch": "wip-v0.2.4-2026.11.17-context-aware-online-preference-learning", '
             '"cache_creation_tokens": 80522, "cache_read_tokens": 0, "calls_per_hour": 358, "cap": 9, "ceiling": 753, "commits": 3, "cost_usd": 0.8153, "elapsed_seconds": 90.616, '
             '"failure": null, "filed": 1, "findings": 2, "findings_by_commit": {"07742be5cf8497a565b3a5493eea76a4eeb9d81e": 1, "1c41407c4b7e64a908304c5581d33676f98cf005": 1}, '
             '"group_sizes": [2, 4], "groups": 2, "input_tokens": 18, "judge_calls": 9, "judge_model": "claude-opus-5-5", "judged": 9, "left_to_judge": 0, "mode": "daily", '
             '"output_tokens": 8066, "queued_for_retry": 0, "rate_limited": 0, "refused": 0, "run_file": "2026-11-29-130002-cron.json", "schema_version": 3, '
             '"started_at": "2026-11-29T13:00:02.856243-05:00", "status": "ok", "trigger": "cron", "unreadable": 0, "usage_calls": 9, '
             '"window_end": "05fc6aebbb66b82996fe35892a18b28286e485de", "window_start": "8032268136ee91e226bc4b18d2dd80def2d8ce36"}' )
    ( tmp_path / history.RUNS_FILE ).write_text( real + "\n" )
    assert js.green_days( history.read_lines( tmp_path ), "duplicate_check" ) == { "green": 1, "judged_green": 1, "not_green": {} }


def counting_tree( tmp_path, monkeypatch, rule ):
    """Ensures: writes a root whose job j has the rule; returns ( root, lines folder )."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "fleet" ) )
    extra = {} if rule is None else { "green_rule": rule }
    registry_tree( tmp_path, monkeypatch, **extra )
    return str( tmp_path ), tmp_path / "out"


def test_the_command_prints_green_days_the_judged_ones_the_failed_days_and_bad_lines( tmp_path, monkeypatch ):
    root, folder = counting_tree( tmp_path, monkeypatch, "duplicate_check" )
    for line in ( dup(), dup( started_at="2026-11-30T10:30:00-05:00", status="failed" ) ): history.append_line( folder, line )
    with ( folder / history.RUNS_FILE ).open( "a" ) as handle: handle.write( "not json\n" )
    out = []
    assert js.main( [ "--job", "j", "--root", root ], out.append ) == 0
    assert out == [ f"j: 1 green days, from {folder / js.RUNS_FILE}", "green days that judged at least one definition: 1",
                    "not green 2026-11-30: status failed", "skipped unreadable line(s): 3" ]


def test_the_command_for_the_librarian_prints_no_judged_line( tmp_path, monkeypatch ):
    root, folder = counting_tree( tmp_path, monkeypatch, "librarian" )
    history.append_line( folder, wiki() )
    monkeypatch.setenv( "LUPIN_ROOT", root )
    monkeypatch.setattr( cu, "get_project_root", lambda: root )
    # The temp tree has no config file, so supply the zone the command would read from it.
    monkeypatch.setattr( "cosa.config.configuration_manager.ConfigurationManager", lambda *a, **k: None )
    monkeypatch.setattr( "cosa.config.app_timezone.get_app_zone", lambda config: zoneinfo.ZoneInfo( "UTC" ) )
    out = []
    assert js.main( [ "--job", "j" ], out.append ) == 0
    assert out == [ f"j: 1 green days, from {folder / js.RUNS_FILE}" ]


@pytest.mark.parametrize( "job, why", [ ( "nope", "no job nope" ), ( "j", "has no green_rule" ) ] )
def test_the_command_refuses_a_job_it_cannot_count( job, why, tmp_path, monkeypatch ):
    root, _ = counting_tree( tmp_path, monkeypatch, None )
    out = []
    assert js.main( [ "--job", job, "--root", root ], out.append ) == 1 and why in out[ 0 ]


def waiting( events, answers ):
    """Ensures: returns the server wait on a fake clock, recording each probe."""
    ticks = [ 0 ]
    def probe( url ):
        """Ensures: records the probe and gives the next answer, or the last one again."""
        events.append( "probe" )
        return answers.pop( 0 ) if len( answers ) > 1 else answers[ 0 ]
    def sleep( seconds ): ticks[ 0 ] += seconds
    return functools.partial( polling.wait_for_server, probe=probe, sleep=sleep, clock=lambda: ticks[ 0 ] )


def check_run( tmp_path, monkeypatch, answers ):
    """Ensures: runs the check, recording lock and run; ( code, events, folder, printed )."""
    events, out = [], []
    @contextlib.contextmanager
    def lock( data_dir ):
        """Ensures: records that the run lock was taken."""
        events.append( "lock" )
        yield True
    monkeypatch.setattr( dd, "run_lock", lock )
    monkeypatch.setattr( dd, "run", lambda *a, **k: events.append( "run" ) or { "status": "ok" } )
    monkeypatch.setattr( dd, "resolve_branch", lambda root, branch: branch )
    monkeypatch.setattr( dd, "finish", lambda parts, folder, now: None )
    monkeypatch.setattr( dd.model_transport, "configure", lambda path=None: None )
    parts = { "data_dir": str( tmp_path / "data" ), "server_wait": waiting( events, answers ) }
    code  = dd.main( [ "--root", str( tmp_path ), "--cap", "5", "--trigger", "cron" ], parts=parts, now=NOW, out=out.append )
    return code, events, pathlib.Path( parts[ "data_dir" ] ).joinpath( *dd.FOLDER ), out


def tick_run( tmp_path, monkeypatch, answers ):
    """Ensures: runs the tick, recording its steps; ( code, events, folder, printed )."""
    events, out = [], io.StringIO()
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setattr( lt, "run_tick", lambda *a, **k: events.append( "run" ) or ( 0, { "ran": True, "pages": 1 } ) )
    code = lt.main( [ "--force", "--root", str( tmp_path / "lupin" ) ], environ={ "LUPIN_JOB_TRIGGER": "cron" }, now=NOW, out=out, enabled_fn=lambda: True,
                    make_librarian=lambda env, pending, log: events.append( "librarian" ), export_fn=lambda rows, path: None,
                    mobile_corpus_fn=lambda: None, wait_fn=waiting( events, answers ) )
    return code, events, tmp_path / "data" / "lupin" / "reuse-review" / "librarian", out.getvalue()


def test_a_duplicate_check_whose_server_answers_at_once_runs( tmp_path, monkeypatch ):
    code, events, _, _ = check_run( tmp_path, monkeypatch, [ True ] )
    assert code == 0 and events == [ "probe", "lock", "run" ]


def test_a_duplicate_check_takes_no_lock_before_the_server_answers( tmp_path, monkeypatch ):
    code, events, _, _ = check_run( tmp_path, monkeypatch, [ False, False, True ] )
    assert code == 0 and events == [ "probe", "probe", "probe", "lock", "run" ]


def test_a_duplicate_check_that_waited_in_vain_leaves_a_line_and_runs_nothing( tmp_path, monkeypatch ):
    code, events, folder, out = check_run( tmp_path, monkeypatch, [ False ] )
    assert code == 1 and set( events ) == { "probe" } and len( events ) == 31
    line, = history.read_lines( folder )
    assert ( line[ "status" ], line[ "failure" ], line[ "trigger" ], line[ "judge_calls" ] ) == ( "failed", "server_wait: the server did not answer: waited 300 seconds", "cron", 0 )
    assert "waited 300 seconds" in out[ 0 ]


def test_the_live_parts_of_the_duplicate_check_wait_for_the_server( monkeypatch ):
    monkeypatch.setattr( dd, "wait_for_server", "the wait" )
    monkeypatch.setattr( dd.proof_cli, "base_wiring", lambda *a, **k: { "client": None, "backend": None, "data_dir": "d", "frozen_path": "f", "live": {} } )
    assert dd.live_parts()[ "server_wait" ] == "the wait"


def test_a_librarian_tick_whose_server_answers_at_once_runs( tmp_path, monkeypatch ):
    code, events, _, _ = tick_run( tmp_path, monkeypatch, [ True ] )
    assert code == 0 and events == [ "probe", "librarian", "run" ]


def test_a_librarian_tick_touches_nothing_before_the_server_answers( tmp_path, monkeypatch ):
    code, events, _, _ = tick_run( tmp_path, monkeypatch, [ False, False, True ] )
    assert code == 0 and events == [ "probe", "probe", "probe", "librarian", "run" ]


def test_a_librarian_tick_that_waited_in_vain_leaves_a_line_and_runs_nothing( tmp_path, monkeypatch ):
    code, events, folder, out = tick_run( tmp_path, monkeypatch, [ False ] )
    assert code == 1 and set( events ) == { "probe" }
    line, = history.read_lines( folder )
    assert ( line[ "outcome" ], line[ "trigger" ], line[ "reason" ] ) == ( "failed", "cron", "the server did not answer: waited 300 seconds" )
    assert "waited 300 seconds" in out


def test_a_librarian_tick_with_no_wait_given_uses_the_server_wait( tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setattr( lt, "wait_for_server", lambda: ( False, 7 ) )
    out = io.StringIO()
    assert lt.main( [ "--force", "--root", str( tmp_path / "lupin" ) ], environ={}, now=NOW, out=out, enabled_fn=lambda: True ) == 1
    assert "waited 7 seconds" in out.getvalue()


def refresh_main( tmp_path, monkeypatch, writer_factory ):
    """Ensures: runs the vector refresh with fixed row counts; ( code, its one run line )."""
    monkeypatch.setattr( vr, "data_dir", lambda root: tmp_path / "data" )
    monkeypatch.setattr( vr, "write_status", lambda *a: None )
    monkeypatch.setattr( vr, "run_refresh", lambda *a, **k: ( 0, { "ran": True, "outcome": "fresh", "reason": "fresh" } ) )
    code = vr.main( [ "--root", str( tmp_path / "repo" ) ], environ={ "LUPIN_JOB_TRIGGER": "cron" }, now=NOW, out=io.StringIO(), enabled_fn=lambda: True,
                    writer_factory=writer_factory, client=object(), counts_fn=lambda: { "vector_rows": 5, "index_rows": 5 } )
    line, = history.read_lines( tmp_path / "data" / "refresh" )
    return code, line


def test_a_finished_vector_refresh_puts_the_row_counts_on_its_line( tmp_path, monkeypatch ):
    code, line = refresh_main( tmp_path, monkeypatch, lambda args: "writer" )
    assert code == 0 and ( line[ "outcome" ], line[ "vector_rows" ], line[ "index_rows" ], line[ "reason" ] ) == ( "clean", 5, 5, "fresh" )
    assert js.green_days( [ line ], "vector_refresh", zone="UTC" )[ "green" ] == 1


@pytest.mark.parametrize( "error, reason", [ ( ValueError( "a worktree" ), "WORKTREE_ROOT: a worktree" ), ( CandidateError( "NO_KEY", "none set" ), "NO_KEY: none set" ) ] )
def test_a_refused_vector_refresh_still_leaves_a_run_line( error, reason, tmp_path, monkeypatch ):
    def refuse( args ): raise error
    code, line = refresh_main( tmp_path, monkeypatch, refuse )
    assert code == vr.EXIT_NAMED and ( line[ "trigger" ], line[ "vector_rows" ], line[ "reason" ] ) == ( "cron", 5, reason )
    assert line[ "outcome" ] != "clean"
