"""
Tests of lupin_mcp.vm_access: the test VM's environment, API key and IAP tunnel.

No test opens a real tunnel, calls gcloud or reaches a server.
"""
import io
import os
import pathlib
import signal
import socket
import subprocess

import pytest

from cosa.utils import process_group
from lupin_mcp import daily_test_promotion as dtp
from lupin_mcp import vm_access as va
from tests.helpers.vm_access_fakes import marked, runner_answering


# ── the script and its environment ──────────────────────────────────────────

def test_vm_env_takes_the_project_from_the_environment_and_the_script_from_lupin_root():
    environ     = { "LUPIN_GCP_PROJECT_ID": "proj", "LUPIN_ROOT": "/r", "OTHER": "kept" }
    script, env = va.vm_env( environ, "/ignored" )
    assert script == "/r/src/scripts/lupin-vm.sh"
    assert env == environ and env is not environ


def test_vm_env_reads_cloud_run_env_under_the_root_when_nothing_is_exported( tmp_path ):
    scripts = tmp_path / "src" / "scripts"
    scripts.mkdir( parents=True )
    ( scripts / "cloud-run.env" ).write_text( 'LUPIN_GCP_PROJECT_ID="from-file"\n' )
    script, env = va.vm_env( {}, str( tmp_path ) )
    assert script == str( scripts / "lupin-vm.sh" ) and env == { "LUPIN_GCP_PROJECT_ID": "from-file" }


def test_vm_env_with_no_root_at_all_uses_the_relative_script_path():
    assert va.vm_env( { "LUPIN_GCP_PROJECT_ID": "p" }, None )[ 0 ] == os.path.join( "src", "scripts", "lupin-vm.sh" )


def test_vm_env_refuses_when_the_project_is_nowhere( tmp_path ):
    with pytest.raises( va.VmAccessError, match="LUPIN_GCP_PROJECT_ID is not set and could not be read from" ):
        va.vm_env( {}, str( tmp_path ) )


# ── the VM key ──────────────────────────────────────────────────────────────

def test_the_vm_key_is_the_marked_first_line_of_the_vms_own_key_file_read_over_iap():
    runner = runner_answering( stdout=marked( "ck_live_vm" ) )
    assert va.vm_key( "/mnt/k file", "/r/src/scripts/lupin-vm.sh", { "LUPIN_GCP_PROJECT_ID": "p" }, runner ) == "ck_live_vm"
    assert runner.seen == [ [ "/r/src/scripts/lupin-vm.sh", "run", f"sed -n '1s/^/{va.KEY_MARK}/p' '/mnt/k file'" ] ]


@pytest.mark.parametrize( "runner, message", [
    ( runner_answering( returncode=1, stdout=marked( "ck_live_vm" ), stderr="Permission denied" ), "Permission denied" ),
    ( runner_answering( stdout="[lupin-vm] + gcloud ...\n" ),                                     "no value" ),
    ( runner_answering( stdout=marked( "  " ) ),                                                    "no value" ),
    ( runner_answering( raises=FileNotFoundError( "lupin-vm.sh" ) ),                                "lupin-vm.sh" ),
    ( runner_answering( raises=subprocess.TimeoutExpired( "lupin-vm.sh", 60 ) ),                    "timed out" ),
] )
def test_a_key_file_that_cannot_be_read_is_refused_naming_the_file_and_never_quoting_stdout( runner, message ):
    with pytest.raises( va.VmAccessError, match=f"VM key file /k: .*{message}" ) as caught: va.vm_key( "/k", "s", {}, runner )
    assert "ck_live_vm" not in str( caught.value )


# ── the tunnel ──────────────────────────────────────────────────────────────

def test_port_open_tells_a_listening_port_from_a_closed_one():
    server = socket.socket()
    server.bind( ( "127.0.0.1", 0 ) )
    server.listen( 1 )
    port = server.getsockname()[ 1 ]
    assert va.port_open( port ) is True
    server.close()
    assert va.port_open( port ) is False


