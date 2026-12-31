"""
The test-suite job's demo video step: who is recorded, what pytest is told, what is kept.

Covers cosa.agents.test_suite.demo_recording, its wiring in TestSuiteJob, the INI switch and
the --demo-video-row option of submit-test-suite.py.
"""

import asyncio
import configparser
import importlib.util
import json
import os
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest

from cosa.agents.test_suite import demo_recording as demo
from cosa.agents.test_suite import job as job_mod
from lupin_cli.claude_code.hooks.lib import task_store_client

ROW  = "4aa1c6a2-674f-4a1f-9939-f17f7f894920"
ENV  = { demo.ROW_ENV: ROW }


@pytest.fixture( autouse=True )
def store( monkeypatch ):
    """Stand in for the task store's HTTP call; every test reads this answer, never a server."""
    state = { "answer": ( True, 200, { "id": ROW, "priority": "P1" } ) }

    def fake_request( method, url, api_key, timeout, body=None ):
        state[ "asked" ] = ( method, url )
        return state[ "answer" ]

    monkeypatch.setattr( task_store_client, "_request", fake_request )
    return state


class Config:
    def __init__( self, **values ):
        self.values = { demo.STORE_URL_KEY: "http://store:7999", demo.ENABLED_KEY: True, demo.RELEASE_KEY: "v9", demo.TAIL_KEY: 2.0, **values }

    def get( self, key, default=None, return_type="string" ):
        return self.values.get( key, default )


@pytest.fixture( autouse=True )
def artifacts_in_tmp( tmp_path, monkeypatch ):
    """No test may write the live test-suite artifact folder."""
    monkeypatch.setattr( job_mod.TestSuiteJob, "_ARTIFACT_DIR", str( tmp_path / "artifacts" ) )


def make_plan( root ):
    plan, reason = demo.plan_recording( ENV, Config(), "ts-1::u", str( root ) )
    assert reason is None
    return plan


def record( plan, *names, video=True, timeline=True ):
    """Lay down what pytest-playwright and the E2E fixture leave behind for each test."""
    for name in names:
        folder = os.path.join( plan.capture_dir, name )
        os.makedirs( folder )
        if video:
            with open( os.path.join( folder, "video.webm" ), "wb" ) as handle: handle.write( name.encode() )
        if timeline:
            with open( os.path.join( folder, "timeline.json" ), "w" ) as handle:
                json.dump( { "test": name, "last_action_seconds": 3, "actions": [] }, handle )


def test_a_plan_names_the_capture_and_target_folders( tmp_path ):
    plan = make_plan( tmp_path )
    assert plan.capture_dir == str( tmp_path / "io/playwright-output/demo-ts-1--u" )
    assert plan.target_dir == str( tmp_path / "io/demo-videos/v9/4aa1c6a2" )
    assert ( plan.row_id, plan.priority, plan.tail_seconds ) == ( ROW, "P1", 2.0 )


@pytest.mark.parametrize( "env, config, reason", [
    ( {}, Config(), None ),
    ( ENV, Config( **{ demo.ENABLED_KEY: False } ), "is off" ),
    ( { **ENV, demo.ROW_ENV: "../4aa1c6a2" }, Config(), "full id" ),
    ( ENV, Config( **{ demo.RELEASE_KEY: "../x" } ), "folder name" ),
] )
def test_nothing_is_recorded_without_the_switch_a_row_and_a_high_priority( tmp_path, env, config, reason ):
    plan, said = demo.plan_recording( env, config, "ts-1", str( tmp_path ) )
    assert plan is None
    assert said is None if reason is None else reason in said


def test_only_a_suite_that_runs_browser_tests_records( tmp_path ):
    plan = make_plan( tmp_path )
    assert demo.suite_args( plan, "e2e_a" ) == [ "--video", "on", "--output", plan.capture_dir ]
    assert demo.suite_env( plan, "pytest_direct" ) == { "LUPIN_TEST_DEMO_TIMELINE": "1", "LUPIN_TEST_DEMO_CLICK_PAUSE": "1.0" }
    for none, suite in ( ( plan, "unit" ), ( None, "e2e" ) ):
        assert demo.suite_args( none, suite ) == [] and demo.suite_env( none, suite ) == {}


