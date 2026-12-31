"""
The watcher's install script against stub commands, and the copy it makes run by itself.

Nothing is installed on this machine. Venue: :7999 (unit).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from lupin_mcp.reuse_harness import host_watcher

ROOT    = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
INSTALL = ROOT / "src/scripts/lib/reuse-harness-watcher-install.sh"

STUBS = {
    "id"       : '''case "$*" in "-u") echo "${STUB_UID:-0}" ;; "-u "*) [ "$2" != "${STUB_MISSING:-none}" ] && echo 1500 ;; esac''',
    "install"  : '''echo "install $*" >> "$STUB_RAN"
if [ "$1" = -d ]; then shift; while [ $# -gt 0 ]; do case "$1" in -o|-g|-m) shift 2 ;; *) mkdir -p "$1"; shift ;; esac; done
else cp "${@: -2:1}" "${@: -1}"; fi''',
    "loginctl" : '''echo "loginctl $*" >> "$STUB_RAN"''',
    "runuser"  : '''echo "runuser $*" >> "$STUB_RAN"''',
}


@pytest.fixture
def host( tmp_path ):
    """Stub commands and folders in place of the system's."""
    for name, body in STUBS.items():
        ( tmp_path / name ).write_text( f"#!/bin/bash\n{body}\n" ); ( tmp_path / name ).chmod( 0o755 )
    ( tmp_path / "experiment/lupin" ).mkdir( parents=True )
    env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "STUB_RAN": str( tmp_path / "ran.log" ), "LUPIN_VM_EXPERIMENT_DIR": str( tmp_path / "experiment" ),
            "LUPIN_VM_BRIDGE_DIR": str( tmp_path / "bridge" ), "LUPIN_SEAT_LIB_DIR": str( tmp_path / "lib" ), "LUPIN_WATCHER_UNIT": str( tmp_path / "unit.service" ) }

    def run( *args, **extra ):
        return subprocess.run( [ "bash", str( INSTALL ), *args ], capture_output=True, text=True, env={ **env, **extra }, timeout=60 )

    run.tmp = tmp_path
    return run


def test_the_code_the_settings_the_folders_and_the_service_are_installed( host ):
    done = host( "admin_user", "claude-opus-5-5,claude-opus-5-6[1m]" )
    lib  = host.tmp / "lib/watcher"
    assert done.returncode == 0, done.stderr
    config = host_watcher.load_config( str( lib / "config.json" ) )
    assert config == { "experiment_dir" : f"{host.tmp}/experiment", "bridge_dir" : f"{host.tmp}/bridge", "hold_dir" : f"{host.tmp}/experiment/HOLD.d",
                       "workflow_stamp" : "/mnt/lupin-data/planning-is-prompting.source-ref", "sheet_freeze" : "F1", "stop_seconds" : 900,
                       "models" : [ "claude-opus-5-5", "claude-opus-5-6[1m]" ] }
    assert ( lib / "lupin_mcp/reuse_harness/unit_start.py" ).read_bytes() == ( ROOT / "src/lupin_mcp/reuse_harness/unit_start.py" ).read_bytes()
    assert ( lib / "lupin_mcp/__init__.py" ).read_text() == ""
    unit = ( host.tmp / "unit.service" ).read_text().splitlines()
    assert f"WorkingDirectory={lib}" in unit and "ConditionUser=admin_user" in unit
    assert f"ExecStart=/usr/bin/python3 -s -B -m lupin_mcp.reuse_harness.host_watcher --config {lib}/config.json" in unit
    ran = ( host.tmp / "ran.log" ).read_text().splitlines()
    assert f"install -d -o admin_user -g 1001 -m 770 {host.tmp}/bridge/requests" in ran
    assert f"install -d -o admin_user -m 755 {host.tmp}/bridge {host.tmp}/bridge/status" in ran
    assert ran.index( "loginctl enable-linger admin_user" ) < len( ran ) - 3
    assert [ line.split( "systemctl --user " )[ 1 ] for line in ran if line.startswith( "runuser" ) ] == [
        "daemon-reload", "enable reuse-harness-watcher.service", "restart reuse-harness-watcher.service" ]


def test_the_copy_runs_without_the_repository( host ):
    assert host( "admin_user", "m" ).returncode == 0
    lib  = host.tmp / "lib/watcher"
    done = subprocess.run( [ sys.executable, "-s", "-B", "-m", "lupin_mcp.reuse_harness.host_watcher", "--help" ],
                           capture_output=True, text=True, cwd=lib, env={ "PATH" : os.environ[ "PATH" ] }, timeout=60 )
    assert done.returncode == 0 and "--config" in done.stdout, done.stderr


@pytest.mark.parametrize( "args, extra, why", [
    ( (), {}, "account name" ), ( ( "a b", "m" ), {}, "account name" ), ( ( "admin_user", "m" ), { "STUB_UID" : "5" }, "as root" ),
    ( ( "root", "m" ), {}, "login user" ), ( ( "lupin-seat", "m" ), {}, "login user" ),
    ( ( "admin_user", "m" ), { "STUB_MISSING" : "admin_user" }, "no account" ), ( ( "admin_user", "" ), {}, "model ids" ),
    ( ( "admin_user", "m n" ), {}, "model ids" ), ( ( "admin_user", "m" ), { "LUPIN_VM_SHEET_FREEZE" : "x" }, "freeze point" ),
    ( ( "admin_user", "m" ), { "LUPIN_VM_STOP_SECONDS" : "0" }, "number of seconds" ),
    ( ( "admin_user", "m" ), { "LUPIN_VM_CONTAINER_GID" : "x" }, "group id" ),
    ( ( "admin_user", "m" ), { "LUPIN_VM_EXPERIMENT_DIR" : "/nowhere" }, "no clone" ) ] )
def test_a_wrong_argument_installs_nothing( host, args, extra, why ):
    done = host( *args, **extra )
    assert done.returncode == 3 and why in done.stderr, done.stderr
    assert not ( host.tmp / "lib" ).exists() and not ( host.tmp / "unit.service" ).exists()


def test_a_shared_folder_that_is_a_link_is_refused( host ):
    ( host.tmp / "elsewhere" ).mkdir()
    ( host.tmp / "bridge" ).symlink_to( host.tmp / "elsewhere" )
    done = host( "admin_user", "m" )
    assert done.returncode == 3 and "is a link" in done.stderr and os.listdir( host.tmp / "elsewhere" ) == []