class FakeProc:
    """A tunnel process: alive until told otherwise, with a pid and a stderr."""

    def __init__( self, exits_with=None, stderr="", wait_times_out=False ):
        """Ensures: holds how the process behaves."""
        self.pid, self.returncode, self.stderr = 4242, exits_with, io.StringIO( stderr )
        self.wait_times_out = wait_times_out

    def poll( self ):
        """Ensures: returns the exit code, or None while alive."""
        return self.returncode

    def wait( self, timeout ):
        """Ensures: returns at once, or times out when told to."""
        if self.wait_times_out: raise subprocess.TimeoutExpired( "tunnel", timeout )
        return 0

    def terminate( self ):
        """Ensures: nothing; the group stop calls this only when the group cannot be signalled."""

    def kill( self ):
        """Ensures: nothing; the group stop calls this only when the group cannot be signalled."""


def own_group( pid ):
    """Ensures: a getpgid stand-in: the tunnel leads its own group, so the group id is its pid."""
    return pid


def tunnel_parts( proc, ready_after=1, busy=False ):
    """Ensures: returns ( popen, ready, kills, started ); the port opens after ready_after polls."""
    started, kills, polls = [], [], { "n": 0 }
    def popen( argv, **kwargs ):
        """Ensures: records the argv and keyword arguments and returns proc."""
        started.append( ( argv, kwargs ) )
        return proc
    def ready( port ):
        """Ensures: reports busy before the start, then open after ready_after polls."""
        if not started: return busy
        polls[ "n" ] += 1
        return ready_after is not None and polls[ "n" ] > ready_after
    def killpg( pid, sig ):
        """Ensures: records the signal sent to the group."""
        kills.append( ( pid, sig ) )
    return popen, ready, kills, started


def test_the_tunnel_starts_the_script_in_its_own_group_waits_for_the_port_and_stops_the_group():
    proc = FakeProc()
    popen, ready, kills, started = tunnel_parts( proc, ready_after=2 )
    with va.open_tunnel( 18799, "/r/src/scripts/lupin-vm.sh", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ):
        assert kills == [], "the group must still be alive inside the block"
    argv, kwargs = started[ 0 ]
    assert argv == [ "/r/src/scripts/lupin-vm.sh", "tunnel", "18799", "7999" ]
    assert kwargs[ "start_new_session" ] is True and kwargs[ "env" ] is None
    assert kills == [ ( 4242, signal.SIGTERM ) ]


def killpg_of( kills ):
    """Ensures: a killpg stand-in that records into kills."""
    return lambda pid, sig: kills.append( ( pid, sig ) )


def test_a_port_already_in_use_is_refused_before_anything_starts():
    popen, ready, kills, started = tunnel_parts( FakeProc(), busy=True )
    with pytest.raises( va.VmAccessError, match="already in use" ):
        with va.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert started == [] and kills == []


def test_a_tunnel_that_exits_is_refused_with_its_message_and_the_group_is_still_stopped():
    proc = FakeProc( exits_with=1, stderr="ERROR: 4003 failed to connect to backend\n" )
    popen, ready, kills, _ = tunnel_parts( proc, ready_after=None )
    with pytest.raises( va.VmAccessError, match="exited with 1: ERROR: 4003" ):
        with va.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert kills == [ ( 4242, signal.SIGTERM ) ]


def test_a_tunnel_that_never_opens_is_refused_after_the_timeout():
    popen, ready, kills, _ = tunnel_parts( FakeProc(), ready_after=None )
    slept = []
    with pytest.raises( va.VmAccessError, match="within 3s" ):
        with va.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=slept.append, timeout=3, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert slept == [ 1, 1, 1 ] and kills == [ ( 4242, signal.SIGTERM ) ]


def test_an_error_inside_the_block_still_stops_the_group():
    popen, ready, kills, _ = tunnel_parts( FakeProc() )
    with pytest.raises( RuntimeError, match="boom" ):
        with va.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): raise RuntimeError( "boom" )
    assert kills == [ ( 4242, signal.SIGTERM ) ]


