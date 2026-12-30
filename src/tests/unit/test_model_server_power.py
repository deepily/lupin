"""
Unit tests for switching the cloud model server on for an embed job and back off.

Nothing here reaches Google Cloud. The service is a fake, or a stand-in `gcloud` script that keeps
the setting in a file. The kill test starts a real build process and a real watcher.
Venue: :7999-eligible.
"""
import json
import os
import pathlib
import signal
import subprocess
import sys
import time

import numpy as np
import pytest

from cosa.repo.duplicate_check import body_vectors, pipeline
from cosa.repo.symindex import librarian_tick, model_server_power as msp, vector_status
from cosa.repo.symindex.candidates import vector_build as vb
from cosa.repo.symindex.candidates import vector_store as vs
from lupin_mcp import duplicate_check_daily as daily

import test_candidates_vector_build as tvb
from test_vector_refresh import NOON, ConfigFor, answering_writer, run_main, world  # noqa: F401  (fixture and helpers)

OFF   = ( "manual", 0 )
ON    = ( "manual", 1 )
CLOUD = "https://svc-abc123-uc.a.run.app"
LOCAL = "http://lupin-model-server:7998"


class FakeService:
    name, region = "svc", "us-x"

    def __init__( self, setting=OFF, refuse=None, stuck=False ):
        self.setting, self.refuse, self.stuck, self.writes, self.reads = setting, refuse, stuck, [], 0

    def read( self ):
        self.reads += 1
        return self.setting

    def set_instances( self, count ):
        if self.refuse: raise msp.Refused( self.refuse )
        self.writes.append( count )
        if not ( self.stuck and count == 0 ): self.setting = ( "manual", count )


class Embeds( tvb.FakeClient ):
    """A client whose app server says where it embeds."""

    def __init__( self, url=CLOUD, **kw ):
        super().__init__( **kw )
        self.url, self.asks = url, 0

    def upstream( self ):
        self.asks += 1
        if isinstance( self.url, Exception ): raise self.url
        return self.url


def power( tmp_path, service, **kw ):
    spawned = []
    kw.setdefault( "spawn", lambda argv, **how: spawned.append( ( argv, how ) ) )
    kw.setdefault( "log", lambda line: None )
    p = msp.Power( service, tmp_path / "power", **kw )
    p.spawned = spawned
    return p


def state( p ): return json.loads( ( p.folder / msp.STATE_NAME ).read_text() )


def ready(): pass


@pytest.fixture
def neighbour():
    """Another live process, standing for a second build."""
    child = subprocess.Popen( [ "sleep", "60" ] )
    yield str( child.pid )
    child.kill()
    child.wait()


def hold_for( p, pid, found_off=True ):
    p.folder.mkdir( parents=True, exist_ok=True )
    ( p.folder / msp.STATE_NAME ).write_text( json.dumps( { "found_off": found_off, "holders": { pid: msp.process_started( pid ) or "1" } } ) )


# ── on and back ─────────────────────────────────────────────────────────────


def test_an_off_server_is_recorded_before_it_is_switched_on_and_switched_off_again( tmp_path ):
    service = FakeService()
    p       = power( tmp_path, service )
    saved   = []
    real    = service.set_instances
    service.set_instances = lambda n: ( saved.append( state( p ) ), real( n ) )
    p.acquire( ready )
    assert service.writes == [ 1 ] and saved[ 0 ][ "found_off" ] and str( os.getpid() ) in saved[ 0 ][ "holders" ]
    argv, how = p.spawned[ 0 ]
    assert argv[ 1:4 ] == [ "-m", "cosa.repo.symindex.model_server_power", "--watch" ] and how[ "start_new_session" ]
    assert argv[ -2: ] == [ "--service", "us-x/svc" ]
    assert p.release() == "model server: switched off again, as it was found"
    assert service.writes == [ 1, 0 ] and state( p ) == { "found_off": False, "holders": {} }


def test_a_server_that_was_already_on_is_never_written( tmp_path ):
    service = FakeService( ON )
    p       = power( tmp_path, service )
    p.acquire( ready )
    assert p.acquired and p.release() is None and service.writes == [] and p.spawned == []


def test_automatic_scaling_counts_as_on( tmp_path ):
    service = FakeService( ( "automatic", None ) )
    power( tmp_path, service ).acquire( ready )
    assert service.writes == []


