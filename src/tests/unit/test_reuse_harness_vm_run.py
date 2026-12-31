"""
The harness-run and harness-cleanup verbs of lupin-vm.sh.

gcloud and systemd-run are stubs on the path. The gcloud stub runs the remote command in a shell, and the
systemd-run stub records its arguments. The driver's own parser then reads what the unit would be given.
Venue: :7999 (unit).
"""
import os
import subprocess
from pathlib import Path

import pytest

from lupin_mcp.reuse_harness import driver

ROOT   = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
SCRIPT = ROOT / "src" / "scripts" / "lupin-vm.sh"

GCLOUD = r'''#!/bin/bash
while [ $# -gt 0 ]; do [ "$1" = "--command" ] && { cmd="$2"; break; }; shift; done
exec bash -c "$cmd"
'''
SYSTEMCTL = '#!/bin/bash\n[ -z "${STUB_ACTIVE:-}" ] || echo "reuse-run-$STUB_ACTIVE.service loaded active running x"\n'
SYSTEMD_RUN = '#!/bin/bash\nprintf "%s\\n" "$@" > "$STUB_UNIT"\n'
DF = r'''#!/bin/bash
[ "${!#}" = / ] && free="${STUB_FREE_ROOT:-99}" || free="${STUB_FREE_EXPERIMENT:-99}"
printf 'Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/x 1 1 %s 1%% /x\n' $(( free * 1048576 ))
'''
CALLER = ( "--arm", "nothing", "--model-id", "m", "--frozen-sha", "abc", "--pilot", "--start-reds", "/a folder/reds.json" )


def run( tmp_path, *args, dry=False, verb="harness-run", **extra ):
    ( tmp_path / "vm" ).mkdir( exist_ok=True )
    ( tmp_path / "vm" / "lupin" ).mkdir( exist_ok=True )
    if not ( tmp_path / "vm" / "lupin" / "src" ).exists(): ( tmp_path / "vm" / "lupin" / "src" ).symlink_to( ROOT / "src" )
    for name, text in ( ( "gcloud", GCLOUD ), ( "systemd-run", SYSTEMD_RUN ), ( "systemctl", SYSTEMCTL ), ( "df", DF ) ):
        ( tmp_path / name ).write_text( text ); ( tmp_path / name ).chmod( 0o755 )
    env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x",
            "STUB_UNIT": str( tmp_path / "unit" ), "LUPIN_VM_EXPERIMENT_DIR": str( tmp_path / "vm" ),
            "LUPIN_VM_BRIDGE_DIR": str( tmp_path / "bridge" ), **extra }
    return subprocess.run( [ "bash", str( SCRIPT ), *( [ "--dry-run" ] if dry else [] ), verb, *args ],
                           capture_output=True, text=True, env=env, timeout=60 )


def test_the_unit_gets_the_callers_arguments_and_the_verbs_own( tmp_path ):
    done = run( tmp_path, "pair1-a", *CALLER, "--hold-dir", "/mine" )
    assert done.returncode == 0, done.stderr
    words = ( tmp_path / "unit" ).read_text().splitlines()
    clone = f"{tmp_path}/vm/lupin"
    assert "--unit=reuse-run-pair1-a" in words and f"--setenv=LUPIN_ROOT={clone}" in words
    args = driver.parse( words[ words.index( "lupin_mcp.reuse_harness" ) + 1: ] )
    assert [ word.rsplit( "/", 1 )[ 1 ] for word in words if word.startswith( "--property=EnvironmentFile=" ) ] == [ "variables.env", "run-container.env" ]
    assert ( args.run_id, args.arm, args.pilot, args.start_reds ) == ( "pair1-a", "nothing", True, "/a folder/reds.json" )
    assert ( args.repo_root, args.data_root ) == ( clone, f"{tmp_path}/vm/runs" )
    assert args.hold_dir == "/mnt/lupin-data/reuse-experiment/HOLD.d"
    assert args.workflow_stamp == "/mnt/lupin-data/planning-is-prompting.source-ref"
    assert args.sheet_config == f"{tmp_path}/vm/sheet-config.json"
    assert args.sheet_freeze == "F1"
    assert args.require_metadata_blocked is True and args.keep_hold_on_failure is True
    assert args.status_dir == f"{tmp_path}/vm/status" and os.path.isdir( args.status_dir )


def test_the_unit_is_stopped_so_that_the_harness_can_clean_up_and_a_cleanup_follows( tmp_path ):
    assert run( tmp_path, "pair1-a", *CALLER ).returncode == 0
    words = ( tmp_path / "unit" ).read_text().splitlines()
    assert { "--property=KillSignal=SIGINT", "--property=KillMode=mixed", "--property=TimeoutStopSec=900" } <= set( words )
    assert [ word for word in words if word.startswith( "--property=ExecStopPost=" ) ] == [
        f"--property=ExecStopPost={tmp_path}/vm/lupin/.venv/bin/python -m lupin_mcp.reuse_harness.cleanup --run-id pair1-a"
        f" --hold-dir /mnt/lupin-data/reuse-experiment/HOLD.d --status-dir {tmp_path}/vm/status" ]


def test_the_stop_limit_is_one_setting( tmp_path ):
    assert run( tmp_path, "pair1-a", *CALLER, LUPIN_VM_STOP_SECONDS="60" ).returncode == 0
    assert "--property=TimeoutStopSec=60" in ( tmp_path / "unit" ).read_text().splitlines()


