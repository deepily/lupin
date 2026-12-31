"""
The watcher on the VM host and the shared start function, with systemd stood in for.

Venue: :7999 (unit).
"""
import datetime
import json
import os
import subprocess
import threading

import pytest

from cosa.utils import host_run_files as files
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import driver
from lupin_mcp.reuse_harness import host_watcher
from lupin_mcp.reuse_harness import unit_start

NOW  = datetime.datetime( 2026, 12, 30, 23, 0, tzinfo=datetime.timezone.utc )
SHA  = "b" * 40
REDS = f"start-reds-{SHA}.json"


class Systemd:
    """Stands for subprocess.run: keeps every command and the units that are up."""

    def __init__( self ):
        self.units, self.ran, self.fails = {}, [], set()

    def __call__( self, words, **options ):
        self.ran.append( words )
        assert options[ "env" ][ "XDG_RUNTIME_DIR" ]
        verb = "systemd-run" if words[ 0 ] == "systemd-run" else words[ 2 ]
        if verb in self.fails: raise subprocess.CalledProcessError( 1, words )
        out = ""
        if verb == "list-units":
            prefix = words[ -1 ].removesuffix( "*.service" )
            out = "".join( f"{name} loaded {state} x y\n" for name, state in self.units.items() if name.startswith( prefix ) ) + "\n"
        elif verb == "systemd-run":
            name = next( word for word in words if word.startswith( "--unit=" ) ).removeprefix( "--unit=" )
            self.units[ f"{name}.service" ] = "active"
        return subprocess.CompletedProcess( words, 7, stdout=out )

    def started( self ):
        return [ words for words in self.ran if words[ 0 ] == "systemd-run" ]


@pytest.fixture
def host( tmp_path ):
    experiment, bridge = tmp_path / "experiment", tmp_path / "bridge"
    ( experiment / "runs" ).mkdir( parents=True )
    ( experiment / "runs" / REDS ).write_text( "{}" )
    ( experiment / "runs" / "other.json" ).write_text( "{}" )
    ( bridge / "requests" ).mkdir( parents=True )
    ( bridge / "status" ).mkdir()
    config = { "experiment_dir" : str( experiment ), "bridge_dir" : str( bridge ), "hold_dir" : str( tmp_path / "HOLD.d" ),
               "workflow_stamp" : "/stamp", "models" : [ "m-1" ], "sheet_freeze" : "F1", "stop_seconds" : 900 }
    systemd = Systemd()
    watcher = host_watcher.Watcher( config, run=systemd, now=lambda : NOW, free=lambda path : 100 )
    watcher.systemd, watcher.tmp, watcher.config_data = systemd, tmp_path, config
    return watcher


def ask_start( host, run_id="pair1-a", **changes ):
    given = dict( arm="nothing", model_id="m-1", frozen_sha=SHA, start_reds=REDS, now=NOW, pilot=True )
    given.update( changes )
    files.write_request( host.requests, files.build_start_request( run_id, **given ) )


def ask_stop( host, run_id="pair1-a" ):
    files.write_request( host.requests, files.build_stop_request( run_id, NOW ) )


def answer( host, verb=files.START, run_id="pair1-a" ):
    got = files.read_answer( host.status, run_id, verb )
    return None if got is None else ( got[ "outcome" ], got[ "reason" ] )


def hold( host, name="pair1-a" ):
    ( host.tmp / "HOLD.d" ).mkdir( exist_ok=True )
    ( host.tmp / "HOLD.d" / name ).write_text( "" )


def unit_args( words ):
    return driver.parse( words[ words.index( "lupin_mcp.reuse_harness" ) + 1: ] )


@pytest.mark.parametrize( "changes, cap", [ ( {}, None ), ( { "pilot" : False, "cap_working_days" : 2.5 }, 2.5 ) ] )
def test_a_start_request_starts_the_unit_the_driver_can_read( host, changes, cap ):
    ask_start( host, **changes )
    host.poll()
    assert answer( host ) == ( "accepted", None ) and os.listdir( host.requests ) == []
    ( words, ) = host.systemd.started()
    args = unit_args( words )
    experiment = host.config_data[ "experiment_dir" ]
    assert ( args.run_id, args.arm, args.model_id, args.frozen_sha, args.cap_working_days, args.pilot ) == ( "pair1-a", "nothing", "m-1", SHA, cap, cap is None )
    assert ( args.start_reds, args.data_root, args.repo_root ) == ( f"{experiment}/runs/{REDS}", f"{experiment}/runs", f"{experiment}/lupin" )
    assert ( args.hold_dir, args.status_dir ) == ( host.config_data[ "hold_dir" ], host.status )
    assert ( args.workflow_stamp, args.sheet_freeze, args.require_metadata_blocked, args.keep_hold_on_failure ) == ( "/stamp", "F1", True, True )
    assert "--unit=reuse-run-pair1-a" in words and "--property=KillSignal=SIGINT" in words and "--property=TimeoutStopSec=900" in words
    beat = files.read_heartbeat( host.status )
    assert ( beat[ "runs" ], beat[ "models" ], beat[ "start_reds" ] ) == ( [ "pair1-a" ], [ "m-1" ], [ REDS ] ) and files.is_watching( beat, NOW )


