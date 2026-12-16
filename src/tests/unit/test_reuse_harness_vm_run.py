"""
The harness-run verb of lupin-vm.sh: one run on the VM.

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
SYSTEMD_RUN = '#!/bin/bash\nprintf "%s\\n" "$@" > "$STUB_UNIT"\n'
DF = r'''#!/bin/bash
[ "${!#}" = / ] && free="${STUB_FREE_ROOT:-99}" || free="${STUB_FREE_EXPERIMENT:-99}"
printf 'Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/x 1 1 %s 1%% /x\n' $(( free * 1048576 ))
'''
CALLER = ( "--arm", "nothing", "--model-id", "m", "--frozen-sha", "abc", "--pilot", "--start-reds", "/a folder/reds.json" )


def run( tmp_path, *args, dry=False, **extra ):
    ( tmp_path / "vm" ).mkdir( exist_ok=True )
    for name, text in ( ( "gcloud", GCLOUD ), ( "systemd-run", SYSTEMD_RUN ), ( "df", DF ) ):
        ( tmp_path / name ).write_text( text ); ( tmp_path / name ).chmod( 0o755 )
    env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x",
            "STUB_UNIT": str( tmp_path / "unit" ), "LUPIN_VM_EXPERIMENT_DIR": str( tmp_path / "vm" ), **extra }
    return subprocess.run( [ "bash", str( SCRIPT ), *( [ "--dry-run" ] if dry else [] ), "harness-run", *args ],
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
    assert args.require_metadata_blocked is True


def test_a_dry_run_prints_the_command_and_starts_nothing( tmp_path ):
    done = run( tmp_path, "pair1-a", dry=True )
    assert done.returncode == 0 and "--hold-dir" in done.stdout and not ( tmp_path / "unit" ).exists()


@pytest.mark.parametrize( "args", [ (), ( "a;b", ), ( "-x", ) ] )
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
