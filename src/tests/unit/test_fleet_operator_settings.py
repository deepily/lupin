#!/usr/bin/env python3
"""
Tests for the operator file that keeps the VM's fleet settings across a deploy.

On the test VM every deploy reset the cap to 1 and skeleton crew to on. The fleet panel wrote
into `src/conf/lupin-app.ini`, and the deploy's `git reset --hard` puts dev's copy back. The panel
now also writes the value to a JSON file outside the checkout, and the readers take that file first.

Pinned here:

    - the deploy discard itself: a real `git reset --hard` restores the INI, and every reader
      still answers with the operator's value, in this process and in a fresh one
    - a fresh VM, with no file, reads the INI's 1 and true
    - the dev block never writes the file
    - every production reader of the two values follows the file: the spawn gate, the launch
      gate, the Stop hook's settings, the heartbeat mute route, the panel read and session info
    - the module's own contract: path resolution, the gate, the type checks and bad files

Every test writes to tmp_path. The live configuration file and the live flow-ratio folder are never touched.
"""
import json
import os
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

_src_path = os.path.join( os.environ.get( "LUPIN_ROOT", os.getcwd() ), "src" )
if _src_path not in sys.path:
    sys.path.insert( 0, _src_path )

from cosa.rest.auth_middleware import require_admin
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers import arbiter
from lupin_mcp import config_write_lock
from lupin_mcp import fleet_cap_ini_io as io
from lupin_mcp import fleet_operator_settings as fos
from lupin_mcp import fleet_size_cap
from lupin_mcp import skeleton_crew as sc


VM_BLOCK  = "Lupin: Testing-GCS"
DEV_BLOCK = "Lupin: Development"

SHIPPED = """\
[Lupin: Testing-GCS]
inherits                                   = Lupin: Development
cc session fleet size cap                  = 1
cc session skeleton crew enabled           = true
cc session fleet operator settings persist = true

[Lupin: Development]
inherits                                   = Lupin: Baseline

[Lupin: Baseline]
cc session fleet size cap                  = 15
cc session fleet size cap maximum          = 18
cc session skeleton crew enabled           = false
cc session fleet operator settings persist = false
"""


# ── fixtures ────────────────────────────────────────────────────────────────

def _git( repo, *args ):
    subprocess.run( [ "git", "-C", str( repo ), *args ], check=True, capture_output=True, text=True )


@pytest.fixture
def vm( tmp_path, monkeypatch ):
    """
    A checkout holding the shipped INI, committed, and a flow-ratio folder beside it.

    Ensures:
        - the INI is src/conf/lupin-app.ini of a real git repository at one commit
        - every reader and writer resolves to these paths, never the live ones
        - the loaded block is the VM's; a test switches it with the returned setter
    """
    repo = tmp_path / "vm-checkout"
    ini  = repo / "src" / "conf" / "lupin-app.ini"
    ini.parent.mkdir( parents=True )
    ini.write_text( SHIPPED, encoding="utf-8" )
    _git( repo, "init", "-q" )
    _git( repo, "-c", "user.email=t@example.com", "-c", "user.name=t", "add", "." )
    _git( repo, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "shipped" )

    flow = tmp_path / "flow-ratio"
    monkeypatch.setenv( config_write_lock.LOCK_DIR_ENV, str( flow ) )
    monkeypatch.setenv( fos.SETTINGS_FILE_ENV, str( flow / fos.SETTINGS_FILENAME ) )
    monkeypatch.setenv( sc.INI_OVERRIDE_ENV, str( ini ) )
    monkeypatch.setenv( sc.SETTINGS_ENV, str( tmp_path / "no-settings.json" ) )
    monkeypatch.setattr( fleet_size_cap, "config_file_path", lambda: str( ini ) )

    block = { "name": VM_BLOCK }
    monkeypatch.setattr( io, "active_block", lambda environ=None: block[ "name" ] )

    class Vm:
        pass
    v               = Vm()
    v.repo          = repo
    v.ini           = ini
    v.flow          = flow
    v.settings      = flow / fos.SETTINGS_FILENAME
    v.load_block    = lambda name: block.__setitem__( "name", name )
    return v


