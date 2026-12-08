"""
The dev bounce and dev test preflight warn when the dev venv's SDK is off the pin.

A raised pin reaches the container image through a rebuild, and reaches the host venv through nothing.
The warning names the one command that installs the pinned version there.

The venv's python is a stub. No network, no install, no container.
"""
import os
import subprocess

import pytest

import cosa.utils.util as cu

ROOT = cu.get_project_root()
LIB  = f"{ROOT}/src/scripts/lib/preflight-dev-sdk-probe.sh"

HARNESS = '''
set -u
say_ok()   { echo "OK $1"; }
say_warn() { echo "WARN $1"; }
remedy()   { echo "REMEDY $1"; }
. "$1"
probe_dev_sdk "$2"
'''


def _tree( tmp_path, pin='"claude-agent-sdk==0.2.190",', installed="0.2.190" ):
    """A checkout with a pyproject and, unless `installed` is None, a venv at that version."""
    tree = tmp_path / "tree"; tree.mkdir()
    ( tree / "pyproject.toml" ).write_text( f"dependencies = [\n    {pin}\n]\n" )
    if installed is not None:
        python = tree / ".venv" / "bin" / "python"; python.parent.mkdir( parents=True )
        python.write_text( f"#!/bin/bash\nprintf '%s' '{installed}'\n" ); python.chmod( 0o755 )
    return tree


def _reading( tree ):
    done = subprocess.run( [ "bash", "-c", HARNESS, "x", LIB, str( tree ) ], capture_output=True, text=True, env=dict( os.environ ), timeout=60 )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_venv_at_the_pin_is_ok( tmp_path ):
    assert _reading( _tree( tmp_path ) ) == "OK dev venv claude-agent-sdk is at the pin, 0.2.190\n"


def test_a_venv_behind_the_pin_warns_and_names_the_one_command( tmp_path ):
    tree = _tree( tmp_path, installed="0.2.177" )
    assert _reading( tree ) == (
        "WARN dev venv claude-agent-sdk is 0.2.177, pyproject.toml pins 0.2.190\n"
        f"REMEDY bash {tree}/src/scripts/lib/sync-host-sdk-pin.sh {tree}/pyproject.toml {tree}/.venv\n" )


def test_a_venv_without_the_package_warns_as_not_installed( tmp_path ):
    assert _reading( _tree( tmp_path, installed="" ) ).startswith( "WARN dev venv claude-agent-sdk is not installed," )


@pytest.mark.parametrize( "kwargs, words", [
    ( { "installed" : None },       "has no venv to read" ),
    ( { "pin" : '"fastapi",' },     "names no single claude-agent-sdk pin" ),
] )
def test_a_reading_it_cannot_make_warns_and_never_passes( tmp_path, kwargs, words ):
    out = _reading( _tree( tmp_path, **kwargs ) )
    assert out.startswith( "WARN " ) and words in out and "OK" not in out


@pytest.mark.parametrize( "script, call", [
    ( "bounce-dev-server.sh",        'probe_dev_sdk "$( cd -- "${SCRIPT_DIR}/../.." && pwd )"' ),
    ( "preflight-test-container.sh", 'probe_dev_sdk "$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )/../.." && pwd )"' ),
] )
def test_both_dev_scripts_run_the_reading( script, call ):
    text = open( f"{ROOT}/src/scripts/{script}", encoding="utf-8" ).read()
    assert "lib/preflight-dev-sdk-probe.sh" in text
    assert call in text
