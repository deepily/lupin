"""
The request, answer, heartbeat and status files between a queue job and the host watcher.

Venue: :7999 (unit).
"""
import datetime
import json
import os

import pytest

from cosa.utils import host_run_files as files

NOW = datetime.datetime( 2026, 12, 30, 23, 0, tzinfo=datetime.timezone.utc )
SHA = "a" * 40


def start( **changes ):
    given = dict( run_id="pair1-a", arm="nothing", model_id="model-x.1[1m]", frozen_sha=SHA, start_reds=f"start-reds-{SHA}.json", now=NOW, pilot=True )
    given.update( changes )
    return files.build_start_request( **given )


def later( seconds ):
    return NOW + datetime.timedelta( seconds=seconds )


def test_a_start_request_reads_back_as_written( tmp_path ):
    path = files.write_request( str( tmp_path ), start() )
    assert path == str( tmp_path / "pair1-a.start.request.json" )
    assert files.read_request( path ) == start()


def test_a_capped_start_and_a_stop_read_back( tmp_path ):
    for request in ( start( pilot=False, cap_working_days=2.5 ), files.build_stop_request( "pair1-a", NOW ) ):
        assert files.read_request( files.write_request( str( tmp_path ), request ) ) == request


@pytest.mark.parametrize( "changes, words", [
    ( { "run_id" : "Pair1" }, "run id" ), ( { "run_id" : "a.b" }, "run id" ), ( { "run_id" : 4 }, "run id" ), ( { "run_id" : "a" * 41 }, "run id" ),
    ( { "arm" : "planning" }, "arm" ), ( { "model_id" : "m m" }, "model_id" ), ( { "frozen_sha" : "abc" }, "frozen_sha" ),
    ( { "start_reds" : "../x.json" }, "start_reds" ), ( { "start_reds" : None }, "start_reds" ), ( { "pilot" : 1 }, "pilot" ),
    ( { "cap_working_days" : 1.0 }, "no cap" ), ( { "pilot" : False }, "above zero" ), ( { "pilot" : False, "cap_working_days" : 0 }, "above zero" ),
    ( { "pilot" : False, "cap_working_days" : True }, "above zero" ), ( { "pilot" : False, "cap_working_days" : float( "nan" ) }, "above zero" ),
    ( { "pilot" : False, "cap_working_days" : "2" }, "above zero" ), ( { "pilot" : False, "cap_working_days" : 10 ** 400 }, "at most 1000" ),
    ( { "pilot" : False, "cap_working_days" : float( "inf" ) }, "at most 1000" ), ( { "pilot" : False, "cap_working_days" : 1001 }, "at most 1000" ) ] )
def test_a_start_request_with_a_wrong_value_is_refused( changes, words ):
    with pytest.raises( files.HostRunFileError, match=words ):
        start( **changes )


@pytest.mark.parametrize( "change, words", [
    ( lambda d : [ d ], "JSON object" ), ( lambda d : { **d, "verb" : "kill" }, "verb" ), ( lambda d : { **d, "extra" : 1 }, "extra" ),
    ( lambda d : { k : v for k, v in d.items() if k != "arm" }, "arm" ), ( lambda d : { **d, "schema" : 2 }, "schema" ),
    ( lambda d : { **d, "requested_at" : "soon" }, "not a time" ), ( lambda d : { **d, "requested_at" : 5 }, "not a time" ),
    ( lambda d : { **d, "requested_at" : "2026-12-30T23:00:00" }, "no offset" ) ] )
def test_a_request_of_the_wrong_form_is_refused( change, words ):
    with pytest.raises( files.HostRunFileError, match=words ):
        files.check_request( change( start() ) )


def test_a_wrong_request_is_never_written( tmp_path ):
    with pytest.raises( files.HostRunFileError ):
        files.write_request( str( tmp_path ), { **start(), "arm" : "x" } )
    assert os.listdir( tmp_path ) == []


def test_a_request_file_that_is_a_link_is_refused( tmp_path ):
    real = files.write_request( str( tmp_path ), start() )
    ( tmp_path / "in" ).mkdir()
    link = tmp_path / "in" / "pair1-a.start.request.json"
    link.symlink_to( real )
    with pytest.raises( files.HostRunFileError, match="cannot be opened" ):
        files.read_request( str( link ) )


def test_a_pipe_is_refused_without_waiting( tmp_path ):
    path = str( tmp_path / "pair1-a.start.request.json" )
    os.mkfifo( path )
    with pytest.raises( files.HostRunFileError, match="regular file" ):
        files.read_request( path )


