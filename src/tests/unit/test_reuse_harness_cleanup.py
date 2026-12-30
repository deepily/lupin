"""
Unit tests of the last step of a harness run.

They cover what it removes, what it refuses to touch and what it records. Venue: :7999 (unit).
"""
import json
import os
import runpy
import sys

import pytest

from lupin_mcp.reuse_harness import cleanup
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import hold
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import seat_client
from lupin_mcp.reuse_harness import server


def held_by( folder, run_id="run-1", pid=4242 ):
    """Write the hold file a run of that process would have written."""
    ( folder / run_id ).write_text( f"run {run_id} pid {pid} since 2026-12-30T00:00:00+00:00\n" )


def steps( failing=() ):
    """Return the two steps of a cleanup and the list they write their names to."""
    done = []
    def make( name ):
        def step( run_id ):
            done.append( ( name, run_id ) )
            if name in failing: raise err.HarnessError( err.SERVER_STOP, name )
        return step
    return { "stop" : make( "seats" ), "remove" : make( "server" ) }, done


def dead( pid, run_id ): return False


def test_a_run_that_left_its_hold_file_is_cleaned_seats_first_and_then_the_file_goes( tmp_path ):
    held_by( tmp_path )
    given, done = steps()
    assert cleanup.clean( "run-1", str( tmp_path ), runs_now=dead, **given ) == ( cleanup.DONE, [] )
    assert done == [ ( "seats", "run-1" ), ( "server", "run-1" ) ] and os.listdir( tmp_path ) == []


def test_a_run_with_no_hold_file_is_left_alone( tmp_path ):
    held_by( tmp_path, "other-run" )
    given, done = steps()
    assert cleanup.clean( "run-1", str( tmp_path ), runs_now=dead, **given ) == ( cleanup.NOT_NEEDED, [] )
    assert done == [] and os.listdir( tmp_path ) == [ "other-run" ]


def test_a_run_whose_process_is_alive_is_not_touched( tmp_path ):
    held_by( tmp_path )
    given, done = steps()
    outcome, problems = cleanup.clean( "run-1", str( tmp_path ), runs_now=lambda pid, run_id: ( pid, run_id ) == ( 4242, "run-1" ), **given )
    assert outcome == cleanup.REFUSED and "still running as process 4242" in problems[ 0 ]
    assert done == [] and os.listdir( tmp_path ) == [ "run-1" ]


def test_a_hold_file_that_names_no_process_is_refused( tmp_path ):
    ( tmp_path / "run-1" ).write_text( "by hand\n" )
    given, done = steps()
    outcome, problems = cleanup.clean( "run-1", str( tmp_path ), runs_now=dead, **given )
    assert outcome == cleanup.REFUSED and "does not name the process" in problems[ 0 ] and done == [] and os.listdir( tmp_path ) == [ "run-1" ]


@pytest.mark.parametrize( "failing", [ ( "seats", ), ( "server", ), ( "seats", "server" ) ] )
def test_a_failed_step_stops_no_other_and_keeps_the_hold_file( tmp_path, failing ):
    held_by( tmp_path )
    given, done = steps( failing )
    outcome, problems = cleanup.clean( "run-1", str( tmp_path ), runs_now=dead, **given )
    assert outcome == cleanup.FAILED and problems == [ f"HarnessError: SERVER_STOP: {name}" for name in failing ]
    assert [ name for name, _ in done ] == [ "seats", "server" ] and os.listdir( tmp_path ) == [ "run-1" ]


def test_the_seats_are_left_alone_while_another_run_holds_the_vm( tmp_path ):
    held_by( tmp_path )
    held_by( tmp_path, "other-run" )
    given, done = steps()
    outcome, problems = cleanup.clean( "run-1", str( tmp_path ), runs_now=dead, **given )
    assert outcome == cleanup.FAILED and "other-run" in problems[ 0 ] and len( problems ) == 1
    assert done == [ ( "server", "run-1" ) ] and sorted( os.listdir( tmp_path ) ) == [ "other-run", "run-1" ]


