"""
The claude-plans scope smoke test runs on the host and skips inside a server container.

Inside the :8000 container the served plans folder is a read-only mount, and ~/.claude is a separate volume.
So the probe the test writes can never appear in the listing. On the host the probe goes into the folder served.
"""

import json
import os

import pytest

from tests.smoke import test_external_scopes as scopes


def run_probe( monkeypatch, tmp_path, served ):
    """Ensures: runs the smoke test with home at tmp_path and a server listing its plans."""
    monkeypatch.setenv( "HOME", str( tmp_path ) )
    monkeypatch.setattr( scopes, "served_plans_path", lambda: served )
    plans = tmp_path / ".claude" / "plans"
    def fetch( path, token, query ):
        """Ensures: answers like the server, listing whatever the plans folder holds now."""
        return 200, "application/json", json.dumps( { "scope": "claude-plans", "entries": [ { "name": n } for n in os.listdir( plans ) ] } ).encode()
    monkeypatch.setattr( scopes, "_fetch", fetch )
    scopes.TestExternalScopes().test_claude_plans_scope_lists_root( "token", [ "claude-plans" ] )


def test_inside_a_server_container_the_probe_test_skips_and_names_why( monkeypatch, tmp_path ):
    mount = tmp_path / "var-external-claude-plans"
    mount.mkdir()
    with pytest.raises( pytest.skip.Exception, match="runs only on the host" ):
        run_probe( monkeypatch, tmp_path, str( mount ) )


def test_on_the_host_the_served_folder_is_not_there_and_the_probe_test_runs( monkeypatch, tmp_path ):
    run_probe( monkeypatch, tmp_path, str( tmp_path / "absent" ) )


def test_when_the_served_folder_is_the_writable_one_the_probe_test_runs( monkeypatch, tmp_path ):
    ( tmp_path / ".claude" / "plans" ).mkdir( parents=True )
    run_probe( monkeypatch, tmp_path, str( tmp_path / ".claude" / "plans" ) )


def test_the_served_path_is_read_from_the_configuration_file():
    assert scopes.served_plans_path() == "/var/external-claude/plans"
