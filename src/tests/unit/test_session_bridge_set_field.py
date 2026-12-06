"""
Unit tests for session_bridge.set_bridge_field, the one writer of a single bridge field.

The three setters that copied its body, and the fleet report tool's mark, must all go through it.
"""

import json

import pytest

from lupin_cli.claude_code.hooks.lib import session_bridge as sb
from lupin_mcp import fleet_report_tools as tools


@pytest.fixture
def bridge_file( tmp_path, monkeypatch ):
    path = tmp_path / "cc-1.json"
    monkeypatch.setattr( sb, "find_session_path_by_id", lambda sid: path if sid == "sid" else None )
    return path


@pytest.fixture
def writes( monkeypatch ):
    calls = []
    real  = sb.atomic_write_json
    monkeypatch.setattr( sb, "atomic_write_json", lambda path, data: calls.append( data ) or real( path, data ) )
    return calls


@pytest.mark.parametrize( "value", [ "v", True, None, { "name": "n" } ] )
def test_the_value_is_stored_as_given_beside_every_other_field( bridge_file, value ):
    bridge_file.write_text( json.dumps( { "keep": 1 } ) )
    assert sb.set_bridge_field( "sid", "k", value ) is True
    assert json.loads( bridge_file.read_text() ) == { "keep": 1, "k": value }


def test_no_bridge_means_no_file_is_made( bridge_file, tmp_path ):
    assert sb.set_bridge_field( "unknown", "k", "v" ) is False
    assert sb.set_bridge_field( "sid", "k", "v" ) is False
    assert list( tmp_path.iterdir() ) == []


@pytest.mark.parametrize( "content", [ b"{nope", b"[ 1 ]", b"\xff\xfe{" ] )
def test_a_bridge_that_cannot_be_parsed_answers_false_and_is_left_alone( bridge_file, content ):
    bridge_file.write_bytes( content )
    assert sb.set_bridge_field( "sid", "k", "v" ) is False
    assert bridge_file.read_bytes() == content


def test_a_failed_write_answers_false( bridge_file, monkeypatch ):
    bridge_file.write_text( "{}" )
    monkeypatch.setattr( sb, "atomic_write_json", lambda path, data: False )
    assert sb.set_bridge_field( "sid", "k", "v" ) is False


def test_by_default_an_unchanged_value_is_written_again( bridge_file, writes ):
    bridge_file.write_text( json.dumps( { "k": "v" } ) )
    assert sb.set_bridge_field( "sid", "k", "v" ) is True
    assert writes == [ { "k": "v" } ]


def test_skip_unchanged_does_not_write_a_value_already_there( bridge_file, writes ):
    bridge_file.write_text( json.dumps( { "k": True } ) )
    assert sb.set_bridge_field( "sid", "k", True, skip_unchanged=True ) is True
    assert writes == []


@pytest.mark.parametrize( "held, value", [ ( {}, None ), ( { "k": 1 }, True ), ( { "k": "old" }, "new" ) ] )
def test_skip_unchanged_still_writes_an_absent_field_another_type_or_another_value( bridge_file, writes, held, value ):
    bridge_file.write_text( json.dumps( held ) )
    assert sb.set_bridge_field( "sid", "k", value, skip_unchanged=True ) is True
    assert writes == [ { "k": value } ]


@pytest.mark.parametrize( "call, expected", [
    ( lambda: sb._set_str_field( "sid", "k", 7 ),               ( "sid", "k", "7" ) ),
    ( lambda: sb.set_voice_persona( "sid", { "name": "n" } ),   ( "sid", "voice_persona", { "name": "n" } ) ),
    ( lambda: sb.set_manager_figure_implicit( "sid", 1 ),       ( "sid", sb.MANAGER_FIGURE_BRIDGE_FIELD, True ) ),
    ( lambda: sb.set_last_autonarrated_turn_id( "sid", 12 ),    ( "sid", "last_autonarrated_turn_id", "12" ) ),
] )
def test_each_setter_goes_through_the_shared_writer_and_returns_its_answer( monkeypatch, call, expected ):
    seen = []
    monkeypatch.setattr( sb, "set_bridge_field", lambda *args: seen.append( args ) or "answer" )
    assert call() == "answer"
    assert seen == [ expected ]


def test_the_fleet_report_mark_goes_through_the_shared_writer( monkeypatch ):
    seen = []
    monkeypatch.setattr( tools, "set_bridge_field", lambda *args, **kwargs: seen.append( ( args, kwargs ) ) or "answer" )
    assert tools.mark_fleet_report_tool( "sid" ) == "answer"
    assert seen == [ ( ( "sid", "fleet_report_tool", True ), { "skip_unchanged": True } ) ]


@pytest.mark.parametrize( "call", [
    lambda: sb.set_bridge_field( "sid", "k", "v" ),
    lambda: tools.mark_fleet_report_tool( "sid" ),
] )
def test_a_bridge_that_is_not_utf8_answers_false_through_the_real_lookup( tmp_path, monkeypatch, call ):
    # The other tests replace find_session_path_by_id, and the decode error is raised inside it.
    ( tmp_path / "cc-bad.json" ).write_bytes( b"\xff\xfe{" )
    monkeypatch.setattr( sb, "SESSION_DIR", tmp_path )
    assert call() is False
