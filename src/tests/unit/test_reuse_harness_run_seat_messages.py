"""The message tools and the commons in a seat of a run."""
import json

import pytest

from lupin_mcp import cosa_voice_mcp as voice
from lupin_mcp import run_profile
from lupin_mcp.commons_store import CommonsStore
from lupin_mcp.reuse_harness import arms, session


def seat_of_a_run( tmp_path, monkeypatch ):
    """
    Put this process in a seat of run r1, with its own home and a checkout it must not write.

    Ensures:
        - returns ( home, checkout ), with a run profile file that has a seat object named in the environment
    """
    home, checkout, tree = tmp_path / "home", tmp_path / "checkout", tmp_path / "tree"
    for folder in ( home / "runs" / "r1", checkout, tree ): folder.mkdir( parents=True )
    path = tmp_path / "profile.json"
    path.write_text( json.dumps( { "run_id" : "r1", "run_tree" : str( tree ), "model" : "a-model", "deny_rules" : [], "may_spawn" : True,
                                   "seat" : { "settings_file" : "/s.json", "mcp_file" : "/m.json", "setting_sources" : [ "project" ],
                                              "server_url" : "http://127.0.0.1:18000" } } ), encoding="utf-8" )
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( path ) )
    monkeypatch.setenv( "HOME", str( home ) )
    monkeypatch.setenv( "LUPIN_ROOT", str( checkout ) )
    assert run_profile.seat_of_environment() is not None
    return home, checkout


def test_a_seat_writes_its_commons_in_the_runs_folder_and_not_in_the_checkout( tmp_path, monkeypatch ):
    home, checkout = seat_of_a_run( tmp_path, monkeypatch )
    root = voice._commons_storage_root()
    assert root == str( home / "runs" / "r1" )
    CommonsStore( root )
    assert ( home / "runs" / "r1" / "io" / "commons" ).is_dir()
    assert not ( checkout / "io" ).exists()


def test_outside_a_run_the_commons_stays_under_the_checkout( tmp_path, monkeypatch ):
    monkeypatch.delenv( run_profile.RUN_PROFILE_ENV, raising=False )
    monkeypatch.setenv( "LUPIN_ROOT", str( tmp_path ) )
    monkeypatch.setitem( voice._COMMONS_CONFIG, "commons_storage_path", "/io/commons" )
    assert voice._commons_storage_root() == str( tmp_path )


CALLS = {
    "dm_send"    : lambda: voice._dm_send_fn( recipient="someone", body="a line" ),
    "dm_respond" : lambda: voice.dm_respond.fn( recipient="someone", body="a line", reply_to="m", thread_id="t" ),
    "dm_get"     : lambda: voice.dm_get.fn( message_id="m" ),
    "dm_list"    : lambda: voice.dm_list.fn(),
    "dm_status"  : lambda: voice.dm_status.fn( message_id="m" ),
}


@pytest.mark.parametrize( "verb", sorted( CALLS ) )
def test_a_message_tool_in_a_seat_sends_nothing_and_names_the_way_that_works( verb, tmp_path, monkeypatch ):
    seat_of_a_run( tmp_path, monkeypatch )
    monkeypatch.setattr( voice, "_refuse_borrowed_identity", lambda name: None )
    for method in ( "post", "get" ):
        monkeypatch.setattr( voice.requests, method, lambda *a, **k: pytest.fail( "a request was sent" ) )
    monkeypatch.setattr( voice, "read_relay_entry", lambda message_id: None )
    answer = CALLS[ verb ]()
    assert answer[ "status" ] == "error" and answer[ "reason" ] == "no_dm_in_a_run"
    assert "SendMessage" in answer[ "detail" ] and "ListAgents" in answer[ "detail" ]


@pytest.mark.parametrize( "verb", [ "dm_get", "dm_list", "dm_respond", "dm_send" ] )
def test_outside_a_run_a_message_tool_goes_on_to_the_server( verb, monkeypatch ):
    monkeypatch.delenv( run_profile.RUN_PROFILE_ENV, raising=False )
    monkeypatch.setattr( voice, "_refuse_borrowed_identity", lambda name: None )
    for impl in ( "_dm_get_impl", "_dm_list_impl", "_dm_respond_impl", "_dm_send_impl" ):
        monkeypatch.setattr( voice, impl, lambda **given: { "status" : "reached" } )
    assert CALLS[ verb ]() == { "status" : "reached" }


def test_only_the_briefs_with_a_manager_say_how_to_send_a_message():
    for arm, brief in session.BRIEFS.items():
        assert ( "SendMessage" in brief ) == ( arm != arms.ARM_NOTHING ), arm
