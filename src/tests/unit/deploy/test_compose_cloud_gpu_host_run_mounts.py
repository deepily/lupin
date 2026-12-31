"""
A VM deploy must not depend on the run watcher having been installed.

The follower job's two folders are mounted in short form, which creates a missing host folder
where the long form with `create_host_path: false` stops `up`. The job then meets two empty
folders, and must fail saying no watcher answers, without writing a request.
"""

from pathlib import Path

import pytest
import yaml

from cosa.agents.host_run_follower import job as module
from cosa.agents.host_run_follower.host_port import HostRunFiles

REPO_ROOT = Path( __file__ ).resolve().parents[ 4 ]
BRIDGE    = "/mnt/lupin-data/projects-data/lupin/reuse-harness"


def test_both_folders_are_short_binds_so_a_missing_one_is_created():
    doc     = yaml.safe_load( ( REPO_ROOT / "docker-compose.cloud-gpu.yml" ).read_text( encoding="utf-8" ) )
    volumes = doc[ "services" ][ "lupin-rest" ][ "volumes" ]
    mounts  = [ v for v in volumes if BRIDGE in str( v ) ]
    assert mounts == [ f"{BRIDGE}/requests:{BRIDGE}/requests", f"{BRIDGE}/status:{BRIDGE}/status:ro" ]


def test_the_installer_gives_the_created_folders_their_owners():
    script = ( REPO_ROOT / "src/scripts/lib/reuse-harness-watcher-install.sh" ).read_text( encoding="utf-8" )
    assert 'install -d -o "$LOGIN_USER" -m 755 "$BRIDGE_DIR" "$BRIDGE_DIR/status"' in script
    assert 'install -d -o "$LOGIN_USER" -g "$CONTAINER_GID" -m 770 "$BRIDGE_DIR/requests"' in script


def test_a_job_on_a_vm_with_no_watcher_fails_saying_so_and_writes_nothing( tmp_path, monkeypatch ):
    ( tmp_path / "requests" ).mkdir()
    ( tmp_path / "status" ).mkdir()
    values = { module.POLL_KEY : 10, module.CLEANUP_WAIT_KEY : 1200 }
    monkeypatch.setattr( module, "required_positive_int", values.__getitem__ )
    order = { "arm" : "nothing", "model_id" : "some-model", "frozen_sha" : "a" * 40, "start_reds" : "r", "pilot" : True, "cap_working_days" : None }
    job   = module.HostRunFollowerJob( order, "u1", "person@example.com", "s1", host=HostRunFiles( folder=str( tmp_path ) ) )
    with pytest.raises( ValueError, match="no watcher is answering on this server's host, so nothing was started" ):
        job.do_all()
    assert list( ( tmp_path / "requests" ).iterdir() ) == [ ]
