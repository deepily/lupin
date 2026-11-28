"""
Tests for the lines the coverage gate reported as missed at 49ce01b85.

Each case drives one path no other unit or cosa test ran, and asserts what that path does.
"""

import contextlib
import io
import json
import os
import runpy
import subprocess
import time

import pytest

_SCRIPTS = os.path.join( os.environ[ "LUPIN_ROOT" ], "src", "scripts" )


@pytest.mark.parametrize( "rel", [ "capture_proxy_decisions_fixture.py", "derive_cc_memory_peak.py" ] )
def test_a_script_refuses_to_start_when_lupin_root_is_unset( monkeypatch, rel ):
    """An unset root stops each script by name."""
    monkeypatch.delenv( "LUPIN_ROOT", raising=False )
    with pytest.raises( RuntimeError, match="LUPIN_ROOT not set" ):
        runpy.run_path( os.path.join( _SCRIPTS, rel ), run_name="not_main" )


@pytest.mark.parametrize( "length, offset_days, code, words", [
    ( 40,  30, 0, None ),
    (  0,  30, 2, "is blank" ),
    ( 40,  -1, 2, "refresh token lapsed" ),
    ( 40,   2, 3, "refresh token lapses" ),
] )
def test_the_refresh_mode_prints_a_finding_and_returns_its_code( monkeypatch, capsys, length, offset_days, code, words ):
    """Only an unhealthy refresh token prints a line, naming the container and the remedy."""
    module  = runpy.run_path( os.path.join( _SCRIPTS, "lib", "claude_login_expiry.py" ), run_name="not_main" )
    expires = int( time.time() * 1000 ) + offset_days * 86400 * 1000
    monkeypatch.delenv( "CLAUDE_LOGIN_WARN_DAYS", raising=False )

    assert module[ "refresh_main" ]( [ "x", "--refresh", "box", str( length ), str( expires ) ] ) == code

    out = capsys.readouterr().out
    if words is None:
        assert out == ""
    else:
        assert words in out and "docker exec -it box claude /login" in out


def test_an_unexpected_error_while_stamping_the_owner_is_logged_and_not_raised( monkeypatch ):
    """An unexpected error while reading owner credentials is logged and not raised."""
    from lupin_cli.claude_code.hooks.lib import hook_credentials
    from lupin_cli.claude_code.hooks.lib.cc_notification_listener import CCNotificationListener

    def _boom(): raise RuntimeError( "config reader broke" )

    monkeypatch.setattr( hook_credentials, "get_owner_credentials", _boom )
    listener = CCNotificationListener( email="s@lupin.deepily.ai", password="p", session_id_hash="abc12345", host="localhost", port=1 )
    logged   = []
    monkeypatch.setattr( listener, "_log", logged.append )

    listener._stamp_owner_user_id_on_bridge()

    assert len( logged ) == 1
    assert "owner_user_id stamp unexpected error" in logged[ 0 ] and "config reader broke" in logged[ 0 ]


def test_the_three_value_count_drops_the_priority_breakdown():
    """The three-value reader returns the full reader's first three values."""
    from lupin_cli.claude_code.hooks.lib import task_store_client as tc

    class _Response:
        status = 200
        def read( self ): return json.dumps( { "count": 3, "breakdown": { "queued": 3 }, "priority_breakdown": { "P1": 3 } } ).encode()

    class _Connection:
        def request( self, method, path, headers=None ): pass
        def getresponse( self ): return _Response()

    assert tc._count_on_connection( _Connection(), "/api/tasks?count_only=true", "k" ) == ( True, 3, { "queued": 3 } )


