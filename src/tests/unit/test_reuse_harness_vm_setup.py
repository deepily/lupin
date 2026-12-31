"""
The harness-setup verb of lupin-vm.sh: the clone, the sheet and the settings on the VM.

gcloud, sudo and install are stubs on the path, and the experiment folder is a folder of the test. The gcloud stub
runs each remote command in a shell, so the files asserted on are the ones the verb's own commands wrote. The bundle
is a real one, copied where the remote command reads it.
Venue: :7999 (unit).
"""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )

GCLOUD = r'''#!/bin/bash
echo "$*" >> "$STUB_CALLS"
if [ "$2" = scp ]; then cp "$3" "$STUB_BUNDLE"; exit 0; fi
while [ $# -gt 0 ]; do [ "$1" = "--command" ] && { cmd="$2"; break; }; shift; done
case "$cmd" in
    *HELD_BY*) [ -n "${CHECK_FAILS:-}" ] && exit 255; exec bash -c "$cmd" ;;
    "cp /tmp/lupin-wip.bundle"*) exit 0 ;;
esac
exec bash -c "${cmd//\/mnt\/lupin-data\/lupin-wip.bundle/$STUB_BUNDLE}"
'''
SUDO    = '#!/bin/bash\nexec "$@"\n'
INSTALL = '#!/bin/bash\nfor a in "$@"; do case "$a" in /*) mkdir -p "$a" ;; esac; done\n'
SETTINGS = { "LUPIN_REUSE_JEV_PACK_SIZE": "50", "LUPIN_REUSE_JEV_TOKEN_CEILING": "1000" }
# This host's own login and the VM's shared one. Neither may reach the experiment folder.
HOST_LOGIN  = { "LUPIN_TEST_DB_USER": "host-user-zz", "LUPIN_TEST_DB_PASSWORD": "host-password-zz", "JWT_SECRET_KEY": "host-signing-secret-zz" }
SHARED      = "shared-secret-zz"
ROLES       = ( "admin", "app", "host", "test" )


def git( repo, *args ):
    return subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@t", "-c", "user.name=t", *args ],
                           check=True, capture_output=True, text=True, timeout=30 ).stdout.strip()


@pytest.fixture
def host( tmp_path ):
    """A repo holding a copy of the script, a sheet folder, an experiment folder and a runner."""
    for name, text in ( ( "gcloud", GCLOUD ), ( "sudo", SUDO ), ( "install", INSTALL ) ):
        ( tmp_path / name ).write_text( text ); ( tmp_path / name ).chmod( 0o755 )
    repo = tmp_path / "lupin"
    ( repo / "src/scripts" ).mkdir( parents=True )
    shutil.copy( ROOT / "src/scripts/lupin-vm.sh", repo / "src/scripts/lupin-vm.sh" )
    shutil.copytree( ROOT / "src/scripts/lib", repo / "src/scripts/lib" )
    git( repo, "init", "-q" ); git( repo, "add", "." ); git( repo, "commit", "-qm", "one" ); git( repo, "branch", "-M", "pilot" )
    sheet = repo / "io/answer-sheet/sheet"
    sheet.mkdir( parents=True )
    for name, text in ( ( "freezes.jsonl", '{"name": "F1"}\n' ), ( "qualification.jsonl", '{"q": 1}\n' ), ( "boundary.json", '{"b": 1}\n' ) ):
        ( sheet / name ).write_text( text )
    shared = tmp_path / "etc-lupin-secrets"
    shared.mkdir()
    for role in ROLES: ( shared / f"db_{role}_password" ).write_text( SHARED )
    script = repo / "src/scripts/lupin-vm.sh"
    script.write_text( script.read_text().replace( 'TEST_SECRETS_DIR="/etc/lupin/secrets"', f'TEST_SECRETS_DIR="{shared}"' ) )
    git( repo, "commit", "-qam", "shared folder" )
    experiment = tmp_path / "vm/reuse-experiment"
    calls      = tmp_path / "calls.log"

    def run( *args, dry=False, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x",
                "STUB_CALLS": str( calls ), "STUB_BUNDLE": str( tmp_path / "vm.bundle" ),
                "LUPIN_VM_EXPERIMENT_DIR": str( experiment ), "LUPIN_VM_HOLD_DIR": str( tmp_path / "HOLD.d" ), **SETTINGS, **HOST_LOGIN, **extra }
        return subprocess.run( [ "bash", str( repo / "src/scripts/lupin-vm.sh" ), *( [ "--dry-run" ] if dry else [] ),
                                 "harness-setup", *args ], capture_output=True, text=True, env=env, timeout=60 )

    run.repo, run.sheet, run.experiment, run.calls, run.hold = repo, sheet, experiment, calls, tmp_path / "HOLD.d"
    return run