@pytest.fixture
def announced( monkeypatch ):
    calls = []
    async def fake( on, user_id, notification_queue ):
        calls.append( on )
    monkeypatch.setattr( arbiter, "_announce_flip", fake )
    return calls


class _Cfg:
    """A configuration manager that answers only the ceiling, and records set_config."""
    def __init__( self ):
        self.set = []

    def get( self, key, default=None, return_type="string", silent=False ):
        return 18 if key == fleet_size_cap.FLEET_CEILING_KEY else default

    def set_config( self, key, value ):
        self.set.append( ( key, value ) )


def _client( monkeypatch ):
    cfg = _Cfg()
    import cosa.rest.dependencies.config as config_dep
    monkeypatch.setattr( config_dep, "get_config_manager", lambda: cfg )
    app = FastAPI()
    app.include_router( arbiter.router )
    app.dependency_overrides[ require_api_key_or_jwt ] = lambda: "test-user"
    app.dependency_overrides[ require_admin ]          = lambda: { "email": "rick@example.com" }
    return TestClient( app )


def _ini_value( vm, key ):
    return io.read_value_from_disk( str( vm.ini ), key )


# ── 1. the defect: a value survives the deploy's discard and a restart ─────────

def test_an_operator_value_survives_the_deploy_discard_and_a_fresh_process( vm, announced, monkeypatch ):
    client = _client( monkeypatch )
    assert client.put( "/api/arbiter/fleet-size-cap", json={ "cap": 6 } ).status_code == 200
    assert client.put( "/api/arbiter/skeleton-crew",  json={ "on": False } ).status_code == 200

    # The panel's edit reached the checkout, which is exactly what the deploy throws away.
    assert _ini_value( vm, fleet_size_cap.FLEET_CAP_KEY ) == "6"
    assert _ini_value( vm, sc.SKELETON_CREW_KEY ) == "false"

    # The deploy's discard: the same reset `lupin-vm.sh deploy --discard-vm-changes` runs.
    _git( vm.repo, "reset", "--hard", "HEAD" )
    assert _ini_value( vm, fleet_size_cap.FLEET_CAP_KEY ) == "1"
    assert _ini_value( vm, sc.SKELETON_CREW_KEY ) == "true"

    # This process still answers with the operator's choice.
    assert fleet_size_cap.default_disk_cap_reader() == 6
    assert sc.read_state_from_disk() is False
    body = client.get( "/api/arbiter/fleet-size-cap" ).json()
    assert body[ "cap" ] == 6
    assert body[ "skeleton_crew" ][ "on" ] is False

    # A restarted process (a recreated container) answers the same, with no state carried over.
    env = { **os.environ,
            "PYTHONPATH"                  : _src_path,
            fos.SETTINGS_FILE_ENV         : str( vm.settings ),
            sc.INI_OVERRIDE_ENV           : str( vm.ini ),
            config_write_lock.LOCK_DIR_ENV: str( vm.flow ) }
    out = subprocess.run(
        [ sys.executable, "-c",
          "from lupin_mcp import fleet_size_cap as f, skeleton_crew as s; "
          "print( f.default_disk_cap_reader(), s.read_state_from_disk() )" ],
        env=env, capture_output=True, text=True, check=True )
    assert out.stdout.split() == [ "6", "False" ]


