"""
The close script for world-readable secret files, run against stub commands.

The files are real temporary files, so their modes are real. No VM, container or access list is touched. Venue: :7999 (unit).
"""
import os
import signal as signals
import subprocess
import sys
from pathlib import Path

import pytest

ROOT   = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
SCRIPT = ROOT / "src/scripts/lib/reuse-seat-close.sh"

STUBS = {
    "id"      : '''echo "${STUB_UID:-0}"''',
    "getfacl" : '''echo "getfacl $*" >> "$STUB_RAN"; echo "# record"''',
    "setfacl" : '''echo "setfacl $*" >> "$STUB_RAN"; case "$1" in -m) : > "$STUB_DONE"; [ -z "${STUB_SIGNAL:-}" ] || kill -s "$STUB_SIGNAL" "$PPID"; exit "${STUB_SETFACL:-0}" ;; esac''',
    # The server and a run container read everything, until the rights are changed and a test says one is lost.
    "docker"  : '''echo "docker $*" >> "$STUB_RAN"
case "$*" in
    "exec "*" id -u") echo 1001; exit "${STUB_NO_SERVER:-0}" ;;
    "exec "*) who=server; path="${*: -1}" ;;
    "run "*) who=run; path="$*" ;;
esac
[ "${STUB_BLIND:-}" != "$who" ] || exit 1
[ "$who" != run ] || [ -z "${STUB_UNREADABLE:-}" ] || case "$path" in *"$STUB_UNREADABLE"*) exit 1 ;; esac
[ ! -e "$STUB_DONE" ] || [ "${STUB_LOSES:-}" != "$who" ] || case "$path" in *model-key*) exit 1 ;; esac''',
}


# bash cannot trap a signal that was ignored when it started, and a child inherits what its parent ignores. So the script is
# started with the default for each signal a test sends, whatever launched the test run (nohup, a background job).
DEFAULT_SIGNALS_THEN_BASH = ( "import os, signal, sys; "
                              "[ signal.signal( n, signal.SIG_DFL ) for n in ( signal.SIGHUP, signal.SIGINT, signal.SIGTERM ) ]; "
                              "os.execvp( 'bash', [ 'bash', *sys.argv[ 1: ] ] )" )


@pytest.fixture
def vm( tmp_path ):
    """A checkout with world-readable keys and env files, an admin home and the run settings."""
    for name, body in STUBS.items():
        ( tmp_path / name ).write_text( f"#!/bin/bash\n{body}\n" ); ( tmp_path / name ).chmod( 0o755 )
    checkout, admin, experiment, ran = tmp_path / "checkout", tmp_path / "admin", tmp_path / "exp", tmp_path / "ran.log"
    keys = checkout / "src/conf/keys"
    keys.mkdir( parents=True ); admin.mkdir(); experiment.mkdir(); ran.write_text( "" )
    secrets = [ keys / "model-key", keys / "voice-key", checkout / ".env", checkout / "cloud-gpu.env" ]
    for path in secrets: path.write_text( "secret" ); path.chmod( 0o644 )
    keys.chmod( 0o755 ); admin.chmod( 0o755 )
    ( experiment / "run-container.env" ).write_text(
        f'LUPIN_REUSE_RUN_USER="1005:1006"\nLUPIN_REUSE_RUN_IMAGE="img:1"\nLUPIN_REUSE_RUN_MOUNTS="{keys}/model-key:/var/lupin/src/conf/keys/model-key:ro"\n' )

    def run( *args, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "STUB_RAN": str( ran ), "STUB_DONE": str( tmp_path / "changed" ),
                "LUPIN_VM_EXPERIMENT_DIR": str( experiment ), **extra }
        return subprocess.run( [ sys.executable, "-c", DEFAULT_SIGNALS_THEN_BASH, str( SCRIPT ), *( args or ( str( checkout ), str( admin ) ) ) ],
                               capture_output=True, text=True, env=env, timeout=60 )

    run.checkout, run.admin, run.keys, run.ran, run.secrets, run.experiment = checkout, admin, keys, ran, secrets, experiment
    return run


def others( path ):
    return path.stat().st_mode & 0o007


def lines( vm, prefix ):
    return [ line for line in vm.ran.read_text().splitlines() if line.startswith( prefix ) ]


def test_the_rights_are_recorded_granted_to_each_uid_and_taken_from_others( vm ):
    done = vm()
    assert done.returncode == 0 and "SECRET_FILES_CLOSED 4" in done.stdout, done.stdout + done.stderr
    assert [ others( path ) for path in ( *vm.secrets, vm.keys, vm.admin ) ] == [ 0 ] * 6
    records = list( vm.admin.glob( "seat-rights-before-*.facl" ) )
    assert len( records ) == 1 and records[ 0 ].read_text() == "# record\n" and f"RECORDED {records[ 0 ]}" in done.stdout
    uid = vm.admin.stat().st_uid
    assert lines( vm, "setfacl" ) == [ f"setfacl -m u:{uid}:rx,u:1001:rx,u:1005:rx {vm.keys}",
                                       f"setfacl -m u:{uid}:r,u:1001:r,u:1005:r " + " ".join( str( path ) for path in vm.secrets ) ]
    ran = vm.ran.read_text().splitlines()
    assert ran.index( lines( vm, "getfacl" )[ 0 ] ) < ran.index( lines( vm, "setfacl" )[ 0 ] )
    checked = f"docker run --rm --user 1005:1006 -v {vm.keys}/model-key:/probe:ro img:1 test -r /probe"
    assert lines( vm, "docker run" ) == [ checked, checked ]
    assert len( [ line for line in lines( vm, "docker exec" ) if " test -r /var/lupin/" in line ] ) == 8


