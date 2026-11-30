"""
One bridge file that is not UTF-8 must not break the lookups that read every bridge.

Each test goes through the real scan: the bad file sits in SESSION_DIR beside a good bridge.
"""

import json

import pytest

from lupin_cli.claude_code.hooks.lib import session_bridge as sb


GOOD = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def folder( tmp_path, monkeypatch ):
    ( tmp_path / "cc-bad.json" ).write_bytes( b"\xff\xfe{" )
    ( tmp_path / "cc-good.json" ).write_text( json.dumps( { "session_id": GOOD, "tmux_session": "t1" } ) )
    monkeypatch.setattr( sb, "SESSION_DIR", tmp_path )
    return tmp_path


def test_the_loader_answers_a_parse_error_every_caller_already_handles( folder ):
    with pytest.raises( json.JSONDecodeError ):
        sb._load_bridge_object( folder / "cc-bad.json" )


def test_the_lookup_by_id_skips_it_and_still_finds_the_good_bridge( folder ):
    assert sb.find_session_path_by_id( "nobody" ) is None
    assert sb.find_session_path_by_id( GOOD ) == folder / "cc-good.json"
    assert sb.find_session_by_id( GOOD )[ "session_id" ] == GOOD


def test_the_index_holds_the_good_bridge_only( folder ):
    assert [ entry[ 0 ].name for entry in sb.build_live_bridge_index() ] == [ "cc-good.json" ]


@pytest.mark.parametrize( "scan", [
    lambda: sb.find_session_by_tmux( "nobody" ),
    lambda: sb.find_active_sessions( require_persona=False ),
    lambda: sb.find_active_speakerphone_sessions(),
    lambda: sb.find_dead_sessions( [ "nobody" ] ),
    lambda: sb.prune_dead_persona_bridges(),
] )
def test_each_other_scan_of_the_folder_runs_to_the_end( folder, scan ):
    scan()


def test_a_field_read_of_the_bad_file_itself_answers_nothing( folder, monkeypatch ):
    monkeypatch.setattr( sb, "find_session_path_by_id", lambda sid: folder / "cc-bad.json" )
    assert sb.get_voice_persona( GOOD ) is None
    assert sb.set_speakerphone( GOOD, True ) is False