def test_the_container_route_through_the_flow_ratio_folder_survives_the_discard( vm, announced, monkeypatch ):
    # The VM :7999 container sets only LUPIN_FLOW_RATIO_DIR. Drop every override this file's other
    # tests pin, so the path comes from settings_path -> lock_dir -> LUPIN_FLOW_RATIO_DIR alone.
    for name in ( fos.SETTINGS_FILE_ENV, fos.SKELETON_INI_ENV, config_write_lock.LOCK_DIR_ENV ):
        monkeypatch.delenv( name, raising=False )
    container_flow = vm.flow.parent / "var-lupin-flow-ratio"
    monkeypatch.setenv( config_write_lock.FLOW_DIR_ENV, str( container_flow ) )
    monkeypatch.setattr( sc, "ini_path", lambda: str( vm.ini ) )

    client = _client( monkeypatch )
    assert client.put( "/api/arbiter/fleet-size-cap", json={ "cap": 9 } ).status_code == 200
    assert client.put( "/api/arbiter/skeleton-crew",  json={ "on": False } ).status_code == 200
    _git( vm.repo, "reset", "--hard", "HEAD" )

    landed = container_flow / fos.SETTINGS_FILENAME
    assert fos.settings_path() == str( landed )
    assert json.loads( landed.read_text( encoding="utf-8" ) )[ fos.CAP_FIELD ] == 9
    assert not vm.settings.exists()
    assert _ini_value( vm, fleet_size_cap.FLEET_CAP_KEY ) == "1"
    assert fleet_size_cap.default_disk_cap_reader() == 9
    assert sc.read_state_from_disk() is False


def test_a_fresh_vm_with_no_file_reads_the_shipped_one_and_true( vm ):
    assert not vm.settings.exists()
    assert fleet_size_cap.default_disk_cap_reader() == 1
    assert sc.read_state_from_disk() is True


def test_the_dev_block_writes_the_ini_and_never_the_file( vm, announced, monkeypatch ):
    vm.load_block( DEV_BLOCK )
    client = _client( monkeypatch )
    assert client.put( "/api/arbiter/fleet-size-cap", json={ "cap": 7 } ).json()[ "cap" ] == 7
    assert client.put( "/api/arbiter/skeleton-crew",  json={ "on": True } ).json()[ "skeleton_crew" ][ "on" ] is True
    assert not vm.settings.exists()
    assert _ini_value( vm, fleet_size_cap.FLEET_CAP_KEY ) == "7"


def test_the_vm_writers_record_value_setter_and_time( vm, announced, monkeypatch ):
    client = _client( monkeypatch )
    client.put( "/api/arbiter/fleet-size-cap", json={ "cap": 4 } )
    client.put( "/api/arbiter/skeleton-crew",  json={ "on": False } )
    record = json.loads( vm.settings.read_text( encoding="utf-8" ) )
    assert record[ fos.CAP_FIELD ] == 4
    assert record[ fos.SKELETON_FIELD ] is False
    assert record[ f"{fos.CAP_FIELD}_set_by" ] == "rick@example.com"
    assert record[ f"{fos.SKELETON_FIELD}_set_by" ] == "rick@example.com"
    assert record[ f"{fos.CAP_FIELD}_since" ]
    assert announced == [ False ]


def test_a_failed_operator_write_answers_500_and_announces_nothing( vm, announced, monkeypatch ):
    def boom( *a, **k ):
        raise OSError( "disk full" )
    monkeypatch.setattr( fos.atomic_json, "write_json_atomic", boom )
    client = _client( monkeypatch )
    assert client.put( "/api/arbiter/fleet-size-cap", json={ "cap": 4 } ).status_code == 500
    assert client.put( "/api/arbiter/skeleton-crew",  json={ "on": False } ).status_code == 500
    assert announced == []


# ── 2. every production reader follows the file ─────────────────────────────

@pytest.fixture
def operator_says_cap_3_skeleton_off( vm ):
    """The INI says 1 and on (as after a deploy); the operator file says 3 and off."""
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( json.dumps( { fos.CAP_FIELD: 3, fos.SKELETON_FIELD: False } ), encoding="utf-8" )
    return vm


def test_reader_spawn_gate_follows_the_file( operator_says_cap_3_skeleton_off ):
    from lupin_mcp import session_spawner as ss
    sessions = [ ( "/nope", f"s{i}", None ) for i in range( 3 ) ]
    refusal  = ss.default_fleet_gate( 1, census_fn=lambda: sessions )
    # Not the skeleton refusal (the INI says on), and the cap is the file's 3, not the INI's 1.
    assert refusal is not None and "SKELETON CREW" not in refusal
    assert "the cap is 3" in refusal
    assert ss.default_fleet_gate( 1, census_fn=lambda: sessions[ :2 ] ) is None


