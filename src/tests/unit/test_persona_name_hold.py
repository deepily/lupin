"""
A re-spun seat's persona name is held for its successor.

A reap frees the name at once. Before the successor boots, any other spawn can draw it, and
messages sent to the name then reach the wrong seat. Dismissing a seat named in the re-spin
list writes a hold that lives 900 seconds. Random, wildcard and overflow draws skip a held
name. A request by name gets it and clears the hold.

Every test writes under tmp_path. The live sessions folder is never touched.
"""
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cosa.rest import voice_persona_helpers as vph
from lupin_cli.claude_code.hooks.lib import persona_name_hold as hold
from lupin_cli.claude_code.hooks.lib import session_bridge
from lupin_mcp import session_spawner as ss

MANAGER = "mgr-abc12345"


def _persona( name ):
    return { "name": name, "voice_id": f"v_{name}", "icon": "x", "color": "#000000", "profile": "p" }


@pytest.fixture
def folder( tmp_path, monkeypatch ):
    monkeypatch.setattr( session_bridge, "SESSION_DIR", tmp_path )
    monkeypatch.setenv( "LUPIN_RESPIN_CREDIT_DIR", str( tmp_path / "credits" ) )
    return tmp_path


def _pool( monkeypatch, names, overflow=None ):
    monkeypatch.setattr( vph, "load_persona_pool_from_config", lambda mgr: [ _persona( n ) for n in names ] )
    extra = None if overflow is None else dict( _persona( overflow ), overflow=True )
    monkeypatch.setattr( vph, "load_overflow_persona_from_config", lambda mgr: extra )


class _Config:
    def get( self, key, default=None, **kwargs ):
        return default


def _plant_hold( folder, name, age=0.0, **overrides ):
    record = { "persona": name, "manager_session_id": MANAGER, "held_ts": time.time() - age }
    record.update( overrides )
    path = folder / f"name-hold-{name.replace( ' ', '-' )}.json"
    path.write_text( json.dumps( record ), encoding="utf-8" )
    return path


def _bridge( folder, session_name, persona, pid=99999 ):
    ( folder / f"cc-{pid}.json" ).write_text( json.dumps( {
        "tmux_session"      : session_name,
        "stable_session_id" : f"{persona}-aaaa-bbbb",
        "session_id"        : f"{persona}-aaaa-bbbb",
        "voice_persona"     : { "name": persona, "icon": "x", "color": "#000000" },
    } ), encoding="utf-8" )


def _draws( count=40 ):
    return { vph.allocate_persona_for_session( _Config(), f"sid-{i}" )[ "name" ] for i in range( count ) }


def _reap( folder, respin, returncode=0 ):
    ss._write_manifest( ss._manifest_path( MANAGER, folder ), [ { "session_name": "cc-author-x-1", "session_id": "sid-1" } ] )
    _bridge( folder, "cc-author-x-1", "tiffany" )
    return ss.dismiss_sessions(
        MANAGER, session_names=[ "cc-author-x-1" ], session_dir=folder, respin_personas=respin,
        runner=lambda argv, env=None: SimpleNamespace( returncode=returncode ),
        emit_reap_fn=lambda i, reason="": None, emit_reaped_fn=lambda i: None, clear_hold_fn=lambda i: True )


# ── the draws ────────────────────────────────────────────────────────────────

def test_a_random_draw_skips_a_held_name( folder, monkeypatch ):
    _pool( monkeypatch, [ "tiffany", "cheech" ] )
    _plant_hold( folder, "tiffany" )
    assert _draws() == { "cheech" }


def test_a_draw_skips_a_held_name_the_pool_spells_with_a_capital( folder, monkeypatch ):
    _pool( monkeypatch, [ "Tiberius", "maya" ] )
    _plant_hold( folder, "tiberius" )
    assert _draws() == { "maya" }


def test_a_wildcard_chain_skips_a_held_name( folder, monkeypatch ):
    _pool( monkeypatch, [ "tiffany", "cheech" ] )
    _plant_hold( folder, "tiffany" )
    got = { vph.allocate_persona_chain_for_session( _Config(), f"s-{i}", "*" )[ "persona" ][ "name" ] for i in range( 40 ) }
    assert got == { "cheech" }


@pytest.mark.parametrize( "held, expected", [ ( "arnold", "extra 1" ), ( "extra 1", "extra 2" ) ] )
def test_an_overflow_draw_skips_a_held_overflow_name( folder, monkeypatch, held, expected ):
    _pool( monkeypatch, [ "tiffany" ], overflow="arnold" )
    _plant_hold( folder, "tiffany" )
    if held == "extra 1": _plant_hold( folder, "arnold" )
    _plant_hold( folder, held )
    assert _draws( 1 ) == { expected }


