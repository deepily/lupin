"""
The harness-provision verb of lupin-vm.sh, and the database overlay it brings up.

gcloud, sudo and docker are stubs on the path, and the experiment folder is a folder of the test. The gcloud stub runs
each remote command in a shell, so what is asserted on is what the verb's own commands did.
Venue: :7999 (unit).
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from lupin_mcp.reuse_harness import server

ROOT    = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
OVERLAY = "docker-compose.vm-experiment-overlay.yml"
STEPS   = [ "check", "venv", "database", "roles", "login", "settings" ]

GCLOUD = r'''#!/bin/bash
while [ $# -gt 0 ]; do [ "$1" = "--command" ] && { cmd="$2"; break; }; shift; done
case "$cmd" in *HELD_BY*) echo HOLD_CHECK >> "$STUB_CALLS" ;; *) echo REMOTE >> "$STUB_CALLS" ;; esac
exec bash -c "$cmd"
'''
SUDO = r'''#!/bin/bash
while [[ "$1" == --preserve-env=* ]]; do shift; done
[ "$1" = env ] && { shift; while [[ "$1" == *=* ]]; do export "$1"; shift; done; }
[ "$1" = python3 ] && { echo "$*" >> "$STUB_RAN"; exit 0; }
exec "$@"
'''
DOCKER = r'''#!/bin/bash
echo "docker $* [pw=${PGPASSWORD:-}]" >> "$STUB_RAN"
[ "$1" = inspect ] && echo registry/lupin:9
[[ "$*" != *psql* || "$PGPASSWORD" == "right-pw" ]]
'''
RECORD = '#!/bin/bash\necho "$(basename "$0") $*" >> "$STUB_RAN"\n'


def executable( path, text ):
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( text ); path.chmod( 0o755 )


@pytest.fixture
def host( tmp_path ):
    """A script copy, the clone harness-setup left, the secret files, uv and a runner."""
    for name, text in ( ( "gcloud", GCLOUD ), ( "sudo", SUDO ), ( "docker", DOCKER ) ):
        executable( tmp_path / name, text )
    secrets = tmp_path / "secrets"
    for name in ( "admin", "app", "host", "test" ):
        executable( secrets / f"db_{name}_password", "x\n" )
    scripts = tmp_path / "repo/src/scripts"
    shutil.copytree( ROOT / "src/scripts/lib", scripts / "lib" )
    text = ( ROOT / "src/scripts/lupin-vm.sh" ).read_text()
    ( scripts / "lupin-vm.sh" ).write_text( text.replace( 'TEST_SECRETS_DIR="/etc/lupin/secrets"', f'TEST_SECRETS_DIR="{secrets}"' ) )
    experiment = tmp_path / "vm"
    clone      = experiment / "lupin"
    ( clone ).mkdir( parents=True )
    ( clone / OVERLAY ).write_text( "" )
    executable( clone / "src/scripts/build-local-venv.sh", RECORD )
    executable( clone / ".venv/bin/python", RECORD )
    executable( tmp_path / ".local/bin/uv", RECORD )
    ( experiment / "variables.env" ).write_text( 'DB_PORT="5433"\nLUPIN_TEST_DB_USER="lupin_test"\nLUPIN_TEST_DB_PASSWORD="right-pw"\n' )
    calls, ran = tmp_path / "calls.log", tmp_path / "ran.log"

    def run( *args, dry=False, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x",
                "STUB_CALLS": str( calls ), "STUB_RAN": str( ran ),
                "LUPIN_VM_EXPERIMENT_DIR": str( experiment ), "LUPIN_VM_HOLD_DIR": str( tmp_path / "HOLD.d" ), **extra }
        return subprocess.run( [ "bash", str( scripts / "lupin-vm.sh" ), *( [ "--dry-run" ] if dry else [] ),
                                 "harness-provision", *args ], capture_output=True, text=True, env=env, timeout=60 )

    run.experiment, run.clone, run.calls, run.ran, run.secrets, run.tmp = experiment, clone, calls, ran, secrets, tmp_path
    return run


def test_the_verb_builds_the_venv_then_the_database_then_tries_the_login( host ):
    done = host()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "DATABASE_READY" in done.stdout
    ran = host.ran.read_text().splitlines()
    assert [ line.split()[ :3 ] for line in ran[ :4 ] ] == [ [ "build-local-venv.sh" ], [ "python", "docker/lupin/scripts/patch-pytest-playwright-visual-snapshot.py" ],
                                                          [ "python", "-m", "playwright" ], [ "python", "-m", "playwright" ] ]
    assert ran[ 2 ].endswith( "install chromium" ) and ran[ 3 ].endswith( "install-deps chromium" )
    assert f"-f {OVERLAY} up -d --wait lupin-pgvector-exp" in ran[ 4 ]
    assert "cosa.utils.db_roles" in ran[ 5 ] and ran[ 5 ].endswith( "--apply" )
    assert "psql -h lupin-pgvector-exp -U lupin_test" in ran[ 6 ] and ran[ 6 ].endswith( "[pw=right-pw]" )
    assert "right-pw" not in done.stdout + done.stderr
    overlay = yaml.safe_load( ( ROOT / OVERLAY ).read_text() )
    written = dict( line.split( "=", 1 ) for line in ( host.experiment / "run-container.env" ).read_text().splitlines() )
    assert { name: value[ 1:-1 ] for name, value in written.items() } == {
        server.NETWORK_VARIABLE : overlay[ "networks" ][ "lupin-exp" ][ "name" ],
        server.DB_HOST_VARIABLE : overlay[ "services" ][ "lupin-pgvector-exp" ][ "container_name" ],
        server.IMAGE_VARIABLE   : "registry/lupin:9",
        server.USER_VARIABLE    : f"{os.getuid()}:{os.getgid()}",
        server.MEMORY_VARIABLE  : "12g",
        server.BLOCK_VARIABLE   : "Lupin:+Testing",
        server.MOUNTS_VARIABLE  : "/mnt/lupin-data/lupin/src/conf/keys:/var/lupin/src/conf/keys:ro" }


def test_the_memory_limit_and_settings_block_of_a_run_are_settings( host ):
    done = host( LUPIN_VM_RUN_MEMORY="8g", LUPIN_VM_RUN_CONFIG_BLOCK="Lupin:+Other" )
    assert done.returncode == 0, done.stdout + done.stderr
    text = ( host.experiment / "run-container.env" ).read_text()
    assert f'{server.MEMORY_VARIABLE}="8g"' in text and f'{server.BLOCK_VARIABLE}="Lupin:+Other"' in text


@pytest.mark.parametrize( "extra", [ { "LUPIN_VM_RUN_MEMORY": "lots" }, { "LUPIN_VM_RUN_CONFIG_BLOCK": "a; b" } ] )
def test_a_run_setting_that_cannot_be_used_builds_nothing( host, extra ):
    done = host( **extra )
    assert done.returncode != 0 and next( iter( extra ) ) in done.stderr and not host.calls.exists()


def test_a_login_the_new_database_refuses_fails_the_verb( host ):
    ( host.experiment / "variables.env" ).write_text( 'DB_PORT="5433"\nLUPIN_TEST_DB_USER="lupin_test"\nLUPIN_TEST_DB_PASSWORD="wrong"\n' )
    done = host()
    assert done.returncode != 0 and "is refused by lupin-pgvector-exp" in done.stderr and "DATABASE_READY" not in done.stdout
    assert not ( host.experiment / "run-container.env" ).exists()


@pytest.mark.parametrize( "gone, why", [
    ( "vm/variables.env", "run harness-setup first" ),
    ( f"vm/lupin/{OVERLAY}", "run harness-setup first" ),
    ( "secrets/db_test_password", "run push-test-server-secrets first" ),
    ( ".local/bin/uv", "run install-cli first" ),
] )
def test_a_missing_precondition_stops_before_anything_is_built( host, gone, why ):
    ( host.tmp / gone ).unlink()
    done = host()
    assert done.returncode != 0 and why in done.stderr, done.stderr
    assert not host.ran.exists()


def test_a_database_port_setup_was_not_given_stops_before_anything_is_built( host ):
    done = host( LUPIN_VM_EXPERIMENT_DB_PORT="5999" )
    assert done.returncode != 0 and "does not name database port 5999" in done.stderr and not host.ran.exists()


def test_a_dry_run_prints_every_remote_command_and_contacts_nothing( host ):
    done = host( dry=True )
    assert done.returncode == 0, done.stderr
    assert [ line.split( "harness-provision " )[ 1 ].split( "." )[ 0 ] for line in done.stdout.splitlines() if "would run on" in line ] == STEPS
    for needed in ( "build-local-venv.sh", "install-deps chromium", "up -d --wait lupin-pgvector-exp", "cosa.utils.db_roles", "SELECT 1" ):
        assert needed in done.stdout
    assert not host.calls.exists() and not host.ran.exists()


def test_a_held_vm_is_refused_after_one_look( host ):
    ( host.tmp / "HOLD.d" ).mkdir()
    ( host.tmp / "HOLD.d/run-one" ).write_text( "" )
    done = host()
    assert done.returncode != 0 and "harness-provision refused: a run holds" in done.stderr
    assert host.calls.read_text().splitlines() == [ "HOLD_CHECK" ] and not host.ran.exists()


def test_an_argument_is_refused( host ):
    done = host( "pilot" )
    assert done.returncode != 0 and "takes no argument" in done.stderr and not host.calls.exists()


def test_the_overlay_publishes_on_loopback_only_and_shares_nothing_with_the_test_database():
    ours   = yaml.safe_load( ( ROOT / OVERLAY ).read_text() )
    theirs = yaml.safe_load( ( ROOT / "docker-compose.vm-test-overlay.yml" ).read_text() )
    service = ours[ "services" ][ "lupin-pgvector-exp" ]
    assert service[ "ports" ] == [ "127.0.0.1:${LUPIN_VM_EXPERIMENT_DB_PORT:-5433}:5432" ]
    assert not set( ours[ "services" ] ) & set( theirs[ "services" ] )
    assert not set( ours[ "volumes" ] ) & set( theirs[ "volumes" ] )
    assert service[ "networks" ] == [ "lupin-exp" ] and ours[ "networks" ][ "lupin-exp" ][ "name" ] == "lupin-exp-network"
    for volume in service[ "volumes" ][ 1: ]:
        assert ( ROOT / volume.split( ":" )[ 0 ] ).is_file()
