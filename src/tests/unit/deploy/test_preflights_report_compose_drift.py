"""
Both preflights report a running container that no longer matches its compose files.

A restart reuses a container, so a changed mount stays unapplied until somebody recreates it by hand.
The probe could not read the VM's containers at all, because it ignored the env file each was created with.

The probe and docker are stubs here. No ssh, no network, no real container.
"""
import importlib.util
import os
import shutil
import subprocess

import pytest

import cosa.utils.util as cu

from tests.unit.deploy.test_preflight_vm_post_deploy_readings import SCRIPT as VM_PREFLIGHT, venue  # noqa: F401 — venue is a fixture

ROOT = cu.get_project_root()
LIB  = f"{ROOT}/src/scripts/lib/preflight-compose-drift-probe.sh"

_spec = importlib.util.spec_from_file_location( "compose_drift_probe_under_test", f"{ROOT}/src/scripts/compose_drift_probe.py" )
probe = importlib.util.module_from_spec( _spec ); _spec.loader.exec_module( probe )

LABELS = { probe.LABEL_PROJECT : "lupin", probe.LABEL_WORKING_DIR : "/srv/lupin", probe.LABEL_CONFIG_FILES : "/srv/lupin/a.yml,/srv/lupin/b.yml" }


def test_the_compose_command_passes_the_env_files_the_container_was_created_with():
    argv = probe.compose_argv( { **LABELS, "com.docker.compose.project.environment_file" : "/srv/lupin/cloud-gpu.env,/srv/lupin/more.env" } )
    assert argv == [ "docker", "compose", "--project-name", "lupin", "--project-directory", "/srv/lupin",
                     "--env-file", "/srv/lupin/cloud-gpu.env", "--env-file", "/srv/lupin/more.env",
                     "-f", "/srv/lupin/a.yml", "-f", "/srv/lupin/b.yml" ]


@pytest.mark.parametrize( "extra", [ {}, { "com.docker.compose.project.environment_file" : "" } ], ids=[ "no_label", "blank_label" ] )
def test_a_container_created_with_no_env_file_gets_no_env_file_argument( extra ):
    assert "--env-file" not in probe.compose_argv( { **LABELS, **extra } )


def _fake_probe( tmp_path, code ):
    """A probe stand-in: exits `code` and prints a recreate command with a space in it."""
    path = tmp_path / "fake_probe.py"
    path.write_text(
        "import sys\n"
        f"print( 'compose drift: reading {code} for ' + sys.argv[ 1 ] )\n"
        "print( '  mount /var/x' )\n"
        "for a in ( 'docker', 'compose', '--env-file', '/srv/a b.env', 'up', '-d' ): print( 'RECREATE_ARG=' + a )\n"
        f"sys.exit( {code} )\n" )
    return str( path )


HARNESS = '''
say_ok()   { echo "OK $1"; }
say_fail() { echo "FAIL $1"; }
say_warn() { echo "WARN $1"; }
remedy()   { echo "REMEDY $1"; }
. "$1"
probe_compose_drift lupin-rest-test
'''


def _dev_reading( tmp_path, code ):
    done = subprocess.run( [ "bash", "-c", HARNESS, "x", LIB ], capture_output=True, text=True, timeout=60,
                           env={ **os.environ, "LUPIN_DRIFT_PROBE" : _fake_probe( tmp_path, code ) } )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_matching_container_is_ok( tmp_path ):
    assert _dev_reading( tmp_path, 0 ).startswith( "OK lupin-rest-test matches its compose files" )


def test_a_mount_difference_fails_and_prints_a_command_that_survives_a_space( tmp_path ):
    out = _dev_reading( tmp_path, 10 )
    assert out.startswith( "FAIL lupin-rest-test differs from its compose files:" ) and "mount /var/x" in out
    assert "REMEDY docker compose --env-file /srv/a\\ b.env up -d" in out


def test_an_environment_difference_only_warns( tmp_path ):
    out = _dev_reading( tmp_path, 11 )
    assert out.startswith( "WARN lupin-rest-test differs from its compose files in its environment" )
    assert "REMEDY docker compose" in out


def test_a_probe_that_cannot_answer_warns_and_never_passes( tmp_path ):
    out = _dev_reading( tmp_path, 20 )
    assert out.startswith( "WARN could not compare lupin-rest-test with its compose files" )
    assert "OK" not in out and "FAIL" not in out


