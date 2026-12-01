"""
One bridge file that is not UTF-8 must not break the lookups that read every bridge.

Each test goes through the real scan: the bad file sits in SESSION_DIR beside a good bridge.
Every scan meets the bad file first, so one that stops there instead of skipping it finds nothing.
"""

import json
import os
import time
from pathlib import Path

import pytest

from cosa.agents.heartbeat_arbiter.turn_age_watchdog import TurnAgeWatchdog
from cosa.rest.routers import commons
from lupin_cli.claude_code.hooks import session_end
from lupin_cli.claude_code.hooks.lib import listener_processes, stale_buffer_janitor
from lupin_cli.claude_code.hooks.lib import session_bridge as sb
from lupin_mcp import session_spawner


GOOD = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def folder( tmp_path, monkeypatch ):
    ( tmp_path / "cc-bad.json" ).write_bytes( b"\xff\xfe{" )
    ( tmp_path / "cc-good.json" ).write_text( json.dumps(
        { "session_id": GOOD, "tmux_session": "t1", "voice_persona": { "name": "Good" } } ) )
    # Bad first by name, and newer, for the scans that order by modification time.
    os.utime( tmp_path / "cc-good.json", ( time.time() - 60, ) * 2 )
    glob, listdir = Path.glob, os.listdir
    monkeypatch.setattr( Path, "glob", lambda self, pattern: sorted( glob( self, pattern ) ) )
    monkeypatch.setattr( os, "listdir", lambda path: sorted( listdir( path ) ) )
    monkeypatch.setattr( sb, "SESSION_DIR", tmp_path )
    return tmp_path


def test_every_listing_meets_the_bad_file_first( folder ):
    assert [ p.name for p in folder.glob( "cc-*.json" ) ] == [ "cc-bad.json", "cc-good.json" ]
    assert os.listdir( folder ) == [ "cc-bad.json", "cc-good.json" ]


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


# The scans below read the folder themselves and do not go through the bridge loader.

def test_a_reap_still_captures_the_good_seat( folder ):
    assert session_spawner._capture_reap_identity( folder, "t1" )[ "session_id" ] == GOOD
    assert session_spawner._capture_reap_identity( folder, "nobody" ) is None


def test_a_persona_lookup_runs_to_the_end( folder ):
    assert session_spawner._resolve_session_persona_name( folder, "nobody" ) is None
    assert session_spawner._resolve_session_persona_name( folder, GOOD ) == "Good"


def test_a_bridge_that_is_not_an_object_does_not_stop_either_lookup( folder ):
    ( folder / "cc-a-list.json" ).write_text( json.dumps( [ 1, 2 ] ) )
    assert session_spawner._capture_reap_identity( folder, "t1" )[ "session_id" ] == GOOD
    assert session_spawner._resolve_session_persona_name( folder, GOOD ) == "Good"


def test_the_spawner_walk_keeps_a_dead_pids_bridge_and_skips_sidecars( folder ):
    # Linux pids stop at 2**22, so this one names no process.
    dead = folder / "cc-999999999.json"
    dead.write_text( json.dumps( { "session_id": "dead", "tmux_session": "gone" } ) )
    for sidecar in ( "cc-listener-1.json", "cc-buffer-1.json" ):
        ( folder / sidecar ).write_text( json.dumps( { "session_id": "sidecar" } ) )
    found = [ data[ "session_id" ] for _, data in session_spawner._iter_session_bridges( folder ) ]
    assert found == [ "dead", GOOD ]
    assert session_spawner._capture_reap_identity( folder, "gone" )[ "bridge_path" ] == dead


def test_the_persona_index_counts_it_as_unattributable( folder ):
    index, unattributable, corrupt = session_spawner._scan_persona_by_tmux_session( folder )
    assert ( list( index ), unattributable, corrupt ) == ( [ "t1" ], 1, [] )


def test_the_turn_age_watchdog_lists_the_good_session( folder ):
    # The lister uses nothing on self, so no watchdog has to be built.
    assert [ s[ "session_id" ] for s in TurnAgeWatchdog._default_session_lister( None ) ] == [ GOOD ]


def test_the_watchdog_lister_projects_the_four_fields_of_each_live_bridge( folder, monkeypatch ):
    monkeypatch.setattr( sb, "_can_trust_host_pids", lambda: True )
    # Linux pids stop at 2**22, so this one names no process.
    ( folder / "cc-999999999.json" ).write_text( json.dumps( { "session_id": "dead" } ) )
    ( folder / "cc-listener-1.json" ).write_text( json.dumps( { "session_id": "sidecar" } ) )
    ( folder / "cc-good.json" ).write_text( json.dumps(
        { "stable_session_id": GOOD, "tmux_session": "t1", "transcript_path": "/t.jsonl" } ) )
    assert TurnAgeWatchdog._default_session_lister( None ) == [
        { "session_id": GOOD, "persona": None, "tmux_session": "t1", "transcript_path": "/t.jsonl" } ]


@pytest.mark.parametrize( "session_ids", [ None, 5, "abc" ] )
def test_a_bridge_whose_session_ids_is_not_a_list_is_still_listed( folder, session_ids ):
    ( folder / "cc-good.json" ).write_text( json.dumps( { "session_id": GOOD, "session_ids": session_ids } ) )
    assert [ all_ids for _, _, all_ids in sb.iter_live_bridges() ] == [ [ GOOD ] ]


def test_the_watchdog_lister_reports_the_persona_and_prefers_session_id( folder ):
    ( folder / "cc-good.json" ).write_text( json.dumps(
        { "session_id": "sid", "stable_session_id": "stable", "voice_persona": { "name": "sam" },
          "tmux_session": "t1", "transcript_path": "/t.jsonl" } ) )
    assert TurnAgeWatchdog._default_session_lister( None ) == [
        { "session_id": "sid", "persona": "sam", "tmux_session": "t1", "transcript_path": "/t.jsonl" } ]


def test_a_bridges_listed_session_ids_are_kept( folder ):
    ( folder / "cc-good.json" ).write_text( json.dumps( { "session_id": GOOD, "session_ids": [ "old" ] } ) )
    assert [ all_ids for _, _, all_ids in sb.iter_live_bridges() ] == [ [ "old", GOOD ] ]


def test_the_watchdog_lister_answers_nothing_for_a_missing_folder( tmp_path, monkeypatch ):
    monkeypatch.setattr( sb, "SESSION_DIR", tmp_path / "absent" )
    assert TurnAgeWatchdog._default_session_lister( None ) == [ ]


def test_the_buffer_janitor_still_counts_the_good_bridge_as_live( folder ):
    assert stale_buffer_janitor.list_bridge_live_hashes( folder, time.time(), 3600 ) == { GOOD[ :8 ] }


def test_session_end_still_finds_the_good_bridges_listener( folder, monkeypatch ):
    monkeypatch.setattr( listener_processes, "find_live_listener_pids", lambda session_hash: [] )
    ( folder / "cc-good.json" ).write_text( json.dumps( { "session_id": GOOD, "listener_pid": 77 } ) )
    assert session_end._find_all_listener_pids( GOOD, str( folder ) ) == [ 77 ]


def test_the_broadcast_routes_bridge_loader_answers_nothing( folder ):
    assert commons._load_bridge_fields( folder / "cc-bad.json" ) is None