def test_a_second_build_joins_and_the_last_one_out_restores( tmp_path, neighbour ):
    service = FakeService( ON )
    p       = power( tmp_path, service )
    hold_for( p, neighbour )
    p.acquire( ready )
    assert service.writes == [] and set( state( p )[ "holders" ] ) == { neighbour, str( os.getpid() ) }
    assert p.release() == "model server: left on for 1 other build(s)" and service.writes == []
    hold_for( p, neighbour )
    os.kill( int( neighbour ), signal.SIGKILL )
    os.waitpid( int( neighbour ), 0 )
    assert p.repair() == "model server: switched off again, as it was found" and service.writes == [ 0 ]


def test_a_build_left_by_a_reboot_is_repaired_and_a_reused_pid_is_not_a_holder( tmp_path, neighbour ):
    service = FakeService( ON )
    p       = power( tmp_path, service )
    p.folder.mkdir()
    ( p.folder / msp.STATE_NAME ).write_text( json.dumps( { "found_off": True, "holders": { neighbour: "not-its-start" } } ) )
    assert p.repair() == "model server: switched off again, as it was found" and service.writes == [ 0 ]


def test_repair_with_nothing_saved_does_not_call_gcloud( tmp_path ):
    service = FakeService( ON )
    p       = power( tmp_path, service )
    assert p.repair() is None and service.reads == 0 and not p.folder.exists()
    hold_for( p, "999999999", found_off=False )
    assert p.repair() is None and service.reads == 0


def test_a_server_somebody_already_switched_off_is_left_off( tmp_path ):
    service = FakeService()
    p       = power( tmp_path, service )
    p.acquire( ready )
    service.setting = OFF
    assert p.release() == "model server: it is off, as it was found" and service.writes == [ 1 ]


def test_a_setting_somebody_changed_during_the_build_is_left_alone( tmp_path ):
    service = FakeService()
    p       = power( tmp_path, service )
    p.acquire( ready )
    service.setting = ( "manual", 2 )
    assert "somebody changed the setting to ('manual', 2)" in p.release() and service.writes == [ 1 ]


def test_a_switch_off_that_does_not_take_is_an_error_and_stays_on_record( tmp_path ):
    service = FakeService( stuck=True )
    p       = power( tmp_path, service )
    p.acquire( ready )
    with pytest.raises( msp.PowerError, match="still on after switching it off" ):
        p.release()
    assert state( p )[ "found_off" ]


def test_a_refused_switch_on_raises_and_leaves_nothing_to_undo( tmp_path ):
    service = FakeService( refuse="this account may not update" )
    p       = power( tmp_path, service )
    with pytest.raises( msp.PowerError, match="may not update" ):
        p.acquire( ready )
    assert p.release() == "model server: it is off, as it was found" and service.writes == []


def test_the_build_waits_for_the_server_to_answer( tmp_path ):
    answers, naps = [ RuntimeError( "503" ), OSError( "refused" ), None ], []

    def later():
        answer = answers.pop( 0 )
        if answer: raise answer

    power( tmp_path, FakeService(), sleep=naps.append ).acquire( later )
    assert answers == [] and naps == [ msp.READY_PAUSE ] * 2


def test_a_server_that_never_answers_is_named( tmp_path ):
    ticks = iter( [ 0, 1, msp.READY_SECONDS ] )

    def never(): raise RuntimeError( "503" )

    with pytest.raises( msp.PowerError, match="did not answer within 900 seconds" ):
        power( tmp_path, FakeService(), sleep=lambda s: None, clock=lambda: next( ticks ) ).acquire( never )


def test_process_started_knows_a_live_a_missing_and_an_ended_process():
    child = subprocess.Popen( [ "true" ] )
    deadline = time.monotonic() + 10
    while msp.process_started( child.pid ) is not None and time.monotonic() < deadline: time.sleep( 0.01 )
    assert msp.process_started( child.pid ) is None                  # ended and not yet collected
    child.wait()
    assert msp.process_started( child.pid ) is None and msp.process_started( os.getpid() ).isdigit()


class TimesOut( FakeService ):
    """A switch-on that raises before gcloud confirms it; the change may land later, by land()."""

    def set_instances( self, count ):
        if count:
            self.writes.append( count )
            raise msp.PowerError( "gcloud update of svc did not run: TimeoutExpired" )
        super().set_instances( count )

    def land( self ): self.setting = ON


def unconfirmed( tmp_path, clock ):
    service = TimesOut()
    p       = power( tmp_path, service, now=lambda: clock[ 0 ] )
    with pytest.raises( msp.PowerError, match="TimeoutExpired" ):
        p.acquire( ready )
    return service, p


