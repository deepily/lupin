"""
The architecture check: code and settings recorded in checks.json, and the pins.

Venue: :7999-eligible. The design repo is built under the test's temporary folder, and nothing else is written.
"""
import json
import os
import pathlib

import pytest

from cosa.agents.process_explainer import architecture_check as ac
from cosa.agents.process_explainer import checks, code_check
from lupin_mcp.demo_video.demo_script import ScriptError
from cosa.agents.process_explainer import run_folder as runs
from cosa.utils.file_hash import file_sha256
from tests.unit.test_process_explainer_code_check import ( GATE, MATCH, REPO, commit, config, drawing, repos, root, write )  # noqa: F401

SETTING  = { "kernel gate reader": "strings" }
WRONG    = { "kernel gate reader": "acts" }


def scene_file( tmp_path, *codes, setting=None, pins=None ):
    """Write a scene file as drawing builds it, and return its path and what it holds."""
    data = { **drawing( *codes ), "scenes": [] }
    if setting is not None: data[ "elements" ][ "setbox" ] = { "now": { "column": 2, "row": 1, "label": "S", "kind": "service", "source": { "setting": setting } } }
    if pins is not None: data[ "pins" ] = pins
    path = tmp_path / "scenes.json"
    path.write_text( json.dumps( data ), encoding="utf-8" )
    return path, data


def checks_file( folder, scene_hash="a" * 64, architecture=None ):
    """Write the smallest checks.json the saved-result reader accepts."""
    body = { "result": "pass", "cause": None, "detail": None, "quotes": [], "judged": { "scene_file": scene_hash, "explainer": "b" * 64, "stills": None, "model": "m",
             "agy_version": None, "prompt_version": "1" }, "agy_path": None, "kept_calls": [],
             "lines": [ { "scene": "s", "line": 1, "text": "t", "result": "pass", "fault": None, "reason": None, "acceptance": None, "rests_on": "c" * 64 } ] }
    if architecture is not None: body[ "architecture" ] = architecture
    folder.mkdir( exist_ok=True )
    ( folder / "checks.json" ).write_text( json.dumps( body ), encoding="utf-8" )


@pytest.fixture
def load( monkeypatch ):
    """Read the scene file as plain JSON, since the test drawings carry no explainer."""
    monkeypatch.setattr( ac.scenes, "load_scenes", lambda path, repos: json.loads( pathlib.Path( path ).read_text( encoding="utf-8" ) ) )


def saved( folder ): return json.loads( ( folder / "checks.json" ).read_text( encoding="utf-8" ) )


# ---- what makes a drawing an architecture

def test_a_drawing_with_code_or_a_setting_is_an_architecture( tmp_path ):
    assert ac.is_architecture( scene_file( tmp_path, GATE )[ 1 ] ) is True
    assert ac.is_architecture( scene_file( tmp_path, setting=SETTING )[ 1 ] ) is True


def test_a_drawing_with_neither_is_not( tmp_path ):
    assert ac.is_architecture( { "elements": {}, "arrows": {} } ) is False


# ---- the check

def test_a_drawing_with_no_architecture_is_left_alone( tmp_path, repos, load ):
    path, _ = scene_file( tmp_path )
    assert ac.check_architecture( path, repos, str( tmp_path / "f" ) ) is None
    assert not ( tmp_path / "f" ).exists()


def test_a_passing_drawing_records_commit_cleanliness_and_pins( tmp_path, repos, root, config, load ):
    sha = commit( root )
    path, _ = scene_file( tmp_path, GATE, MATCH, setting=SETTING )
    folder = tmp_path / "f"; checks_file( folder )
    result = ac.check_architecture( path, repos, str( folder ), config )
    arch = saved( folder )[ "architecture" ]
    assert result[ "architecture" ] == arch
    assert arch[ "result" ] == checks.PASS
    assert arch[ "code" ][ "commits" ] == { REPO: sha } and arch[ "code" ][ "clean" ] == { REPO: True }
    assert sorted( arch[ "code" ][ "pins" ] ) == sorted( [ GATE, MATCH ] )
    assert arch[ "settings" ][ "checked" ] == [ [ "elements 'setbox' at now", "kernel gate reader", "strings" ] ] or arch[ "settings" ][ "checked" ]


