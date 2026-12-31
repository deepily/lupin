"""
Crew trees of a run on a seat account, whose run tree is a git repository of its own.
"""

import json
from pathlib import Path

import pytest

from lupin_mcp import session_spawner
from lupin_mcp.reuse_harness import seat_wrapper
from tests.unit.test_a_run_profile_binds_every_seat_of_a_run import (
    _Config, _Runner, _git, _head, _no_ambient_profile, _real_spawn, _trees, _write_profile, repo
)


@pytest.fixture
def wrapper_tree( repo, tmp_path ):
    """A run tree as the seat wrapper makes it, without the provisioning script."""
    main, _ = repo
    home = tmp_path / "seat-home"
    home.mkdir()
    bundle = tmp_path / "start.bundle"
    assert _git( "bundle", "create", str( bundle ), "HEAD", cwd=main ).returncode == 0
    with open( bundle, "rb" ) as source: seat_wrapper.put_start( home, "r42", source, None )
    tree = seat_wrapper.tree_of( home, "r42" )
    for args in ( [ "rm", "-q", "src/scripts/provision-seat-worktree.sh" ],
                  [ "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "-m", "no script here" ] ):
        assert _git( *args, cwd=tree ).returncode == 0
    return home, tree


def _seat_profile( tmp_path, run_tree ):
    """A run profile with a seat object, as a seat account's run has."""
    settings = tmp_path / "seat-settings.json"
    settings.write_text( "{}" )
    seat = { "settings_file": str( settings ), "mcp_file": str( tmp_path / "seat-mcp.json" ),
             "setting_sources": [ "project" ], "server_url": "http://127.0.0.1:9999" }
    return _write_profile( tmp_path, run_tree, seat=seat )


def test_a_seat_accounts_crew_trees_are_cut_in_the_runs_own_repository_and_trusted( monkeypatch, repo, wrapper_tree, tmp_path ):
    main, worktree = repo
    home, run_tree = wrapper_tree
    ( home / ".claude.json" ).write_text( json.dumps( { "theme": "dark", "projects": { "/other": { "x": 1 } } } ) )
    monkeypatch.setenv( "HOME", str( home ) )
    result, _ = _real_spawn( monkeypatch, main, _seat_profile( tmp_path, run_tree ), tmp_path / "s1", count=2 )
    trees = [ s[ "work_dir" ] for s in result[ "spawned" ] ]
    for tree in trees:
        assert Path( tree ).parent == ( run_tree / ".claude" / "worktrees" ).resolve()
        assert _head( tree ) == _head( run_tree )
    assert _trees( main ) == [ str( main.resolve() ), str( worktree.resolve() ) ]
    data = json.loads( ( home / ".claude.json" ).read_text() )
    assert data[ "theme" ] == "dark"
    assert data[ "projects" ] == { "/other": { "x": 1 }, **{ tree: { "hasTrustDialogAccepted": True } for tree in trees } }


def test_a_settings_file_that_cannot_take_the_trust_starts_no_seat( monkeypatch, repo, wrapper_tree, tmp_path ):
    main, _ = repo
    home, run_tree = wrapper_tree
    ( home / ".claude.json" ).write_text( json.dumps( { "projects": [] } ) )
    monkeypatch.setenv( "HOME", str( home ) )
    monkeypatch.setattr( session_spawner, "_resolve_project_root", lambda project: str( main ) )
    runner = _Runner()
    with pytest.raises( ValueError, match="could not be trusted" ):
        session_spawner.spawn_sessions( 1, "brief", "mgr-sid", script_path="launch.sh", project="demo",
                                        runner=runner, session_dir=tmp_path / "s1", dry_run=False,
                                        fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config,
                                        run_profile=_seat_profile( tmp_path, run_tree ) )
    assert runner.calls == []


def test_a_run_without_a_seat_object_writes_no_trust( monkeypatch, repo, tmp_path ):
    main, run_tree = repo
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv( "HOME", str( home ) )
    _real_spawn( monkeypatch, main, _write_profile( tmp_path, run_tree ), tmp_path / "s1" )
    assert not ( home / ".claude.json" ).exists()
