"""
The settings check: a drawing's `setting` sources against the values in the settings file.

Venue: :7999-eligible. It reads the committed settings file and writes nothing.
"""
import json

import pytest

import cosa.utils.util as cu
from cosa.agents.process_explainer import settings_check
from cosa.config.configuration_manager import ConfigurationManager

ARGS    = ( "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini "
            "config_block_id=Lupin:+Development" )
KEY     = "kernel gate reader"
FIXTURE = cu.get_project_root() + "/src/tests/unit/fixtures/process_explainer/kernel-architecture.scenes.json"


@pytest.fixture
def config( monkeypatch ):
    """The real manager over the real INI; a fresh singleton before and after."""
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    yield mgr
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


def drawing( *settings, status="built, switched off" ):
    """A drawing with the second setting on an arrow and the others on elements."""
    data = { "elements": {}, "arrows": { "now": [] } }
    for number, setting in enumerate( settings ):
        source = { "setting": setting }
        if number == 1: data[ "arrows" ][ "now" ].append( { "name": "x", "from": "a", "to": "b", "status": status, "source": source } )
        else: data[ "elements" ][ f"box{number}" ] = { "now": { "column": 1, "row": 1, "label": "B", "kind": "process", "status": status, "source": source } }
    return data


# ---- a matching status passes


def test_a_setting_that_matches_the_file_passes( config ):
    assert config.get( KEY ) == "strings"
    report = settings_check.check_settings( drawing( { KEY: "strings" } ), config )
    assert report == { "verdict": "passed", "checked": [ ( KEY, "strings" ) ], "refused": [] }


def test_every_setting_of_a_source_is_checked( config ):
    report = settings_check.check_settings( drawing( { KEY: "strings", "kernel gate box enabled": "true" } ), config )
    assert report[ "verdict" ] == settings_check.PASSED
    assert report[ "checked" ] == [ ( KEY, "strings" ), ( "kernel gate box enabled", "true" ) ]


def test_every_setting_of_an_arrow_is_checked_too( config ):
    report = settings_check.check_settings( drawing( { KEY: "strings" }, { KEY: "strings", "kernel gate box enabled": "false" } ), config )
    assert report[ "refused" ] == [ "arrow 1 in state 'now': the setting 'kernel gate box enabled' is 'true' in the settings file, and the drawing says 'false'" ]


def test_a_setting_said_by_two_places_is_listed_once( config ):
    assert settings_check.check_settings( drawing( { KEY: "strings" }, { KEY: "strings" }, { KEY: "strings" } ), config )[ "checked" ] == [ ( KEY, "strings" ) ]


def test_blanks_round_a_value_do_not_make_a_difference( config ):
    config.set_config( KEY, "  strings " )
    assert settings_check.check_settings( drawing( { KEY: "strings " } ), config )[ "verdict" ] == settings_check.PASSED


def test_a_planned_status_is_held_to_its_setting_too( config ):
    assert settings_check.check_settings( drawing( { KEY: "observe" }, status="planned" ), config )[ "verdict" ] == settings_check.REFUSED
    assert settings_check.check_settings( drawing( { KEY: "strings" }, status="planned" ), config )[ "verdict" ] == settings_check.PASSED


def test_a_setting_beside_no_status_is_checked_as_well( config ):
    data = drawing( { KEY: "observe" } )
    del data[ "elements" ][ "box0" ][ "now" ][ "status" ]
    assert settings_check.check_settings( data, config )[ "verdict" ] == settings_check.REFUSED


# ---- a status that disagrees is refused


def test_a_value_that_differs_is_refused_naming_both( config ):
    report = settings_check.check_settings( drawing( { KEY: "observe" } ), config )
    assert report[ "verdict" ] == settings_check.REFUSED
    assert report[ "refused" ] == [ f"element 'box0' in state 'now': the setting '{KEY}' is 'strings' in the settings file, and the drawing says 'observe'" ]
    assert report[ "checked" ] == []


