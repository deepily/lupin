"""
Tests for lupin-vm.sh kernel-settings-check and the deploy step that runs it.

The verb sends a commit's settings files to the Lupin kernel's own checker on the VM. A fault the checker names stops
a deploy; a checker that is missing or cannot run only warns. The gcloud stub from the overlay tests runs the remote
command locally. It maps the VM's kernel checkout onto a fake one, whose checker records what it was handed.
"""

import hashlib
import os
import subprocess

import pytest

from tests.unit.deploy.test_vm_test_server_overlay import ROOT, SCRIPT, vm  # noqa: F401  (vm is a fixture)


KERNEL_CHECKER = "src/captures/t15_kernel_settings_for_lupin_files.py"
SETTINGS       = "src/conf/" + "lupin-app" + ".ini"

# Stands in for the kernel's checker: records its arguments, the folder and the settings file's sha, then answers as
# FAKE_KC_RC says.
FAKE_KC = r'''import hashlib, os, sys
args  = sys.argv[ 1: ]
lupin = args[ args.index( "--lupin" ) + 1 ]
with open( os.path.join( lupin, os.environ[ "FAKE_KC_SETTINGS" ] ), "rb" ) as f: sha = hashlib.sha256( f.read() ).hexdigest()
with open( os.environ[ "FAKE_KC_LOG" ], "a" ) as f: f.write( " ".join( args ) + "\n" + lupin + "\n" + sha + "\n" )
rc = int( os.environ.get( "FAKE_KC_RC", "0" ) )
if os.environ.get( "FAKE_KC_CRASH" ): print( "Traceback (most recent call last):\nModuleNotFoundError: No module named 'x'" ); sys.exit( 1 )
print( { 0: "0 faults in x", 1: "fault: missing or blank: kernel k\n1 faults in x" }.get( rc, "Traceback: boom" ) )
sys.exit( rc )
'''


@pytest.fixture
def kernel( tmp_path ):
    """A fake kernel checkout whose checker records its arguments and the file it was sent."""
    root = tmp_path / "uhw"
    ( root / "src" / "captures" ).mkdir( parents=True )
    ( root / KERNEL_CHECKER ).write_text( FAKE_KC )
    log = tmp_path / "kc.log"
    return { "root": root, "log": log,
             "env": { "stub_kernel": str( root ), "fake_kc_log": str( log ), "fake_kc_settings": SETTINGS } }


def _head_settings_sha():
    blob = subprocess.run( [ "git", "show", f"HEAD:{SETTINGS}" ], cwd=ROOT, capture_output=True, check=True ).stdout
    return hashlib.sha256( blob ).hexdigest()


def test_the_check_sends_heads_settings_to_the_checker_in_a_temporary_folder_it_then_removes( vm, kernel ):
    done, _ = vm( SCRIPT, "kernel-settings-check", remote=True, fake_kc_rc="0", **kernel[ "env" ] )
    assert done.returncode == 0, done.stderr
    args, folder, sha = kernel[ "log" ].read_text().splitlines()[ :3 ]
    assert args == f"--check --lupin {folder} --block Lupin: Testing"
    assert sha == _head_settings_sha() and not os.path.exists( folder )
    assert "[OK]    the kernel's settings check found no fault in HEAD" in done.stdout + done.stderr


def test_findings_of_a_suspended_check_are_counted_in_a_warning_and_stop_nothing( vm, kernel ):
    ( kernel[ "root" ] / KERNEL_CHECKER ).write_text( "print( 'suspended: a\\nsuspended: b\\n0 faults in x are enforced while the check is suspended' )\n" )
    done, _ = vm( SCRIPT, "kernel-settings-check", remote=True, **kernel[ "env" ] )
    out = done.stdout + done.stderr
    assert done.returncode == 0 and "found no fault" not in out
    assert "[WARN]  the kernel's settings check is suspended, so it refuses nothing; HEAD has 2 finding(s)" in out


