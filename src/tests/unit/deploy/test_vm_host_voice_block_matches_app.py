"""
The VM's host cosa-voice entry reads the same INI block as the VM's :7999 container.

`lupin-vm.sh install-voice` used to run the installer with no block.
So the host MCP processes read [Lupin: Development] while lupin-rest-cloud-gpu read [Lupin: Testing-GCS].
Now the verb reads the block from docker-compose.cloud-gpu.yml and passes it as --config-block.

The lupin-vm.sh tests use --dry-run, which prints the remote command and runs nothing.
The installer tests run the real script and the real `claude` command against a throwaway home.

Venue: :7999-eligible. No SSH, no network, no real docker.
"""
import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

import cosa.utils.util as cu
from tests.unit.test_install_cosa_voice_keeps_reuse_settings import CLAUDE, SCRIPT, home, install, registered   # noqa: F401  (home is a fixture)

ROOT     = pathlib.Path( cu.get_project_root() )
LUPIN_VM = ROOT / "src/scripts/lupin-vm.sh"
COMPOSE  = ROOT / "docker-compose.cloud-gpu.yml"

# Pinned as a literal, not read from the compose file, so a test reading the file cannot agree with the script by construction.
APP_BLOCK = "Lupin:+Testing-GCS"


def _vm( lupin_vm=LUPIN_VM, **env ):
    """Ensures: runs `lupin-vm.sh --dry-run install-voice` and returns the finished process."""
    full = { k: v for k, v in os.environ.items() if k != "LUPIN_MCP_CONFIG_BLOCK" }
    full.update( { "LUPIN_GCP_PROJECT_ID": "dry-run-project", "LUPIN_SKIP_PREFLIGHT": "1", **env } )
    return subprocess.run( [ "bash", str( lupin_vm ), "--dry-run", "install-voice" ], capture_output=True, text=True, timeout=60, env=full )


def _installer_line( proc ):
    """Ensures: returns the one line of the printed remote command that runs the installer."""
    lines = [ l for l in ( proc.stdout + proc.stderr ).splitlines() if "install-cosa-voice.sh" in l ]
    assert len( lines ) == 1, proc.stdout + proc.stderr
    return lines[ 0 ].strip()


# ── the compose file says what the app reads ─────────────────────────────────

def test_the_vm_app_container_reads_the_pinned_block():
    services = yaml.safe_load( COMPOSE.read_text( encoding="utf-8" ) )[ "services" ]
    args     = services[ "lupin-rest" ][ "environment" ][ "LUPIN_CONFIG_MGR_CLI_ARGS" ]
    assert args.split()[ -1 ] == f"config_block_id={APP_BLOCK}", "the :7999 container's block moved; move APP_BLOCK with it"


# ── lupin-vm.sh install-voice ────────────────────────────────────────────────

def test_with_no_block_named_the_installer_gets_the_block_the_app_reads():
    proc = _vm()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _installer_line( proc ).endswith( f"install-cosa-voice.sh --config-block={APP_BLOCK}" )


def test_a_named_block_beats_the_compose_file():
    proc = _vm( LUPIN_MCP_CONFIG_BLOCK="Lupin:+Development" )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _installer_line( proc ).endswith( "--config-block=Lupin:+Development" )


def test_a_named_block_the_settings_file_lacks_is_refused():
    proc = _vm( LUPIN_MCP_CONFIG_BLOCK="Lupin:+Nope" )
    assert proc.returncode != 0
    assert "names no block" in proc.stderr and "install-cosa-voice.sh" not in proc.stdout + proc.stderr


@pytest.fixture
def scratch_vm( tmp_path ):
    """Ensures: a scratch checkout with lupin-vm.sh and the settings file, and no compose file."""
    ( tmp_path / "src/scripts" ).mkdir( parents=True )
    ( tmp_path / "src/conf" ).mkdir( parents=True )
    shutil.copy( LUPIN_VM, tmp_path / "src/scripts/lupin-vm.sh" )
    shutil.copy( ROOT / "src/conf/lupin-app.ini", tmp_path / "src/conf/lupin-app.ini" )
    return tmp_path