def test_an_unconfirmed_switch_on_that_lands_late_is_switched_off( tmp_path ):
    clock      = [ 1000.0 ]
    service, p = unconfirmed( tmp_path, clock )
    assert "will be checked again" in p.release() and service.writes == [ 1, 0 ]     # off is sent though it reads off
    assert p.pending() and state( p )[ "found_off" ] and state( p )[ "asked" ] == 1000.0
    service.land()
    clock[ 0 ] += 300
    assert "will be checked again" in p.repair() and service.writes == [ 1, 0, 0 ] and service.setting == OFF
    clock[ 0 ] += msp.LATE_SECONDS
    assert p.repair() == "model server: switched off again, as it was found"
    assert not p.pending() and not state( p )[ "found_off" ] and "asked" not in state( p )
    assert p.repair() is None


def test_a_build_killed_while_switching_on_leaves_the_mark_that_says_so( tmp_path ):
    service = FakeService()
    p       = power( tmp_path, service, now=lambda: 5.0 )
    seen    = []
    real    = service.set_instances
    service.set_instances = lambda n: ( seen.append( state( p )[ "asked" ] ), real( n ) )
    p.acquire( ready )
    assert seen == [ 5.0 ] and "asked" not in state( p ) and not p.pending()


def test_a_refused_switch_on_is_not_waited_for( tmp_path ):
    p = power( tmp_path, FakeService( refuse="no" ) )
    with pytest.raises( msp.Refused ):
        p.acquire( ready )
    assert not p.pending() and "asked" not in state( p )


def test_nothing_is_pending_before_any_state_is_written( tmp_path ):
    assert not power( tmp_path, FakeService() ).pending()


def test_the_watcher_keeps_checking_until_nothing_is_pending():
    naps, answers = [], [ True, True, False ]

    class Waits:
        def repair( self ): return "sent"
        def pending( self ): return answers.pop( 0 )

    assert msp.watch( Waits(), "999999999", "1", sleep=naps.append ) == 0
    assert naps == [ msp.REPAIR_PAUSE ] * 2


def test_a_process_that_goes_between_the_two_reads_is_not_running( monkeypatch ):
    monkeypatch.setattr( msp, "_process_start", lambda pid: "1" )
    assert msp.process_started( 999999999 ) is None


# ── gcloud ──────────────────────────────────────────────────────────────────


def run_of( code=0, out="", err="", raises=None, seen=None ):
    def run( argv, **how ):
        if seen is not None: seen.append( argv )
        if raises: raise raises
        return subprocess.CompletedProcess( argv, code, out, err )
    return run


def described( **notes ): return json.dumps( { "metadata": { "annotations": { f"run.googleapis.com/{k}": v for k, v in notes.items() } } } )


@pytest.mark.parametrize( "notes, expected", [
    ( { "scalingMode": "manual", "manualInstanceCount": "0" }, OFF ),
    ( { "scalingMode": "manual", "manualInstanceCount": "1" }, ON ),
    ( { "scalingMode": "manual" }, OFF ),
    ( {}, ( "automatic", None ) )
] )
def test_the_setting_is_read_from_the_two_annotations( notes, expected ):
    seen    = []
    service = msp.CloudRunService( "r", "svc", runner=run_of( out=described( **notes ), seen=seen ) )
    assert service.read() == expected
    assert seen[ 0 ][ 1: ] == [ "run", "services", "describe", "svc", "--region", "r", "--format=json" ]


def test_setting_the_count_calls_update_with_scaling():
    seen = []
    msp.CloudRunService( "r", "svc", runner=run_of( seen=seen ) ).set_instances( 0 )
    assert seen[ 0 ][ 3 ] == "update" and seen[ 0 ][ -2: ] == [ "--scaling=0", "--quiet" ]


def test_gcloud_is_found_on_path_or_at_the_snap_place( monkeypatch ):
    seen    = []
    service = msp.CloudRunService( "r", "svc", runner=run_of( seen=seen ) )
    monkeypatch.setattr( msp.shutil, "which", lambda name: "/usr/bin/gcloud" )
    service.set_instances( 1 )
    monkeypatch.setattr( msp.shutil, "which", lambda name: None )
    service.set_instances( 1 )
    assert [ a[ 0 ] for a in seen ] == [ "/usr/bin/gcloud", "/snap/bin/gcloud" ]