def test_a_dirty_checkout_is_recorded_as_not_clean( tmp_path, repos, root, config, load ):
    commit( root ); write( root, "src/uhw_kernel/new.py", "x = 1\n" )
    path, _ = scene_file( tmp_path, GATE )
    folder = tmp_path / "f"; checks_file( folder )
    ac.check_architecture( path, repos, str( folder ), config )
    assert saved( folder )[ "architecture" ][ "code" ][ "clean" ] == { REPO: False }


def test_a_folder_that_is_not_a_checkout_has_an_unknown_cleanliness( tmp_path ):
    assert code_check.read_clean( tmp_path ) is None


def test_a_missing_git_program_is_an_unknown_cleanliness( tmp_path, monkeypatch ):
    def refuse( *a, **k ): raise FileNotFoundError( "git" )
    monkeypatch.setattr( code_check.subprocess, "run", refuse )
    assert code_check.read_clean( tmp_path ) is None


def test_a_made_up_name_refuses_and_is_recorded( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, f"{REPO}:uhw_kernel.gate.nothing" )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( checks.ChecksFailed ) as stopped: ac.check_architecture( path, repos, str( folder ), config )
    assert "nothing" in str( stopped.value )
    assert stopped.value.checks[ "result" ] == checks.REFUSED
    assert saved( folder )[ "architecture" ][ "result" ] == checks.REFUSED


def test_a_setting_that_disagrees_refuses( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, GATE, setting=WRONG )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( checks.ChecksFailed ) as stopped: ac.check_architecture( path, repos, str( folder ), config )
    assert "kernel gate reader" in str( stopped.value )


def test_an_unreadable_repo_could_not_check( tmp_path, config, load ):
    path, _ = scene_file( tmp_path, GATE )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( checks.ChecksFailed ) as stopped: ac.check_architecture( path, {}, str( folder ), config )
    assert stopped.value.checks[ "result" ] == checks.COULD_NOT_CHECK
    assert "could not check" in str( stopped.value )


def test_a_changed_function_is_listed_and_does_not_refuse( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, GATE, pins={ GATE: "0" * 10 } )
    folder = tmp_path / "f"; checks_file( folder )
    ac.check_architecture( path, repos, str( folder ), config )
    arch = saved( folder )[ "architecture" ]
    assert arch[ "result" ] == checks.PASS and [ c[ "code" ] for c in arch[ "code" ][ "changed" ] ] == [ GATE ]


def test_no_checks_json_stops_the_run_with_nothing_written( tmp_path, repos, config, load ):
    path, _ = scene_file( tmp_path, GATE )
    with pytest.raises( ScriptError, match="no usable checks.json" ): ac.check_architecture( path, repos, str( tmp_path / "f" ), config )


def test_a_refused_architecture_may_not_be_narrated( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, f"{REPO}:uhw_kernel.gate.nothing" )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( checks.ChecksFailed ): ac.check_architecture( path, repos, str( folder ), config )
    assert checks.may_be_narrated( saved( folder ) ) is False
    assert checks.may_be_narrated( checks._without_architecture( saved( folder ) ) ) is True


def test_a_passing_architecture_may_be_narrated( tmp_path ):
    folder = tmp_path / "f"; checks_file( folder, architecture={ "result": "pass" } )
    assert checks.may_be_narrated( saved( folder ) ) is True


def test_checks_json_with_an_architecture_still_reads( tmp_path ):
    folder = tmp_path / "f"; checks_file( folder, architecture={ "result": "pass" } )
    assert checks._read_saved( str( folder ) )[ "architecture" ] == { "result": "pass" }


# ---- the pins

def test_pinning_writes_every_code_name_with_its_pin( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, GATE, MATCH )
    folder = tmp_path / "f"; checks_file( folder, scene_hash=checks.file_sha256( path ) )
    result = ac.pin_architecture( path, repos, str( folder ), config )
    pinned = json.loads( path.read_text( encoding="utf-8" ) )[ "pins" ]
    assert sorted( pinned ) == sorted( [ GATE, MATCH ] ) and all( len( pin ) == 10 for pin in pinned.values() )
    assert result[ "architecture" ][ "code" ][ "changed" ] == []
    assert saved( folder )[ "judged" ][ "scene_file" ] == checks.hash_content( json.loads( path.read_text( encoding="utf-8" ) ) )


