"""
The follower job's file port: the run order and the files shared with the watcher.

The watcher's side is played by the real writers of cosa.utils.host_run_files, into a scratch folder.
"""

import datetime
import json

import pytest

from cosa.agents.host_run_follower import host_port
from cosa.utils import host_run_files as files

NOW   = datetime.datetime( 2026, 12, 31, 12, 0, tzinfo=datetime.timezone.utc )
ORDER = { "arm": "nothing", "model_id": "some-model", "frozen_sha": "a" * 40, "start_reds": "reds.txt", "pilot": True }
FULL  = { **ORDER, "cap_working_days": None }


@pytest.fixture
def folder( tmp_path ):
    ( tmp_path / "requests" ).mkdir()
    ( tmp_path / "status" ).mkdir()
    return tmp_path


def _port( folder ): return host_port.HostRunFiles( str( folder ), now=lambda: NOW )


def _beat( folder, runs, at=NOW ):
    files.write_heartbeat( str( folder / "status" ), at, runs, [ ], [ ], [ ] )


# ---- the order ----

def test_an_order_is_completed_with_the_two_cap_keys():
    assert host_port.check_order( ORDER ) == FULL
    capped = { key: value for key, value in ORDER.items() if key != "pilot" } | { "cap_working_days": 2 }
    assert host_port.check_order( capped ) == { **capped, "pilot": False }


@pytest.mark.parametrize( "values, words", [
    ( [ ], "a JSON object" ),
    ( { **ORDER, "run_id": "x" }, "unknown keys ['run_id']" ),
    ( { key: value for key, value in ORDER.items() if key != "arm" }, "missing keys ['arm']" ),
    ( { **ORDER, "arm": "some" }, "the arm must be one of" ),
    ( { **ORDER, "pilot": False }, "cap_working_days above zero" ),
] )
def test_a_wrong_order_is_refused_and_says_why( values, words ):
    with pytest.raises( ValueError ) as refusal:
        host_port.check_order( values )
    assert words in str( refusal.value )


def test_an_order_file_is_read_and_checked( tmp_path ):
    path = tmp_path / "order.json"
    path.write_text( json.dumps( ORDER ) )
    assert host_port.read_order_file( str( path ) ) == FULL


@pytest.mark.parametrize( "content, words", [ ( b" " * 5000, "over 4096 bytes" ), ( b"{", "not JSON" ), ( b"\xff\xfe\x00", "not JSON" ) ] )
def test_an_order_file_that_is_too_large_or_not_json_is_refused( tmp_path, content, words ):
    path = tmp_path / "order.json"
    path.write_bytes( content )
    with pytest.raises( ValueError ) as refusal:
        host_port.read_order_file( str( path ) )
    assert words in str( refusal.value )


def test_a_missing_order_file_is_refused( tmp_path ):
    with pytest.raises( ValueError, match="cannot be read" ):
        host_port.read_order_file( str( tmp_path / "none.json" ) )


# ---- the files ----

def test_the_folder_comes_from_the_ini_key_when_none_is_given( monkeypatch ):
    monkeypatch.setattr( host_port, "required_text", lambda key: f"/from/{key}" )
    port = host_port.HostRunFiles()
    assert port.requests_dir == "/from/host run follower folder/requests" and port.status_dir == "/from/host run follower folder/status"
    assert port.now().tzinfo is not None


def test_an_empty_folder_reads_as_no_watcher_and_an_unknown_run( folder ):
    assert _port( folder ).read( "hr-1" ) == { "status": None, "end": None, "alive": None, "refusal": None, "nothing_left": False, "watcher": False }


def test_a_stale_heartbeat_leaves_alive_unknown( folder ):
    _beat( folder, [ "hr-1" ], at=NOW - datetime.timedelta( seconds=120 ) )
    view = _port( folder ).read( "hr-1" )
    assert ( view[ "alive" ], view[ "watcher" ] ) == ( None, False )


@pytest.mark.parametrize( "runs, alive", [ ( [ "hr-1" ], True ), ( [ "hr-2" ], False ) ] )
def test_a_fresh_heartbeat_says_whether_the_run_is_active( folder, runs, alive ):
    _beat( folder, runs )
    view = _port( folder ).read( "hr-1" )
    assert ( view[ "alive" ], view[ "watcher" ] ) == ( alive, True )


def test_the_status_and_end_records_are_read_as_written( folder ):
    ( folder / "status" / "hr-1.json" ).write_text( '{ "phase": "working" }' )
    ( folder / "status" / "hr-1.end.json" ).write_text( '{ "cleanup": "done" }' )
    view = _port( folder ).read( "hr-1" )
    assert ( view[ "status" ], view[ "end" ] ) == ( { "phase": "working" }, { "cleanup": "done" } )


@pytest.mark.parametrize( "outcome, reason, refusal", [
    ( files.REFUSED, "a run holds the VM", "a run holds the VM" ),
    ( files.REFUSED, None, "no reason given" ),
    ( files.ACCEPTED, None, None ),
] )
def test_only_a_refused_start_answer_is_a_refusal( folder, outcome, reason, refusal ):
    files.write_answer( str( folder / "status" ), "hr-1", files.START, outcome, NOW, reason=reason )
    assert _port( folder ).read( "hr-1" )[ "refusal" ] == refusal


def test_a_start_and_a_stop_are_written_where_the_watcher_reads_them( folder ):
    port = _port( folder )
    port.request_start( "hr-1", FULL )
    port.request_stop( "hr-1" )
    start = files.read_request( str( folder / "requests" / "hr-1.start.request.json" ) )
    stop  = files.read_request( str( folder / "requests" / "hr-1.stop.request.json" ) )
    assert ( start[ "arm" ], start[ "frozen_sha" ], start[ "requested_at" ] ) == ( "nothing", "a" * 40, NOW.isoformat() )
    assert stop[ "verb" ] == "stop"


@pytest.mark.parametrize( "outcome, reason, nothing_left", [
    ( files.ACCEPTED, "nothing_left", True ),
    ( files.ACCEPTED, "cleaning", False ),
    ( files.REFUSED, "nothing_left", False ),
] )
def test_only_an_accepted_stop_saying_nothing_left_is_nothing_left( folder, outcome, reason, nothing_left ):
    files.write_answer( str( folder / "status" ), "hr-1", files.STOP, outcome, NOW, reason=reason )
    assert _port( folder ).read( "hr-1" )[ "nothing_left" ] is nothing_left
