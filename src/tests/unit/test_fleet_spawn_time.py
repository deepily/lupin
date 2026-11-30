"""Spawn time in the fleet state: the manifest join, the row and the default reader."""

import datetime
import json

import pytest

from cosa.agents.heartbeat_arbiter import arbiter_job
from cosa.agents.heartbeat_arbiter.fleet_render import build_snapshot
from cosa.agents.heartbeat_arbiter.manager_resolver import find_spawned_ts


NOW = datetime.datetime( 2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc )


def _manifest( folder, manager, *records ):
    ( folder / f"spawned-{manager}.json" ).write_text( json.dumps( list( records ) ) )


def test_the_one_matching_record_gives_its_time( tmp_path ):
    _manifest( tmp_path, "m1", { "session_name": "cc-a", "spawned_ts": 100.5 }, { "session_name": "cc-b", "spawned_ts": 7 } )
    assert find_spawned_ts( "cc-a", session_dir=tmp_path ) == 100.5


def test_the_bridges_manager_picks_its_own_record_among_reused_names( tmp_path ):
    _manifest( tmp_path, "old", { "session_name": "cc-a", "spawned_ts": 900 } )
    _manifest( tmp_path, "mine", { "session_name": "cc-a", "spawned_ts": 100 }, { "session_name": "cc-a", "spawned_ts": 300 },
               { "session_name": "cc-a" }, { "session_name": "cc-b", "spawned_ts": 999 } )
    assert find_spawned_ts( "cc-a", "mine", tmp_path ) == 300


def test_a_manager_without_the_name_gives_unknown_never_another_managers_record( tmp_path ):
    _manifest( tmp_path, "old", { "session_name": "cc-a", "spawned_ts": 900 } )
    assert find_spawned_ts( "cc-a", "mine", tmp_path ) is None


def test_two_manifests_holding_one_name_give_unknown( tmp_path ):
    _manifest( tmp_path, "m1", { "session_name": "cc-a", "spawned_ts": 100 } )
    _manifest( tmp_path, "m2", { "session_name": "cc-a", "spawned_ts": 200 } )
    assert find_spawned_ts( "cc-a", session_dir=tmp_path ) is None


@pytest.mark.parametrize( "name, records", [
    ( "cc-a", [ ] ),
    ( "cc-a", [ { "session_name": "cc-a" } ] ),
    ( "cc-a", [ { "session_name": "cc-a", "spawned_ts": "yesterday" } ] ),
    ( "cc-a", [ "not a record" ] ),
    ( "",     [ { "session_name": "", "spawned_ts": 1 } ] ),
    ( None,   [ { "spawned_ts": 1 } ] ),
] )
def test_no_usable_record_gives_unknown( tmp_path, name, records ):
    _manifest( tmp_path, "m1", *records )
    assert find_spawned_ts( name, session_dir=tmp_path ) is None


def test_an_unreadable_manifest_folder_gives_unknown():
    class Broken:
        def glob( self, pattern ):
            raise OSError( "no" )

    assert find_spawned_ts( "cc-a", session_dir=Broken() ) is None


def _rows( **kwargs ):
    view = { sid: { "session_id": sid, "persona": "p", "state": "working" } for sid in ( "child", "root" ) }
    return { r[ "session_id" ]: r for r in build_snapshot( view, { }, NOW, include_offline=True, **kwargs )[ "sessions" ] }


def test_a_spawned_row_carries_iso_utc_and_a_root_row_none():
    rows = _rows( spawned_at_fn=lambda sid: 0 if sid == "child" else None )
    assert rows[ "child" ][ "spawned_at" ] == "1970-01-01T00:00:00+00:00"
    assert rows[ "root" ][ "spawned_at" ] is None


def test_no_seam_or_a_raising_seam_gives_none_and_keeps_the_row():
    assert { r[ "spawned_at" ] for r in _rows().values() } == { None }
    assert { r[ "spawned_at" ] for r in _rows( spawned_at_fn=lambda sid: 1 / 0 ).values() } == { None }


@pytest.mark.parametrize( "bridge, expected", [
    ( { "tmux_session": "cc-a", "spawned_by": "m1" }, ( "cc-a", "m1" ) ),
    ( { "tmux_session": "cc-a" }, ( "cc-a", None ) ),
    ( None, None ),
] )
def test_the_default_reader_hands_the_bridges_two_fields_to_the_join( monkeypatch, bridge, expected ):
    monkeypatch.setattr( arbiter_job, "_find_session_by_id", lambda sid: bridge )
    monkeypatch.setattr( arbiter_job, "_find_spawned_ts", lambda tmux, manager: ( tmux, manager ) )
    assert arbiter_job._default_spawned_at_fn( "sid" ) == expected


def test_the_default_reader_never_raises( monkeypatch ):
    def broken( sid ):
        raise OSError( "bridge gone" )

    monkeypatch.setattr( arbiter_job, "_find_session_by_id", broken )
    assert arbiter_job._default_spawned_at_fn( "sid" ) is None