def test_the_real_look_finds_no_process_for_a_run_that_is_gone( tmp_path ):
    held_by( tmp_path, pid=2 ** 22 + 1 )    # past the largest process id Linux gives out
    given, _ = steps()
    assert cleanup.clean( "run-1", str( tmp_path ), **given ) == ( cleanup.DONE, [] )


def test_the_real_steps_ask_the_seat_client_and_the_server_port_for_this_run_alone( monkeypatch ):
    seen = []
    monkeypatch.setattr( seat_client.SeatClient, "stop_all", lambda self, run_id=None: seen.append( ( "seats", run_id ) ) )
    monkeypatch.setattr( cleanup.databases, "maintenance_url", lambda: "postgresql+psycopg2://u:p@localhost:1/postgres" )
    monkeypatch.setattr( server.Servers, "stop", lambda self, handle: seen.append( ( "server", handle ) ) )
    cleanup.stop_seats( "run-1" )
    cleanup.remove_server( "run-1" )
    assert seen == [ ( "seats", "run-1" ), ( "server", { "container" : harness.container_name( "run-1" ), "db_name" : harness.db_name( "run-1" ) } ) ]


UNIT = { "SERVICE_RESULT" : "timeout", "EXIT_CODE" : "killed", "EXIT_STATUS" : "KILL" }


def main( tmp_path, answer, environ ):
    """Run the command with a stubbed cleanup; return its exit code and the record on disk."""
    code = cleanup.main( [ "--run-id", "run-1", "--hold-dir", "/h", "--status-dir", str( tmp_path / "status" ) ], environ=environ, cleaner=lambda run_id, hold_dir: answer )
    assert os.listdir( tmp_path / "status" ) == [ "run-1.end.json" ]
    return code, json.loads( ( tmp_path / "status" / "run-1.end.json" ).read_text() )


def test_the_end_file_holds_what_systemd_and_the_cleanup_said( tmp_path, capsys ):
    code, record = main( tmp_path, ( cleanup.FAILED, [ "why" ] ), UNIT )
    assert code == 1 and json.loads( capsys.readouterr().out ) == record
    assert record.pop( "cleaned_at" ).endswith( "+00:00" )
    assert record == { "run" : "run-1", "service_result" : "timeout", "exit_code" : "killed", "exit_status" : "KILL", "cleanup" : "failed", "problems" : [ "why" ] }


def test_a_cleanup_by_hand_keeps_how_the_unit_ended( tmp_path ):
    main( tmp_path, ( cleanup.FAILED, [ "why" ] ), UNIT )
    code, record = main( tmp_path, ( cleanup.DONE, [] ), {} )
    assert code == 0 and ( record[ "service_result" ], record[ "exit_code" ], record[ "exit_status" ], record[ "cleanup" ], record[ "problems" ] ) == ( "timeout", "killed", "KILL", "done", [] )


def test_a_cleanup_by_hand_with_no_earlier_file_says_it_does_not_know_how_the_unit_ended( tmp_path ):
    assert main( tmp_path, ( cleanup.DONE, [] ), {} )[ 1 ][ "service_result" ] is None


def test_the_module_runs_as_a_program_and_reads_the_process_environment( tmp_path, monkeypatch, capsys ):
    monkeypatch.setenv( "SERVICE_RESULT", "success" )
    monkeypatch.setattr( sys, "argv", [ "cleanup", "--run-id", "run-1", "--hold-dir", str( tmp_path ), "--status-dir", str( tmp_path / "status" ) ] )
    with pytest.raises( SystemExit ) as caught: runpy.run_path( cleanup.__file__, run_name="__main__" )
    record = json.loads( capsys.readouterr().out )
    assert caught.value.code == 0 and ( record[ "cleanup" ], record[ "service_result" ] ) == ( cleanup.NOT_NEEDED, "success" )


def test_a_file_the_real_hold_writes_is_one_the_cleanup_can_read( tmp_path ):
    with pytest.raises( KeyboardInterrupt ):
        with hold.held( str( tmp_path ), "run-1", keep_on_failure=True ): raise KeyboardInterrupt
    given, _ = steps()
    assert cleanup.clean( "run-1", str( tmp_path ), **given ) == ( cleanup.DONE, [] )
