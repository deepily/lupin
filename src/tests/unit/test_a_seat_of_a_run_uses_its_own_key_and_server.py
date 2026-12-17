"""
A seat of a run reads the run's own key and server; every other seat acts as before.

The key is the file start wrote in the seat's home, named by the run's profile. A process with no run profile never looks there.
Venue: :7999 (unit).
"""
import json

import pytest

from lupin_mcp import cosa_voice_mcp, outbound_api_key, run_profile


@pytest.fixture
def seat( tmp_path, monkeypatch ):
    """A profile with a seat object, a home for the run's key, and the environment naming it."""
    settings = tmp_path / "settings.json"
    settings.write_text( "{}" )
    profile = tmp_path / "profile.json"
    run_profile.write_run_profile( str( profile ), "run-1", str( tmp_path ), "m", [], True,
                                   seat={ "settings_file" : str( settings ), "mcp_file" : str( tmp_path / "mcp.json" ), "setting_sources" : [ "project" ], "server_url" : "http://127.0.0.1:8123" } )
    home = tmp_path / "home"
    ( home / "runs" / "run-1" ).mkdir( parents=True )
    monkeypatch.setenv( "HOME", str( home ) )
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( profile ) )
    monkeypatch.delenv( "LUPIN_APP_SERVER_URL", raising=False )
    return home / "runs" / "run-1" / "key"


def test_a_seat_reads_the_key_start_wrote_for_its_run( seat ):
    seat.write_text( "ck_live_run\n" )
    assert outbound_api_key.load_outbound_api_key() == "ck_live_run" and outbound_api_key._last_failure is None


def test_a_seat_whose_key_file_is_missing_or_empty_has_no_key_and_a_reason_and_never_the_vm_key( seat, monkeypatch ):
    monkeypatch.setattr( "cosa.utils.util.get_api_key", lambda name: pytest.fail( "the VM's key file must not be read by a seat of a run" ) )
    assert outbound_api_key.load_outbound_api_key() is None and "cannot be read" in outbound_api_key._last_failure
    seat.write_text( " \n" )
    assert outbound_api_key.load_outbound_api_key() is None and "is empty" in outbound_api_key._last_failure


def test_a_process_with_no_run_profile_loads_its_key_as_it_always_did( monkeypatch, tmp_path ):
    monkeypatch.delenv( run_profile.RUN_PROFILE_ENV, raising=False )
    monkeypatch.setattr( "cosa.utils.util.get_api_key", lambda name: "the-vm-key" )
    assert outbound_api_key.load_outbound_api_key() == "the-vm-key"
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, "" )
    assert outbound_api_key.load_outbound_api_key() == "the-vm-key"
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( tmp_path / "unreadable.json" ) )
    assert outbound_api_key.load_outbound_api_key() == "the-vm-key"
    plain = tmp_path / "plain.json"
    run_profile.write_run_profile( str( plain ), "run-2", str( tmp_path ), "m", [], True )
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( plain ) )
    assert outbound_api_key.load_outbound_api_key() == "the-vm-key"


def test_the_server_address_is_the_environments_then_the_seats_own_run_server_then_the_default( seat, monkeypatch ):
    assert cosa_voice_mcp._get_server_url() == "http://127.0.0.1:8123"
    monkeypatch.setenv( "LUPIN_APP_SERVER_URL", "http://elsewhere:1" )
    assert cosa_voice_mcp._get_server_url() == "http://elsewhere:1"
    monkeypatch.delenv( "LUPIN_APP_SERVER_URL" )
    monkeypatch.delenv( run_profile.RUN_PROFILE_ENV )
    assert cosa_voice_mcp._get_server_url() == "http://localhost:7999"