@pytest.mark.parametrize( "runner, match", [
    ( run_of( out="not json" ), "could not be read" ),
    ( run_of( out="{}" ), "could not be read" ),
    ( run_of( code=1, err="boom" ), "failed with exit 1: boom" ),
    ( run_of( code=1, err="PERMISSION_DENIED: x" ), "may not describe .* which Rick grants" ),
    ( run_of( code=1, err="user does not have permission" ), "may not describe" ),
    ( run_of( raises=FileNotFoundError( "gcloud" ) ), "did not run: FileNotFoundError" ),
    ( run_of( raises=subprocess.TimeoutExpired( "gcloud", 1 ) ), "did not run: TimeoutExpired" )
] )
def test_gcloud_failures_say_what_happened( runner, match ):
    with pytest.raises( msp.PowerError, match=match ):
        msp.CloudRunService( "r", "svc", runner=runner ).read()


# ── which jobs may switch ───────────────────────────────────────────────────


@pytest.mark.parametrize( "url, expected", [
    ( CLOUD, True ), ( "https://svc-99.us-central1.run.app", True ), ( LOCAL, False ), ( None, False ), ( "", False ),
    ( "https://svcother-1.run.app", False ), ( "https://svc-1.example.com", False ), ( "nonsense", False )
] )
def test_only_the_named_service_on_cloud_run_counts( url, expected ):
    assert msp.serves( url, "svc" ) is expected


@pytest.mark.parametrize( "url, why", [
    ( LOCAL, "embeds through another host, http://lupin-model-server:7998" ),
    ( "https://other-1.run.app", "embeds through another host" ),
    ( None, "embeds by itself" ),
    ( RuntimeError( "embeddings upstream answered 404: Not Found" ), "has no upstream route yet" ),
    ( RuntimeError( "embeddings upstream answered 500: boom" ), "could not say where it embeds" ),
    ( KeyError( "model_server_url" ), "could not say where it embeds" ),
    ( ConnectionError( "refused" ), "could not be reached" )
] )
def test_a_host_that_does_not_embed_through_the_service_is_never_touched_and_says_why( tmp_path, url, why ):
    service, lines = FakeService(), []
    inner  = Embeds( url )
    client = msp.PoweredClient( inner, power( tmp_path, service ), log=lines.append )
    client.embed( [ "a" ], "code", "document" )
    client.switch_on()
    assert "engines" in client.info() and service.reads == 0 and service.writes == [] and inner.asks == 1
    assert len( lines ) == 1 and "nothing will be switched, because" in lines[ 0 ] and why in lines[ 0 ]


def test_a_host_with_no_setting_is_quiet_about_it():
    lines  = []
    client = msp.PoweredClient( Embeds( LOCAL ), None, log=lines.append )
    client.embed( [ "a" ], "code", "document" )
    assert client.upstream() == LOCAL and lines == []


class Disabled( Embeds ):
    def info( self ): raise RuntimeError( f"embeddings info answered 503: {msp.SWITCHED_OFF}" )
    def embed( self, *a ): raise RuntimeError( "some other failure" )


@pytest.mark.parametrize( "configured, named", [ ( False, "names None" ), ( True, "names us-x/svc" ) ] )
def test_a_switched_off_server_this_job_cannot_switch_fails_naming_the_setting( tmp_path, configured, named ):
    made   = power( tmp_path, FakeService() ) if configured else None
    client = msp.PoweredClient( Disabled( "https://other-1.run.app" ), made, log=lambda line: None )
    with pytest.raises( msp.PowerError, match=f"`model server cloud run service` in lupin-app.ini {named}" ) as said:
        client.info()
    assert not isinstance( said.value, msp.ServerOff ) and "other-1.run.app" in str( said.value )
    with pytest.raises( RuntimeError, match="some other failure" ):
        client.embed( [ "a" ], "code", "document" )


def test_a_failure_on_the_service_this_job_switches_is_passed_on_unchanged( tmp_path ):
    client = msp.PoweredClient( Disabled(), power( tmp_path, FakeService( ON ) ) )
    with pytest.raises( RuntimeError, match="answered 503" ) as said:
        client.info()
    assert not isinstance( said.value, msp.PowerError )


def test_info_never_switches_the_server_on( tmp_path ):
    service = FakeService()
    client  = msp.PoweredClient( Embeds(), power( tmp_path, service ) )
    with pytest.raises( msp.ServerOff, match="switched off .* not slow" ):
        client.info()
    assert service.writes == []
    service.setting = ON
    assert "engines" in client.info()


