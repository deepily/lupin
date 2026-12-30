"""
Unit tests of the run harness's status file.

The queue job's card reads one file per run.
These tests read that file the same way, from disk, at the moments a reader could.
Those are each poll of the seats, a test run and the end.
"""
import json
import os

import pytest

from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import driver
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import measure
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import status as run_status
from tests.unit.test_reuse_harness import START, TEST_IDS, Ports, StubClock, spec
from tests.unit.test_reuse_harness_driver import argv_of, lookup_settings, make_spec, repo    # noqa: F401  (fixtures)
from tests.unit.test_reuse_harness_fleet_session import PINNED, Ports as FleetPorts, drive

KEYS = { "run", "arm_label", "phase", "phase_since", "slice", "live_seats", "seat_hours", "working_days", "tests", "tokens", "stop", "error", "written_at" }


def read( status ):
    """Read the status file as the queue job would."""
    with open( status.path, encoding="utf-8" ) as f: return json.load( f )


class Recording( run_status.RunStatus ):
    """A status port that keeps what the file held after each write."""

    def __init__( self, *given ):
        """Start with nothing seen."""
        super().__init__( *given )
        self.seen = []

    def update( self, **fields ):
        """Write as the real port does, then keep what a reader would find."""
        super().update( **fields )
        self.seen.append( read( self ) )


def recording( folder, clock ):
    """Build a recording status for one run."""
    return Recording( str( folder ), "pair01-a", "arm-label", clock )


def phases( status ):
    """The phases in the order they were entered, without repeats."""
    names = []
    for seen in status.seen:
        if not names or names[ -1 ] != seen[ "phase" ]: names.append( seen[ "phase" ] )
    return names


def test_the_file_holds_every_key_and_replaces_the_last_write( tmp_path ):
    clock  = StubClock()
    status = run_status.RunStatus( str( tmp_path ), "run9", "arm-label", clock )
    assert not os.path.exists( status.path ), "building the port writes nothing"
    status.phase( run_status.PHASE_PREPARING )
    first = read( status )
    assert set( first ) == KEYS and first[ "run" ] == "run9" and first[ "tokens" ] is None and first[ "working_days" ] is None
    assert first[ "phase_since" ] == first[ "written_at" ] == START.isoformat()
    clock.moment = START.replace( hour=START.hour + 1 )
    status.update( live_seats=3 )
    second = read( status )
    assert second[ "live_seats" ] == 3 and second[ "phase_since" ] == START.isoformat() and second[ "written_at" ] == clock.moment.isoformat()
    assert os.listdir( tmp_path ) == [ "run9.json" ], "no temporary file is left"


def test_working_days_count_from_the_moment_the_clock_started( tmp_path ):
    clock  = StubClock()
    status = run_status.RunStatus( str( tmp_path ), "run9", "arm-label", clock )
    status.start_clock( START )
    clock.moment = START.replace( day=START.day + 1 )
    status.update()
    assert read( status )[ "working_days" ] == measure.working_days( START, clock.moment, clock.zone ) > 0


def test_a_mistyped_figure_is_refused_and_nothing_is_written( tmp_path ):
    status = run_status.RunStatus( str( tmp_path ), "run9", "arm-label", StubClock() )
    with pytest.raises( KeyError, match="arm" ): status.update( arm="everything" )
    assert os.listdir( tmp_path ) == []


def test_a_file_that_cannot_be_written_is_reported_and_raises_nothing( tmp_path, capsys ):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text( "x" )
    run_status.RunStatus( str( blocker ), "run9", "arm-label", StubClock() ).phase( run_status.PHASE_WORKING )
    assert "status file not written" in capsys.readouterr().err


def test_the_port_that_writes_nothing_takes_every_call():
    status = run_status.NoStatus()
    assert ( status.phase( "working", slice=1 ), status.update( live_seats=1 ), status.start_clock( START ) ) == ( None, None, None )


def test_a_run_tells_every_phase_and_ends_finished_with_its_stop_and_counts( tmp_path ):
    ports        = Ports( per_slice=2 )
    ports.status = recording( tmp_path, ports.clock )
    during       = []
    real_run     = ports.tests.run
    ports.tests.run = lambda *given : ( during.append( read( ports.status ) ), real_run( *given ) )[ 1 ]
    result = harness.run_one( spec(), ports )
    assert phases( ports.status ) == [ "preparing", "proving_arm", "working", "testing", "working", "testing", "closing", "finished" ]
    assert [ ( seen[ "phase" ], seen[ "slice" ], seen[ "seat_hours" ] ) for seen in during ] == [ ( "testing", 1, 1.0 ), ( "testing", 2, 2.0 ) ]
    last = read( ports.status )
    assert last[ "stop" ] == result[ "stop" ] == harness.STOP_ALL_PASS and last[ "error" ] is None
    assert last[ "working_days" ] == result[ "working_days" ] > 0, "the clock of the status file started with the run's"
    assert last[ "tests" ] == { "passing" : len( TEST_IDS ), "total" : len( TEST_IDS ), "host_passing" : 0, "host_total" : 0 }


def test_a_refused_run_ends_failed_with_the_harness_code( tmp_path ):
    ports        = Ports( leaky=True )
    ports.status = recording( tmp_path, ports.clock )
    with pytest.raises( err.HarnessError ) as raised: harness.run_one( spec( arm=arms.ARM_NOTHING ), ports )
    assert read( ports.status )[ "phase" ] == "failed" and read( ports.status )[ "error" ] == raised.value.code