def test_with_no_settings_file_the_banner_still_reads_the_local_file( monkeypatch ):
    """With no user settings file, the hook count is zero and the local file is still read."""
    from lupin_cli.claude_code.hooks import register_session as rs

    local = os.path.join( os.getcwd(), ".mcp.json" )

    def _open( path, *args, **kwargs ):
        assert path == local, f"only the local file exists, yet {path} was opened"
        return io.StringIO( json.dumps( { "mcpServers": { "cosa-voice": {} } } ) )

    def _refused( *args, **kwargs ): raise OSError( "no server in a unit test" )

    monkeypatch.setattr( rs.os.path, "exists", lambda path: path == local )
    monkeypatch.setattr( rs, "detect_project", lambda: "lupin" )
    monkeypatch.setattr( rs, "is_known_project", lambda project: True )
    monkeypatch.setattr( "urllib.request.urlopen", _refused )
    monkeypatch.setattr( "builtins.open", _open )
    block = rs._check_cosa_voice_status()
    monkeypatch.undo()

    assert "registered (local scope" in block and "0/8 active" in block


def test_an_unreadable_bridge_file_warns_and_releases_nothing( monkeypatch, capsys, tmp_path ):
    """A bridge path that cannot be opened returns False with one warning on stderr."""
    from lupin_cli.claude_code.hooks import session_end
    from lupin_cli.claude_code.hooks.lib import session_bridge

    monkeypatch.setattr( session_bridge, "find_session_path_by_id", lambda session_id: str( tmp_path ) )

    assert session_end._release_voice_persona( "sess-1" ) is False
    assert "voice persona release failed (IsADirectoryError" in capsys.readouterr().err


# The checkpoint run script is all module-level code, so each case runs the whole file with its readers replaced.

_ASKS = [ { "id": f"a{n}", "response_type": "yes_no" if n < 3 else "multiple_choice", "question_embedding": None if n == 1 else [ 1.0 ] } for n in range( 4 ) ]