@pytest.mark.parametrize( "who, why", [ ( "server", "the server cannot read" ), ( "run", "a run container cannot read" ) ] )
def test_a_reader_that_loses_a_key_gets_the_old_rights_back( vm, who, why ):
    done = vm( STUB_LOSES=who )
    assert done.returncode == 3 and why in done.stderr and "model-key" in done.stderr, done.stderr
    record = next( vm.admin.glob( "seat-rights-before-*.facl" ) )
    assert lines( vm, "setfacl" )[ -1 ] == f"setfacl --restore={record}" and f"RESTORED from {record}" in done.stderr
    assert "SECRET_FILES_CLOSED" not in done.stdout


@pytest.mark.parametrize( "signal, code", [ ( "HUP", 129 ), ( "INT", 130 ), ( "TERM", 143 ) ] )
def test_a_session_that_is_cut_off_half_way_gets_the_old_rights_back( vm, signal, code ):
    done = vm( STUB_SIGNAL=signal )
    assert done.returncode == code, done.stderr
    assert lines( vm, "setfacl" )[ -1 ].startswith( "setfacl --restore=" ) and "SECRET_FILES_CLOSED" not in done.stdout


@pytest.mark.parametrize( "signal, code", [ ( "HUP", 129 ), ( "INT", 130 ), ( "TERM", 143 ) ] )
def test_a_cut_off_session_is_restored_even_when_the_test_run_ignores_that_signal( vm, signal, code ):
    """A run started with nohup or in the background ignores a signal, and a child inherits that.

    The script is still started with the default for it.
    """
    number = getattr( signals, f"SIG{signal}" )
    before = signals.signal( number, signals.SIG_IGN )
    try:
        done = vm( STUB_SIGNAL=signal )
    finally:
        signals.signal( number, before )
    assert done.returncode == code, done.stderr
    assert lines( vm, "setfacl" )[ -1 ].startswith( "setfacl --restore=" ) and "SECRET_FILES_CLOSED" not in done.stdout


def test_the_first_record_of_the_rights_is_never_written_over( vm ):
    assert vm().returncode == 0
    original = vm.admin / "seat-rights-original.facl"
    assert original.read_text() == "# record\n"
    original.write_text( "the first one\n" )
    assert vm().returncode == 0
    assert original.read_text() == "the first one\n"


def test_a_checked_change_is_not_undone( vm ):
    assert vm().returncode == 0
    assert not [ line for line in lines( vm, "setfacl" ) if "--restore" in line ]


def test_a_mounted_key_a_run_container_cannot_read_stops_it_before_any_change( vm ):
    ( vm.experiment / "run-container.env" ).write_text(
        ( vm.experiment / "run-container.env" ).read_text().replace( ':ro"', f':ro;{vm.keys}/voice-key:/var/lupin/src/conf/keys/voice-key:ro"' ) )
    done = vm( STUB_UNREADABLE="voice-key" )
    assert done.returncode == 3 and f"a run container cannot read {vm.keys}/voice-key now" in done.stderr, done.stderr
    assert not lines( vm, "setfacl" )


def test_a_change_that_fails_half_way_gets_the_old_rights_back( vm ):
    done = vm( STUB_SETFACL="1" )
    assert done.returncode != 0 and lines( vm, "setfacl" )[ -1 ].startswith( "setfacl --restore=" ), done.stderr
    assert others( vm.secrets[ 0 ] ) == 4


@pytest.mark.parametrize( "extra, why", [
    ( { "STUB_UID": "1000" }, "run this as root" ),
    ( { "STUB_NO_SERVER": "1" }, "cannot ask lupin-rest-cloud-gpu for its uid" ),
    ( { "STUB_BLIND": "server" }, "would prove nothing" ),
    ( { "STUB_BLIND": "run" }, "would prove nothing" ),
] )
def test_a_run_that_could_not_be_checked_changes_nothing( vm, extra, why ):
    done = vm( **extra )
    assert done.returncode == 3 and why in done.stderr, done.stderr
    assert not lines( vm, "setfacl" ) and others( vm.secrets[ 0 ] ) == 4


@pytest.mark.parametrize( "gone, why", [ ( "args", "no /src/conf/keys" ), ( "home", "no admin home" ), ( "settings", "run harness-provision first" ), ( "names", "names no run user" ) ] )
def test_a_missing_input_changes_nothing( vm, gone, why ):
    args = ()
    if gone == "args": args = ( "", "" )
    if gone == "home": args = ( str( vm.checkout ), "/no/such/home" )
    if gone == "settings": ( vm.experiment / "run-container.env" ).unlink()
    if gone == "names": ( vm.experiment / "run-container.env" ).write_text( "" )
    done = vm( *args )
    assert done.returncode == 3 and why in done.stderr, done.stderr
    assert not lines( vm, "setfacl" )