def test_the_first_embed_switches_it_on_once( tmp_path ):
    service = FakeService()
    inner   = Embeds()
    client  = msp.PoweredClient( inner, power( tmp_path, service ) )
    client.embed( [ "a" ], "code", "document" )
    client.embed( [ "b" ], "code", "document" )
    assert service.writes == [ 1 ] and len( inner.calls ) == 2
    reads = service.reads
    assert "engines" in client.info() and service.reads == reads      # a holder does not ask again


# ── the setting, the watcher and the command line ───────────────────────────


def test_an_empty_setting_gives_no_power():
    assert msp.from_config( lambda: "" ) is None and msp.from_config( lambda: "  " ) is None


def test_the_named_service_and_folder_are_used( tmp_path, monkeypatch ):
    monkeypatch.setenv( "HOME", str( tmp_path ) )
    p = msp.from_config( lambda: "us-x/svc" )
    assert ( p.service.region, p.service.name, p.folder ) == ( "us-x", "svc", tmp_path / msp.FOLDER_REL )
    assert msp.from_config( lambda: "us-x/svc", folder="/x" ).folder.as_posix() == "/x"


@pytest.mark.parametrize( "value", [ "svc", "r//svc", "a/b/c", "r/" ] )
def test_a_misshaped_setting_is_refused( value ):
    with pytest.raises( msp.PowerError, match="region/service" ):
        msp.from_config( lambda: value )


def test_the_setting_is_read_from_the_ini( monkeypatch ):
    monkeypatch.setattr( librarian_tick, "read_value", lambda key: f"value of {key}" )
    assert msp.read_setting() == "value of model server cloud run service"
    monkeypatch.setattr( librarian_tick, "read_value", lambda key: None )
    assert msp.read_setting() == ""


def test_the_shipped_ini_names_the_service_and_the_splainer_explains_it():
    conf = pathlib.Path( __file__ ).parents[ 2 ] / "conf"
    assert "\nmodel server cloud run service            = us-central1/lupin-model-server\n" in ( conf / "lupin-app.ini" ).read_text()
    assert "\nmodel server cloud run service " in ( conf / "lupin-app-splainer.ini" ).read_text()


class Repairs:
    def __init__( self, failures ): self.failures, self.calls = failures, 0

    def repair( self ):
        self.calls += 1
        if self.calls <= self.failures: raise msp.PowerError( "no" )
        return "done"

    def pending( self ): return False


def test_the_watcher_waits_for_the_build_to_end_then_retries_a_failed_restore( monkeypatch, capsys ):
    lives, naps = [ "7", "7", None ], []
    monkeypatch.setattr( msp, "process_started", lambda pid: lives.pop( 0 ) )
    repairs = Repairs( 1 )
    assert msp.watch( repairs, "5", "7", sleep=naps.append ) == 0
    assert naps == [ msp.WATCH_PAUSE, msp.WATCH_PAUSE, msp.REPAIR_PAUSE ] and repairs.calls == 2
    assert "may still be on and billed" in capsys.readouterr().out


def test_the_watcher_gives_up_after_its_tries():
    assert msp.watch( Repairs( 99 ), "999999999", "1", sleep=lambda s: None ) == 1


def test_the_command_line_repairs_watches_and_refuses( tmp_path, capsys, monkeypatch ):
    folder = [ "--folder", str( tmp_path / "f" ) ]
    assert msp.main( folder, read=lambda: "r/svc" ) == 0 and "nothing to repair" in capsys.readouterr().out
    assert msp.main( [ "--watch", "999999999", "1", "--service", "r/svc", *folder ], read=lambda: pytest.fail( "--service wins" ) ) == 0
    monkeypatch.setattr( msp.Power, "repair", lambda self: "model server: switched off again" )
    assert msp.main( folder, read=lambda: "r/svc" ) == 0 and "switched off again" in capsys.readouterr().out
    assert msp.main( [], read=lambda: "" ) == 1 and "is not set" in capsys.readouterr().err


# ── a killed build, with real processes and a stand-in gcloud ───────────────

STAND_IN = '''#!/usr/bin/env python3
import json, pathlib, sys
store = pathlib.Path( __file__ ).with_name( "count" )
if sys.argv[ 3 ] == "describe":
    print( json.dumps( { "metadata": { "annotations": { "run.googleapis.com/scalingMode": "manual", "run.googleapis.com/manualInstanceCount": store.read_text() } } } ) )
else:
    store.write_text( [ a for a in sys.argv if a.startswith( "--scaling=" ) ][ 0 ].split( "=" )[ 1 ] )
'''