def test_an_interrupted_run_says_closing_while_it_cleans_up_and_then_failed( tmp_path ):
    ports        = Ports()
    ports.status = recording( tmp_path, ports.clock )
    def interrupt( *given ):
        ports.status.update( live_seats=2 )
        raise KeyboardInterrupt
    ports.session.work = interrupt
    with pytest.raises( KeyboardInterrupt ): harness.run_one( spec(), ports )
    assert phases( ports.status )[ -3: ] == [ "working", "closing", "failed" ] and read( ports.status )[ "error" ] == "KeyboardInterrupt"
    assert read( ports.status )[ "live_seats" ] == 0, "the seats were closed on the way out"


def test_each_poll_writes_the_live_seats_and_the_seat_hours_of_the_whole_run( tmp_path ):
    ( tmp_path / "status" ).mkdir()
    ports  = FleetPorts( tmp_path, poll_seconds=600, quiet_seconds=10 ** 6 )
    status = recording( tmp_path / "status", ports.sim )
    ports.session.status = status
    drive( ports, 0.5 )
    seen = [ ( one[ "live_seats" ], one[ "seat_hours" ] ) for one in status.seen ]
    assert [ seats for seats, _ in seen ] == [ 1, 1, 1, 1 ], "one write per poll, at 0, 600, 1200 and 1800 seconds"
    assert [ hours for _, hours in seen ] == pytest.approx( [ 0.0, 1 / 6, 1 / 3, 1 / 2 ] )


def test_a_fleet_run_with_a_final_test_run_says_so_and_ends_with_no_live_seat( tmp_path ):
    ( tmp_path / "status" ).mkdir()
    ports        = FleetPorts( tmp_path, passing={ "sha-a" : len( TEST_IDS ) } )
    ports.status = ports.session.status = recording( tmp_path / "status", ports.sim )
    ports.sim.at( 1800, lambda : ports.fleet.commit( "sha-a" ) )
    real_run = ports.tests.run
    ports.tests.stop_seats = lambda : None
    ports.tests.finish     = lambda handle, path, test_ids : dict( real_run( handle, path, test_ids ), report_sha256="x", build_seconds=1, test_seconds=1 )
    for second in range( 300, 1800, 300 ): ports.sim.at( second, lambda : ports.fleet.touch( "m1" ) )
    harness.run_one( { "run_id" : "pair01-a", "arm" : arms.ARM_EVERYTHING, "model_id" : PINNED, "server_commit" : "abc1234", "cap_working_days" : 10, "test_ids" : list( TEST_IDS ) }, ports )
    assert phases( ports.status )[ -3: ] == [ "final_testing", "closing", "finished" ]
    assert read( ports.status )[ "live_seats" ] == 0


def test_the_counts_of_the_final_test_run_replace_those_of_the_last_slice( tmp_path ):
    ( tmp_path / "status" ).mkdir()
    ports        = FleetPorts( tmp_path, passing={ "sha-a" : len( TEST_IDS ) } )
    ports.status = ports.session.status = recording( tmp_path / "status", ports.sim )
    ports.sim.at( 1800, lambda : ports.fleet.commit( "sha-a" ) )
    for second in range( 300, 1800, 300 ): ports.sim.at( second, lambda : ports.fleet.touch( "m1" ) )
    def finish( handle, path, test_ids ):
        outcome = ports.tests.run( handle, path, test_ids )
        outcome[ "results" ][ test_ids[ 0 ] ] = False
        return dict( outcome, report_sha256="x", build_seconds=1, test_seconds=1 )
    ports.tests.stop_seats = lambda : None
    ports.tests.finish     = finish
    result = harness.run_one( { "run_id" : "pair01-a", "arm" : arms.ARM_EVERYTHING, "model_id" : PINNED, "server_commit" : "abc1234",
                                "cap_working_days" : 10, "test_ids" : list( TEST_IDS ) }, ports )
    assert result[ "stop" ] == harness.STOP_FINAL_NOT_ALL_PASS
    assert read( ports.status )[ "tests" ][ "passing" ] == result[ "passing_tests" ] == len( TEST_IDS ) - 1


def test_build_ports_gives_the_run_and_the_session_one_status_file_in_the_status_folder( repo, tmp_path, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    for local, run_id in ( ( True, "run1" ), ( False, "run2" ) ):
        made  = make_spec( repo, run_id=run_id )
        ports = driver.build_ports( made, str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "PATH" : "/bin" }, zone="America/New_York",
                                    local_seats=local, status_dir=str( tmp_path ) )
        assert ports.status is ports.session.status and ports.status.clock is ports.clock
        assert ports.status.path == os.path.join( str( tmp_path ), f"{run_id}.json" )
        assert ports.status.fields[ "arm_label" ] == arms.ARM_LABELS[ made[ "arm" ] ]


def test_build_ports_without_a_status_folder_writes_no_status( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    ports = driver.build_ports( make_spec( repo ), str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "PATH" : "/bin" }, zone="America/New_York" )
    assert type( ports.status ) is run_status.NoStatus and type( ports.session.status ) is run_status.NoStatus


@pytest.mark.parametrize( "extra, options", [
    ( [], { "status_dir" : "/var/status" } ),
    ( [ "--local-seats" ], { "local_seats" : True, "status_dir" : "/var/status" } ),
    ( [ "--dry-run" ], {} ),
] )
def test_main_hands_the_status_folder_to_a_real_run_and_not_to_a_dry_run( repo, extra, options ):
    seen = []
    def factory( *given, **named ):
        seen.append( named )
        raise err.HarnessError( err.DB_UNAVAILABLE, "stop here" )
    assert driver.main( argv_of( repo, "--status-dir", "/var/status", *extra ), factory=factory ) == driver.EXIT_REFUSED
    assert seen == [ options ]