def test_one_passing_recording_is_copied_and_the_narration_left_alone( tmp_path ):
    plan = make_plan( tmp_path )
    record( plan, "test-fix" )
    os.makedirs( plan.target_dir )
    narration = os.path.join( plan.target_dir, "narration.txt" )
    with open( narration, "w" ) as handle: handle.write( "mine" )

    assert demo.collect_recording( plan, 0, "ts-1", "2026-12-16T00:00:00" ) == ( True, "recorded test-fix" )

    with open( os.path.join( plan.target_dir, "timeline.json" ) ) as handle: data = json.load( handle )
    assert data == { "version": 1, "row_id": ROW, "priority": "P1", "job_id": "ts-1", "recorded_at": "2026-12-16T00:00:00",
                     "video": "video.webm", "tail_seconds": 2.0, "test": "test-fix", "last_action_seconds": 3, "actions": [] }
    with open( os.path.join( plan.target_dir, "video.webm" ), "rb" ) as handle: assert handle.read() == b"test-fix"
    with open( narration ) as handle: assert handle.read() == "mine"
    assert not os.path.exists( plan.capture_dir )


@pytest.mark.parametrize( "exit_code, names, kwargs, reason", [
    ( 1, [ "a" ], {}, "exited 1" ),
    ( 0, [], {}, "0 tests were recorded" ),
    ( 0, [ "a", "b" ], {}, "2 tests were recorded" ),
    ( 0, [ "a" ], { "video": False }, "0 tests were recorded" ),
    ( 0, [ "a" ], { "timeline": False }, "0 tests were recorded" ),
] )
def test_nothing_is_kept_unless_exactly_one_passing_test_was_recorded( tmp_path, exit_code, names, kwargs, reason ):
    plan = make_plan( tmp_path )
    record( plan, *names, **kwargs )
    kept, said = demo.collect_recording( plan, exit_code, "ts-1", "now" )
    assert kept is False and reason in said
    assert not os.path.exists( plan.target_dir )
    assert not os.path.exists( plan.capture_dir )


def test_the_ready_card_names_the_folder_and_carries_the_narrate_link( tmp_path ):
    message, abstract = demo.ready_card( make_plan( tmp_path ), str( tmp_path ) )
    assert "4aa1c6a2" in message
    assert "`io/demo-videos/v9/4aa1c6a2`" in abstract
    assert f"[Narrate ▶](/app/tasks/narrate?row={ROW})" in abstract


# --- the job -------------------------------------------------------------------------------------

def make_job( env_vars=None, **kwargs ):
    return job_mod.TestSuiteJob( test_types=[ "e2e" ], user_id="u", user_email="u@t.com", session_id="s",
                                 env_vars=env_vars, **kwargs )


class Voice:
    def __init__( self ):
        self.notify = AsyncMock()

    def said( self ):
        return [ call.args[ 0 ] for call in self.notify.await_args_list ]


def test_a_job_that_names_no_row_reads_no_config( tmp_path, monkeypatch ):
    monkeypatch.setattr( demo, "plan_recording", lambda *args: pytest.fail( "planned" ) )
    job, voice = make_job(), Voice()
    asyncio.run( job._plan_demo_recording( voice, str( tmp_path ) ) )
    assert job._demo_plan is None and voice.said() == []


@pytest.mark.parametrize( "enabled, said", [ ( True, [] ), ( False, [ "No demo video: 'demo video record enabled' is off on this server" ] ) ] )
def test_the_job_plans_from_its_own_config_and_says_why_not( tmp_path, monkeypatch, enabled, said ):
    from cosa.config import configuration_manager
    job, voice = make_job( ENV ), Voice()
    monkeypatch.setattr( configuration_manager, "ConfigurationManager",
                         lambda **kwargs: Config( **{ demo.ENABLED_KEY: enabled } ) )
    asyncio.run( job._plan_demo_recording( voice, str( tmp_path ) ) )
    assert ( job._demo_plan is not None ) is enabled
    assert voice.said() == said


def test_the_suite_command_carries_the_recording_flags_only_while_a_plan_exists( tmp_path ):
    root = job_mod.cu.get_project_root()
    job  = make_job()
    assert "--video" not in job._suite_command( "e2e", root )[ 0 ]
    job._demo_plan = make_plan( tmp_path )
    cmd = job._suite_command( "e2e", root )[ 0 ]
    at  = cmd.index( "--video" )
    assert cmd[ at:at + 4 ] == [ "--video", "on", "--output", job._demo_plan.capture_dir ]