BUILD = '''
import sys, time
from cosa.repo.symindex import model_server_power as msp
msp.from_config( lambda: "r/svc", folder=sys.argv[ 1 ] ).acquire( lambda: None )
print( "on", flush=True )
time.sleep( 120 )
'''


@pytest.mark.parametrize( "how", [ signal.SIGKILL, signal.SIGTERM ] )
def test_a_killed_build_is_switched_off_by_its_watcher( tmp_path, how ):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ( bin_dir / "gcloud" ).write_text( STAND_IN )
    ( bin_dir / "gcloud" ).chmod( 0o755 )
    ( bin_dir / "count" ).write_text( "0" )
    env   = { **os.environ, "PATH": f"{bin_dir}:{os.environ[ 'PATH' ]}", "PYTHONPATH": os.pathsep.join( p for p in sys.path if p ) }
    build = subprocess.Popen( [ sys.executable, "-c", BUILD, str( tmp_path / "power" ) ], env=env, stdout=subprocess.PIPE, text=True, start_new_session=True )
    try:
        for line in build.stdout:
            if line.strip() == "on": break
        assert ( bin_dir / "count" ).read_text() == "1"
        os.killpg( build.pid, how )                                    # the whole group, as a job timeout does
        build.wait()
        deadline = time.monotonic() + 45
        while ( bin_dir / "count" ).read_text() != "0" and time.monotonic() < deadline: time.sleep( 0.5 )
        assert ( bin_dir / "count" ).read_text() == "0"
    finally:
        build.kill()


# ── the refresh job ─────────────────────────────────────────────────────────


def refresh( world, tmp_path, service, client=None, enabled=True ):
    made = power( tmp_path, service )
    rc, out, err = run_main( world, [ "--force" ], client=client or Embeds(), enabled_fn=lambda: enabled,
                             writer_factory=lambda a: answering_writer( [] ), power_factory=lambda log: made, counts_fn=lambda: {} )
    return rc, out


@pytest.fixture
def small_world( world, monkeypatch ):
    from cosa.repo.symindex import vector_refresh as vr
    real_dir = vr.sp.candidate_dir
    monkeypatch.setattr( vr.sp, "candidate_dir", lambda kind, data, config, environ: real_dir( kind, data, ConfigFor(), {} ) )
    monkeypatch.setattr( vr, "write_status", lambda *a, **k: None )
    return world


def test_a_refresh_with_work_switches_on_and_back_and_one_without_never_switches_on( small_world, tmp_path ):
    service = FakeService()
    assert refresh( small_world, tmp_path, service )[ 0 ] == 0
    assert service.writes == [ 1, 0 ]
    rc, out = refresh( small_world, tmp_path, service )
    assert rc == 0 and '"outcome": "fresh"' in out and service.writes == [ 1, 0 ]


def test_an_index_change_with_no_new_text_rebuilds_without_switching_on( small_world, tmp_path ):
    service = FakeService()
    refresh( small_world, tmp_path, service )
    small_world[ "header" ][ "manifest" ] = { "m.py": [ 9, 9 ] }
    client  = Embeds()
    rc, out = refresh( small_world, tmp_path, service, client=client )
    assert rc == 0 and '"outcome": "built"' in out and client.calls == [] and service.writes == [ 1, 0 ]


def test_a_server_that_was_on_stays_on_through_a_build( small_world, tmp_path ):
    service = FakeService( ON )
    assert refresh( small_world, tmp_path, service )[ 0 ] == 0 and service.writes == []


def test_a_failed_build_still_switches_off( small_world, tmp_path ):
    class Breaks( Embeds ):
        def embed( self, texts, content_type, role ): raise ValueError( "the embed broke" )

    service = FakeService()
    rc, out = refresh( small_world, tmp_path, service, client=Breaks() )
    assert rc == 1 and "the embed broke" in out and service.writes == [ 1, 0 ]


def test_an_account_that_may_not_switch_on_fails_the_job_by_name( small_world, tmp_path ):
    rc, out = refresh( small_world, tmp_path, FakeService( refuse="this account may not update the Cloud Run service svc" ) )
    assert rc == 1 and "may not update the Cloud Run service svc" in out


def test_a_restore_that_fails_turns_a_good_build_into_a_failed_job( small_world, tmp_path ):
    rc, out = refresh( small_world, tmp_path, FakeService( stuck=True ) )
    assert rc == 1 and '"model_server": "the model server is still on' in out


