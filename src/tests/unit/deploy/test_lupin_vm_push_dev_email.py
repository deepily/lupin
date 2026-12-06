"""
The push-dev-email verb of lupin-vm.sh puts LUPIN_DEV_EMAIL into the VM's env file.

The cloud-gpu compose file requires that variable in lupin-rest-cloud-gpu, so the app can
find the operator's account; without it the podcast ask door answered 500. The VM runs
compose with `--env-file cloud-gpu.env`, which drops the shell's environment, so the line
must be in that file. The address is sent on ssh's stdin, so it is in no command line.

gcloud is a stub on the path. Its ssh call runs the remote command locally on a scratch
file with the stub's own stdin, and sudo is a pass-through shim.
"""
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT     = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
SCRIPT   = ROOT / "src" / "scripts" / "lupin-vm.sh"
CONTRACT = ROOT / "src" / "conf" / "env-contract.tsv"
COMPOSE  = ROOT / "docker-compose.cloud-gpu.yml"
OVERLAY  = ROOT / "docker-compose.vm-test-overlay.yml"
VERB     = "push-dev-email"
ADDRESS  = "operator@example.com"
GUARDED  = "LUPIN_DEV_EMAIL: ${LUPIN_DEV_EMAIL:?set LUPIN_DEV_EMAIL in the VM's cloud-gpu.env}"

GCLOUD = r'''#!/bin/bash
echo "$*" >> "$STUB_CALLS"
if [ "$1" = "compute" ] && [ "$2" = "ssh" ]; then
    while [ $# -gt 0 ]; do [ "$1" = "--command" ] && { cmd="$2"; break; }; shift; done
    cmd="${cmd//\/mnt\/lupin-data\/lupin\/cloud-gpu.env/$STUB_ENV}"
    bash -c "$cmd"; exit $?
fi
exit 0
'''


@pytest.fixture
def vm( tmp_path ):
    env_file = tmp_path / "cloud-gpu.env"
    calls    = tmp_path / "calls.log"
    ( tmp_path / "gcloud" ).write_text( GCLOUD )
    ( tmp_path / "gcloud" ).chmod( 0o755 )
    ( tmp_path / "sudo" ).write_text( '#!/bin/bash\nexec "$@"\n' )
    ( tmp_path / "sudo" ).chmod( 0o755 )
    def run( *args, address=ADDRESS ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x",
                "STUB_CALLS": str( calls ), "STUB_ENV": str( env_file ), "LUPIN_VM_DEV_EMAIL": address }
        done = subprocess.run( [ "bash", str( SCRIPT ), *args ], capture_output=True, text=True, env=env )
        return done, ( calls.read_text() if calls.exists() else "" )
    run.env_file = env_file
    return run


def _lines( path ): return [ l for l in path.read_text().splitlines() if l.startswith( "LUPIN_DEV_EMAIL=" ) ]


def test_a_missing_line_is_appended_the_rest_kept_and_the_address_is_in_no_command_line( vm ):
    vm.env_file.write_text( "DB_USER=lupin_app\n" )
    done, calls = vm( VERB )
    assert done.returncode == 0, done.stderr
    assert vm.env_file.read_text() == f"DB_USER=lupin_app\nLUPIN_DEV_EMAIL={ADDRESS}\n"
    assert "LUPIN_DEV_EMAIL: set" in done.stdout
    assert ADDRESS not in calls and ADDRESS not in done.stdout + done.stderr


def test_an_old_value_is_replaced_and_a_second_run_changes_nothing( vm ):
    vm.env_file.write_text( "A=1\nLUPIN_DEV_EMAIL=old@example.com\nB=2\n" )
    done, _ = vm( VERB )
    assert "LUPIN_DEV_EMAIL: replaced" in done.stdout, done.stdout + done.stderr
    assert vm.env_file.read_text() == f"A=1\nLUPIN_DEV_EMAIL={ADDRESS}\nB=2\n"
    again, _ = vm( VERB )
    assert "unchanged" in again.stdout and len( _lines( vm.env_file ) ) == 1


@pytest.mark.parametrize( "bad", [ "no-at-sign", "a@b@c", "op@example.com;rm", "op @example.com" ] )
def test_a_value_that_is_not_a_plain_address_is_refused_before_any_ssh( vm, bad ):
    vm.env_file.write_text( "A=1\n" )
    done, calls = vm( VERB, address=bad )
    assert done.returncode != 0 and "LUPIN_VM_DEV_EMAIL" in done.stderr
    assert "compute ssh" not in calls and vm.env_file.read_text() == "A=1\n"


@pytest.mark.parametrize( "compose, service, container", [
    ( COMPOSE, "lupin-rest",      "lupin-rest-cloud-gpu" ),
    ( OVERLAY, "lupin-rest-test", None ),
] )
def test_each_vm_app_service_requires_the_address_with_the_guard( compose, service, container ):
    """The compose line is pinned whole, so a `:-` default or a dropped line fails here."""
    match = re.search( rf"^  {service}:\n(.*?)(?=^  \S|\Z)", compose.read_text(), re.S | re.M )
    assert match, f"no {service} service in {compose.name}"
    if container is not None: assert f"container_name: {container}" in match.group( 1 )
    assert [ l.strip() for l in match.group( 1 ).splitlines() if l.strip() == GUARDED ] == [ GUARDED ]


def test_the_container_row_names_this_verb_and_the_verb_exists():
    rows = [ l.split( "\t" ) for l in CONTRACT.read_text().splitlines() if l.startswith( "LUPIN_DEV_EMAIL\t" ) ]
    container_rows = [ r for r in rows if r[ 1 ] == "CONTAINER" ]
    assert len( container_rows ) == 1, f"expected one CONTAINER row, found {len( container_rows )}"
    assert VERB in container_rows[ 0 ][ 2 ], "the row's writer must name the verb that writes the line"
    assert f"{VERB})" in SCRIPT.read_text(), "the verb the row names does not exist in lupin-vm.sh"