def test_the_recording_subprocess_is_told_to_time_its_actions( tmp_path, monkeypatch ):
    seen = {}

    def fake_popen( cmd, env=None, **kwargs ):
        seen.update( env )
        raise OSError( "stop here" )

    monkeypatch.setattr( job_mod.subprocess, "Popen", fake_popen )
    monkeypatch.delenv( "LUPIN_TEST_DEMO_TIMELINE", raising=False )
    job            = make_job()
    job._demo_plan = make_plan( tmp_path )
    job._run_suite( "e2e", job_mod.cu.get_project_root() )
    assert seen[ "LUPIN_TEST_DEMO_TIMELINE" ] == "1"


def finish( job, suite, exit_code, tmp_path ):
    voice, result = Voice(), { "exit_code": exit_code }
    asyncio.run( job._finish_demo_recording( suite, result, voice, str( tmp_path ) ) )
    return voice, result


def test_a_suite_that_did_not_record_is_left_alone( tmp_path ):
    voice, result = finish( make_job(), "e2e", 0, tmp_path )
    assert voice.said() == [] and "demo_video" not in result


def test_a_kept_video_is_announced_at_low_priority( tmp_path ):
    job            = make_job()
    job._demo_plan = make_plan( tmp_path )
    record( job._demo_plan, "test-fix" )
    voice, result  = finish( job, "e2e", 0, tmp_path )
    assert result[ "demo_video" ] == "recorded test-fix"
    assert voice.said() == [ "A silent demo video is ready for row 4aa1c6a2." ]
    assert voice.notify.await_args.kwargs[ "priority" ] == "low"
    assert "Narrate" in voice.notify.await_args.kwargs[ "abstract" ]


def test_a_video_that_was_not_kept_is_announced_with_its_reason( tmp_path ):
    job            = make_job()
    job._demo_plan = make_plan( tmp_path )
    voice, result  = finish( job, "e2e", 1, tmp_path )
    assert voice.said() == [ f"No demo video from e2e: {result[ 'demo_video' ]}" ]
    assert "exited 1" in result[ "demo_video" ]


def test_a_failed_copy_is_reported_and_does_not_stop_the_job( tmp_path, monkeypatch ):
    def refuse( *args ):
        raise OSError( "disk full" )

    monkeypatch.setattr( demo, "collect_recording", refuse )
    job            = make_job()
    job._demo_plan = make_plan( tmp_path )
    _, result      = finish( job, "e2e", 0, tmp_path )
    assert result[ "demo_video" ] == "the recording could not be saved: disk full"


def test_a_real_run_plans_first_and_collects_after_each_suite( tmp_path, monkeypatch ):
    from cosa.agents.test_suite import voice_io
    for name in ( "notify", "reconfigure", "set_job_id", "clear_job_id" ):
        monkeypatch.setattr( voice_io, name, AsyncMock() if name == "notify" else lambda *a, **k: None )
    job   = make_job()   # before the root moves: building a job reads the settings file
    monkeypatch.setattr( job_mod.cu, "get_project_root", lambda: str( tmp_path ) )
    calls = []
    for name in ( "_preflight_assert_exclusive_test_db", "_set_chain_identity", "_attest_tier_run" ):
        monkeypatch.setattr( job, name, lambda *args: None )
    monkeypatch.setattr( job, "_issue_suite_token", lambda suites: None )
    monkeypatch.setattr( job, "_plan_demo_recording", AsyncMock( side_effect=lambda *a: calls.append( "plan" ) ) )
    monkeypatch.setattr( job, "_finish_demo_recording", AsyncMock( side_effect=lambda *a: calls.append( "finish" ) ) )
    monkeypatch.setattr( job, "_run_suite", lambda suite, root: calls.append( "run" ) or {
        "passed": 1, "failed": 0, "skipped": 0, "errors": 0, "exit_code": 0, "log_path": None, "duration": 0.1 } )
    asyncio.run( job._execute() )
    assert calls == [ "plan", "run", "finish" ]


# --- the switch ----------------------------------------------------------------------------------