def variables( path ):
    """Read variables.env as systemd would read these double-quoted lines."""
    return { line.split( "=", 1 )[ 0 ]: line.split( "=", 1 )[ 1 ][ 1:-1 ] for line in path.read_text().splitlines() }


def test_the_verb_puts_the_clone_the_sheet_and_both_settings_files_on_the_vm( host ):
    done = host( "pilot" )
    assert done.returncode == 0, done.stdout + done.stderr
    clone = host.experiment / "lupin"
    assert git( clone, "rev-parse", "HEAD" ) == git( host.repo, "rev-parse", "pilot" )
    assert ( host.experiment / "runs" ).is_dir()
    copied = sorted( path.name for path in ( host.experiment / "answer-sheet" ).iterdir() )
    assert copied == [ "boundary.json", "freezes.jsonl", "qualification.jsonl" ]
    assert json.loads( ( host.experiment / "sheet-config.json" ).read_text() ) == { "folder": str( host.experiment / "answer-sheet" ), "learning": True }
    env_file = host.experiment / "variables.env"
    assert stat.S_IMODE( env_file.stat().st_mode ) == 0o600
    values = variables( env_file )
    assert [ values[ name ] for name in ( "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "PLAYWRIGHT_BROWSERS_PATH" ) ] == [
        f"{host.experiment}/{folder}" for folder in ( "uv-cache", "uv-python", "browsers" ) ]
    assert values[ "LUPIN_ROOT" ] == str( clone ) and values[ "DB_PORT" ] == "5433" and values[ "DB_HOST" ] == "localhost"
    assert values[ "LUPIN_CONFIG_MGR_CLI_ARGS" ].endswith( "config_block_id=Lupin:+Development" ) and len( values[ "JWT_SECRET_KEY" ] ) >= 32
    assert { name: values[ name ] for name in SETTINGS } == SETTINGS
    assert values[ "LUPIN_TEST_DB_USER" ] == "lupin_test" and values[ "LUPIN_TEST_DB_PASSWORD" ] == passwords( host )[ "test" ]
    signing = ( host.experiment / "secrets/jwt_secret" ).read_text().strip()
    assert values[ "JWT_SECRET_KEY" ] == signing and len( signing ) == 64
    assert not [ value for value in ( signing, passwords( host )[ "test" ] ) if value in host.calls.read_text() + done.stdout + done.stderr ]


def passwords( host ):
    """Return the experiment's password of each role, as written on the VM."""
    return { role: ( host.experiment / f"secrets/db_{role}_password" ).read_text().strip() for role in ROLES }


def test_the_database_passwords_are_made_on_the_vm_owner_only_and_kept_by_a_second_setup( host ):
    assert host( "pilot" ).returncode == 0
    first = passwords( host )
    assert len( set( first.values() ) ) == len( ROLES ) and all( len( value ) == 64 for value in first.values() )
    assert stat.S_IMODE( ( host.experiment / "secrets" ).stat().st_mode ) == 0o700
    assert { stat.S_IMODE( path.stat().st_mode ) for path in ( host.experiment / "secrets" ).iterdir() } == { 0o600 }
    assert host( "pilot" ).returncode == 0
    assert passwords( host ) == first


def test_nothing_of_the_shared_secrets_or_this_hosts_login_is_read_or_copied( host ):
    shared = host.repo.parent / "etc-lupin-secrets"
    for path in shared.iterdir(): path.chmod( 0 )
    done = host( "pilot" )
    assert done.returncode == 0, done.stdout + done.stderr
    written = "".join( path.read_text( errors="replace" ) for path in host.experiment.rglob( "*" ) if path.is_file() and ".git" not in path.parts )
    seen    = written + done.stdout + done.stderr + host.calls.read_text()
    assert not [ value for value in ( SHARED, *HOST_LOGIN.values() ) if value in seen ]
    assert str( shared ) not in host.calls.read_text()


def test_a_second_setup_moves_the_clone_and_keeps_a_sheet_the_vm_added_to( host ):
    assert host( "pilot" ).returncode == 0
    ( host.experiment / "answer-sheet/sheet.jsonl" ).write_text( "added on the VM\n" )
    ( host.repo / "new.txt" ).write_text( "" )
    git( host.repo, "add", "new.txt" ); git( host.repo, "commit", "-qm", "two" )
    signing = variables( host.experiment / "variables.env" )[ "JWT_SECRET_KEY" ]
    done = host( "pilot" )
    assert done.returncode == 0, done.stdout + done.stderr
    assert ( host.experiment / "lupin/new.txt" ).exists()
    assert ( host.experiment / "answer-sheet/sheet.jsonl" ).read_text() == "added on the VM\n"
    assert variables( host.experiment / "variables.env" )[ "JWT_SECRET_KEY" ] == signing


def test_a_sheet_with_entries_is_copied( host ):
    ( host.sheet / "sheet.jsonl" ).write_text( "entry\n" )
    assert host( "pilot" ).returncode == 0
    assert ( host.experiment / "answer-sheet/sheet.jsonl" ).read_text() == "entry\n"


@pytest.mark.parametrize( "name", [ "sheet.jsonl", "freezes.jsonl", "qualification.jsonl" ] )
def test_a_setup_that_would_drop_the_vms_entries_is_refused_and_sends_nothing( host, name ):
    ( host.sheet / "sheet.jsonl" ).write_text( "entry one\n" )
    assert host( "pilot" ).returncode == 0
    theirs = host.experiment / "answer-sheet" / name
    theirs.write_text( theirs.read_text() + '{"name": "added on the VM"}\n' )
    ( host.sheet / name ).write_text( ( host.sheet / name ).read_text() + '{"name": "added here"}\n' )
    before = { path.name: path.read_text() for path in ( host.experiment / "answer-sheet" ).iterdir() }
    ( host.repo / "new.txt" ).write_text( "" )
    git( host.repo, "add", "new.txt" ); git( host.repo, "commit", "-qm", "two" )
    done = host( "pilot" )
    assert done.returncode != 0 and f"{name} on the VM holds what" in done.stderr, done.stderr
    assert { path.name: path.read_text() for path in ( host.experiment / "answer-sheet" ).iterdir() } == before
    assert not ( host.experiment / "lupin/new.txt" ).exists()


def test_a_sheet_that_only_grew_here_replaces_the_vms( host ):
    ( host.sheet / "sheet.jsonl" ).write_text( "entry one\n" )
    assert host( "pilot" ).returncode == 0
    ( host.sheet / "sheet.jsonl" ).write_text( "entry one\nentry two\n" )
    done = host( "pilot" )
    assert done.returncode == 0, done.stdout + done.stderr
    assert ( host.experiment / "answer-sheet/sheet.jsonl" ).read_text() == "entry one\nentry two\n"


@pytest.mark.parametrize( "extra, why", [
    ( { "LUPIN_REUSE_JEV_PACK_SIZE": "" }, "set LUPIN_REUSE_JEV_PACK_SIZE" ),
    ( { "LUPIN_REUSE_JEV_TOKEN_CEILING": 'a"b' }, "LUPIN_REUSE_JEV_TOKEN_CEILING holds a quote" ),
    ( { "LUPIN_VM_SHEET_FREEZE": "F2" }, "no freeze point F2" ),
    ( { "LUPIN_VM_SHEET_FREEZE": "x" }, "not a freeze point name" ),
    ( { "LUPIN_VM_SHEET_SOURCE": "/no/such/folder" }, "no /no/such/folder/freezes.jsonl" ),
] )
def test_a_setup_that_cannot_be_completed_sends_nothing( host, extra, why ):
    done = host( "pilot", **extra )
    assert done.returncode != 0 and why in done.stderr, done.stderr
    assert not host.experiment.exists()
    assert not host.calls.exists() or all( "HELD_BY" in line for line in host.calls.read_text().splitlines() if line.startswith( "compute " ) )


@pytest.mark.parametrize( "args", [ (), ( "pilot", "extra" ), ( "a b", ), ( "-x", ) ] )
def test_anything_but_one_branch_is_refused( host, args ):
    done = host( *args )
    assert done.returncode != 0 and "harness-setup needs" in done.stderr and not host.calls.exists()


def test_a_dry_run_says_what_it_would_send_and_contacts_nothing( host ):
    done = host( "pilot", dry=True )
    assert done.returncode == 0, done.stderr
    assert "variables.env (mode 600) on stdin" in done.stdout and not host.calls.exists() and not host.experiment.exists()


def test_a_held_vm_refuses_the_setup_names_the_file_and_sends_nothing( host ):
    host.hold.mkdir()
    ( host.hold / "run-one" ).write_text( "" )
    done = host( "pilot" )
    assert done.returncode != 0 and "harness-setup refused: a run holds" in done.stderr
    assert str( host.hold / "run-one" ) in done.stderr and not host.experiment.exists()
    assert len( [ line for line in host.calls.read_text().splitlines() if line.startswith( "compute " ) ] ) == 1


def test_a_hold_check_that_cannot_be_made_refuses_the_setup( host ):
    done = host( "pilot", CHECK_FAILS="1" )
    assert done.returncode != 0 and "harness-setup refused: could not look for hold files" in done.stderr
    assert not host.experiment.exists()


def test_a_dry_run_says_it_would_refuse_a_held_vm( host ):
    assert "(dry-run) would refuse 'harness-setup' while any file is in" in host( "pilot", dry=True ).stdout