def test_a_second_run_is_refused_while_one_is_active( host ):
    ask_start( host ); host.poll()
    ask_start( host, "pair2-a" ); host.poll()
    assert answer( host, run_id="pair2-a" ) == ( "refused", "a run is active, so nothing was started: pair1-a" )
    assert len( host.systemd.started() ) == 1


def test_a_run_is_refused_while_any_hold_file_is_there( host ):
    hold( host, "old" )
    ask_start( host ); host.poll()
    assert answer( host ) == ( "refused", f"a run holds the VM, so nothing was started: {host.tmp}/HOLD.d/old" )
    assert host.systemd.started() == [] and files.read_heartbeat( host.status )[ "held" ] == [ "old" ]


@pytest.mark.parametrize( "prepare, changes, words", [
    ( None, { "now" : NOW - datetime.timedelta( seconds=301 ) }, "older than 300 seconds" ),
    ( "pair1-a.stop.json", {}, "cancelled" ), ( "pair1-a.json", {}, "used before" ), ( "pair1-a.end.json", {}, "used before" ),
    ( None, { "model_id" : "m-2" }, "model m-2 is not allowed" ), ( None, { "start_reds" : "other.json" }, "no start-reds list" ) ] )
def test_a_start_the_host_will_not_make_is_answered_with_the_reason( host, prepare, changes, words ):
    if prepare: ( host.tmp / "bridge" / "status" / prepare ).write_text( "{}" )
    ask_start( host, **changes ); host.poll()
    outcome, reason = answer( host )
    assert outcome == "refused" and words in reason and host.systemd.started() == []


@pytest.mark.parametrize( "full", [ "experiment", "root" ] )
def test_a_start_without_free_space_is_refused( host, full ):
    host.free = lambda path : 1 if ( path == "/" ) == ( full == "root" ) else 100
    ask_start( host ); host.poll()
    assert "not enough free space" in answer( host )[ 1 ] and host.systemd.started() == []


def test_a_model_or_list_that_appears_later_is_not_guessed( host ):
    import shutil
    shutil.rmtree( host.runs_dir )
    ask_start( host ); host.poll()
    assert "no start-reds list" in answer( host )[ 1 ] and files.read_heartbeat( host.status )[ "start_reds" ] == []


def test_a_start_systemd_refuses_is_answered( host ):
    host.systemd.fails = { "systemd-run" }
    ask_start( host ); host.poll()
    assert answer( host )[ 0 ] == "refused" and "the start failed" in answer( host )[ 1 ]


def test_a_status_file_that_cannot_be_read_refuses_the_start( host ):
    ( host.tmp / "bridge" / "status" / "pair1-a.json" ).write_text( "{" )
    ask_start( host ); host.poll()
    assert answer( host )[ 0 ] == "refused" and "cannot be read" in answer( host )[ 1 ]


def test_an_accepted_start_is_not_written_over_by_a_later_one( host ):
    ask_start( host ); host.poll()
    ask_start( host ); host.poll()
    assert answer( host ) == ( "accepted", None ) and len( host.systemd.started() ) == 1


def test_a_run_id_with_an_accepted_start_is_not_started_again_though_the_unit_left_nothing( host ):
    ask_start( host ); host.poll()
    host.systemd.units = {}
    ask_start( host ); host.poll()
    assert answer( host ) == ( "accepted", None ) and len( host.systemd.started() ) == 1


def test_a_refused_start_may_be_answered_again( host ):
    ask_start( host, model_id="m-2" ); host.poll()
    ask_start( host ); host.poll()
    assert answer( host ) == ( "accepted", None )


def test_a_stop_asks_systemd_to_stop_an_active_run_without_waiting( host ):
    ask_start( host ); host.poll()
    ask_stop( host ); host.poll()
    assert answer( host, files.STOP ) == ( "accepted", "stopping" )
    assert [ "systemctl", "--user", "stop", "--no-block", "reuse-run-pair1-a.service" ] in host.systemd.ran


