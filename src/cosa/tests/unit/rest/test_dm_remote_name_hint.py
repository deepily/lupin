"""
A bare name not found here may be suggested as `<name>@test-vm`, never sent there.

The roster file is written to a temporary folder in the shape the relay will write.
"""

import json

import pytest
import yaml

import cosa.utils.util as cu
from cosa.rest import dm_address
from cosa.rest.routers.dm import make_dm_recipient_resolver


SETTINGS = { "own_label": "dev", "remote_labels": { "test-vm" }, "relay_tag": "dmrelay0" }
ROSTERS  = { "test-vm": [ "Maria" ], "elsewhere": [ "rio" ] }
ACTION   = "Call commons_who()."


def _miss( error="recipient_not_found", status=422 ):
    """
    A failed local lookup, as `_resolve_dm_recipient` answers it.

    Ensures:
        - returns a fresh dict each call
    """
    return { "http_status": status, "detail": { "error": error, "suggested_next_action": ACTION } }


def _resolve( monkeypatch, recipient, local, settings=None ):
    """
    Resolve a bare name through the route's resolver with a fake local lookup.

    Ensures:
        - returns the resolver's answer; the roster is this module's fixed one
    """
    monkeypatch.setattr( dm_address, "read_remote_rosters", lambda: ROSTERS )
    resolve = make_dm_recipient_resolver( resolve_fn=lambda *a: local, settings=settings or SETTINGS )
    return resolve( None, recipient, "user-1" )


def test_a_name_known_on_the_vm_is_suggested( monkeypatch ):
    answer = _resolve( monkeypatch, "maria", _miss() )
    assert answer[ "http_status" ] == 422
    assert answer[ "detail" ][ "suggested_next_action" ] == f"Did you mean Maria@test-vm? {ACTION}"


@pytest.mark.parametrize( "recipient, local", [
    ( "nobody", _miss() ),
    ( "rio",    _miss() ),
    ( "maria",  _miss( error="ambiguous_recipient" ) ),
    ( "maria",  { "http_status": 200, "session_id": "s", "persona_name": "maria" } ),
] )
def test_otherwise_the_local_answer_is_untouched( monkeypatch, recipient, local ):
    before = json.dumps( local )
    assert json.dumps( _resolve( monkeypatch, recipient, local ) ) == before


def test_no_hint_while_no_remote_host_is_configured( monkeypatch ):
    answer = _resolve( monkeypatch, "maria", _miss(), settings={ **SETTINGS, "remote_labels": set() } )
    assert answer == _miss()


def test_the_roster_file_is_read_in_the_relays_shape( tmp_path ):
    path = tmp_path / "state.json"
    path.write_text( json.dumps( { "cursor": 3, "rosters": { "test-vm": [ "maria" ] } } ) )
    assert dm_address.read_remote_rosters( str( path ) ) == { "test-vm": [ "maria" ] }


@pytest.mark.parametrize( "content", [ None, "{", "[]", "{}", '{"rosters": []}', '{"rosters": {"test-vm": 3}}' ] )
def test_a_missing_or_wrong_file_gives_no_roster( tmp_path, content ):
    path = tmp_path / "state.json"
    if content is not None: path.write_text( content )
    assert dm_address.read_remote_rosters( str( path ) ) == {}


def test_the_default_path_is_under_the_fleet_data_root( monkeypatch, tmp_path ):
    from lupin_cli.claude_code.hooks.lib import heartbeat_hold
    ( tmp_path / "vm-dm-relay" ).mkdir()
    ( tmp_path / "vm-dm-relay" / "state.json" ).write_text( '{"rosters": {"test-vm": ["maria"]}}' )
    monkeypatch.setattr( heartbeat_hold, "fleet_data_root", lambda root=None: tmp_path )
    assert dm_address.read_remote_rosters() == { "test-vm": [ "maria" ] }


@pytest.mark.parametrize( "service", [ "lupin-rest-dev", "lupin-rest-test" ] )
def test_each_dev_host_server_mounts_the_relay_state_read_only( service ):
    folder = "/mnt/DATA01/include/www.deepily.ai/projects-data/lupin/vm-dm-relay"
    with open( cu.get_project_root() + "/docker-compose.yml", encoding="utf-8" ) as handle: doc = yaml.safe_load( handle )
    assert f"{folder}:{folder}:ro" in doc[ "services" ][ service ][ "volumes" ]
