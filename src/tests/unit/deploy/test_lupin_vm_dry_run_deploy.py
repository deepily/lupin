"""
`lupin-vm.sh --dry-run deploy` prints what it would do and contacts nothing.

The deploy arm ran its pre-deploy preflight over SSH and ignored the dry-run flag.
A dry run with a real project id reached the VM.

gcloud is a stub on the search path. It records every call, so no project is touched.
"""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) ) / "src" / "scripts" / "lupin-vm.sh"
ADDRESS = "operator@example.com"   # given explicitly, so no run reads the git-ignored cloud-run.env


@pytest.fixture
def gcloud_stub( tmp_path ):
    calls = tmp_path / "calls.log"
    stub  = tmp_path / "gcloud"
    stub.write_text( '#!/bin/bash\necho "$*" >> "$STUB_CALLS"\nexit 0\n' )
    stub.chmod( 0o755 )
    return tmp_path, calls


def _dry_run_deploy( gcloud_stub, **extra_env ):
    tmp_path, calls = gcloud_stub
    env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "STUB_CALLS": str( calls ),
            "LUPIN_GCP_PROJECT_ID": "a-real-looking-project", "LUPIN_VM_DEV_EMAIL": ADDRESS, "HOME": str( tmp_path ), **extra_env }
    out  = subprocess.run( [ "bash", str( SCRIPT ), "--dry-run", "deploy" ], capture_output=True, text=True, env=env )
    seen = calls.read_text().splitlines() if calls.exists() else [ ]
    return out, seen


def test_a_dry_run_deploy_contacts_the_vm_not_once( gcloud_stub ):
    out, seen = _dry_run_deploy( gcloud_stub )
    assert out.returncode == 0, out.stderr
    assert seen == [ ], seen


def test_a_dry_run_deploy_says_it_would_run_the_pre_deploy_preflight( gcloud_stub ):
    out, seen = _dry_run_deploy( gcloud_stub )
    assert "(dry-run) PRE-deploy preflight on VM" in out.stdout + out.stderr
    assert "preflight-vm.sh --phase pre" in out.stdout + out.stderr


def test_the_skip_flag_does_not_make_a_dry_run_contact_the_vm( gcloud_stub ):
    out, seen = _dry_run_deploy( gcloud_stub, LUPIN_SKIP_PREFLIGHT="1" )
    assert out.returncode == 0, out.stderr
    assert seen == [ ], seen


def test_a_dry_run_deploy_says_it_would_write_the_project_id_to_the_vm_env_file( gcloud_stub ):
    # A fresh VM aborts every compose call until LUPIN_GCP_PROJECT_ID is in cloud-gpu.env, and
    # nothing else writes it. The deploy must, before the preflight and the recreate.
    out, seen = _dry_run_deploy( gcloud_stub )
    text = out.stdout + out.stderr
    assert "would set LUPIN_GCP_PROJECT_ID" in text, text
    assert text.index( "would set LUPIN_GCP_PROJECT_ID" ) < text.index( "PRE-deploy preflight" )
    assert seen == [ ], seen


def _writing_ssh_calls( seen ):
    """Count the stub log's ssh calls, less the read-only hold file and kernel checks."""
    calls = [ line for line in seen.splitlines() if line.startswith( "compute ssh" ) ]
    assert sum( "HELD_BY" in line for line in calls ) == 1 and "HELD_BY" in calls[ 0 ], seen
    assert sum( "KERNEL-CHECK" in line for line in calls ) == 1 and "KERNEL-CHECK" in calls[ 1 ], seen
    return len( calls ) - 2


def test_a_failed_project_id_push_stops_the_deploy_before_anything_else_runs( gcloud_stub ):
    # Only the push-project-id ssh command mentions the variable. Make it fail, and the deploy must
    # exit non-zero having made that one call: no preflight, no bundle, no compose.
    tmp_path, calls = gcloud_stub
    ( tmp_path / "gcloud" ).write_text(
        '#!/bin/bash\necho "$*" >> "$STUB_CALLS"\ncase "$*" in *"set -e"*LUPIN_GCP_PROJECT_ID*) exit 1 ;; esac\nexit 0\n' )
    env  = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "STUB_CALLS": str( calls ),
             "LUPIN_GCP_PROJECT_ID": "a-real-looking-project", "LUPIN_VM_DEV_EMAIL": ADDRESS, "HOME": str( tmp_path ) }
    out  = subprocess.run( [ "bash", str( SCRIPT ), "deploy" ], capture_output=True, text=True, env=env )
    seen = calls.read_text()
    assert out.returncode != 0, out.stdout + out.stderr
    # The read-only hold file check and kernel settings check (row a863ee87) are the ssh calls allowed before the writes.
    assert _writing_ssh_calls( seen ) == 1 and "LUPIN_GCP_PROJECT_ID" in seen, seen
    assert not any( w in seen for w in ( "preflight", "compose", "bundle", "compute scp" ) ), seen


def test_a_dry_run_deploy_says_it_would_write_the_operator_address_and_never_prints_it( gcloud_stub ):
    # The cloud-gpu compose file requires LUPIN_DEV_EMAIL (row 5f745612), so the deploy writes it
    # before the preflight, as it does the project id. The address goes on stdin, never in the output.
    out, seen = _dry_run_deploy( gcloud_stub )
    text = out.stdout + out.stderr
    assert "would set LUPIN_DEV_EMAIL" in text, text
    assert text.index( "would set LUPIN_DEV_EMAIL" ) < text.index( "PRE-deploy preflight" )
    assert ADDRESS not in text and seen == [ ], text


def test_a_failed_operator_address_push_stops_the_deploy_before_the_preflight( gcloud_stub ):
    tmp_path, calls = gcloud_stub
    ( tmp_path / "gcloud" ).write_text(
        '#!/bin/bash\necho "$*" >> "$STUB_CALLS"\ncase "$*" in *"set -e"*LUPIN_DEV_EMAIL*) exit 1 ;; esac\nexit 0\n' )
    env  = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "STUB_CALLS": str( calls ),
             "LUPIN_GCP_PROJECT_ID": "a-real-looking-project", "LUPIN_VM_DEV_EMAIL": ADDRESS, "HOME": str( tmp_path ) }
    out  = subprocess.run( [ "bash", str( SCRIPT ), "deploy" ], capture_output=True, text=True, env=env )
    seen = calls.read_text()
    assert out.returncode != 0 and "could not put LUPIN_DEV_EMAIL" in out.stderr, out.stdout + out.stderr
    assert _writing_ssh_calls( seen ) == 2, seen
    assert not any( w in seen for w in ( "preflight", "compose", "bundle", "compute scp" ) ), seen
