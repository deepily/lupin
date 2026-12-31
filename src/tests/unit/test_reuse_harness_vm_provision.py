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
STEPS   = [ "block again", "check", "venv", "database", "block", "roles", "login", "settings" ]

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
[ "$1 $2" = "network inspect" ] && { [ -z "${STUB_NO_NETWORK:-}" ] || exit 1; }
[ "$1 $2" = "network inspect" ] && case "$*" in *Gateway*) echo "${STUB_GATEWAY-172.30.0.1}"; exit 0 ;; esac
[ "$1 $2" = "network inspect" ] && { echo "${STUB_SUBNET-172.30.0.0/16}"; exit 0; }
if [ "$1" = inspect ]; then
    case "$*" in *Config.Env*) cat "$STUB_REST_ENV" ;; *) echo registry/lupin:9 ;; esac
fi
[[ "$*" != *psql* || "$PGPASSWORD" == "right-pw" ]]
'''
IPTABLES = r'''#!/bin/bash
echo "iptables $*" >> "$STUB_RAN"
[ "$1" != -I ] || : > "$0.has-rule"
[ "$1" != -C ] || [ -e "$0.has-rule" ]
'''
REST_ENV = "\n".join( [ "DB_PASSWORD=not-for-a-run", "LUPIN_MODEL_SERVER_URL=https://model.example", "LUPIN_MODEL_SERVER_API_KEY_NAME=model-key",
                       "LUPIN_GCP_PROJECT_ID=proj-x", "CLOUD_ML_REGION=global" ] ) + "\n"
DF = r'''#!/bin/bash
[ "${!#}" = / ] && free="${STUB_FREE_ROOT:-99}" || free="${STUB_FREE_EXPERIMENT:-99}"
printf 'Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/x 1 1 %s 1%% /x\n' "$( [ "$free" = none ] || echo $(( free * 1048576 )) )"
'''
RECORD = '#!/bin/bash\necho "$(basename "$0") $*" >> "$STUB_RAN"\n'


def executable( path, text ):
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( text ); path.chmod( 0o755 )


@pytest.fixture
def host( tmp_path ):
    """A script copy, the clone harness-setup left, the secret files, uv and a runner."""
    for name, text in ( ( "gcloud", GCLOUD ), ( "sudo", SUDO ), ( "docker", DOCKER ), ( "iptables", IPTABLES ), ( "df", DF ) ):
        executable( tmp_path / name, text )
    secrets = tmp_path / "vm/secrets"
    for name in ( "admin", "app", "host", "test" ):
        executable( secrets / f"db_{name}_password", "x\n" )
    scripts = tmp_path / "repo/src/scripts"
    shutil.copytree( ROOT / "src/scripts/lib", scripts / "lib" )
    checkout = tmp_path / "checkout"
    executable( checkout / "src/conf/keys/model-key", "key-value-never-copied\n" )
    executable( checkout / "src/conf/keys/billed-provider-key", "billed-value\n" )
    ( tmp_path / "rest.env" ).write_text( REST_ENV )
    text = ( ROOT / "src/scripts/lupin-vm.sh" ).read_text().replace( 'VM_ROOT="/mnt/lupin-data/lupin"', f'VM_ROOT="{checkout}"' )
    ( scripts / "lupin-vm.sh" ).write_text( text )
    experiment = tmp_path / "vm"
    clone      = experiment / "lupin"
    ( clone ).mkdir( parents=True )
    ( clone / OVERLAY ).write_text( "" )
    executable( clone / "src/scripts/build-local-venv.sh", RECORD )
    executable( clone / "src/scripts/lib/sync-host-node-modules.sh", RECORD )
    executable( clone / ".venv/bin/python", RECORD )
    executable( tmp_path / ".local/bin/uv", RECORD )
    ( experiment / "variables.env" ).write_text( 'DB_PORT="5433"\nLUPIN_TEST_DB_USER="lupin_test"\nLUPIN_TEST_DB_PASSWORD="right-pw"\n' )
    calls, ran = tmp_path / "calls.log", tmp_path / "ran.log"

    def run( *args, dry=False, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x",
                "STUB_CALLS": str( calls ), "STUB_RAN": str( ran ), "STUB_REST_ENV": str( tmp_path / "rest.env" ),
                "LUPIN_VM_EXPERIMENT_DIR": str( experiment ), "LUPIN_VM_HOLD_DIR": str( tmp_path / "HOLD.d" ), **extra }
        return subprocess.run( [ "bash", str( scripts / "lupin-vm.sh" ), *( [ "--dry-run" ] if dry else [] ),
                                 "harness-provision", *args ], capture_output=True, text=True, env=env, timeout=60 )

    run.experiment, run.clone, run.calls, run.ran, run.secrets, run.tmp = experiment, clone, calls, ran, secrets, tmp_path
    return run


def built( host ):
    """Return what ran on the VM beyond reading settings and putting the metadata rule back."""
    lines = host.ran.read_text().splitlines() if host.ran.exists() else []
    return [ line for line in lines if not line.startswith( ( "docker inspect", "docker network", "iptables" ) ) ]


def overlay_secret( root ):
    """Return the file the experiment database takes its admin password from."""
    return yaml.safe_load( ( root / OVERLAY ).read_text() )[ "secrets" ][ "db_admin_password" ][ "file" ]


@pytest.mark.parametrize( "short, why", [
    ( { "STUB_FREE_EXPERIMENT": "19" }, "vm: 19 GB free, 20 GB needed" ),
    ( { "STUB_FREE_ROOT": "1" }, "disk of /: 1 GB free, 2 GB needed" ),
    ( { "STUB_FREE_ROOT": "none" }, "disk of /: 0 GB free, 2 GB needed" ),
] )
def test_too_little_free_space_stops_before_anything_is_built( host, short, why ):
    done = host( **short )
    assert done.returncode != 0 and why in done.stderr, done.stderr
    assert not built( host )


def test_a_full_disk_does_not_keep_the_metadata_rule_from_coming_back( host ):
    done = host( STUB_FREE_EXPERIMENT="1" )
    assert done.returncode != 0 and "20 GB needed" in done.stderr
    assert [ line for line in host.ran.read_text().splitlines() if line.startswith( "iptables -I DOCKER-USER" ) ]
    assert "build-local-venv.sh" not in host.ran.read_text()


def test_with_no_run_network_yet_nothing_is_added_before_the_checks( host ):
    done = host( STUB_FREE_EXPERIMENT="1", STUB_NO_NETWORK="1" )
    assert done.returncode != 0 and "20 GB needed" in done.stderr
    assert "iptables" not in host.ran.read_text()


def test_exactly_the_needed_space_is_enough( host ):
    done = host( STUB_FREE_EXPERIMENT="20", STUB_FREE_ROOT="2" )
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_verb_builds_the_venv_then_the_database_then_tries_the_login( host ):
    done = host()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "DATABASE_READY" in done.stdout
    ran = [ line for line in host.ran.read_text().splitlines() if not line.startswith( ( "docker inspect", "docker network", "iptables" ) ) ]
    assert [ line.split()[ :3 ] for line in ran[ :5 ] ] == [ [ "build-local-venv.sh" ], [ "sync-host-node-modules.sh", str( host.clone ) ], [ "python", "docker/lupin/scripts/patch-pytest-playwright-visual-snapshot.py" ],
                                                          [ "python", "-m", "playwright" ], [ "python", "-m", "playwright" ] ]
    assert ran[ 3 ].endswith( "install chromium" ) and ran[ 4 ].endswith( "install-deps chromium" )
    assert f"-f {OVERLAY} up -d --wait lupin-pgvector-exp" in ran[ 5 ]
    assert "cosa.utils.db_roles" in ran[ 6 ] and ran[ 6 ].endswith( "--apply" )
    assert all( f"--{role}-pw-file {host.secrets}/db_{role}_password" in ran[ 6 ] for role in ( "app", "host", "test" ) ) and "/etc/lupin" not in ran[ 6 ]
    assert overlay_secret( ROOT ) == "${LUPIN_VM_EXPERIMENT_SECRETS_DIR:?set by harness-provision}/db_admin_password"
    assert "psql -h lupin-pgvector-exp -U lupin_test" in ran[ 7 ] and ran[ 7 ].endswith( "[pw=right-pw]" )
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
        server.MOUNTS_VARIABLE  : f"{host.experiment}/placeholder-model-key:/var/lupin/src/conf/keys/model-key:ro",
        **{ ( server.ENV_PREFIX if name.startswith( "LUPIN_" ) else server.VERTEX_PREFIX ) + name : value
            for name, value in ( line.split( "=", 1 ) for line in REST_ENV.splitlines()[ 1: ] ) },
        server.ENV_PREFIX + "LUPIN_MODEL_SERVER_URL" : "http://172.30.0.1:17999" }
    everything = ( host.experiment / "run-container.env" ).read_text() + done.stdout + done.stderr
    assert "key-value-never-copied" not in everything and "not-for-a-run" not in everything


def test_a_run_is_given_a_placeholder_and_no_key_of_the_live_server( host ):
    assert host().returncode == 0
    written = dict( line.split( "=", 1 ) for line in ( host.experiment / "run-container.env" ).read_text().splitlines() )
    mounts  = written[ server.MOUNTS_VARIABLE ][ 1:-1 ].split( ";" )
    assert mounts == [ f"{host.experiment}/placeholder-model-key:/var/lupin/src/conf/keys/model-key:ro" ]
    assert ( host.experiment / "placeholder-model-key" ).read_text() == "placeholder: the key proxy adds the key\n"


def test_the_proxy_is_told_the_real_server_and_the_key_name_but_no_key( host ):
    assert host().returncode == 0
    assert ( host.experiment / "proxy.env" ).read_text().splitlines() == [
        'LUPIN_PROXY_ADDRESS="172.30.0.1"', 'LUPIN_PROXY_PORT="17999"',
        'LUPIN_PROXY_UPSTREAM="https://model.example"', 'LUPIN_PROXY_KEY_NAME="model-key"' ]


def test_the_proxy_port_is_a_setting( host ):
    assert host( LUPIN_VM_EXPERIMENT_PROXY_PORT="18111" ).returncode == 0
    assert 'LUPIN_PROXY_PORT="18111"' in ( host.experiment / "proxy.env" ).read_text()
    assert "http://172.30.0.1:18111" in ( host.experiment / "run-container.env" ).read_text()


def test_a_run_network_with_no_ipv4_gateway_stops_before_the_settings_are_written( host ):
    done = host( STUB_GATEWAY="" )
    assert done.returncode != 0 and "no IPv4 gateway" in done.stderr
    assert not ( host.experiment / "run-container.env" ).exists()


@pytest.mark.parametrize( "extra, why", [
    ( { "LUPIN_VM_RUN_KEYS" : "billed-provider-key" }, "no longer read" ),
    ( { "LUPIN_VM_EXPERIMENT_PROXY_PORT" : "80 x" }, "is not a port" ),
] )
def test_a_further_key_or_a_port_that_is_not_one_is_refused( host, extra, why ):
    done = host( **extra )
    assert done.returncode != 0 and why in done.stderr and not ( host.experiment / "run-container.env" ).exists(), done.stderr


RULE = "DOCKER-USER -s 172.30.0.0/16 -d 169.254.169.254 -p tcp ! --dport 53 -j DROP"


@pytest.mark.parametrize( "present, added", [ ( False, [ f"iptables -I {RULE}" ] ), ( True, [] ) ], ids=[ "absent", "present" ] )
def test_the_run_networks_subnet_alone_is_cut_off_from_the_metadata_server_once( host, present, added ):
    if present: ( host.tmp / "iptables.has-rule" ).write_text( "" )
    done = host()
    assert done.returncode == 0, done.stdout + done.stderr
    assert [ line for line in host.ran.read_text().splitlines() if line.startswith( "iptables" ) ] == [ f"iptables -C {RULE}", *added, f"iptables -C {RULE}" ]


def test_a_run_network_with_no_ipv4_subnet_stops_before_the_settings_are_written( host ):
    done = host( STUB_SUBNET="" )
    assert done.returncode != 0 and "no IPv4 subnet on lupin-exp-network" in done.stderr
    assert "iptables" not in host.ran.read_text() and not ( host.experiment / "run-container.env" ).exists()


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
    ( "vm/secrets/db_test_password", "run harness-setup first" ),
    ( ".local/bin/uv", "run install-cli first" ),
] )
def test_a_missing_precondition_stops_before_anything_is_built( host, gone, why ):
    ( host.tmp / gone ).unlink()
    done = host()
    assert done.returncode != 0 and why in done.stderr, done.stderr
    assert not built( host )


def test_an_app_server_that_names_no_project_id_of_its_own_is_accepted( host ):
    """The test VM's app server sets the Vertex project variable and not LUPIN_GCP_PROJECT_ID."""
    ( host.tmp / "rest.env" ).write_text( "".join( line + "\n" for line in REST_ENV.splitlines() if not line.startswith( "LUPIN_GCP_PROJECT_ID" ) ) )
    done = host()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "LUPIN_GCP_PROJECT_ID" not in ( host.experiment / "run-container.env" ).read_text()


def test_the_venv_step_keeps_its_downloads_off_the_root_disk( host ):
    executable( host.clone / "src/scripts/build-local-venv.sh", '#!/bin/bash\necho "dirs $UV_CACHE_DIR $UV_PYTHON_INSTALL_DIR $PLAYWRIGHT_BROWSERS_PATH" >> "$STUB_RAN"\n' )
    assert host().returncode == 0
    expected = " ".join( f"{host.experiment}/{folder}" for folder in ( "uv-cache", "uv-python", "browsers" ) )
    assert f"dirs {expected}" in host.ran.read_text().splitlines()


@pytest.mark.parametrize( "gone", [ "LUPIN_MODEL_SERVER_URL", "LUPIN_MODEL_SERVER_API_KEY_NAME" ] )
def test_an_app_server_without_a_needed_setting_stops_before_anything_is_built( host, gone ):
    ( host.tmp / "rest.env" ).write_text( "".join( line + "\n" for line in REST_ENV.splitlines() if not line.startswith( gone ) ) )
    done = host()
    assert done.returncode != 0 and f"does not set {gone}" in done.stderr and not host.ran.read_text().count( "build-local-venv" )


def test_a_key_that_is_not_on_the_vm_is_refused_by_name( host ):
    ( host.tmp / "checkout/src/conf/keys/model-key" ).unlink()
    done = host()
    assert done.returncode != 0 and "no readable key model-key at" in done.stderr and "build-local-venv" not in host.ran.read_text()


@pytest.mark.parametrize( "name, why", [ ( "../x", "not a key name" ), ( 'a b', "not a key name" ) ] )
def test_a_key_name_that_could_leave_the_key_folder_is_refused( host, name, why ):
    ( host.tmp / "rest.env" ).write_text( REST_ENV.replace( "=model-key", f"={name}" ) )
    done = host()
    assert done.returncode != 0 and why in done.stderr


def test_a_setting_an_environment_file_cannot_carry_is_refused( host ):
    ( host.tmp / "rest.env" ).write_text( REST_ENV.replace( "=global", '=a"b' ) )
    done = host()
    assert done.returncode != 0 and "CLOUD_ML_REGION holds a quote" in done.stderr
    assert not ( host.experiment / "run-container.env" ).exists()


def test_a_database_port_setup_was_not_given_stops_before_anything_is_built( host ):
    done = host( LUPIN_VM_EXPERIMENT_DB_PORT="5999" )
    assert done.returncode != 0 and "does not name database port 5999" in done.stderr and not built( host )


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


def test_a_failed_compiler_install_stops_the_provision_before_the_database( host ):
    executable( host.clone / "src/scripts/lib/sync-host-node-modules.sh", "#!/bin/bash\nexit 1\n" )
    done = host()
    assert done.returncode != 0 and "lupin-pgvector-exp" not in host.ran.read_text()