def test_an_arrow_that_disagrees_is_named_as_an_arrow( config ):
    report = settings_check.check_settings( drawing( { KEY: "strings" }, { KEY: "acts" } ), config )
    assert report[ "refused" ] == [ f"arrow 1 in state 'now': the setting '{KEY}' is 'strings' in the settings file, and the drawing says 'acts'" ]
    assert report[ "checked" ] == [ ( KEY, "strings" ) ]


def test_a_key_the_file_lacks_is_refused( config ):
    report = settings_check.check_settings( drawing( { "kernel gate made up": "yes" } ), config )
    assert report[ "verdict" ] == settings_check.REFUSED
    assert report[ "refused" ] == [ "element 'box0' in state 'now': the setting 'kernel gate made up' is not in the settings file" ]


def test_a_value_that_changes_in_the_file_is_refused_afterwards( config ):
    data = drawing( { KEY: "strings" } )
    assert settings_check.check_settings( data, config )[ "verdict" ] == settings_check.PASSED
    config.set_config( KEY, "observe" )
    report = settings_check.check_settings( data, config )
    assert report[ "verdict" ] == settings_check.REFUSED
    assert "is 'observe' in the settings file, and the drawing says 'strings'" in report[ "refused" ][ 0 ]
    config.set_config( KEY, "strings" )
    assert settings_check.check_settings( data, config )[ "verdict" ] == settings_check.PASSED


def test_a_difference_is_one_of_text_so_case_counts( config ):
    assert settings_check.check_settings( drawing( { KEY: "Strings" } ), config )[ "verdict" ] == settings_check.REFUSED


def test_every_fault_is_reported_and_the_good_ones_are_still_listed( config ):
    report = settings_check.check_settings( drawing( { KEY: "observe", "kernel gate box enabled": "true" }, { "nothing here": "x" } ), config )
    assert len( report[ "refused" ] ) == 2
    assert report[ "checked" ] == [ ( "kernel gate box enabled", "true" ) ]


# ---- what it reads


def test_a_drawing_with_no_setting_passes_and_reads_nothing():
    class Untouched:
        def exists( self, key ): raise AssertionError( "the settings were read" )
        def get( self, key, **kwargs ): raise AssertionError( "the settings were read" )
    report = settings_check.check_settings( { "elements": { "a": { "now": { "source": { "quote": "q" } } } }, "arrows": { "now": [ { "source": { "code": "r:f" } } ] } }, Untouched() )
    assert report == { "verdict": "passed", "checked": [], "refused": [] }


def test_the_sources_are_listed_with_the_words_the_reader_uses():
    data = drawing( { KEY: "strings", "b": "2" }, { "c": "3" } )
    data[ "elements" ][ "plain" ] = { "now": { "source": { "quote": "q" } } }
    assert settings_check.read_setting_sources( data ) == [ ( "element 'box0' in state 'now'", KEY, "strings" ), ( "element 'box0' in state 'now'", "b", "2" ), ( "arrow 1 in state 'now'", "c", "3" ) ]


def test_the_process_own_manager_is_used_when_none_is_given( monkeypatch ):
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    assert settings_check.check_settings( drawing( { KEY: "strings" } ) )[ "verdict" ] == settings_check.PASSED
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


# ---- the kernel map


def test_the_kernel_map_holds_four_statuses_and_the_committed_file_agrees_with_all( config ):
    """The statuses come from the committed fixture, not from this test."""
    data   = json.load( open( FIXTURE, encoding="utf-8" ) )
    found  = settings_check.read_setting_sources( data )
    assert len( found ) == 4 and { ( key, value ) for _, key, value in found } == { ( KEY, "strings" ) }
    report = settings_check.check_settings( data, config )
    assert report == { "verdict": "passed", "checked": [ ( KEY, "strings" ) ], "refused": [] }


def test_the_kernel_map_is_refused_when_the_reader_is_switched_on( config ):
    config.set_config( KEY, "acts" )
    report = settings_check.check_settings( json.load( open( FIXTURE, encoding="utf-8" ) ), config )
    assert report[ "verdict" ] == settings_check.REFUSED
    assert len( report[ "refused" ] ) == 4