def test_a_stop_for_a_dead_run_with_a_hold_file_starts_its_cleanup_once( host ):
    hold( host )
    ask_stop( host ); host.poll()
    ask_stop( host ); host.poll()
    assert answer( host, files.STOP ) == ( "accepted", "cleaning" )
    assert files.read_heartbeat( host.status )[ "runs" ] == [ "pair1-a" ]
    ( words, ) = host.systemd.started()
    assert "--unit=reuse-cleanup-pair1-a" in words and "--wait" not in words and "lupin_mcp.reuse_harness.cleanup" in words


def test_a_cleanup_that_has_dropped_the_hold_file_is_still_cleaning( host ):
    host.systemd.units = { "reuse-cleanup-pair1-a.service" : "active" }
    ask_stop( host ); host.poll()
    assert answer( host, files.STOP ) == ( "accepted", "cleaning" ) and host.systemd.started() == []


def test_a_request_that_raises_does_not_keep_a_stop_from_being_served( host, monkeypatch, capsys ):
    real = files.read_request
    def read( path ):
        if "pair0-a" in path: raise OverflowError( "boom" )
        return real( path )
    monkeypatch.setattr( host_watcher.files, "read_request", read )
    ask_stop( host, "pair0-a" ); ask_stop( host, "pair1-a" ); host.poll()
    assert answer( host, files.STOP ) == ( "accepted", "nothing_left" )
    assert "OverflowError: boom" in capsys.readouterr().out and files.read_heartbeat( host.status ) is not None


def test_a_stop_for_a_run_that_left_nothing_says_so( host ):
    ask_stop( host ); host.poll()
    assert answer( host, files.STOP ) == ( "accepted", "nothing_left" ) and host.systemd.started() == []


def test_a_stop_systemd_refuses_is_answered( host ):
    host.systemd.units = { "reuse-run-pair1-a.service" : "active" }
    host.systemd.fails = { "stop" }
    ask_stop( host ); host.poll()
    assert answer( host, files.STOP )[ 0 ] == "refused" and "the stop failed" in answer( host, files.STOP )[ 1 ]


def test_a_stop_that_arrives_with_its_start_means_the_run_never_starts( host ):
    ask_start( host ); ask_stop( host ); host.poll()
    assert answer( host ) == ( "refused", "this run was cancelled" ) and host.systemd.started() == []


def test_a_file_that_may_not_be_acted_on_is_removed_and_answered( host ):
    ( host.tmp / "bridge" / "requests" / "pair1-a.start.request.json" ).write_text( "{" )
    ( host.tmp / "bridge" / "requests" / "Bad.start.request.json" ).write_text( "{" )
    ( host.tmp / "bridge" / "requests" / "x.kill.request.json" ).write_text( "{" )
    ( host.tmp / "bridge" / "requests" / "note.txt" ).write_text( "" )
    host.poll()
    assert answer( host ) == ( "refused", "the request is not JSON" )
    assert sorted( os.listdir( host.requests ) ) == [ "note.txt", "x.kill.request.json" ]
    assert sorted( os.listdir( host.status ) ) == [ "pair1-a.start.json", "watcher.heartbeat.json" ]


def test_a_file_that_cannot_be_removed_is_not_acted_on( host, capsys ):
    ( host.tmp / "bridge" / "requests" / "pair1-a.stop.request.json" ).mkdir()
    host.poll()
    assert "not claimed" in capsys.readouterr().out and answer( host, files.STOP ) is None


def test_a_file_gone_before_it_is_read_is_nothing( host ):
    assert host.claim( "pair1-a.stop.request.json" ) is None


def test_no_heartbeat_and_no_claim_when_systemd_cannot_be_asked( host ):
    host.systemd.fails = { "list-units" }
    ask_start( host )
    with pytest.raises( subprocess.CalledProcessError ):
        host.poll()
    assert os.listdir( host.status ) == [] and len( os.listdir( host.requests ) ) == 1


def test_a_finished_or_failed_unit_is_not_active( host ):
    host.systemd.units = { "reuse-run-a.service" : "failed", "reuse-run-b.service" : "inactive", "reuse-run-c.service" : "deactivating" }
    assert unit_start.active_units( unit_start.RUN_PREFIX, host.systemd ) == { "c" }


def test_the_service_logs_each_error_once_and_goes_on( capsys ):
    class Failing:
        script = [ OSError( "a" ), OSError( "a" ), None, OSError( "a" ) ]
        def poll( self ):
            error = self.script.pop( 0 )
            if error: raise error
    slept = []
    host_watcher.serve( Failing(), sleep=slept.append, passes=4 )
    assert capsys.readouterr().out.count( "ERROR: a" ) == 2 and slept == [ 2 ] * 4


def test_the_service_starts_from_its_settings_file( host, tmp_path, capsys ):
    path = tmp_path / "config.json"
    path.write_text( json.dumps( host.config_data ) )
    seen = []
    assert host_watcher.main( [ "--config", str( path ) ], loop=seen.append ) == 0
    assert seen[ 0 ].config == host.config_data and "watching" in capsys.readouterr().out


