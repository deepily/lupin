"""
The VM preflight checks what Claude Code needs to reach Vertex inside the test server.

That server has no browser login, so the check reads settings and credentials and makes no model call.
It proves configuration, not a working call.

The in-container script runs here under a stand-in docker. No container, no network, no model.
"""
import os
import shutil
import subprocess

import pytest

import cosa.utils.util as cu

from tests.unit.deploy.test_preflight_vm_post_deploy_readings import SCRIPT as PREFLIGHT, venue  # noqa: F401 — venue is a fixture

ROOT = cu.get_project_root()
LIB  = f"{ROOT}/src/scripts/lib/preflight-vm-lib.sh"
ON   = { "CLAUDE_CODE_USE_VERTEX" : "1", "CLOUD_ML_REGION" : "global", "ANTHROPIC_VERTEX_PROJECT_ID" : "proj-x" }


def _status( tmp_path, container_env, metadata_rc=0, docker_rc=0 ):
    """Run pfv_vertex_status under a docker that runs the script here with `container_env` only."""
    bindir = tmp_path / "bin"; bindir.mkdir()
    for tool in ( "sh", "env", "bash" ): os.symlink( shutil.which( tool ), bindir / tool )
    log    = tmp_path / "python.log"
    pairs  = " ".join( f"'{k}={v}'" for k, v in container_env.items() )
    ( bindir / "docker" ).write_text( f'#!/bin/bash\n[ {docker_rc} = 0 ] || exit {docker_rc}\nshift 2\nexec env -i PATH="{bindir}" {pairs} "$@"\n' )
    ( bindir / "python3" ).write_text( f'#!/bin/bash\nprintf "%s\\n" "$*" >> "{log}"\nexit {metadata_rc}\n' )
    for name in ( "docker", "python3" ): ( bindir / name ).chmod( 0o755 )
    done = subprocess.run( [ shutil.which( "bash" ), "-c", f'source "{LIB}"; pfv_vertex_status some-app' ],
                           capture_output=True, text=True, env={ "PATH" : str( bindir ) }, timeout=60 )
    return done.returncode, done.stdout, log.read_text() if log.exists() else ""


def test_every_setting_and_a_metadata_account_is_ok_and_asks_only_the_metadata_server( tmp_path ):
    rc, out, asked = _status( tmp_path, ON )
    assert ( rc, out ) == ( 0, "OK:the metadata server" )
    assert "computeMetadata/v1/instance/service-accounts/default/email" in asked and "Metadata-Flavor" in asked


@pytest.mark.parametrize( "dropped", sorted( ON ) )
def test_a_missing_setting_is_named( tmp_path, dropped ):
    rc, out, asked = _status( tmp_path, { k : v for k, v in ON.items() if k != dropped } )
    assert ( rc, out, asked ) == ( 1, f"MISSING:{dropped}", "" )


def test_every_missing_setting_is_named_at_once( tmp_path ):
    rc, out, _ = _status( tmp_path, {} )
    assert ( rc, out ) == ( 1, "MISSING:CLAUDE_CODE_USE_VERTEX CLOUD_ML_REGION ANTHROPIC_VERTEX_PROJECT_ID" )


def test_a_named_credentials_file_that_is_readable_is_ok_and_asks_nothing_else( tmp_path ):
    key = tmp_path / "key.json"; key.write_text( "{}" )
    rc, out, asked = _status( tmp_path, { **ON, "GOOGLE_APPLICATION_CREDENTIALS" : str( key ) } )
    assert ( rc, out, asked ) == ( 0, "OK:the file GOOGLE_APPLICATION_CREDENTIALS names", "" )


def test_a_named_credentials_file_that_cannot_be_read_is_reported_without_its_path( tmp_path ):
    rc, out, _ = _status( tmp_path, { **ON, "GOOGLE_APPLICATION_CREDENTIALS" : str( tmp_path / "gone.json" ) } )
    assert ( rc, out ) == ( 2, "UNREADABLE" )


def test_no_file_and_no_metadata_account_is_no_credentials( tmp_path ):
    rc, out, _ = _status( tmp_path, ON, metadata_rc=1 )
    assert ( rc, out ) == ( 3, "NOCRED" )


def test_a_container_that_cannot_be_asked_is_unknown( tmp_path ):
    rc, out, _ = _status( tmp_path, ON, docker_rc=1 )
    assert ( rc, out ) == ( 4, "UNKNOWN" )


def _preflight( venue, answer ):
    """The whole VM preflight with the overlay server present, its exec answering `answer`."""
    docker = venue[ "tmp" ] / "bin" / "docker"
    body   = docker.read_text().replace( 'ps) echo "$FAKE_CONTAINER" ;;', 'ps) echo "$FAKE_CONTAINER"; echo lupin-rest-test ;;' )
    first, rest = body.split( "\n", 1 )
    docker.write_text( f'{first}\ncase "$*" in "exec lupin-rest-test sh -c "*ANTHROPIC_VERTEX_PROJECT_ID*) printf %s "{answer}"; exit 0 ;; esac\n{rest}' )
    done = subprocess.run( [ "bash", PREFLIGHT, "--phase", "post" ], capture_output=True, text=True, env=venue[ "env" ], timeout=300 )
    return done.stdout


@pytest.mark.parametrize( "answer, tag, words", [
    ( "OK:the metadata server",          "[OK]",   "Vertex settings, credentials from the metadata server (configuration only: no model call made)" ),
    ( "MISSING:CLOUD_ML_REGION",         "[WARN]", "lacks CLOUD_ML_REGION, so Claude Code jobs there fail" ),
    ( "UNREADABLE",                      "[WARN]", "the file GOOGLE_APPLICATION_CREDENTIALS names cannot be read" ),
    ( "NOCRED",                          "[WARN]", "has no Google credentials" ),
    ( "something else",                  "[UNKN]", "could not read lupin-rest-test's Vertex settings" ),
] )
def test_the_vm_preflight_reports_the_test_servers_vertex_settings_and_never_blocks( venue, answer, tag, words ):
    out   = _preflight( venue, answer )
    lines = [ l for l in out.splitlines() if words in l ]
    assert lines and all( tag in l and "treated as blocking" not in l for l in lines ), out


def test_the_vm_preflight_says_nothing_when_the_test_server_is_not_on_the_host( venue ):
    done = subprocess.run( [ "bash", PREFLIGHT, "--phase", "post" ], capture_output=True, text=True, env=venue[ "env" ], timeout=300 )
    assert "Vertex settings, credentials from" not in done.stdout and "lupin-rest-test's Vertex settings" not in done.stdout
    assert "== C." in done.stdout
