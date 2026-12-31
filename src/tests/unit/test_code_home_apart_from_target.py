"""
The tool home and the target repo are two separate things.

The pins below were written before any edit and hold what Lupin used before the step.
"""
import datetime
import io
import json
import os
import pathlib
import subprocess
import types

import pytest

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs
from cosa.repo.duplicate_check.proof import proof_cli
from cosa.rest import job_service
from cosa.repo.symindex import paths
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import duplicate_check_drift as drift
from lupin_mcp import duplicate_check_history as hist
from lupin_mcp import duplicate_check_verdicts as dv
from lupin_mcp import job_run
from lupin_mcp import job_summary as js
from lupin_mcp import job_summary_adapters as jsa
from tests.unit.test_duplicate_check_daily import NOW, KeyConfig, history, parts_of, repo   # noqa: F401  (repo is a fixture)
from tests.unit.test_duplicate_check_verdicts import write_run
from tests.unit.test_job_registry_and_service import Deps

CODE = cu.get_project_root()


@pytest.fixture
def places( tmp_path, monkeypatch ):
    """Point the data folder, home and planning root at fixed places."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setenv( "HOME", "/HOME" )
    monkeypatch.setenv( "PLANNING_IS_PROMPTING_ROOT", "/PIP" )
    return tmp_path / "data"


def row( job ):
    """Return one row of the committed job registry."""
    return next( j for j in jr.load_registry( CODE )[ "jobs" ] if j[ "job" ] == job )


# ---- pinned before the edit ----------------------------------------------------------------------------------------

PINNED = {
    "duplicate-check-lupin" : ( "{data}/lupin/code-health/duplicate-check-daily/job-summary.json", "{data}/lupin/code-health/duplicate-check-daily/run.lock",
                          "{data}/lupin/code-health/duplicate-check-daily/daily.log",
                          [ "{code}/.venv/bin/python", "-m", "lupin_mcp.duplicate_check_daily", "--adaptive", "--branch", "auto", "--claude-cli-path", "/HOME/.local/bin/claude", "--trigger", "hand" ] ),
    "wiki-librarian-lupin"  : ( "{data}/lupin/reuse-review/librarian/job-summary.json", None, "{data}/lupin/reuse-review/librarian/librarian.log",
                          [ "{code}/.venv/bin/python", "-m", "cosa.repo.symindex.librarian_tick" ] ),
    "vector-refresh-lupin"  : ( "{data}/lupin/reuse-review/refresh/job-summary.json", "{data}/lupin/reuse-review/vector-build.lock", "{data}/lupin/reuse-review/refresh/refresh.log",
                          [ "{code}/src/scripts/reuse-vector-refresh.sh" ] ),
}


@pytest.mark.parametrize( "job", sorted( PINNED ) )
def test_lupins_summary_lock_log_and_argv_are_the_ones_used_before_the_split( places, job ):
    summary, lock, log, argv = PINNED[ job ]
    fill = lambda text: None if text is None else text.replace( "{data}", str( places ) ).replace( "{code}", CODE )
    ent  = row( job )
    data = paths.data_dir( CODE )
    got  = job_service.run_command( jr.load_registry( CODE ), ent, CODE, data, "cron", base_env={} )
    assert str( jr.resolve_path( ent[ "summary_path" ], CODE, data ) ) == fill( summary )
    assert ( str( jr.resolve_path( ent[ "lock_path" ], CODE, data ) ) if "lock_path" in ent else None ) == fill( lock )
    assert job_service.expand( ent[ "cron_log" ], *job_service.paths_of( CODE, data ) ) == fill( log )
    assert got[ 0 ] == [ fill( word ) for word in argv ]
    assert got[ 1 ][ "LUPIN_ROOT" ] == CODE and got[ 1 ][ "PYTHONPATH" ] == f"{CODE}/src"


def test_lupins_duplicate_check_data_folder_is_the_one_used_before_the_split( places ):
    wiring = proof_cli.base_wiring( ".", lambda defs: [], 1, object() )
    assert wiring[ "data_dir" ] == str( places / "lupin" / "code-health" )


# ---- row 1 and 2: the data folder and the auditor follow --root ----------------------------------------------------

MOBILE = "scratch-mobile"


@pytest.fixture
def mobile( tmp_path, places ):
    """A second checkout whose directory name is its repo name."""
    root = tmp_path / MOBILE
    root.mkdir()
    return root


def mobile_data( places ): return places / MOBILE


def test_the_wiring_and_the_live_parts_take_the_target_repos_data_folder( places, mobile ):
    want = str( mobile_data( places ) / "code-health" )
    assert proof_cli.base_wiring( ".", lambda defs: [], 1, object(), root=mobile )[ "data_dir" ] == want
    assert dd.live_parts( mobile )[ "data_dir" ] == want
    assert dd.live_parts()[ "data_dir" ] == str( places / "lupin" / "code-health" ) and dd.live_parts()[ "auditor" ] is dd.live_auditor


def test_the_auditor_builds_its_lookup_context_for_the_target_repo( places, mobile, monkeypatch ):
    seen = []
    class Stop( Exception ): pass
    def context( root=None ):
        seen.append( root )
        raise Stop
    monkeypatch.setattr( dd.rt, "context_from_environment", context )
    for parts in ( dd.live_parts( mobile ), dd.live_parts() ):
        with pytest.raises( Stop ): parts[ "auditor" ]( [], "folder" )
    assert seen == [ mobile, None ]


def test_the_command_builds_its_live_parts_for_the_root_it_was_given( places, mobile, monkeypatch ):
    seen = []
    class Stop( Exception ): pass
    def parts( root=None, row=None ):
        seen.append( root )
        raise Stop
    monkeypatch.setattr( dd, "live_parts", parts )
    monkeypatch.setattr( dd.jr, "load_registry", lambda code: { "jobs": [ mobile_row( mobile ) ] } )
    monkeypatch.setenv( "LUPIN_JOB_NAME", "dup-mobile" )
    monkeypatch.setattr( dd.model_transport, "configure", lambda path: None )
    with pytest.raises( Stop ): dd.main( [ "--root", str( mobile ), "--cap", "1", "--claude-cli-path", "/bin/claude" ] )
    assert seen == [ str( mobile ) ]


def test_carrying_progress_builds_its_live_parts_for_the_root_it_was_given( places, mobile, monkeypatch ):
    seen = []
    class Stop( Exception ): pass
    def parts( root=None ):
        seen.append( root )
        raise Stop
    monkeypatch.setattr( dd, "live_parts", parts )
    monkeypatch.setattr( dd, "resolve_branch", lambda root, branch: "main" )
    with pytest.raises( Stop ): dd.main( [ "--root", str( mobile ), "--carry-progress", "--to-commit", "abc" ] )
    assert seen == [ str( mobile ) ]


# ---- row 3: placeholders ------------------------------------------------------------------------------------------

def mobile_row( mobile, **over ):
    """Return a registry row of the second repo that names every placeholder."""
    argv = [ "{python}", "{root}/tool", "{home}/h", "{data}/d", "{code_health}/c" ]
    base = { "job": "dup-mobile", "title": "dup", "description": "Does a small thing.", "owner": "cheech", "repo": MOBILE, "repo_root": str( mobile ),
             "summary_path": "{code_health}/duplicate-check-daily/job-summary.json", "lock_path": "{data}/vector-build.lock",
             "run": { "argv": argv, "env": { "OUT": "{code_health}/e" } } }
    return { **base, **over }


def code_tree( tmp_path, *rows ):
    """Write a registry under a free code root and return that root."""
    root = tmp_path / "code"
    ( root / "src" / "conf" ).mkdir( parents=True, exist_ok=True )
    doc = { "schema": "job-registry/1", "defaults": { "run_env": { "LUPIN_ROOT": "{root}" }, "grace_minutes": 30, "notify_interval_minutes": 30, "window_days": 7,
                                                     "growth_min_items": 5, "growth_min_percent": 5, "lock_stale_seconds": 10800 }, "jobs": list( rows ) }
    ( root / "src" / "conf" / "job-registry.json" ).write_text( json.dumps( doc ) )
    return str( root )


def test_only_data_and_code_health_follow_the_target_and_the_tools_stay_lupins( tmp_path, places, mobile ):
    code, data = code_tree( tmp_path ), places / "code" / "reuse-review"
    registry   = { "defaults": { "run_env": { "LUPIN_ROOT": "{root}", "PYTHONPATH": "{root}/src" } }, "jobs": [] }
    argv, env  = job_service.run_command( registry, mobile_row( mobile ), code, data, "cron", base_env={} )
    assert argv == [ f"{code}/.venv/bin/python", f"{code}/tool", "/HOME/h", f"{mobile_data( places )}/reuse-review/d", f"{mobile_data( places )}/code-health/c", "--root", str( mobile ) ]      # a row with repo_root passes it on
    assert env[ "OUT" ] == f"{mobile_data( places )}/code-health/e"
    assert env[ "LUPIN_ROOT" ] == code and env[ "PYTHONPATH" ] == f"{code}/src"
    assert env[ js.JOB_NAME_ENV ] == "dup-mobile", "Run now names the row to the command it starts"


def test_a_named_target_wins_over_the_row_even_for_a_lupin_row( tmp_path, places, mobile ):
    code, data = code_tree( tmp_path ), places / "code" / "reuse-review"
    ent        = { "job": "l", "run": { "argv": [ "{code_health}", "{data}", "{root}" ] } }
    argv, _env = job_service.run_command( { "defaults": { "run_env": {} } }, ent, code, data, "cron", base_env={}, target=str( mobile ) )
    assert argv == [ f"{mobile_data( places )}/code-health", f"{mobile_data( places )}/reuse-review", code, "--root", str( mobile ) ]
    assert job_service.target_folders( ent, code, data ) == ( code, data )


def test_a_second_repo_row_with_no_repo_root_is_refused_by_name( places ):
    with pytest.raises( ValueError, match="job dup-mobile names repo scratch-mobile but has no repo_root" ):
        job_service.target_folders( { "job": "dup-mobile", "repo": MOBILE }, "/code", "/data" )


def test_a_path_template_resolves_under_the_target_except_root( places, mobile ):
    assert jr.resolve_path( "{code_health}/a", "/code", "/data", mobile ) == mobile_data( places ) / "code-health" / "a"
    assert jr.resolve_path( "{root}/a", "/code", "/data", mobile ) == pathlib.Path( "/code/a" )
    assert jr.resolve_path( "a", "/code", "/data", mobile ) == pathlib.Path( "/code/a" )


def run_job( code, job, extra=(), command=(), config=None ):
    """Run job_run.main with a stand-in runner; return what the runner was given."""
    seen = {}
    def runner( argv, env=None, **_ignored ):
        seen.update( argv=argv, env=env )
        return types.SimpleNamespace( returncode=0, stdout="", stderr="" )
    argv = [ "--job", job, *extra, *( [ "--", *command ] if command else [ "--from-registry" ] ) ]
    environ = { "LUPIN_ROOT": code, "LUPIN_CONFIG_MGR_CLI_ARGS": "x" }
    assert job_run.main( argv, environ=environ, runner=runner, config=config ) == 0
    return seen


@pytest.fixture
def no_snapshot( monkeypatch ): monkeypatch.setattr( job_run.hs, "refresh_best_effort", lambda environ=None: None )


@pytest.mark.parametrize( "flag", [ False, True ] )
def test_job_run_writes_a_second_repos_record_under_that_repo( tmp_path, places, mobile, no_snapshot, flag ):
    row  = mobile_row( mobile ) if not flag else { "job": "dup-mobile", "title": "t", "description": "Does a small thing.", "owner": "cheech",
                                                   "summary_path": "{code_health}/duplicate-check-daily/job-summary.json", "run": { "argv": [ "{code_health}/c" ] } }
    code = code_tree( tmp_path, row )
    seen = run_job( code, "dup-mobile", extra=[ "--root", str( mobile ) ] if flag else [] )
    summary = mobile_data( places ) / "code-health" / "duplicate-check-daily" / "job-summary.json"
    assert js.read_summary( summary )[ "job" ] == "dup-mobile"
    assert str( mobile_data( places ) / "code-health" / "c" ) in seen[ "argv" ]
    assert not ( places / "code" ).exists(), "nothing was written under the code home's data folder"


def test_a_switched_off_second_repo_job_records_that_under_its_repo( tmp_path, places, mobile, no_snapshot, capsys ):
    code = code_tree( tmp_path, mobile_row( mobile, enabled_key="k" ) )
    config = types.SimpleNamespace( get_required=lambda key: "false" )
    assert job_run.main( [ "--job", "dup-mobile", "--from-registry" ], environ={ "LUPIN_ROOT": code }, config=config ) == 0
    summary = mobile_data( places ) / "code-health" / "duplicate-check-daily" / "job-summary.json"
    assert js.read_summary( summary )[ "last_attempt" ][ "outcome" ] == "disabled" and not ( places / "code" ).exists()


def test_a_switched_off_job_given_a_root_records_that_under_the_roots_repo( tmp_path, places, mobile, no_snapshot, capsys ):
    plain = { "job": "dup-mobile", "title": "t", "description": "Does a small thing.", "owner": "cheech", "enabled_key": "k",
              "summary_path": "{code_health}/duplicate-check-daily/job-summary.json", "run": { "argv": [ "{code_health}/c" ] } }
    code, config = code_tree( tmp_path, plain ), types.SimpleNamespace( get_required=lambda key: "false" )
    argv = [ "--job", "dup-mobile", "--from-registry", "--root", str( mobile ) ]
    assert job_run.main( argv, environ={ "LUPIN_ROOT": code }, config=config ) == 0
    summary = mobile_data( places ) / "code-health" / "duplicate-check-daily" / "job-summary.json"
    assert js.read_summary( summary )[ "last_attempt" ][ "outcome" ] == "disabled" and not ( places / "code" ).exists()


def test_the_jobs_page_and_run_now_read_a_second_repos_summary_and_lock_under_that_repo( tmp_path, places, mobile ):
    row  = mobile_row( mobile )
    code = code_tree( tmp_path, row )
    data = places / "code" / "reuse-review"
    summary = mobile_data( places ) / "code-health" / "duplicate-check-daily" / "job-summary.json"
    lock    = str( mobile_data( places ) / "reuse-review" / "vector-build.lock" )
    now     = datetime.datetime.now().astimezone()
    js.write_summary( summary, "dup-mobile", { "started_at": js.iso_now(), "finished_at": js.iso_now(), "trigger": "hand", "outcome": "clean", "stage": None, "failure": None, "evidence": None, "mode": None } )
    deps = Deps( locks=[ lock ] )
    got  = job_service.build_response( code, data, now, deps )[ "jobs" ][ 0 ]
    assert got[ "unknown_reason" ] is None and got[ "state" ] != "unknown", "the record under the second repo was read"
    assert ( "lock", lock ) in deps.calls
    status, body = job_service.run_now( code, data, "dup-mobile", None, Deps( locks=[ lock ] ), now )
    assert ( status, body[ "reason" ] ) == ( 409, job_service.LOCK_HELD )


def test_the_jobs_page_and_run_now_probe_a_code_health_lock_under_the_second_repo( tmp_path, places, mobile ):
    code    = code_tree( tmp_path, mobile_row( mobile, lock_path="{code_health}/duplicate-check-daily/run.lock" ) )
    data    = places / "code" / "reuse-review"
    folder  = mobile_data( places ) / "code-health" / "duplicate-check-daily"
    lock    = str( folder / "run.lock" )
    now     = datetime.datetime.now().astimezone()
    js.write_summary( folder / "job-summary.json", "dup-mobile", { "started_at": js.iso_now(), "finished_at": js.iso_now(), "trigger": "hand", "outcome": "clean", "stage": None, "failure": None, "evidence": None, "mode": None } )
    deps = Deps( locks=[ lock ] )
    job_service.build_response( code, data, now, deps )
    wrapper = str( folder / jr.WRAPPER_LOCK )      # job_run's own lock, beside the summary in the same second-repo folder
    assert [ call for call in deps.calls if call[ 0 ] == "lock" ] == [ ( "lock", wrapper ), ( "lock", lock ) ]
    status, body = job_service.run_now( code, data, "dup-mobile", None, Deps( locks=[ lock ] ), now )
    assert ( status, body[ "reason" ] ) == ( 409, job_service.LOCK_HELD )


def test_the_store_counts_are_read_in_the_project_they_are_asked_for( tmp_path, monkeypatch ):
    import contextlib
    import cosa.rest.db.database as database
    import cosa.rest.db.repositories.task_repository as repository
    asked = []
    class Rows:
        def __init__( self, session ): pass
        def query_tasks( self, **keys ):
            asked.append( keys[ "project" ] )
            return []
    monkeypatch.setattr( database, "get_db", lambda: contextlib.nullcontext( "session" ) )
    monkeypatch.setattr( repository, "TaskRepository", Rows )
    job_service.LiveDeps( tmp_path, tmp_path ).store_counts( "prefix:x", NOW, 7, project=MOBILE )
    assert asked == [ MOBILE ]


# ---- row 4: one shared budget, one cap per repo, one back-off -----------------------------------------------------

MODEL = "stub-opus-a"
DAY   = "2026-11-03"


def shared( tmp_path, **over ):
    """Return both check folders and a config with budget 2,400 and a second repo cap of 800."""
    folders = [ tmp_path / "fleet" / name / "code-health" / "duplicate-check-daily" for name in ( "lupin", MOBILE ) ]
    values  = { chs.DAILY_BUDGET_KEY: f"{MODEL}=2400", "external repos": f"lupin, {MOBILE}", f"external repo {MOBILE} duplicate check daily cap": "800", **over }
    return folders[ 0 ], folders[ 1 ], KeyConfig( values )


def spent( folder, calls, day=DAY, **over ):
    """Append one history line of that many calls."""
    hist.append_line( folder, { "started_at": f"{day}T10:00:00+00:00", "judge_calls": calls, "judge_model": MODEL, "status": "ok", "mode": hist.MODE_DAILY, "trigger": "hand", "left_to_judge": 0, "judged": calls, "elapsed_seconds": 1.0, **over } )


def left( folder, config ): return dd.calls_left( folder, { "config": config }, MODEL, NOW )


def test_from_700_calls_today_the_second_repo_may_make_at_most_100( tmp_path ):
    lupin, other, config = shared( tmp_path )
    spent( other, 700 ); spent( other, 500, day="2026-11-02" )
    assert left( other, config ) == 100


def test_after_800_the_second_repo_is_refused_and_lupin_may_still_start_its_800( tmp_path ):
    lupin, other, config = shared( tmp_path )
    spent( other, 800 )
    with pytest.raises( dd.SpendRefused, match=f"the daily cap for {MOBILE} is spent: 800 calls started today of 800" ) as refused: left( other, config )
    assert f"external repo {MOBILE} duplicate check daily cap" in str( refused.value )
    assert left( lupin, config ) == 1600 and min( 800, left( lupin, config ) ) == 800, "Lupin has no cap of its own and a ceiling of 800 stands"


def test_lupins_calls_reduce_what_the_second_repo_may_start( tmp_path ):
    lupin, other, config = shared( tmp_path )
    spent( lupin, 2350 )
    assert left( other, config ) == 50
    spent( lupin, 50 )
    with pytest.raises( dd.SpendRefused, match="2400 calls started today of 2400" ): left( other, config )


def test_a_repos_cap_counts_its_calls_on_every_model( tmp_path ):
    _lupin, other, config = shared( tmp_path )
    spent( other, 300, judge_model="another-model" ); spent( other, 200 )
    assert left( other, config ) == 300


def test_a_backoff_set_by_lupin_holds_the_second_repo_and_writes_only_its_own_history( repo, tmp_path ):
    history( repo )
    data    = tmp_path / "fleet" / MOBILE / "code-health"
    lupin   = tmp_path / "fleet" / "lupin" / "code-health" / "duplicate-check-daily"
    until   = ( NOW + datetime.timedelta( hours=1 ) ).isoformat()
    spent( lupin, 5, backoff_until=until )
    before  = ( lupin / "runs.jsonl" ).read_text()
    parts   = parts_of( tmp_path, data_dir=str( data ) )
    parts[ "config" ] = KeyConfig( { **parts[ "config" ].values, "external repos": f"lupin, {MOBILE}" } )
    doc     = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts )
    assert doc[ "status" ] == "skipped" and "until 2026.11.03 at 08:00:00" in doc[ "note" ] and doc[ "judge_calls" ] == 0
    assert ( lupin / "runs.jsonl" ).read_text() == before and ( data / "duplicate-check-daily" / "runs.jsonl" ).is_file()


def test_of_two_repos_backoffs_the_later_one_holds_the_run( repo, tmp_path ):
    history( repo )
    data   = tmp_path / "fleet" / MOBILE / "code-health"
    lupin  = tmp_path / "fleet" / "lupin" / "code-health" / "duplicate-check-daily"
    sooner = ( NOW + datetime.timedelta( hours=1 ) ).isoformat()
    later  = ( NOW + datetime.timedelta( hours=3 ) ).isoformat()
    parts  = parts_of( tmp_path, data_dir=str( data ) )
    parts[ "config" ] = KeyConfig( { **parts[ "config" ].values, "external repos": f"lupin, {MOBILE}" } )
    for own, other in ( ( sooner, later ), ( later, sooner ) ):
        spent( data / "duplicate-check-daily", 1, backoff_until=own )
        spent( lupin, 1, backoff_until=other )
        doc = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts )
        assert doc[ "status" ] == "skipped" and "until 2026.11.03 at 10:00:00" in doc[ "note" ] and "08:00:00" not in doc[ "note" ]


def test_a_run_near_the_cap_cannot_overshoot_it( repo, tmp_path ):
    history( repo )
    data  = tmp_path / "fleet" / MOBILE / "code-health"
    parts = parts_of( tmp_path, data_dir=str( data ) )
    model = parts[ "verify" ]()[ "model_id" ]
    parts[ "config" ] = KeyConfig( { chs.DAILY_BUDGET_KEY: f"{model}=2400", f"external repo {MOBILE} duplicate check daily cap": "800" } )
    spent( data / "duplicate-check-daily", 799, judge_model=model )
    doc = dd.run( repo, NOW, "hand", 800, "/bin/claude", parts )
    assert doc[ "judge_calls" ] == 1 and doc[ "cap" ] == 1


# ---- row 5: verdicts, drift and history take a repo ---------------------------------------------------------------

def test_the_second_repos_verdict_line_lands_in_its_own_history( places, mobile ):
    folder = mobile_data( places ) / "code-health" / "duplicate-check-daily"
    folder.mkdir( parents=True )
    write_run( folder, "2026-11-03-120000", [ "f1" ] )
    line = "DUPCHECK-VERDICT run=2026-11-03-120000-hand finding=f1 verdict=DISTINCT class=other-job by=tiffany ts=2026-11-03T12:00:00Z"
    assert dv.main( [ line, "--file-only", "--root", str( mobile ) ] ) == 0
    assert ( folder / "verdicts.jsonl" ).is_file() and not ( places / "lupin" ).exists()


def test_the_history_and_drift_commands_read_the_repo_named_by_root( places, mobile ):
    folder = mobile_data( places ) / "code-health" / "duplicate-check-daily"
    folder.mkdir( parents=True )
    out = []
    assert hist.main( [ "--root", str( mobile ) ], out=out.append ) == 0 and out == [ "no runs recorded" ]
    hist.append_line( folder, hist.line_of( { "status": "ok", "trigger": "hand", "started_at": "2026-11-03T12:00:00+00:00" }, "x" ) )
    out.clear()
    assert hist.main( [ "--root", str( mobile ) ], out=out.append ) == 0 and "2026.11.03 at 07:00:00" in out[ 0 ]
    text = io.StringIO()
    ( folder / "verdicts.jsonl" ).write_text( "not json\n" )
    assert drift.main( [ "--baseline-model", "m", "--model", "m", "--root", str( mobile ) ], out=text ) == drift.EXIT_NOT_MADE
    assert "ValueError" in text.getvalue(), "the drift report read the second repo's verdicts file"


@pytest.mark.parametrize( "main, flags", [ ( lambda argv: dv.main( [ "x", "--file-only", *argv ] ), "--data-dir" ),
                                           ( lambda argv: drift.main( [ "--baseline-model", "m", *argv ] ), "--check-dir" ),
                                           ( hist.main, "--folder" ) ] )
def test_a_folder_and_a_root_together_are_refused( main, flags, capsys ):
    with pytest.raises( SystemExit ) as stop: main( [ flags, "a", "--root", "b" ] )
    assert stop.value.code == 2 and "not allowed with argument" in capsys.readouterr().err


# ---- row 6: the record carries the row's job name -----------------------------------------------------------------

@pytest.mark.parametrize( "write, default", [ ( lambda folder, env: jsa.record_librarian( folder, { "ran": True }, 0, NOW, env ), "wiki-librarian-lupin" ),
                                              ( lambda folder, env: jsa.record_refresh( folder, { "ran": True }, 0, {}, NOW, env ), "vector-refresh-lupin" ) ] )
def test_the_librarian_and_refresh_records_take_the_rows_job_name( tmp_path, monkeypatch, write, default ):
    monkeypatch.setattr( jsa.hs, "refresh_best_effort", lambda environ=None: None )
    assert write( tmp_path / "a", {} )[ "job" ] == default
    assert write( tmp_path / "b", { js.JOB_NAME_ENV: "" } )[ "job" ] == default
    assert write( tmp_path / "c", { js.JOB_NAME_ENV: f"{default}-mobile" } )[ "job" ] == f"{default}-mobile"


def test_the_runner_names_the_row_to_the_command_it_runs( tmp_path, places, mobile, no_snapshot ):
    code = code_tree( tmp_path, mobile_row( mobile ) )
    assert run_job( code, "dup-mobile" )[ "env" ][ js.JOB_NAME_ENV ] == "dup-mobile"
    assert run_job( code, "dup-mobile", command=[ "true" ] )[ "env" ][ js.JOB_NAME_ENV ] == "dup-mobile"
    assert os.environ.get( js.JOB_NAME_ENV ) is None


# ---- row 7: the two scripts keep code home and target apart -------------------------------------------------------

@pytest.mark.parametrize( "script, python_var, root_var, module", [
    ( "reuse-vector-refresh.sh", "REUSE_VECTOR_REFRESH_PYTHON", "REUSE_VECTOR_REFRESH_ROOT", "cosa.repo.symindex.vector_refresh" ),
    ( "reuse-shadow-audit.sh",   "REUSE_SHADOW_AUDIT_PYTHON",   "REUSE_SHADOW_AUDIT_ROOT",   "lupin_mcp.reuse_shadow" ) ] )
@pytest.mark.parametrize( "target", [ None, "/work/mobile" ] )
def test_a_script_runs_lupins_code_against_the_target_root( tmp_path, script, python_var, root_var, module, target ):
    stub = tmp_path / "python"
    stub.write_text( '#!/bin/bash\n[ "$1" = "-c" ] && exit 0\necho "ARGV $*"\necho "LUPIN_ROOT $LUPIN_ROOT"\necho "PYTHONPATH $PYTHONPATH"\n' )
    stub.chmod( 0o755 )
    code = tmp_path / "code"
    code.mkdir()
    env  = { "PATH": "/usr/bin:/bin", "HOME": str( tmp_path ), "LUPIN_ROOT": str( code ), python_var: str( stub ), **( { root_var: target } if target else {} ) }
    done = subprocess.run( [ "bash", f"{CODE}/src/scripts/{script}", "--status" ], capture_output=True, text=True, env=env, check=True )
    assert done.stdout.splitlines() == [ f"ARGV -m {module} --root {target or code} --python {stub} --status", f"LUPIN_ROOT {code}", f"PYTHONPATH {code}/src" ]