def test_a_settings_file_with_a_missing_key_is_refused( host, tmp_path ):
    path = tmp_path / "config.json"
    path.write_text( json.dumps( { key : value for key, value in host.config_data.items() if key != "models" } ) )
    with pytest.raises( ValueError, match="models" ):
        host_watcher.load_config( str( path ) )


def test_the_real_clock_and_disk_are_readable( tmp_path ):
    assert host_watcher.now_utc().tzinfo is not None and host_watcher.free_gb( str( tmp_path ) ) >= 0


def test_the_free_space_figures_are_the_ones_harness_run_asks_for():
    script = open( os.path.join( os.environ.get( "LUPIN_ROOT", os.getcwd() ), "src/scripts/lib/reuse-harness-vm.sh" ), encoding="utf-8" ).read()
    assert f"VM_EXPERIMENT_NEED_GB={host_watcher.NEED_GB}\n" in script and f"VM_ROOT_NEED_GB={host_watcher.NEED_ROOT_GB}\n" in script


def test_the_arms_a_request_may_name_are_the_two_that_can_be_scored():
    assert set( files.ARMS ) == set( arms.ARM_LABELS )


# --- the verbs harness-run and harness-cleanup use ---

def verb( tmp_path, name, *extra, run ):
    return unit_start.main( [ name, "--run-id", "r1", "--experiment-dir", str( tmp_path / "e" ), "--hold-dir", str( tmp_path / "h" ),
                              "--bridge-dir", str( tmp_path / "bridge" ), "--stop-seconds", "60", *extra ], run=run )


START_FLAGS = ( "--stamp", "/s", "--sheet-freeze", "F2", "--", "--arm", "nothing", "--hold-dir", "/mine" )


def test_the_start_verb_passes_what_follows_the_dashes_and_adds_its_own_after( tmp_path, capsys ):
    systemd = Systemd()
    assert verb( tmp_path, "start", *START_FLAGS, run=systemd ) == 0
    ( words, ) = systemd.started()
    after = words[ words.index( "lupin_mcp.reuse_harness" ) + 1: ]
    assert after[ :4 ] == [ "--arm", "nothing", "--hold-dir", "/mine" ]
    assert after[ after.index( "--hold-dir", 4 ) + 1 ] == str( tmp_path / "h" )
    assert after[ after.index( "--status-dir" ) + 1 ] == str( tmp_path / "e" / "status" )
    assert verb( tmp_path, "start", *START_FLAGS, run=systemd ) == 3 and "a run is active" in capsys.readouterr().err


def test_the_status_goes_to_the_shared_folder_once_it_is_there( tmp_path ):
    ( tmp_path / "bridge" / "status" ).mkdir( parents=True )
    assert unit_start.status_dir_of( str( tmp_path / "bridge" ), "/e" ) == str( tmp_path / "bridge" / "status" )


def test_a_shared_folder_this_user_cannot_write_is_not_taken( tmp_path, monkeypatch ):
    ( tmp_path / "bridge" / "status" ).mkdir( parents=True )
    monkeypatch.setattr( unit_start.os, "access", lambda path, mode: False )
    assert unit_start.status_dir_of( str( tmp_path / "bridge" ), "/e" ) == "/e/status"


def test_the_start_verb_needs_the_stamp_and_the_freeze_point( tmp_path ):
    with pytest.raises( SystemExit ):
        verb( tmp_path, "start", run=Systemd() )


def test_the_cleanup_verb_waits_and_returns_the_cleanups_code( tmp_path ):
    systemd = Systemd()
    assert verb( tmp_path, "cleanup", run=systemd ) == 7
    ( words, ) = systemd.started()
    assert "--wait" in words and "--property=RuntimeMaxSec=60" in words


def test_a_hold_folder_that_cannot_be_listed_starts_nothing( tmp_path, capsys ):
    ( tmp_path / "h" ).write_text( "" )
    systemd = Systemd()
    assert verb( tmp_path, "start", *START_FLAGS, run=systemd ) == 3 and "could not look for hold files" in capsys.readouterr().err
    assert systemd.started() == []


def test_a_start_waits_while_another_starter_is_looking( tmp_path ):
    systemd = Systemd()
    starter = threading.Thread( target=verb, args=( tmp_path, "start", *START_FLAGS ), kwargs={ "run" : systemd } )
    with unit_start.start_lock( str( tmp_path / "e" / "status" ) ):
        starter.start()
        starter.join( 0.5 )
        assert starter.is_alive() and systemd.ran == []
    starter.join( 10 )
    assert not starter.is_alive() and len( systemd.started() ) == 1