def test_the_scratch_copy_finds_the_block_when_the_compose_names_one( scratch_vm ):
    ( scratch_vm / "docker-compose.cloud-gpu.yml" ).write_text( 'X: "config_block_id=Lupin:+Testing"\n', encoding="utf-8" )
    proc = _vm( scratch_vm / "src/scripts/lupin-vm.sh" )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _installer_line( proc ).endswith( "--config-block=Lupin:+Testing" ), "the positive control for the two refusals below"


@pytest.mark.parametrize( "body", [ "nothing: here\n", 'A: "config_block_id=Lupin:+Testing"\nB: "config_block_id=Lupin:+Development"\n' ], ids=[ "none", "two" ] )
def test_a_compose_file_without_exactly_one_block_is_refused( scratch_vm, body ):
    ( scratch_vm / "docker-compose.cloud-gpu.yml" ).write_text( body, encoding="utf-8" )
    proc = _vm( scratch_vm / "src/scripts/lupin-vm.sh" )
    assert proc.returncode != 0
    assert "exactly one config_block_id" in proc.stderr and "install-cosa-voice.sh" not in proc.stdout + proc.stderr


def test_a_missing_compose_file_is_refused( scratch_vm ):
    proc = _vm( scratch_vm / "src/scripts/lupin-vm.sh" )
    assert proc.returncode != 0
    assert "cannot read" in proc.stderr


# ── install-cosa-voice.sh --config-block ─────────────────────────────────────

def _install_with( home, *args, **settings ):
    """Ensures: runs the installer with these arguments against the throwaway home."""
    env = { "HOME": str( home / "home" ), "PATH": f"{home / 'bin'}:/usr/bin:/bin", "LUPIN_ROOT": str( home / "root" ),
            "LUPIN_APP_SERVER_URL": "http://127.0.0.1:9", **settings }
    return subprocess.run( [ "bash", str( SCRIPT ), *args ], env=env, cwd=str( home ), capture_output=True, text=True, timeout=120 )


needs_claude = pytest.mark.skipif( CLAUDE is None, reason="the claude command is not on PATH, so the installer cannot register anything" )


@needs_claude
def test_the_installer_registers_the_block_it_is_given( home ):
    done = _install_with( home, f"--config-block={APP_BLOCK}" )
    assert done.returncode == 0, done.stdout[ -600: ]
    assert registered( home )[ "LUPIN_CONFIG_MGR_CLI_ARGS" ].endswith( f"config_block_id={APP_BLOCK}" )


@needs_claude
def test_the_argument_beats_the_environment_variable( home ):
    done = _install_with( home, f"--config-block={APP_BLOCK}", LUPIN_MCP_CONFIG_BLOCK="Lupin:+Development" )
    assert done.returncode == 0, done.stdout[ -600: ]
    assert registered( home )[ "LUPIN_CONFIG_MGR_CLI_ARGS" ].endswith( f"config_block_id={APP_BLOCK}" )


@needs_claude
def test_with_no_argument_the_default_is_still_development( home ):
    assert install( home ).returncode == 0
    assert registered( home )[ "LUPIN_CONFIG_MGR_CLI_ARGS" ].endswith( "config_block_id=Lupin:+Development" )


@pytest.mark.parametrize( "value", [ "", "Lupin: Testing", "Lupin:+X;rm" ], ids=[ "empty", "space", "semicolon" ] )
def test_a_block_with_characters_outside_the_id_set_is_refused_before_any_check( tmp_path, value ):
    done = subprocess.run( [ "bash", str( SCRIPT ), f"--config-block={value}" ], env={ "HOME": str( tmp_path ), "PATH": "/usr/bin:/bin" },
                           cwd=str( tmp_path ), capture_output=True, text=True, timeout=60 )
    assert done.returncode == 1
    assert "--config-block needs a block id" in done.stdout
    assert not ( tmp_path / ".claude.json" ).exists()
