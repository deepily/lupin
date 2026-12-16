"""
The hold files of lupin-vm.sh.

A file in the hold folder on the VM stops every verb that would change or stop the VM.
The verb names each file and changes nothing.

gcloud and sudo are stubs on the path. The stub runs the hold check on a folder of the test. It fails every
other gcloud call, so a verb that gets past the check stops at its first real step.
Venue: :7999 (unit).
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT   = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
SCRIPT = ROOT / "src" / "scripts" / "lupin-vm.sh"

GCLOUD = r'''#!/bin/bash
echo "$*" >> "$STUB_CALLS"
case "$*" in *HELD_BY*) ;; *) exit 1 ;; esac
[ -n "${CHECK_FAILS:-}" ] && exit 255
while [ $# -gt 0 ]; do [ "$1" = "--command" ] && { cmd="$2"; break; }; shift; done
exec bash -c "$cmd"
'''
SUDO = '#!/bin/bash\nexec "$@"\n'

GUARDED = [ ( "deploy", ), ( "push-bundle", "--checkout" ), ( "push-repo", "REPO" ), ( "push-env", ), ( "install-voice", ),
            ( "svc", "up" ), ( "svc", "down" ), ( "svc", "restart" ), ( "vm-stop", ), ( "vm-suspend", ) ]


def name_of( verb ):
    """The name the refusal gives a verb: its words, without the local path push-repo takes."""
    return " ".join( word for word in verb if word != "REPO" )


def git( repo, *args ):
    subprocess.run( [ "git", "-C", str( repo ), *args ], check=True, capture_output=True, timeout=30 )


@pytest.fixture
def vm( tmp_path ):
    """A small repo holding a copy of the script, a hold folder and a runner for a verb."""
    for name, text in ( ( "gcloud", GCLOUD ), ( "sudo", SUDO ) ):
        ( tmp_path / name ).write_text( text ); ( tmp_path / name ).chmod( 0o755 )
    for name in ( ".bash_aliases", ".bash_aliases_to_uc.py" ): ( tmp_path / name ).write_text( "" )
    # A full copy of what the verbs read from their own checkout, so push-bundle bundles this repo, not Lupin.
    repo = tmp_path / "lupin"
    for relative in ( "src/scripts/lupin-vm.sh", "src/conf/env-contract.tsv", "src/conf/lupin-app.ini", "docker-compose.yml" ):
        ( repo / relative ).parent.mkdir( parents=True, exist_ok=True )
        shutil.copy( ROOT / relative, repo / relative )
    shutil.copytree( ROOT / "src/scripts/lib", repo / "src/scripts/lib" )
    git( repo, "init", "-q" ); git( repo, "add", "." ); git( repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "one" )
    hold, calls = tmp_path / "HOLD.d", tmp_path / "calls.log"

    def run( *verb, dry=False, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "STUB_CALLS": str( calls ),
                "LUPIN_GCP_PROJECT_ID": "proj-x", "LUPIN_VM_HOLD_DIR": str( hold ), "LUPIN_SKIP_PREFLIGHT": "1",
                "LUPIN_VM_DEV_EMAIL": "operator@example.com", "LUPIN_MCP_CONFIG_BLOCK": "Lupin:+Development", **extra }
        args = [ str( repo ) if word == "REPO" else word for word in verb ]
        done = subprocess.run( [ "bash", str( repo / "src/scripts/lupin-vm.sh" ), *( [ "--dry-run" ] if dry else [] ), *args ],
                               capture_output=True, text=True, env=env, timeout=60 )
        seen = calls.read_text() if calls.exists() else ""
        return done, [ line for line in seen.splitlines() if line.startswith( "compute " ) ]

    run.hold = hold
    return run


@pytest.mark.parametrize( "verb", GUARDED, ids=name_of )
def test_a_held_vm_refuses_the_verb_names_every_file_and_does_nothing_else( vm, verb ):
    vm.hold.mkdir()
    ( vm.hold / "run-one" ).write_text( "" ); ( vm.hold / ".run-two" ).write_text( "" )
    done, seen = vm( *verb )
    assert done.returncode != 0, done.stdout + done.stderr
    assert f"{name_of( verb )} refused: a run holds" in done.stderr
    assert str( vm.hold / "run-one" ) in done.stderr and str( vm.hold / ".run-two" ) in done.stderr
    assert len( seen ) == 1 and "HELD_BY" in seen[ 0 ], seen


@pytest.mark.parametrize( "verb", GUARDED, ids=name_of )
@pytest.mark.parametrize( "folder", [ "absent", "empty" ] )
def test_without_a_hold_file_the_verb_goes_on_past_the_check( vm, verb, folder ):
    if folder == "empty": vm.hold.mkdir()
    done, seen = vm( *verb )
    assert "refused" not in done.stderr, done.stderr
    assert "HELD_BY" in seen[ 0 ] and len( seen ) > 1, seen


@pytest.mark.parametrize( "verb", GUARDED, ids=name_of )
def test_a_check_that_cannot_be_made_refuses_the_verb( vm, verb ):
    done, seen = vm( *verb, CHECK_FAILS="1" )
    assert done.returncode != 0
    assert f"{name_of( verb )} refused: could not look for hold files" in done.stderr
    assert len( seen ) == 1, seen


@pytest.mark.parametrize( "verb", GUARDED, ids=name_of )
def test_a_dry_run_says_it_would_refuse_and_contacts_nothing( vm, verb ):
    done, seen = vm( *verb, dry=True )
    assert f"(dry-run) would refuse '{name_of( verb )}' while any file is in" in done.stdout, done.stdout + done.stderr
    assert seen == [ ], seen


@pytest.mark.parametrize( "verb", [ ( "svc", "status" ), ( "svc", "logs" ), ( "push-bundle", ), ( "shell", ), ( "run", "true" ), ( "vm-status", ) ], ids=name_of )
def test_a_verb_that_changes_nothing_under_a_run_does_not_look_for_hold_files( vm, verb ):
    vm.hold.mkdir()
    ( vm.hold / "run-one" ).write_text( "" )
    done, seen = vm( *verb )
    assert seen and not any( "HELD_BY" in line for line in seen ), seen
    assert "a run holds" not in done.stderr


def test_the_default_hold_folder_is_the_one_on_the_vm_data_disk( tmp_path ):
    env  = { "PATH": os.environ[ "PATH" ], "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x" }
    done = subprocess.run( [ "bash", str( SCRIPT ), "--dry-run", "vm-stop" ], capture_output=True, text=True, env=env, timeout=30 )
    assert "lupin-host-test:/mnt/lupin-data/reuse-experiment/HOLD.d" in done.stdout, done.stdout + done.stderr