def test_pinning_keeps_a_two_voice_result_saved_before_speakers_were_hashed( tmp_path, repos, root, config, load ):
    commit( root )
    path, data = scene_file( tmp_path, GATE, MATCH )
    lines = [ { "text": "One.", "speaker": "Maria" }, { "text": "Two.", "speaker": "Mr. Radio" } ]
    data  = { **data, "speaker": "Mr. Radio", "misreadings": [], "grid": {}, "scenes": [ { "name": "s", "quote": "q", "lines": lines } ] }
    path.write_text( json.dumps( data ), encoding="utf-8" )
    folder = tmp_path / "f"; checks_file( folder )
    held = saved( folder )
    held[ "judged" ][ "scene_file" ] = checks.hash_content( data, voiced=False )
    held[ "lines" ] = [ { **line, "result": "pass" } for line in checks._list_lines( data, "b" * 64, False ) ]
    ( folder / "checks.json" ).write_text( json.dumps( held ), encoding="utf-8" )
    ac.pin_architecture( path, repos, str( folder ), config )
    pinned = json.loads( path.read_text( encoding="utf-8" ) )
    assert saved( folder )[ "judged" ][ "scene_file" ] == checks.hash_content( pinned ) != checks.hash_content( pinned, voiced=False )
    assert [ line[ "rests_on" ] for line in saved( folder )[ "lines" ] ] == [ line[ "rests_on" ] for line in checks._list_lines( pinned, "b" * 64, True ) ]


def test_pinning_leaves_a_judged_hash_of_another_file_alone( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, GATE )
    folder = tmp_path / "f"; checks_file( folder, scene_hash="d" * 64 )
    ac.pin_architecture( path, repos, str( folder ), config )
    assert saved( folder )[ "judged" ][ "scene_file" ] == "d" * 64


def test_pinning_replaces_old_pins( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, GATE, pins={ GATE: "0" * 10 } )
    folder = tmp_path / "f"; checks_file( folder )
    ac.pin_architecture( path, repos, str( folder ), config )
    assert json.loads( path.read_text( encoding="utf-8" ) )[ "pins" ][ GATE ] != "0" * 10


def test_pinning_a_drawing_with_no_code_is_refused( tmp_path, repos, config, load ):
    path, _ = scene_file( tmp_path, setting=SETTING )
    with pytest.raises( ValueError, match="no code source" ): ac.pin_architecture( path, repos, str( tmp_path / "f" ), config )


def test_pinning_without_checks_json_writes_nothing( tmp_path, repos, root, config, load ):
    path, _ = scene_file( tmp_path, GATE ); before = path.read_text( encoding="utf-8" )
    with pytest.raises( ScriptError ): ac.pin_architecture( path, repos, str( tmp_path / "f" ), config )
    assert path.read_text( encoding="utf-8" ) == before


def test_pinning_a_refused_drawing_writes_nothing( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, f"{REPO}:uhw_kernel.gate.nothing", setting=WRONG ); before = path.read_text( encoding="utf-8" )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( ValueError, match="cannot be pinned" ): ac.pin_architecture( path, repos, str( folder ), config )
    assert path.read_text( encoding="utf-8" ) == before


def test_pinning_an_unreadable_repo_writes_nothing( tmp_path, config, load ):
    path, _ = scene_file( tmp_path, GATE ); before = path.read_text( encoding="utf-8" )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( ValueError, match="could not check" ): ac.pin_architecture( path, {}, str( folder ), config )
    assert path.read_text( encoding="utf-8" ) == before


# ---- the file as pinning leaves it

def test_the_pins_are_written_in_sorted_order_after_the_keys_the_file_had( tmp_path, repos, root, config, load ):
    commit( root )
    path, data = scene_file( tmp_path, MATCH, GATE )   # MATCH sorts after GATE, and comes first in the drawing
    folder = tmp_path / "f"; checks_file( folder )
    ac.pin_architecture( path, repos, str( folder ), config )
    written = json.loads( path.read_text( encoding="utf-8" ) )
    assert list( written[ "pins" ] ) == sorted( [ GATE, MATCH ] ) == [ GATE, MATCH ]
    assert list( written ) == [ *data, "pins" ]