@pytest.mark.parametrize( "block, expected", [
    ( "Lupin: Development", True ), ( "Lupin: Testing", True ), ( "Lupin: Testing-GCS", False ), ( "Lupin: Baseline", False ),
] )
def test_the_switch_is_on_in_development_and_off_on_the_test_vm( block, expected ):
    root   = job_mod.cu.get_project_root()
    parser = configparser.ConfigParser( interpolation=None )
    parser.read( os.path.join( root, "src/conf/lupin-app.ini" ) )
    name = block
    while demo.ENABLED_KEY not in parser[ name ]:
        name = parser[ name ][ "inherits" ]
    assert parser[ name ].getboolean( demo.ENABLED_KEY ) is expected


# --- the submit script ---------------------------------------------------------------------------

def load_submit_script():
    path = os.path.join( job_mod.cu.get_project_root(), "src/scripts/submit-test-suite.py" )
    spec = importlib.util.spec_from_file_location( "submit_test_suite_demo", path )
    mod  = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( mod )
    return mod


def test_the_submit_takes_the_priority_from_the_task_store( store ):
    sts     = load_submit_script()
    payload = sts.build_payload( sts.parse_args( [ "--test-types", "e2e", "--demo-video-row", "4aa1c6a2" ] ) )
    assert payload[ "args" ][ "env_vars" ] == { demo.ROW_ENV: ROW }
    assert store[ "asked" ][ 0 ] == "GET" and store[ "asked" ][ 1 ].endswith( "/api/tasks/4aa1c6a2" )


@pytest.mark.parametrize( "answer, message", [
    ( ( False, 404, { "detail": "not found" } ), "answered 404" ),
    ( ( True, 200, { "id": ROW, "priority": "P2" } ), "only P0 and P1" ),
] )
def test_the_submit_refuses_a_row_it_cannot_record( store, capsys, answer, message ):
    store[ "answer" ] = answer
    sts = load_submit_script()
    assert sts.main( [ "--test-types", "e2e", "--demo-video-row", ROW ] ) == 1
    assert message in capsys.readouterr().err


@pytest.mark.parametrize( "junk", [ "/../x", "0", "\n", " " ] )
def test_a_full_uuid_with_junk_after_it_is_not_a_row_id( tmp_path, junk ):
    plan, said = demo.plan_recording( { **ENV, demo.ROW_ENV: ROW + junk }, Config(), "ts-1", str( tmp_path ) )
    assert plan is None and "full id" in said


def test_collecting_a_recording_saves_the_short_title_and_a_title_card_and_keeps_a_seats_cards( tmp_path, store ):
    store[ "answer" ] = ( True, 200, { "id": ROW, "priority": "P1", "title": "[LUPIN] The done card keeps its link" } )
    plan = make_plan( tmp_path )
    record( plan, "test-fix" )
    assert demo.collect_recording( plan, 0, "ts-1", "2026-12-16T00:00:00" )[ 0 ] is True
    with open( os.path.join( plan.target_dir, "title.txt" ) ) as handle: assert handle.read().strip() == "The done card keeps its link"
    with open( os.path.join( plan.target_dir, "cards.json" ) ) as handle:
        assert json.load( handle ) == { "title": { "heading": "The done card keeps its link", "lines": [ "P1" ] } }
    with open( os.path.join( plan.target_dir, "cards.json" ), "w" ) as handle: handle.write( "mine" )
    record( plan, "test-fix" )
    assert demo.collect_recording( plan, 0, "ts-2", "2026-12-16T00:00:00" )[ 0 ] is True
    with open( os.path.join( plan.target_dir, "cards.json" ) ) as handle: assert handle.read() == "mine"


def test_a_row_with_no_title_gets_no_title_file_and_no_cards( tmp_path ):
    plan = make_plan( tmp_path )
    record( plan, "test-fix" )
    assert demo.collect_recording( plan, 0, "ts-1", "2026-12-16T00:00:00" )[ 0 ] is True
    assert not os.path.exists( os.path.join( plan.target_dir, "title.txt" ) ) and not os.path.exists( os.path.join( plan.target_dir, "cards.json" ) )