def test_a_switched_off_job_still_repairs_what_a_dead_build_left( small_world, tmp_path ):
    service = FakeService( ON )
    hold_for( power( tmp_path, service ), "999999999" )
    refresh( small_world, tmp_path, service, enabled=False )
    assert service.writes == [ 0 ]


def test_a_misshaped_setting_fails_the_job( world ):
    rc, _, err = run_main( world, [], power_factory=lambda log: msp.from_config( lambda: "nonsense" ) )
    assert rc == 1 and "region/service" in err


# ── the build and the status check ──────────────────────────────────────────


def built( tmp_path ):
    entries = [ tvb.entry( "a", "pa", doc="Does a." ), tvb.entry( "b", "pb", doc="Does b." ) ]
    vb.build_vectors( entries, {}, tvb.FakeClient(), tmp_path / "old", pause_seconds=0, sleep=lambda s: None )
    return entries, vs.load_vectors( tmp_path / "old" )


class Off( tvb.FakeClient ):
    def info( self ): raise msp.ServerOff( "off" )


def test_dropping_a_row_with_the_server_off_keeps_the_old_engines_and_embeds_nothing( tmp_path ):
    entries, live = built( tmp_path )
    client = Off()
    kept   = vb.build_vectors( entries[ :1 ], {}, client, tmp_path / "new", pause_seconds=0, sleep=lambda s: None, reuse=live )
    assert client.calls == [] and kept[ "rows" ] == 1
    for key in ( "engines", "device_class", "libraries" ): assert kept[ key ] == live.manifest[ key ]
    new = vs.load_vectors( tmp_path / "new" )
    assert np.array_equal( new.matrices[ "code" ][ 0 ], live.matrices[ "code" ][ 0 ] )


def test_a_changed_text_embeds_and_an_answering_server_is_still_checked( tmp_path ):
    entries, live = built( tmp_path )
    changed = [ entries[ 0 ], tvb.entry( "b", "pb", doc="Does something else." ) ]
    client  = tvb.FakeClient()
    vb.build_vectors( changed, {}, client, tmp_path / "n1", pause_seconds=0, sleep=lambda s: None, reuse=live )
    assert len( client.calls ) == 4
    drifted = tvb.FakeClient( revision="rev2" )
    assert vb.build_vectors( entries, {}, drifted, tmp_path / "n2", pause_seconds=0, sleep=lambda s: None, reuse=live )[ "engines" ][ "code" ][ "revision" ] == "rev2"
    assert any( len( c[ 2 ] ) == 2 for c in drifted.calls )              # every row embedded again


def test_a_client_with_no_setting_holds_nothing_and_repairs_nothing( monkeypatch ):
    monkeypatch.setattr( msp, "from_config", lambda log: None )
    client = msp.wrap( Embeds() )
    assert client.power is None
    client.embed( [ "a" ], "code", "document" )
    msp.finish( client )
    msp.finish( Embeds() )
    assert msp.repair( client ) is None and msp.repair( Embeds() ) is None


def test_wrap_takes_the_configured_power_and_repair_uses_it( monkeypatch, tmp_path ):
    made = power( tmp_path, FakeService( ON ) )
    monkeypatch.setattr( msp, "from_config", lambda log: made )
    client = msp.wrap( Embeds() )
    hold_for( made, "999999999" )
    assert msp.repair( client ) is None and made.service.writes == [ 0 ]
    made.service.stuck, made.service.setting = True, ON
    hold_for( made, "999999999" )
    assert "still on" in msp.repair( client, log=lambda line: None )


def test_the_status_check_never_switches_on( monkeypatch ):
    seen, made = {}, []
    monkeypatch.setattr( vector_status.vr, "check_fresh", lambda *a: seen.update( client=a[ 4 ] ) or ( True, "fresh" ) )
    monkeypatch.setattr( vector_status.fr, "read_build_info", lambda live: { "built_at": "2000-01-01T00:00:00+00:00", "index_manifest": "x" } )
    monkeypatch.setattr( vector_status.msp, "wrap", lambda client: made.append( client ) or "wrapped" )
    monkeypatch.setattr( vector_status, "data_dir", lambda root: pathlib.Path( "/nonexistent" ) )
    monkeypatch.setattr( vector_status.sp, "candidate_dir", lambda *a: pathlib.Path( "/nonexistent" ) )
    monkeypatch.setattr( vector_status.vr, "refresh_dir", lambda root: "/nonexistent" )
    monkeypatch.setattr( vector_status.vr, "missing_purpose_lines", lambda *a: 0 )
    monkeypatch.setattr( vector_status.sx_build, "current_generation", lambda out: "gen" )
    monkeypatch.setattr( vector_status.sx_build, "read_header", lambda gen: {} )
    monkeypatch.setattr( vector_status.sx_build, "read_searchable", lambda gen: [] )
    monkeypatch.setattr( vector_status.fr, "index_manifest", lambda header: "x" )
    vector_status.compute( ".", NOON.astimezone(), stale_hours=1, environ={}, screen=object() )
    assert len( made ) == 1 and seen[ "client" ] == "wrapped"