def test_a_fault_the_kernel_checker_names_exits_one( vm, kernel ):
    done, _ = vm( SCRIPT, "kernel-settings-check", remote=True, fake_kc_rc="1", **kernel[ "env" ] )
    out = done.stdout + done.stderr
    assert done.returncode == 1 and "fault: missing or blank: kernel k" in out
    assert "[FAIL]  the kernel's settings check found a fault in HEAD" in out


@pytest.mark.parametrize( "case, says", [
    ( "missing", "no kernel checker at" ), ( "exits-2", "(exit 2)" ), ( "crashes-with-exit-1", "ModuleNotFoundError" ),
] )
def test_a_kernel_checker_that_is_missing_or_cannot_run_is_not_checked_and_exits_three( vm, kernel, case, says ):
    # Python exits 1 on a crash, the code a named fault uses; only the checker's own count line tells them apart.
    if case == "missing": ( kernel[ "root" ] / KERNEL_CHECKER ).unlink()
    crash = { "fake_kc_crash": "1" } if case == "crashes-with-exit-1" else {}
    done, _ = vm( SCRIPT, "kernel-settings-check", remote=True, fake_kc_rc="2", **crash, **kernel[ "env" ] )
    out = done.stdout + done.stderr
    assert done.returncode == 3 and "[WARN]  the kernel's settings check did NOT run" in out and says in out


def test_the_check_refuses_more_than_one_ref( vm ):
    done, _ = vm( SCRIPT, "kernel-settings-check", "HEAD", "HEAD~1" )
    assert done.returncode != 0 and "takes at most one ref" in done.stderr


def _deploy( vm, kernel, rc ):
    """Run a real deploy whose remote steps are no-ops, except the kernel check, run locally."""
    return vm( SCRIPT, "deploy", fake_kc_rc=rc, stub_remote_only=KERNEL_CHECKER, **kernel[ "env" ] )


def test_a_deploy_whose_commit_the_kernel_checker_faults_stops_before_anything_is_touched( vm, kernel ):
    done, calls = _deploy( vm, kernel, "1" )
    out = done.stdout + done.stderr
    assert done.returncode != 0 and "PRE-deploy kernel settings check FAILED" in out
    assert "push-project-id" not in out and "firewall" not in out and "bundle" not in calls


@pytest.mark.parametrize( "how", [ "missing", "crashes-with-exit-1" ] )
def test_a_deploy_goes_on_with_a_loud_warning_when_the_kernel_checker_cannot_run( vm, kernel, how ):
    if how == "missing": ( kernel[ "root" ] / KERNEL_CHECKER ).unlink()
    crash = { "fake_kc_crash": "1" } if how != "missing" else {}
    done, _ = vm( SCRIPT, "deploy", fake_kc_rc="1", stub_remote_only=KERNEL_CHECKER, **crash, **kernel[ "env" ] )
    out = done.stdout + done.stderr
    warn = out.index( "WARN: the kernel's settings were NOT checked (above); the deploy goes on." )
    assert "PRE-deploy kernel settings check FAILED" not in out
    assert out.index( "PRE-deploy IAP firewall check" ) > warn


def test_the_deploy_checks_the_kernel_settings_after_the_secrets_and_before_the_pre_preflight( vm ):
    done, _ = vm( SCRIPT, "--dry-run", "deploy" )
    out = done.stdout + done.stderr
    kernel_line = f"PRE-deploy kernel settings check: git archive HEAD {SETTINGS} src/conf/lupin-app-splainer.ini"
    assert out.index( "PRE-deploy secret check" ) < out.index( kernel_line ) < out.index( "PRE-deploy preflight on VM" )


def test_lupin_skip_preflight_skips_the_kernel_check_too( vm, kernel ):
    done, calls = vm( SCRIPT, "deploy", fake_kc_rc="1", stub_remote_only=KERNEL_CHECKER, lupin_skip_preflight="1", **kernel[ "env" ] )
    assert "kernel settings check" not in done.stdout + done.stderr and not kernel[ "log" ].exists()