def test_reader_launch_gate_follows_the_file( operator_says_cap_3_skeleton_off ):
    from lupin_mcp import fleet_cap_admission as fca
    assert fca._live_skeleton_refusal() is None
    assert fca._live_cap() == 3


def test_reader_stop_hook_settings_follow_the_file( operator_says_cap_3_skeleton_off, tmp_path, monkeypatch ):
    from lupin_cli.claude_code.hooks.lib import heartbeat_settings as hs
    home = tmp_path / "home"
    ( home / ".claude" ).mkdir( parents=True )
    ( home / ".claude" / "settings.json" ).write_text( json.dumps( { "heartbeat": { "enabled": True } } ), encoding="utf-8" )
    monkeypatch.setattr( hs.os.path, "expanduser", lambda p: p.replace( "~", str( home ) ) )
    monkeypatch.setattr( hs, "read_poke_mute", lambda: { "muted": False } )
    assert hs.load_heartbeat_settings()[ "poke_output_enabled" ] is True
    vm = operator_says_cap_3_skeleton_off
    vm.settings.write_text( json.dumps( { fos.SKELETON_FIELD: True } ), encoding="utf-8" )
    assert hs.load_heartbeat_settings()[ "poke_output_enabled" ] is False


def test_reader_heartbeat_mute_route_follows_the_file( operator_says_cap_3_skeleton_off, monkeypatch ):
    from cosa.rest.routers import heartbeat
    monkeypatch.setattr( heartbeat, "read_poke_mute", lambda: { "muted": False, "set_by": None, "set_at": None } )
    assert heartbeat.derived_poke_mute_state()[ "source" ] == "none"


def test_reader_panel_payload_follows_the_file( operator_says_cap_3_skeleton_off, monkeypatch ):
    client = _client( monkeypatch )
    body   = client.get( "/api/arbiter/fleet-size-cap" ).json()
    assert body[ "cap" ] == 3
    assert body[ "skeleton_crew" ][ "on" ] is False


def test_reader_session_info_describe_follows_the_file( operator_says_cap_3_skeleton_off ):
    # get_session_info's skeleton_crew field is skeleton_crew.describe(), verbatim.
    assert sc.describe()[ "on" ] is False


def test_reader_an_explicit_path_reads_that_file_alone( operator_says_cap_3_skeleton_off ):
    assert sc.read_state_from_disk( str( operator_says_cap_3_skeleton_off.ini ) ) is True


def test_reader_the_quiet_ask_stays_quiet_on_a_bad_file( vm, capsys ):
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( json.dumps( { fos.SKELETON_FIELD: "yes" } ), encoding="utf-8" )
    assert sc.is_on_quietly() is True               # falls back to the INI's true
    assert capsys.readouterr().err == ""
    vm.settings.write_text( "{ not json", encoding="utf-8" )
    assert sc.is_on_quietly() is True
    assert capsys.readouterr().err == ""


def test_the_cap_from_the_file_is_still_clamped_to_the_ceiling( vm ):
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( json.dumps( { fos.CAP_FIELD: 40 } ), encoding="utf-8" )
    assert fleet_size_cap.resolve_fleet_cap( _Cfg(), disk_fn=fleet_size_cap.default_disk_cap_reader ) == 18


# ── 3. the module's own contract ────────────────────────────────────────────

def test_settings_path_resolution_order( tmp_path, monkeypatch ):
    monkeypatch.delenv( fos.SETTINGS_FILE_ENV, raising=False )
    monkeypatch.delenv( fos.SKELETON_INI_ENV, raising=False )
    monkeypatch.setenv( config_write_lock.LOCK_DIR_ENV, str( tmp_path / "lock" ) )
    assert fos.settings_path() == str( tmp_path / "lock" / fos.SETTINGS_FILENAME )
    monkeypatch.setenv( fos.SKELETON_INI_ENV, str( tmp_path / "copy.ini" ) )
    assert fos.settings_path() == str( tmp_path / "copy.ini" ) + ".operator.json"
    monkeypatch.setenv( fos.SETTINGS_FILE_ENV, str( tmp_path / "explicit.json" ) )
    assert fos.settings_path() == str( tmp_path / "explicit.json" )