def test_the_click_pause_is_read_from_the_ini_and_handed_to_the_run( tmp_path ):
    plan, reason = demo.plan_recording( ENV, Config( **{ demo.PAUSE_KEY: 0.25 } ), "ts-1::u", str( tmp_path ) )
    assert reason is None and plan.click_pause_seconds == 0.25
    assert demo.suite_env( plan, "e2e_b" )[ demo.CLICK_PAUSE_ENV ] == "0.25"


@pytest.mark.parametrize( "pause", [ -1, float( "nan" ) ] )
def test_a_bad_click_pause_is_refused_before_any_test_runs( tmp_path, pause ):
    plan, reason = demo.plan_recording( ENV, Config( **{ demo.PAUSE_KEY: pause } ), "ts-1", str( tmp_path ) )
    assert plan is None and demo.PAUSE_KEY in reason


def test_a_title_that_cannot_be_written_is_named_and_the_video_is_kept( tmp_path, store ):
    store[ "answer" ] = ( True, 200, { "id": ROW, "priority": "P1", "title": "[LUPIN] A title" } )
    plan = make_plan( tmp_path )
    record( plan, "test-fix" )
    os.makedirs( plan.target_dir )
    os.symlink( tmp_path / "elsewhere", os.path.join( plan.target_dir, "title.txt" ) )
    kept, message = demo.collect_recording( plan, 0, "ts-1", "2026-12-16T00:00:00" )
    assert kept is True and message.startswith( "recorded test-fix; its title card could not be saved: " )
    assert os.path.isfile( os.path.join( plan.target_dir, "video.webm" ) ) and not os.path.exists( tmp_path / "elsewhere" )


def test_a_caller_cannot_set_the_click_pause():
    assert job_mod.TestSuiteJob._filter_env_vars( { demo.CLICK_PAUSE_ENV: "9", **ENV } ) == ENV


@pytest.mark.parametrize( "name", [ demo.ROW_ENV, demo.TIMELINE_ENV, demo.CLICK_PAUSE_ENV, "LUPIN_TEST_DEMO_NEW" ] )
def test_the_env_option_cannot_set_a_demo_recording_name( capsys, name ):
    sts = load_submit_script()
    assert sts.main( [ "--test-types", "e2e", "--env", f"{name}=P0" ] ) == 1
    assert "use --demo-video-row" in capsys.readouterr().err


def test_a_caller_cannot_turn_the_action_timeline_on():
    assert job_mod.TestSuiteJob._filter_env_vars( { demo.TIMELINE_ENV: "1", **ENV } ) == ENV


def test_the_job_asks_the_store_and_ignores_a_priority_the_caller_sends( tmp_path, store ):
    store[ "answer" ] = ( True, 200, { "id": ROW, "priority": "P2" } )
    plan, said = demo.plan_recording( { **ENV, "LUPIN_TEST_DEMO_VIDEO_PRIORITY": "P0" }, Config(), "ts-1", str( tmp_path ) )
    assert plan is None and "this row is 'P2'" in said
    assert store[ "asked" ] == ( "GET", f"http://store:7999/api/tasks/{ROW}" )


@pytest.mark.parametrize( "answer, message", [
    ( ( False, None, { "error": "URLError: refused" } ), "None: URLError: refused" ),
    ( ( False, 404, { "detail": "not found" } ), "404: not found" ),
] )
def test_an_unreadable_store_records_nothing( tmp_path, store, answer, message ):
    store[ "answer" ] = answer
    plan, said = demo.plan_recording( ENV, Config(), "ts-1", str( tmp_path ) )
    assert plan is None and message in said


def test_a_missing_store_address_records_nothing_and_does_not_raise( tmp_path, monkeypatch ):
    monkeypatch.undo()
    plan, said = demo.plan_recording( ENV, Config( **{ demo.STORE_URL_KEY: "" } ), "ts-1", str( tmp_path ) )
    assert plan is None and "address is unusable" in said


def test_importing_the_job_does_not_load_playwright():
    code = "import sys, cosa.agents.test_suite.demo_recording, lupin_mcp.demo_video.timeline; print( 'playwright' in sys.modules )"
    env  = { **os.environ, "PYTHONPATH": os.path.join( job_mod.cu.get_project_root(), "src" ) }
    run  = subprocess.run( [ sys.executable, "-c", code ], env=env, capture_output=True, text=True, timeout=60, check=True )
    assert run.stdout.strip().endswith( "False" )