def test_the_tunnel_stops_its_group_through_the_shared_helper_with_the_os_defaults():
    import inspect
    assert va.stop_process_group is process_group.stop_process_group and not hasattr( va, "stop_group" )
    parameters = inspect.signature( va.open_tunnel ).parameters
    assert parameters[ "killpg" ].default is os.killpg and parameters[ "getpgid" ].default is os.getpgid


def test_port_open_is_the_negation_of_the_shared_port_probe( monkeypatch ):
    asked = []
    monkeypatch.setattr( va, "port_is_free", lambda port: asked.append( port ) or False )
    assert va.port_open( 18799 ) is True and asked == [ 18799 ]


def test_the_tunnel_hands_its_environment_to_the_script():
    popen, ready, kills, started = tunnel_parts( FakeProc() )
    with va.open_tunnel( 18799, "s", { "LUPIN_GCP_PROJECT_ID": "p" }, popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert started[ 0 ][ 1 ][ "env" ] == { "LUPIN_GCP_PROJECT_ID": "p" }


@pytest.mark.parametrize( "word, expected", [ ( "RUNNING", "RUNNING" ), ( "suspended", "SUSPENDED" ), ( "", None ) ] )
def test_vm_state_reads_the_status_through_the_real_vm_script( tmp_path, word, expected ):
    gcloud = tmp_path / "gcloud"
    gcloud.write_text( f"#!/bin/bash\necho {word}\n" )
    gcloud.chmod( 0o755 )
    script = os.path.join( os.environ[ "LUPIN_ROOT" ], "src/scripts/lupin-vm.sh" )
    env    = { "PATH": f"{tmp_path}:/usr/bin:/bin", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "fake-project" }
    assert va.vm_state( script, env ) == expected


@pytest.mark.parametrize( "runner", [ runner_answering( returncode=1, stdout="RUNNING" ), runner_answering(),
                                      runner_answering( raises=OSError( "no script" ) ),
                                      runner_answering( raises=subprocess.TimeoutExpired( "vm.sh", 60 ) ) ] )
def test_vm_state_is_none_when_the_state_cannot_be_read( runner ):
    assert va.vm_state( "vm.sh", { }, runner ) is None


# ── the one vm-status parser ────────────────────────────────────────────────

# stdout of a real `lupin-vm.sh vm-status` on 2026-12-08, with the project id replaced and nothing else
REAL_OUTPUT = ( pathlib.Path( __file__ ).parent.parent / "fixtures" / "vm-status-running-2026.12.08.txt" ).read_text( encoding="utf-8" )
LOG_ONLY    = REAL_OUTPUT.splitlines( keepends=True )[ 0 ]          # the script's echo of its command, with no status after it


@pytest.mark.parametrize( "returncode, stdout, expected", [ ( 0, REAL_OUTPUT, "RUNNING" ), ( 0, REAL_OUTPUT.replace( "RUNNING", "suspended" ), "SUSPENDED" ),
                                                            ( 1, REAL_OUTPUT, None ), ( 0, LOG_ONLY, None ), ( 0, "", None ) ],
                          ids=[ "running", "lower-case", "failed-call", "echo-line-only", "empty" ] )
def test_the_vm_status_parser_and_both_its_readers_agree_on_real_output( returncode, stdout, expected ):
    promotion = dtp.Vm( "/r", lambda argv, timeout: ( returncode, stdout, "" ) )
    promotion.record = lambda *args: None
    assert va.parse_vm_state( returncode, stdout ) == expected
    assert va.vm_state( "vm.sh", { }, runner_answering( returncode=returncode, stdout=stdout ) ) == expected
    assert promotion.power() == expected


def test_a_status_call_with_no_status_word_is_recorded_as_failed():
    recorded  = [ ]
    promotion = dtp.Vm( "/r", lambda argv, timeout: ( 0, LOG_ONLY, "" ) )
    promotion.record = lambda *args: recorded.append( args[ 0 ] )
    assert promotion.power() is None and recorded == [ "status" ]