@pytest.mark.parametrize( "limit", [ "0", "15min", "5; true" ] )
def test_a_stop_limit_that_is_not_seconds_is_refused( tmp_path, limit ):
    done = run( tmp_path, "pair1-a", *CALLER, LUPIN_VM_STOP_SECONDS=limit )
    assert done.returncode != 0 and "LUPIN_VM_STOP_SECONDS" in done.stderr and not ( tmp_path / "unit" ).exists()


def test_a_second_run_is_refused_while_a_hold_file_is_there( tmp_path ):
    folder = tmp_path / "HOLD.d"
    folder.mkdir()
    assert run( tmp_path, "pair1-a", *CALLER, LUPIN_VM_HOLD_DIR=str( folder ) ).returncode == 0
    ( tmp_path / "unit" ).unlink()
    ( folder / "first-run" ).write_text( "" )
    done = run( tmp_path, "pair1-a", *CALLER, LUPIN_VM_HOLD_DIR=str( folder ) )
    assert done.returncode != 0 and str( folder / "first-run" ) in done.stderr and not ( tmp_path / "unit" ).exists()


def test_a_hold_folder_that_cannot_be_read_refuses_the_run( tmp_path ):
    ( tmp_path / "HOLD.d" ).mkdir( mode=0o000 )
    done = run( tmp_path, "pair1-a", *CALLER, LUPIN_VM_HOLD_DIR=str( tmp_path / "HOLD.d" ) )
    ( tmp_path / "HOLD.d" ).chmod( 0o755 )
    assert done.returncode != 0 and "could not look for hold files" in done.stderr and not ( tmp_path / "unit" ).exists()


def test_the_cleanup_by_hand_runs_the_units_own_cleanup_with_the_units_settings( tmp_path ):
    assert run( tmp_path, "pair1-a", *CALLER ).returncode == 0
    unit = ( tmp_path / "unit" ).read_text().splitlines()
    assert run( tmp_path, "pair1-a", verb="harness-cleanup" ).returncode == 0
    words   = ( tmp_path / "unit" ).read_text().splitlines()
    command = next( word for word in unit if word.startswith( "--property=ExecStopPost=" ) ).split( "=", 2 )[ 2 ].split()
    assert words[ -len( command ): ] == command and "--unit=reuse-cleanup-pair1-a" in words and "--wait" in words
    shared = [ word for word in unit if word.startswith( ( "--property=EnvironmentFile=", "--working-directory=", "--setenv=" ) ) ]
    assert len( shared ) == 5 and [ word for word in words if word in shared ] == shared


@pytest.mark.parametrize( "args, why", [ ( (), "harness-cleanup needs" ), ( ( "a", "b" ), "harness-cleanup needs" ), ( ( "a;b", ), "needs a run id" ) ] )
def test_a_cleanup_of_anything_but_one_run_id_is_refused( tmp_path, args, why ):
    done = run( tmp_path, *args, verb="harness-cleanup" )
    assert done.returncode != 0 and why in done.stderr and not ( tmp_path / "unit" ).exists()


def test_a_dry_run_prints_the_command_and_starts_nothing( tmp_path ):
    done = run( tmp_path, "pair1-a", dry=True )
    assert done.returncode == 0 and "--hold-dir" in done.stdout and not ( tmp_path / "unit" ).exists()


@pytest.mark.parametrize( "args", [ (), ( "a;b", ), ( "-x", ), ( "Run1", ), ( "run.1", ), ( "a" * 41, ) ] )
def test_a_run_id_that_is_missing_or_unsafe_is_refused( tmp_path, args ):
    done = run( tmp_path, *args )
    assert done.returncode != 0 and "needs a run id" in done.stderr and not ( tmp_path / "unit" ).exists()


def test_the_freeze_point_is_a_setting( tmp_path ):
    assert run( tmp_path, "pair1-a", *CALLER, LUPIN_VM_SHEET_FREEZE="F7" ).returncode == 0
    words = ( tmp_path / "unit" ).read_text().splitlines()
    assert driver.parse( words[ words.index( "lupin_mcp.reuse_harness" ) + 1: ] ).sheet_freeze == "F7"


def test_a_freeze_setting_that_is_not_a_name_is_refused( tmp_path ):
    done = run( tmp_path, "pair1-a", LUPIN_VM_SHEET_FREEZE="F1; true" )
    assert done.returncode != 0 and "not a freeze point name" in done.stderr and not ( tmp_path / "unit" ).exists()


@pytest.mark.parametrize( "short, why", [
    ( { "STUB_FREE_EXPERIMENT": "19" }, "vm: 19 GB free, 20 GB needed" ),
    ( { "STUB_FREE_ROOT": "1" }, "disk of /: 1 GB free, 2 GB needed" ),
] )
def test_a_run_is_not_started_on_a_disk_with_too_little_free_space( tmp_path, short, why ):
    done = run( tmp_path, "pair1-a", *CALLER, **short )
    assert done.returncode != 0 and why in done.stderr, done.stderr
    assert not ( tmp_path / "unit" ).exists()


def test_a_run_starts_with_exactly_the_needed_space( tmp_path ):
    done = run( tmp_path, "pair1-a", *CALLER, STUB_FREE_EXPERIMENT="20", STUB_FREE_ROOT="2" )
    assert done.returncode == 0 and ( tmp_path / "unit" ).exists(), done.stderr
