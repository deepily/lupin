"""
The answer sheet settings of a run: defaults, the run's own values, and each refusal.

Venue: :7999 (unit).
"""
import json
import pathlib

import pytest

import cosa.utils.util as cu
from cosa.agents.answer_sheet import freeze
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import sheet_config

GIVEN = { "freeze" : "F1", "learning" : True }


class StubConfig:
    """A configuration manager that holds only the keys it is given."""

    def __init__( self, **values ):
        self.values = values

    def get_required( self, key ):
        return self.values[ key ]


INI = StubConfig( **{ sheet_config.JUDGE_MODEL_KEY : "judge-from-ini" } )


def folder_with_a_freeze( path ):
    path.mkdir( parents=True )
    freeze.cut( str( path ), { "model" : "j" }, "2026-12-16T00:00:00+00:00" )
    return path


def config( tmp_path, data ):
    path = tmp_path / "sheet-config.json"
    path.write_text( data if isinstance( data, str ) else json.dumps( data ) )
    return str( path )


def test_the_defaults_are_the_qualified_folder_and_the_inis_judge( tmp_path ):
    folder = folder_with_a_freeze( tmp_path / "answer-sheet" )
    checkout = tmp_path / "lupin"
    sheet  = sheet_config.load( config( tmp_path, GIVEN ), str( checkout ), "arm-1", config_mgr=INI )
    assert sheet == { "folder" : str( folder ), "judge_model" : "judge-from-ini", "mode" : "cumulative",
                      "freeze" : "F1", "learning" : True, "arm" : "arm-1", "phase" : "end-to-end" }


def test_the_file_may_name_its_own_folder_judge_and_mode( tmp_path ):
    folder = folder_with_a_freeze( tmp_path / "elsewhere" )
    given  = dict( GIVEN, folder=str( folder ), judge_model="other", mode="only" )
    sheet  = sheet_config.load( config( tmp_path, given ), "/no/checkout", "arm-1" )
    assert ( sheet[ "folder" ], sheet[ "judge_model" ], sheet[ "mode" ] ) == ( str( folder ), "other", "only" )


@pytest.mark.parametrize( "data, why", [
    ( "not json", "cannot be read" ),
    ( "[]", "not a JSON object" ),
    ( dict( GIVEN, arm="x" ), "unknown keys ['arm']" ),
    ( { "learning" : True }, "names no freeze point" ),
    ( { "freeze" : "F1" }, "'learning' must be a bool" ),
    ( dict( GIVEN, folder=7 ), "'folder' must be a str" ),
    ( dict( GIVEN, mode="some" ), "mode must be one of" ),
    ( dict( GIVEN, freeze="F9" ), "no freeze point named 'F9'" ),
] )
def test_a_config_the_run_cannot_use_is_refused( tmp_path, data, why ):
    folder_with_a_freeze( tmp_path / "answer-sheet" )
    with pytest.raises( err.HarnessError ) as raised:
        sheet_config.load( config( tmp_path, data ), str( tmp_path / "lupin" ), "arm-1", config_mgr=INI )
    assert raised.value.code == err.BAD_SPEC and why in str( raised.value )


def test_a_config_file_that_is_not_there_is_refused( tmp_path ):
    with pytest.raises( err.HarnessError ) as raised:
        sheet_config.load( str( tmp_path / "none.json" ), str( tmp_path / "lupin" ), "arm-1" )
    assert raised.value.code == err.BAD_SPEC


@pytest.mark.parametrize( "text, sha", [
    ( "a" * 40 + " 2026-12-16T00:00:00Z push-repo\n", "a" * 40 ),
    ( "unknown 2026-12-16T00:00:00Z push-repo\n", None ),
    ( "", None ),
] )
def test_the_workflow_commit_is_the_stamps_first_word( tmp_path, text, sha ):
    path = tmp_path / "stamp"
    path.write_text( text )
    assert harness.workflow_sha( str( path ) ) == sha


def test_a_stamp_that_cannot_be_read_has_no_commit( tmp_path ):
    binary = tmp_path / "binary"
    binary.write_bytes( b"\xff\xfe" )
    assert harness.workflow_sha( str( tmp_path / "none" ) ) is None and harness.workflow_sha( str( binary ) ) is None


def test_a_judge_the_ini_does_not_name_refuses_the_run( tmp_path ):
    folder_with_a_freeze( tmp_path / "answer-sheet" )
    with pytest.raises( err.HarnessError ) as raised:
        sheet_config.load( config( tmp_path, GIVEN ), str( tmp_path / "lupin" ), "arm-1", config_mgr=StubConfig() )
    assert raised.value.code == err.BAD_SPEC and sheet_config.JUDGE_MODEL_KEY in str( raised.value )


def test_the_shipped_ini_names_the_qualified_judge():
    text = ( pathlib.Path( cu.get_project_root() ) / "src/conf/lupin-app.ini" ).read_text()
    assert f"\n{sheet_config.JUDGE_MODEL_KEY}     = claude-opus-5-5\n" in text    # model-literal: pins the judge the row names


def test_a_freeze_point_given_to_the_load_is_the_runs( tmp_path ):
    folder_with_a_freeze( tmp_path / "answer-sheet" )
    given = { "learning" : True, "judge_model" : "j" }
    assert sheet_config.load( config( tmp_path, given ), str( tmp_path / "lupin" ), "arm-1", freeze="F1" )[ "freeze" ] == "F1"