@pytest.mark.parametrize( "age, overrides", [
    ( 901, {} ),
    ( -60, {} ),
    ( 0, { "held_ts": "soon" } ),
    ( 0, { "held_ts": True } ),
    ( 0, { "held_ts": float( "nan" ) } ),
    ( 0, { "persona": 7 } ),
    ( 0, { "held_ts": 10 ** 400 } ),
] )
def test_an_expired_or_untrustworthy_hold_is_ignored( folder, monkeypatch, age, overrides ):
    _pool( monkeypatch, [ "tiffany", "cheech" ] )
    _plant_hold( folder, "tiffany", age=age, **overrides )
    assert _draws() == { "tiffany", "cheech" }


@pytest.mark.parametrize( "content", [ "{not json", "[1]" ] )
def test_a_garbled_hold_file_is_ignored( folder, monkeypatch, content ):
    _pool( monkeypatch, [ "tiffany", "cheech" ] )
    ( folder / "name-hold-tiffany.json" ).write_text( content, encoding="utf-8" )
    assert _draws() == { "tiffany", "cheech" }


# ── the successor ────────────────────────────────────────────────────────────

def test_a_request_by_name_gets_the_held_name_and_clears_the_hold( folder, monkeypatch ):
    _pool( monkeypatch, [ "tiffany", "cheech" ] )
    path = _plant_hold( folder, "tiffany" )
    result = vph.allocate_requested_persona_for_session( _Config(), "successor", "Tiffany" )
    assert result[ "status" ] == "ok" and result[ "persona" ][ "name" ] == "tiffany"
    assert not path.exists()


def test_a_refused_request_leaves_the_hold( folder, monkeypatch ):
    _pool( monkeypatch, [ "tiffany" ] )
    path = _plant_hold( folder, "tiffany" )
    _bridge( folder, "cc-other", "tiffany", pid=os.getpid() )
    assert vph.allocate_requested_persona_for_session( _Config(), "successor", "tiffany" )[ "status" ] == "occupied"
    assert path.exists()


# ── the reap ─────────────────────────────────────────────────────────────────

def test_a_killed_re_spin_seat_leaves_a_hold_on_its_name( folder ):
    result = _reap( folder, [ "Tiffany" ] )
    record = json.loads( ( folder / "name-hold-tiffany.json" ).read_text( encoding="utf-8" ) )
    assert record[ "persona" ] == "tiffany" and record[ "manager_session_id" ] == MANAGER
    assert result[ "respin_names_held" ] == [ "tiffany" ]


@pytest.mark.parametrize( "respin, returncode", [ ( None, 0 ), ( [ "Nobody" ], 0 ), ( [ "Tiffany" ], 1 ) ] )
def test_any_other_reap_writes_no_hold( folder, respin, returncode ):
    result = _reap( folder, respin, returncode=returncode )
    assert result[ "respin_names_held" ] == []
    assert list( folder.glob( "name-hold-*" ) ) == []


def test_a_hold_that_cannot_be_written_never_breaks_the_reap( folder, monkeypatch ):
    ( folder / "name-hold-tiffany.json" ).mkdir()
    result = _reap( folder, [ "Tiffany" ] )
    assert result[ "bridges_deleted" ] == 1
    assert result[ "respin_names_held" ] == []


# ── the hold file itself ─────────────────────────────────────────────────────

def test_a_hold_lives_900_seconds_to_the_second( folder ):
    assert hold.HOLD_TTL_SECONDS == 900
    assert hold.write_name_holds( folder, [ "mr-radio", "!!" ], MANAGER, now=1000.0 ) == [ "mr-radio" ]
    assert hold.held_name_keys( folder, now=1900.0 ) == { "mr radio" }
    assert hold.held_name_keys( folder, now=1901.0 ) == set()


def test_releasing_a_name_nobody_holds_says_so( folder ):
    assert hold.release_name_hold( folder, "tiffany" ) is False


def test_reap_then_stranger_boot_then_successor_boot( folder, monkeypatch ):
    _pool( monkeypatch, [ "tiffany", "cheech" ] )
    _reap( folder, [ "Tiffany" ] )
    assert _draws() == { "cheech" }
    successor = vph.allocate_persona_chain_for_session( _Config(), "successor", "tiffany" )
    assert successor[ "persona" ][ "name" ] == "tiffany"
    assert list( folder.glob( "name-hold-*" ) ) == []