@pytest.mark.parametrize( "block, expected", [ ( VM_BLOCK, True ), ( DEV_BLOCK, False ) ] )
def test_persistence_follows_the_loaded_block( vm, block, expected ):
    vm.load_block( block )
    assert fos.persistence_enabled( str( vm.ini ) ) is expected


def test_persistence_is_off_for_a_missing_file_or_key( tmp_path ):
    assert fos.persistence_enabled( str( tmp_path / "absent.ini" ) ) is False
    bare = tmp_path / "bare.ini"
    bare.write_text( "[Lupin: Baseline]\nother = 1\n", encoding="utf-8" )
    assert fos.persistence_enabled( str( bare ) ) is False


@pytest.mark.parametrize( "stored", [ 0, -2, True, "5", 2.5, None ] )
def test_a_bad_cap_in_the_file_reads_as_absent_and_says_so( vm, stored, capsys ):
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( json.dumps( { fos.CAP_FIELD: stored } ), encoding="utf-8" )
    assert fos.read_cap() is None
    assert fos.LOG_TAG in capsys.readouterr().err


def test_a_bad_skeleton_value_reads_as_absent_and_says_so( vm, capsys ):
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( json.dumps( { fos.SKELETON_FIELD: 1 } ), encoding="utf-8" )
    assert fos.read_skeleton() is None
    assert fos.LOG_TAG in capsys.readouterr().err


@pytest.mark.parametrize( "content", [ "{ not json", "[ 1, 2 ]" ] )
def test_an_unparseable_file_reads_as_absent_and_says_so( vm, content, capsys ):
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( content, encoding="utf-8" )
    assert fos.read_cap() is None
    assert fos.read_skeleton() is None
    assert fos.LOG_TAG in capsys.readouterr().err


def test_an_unreadable_file_reads_as_absent( vm, capsys ):
    vm.settings.mkdir( parents=True )                # a directory where the file should be
    assert fos.read_cap() is None
    assert fos.LOG_TAG in capsys.readouterr().err


def test_missing_fields_read_as_absent( vm ):
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( "{}", encoding="utf-8" )
    assert fos.read_cap() is None
    assert fos.read_skeleton() is None


@pytest.mark.parametrize( "field, value", [
    ( fos.CAP_FIELD, 0 ), ( fos.CAP_FIELD, True ), ( fos.CAP_FIELD, "3" ),
    ( fos.SKELETON_FIELD, 1 ), ( "something else", 3 ),
] )
def test_the_writer_refuses_a_bad_field_or_value_before_touching_anything( vm, field, value ):
    with pytest.raises( ValueError ):
        fos.write_value( str( vm.ini ), field, value, "rick" )
    assert not vm.settings.exists()


def test_the_writer_keeps_other_fields_and_replaces_a_broken_file( vm ):
    vm.flow.mkdir( parents=True, exist_ok=True )
    vm.settings.write_text( "{ broken", encoding="utf-8" )
    assert fos.write_value( str( vm.ini ), fos.CAP_FIELD, 5, "rick" ) is True
    assert fos.write_value( str( vm.ini ), fos.SKELETON_FIELD, True, "rick" ) is True
    assert fos.read_cap() == 5
    assert fos.read_skeleton() is True


def test_the_writer_is_off_where_the_block_does_not_ask( vm ):
    vm.load_block( DEV_BLOCK )
    assert fos.write_value( str( vm.ini ), fos.CAP_FIELD, 5, "rick" ) is False
    assert not vm.settings.exists()


def test_the_shipped_ini_turns_persistence_on_only_for_the_vm_block():
    root  = os.environ.get( "LUPIN_ROOT", os.getcwd() )
    lines = open( os.path.join( root, "src", "conf", "lupin-app.ini" ), encoding="utf-8" ).read().split( "\n" )
    found = { d.section: d.line.split( "=", 1 )[ 1 ].strip() for d in io.find_definitions( lines, fos.PERSIST_KEY ) }
    assert found == { "Lupin: Baseline": "false", VM_BLOCK: "true" }