@pytest.mark.parametrize( "content, words", [
    ( b"x" * 4097, "over 4096" ), ( b"{", "not JSON" ), ( b"\xff", "not JSON" ), ( b"[" * 3000, "not JSON" ), ( b"{}", "verb" ) ] )
def test_a_request_file_that_cannot_be_trusted_is_refused( tmp_path, content, words ):
    path = tmp_path / "pair1-a.start.request.json"
    path.write_bytes( content )
    with pytest.raises( files.HostRunFileError, match=words ):
        files.read_request( str( path ) )


def test_a_huge_number_in_a_request_file_is_a_refusal_not_a_crash( tmp_path ):
    path = tmp_path / "pair1-a.start.request.json"
    path.write_text( json.dumps( { **start(), "pilot" : False, "cap_working_days" : 10 ** 400 } ) )
    with pytest.raises( files.HostRunFileError, match="at most 1000" ):
        files.read_request( str( path ) )


def test_a_request_under_another_name_is_refused( tmp_path ):
    path = tmp_path / "pair2-a.start.request.json"
    path.write_text( json.dumps( start() ) )
    with pytest.raises( files.HostRunFileError, match="must be named pair1-a.start" ):
        files.read_request( str( path ) )


def test_a_missing_request_file_is_not_a_refusal( tmp_path ):
    with pytest.raises( FileNotFoundError ):
        files.read_request( str( tmp_path / "pair1-a.stop.request.json" ) )


def test_only_a_start_request_expires():
    stop = files.build_stop_request( "pair1-a", NOW )
    assert not files.is_expired( start(), later( 300 ) ) and files.is_expired( start(), later( 301 ) )
    assert files.is_expired( start(), later( -301 ) )
    assert not files.is_expired( stop, later( 10 ** 6 ) )


def test_an_answer_reads_back_and_is_none_before_it_is_written( tmp_path ):
    assert files.read_answer( str( tmp_path ), "pair1-a", files.START ) is None
    files.write_answer( str( tmp_path ), "pair1-a", files.START, files.REFUSED, later( 1 ), requested_at=NOW.isoformat(), reason="a run is active" )
    assert files.read_answer( str( tmp_path ), "pair1-a", files.START ) == {
        "schema" : 1, "run_id" : "pair1-a", "verb" : "start", "outcome" : "refused", "reason" : "a run is active",
        "requested_at" : NOW.isoformat(), "answered_at" : later( 1 ).isoformat() }
    assert files.read_answer( str( tmp_path ), "pair1-a", files.STOP ) is None


def test_the_runs_own_files_are_read_by_their_names( tmp_path ):
    assert files.read_status( str( tmp_path ), "pair1-a" ) is None and files.read_end( str( tmp_path ), "pair1-a" ) is None
    ( tmp_path / "pair1-a.json" ).write_text( '{"phase": "working"}' )
    ( tmp_path / "pair1-a.end.json" ).write_text( '{"cleanup": "done"}' )
    assert files.read_status( str( tmp_path ), "pair1-a" ) == { "phase" : "working" }
    assert files.read_end( str( tmp_path ), "pair1-a" ) == { "cleanup" : "done" }


@pytest.mark.parametrize( "content, words", [ ( "{", "cannot be read" ), ( "[]", "not a JSON object" ) ] )
def test_a_broken_record_is_not_taken_for_no_record( tmp_path, content, words ):
    ( tmp_path / "pair1-a.json" ).write_text( content )
    with pytest.raises( files.HostRunFileError, match=words ):
        files.read_status( str( tmp_path ), "pair1-a" )


def test_a_folder_in_the_place_of_a_record_is_not_no_record( tmp_path ):
    ( tmp_path / "pair1-a.json" ).mkdir()
    with pytest.raises( files.HostRunFileError, match="cannot be read" ):
        files.read_status( str( tmp_path ), "pair1-a" )


def test_a_reader_refuses_a_run_id_that_is_a_path( tmp_path ):
    with pytest.raises( files.HostRunFileError, match="run id" ):
        files.read_status( str( tmp_path ), "../x" )


def test_the_heartbeat_reads_back_and_goes_stale( tmp_path ):
    assert files.read_heartbeat( str( tmp_path ) ) is None and not files.is_watching( None, NOW )
    files.write_heartbeat( str( tmp_path ), NOW, { "b", "a" }, [ "a" ], [ "m" ], [ "reds.json" ] )
    beat = files.read_heartbeat( str( tmp_path ) )
    assert ( beat[ "runs" ], beat[ "held" ], beat[ "models" ], beat[ "start_reds" ] ) == ( [ "a", "b" ], [ "a" ], [ "m" ], [ "reds.json" ] )
    assert files.is_watching( beat, later( 30 ) ) and not files.is_watching( beat, later( 31 ) )