def test_the_file_is_written_with_two_spaces_of_indent_and_a_final_newline( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, GATE )
    folder = tmp_path / "f"; checks_file( folder )
    ac.pin_architecture( path, repos, str( folder ), config )
    text = path.read_text( encoding="utf-8" )
    assert text.endswith( "}\n" ) and not text.endswith( "\n\n" ) and '\n  "pins": {' in text


def test_a_refusal_lists_the_code_faults_before_the_setting_faults( tmp_path, repos, root, config, load ):
    commit( root )
    path, _ = scene_file( tmp_path, f"{REPO}:uhw_kernel.gate.nothing", setting=WRONG )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( checks.ChecksFailed ) as stopped: ac.check_architecture( path, repos, str( folder ), config )
    lines = str( stopped.value ).split( "\n" )
    assert len( lines ) == 2 and "nothing" in lines[ 0 ] and "kernel gate reader" in lines[ 1 ]


def test_a_repo_that_could_not_be_read_is_named_in_the_failure( tmp_path, config, load ):
    path, _ = scene_file( tmp_path, GATE )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( checks.ChecksFailed ) as stopped: ac.check_architecture( path, {}, str( folder ), config )
    assert str( stopped.value ).startswith( f"{REPO}: could not check" )


def test_refused_lines_come_before_could_not_check_lines_in_one_failure( tmp_path, config, load ):
    path, _ = scene_file( tmp_path, GATE, setting=WRONG )
    folder = tmp_path / "f"; checks_file( folder )
    with pytest.raises( checks.ChecksFailed ) as stopped: ac.check_architecture( path, {}, str( folder ), config )
    lines = str( stopped.value ).split( "\n" )
    assert stopped.value.checks[ "result" ] == checks.REFUSED and len( lines ) == 2
    assert "kernel gate reader" in lines[ 0 ] and lines[ 1 ].startswith( f"{REPO}: could not check" )


# ---- the Narrate click

def approved_run( tmp_path, monkeypatch, *codes, pins=None ):
    """A run folder holding a scene copy of the given codes, its run.json and its checks."""
    folder = tmp_path / "run"
    folder.mkdir()
    copy = scene_file( tmp_path, *codes, pins=pins )[ 0 ].rename( folder / runs.SCENES_NAME )
    checks_file( folder, scene_hash=file_sha256( copy ) )
    ( folder / runs.RUN_NAME ).write_text( "{}", encoding="utf-8" )
    monkeypatch.setattr( runs, "load_scenes", lambda path, repos: json.loads( pathlib.Path( path ).read_text( encoding="utf-8" ) ) )
    return folder, copy


def test_the_click_pins_the_run_copy_and_marks_it_for_copying_back( tmp_path, repos, config, load, monkeypatch ):
    folder, copy = approved_run( tmp_path, monkeypatch, GATE, MATCH )
    os.utime( copy, ns=( 5_000, 5_000 ) )
    assert runs.pin_approved( folder, repos, config ) is True
    assert copy.stat().st_mtime_ns == 5_000
    assert sorted( json.loads( copy.read_text() )[ "pins" ] ) == sorted( [ GATE, MATCH ] )
    assert json.loads( ( folder / runs.RUN_NAME ).read_text() )[ "edited" ] is True
    assert saved( folder )[ "judged" ][ "scene_file" ] == checks.hash_content( json.loads( copy.read_text() ) )
    ( folder / runs.RUN_NAME ).write_text( "{}", encoding="utf-8" )
    assert runs.pin_approved( folder, repos, config ) is False
    assert json.loads( ( folder / runs.RUN_NAME ).read_text() ) == {}


def test_the_click_leaves_a_drawing_with_no_code_alone( tmp_path, repos, config, load, monkeypatch ):
    folder, copy = approved_run( tmp_path, monkeypatch )
    before = copy.read_bytes()
    assert runs.pin_approved( folder, repos, config ) is False and copy.read_bytes() == before
