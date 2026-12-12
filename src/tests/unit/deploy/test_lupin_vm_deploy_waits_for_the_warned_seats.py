"""
`lupin-vm.sh deploy --restart-not-before <epoch>` holds the restart until that second.

The wait function is read from the script source and run with `date` and `sleep` replaced, so no test waits.
The flag is checked through a dry run with a stubbed `gcloud`, and the call's place on the script text.
"""
import os
import pathlib
import re
import subprocess

import pytest

SCRIPT = pathlib.Path( os.environ[ "LUPIN_ROOT" ] ) / "src/scripts/lupin-vm.sh"
SOURCE = SCRIPT.read_text()


@pytest.mark.parametrize( "epoch, slept", [ ( 1120, "SLEPT 120" ), ( 1000, "" ), ( 900, "" ), ( 0, "" ) ] )
def test_the_wait_lasts_until_the_given_second_and_never_for_a_past_one( epoch, slept ):
    found = re.findall( r"^wait_for_epoch\(\) \{\n.*?^\}$", SOURCE, re.M | re.S )
    assert len( found ) == 1
    script = "set -eu\nlog() { :; }\ndate() { echo 1000; }\nsleep() { echo \"SLEPT $1\"; }\n" + found[ 0 ] + f"\nwait_for_epoch {epoch}\n"
    done   = subprocess.run( [ "bash", "-c", script ], capture_output=True, text=True )
    assert ( done.returncode, done.stdout.strip() ) == ( 0, slept ), done.stderr


def test_the_wait_comes_right_before_the_restart_is_sent():
    calls = [ m.start() for m in re.finditer( r'wait_for_epoch "\$RESTART_NOT_BEFORE"', SOURCE ) ]
    assert len( calls ) == 1
    after = SOURCE[ calls[ 0 ]: ].split( "\n" )
    assert after[ 1 ].strip().startswith( "log \"restarting" ) and after[ 2 ].strip().startswith( "gcloud compute ssh" )
    assert SOURCE.index( 'do_push_bundle "$DEPLOY_BRANCH" "reset"' ) < calls[ 0 ], "the two minutes overlap the deploy's own preparation"


def _dry_run( tmp_path, *args ):
    stub = tmp_path / "gcloud"
    stub.write_text( "#!/bin/bash\nexit 0\n" )
    stub.chmod( 0o755 )
    env = { **os.environ, "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "LUPIN_GCP_PROJECT_ID": "fake-project-for-tests", "LUPIN_VM_DEV_EMAIL": "operator@example.com" }
    return subprocess.run( [ "bash", str( SCRIPT ), "--dry-run", "deploy", *args ], capture_output=True, text=True, env=env, timeout=120 )


def test_the_flag_takes_its_value_and_leaves_the_branch_and_the_other_flag_alone( tmp_path ):
    done = _dry_run( tmp_path, "HEAD", "--discard-vm-changes", "--restart-not-before", "99999999999" )
    assert done.returncode == 0, done.stderr
    said = done.stdout + done.stderr
    assert "deploy-discards" in said and "would hold the restart until epoch second 99999999999" in said


def test_a_deploy_without_the_flag_holds_nothing( tmp_path ):
    done = _dry_run( tmp_path, "HEAD" )
    assert done.returncode == 0 and "would hold the restart" not in done.stdout + done.stderr


@pytest.mark.parametrize( "args", [ [ "--restart-not-before" ], [ "--restart-not-before", "soon" ], [ "--restart-not-before", "" ] ] )
def test_a_missing_or_unreadable_second_is_refused( tmp_path, args ):
    done = _dry_run( tmp_path, *args )
    assert done.returncode != 0 and "needs an epoch second" in done.stderr