def _run_step9( monkeypatch, tmp_path, *, cohort_ids=( "a0", "a1", "a2" ), frozen_sha=None, frozen_correct=2 ):
    """
    Run the checkpoint script in a scratch folder with its readers and writers replaced.

    Requires:
        - cohort_ids are the ids the frozen cohort file names
        - frozen_sha, when given, replaces the true cohort hash in the retune report

    Ensures:
        - returns a dict of what the script handed to the report writer and the checkpoint writer
    """
    from cosa.agents.prediction_engine import prediction_engine
    from cosa.research.phi4_flash_lite_study import freeze_corpus
    from cosa.research.preference_replay import before_after_columns, checkpoint_report, replay_loop, retune, retune_run
    from cosa.rest.db import database

    seen = {}
    conf = tmp_path / "src" / "conf"
    conf.mkdir( parents=True )
    snapshot = freeze_corpus.sha256_of_rows( [ { "id": i } for i in cohort_ids ] )
    ( conf / "prediction-checkpoint-cohort.jsonl" ).write_text( "".join( json.dumps( { "id": i } ) + "\n" for i in cohort_ids ) )
    ( conf / "prediction-retune-report.json" ).write_text( json.dumps( {
        "cohort_sha256_all_ids" : frozen_sha or snapshot,
        "best_point"            : { "final_correct": frozen_correct, "final_per_100": 2.0, "tune_per_100": 1.0, "final_answer_rate_per_100": 4.0, "tune_answer_rate_per_100": 3.0 },
        "provenance"            : { "code_sha": "c" * 40, "driver_sha256": "d" * 64, "command": "retune" },
        "grid_points"           : [ "g" ],
        "tune_size"             : 1,
        "final_size"            : 2,
        "eligible"              : [ "e" ],
        "tune_cohort_sha256"    : "t",
        "report_only_sweep_points" : [ "s" ],
    } ) )
    ( tmp_path / "step8_result.json" ).write_text( json.dumps( { "report": "step eight" } ) )

    records = [ { "snapshot_sha256": snapshot, "meta": { "notification_id": a[ "id" ], "response_type": a[ "response_type" ], "correct": True, "family": a[ "id" ] } } for a in _ASKS[ :3 ] ]

    def _replay( asks, engine, sha, target_types ):
        seen[ "replayed" ] = [ a[ "id" ] for a in asks ]
        return { "records": { replay_loop.ENGINE_ARM: records, "always_yes": records, "prior_majority": records }, "unrebuildable_cases": 0 }

    def _render( summaries, final_by_type, report, findings, *args, **kwargs ):
        seen.update( final_by_type=final_by_type, report=report, findings=findings, coverage=kwargs[ "coverage" ] )
        return "the report text"

    def _write( text, rows, *paths ):
        seen[ "cohort_rows" ] = rows
        return { "written": True }

    class _Engine: pass

    summary = { "engine_correct": 2, "baseline_correct": 3, "engine_only_right": 1, "baseline_only_right": 2, "floor_met": True, "verdict": "baseline better" }
    mix     = { "yes_no": 1, "multiple_choice": 1 }
    scores  = { "yes_no": { "correct": 1, "asks": 1 }, "multiple_choice": { "correct": 0, "asks": 1 } }

    monkeypatch.setattr( database, "get_db", lambda: contextlib.nullcontext( object() ) )
    monkeypatch.setattr( prediction_engine, "PredictionEngine", _Engine )
    monkeypatch.setattr( retune_run, "read_cohort", lambda session: ( list( _ASKS ), [] ) )
    monkeypatch.setattr( retune_run, "_open_engine", _Engine )
    monkeypatch.setattr( retune, "split_windows", lambda n: ( 1, n - 1 ) )
    monkeypatch.setattr( before_after_columns, "_mix", lambda rs: mix )
    monkeypatch.setattr( before_after_columns, "_scores", lambda rs: scores )
    monkeypatch.setattr( replay_loop, "replay", _replay )
    monkeypatch.setattr( replay_loop, "summarize", lambda run, arm, floor: summary )
    monkeypatch.setattr( checkpoint_report, "render_report", _render )
    monkeypatch.setattr( checkpoint_report, "write_checkpoint", _write )
    monkeypatch.setattr( checkpoint_report, "refuse_post_checkpoint_report", lambda rs, path: rs[ 0 ][ "snapshot_sha256" ] )
    monkeypatch.setattr( subprocess, "check_output", lambda argv, text: "f" * 40 + "\n" )
    monkeypatch.setattr( "sys.argv", [ "step9", str( tmp_path ) ] )
    monkeypatch.chdir( tmp_path )

    runpy.run_path( os.path.join( _SCRIPTS, "preference_step9_checkpoint_run.py" ), run_name="not_main" )
    seen[ "text" ] = ( conf / "prediction-checkpoint-report.md" ).read_text()
    return seen


def test_the_step_9_script_reports_only_the_frozen_cohort( monkeypatch, tmp_path, capsys ):
    """An ask scored after the freeze is left out of the report and the checkpoint."""
    seen = _run_step9( monkeypatch, tmp_path )

    assert seen[ "replayed" ] == [ "a0", "a1", "a2" ]
    assert seen[ "cohort_rows" ] == [ { "id": "a0" }, { "id": "a1" }, { "id": "a2" } ]
    assert seen[ "final_by_type" ] == { "yes_no": 2, "multiple_choice": 0 }
    assert seen[ "coverage" ][ "cohort_asks" ] == 3 and seen[ "report" ] == "step eight" and seen[ "text" ] == "the report text"
    out = capsys.readouterr().out
    assert "live asks 4 not in the frozen cohort 1" in out and "baseline arm shas -> True" in out


@pytest.mark.parametrize( "kwargs, words", [
    ( { "frozen_sha": "0" * 64 }, "cohort moved since the freeze" ),
    ( { "frozen_correct": 9 },    "disagrees with the freeze" ),
] )
def test_the_step_9_script_stops_before_writing_when_it_disagrees_with_the_freeze( monkeypatch, tmp_path, kwargs, words ):
    """A moved cohort or a different replay result stops the run before any report file."""
    with pytest.raises( AssertionError, match=words ):
        _run_step9( monkeypatch, tmp_path, **kwargs )
    assert not ( tmp_path / "src" / "conf" / "prediction-checkpoint-report.md" ).exists()