# ── the duplicate check ─────────────────────────────────────────────────────


def defs( *texts ): return [ { "id": f"d{n}", "text": t } for n, t in enumerate( texts ) ]


def powered( tmp_path, service ):
    inner = Embeds()
    return msp.PoweredClient( inner, power( tmp_path, service ) ), inner


def test_cached_bodies_never_switch_on_and_a_new_body_does( tmp_path ):
    cache   = tmp_path / "vectors"
    service = FakeService()
    client, _ = powered( tmp_path, service )
    body_vectors.ensure_vectors( defs( "one", "two" ), client, cache, 100 )
    msp.finish( client )
    assert service.writes == [ 1, 0 ]
    again, quiet = powered( tmp_path, service )
    out = body_vectors.ensure_vectors( defs( "two" ), again, cache, 100 )
    msp.finish( again )
    assert out[ "embedded" ] == 0 and quiet.calls == [] and service.writes == [ 1, 0 ]
    more, _ = powered( tmp_path, service )
    assert body_vectors.ensure_vectors( defs( "two", "three" ), more, cache, 100 )[ "embedded" ] == 1
    msp.finish( more )
    assert service.writes == [ 1, 0, 1, 0 ]


def test_no_cache_folder_at_all_holds_nothing( tmp_path ):
    assert body_vectors._folder_holding( tmp_path / "absent", [ "s" ] ) is None


def wiring( client, tmp_path ):
    return { "client": client, "cache_dir": tmp_path / "v", "scrub": [], "structural_pairs": None, "backend": None, "ledger": None, "parallel": 1 }


@pytest.mark.parametrize( "breaks", [ False, True ] )
def test_the_duplicate_pipeline_switches_back_before_judging_and_after_a_failure( tmp_path, monkeypatch, breaks ):
    service = FakeService()
    client, _ = powered( tmp_path, service )

    class Stop( Exception ): pass

    def ensure( all_defs, c, cache_dir, body_chars ):
        c.switch_on()
        if breaks: raise Stop( "embed broke" )
        return { "vectors": {} }

    def after( *a, **k ):
        assert service.writes == [ 1, 0 ]                             # the server is already back when candidates and the judge run
        raise Stop( "reached" )

    monkeypatch.setattr( body_vectors, "ensure_vectors", ensure )
    monkeypatch.setattr( pipeline.candidates, "build_pool", after )
    monkeypatch.setattr( pipeline.blind, "breaching_ids", lambda *a: [] )
    with pytest.raises( Stop, match="embed broke" if breaks else "reached" ):
        pipeline.judge_all( [], [], { "body_chars": 10 }, { **wiring( client, tmp_path ), "structural_pairs": None }, 0 )
    assert service.writes == [ 1, 0 ]


def test_the_duplicate_check_prerequisite_accepts_a_switched_off_model_server( tmp_path ):
    client, _ = powered( tmp_path, FakeService() )
    assert daily.failed_prerequisite( client, "/bin/x", lambda: None, lambda path: "1.0" ) is None
    broken, _ = powered( tmp_path, FakeService() )
    broken.power.service.read = lambda: ( _ for _ in () ).throw( msp.PowerError( "no gcloud" ) )
    assert daily.failed_prerequisite( broken, "/bin/x", lambda: None, lambda path: "1.0" )[ "prerequisite" ] == daily.PREREQ_EMBEDDINGS


def test_the_duplicate_checks_live_client_is_the_switching_one( monkeypatch, tmp_path ):
    monkeypatch.setattr( daily.msp, "from_config", lambda log: None )
    monkeypatch.setattr( daily.proof_cli, "base_wiring", lambda cache, pairs, parallel, client, root=None:
                         { "client": client, "backend": None, "data_dir": str( tmp_path ), "frozen_path": None, "live": None } )
    assert isinstance( daily.live_parts()[ "client" ], msp.PoweredClient )