def test_an_env_file_only_root_can_read_is_compared_under_sudo( tmp_path ):
    fake = tmp_path / "locked_probe.py"
    fake.write_text(
        "import os, sys\n"
        "if os.environ.get( 'FAKE_ROOT' ) != '1':\n"
        "    print( 'compose drift: UNKNOWN (open /srv/cloud-gpu.env: permission denied)' ); sys.exit( 20 )\n"
        "print( '  mount /var/x' ); print( 'RECREATE_ARG=docker' ); print( 'RECREATE_ARG=compose' ); sys.exit( 10 )\n" )
    bindir = tmp_path / "bin"; bindir.mkdir()
    ( bindir / "sudo" ).write_text( '#!/bin/bash\n[ "$1" = "-n" ] || exit 99\nshift\nFAKE_ROOT=1 exec "$@"\n' )
    ( bindir / "sudo" ).chmod( 0o755 )
    done = subprocess.run( [ "bash", "-c", HARNESS, "x", LIB ], capture_output=True, text=True, timeout=60,
                           env={ **os.environ, "PATH" : f"{bindir}{os.pathsep}{os.environ[ 'PATH' ]}", "LUPIN_DRIFT_PROBE" : str( fake ) } )
    assert done.stdout.startswith( "FAIL lupin-rest-test differs from its compose files:" ), done.stdout
    assert "REMEDY sudo docker compose" in done.stdout


def test_the_dev_test_preflight_runs_the_reading_on_its_container():
    text = open( f"{ROOT}/src/scripts/preflight-test-container.sh", encoding="utf-8" ).read()
    assert "lib/preflight-compose-drift-probe.sh" in text
    assert 'probe_compose_drift "${CONTAINER}"' in text


@pytest.mark.parametrize( "code, words", [
    ( 0,  "matches its compose files" ),
    ( 10, "differs from its compose files:" ),
    ( 11, "differs from its compose files in its environment" ),
    ( 20, "could not compare" ),
] )
def test_the_vm_preflight_reads_both_app_servers_and_never_blocks_on_it( venue, code, words ):
    docker = venue[ "tmp" ] / "bin" / "docker"
    docker.write_text( docker.read_text().replace( 'ps) echo "$FAKE_CONTAINER" ;;', 'ps) echo "$FAKE_CONTAINER"; echo lupin-rest-test ;;' ) )
    env  = { **venue[ "env" ], "LUPIN_DRIFT_PROBE" : _fake_probe( venue[ "tmp" ], code ) }
    done = subprocess.run( [ "bash", VM_PREFLIGHT, "--phase", "post" ], capture_output=True, text=True, env=env, timeout=300 )
    lines = [ l for l in done.stdout.splitlines() if words in l ]
    assert [ n for n in ( "fake-rest", "lupin-rest-test" ) if any( n in l for l in lines ) ] == [ "fake-rest", "lupin-rest-test" ], done.stdout
    assert not any( "FAIL" in l for l in lines ), lines


def test_the_vm_preflight_skips_a_server_that_is_not_on_the_host( venue ):
    env  = { **venue[ "env" ], "LUPIN_DRIFT_PROBE" : _fake_probe( venue[ "tmp" ], 0 ) }
    done = subprocess.run( [ "bash", VM_PREFLIGHT, "--phase", "post" ], capture_output=True, text=True, env=env, timeout=300 )
    assert "fake-rest matches its compose files" in done.stdout
    assert "lupin-rest-test matches its compose files" not in done.stdout


def test_a_copy_of_the_vm_preflight_without_the_helper_warns_and_runs_to_its_end( venue ):
    scripts = venue[ "tmp" ] / "copy" / "src" / "scripts"; ( scripts / "lib" ).mkdir( parents=True )
    shutil.copy( VM_PREFLIGHT, scripts / "preflight-vm.sh" )
    shutil.copy( f"{ROOT}/src/scripts/lib/preflight-vm-lib.sh", scripts / "lib" / "preflight-vm-lib.sh" )
    done = subprocess.run( [ "bash", str( scripts / "preflight-vm.sh" ), "--phase", "post" ], capture_output=True, text=True, env=venue[ "env" ], timeout=300 )
    assert "the compose drift helper is missing" in done.stdout, done.stdout + done.stderr
    assert "== C." in done.stdout
