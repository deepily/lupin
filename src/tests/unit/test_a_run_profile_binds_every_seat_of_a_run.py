"""
A run profile binds every seat of a run to its model, its deny rules and its head commit.

These test the run profile and the crew trees.
They are the first two build steps in section 13.10 of the reuse detection remediation plan.

The run profile is accepted when a child's command carries the pinned model and the deny rules.
The deny rules include the three helper tools, a grandchild's command carries them too, and TaskCreate is not denied.
A different model, or an unreadable profile, refuses the spawn. Without a profile the command is the same as before.

The crew trees are accepted when, in a real temporary repository, the crew tree's commit equals the run's head.
In that repository the main checkout and the run tree differ. A failed tree refuses the spawn.
A leftover tree is never reused.

The crew tree tests run the real provisioning script and real git in a temporary repository.
Only the project-name lookup and the launcher are stood down. The launcher is replaced by an
injected runner, so no tmux session and no child start.
"""

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from lupin_mcp import run_profile, session_spawner
from lupin_mcp.reuse_harness import seat_wrapper
from cosa.utils import seat_worktree

MODEL       = "stub-pinned-model"      # a stub: the profile compares ids as given, so no real model id is needed
REUSE_RULES = [ "mcp__cosa-voice__check_exists", "mcp__cosa-voice__fetch_similar" ]


def _repo_under_test():
    """The tree the code under test came from, asked of the module."""
    return Path( session_spawner.__file__ ).resolve().parents[ 2 ]


def _git( *args, cwd ):
    return subprocess.run( [ "git", *args ], cwd=cwd, capture_output=True, text=True )


def _head( tree ):
    return _git( "rev-parse", "HEAD", cwd=tree ).stdout.strip()


def _write_profile( folder, run_tree, **overrides ):
    """Ensures: writes a valid profile with overrides into folder and returns its path."""
    data = { "run_id": "r42", "run_tree": str( run_tree ), "model": MODEL,
             "deny_rules": list( REUSE_RULES ), "may_spawn": True }
    data.update( overrides )
    path = Path( folder ) / "run-profile.json"
    path.write_text( json.dumps( data ) )
    return str( path )


class _Config:
    def get( self, key, default=None ):
        return "quiet"


class _Runner:
    """Records every launch; starts nothing."""
    def __init__( self ):
        self.calls = []

    def __call__( self, argv, env=None ):
        self.calls.append( ( argv, env ) )
        return subprocess.CompletedProcess( argv, 0, "", "" )


def _spawn( session_dir, runner, count=1, dry_run=True, **kwargs ):
    return session_spawner.spawn_sessions( count, "brief {index}", "mgr-sid", script_path="launch.sh", project=None,
                                           runner=runner, session_dir=Path( session_dir ), dry_run=dry_run,
                                           fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config, **kwargs )


def _deny_of( argv ):
    """Ensures: returns the deny list of the --settings argument in argv."""
    return json.loads( argv[ argv.index( "--settings" ) + 1 ] )[ "permissions" ][ "deny" ]


@pytest.fixture( autouse=True )
def _no_ambient_profile( monkeypatch ):
    """A profile in the test process's own environment would change every case below."""
    monkeypatch.delenv( run_profile.RUN_PROFILE_ENV, raising=False )


# ---------------------------------------------------------------------------
# Step 1: the child's command
# ---------------------------------------------------------------------------
def test_a_child_carries_the_pinned_model_and_every_deny_rule( tmp_path ):
    runner  = _Runner()
    profile = _write_profile( tmp_path, tmp_path )
    result  = _spawn( tmp_path, runner, run_profile=profile )
    argv, env = runner.calls[ 0 ]

    assert argv[ argv.index( "--model" ) + 1 ] == MODEL
    assert argv.index( "--settings" ) == argv.index( "--model" ) + 2, "the deny rules come right after --model"
    deny = _deny_of( argv )
    assert deny == REUSE_RULES + [ "Agent", "Task", "Workflow" ]
    assert "TaskCreate" not in deny
    assert env[ run_profile.RUN_PROFILE_ENV ] == profile
    assert result[ "model" ] == MODEL and result[ "spawned" ][ 0 ][ "model" ] == MODEL
    assert result[ "run_id" ] == "r42"
    assert result[ "spawned" ][ 0 ][ "session_name" ] == "cc-reviewer-mgr-sid-r42-1"


def test_a_grandchild_is_bound_by_the_same_profile( tmp_path, monkeypatch ):
    """The child's voice server gets the variable from the launcher; its own spawn applies it."""
    child_runner = _Runner()
    _spawn( tmp_path, child_runner, run_profile=_write_profile( tmp_path, tmp_path ) )
    child_argv, child_env = child_runner.calls[ 0 ]

    # The launcher carries the variable across tmux into the child.
    script = _repo_under_test() / "src" / "scripts" / "start-cc-with-tmux.sh"
    done   = subprocess.run( [ "bash", str( script ), "--dry-run", "--headless", "grandchild-test" ],
                             capture_output=True, text=True, timeout=30,
                             env={ "PATH": os.environ[ "PATH" ], "LUPIN_ROOT": str( _repo_under_test() ),
                                   "HOME": str( tmp_path ), **child_env } )
    assert done.returncode == 0, done.stderr
    [ line ] = [ l for l in done.stdout.splitlines() if l.startswith( "PERSONA-ENV:" ) ]
    assert f"LUPIN_RUN_PROFILE={child_env[ run_profile.RUN_PROFILE_ENV ]}" in shlex.split( line )

    # The child's own spawn reads it from its environment: no argument names the profile.
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, child_env[ run_profile.RUN_PROFILE_ENV ] )
    grandchild_runner = _Runner()
    _spawn( tmp_path / "grandchild", grandchild_runner )
    argv, env = grandchild_runner.calls[ 0 ]
    assert argv[ argv.index( "--model" ) + 1 ] == MODEL
    assert _deny_of( argv ) == _deny_of( child_argv )
    assert env[ run_profile.RUN_PROFILE_ENV ] == child_env[ run_profile.RUN_PROFILE_ENV ]


def test_the_launcher_hands_the_child_claude_the_model_and_the_deny_rules( tmp_path ):
    runner = _Runner()
    _spawn( tmp_path, runner, run_profile=_write_profile( tmp_path, tmp_path ) )
    argv, env = runner.calls[ 0 ]
    script = _repo_under_test() / "src" / "scripts" / "start-cc-with-tmux.sh"
    done   = subprocess.run( [ "bash", str( script ), *argv[ 2: ] ], capture_output=True, text=True, timeout=30,
                             env={ "PATH": os.environ[ "PATH" ], "LUPIN_ROOT": str( _repo_under_test() ),
                                   "HOME": str( tmp_path ), **env } )
    assert done.returncode == 0, done.stderr
    # The dry run prints the pane command inside double quotes, so the JSON arrives escaped twice;
    # what is checked is the order of the words and that every rule is in the settings word.
    claude = done.stdout[ done.stdout.index( "claude --model" ): ]
    assert claude.startswith( f"claude --model {MODEL} --settings " )
    settings_word = claude.split( " " )[ 4 ]
    for rule in _deny_of( argv ):
        assert rule in settings_word.replace( "\\", "" ), rule


def test_a_different_model_refuses_the_spawn( tmp_path ):
    runner = _Runner()
    with pytest.raises( ValueError, match="pins model" ):
        _spawn( tmp_path, runner, run_profile=_write_profile( tmp_path, tmp_path ), model="stub-other-model" )
    assert runner.calls == []


def test_a_tier_name_is_not_the_pinned_id( tmp_path ):
    runner = _Runner()
    with pytest.raises( ValueError, match="pins model" ):
        _spawn( tmp_path, runner, run_profile=_write_profile( tmp_path, tmp_path ), model="opus" )
    assert runner.calls == []


def test_the_pinned_id_asked_for_by_name_is_accepted( tmp_path ):
    runner = _Runner()
    _spawn( tmp_path, runner, run_profile=_write_profile( tmp_path, tmp_path ), model=MODEL )
    assert runner.calls[ 0 ][ 0 ][ runner.calls[ 0 ][ 0 ].index( "--model" ) + 1 ] == MODEL


def test_an_unreadable_profile_refuses_the_spawn( tmp_path ):
    runner = _Runner()
    with pytest.raises( ValueError, match="cannot be read" ):
        _spawn( tmp_path, runner, run_profile=str( tmp_path / "missing.json" ) )
    assert runner.calls == []


def test_an_unreadable_profile_named_by_the_environment_refuses_the_spawn( tmp_path, monkeypatch ):
    ( tmp_path / "broken.json" ).write_text( "{ not json" )
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( tmp_path / "broken.json" ) )
    runner = _Runner()
    with pytest.raises( ValueError, match="cannot be read" ):
        _spawn( tmp_path, runner )
    assert runner.calls == []


def test_a_seat_of_a_run_that_may_not_spawn_is_refused( tmp_path, monkeypatch ):
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, _write_profile( tmp_path, tmp_path, may_spawn=False ) )
    runner = _Runner()
    with pytest.raises( ValueError, match="does not allow its seats to spawn" ):
        _spawn( tmp_path, runner )
    assert runner.calls == []


def test_the_harness_starts_the_seat_of_a_no_spawn_run_and_denies_it_the_spawn_tool( tmp_path ):
    runner = _Runner()
    _spawn( tmp_path, runner, run_profile=_write_profile( tmp_path, tmp_path, may_spawn=False ) )
    assert _deny_of( runner.calls[ 0 ][ 0 ] )[ -1 ] == run_profile.SPAWN_TOOL_RULE


def test_without_a_profile_the_command_is_the_same_as_before( tmp_path ):
    runner = _Runner()
    result = _spawn( tmp_path, runner, model="stub-model" )
    argv, env = runner.calls[ 0 ]
    assert argv == [ "bash", "launch.sh", "--headless", "--dry-run", "cc-reviewer-mgr-sid-1",
                     "--model", "stub-model", "--prompt", "brief 1" ]
    assert env[ run_profile.RUN_PROFILE_ENV ] == ""
    assert result[ "run_id" ] is None


def test_a_blank_profile_argument_applies_none_even_when_the_environment_names_one( tmp_path, monkeypatch ):
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, _write_profile( tmp_path, tmp_path ) )
    runner = _Runner()
    _spawn( tmp_path, runner, run_profile="" )
    argv, env = runner.calls[ 0 ]
    assert "--settings" not in argv and "--model" not in argv
    assert env[ run_profile.RUN_PROFILE_ENV ] == ""


def test_without_a_profile_the_launcher_blanks_the_variable( tmp_path ):
    """A tmux server born in a run freezes its value; the blank -e keeps it from a later seat."""
    script = _repo_under_test() / "src" / "scripts" / "start-cc-with-tmux.sh"
    done   = subprocess.run( [ "bash", str( script ), "--dry-run", "--headless", "blank-test" ],
                             capture_output=True, text=True, timeout=30,
                             env={ "PATH": os.environ[ "PATH" ], "LUPIN_ROOT": str( _repo_under_test() ),
                                   "HOME": str( tmp_path ) } )
    assert done.returncode == 0, done.stderr
    [ line ] = [ l for l in done.stdout.splitlines() if l.startswith( "PERSONA-ENV:" ) ]
    assert "LUPIN_RUN_PROFILE=" in shlex.split( line )


# ---------------------------------------------------------------------------
# The spawn tool: the profile's model wins over the INI keys
# ---------------------------------------------------------------------------
@pytest.fixture
def spawn_tool( monkeypatch ):
    """Ensures: returns the spawn tool's function and the dict its inner call is recorded in."""
    import importlib
    cv_mcp   = importlib.import_module( "lupin_mcp.cosa_voice_mcp" )
    captured = {}

    def _spy_spawn( count, task_prompt, sid, *, model=None, **_kw ):
        captured[ "model" ] = model
        return { "spawned": [], "model": model }

    monkeypatch.setattr( cv_mcp, "_wait_for_sender_id", lambda: "sender" )
    monkeypatch.setattr( cv_mcp, "_get_cc_metadata",   lambda: { "session_id": "abc12345" } )
    monkeypatch.setattr( cv_mcp, "_spawn_config_mgr",  lambda: None )
    monkeypatch.setattr( cv_mcp, "_spawn_script_path", lambda: "/s.sh" )
    monkeypatch.setattr( session_spawner, "resolve_manager_identity", lambda meta, fallback_session_id=None: ( "mgr-sid", "Rio" ) )
    monkeypatch.setattr( session_spawner, "resolve_spawn_config",
                         lambda mgr: { "spawn_cap": 8, "spawn_models": { "reviewer": "stub-sonnet", "default": "stub-sonnet" } } )
    monkeypatch.setattr( session_spawner, "spawn_sessions", _spy_spawn )
    return cv_mcp.spawn_sessions.fn, captured


def test_under_a_profile_the_tool_passes_on_no_ini_model( spawn_tool, monkeypatch, tmp_path ):
    fn, captured = spawn_tool
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( tmp_path / "run-profile.json" ) )
    fn( 1, "t", role="reviewer" )
    assert captured[ "model" ] is None, "the INI's model would be refused as different from the profile's"


def test_under_a_profile_the_tool_passes_on_an_explicit_model( spawn_tool, monkeypatch, tmp_path ):
    fn, captured = spawn_tool
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( tmp_path / "run-profile.json" ) )
    fn( 1, "t", role="reviewer", model="stub-other" )
    assert captured[ "model" ] == "stub-other"


def test_without_a_profile_the_tool_still_reads_the_ini( spawn_tool ):
    fn, captured = spawn_tool
    fn( 1, "t", role="reviewer" )
    assert captured[ "model" ] == "stub-sonnet"


# ---------------------------------------------------------------------------
# Step 2: crew trees from the run's head, in a real temporary repository
# ---------------------------------------------------------------------------
@pytest.fixture
def repo( tmp_path ):
    """
    A real repository with the real provisioning scripts, and a run tree one commit ahead.

    Ensures: returns ( main checkout, run tree ) as Paths, with different head commits.
    """
    main = tmp_path / "projects" / "demo"
    ( main / "src" / "scripts" / "lib" ).mkdir( parents=True )
    for script in ( "provision-seat-worktree.sh", "link-worktree-venv.sh" ):
        shutil.copy( _repo_under_test() / "src" / "scripts" / script, main / "src" / "scripts" / script )
    shutil.copy( _repo_under_test() / "src" / "scripts" / "lib" / "worktree-link-lib.sh",
                 main / "src" / "scripts" / "lib" / "worktree-link-lib.sh" )
    for args in ( [ "init", "-q" ], [ "config", "user.email", "t@example.com" ], [ "config", "user.name", "t" ],
                  [ "add", "-A" ], [ "commit", "-q", "-m", "seed" ] ):
        assert _git( *args, cwd=main ).returncode == 0
    run_tree = tmp_path / "runs" / "r42" / "tree"
    run_tree.parent.mkdir( parents=True )
    assert _git( "worktree", "add", "-q", "--detach", str( run_tree ), "HEAD", cwd=main ).returncode == 0
    ( run_tree / "client.py" ).write_text( "# the run's own work\n" )
    assert _git( "add", "client.py", cwd=run_tree ).returncode == 0
    assert _git( "commit", "-q", "-m", "run work", cwd=run_tree ).returncode == 0
    assert _head( run_tree ) != _head( main )
    return main, run_tree


def _real_spawn( monkeypatch, main, profile, session_dir, count=1 ):
    monkeypatch.setattr( session_spawner, "_resolve_project_root", lambda project: str( main ) )
    runner = _Runner()
    result = session_spawner.spawn_sessions( count, "brief", "mgr-sid", script_path="launch.sh", project="demo",
                                             runner=runner, session_dir=Path( session_dir ), dry_run=False,
                                             fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config,
                                             run_profile=profile )
    return result, runner


def test_the_crew_tree_is_at_the_runs_head_not_the_main_checkouts( monkeypatch, repo, tmp_path ):
    main, run_tree = repo
    result, runner = _real_spawn( monkeypatch, main, _write_profile( tmp_path, run_tree ), tmp_path / "s1" )
    seat = result[ "spawned" ][ 0 ]
    assert seat[ "worktree_status" ] == "created"
    assert Path( seat[ "work_dir" ] ).parent == ( main / ".claude" / "worktrees" ).resolve()
    assert _head( seat[ "work_dir" ] ) == _head( run_tree )
    assert ( Path( seat[ "work_dir" ] ) / "client.py" ).is_file()
    argv = runner.calls[ 0 ][ 0 ]
    assert argv[ argv.index( "--work-dir" ) + 1 ] == seat[ "work_dir" ]


def test_the_crew_tree_follows_the_runs_current_head( monkeypatch, repo, tmp_path ):
    main, run_tree = repo
    ( run_tree / "later.py" ).write_text( "# merged later\n" )
    _git( "add", "later.py", cwd=run_tree )
    _git( "commit", "-q", "-m", "a later merge", cwd=run_tree )
    result, _ = _real_spawn( monkeypatch, main, _write_profile( tmp_path, run_tree ), tmp_path / "s1" )
    assert _head( result[ "spawned" ][ 0 ][ "work_dir" ] ) == _head( run_tree )


def test_two_crew_seats_get_two_fresh_trees_at_the_runs_head( monkeypatch, repo, tmp_path ):
    main, run_tree = repo
    result, _ = _real_spawn( monkeypatch, main, _write_profile( tmp_path, run_tree ), tmp_path / "s1", count=2 )
    trees = [ s[ "work_dir" ] for s in result[ "spawned" ] ]
    assert len( set( trees ) ) == 2
    assert { _head( t ) for t in trees } == { _head( run_tree ) }


def test_a_leftover_tree_is_never_reused( monkeypatch, repo, tmp_path ):
    """A tree left by the first spawn is not handed to a second spawn that does not know it."""
    main, run_tree = repo
    profile   = _write_profile( tmp_path, run_tree )
    first, _  = _real_spawn( monkeypatch, main, profile, tmp_path / "s1" )
    second, _ = _real_spawn( monkeypatch, main, profile, tmp_path / "s2" )
    assert first[ "spawned" ][ 0 ][ "session_name" ] == "cc-reviewer-mgr-sid-r42-1"
    assert second[ "spawned" ][ 0 ][ "session_name" ] == "cc-reviewer-mgr-sid-r42-2"
    assert second[ "spawned" ][ 0 ][ "work_dir" ] != first[ "spawned" ][ 0 ][ "work_dir" ]
    assert second[ "spawned" ][ 0 ][ "worktree_status" ] == "created"


def test_a_folder_in_the_seats_place_is_skipped_too( monkeypatch, repo, tmp_path ):
    main, run_tree = repo
    ( main / ".claude" / "worktrees" / "seat-cc-reviewer-mgr-sid-r42-1" ).mkdir( parents=True )
    result, _ = _real_spawn( monkeypatch, main, _write_profile( tmp_path, run_tree ), tmp_path / "s1" )
    assert result[ "spawned" ][ 0 ][ "session_name" ] == "cc-reviewer-mgr-sid-r42-2"


@pytest.fixture
def wrapper_tree( repo, tmp_path ):
    """A run tree as the seat wrapper makes it: a new repository holding the start commit."""
    main, _ = repo
    home = tmp_path / "seat-home"
    home.mkdir()
    bundle = tmp_path / "start.bundle"
    assert _git( "bundle", "create", str( bundle ), "HEAD", cwd=main ).returncode == 0
    with open( bundle, "rb" ) as source: seat_wrapper.put_start( home, "r42", source, None )
    return home, seat_wrapper.tree_of( home, "r42" )


def _seat_profile( tmp_path, run_tree ):
    """A run profile with a seat object, as a seat account's run has."""
    settings = tmp_path / "seat-settings.json"
    settings.write_text( "{}" )
    seat = { "settings_file": str( settings ), "mcp_file": str( tmp_path / "seat-mcp.json" ),
             "setting_sources": [ "project" ], "server_url": "http://127.0.0.1:9999" }
    return _write_profile( tmp_path, run_tree, seat=seat )


def test_a_seat_accounts_crew_trees_are_cut_in_the_runs_own_repository_and_trusted( monkeypatch, repo, wrapper_tree, tmp_path ):
    main, _ = repo
    home, run_tree = wrapper_tree
    ( home / ".claude.json" ).write_text( json.dumps( { "theme": "dark", "projects": { "/other": { "x": 1 } } } ) )
    monkeypatch.setenv( "HOME", str( home ) )
    result, _ = _real_spawn( monkeypatch, main, _seat_profile( tmp_path, run_tree ), tmp_path / "s1", count=2 )
    trees = [ s[ "work_dir" ] for s in result[ "spawned" ] ]
    for tree in trees:
        assert Path( tree ).parent == ( run_tree / ".claude" / "worktrees" ).resolve()
        assert _head( tree ) == _head( run_tree )
    assert _trees( main ) == [ str( main.resolve() ), str( repo[ 1 ].resolve() ) ]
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


def test_a_failed_second_tree_launches_no_seat_at_all( monkeypatch, repo, tmp_path ):
    """Every tree is made before any child starts, so a refusal leaves no seat running."""
    main, run_tree = repo
    real  = seat_worktree.provision_seat_worktree
    calls = []
    def _second_fails( main_root, seat_name, base_tree=None, script_root=None ):
        calls.append( seat_name )
        if len( calls ) == 2:
            return { "provisioned": False, "status": "failed", "work_dir": None, "drift_behind": None,
                     "exit_code": 5, "message": "boom" }
        return real( main_root, seat_name, base_tree=base_tree, script_root=script_root )
    monkeypatch.setattr( session_spawner, "provision_seat_worktree", _second_fails )
    monkeypatch.setattr( session_spawner, "_resolve_project_root", lambda project: str( main ) )
    runner = _Runner()
    with pytest.raises( ValueError, match="failed: boom" ):
        session_spawner.spawn_sessions( 2, "brief", "mgr-sid", script_path="launch.sh", project="demo",
                                        runner=runner, session_dir=tmp_path / "s1", dry_run=False,
                                        fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config,
                                        run_profile=_write_profile( tmp_path, run_tree ) )
    assert runner.calls == []


def test_no_main_checkout_refuses_the_spawn( tmp_path ):
    """project=None leaves nothing to cut a tree in, which a run cannot accept."""
    runner = _Runner()
    with pytest.raises( ValueError, match="no_target" ):
        _spawn( tmp_path, runner, dry_run=False, run_profile=_write_profile( tmp_path, tmp_path ) )
    assert runner.calls == []


# ---------------------------------------------------------------------------
# Step 8: the run's first seat sits in the run's own tree (seat_tree)
# ---------------------------------------------------------------------------
def _trees( main ):
    """Ensures: returns the paths git lists as worktrees of main."""
    listed = _git( "worktree", "list", "--porcelain", cwd=main ).stdout
    return [ line.split( " ", 1 )[ 1 ] for line in listed.splitlines() if line.startswith( "worktree " ) ]


def test_without_seat_tree_a_real_spawn_still_cuts_a_tree_of_its_own( monkeypatch, repo, tmp_path ):
    """Pins today's spawn, the path every manager uses: one new tree, and the exact command."""
    main, _ = repo
    monkeypatch.setattr( session_spawner, "_resolve_project_root", lambda project: str( main ) )
    before = _trees( main )
    runner = _Runner()
    result = session_spawner.spawn_sessions( 1, "brief {index}", "mgr-sid", script_path="launch.sh", project="demo",
                                             runner=runner, session_dir=tmp_path / "s1", dry_run=False, model="stub-model",
                                             fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config )
    seat = result[ "spawned" ][ 0 ]
    tree = str( ( main / ".claude" / "worktrees" / "seat-cc-reviewer-mgr-sid-1" ).resolve() )
    assert seat[ "worktree_status" ] == "created" and seat[ "work_dir" ] == tree
    assert sorted( _trees( main ) ) == sorted( before + [ tree ] )
    argv, env = runner.calls[ 0 ]
    assert argv == [ "bash", "launch.sh", "--headless", "--work-dir", tree, "cc-reviewer-mgr-sid-1",
                     "--model", "stub-model", "--prompt", "brief 1" ]
    assert env[ run_profile.RUN_PROFILE_ENV ] == ""


def test_the_first_seat_sits_in_the_run_tree_and_no_tree_is_made( monkeypatch, repo, tmp_path ):
    main, run_tree = repo
    monkeypatch.setattr( session_spawner, "_resolve_project_root", lambda project: str( main ) )
    before = _trees( main )
    runner = _Runner()
    result = session_spawner.spawn_sessions( 1, "brief", "r42", script_path="launch.sh", project="demo",
                                             runner=runner, session_dir=tmp_path / "s1", dry_run=False,
                                             fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config,
                                             run_profile=_write_profile( tmp_path, run_tree ), seat_tree=str( run_tree ) )
    seat = result[ "spawned" ][ 0 ]
    assert seat[ "worktree_status" ] == "existing" and seat[ "work_dir" ] == str( run_tree.resolve() )
    assert _trees( main ) == before, "no tree is cut for a seat that sits in the run tree"
    argv, env = runner.calls[ 0 ]
    assert argv[ argv.index( "--work-dir" ) + 1 ] == str( run_tree.resolve() )
    assert argv[ argv.index( "--model" ) + 1 ] == MODEL
    assert env[ "COSA_VOICE_SPAWNED_BY" ] == "r42"


def test_a_dry_run_with_seat_tree_names_that_tree( tmp_path ):
    runner = _Runner()
    result = _spawn( tmp_path, runner, seat_tree=str( tmp_path ) )
    assert result[ "spawned" ][ 0 ][ "worktree_status" ] == "existing"
    assert result[ "spawned" ][ 0 ][ "work_dir" ] == str( tmp_path.resolve() )


@pytest.mark.parametrize( "count, folder, message", [ ( 2, ".", "exactly one session" ), ( 1, "nowhere", "not an existing directory" ) ] )
def test_a_seat_tree_that_cannot_be_honoured_launches_nothing( tmp_path, count, folder, message ):
    runner = _Runner()
    with pytest.raises( ValueError, match=message ):
        _spawn( tmp_path, runner, count=count, seat_tree=str( tmp_path / folder ) )
    assert runner.calls == []


def test_a_seat_tree_other_than_the_profiles_run_tree_is_refused( tmp_path ):
    other = tmp_path / "other"
    other.mkdir()
    runner = _Runner()
    with pytest.raises( run_profile.RunProfileError, match="is not the run tree" ):
        _spawn( tmp_path, runner, run_profile=_write_profile( tmp_path, tmp_path ), seat_tree=str( other ) )
    assert runner.calls == []


# ---------------------------------------------------------------------------
# The provisioning script's --from mode, called directly
# ---------------------------------------------------------------------------
def _provision( main, *args ):
    return subprocess.run( [ "bash", str( main / "src" / "scripts" / "provision-seat-worktree.sh" ), str( main ), *args ],
                           capture_output=True, text=True, timeout=60 )


@pytest.mark.parametrize( "args", [ [ "s", "--from" ], [ "s", "--from", "x", "extra" ], [ "s", "--sideways" ] ] )
def test_the_script_refuses_malformed_arguments( repo, args ):
    main, _ = repo
    done = _provision( main, *args )
    assert done.returncode == 2 and "ERROR" in done.stderr


def test_the_script_refuses_a_run_tree_that_is_not_a_directory( repo, tmp_path ):
    main, _ = repo
    done = _provision( main, "s", "--from", str( tmp_path / "nowhere" ) )
    assert done.returncode == 2 and "not a directory" in done.stderr


def test_the_script_refuses_a_run_tree_with_no_commit( tmp_path ):
    main = tmp_path / "bare"
    ( main / "src" / "scripts" / "lib" ).mkdir( parents=True )
    shutil.copy( _repo_under_test() / "src" / "scripts" / "provision-seat-worktree.sh", main / "src" / "scripts" )
    shutil.copy( _repo_under_test() / "src" / "scripts" / "lib" / "worktree-link-lib.sh", main / "src" / "scripts" / "lib" )
    _git( "init", "-q", cwd=main )
    done = _provision( main, "s", "--from", str( main ) )
    assert done.returncode == 2 and "no commit" in done.stderr


def test_the_script_reports_a_registered_tree_as_leftover( repo ):
    main, run_tree = repo
    first  = _provision( main, "seat-x", "--from", str( run_tree ) )
    second = _provision( main, "seat-x", "--from", str( run_tree ) )
    assert "STATUS=created" in first.stdout
    assert second.returncode == 0 and "STATUS=leftover" in second.stdout


def test_a_crew_tree_is_locked_with_its_seat_name( repo ):
    main, run_tree = repo
    _provision( main, "seat-y", "--from", str( run_tree ) )
    listed = _git( "worktree", "list", "--porcelain", cwd=main ).stdout
    assert "locked lupin-seat:seat-y" in listed


# ---------------------------------------------------------------------------
# The profile file itself
# ---------------------------------------------------------------------------
def test_a_written_profile_reads_back_as_a_seat_reads_it( tmp_path ):
    path    = str( tmp_path / "run-profile.json" )
    profile = run_profile.write_run_profile( path, "r7", str( tmp_path ), MODEL, ( "Agent", ), False )
    assert profile == run_profile.read_run_profile( path )
    assert ( profile[ "run_id" ], profile[ "deny_rules" ], profile[ "may_spawn" ] ) == ( "r7", [ "Agent" ], False )


def test_a_profile_is_never_written_over( tmp_path ):
    path = str( tmp_path / "run-profile.json" )
    run_profile.write_run_profile( path, "r7", str( tmp_path ), MODEL, [], True )
    with pytest.raises( FileExistsError ):
        run_profile.write_run_profile( path, "r8", str( tmp_path ), MODEL, [], True )
    assert run_profile.read_run_profile( path )[ "run_id" ] == "r7"


def test_a_written_profile_no_seat_could_honour_is_refused( tmp_path ):
    with pytest.raises( run_profile.RunProfileError ):
        run_profile.write_run_profile( str( tmp_path / "p.json" ), "r7", str( tmp_path / "missing" ), MODEL, [], True )


def test_a_valid_profile_reads_back( tmp_path ):
    profile = run_profile.read_run_profile( _write_profile( tmp_path, tmp_path, deny_rules=[ " Bash(rm:*) " ] ) )
    assert profile == { "path": str( tmp_path / "run-profile.json" ), "run_id": "r42", "run_tree": os.path.realpath( tmp_path ),
                        "model": MODEL, "deny_rules": [ "Bash(rm:*)" ], "may_spawn": True }


@pytest.mark.parametrize( "overrides, message", [
    ( { "run_id": None },                   "'run_id' must be a str" ),
    ( { "run_id": True },                   "'run_id' must be a str" ),
    ( { "may_spawn": "yes" },               "'may_spawn' must be a bool" ),
    ( { "may_spawn": 1 },                   "'may_spawn' must be a bool" ),
    ( { "deny_rules": "Agent" },            "'deny_rules' must be a list" ),
    ( { "run_id": "../escape" },            "run_id" ),
    ( { "run_id": "r" * 65 },               "run_id" ),
    ( { "run_tree": "relative/tree" },      "must be an absolute path" ),
    ( { "run_tree": "/no/such/tree/here" }, "must be an absolute path" ),
    ( { "model": "  " },                    "model is blank" ),
    ( { "deny_rules": [ "Agent", " " ] },   "non-blank text" ),
    ( { "deny_rules": [ 7 ] },              "non-blank text" ),
] )
def test_a_profile_that_cannot_be_honoured_is_refused( tmp_path, overrides, message ):
    with pytest.raises( run_profile.RunProfileError, match=message ):
        run_profile.read_run_profile( _write_profile( tmp_path, overrides.pop( "run_tree", tmp_path ), **overrides ) )


def test_a_profile_that_is_not_an_object_is_refused( tmp_path ):
    ( tmp_path / "list.json" ).write_text( "[]" )
    with pytest.raises( run_profile.RunProfileError, match="not a JSON object" ):
        run_profile.read_run_profile( str( tmp_path / "list.json" ) )


def test_the_variable_is_read_from_the_process_environment_by_default( monkeypatch ):
    monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, " /x/run-profile.json " )
    assert run_profile.run_profile_path_from_env() == "/x/run-profile.json"
    assert run_profile.run_profile_path_from_env( {} ) is None
    assert run_profile.run_profile_path_from_env( { run_profile.RUN_PROFILE_ENV: "  " } ) is None


def test_a_rule_named_twice_is_denied_once( tmp_path ):
    profile = run_profile.read_run_profile( _write_profile( tmp_path, tmp_path, deny_rules=[ "Task", "Agent", "X" ] ) )
    assert run_profile.seat_deny_rules( profile ) == [ "Task", "Agent", "X", "Workflow" ]


def test_the_smoke_test_runs( capsys ):
    run_profile.quick_smoke_test()
    assert "✗" not in capsys.readouterr().out


@pytest.mark.parametrize( "route", [ None, "max" ] )
def test_a_model_route_is_kept_when_given( tmp_path, route ):
    profile = run_profile.write_run_profile( str( tmp_path / "p.json" ), "run-1", str( tmp_path ), "stub-model", [], False, model_route=route )
    assert profile.get( "model_route" ) == route and ( "model_route" in profile ) == ( route is not None )


def test_a_model_route_that_is_not_known_is_refused( tmp_path ):
    with pytest.raises( run_profile.RunProfileError, match="model_route" ):
        run_profile.write_run_profile( str( tmp_path / "p.json" ), "run-1", str( tmp_path ), "stub-model", [], False, model_route="other" )


def test_a_profile_naming_vertex_is_refused( tmp_path ):
    with pytest.raises( run_profile.RunProfileError, match="model_route vertex is refused" ):
        run_profile.write_run_profile( str( tmp_path / "p.json" ), "run-1", str( tmp_path ), "stub-model", [], False, model_route="vertex" )


# ---- the seat object (row 98bc8f2e) ----

SEAT = { "setting_sources" : [ "project", "local" ], "server_url" : "http://127.0.0.1:8123" }


def seat_profile( tmp_path, **changes ):
    """Write a profile with a seat object and its settings file, and return its path."""
    settings = tmp_path / "settings.json"
    settings.write_text( json.dumps( { "hooks" : { "Stop" : [] }, "permissions" : { "deny" : [ "nothing-denied-here-is-kept" ] } } ) )
    path = tmp_path / "profile.json"
    seat = { **SEAT, "settings_file" : str( settings ), "mcp_file" : str( tmp_path / "mcp.json" ), **changes }
    path.write_text( json.dumps( { "run_id" : "run-1", "run_tree" : str( tmp_path ), "model" : "m", "deny_rules" : [ "X" ], "may_spawn" : True, "seat" : seat } ) )
    return str( path )


def test_a_profile_with_a_seat_object_gives_every_seat_the_same_files_and_the_profiles_deny_rules( tmp_path ):
    profile = run_profile.read_run_profile( seat_profile( tmp_path ) )
    args    = run_profile.seat_claude_args( profile )
    settings = json.loads( args[ args.index( "--settings" ) + 1 ] )
    assert settings[ "hooks" ] == { "Stop" : [] } and settings[ "permissions" ][ "deny" ] == run_profile.seat_deny_rules( profile )
    assert args[ -5: ] == [ "--mcp-config", str( tmp_path / "mcp.json" ), "--strict-mcp-config", "--setting-sources", "project,local" ] and args[ :2 ] == [ "--model", "m" ]


def test_a_profile_without_a_seat_object_has_the_arguments_it_always_had( tmp_path ):
    path = tmp_path / "p.json"
    run_profile.write_run_profile( str( path ), "run-1", str( tmp_path ), "m", [ "X" ], True )
    profile = run_profile.read_run_profile( str( path ) )
    assert "seat" not in profile and run_profile.seat_claude_args( profile ) == [ "--model", "m", "--settings", json.dumps( { "permissions" : { "deny" : run_profile.seat_deny_rules( profile ) } }, separators=( ",", ":" ) ) ]
    assert run_profile.seat_of_environment( { run_profile.RUN_PROFILE_ENV : str( path ) } ) is None


@pytest.mark.parametrize( "changes, said", [
    ( { "settings_file" : "relative.json" }, "absolute" ), ( { "mcp_file" : "relative.json" }, "absolute" ), ( { "setting_sources" : [] }, "non-empty" ),
    ( { "setting_sources" : [ "user" ] }, "non-empty" ), ( { "setting_sources" : [ "project", "user" ] }, "non-empty" ),
    ( { "server_url" : "http://127.0.0.1:1@other.host" }, "nothing else" ), ( { "server_url" : "http://other.host:80" }, "nothing else" ), ( { "server_url" : "https://127.0.0.1:80" }, "nothing else" ),
    ( { "server_url" : "http://127.0.0.1" }, "nothing else" ), ( { "server_url" : "http://127.0.0.1:80/x" }, "nothing else" ), ( { "server_url" : "http://127.0.0.1:80?a=1" }, "nothing else" ),
    ( { "server_url" : "http://127.0.0.1:99999" }, "nothing else" ), ( { "server_url" : "http://127.0.0.1:80#x" }, "nothing else" ), ( { "server_url" : 5 }, "must be a str" ),
    ( { "setting_sources" : "project" }, "must be a list" ) ] )
def test_a_seat_object_that_could_reach_beyond_its_run_or_load_the_users_settings_is_refused( tmp_path, changes, said ):
    with pytest.raises( run_profile.RunProfileError, match=said ): run_profile.read_run_profile( seat_profile( tmp_path, **changes ) )


def test_the_slash_form_of_the_address_is_accepted_and_a_settings_file_that_cannot_be_read_refuses_the_spawn( tmp_path ):
    assert run_profile.read_run_profile( seat_profile( tmp_path, server_url="http://127.0.0.1:8123/" ) )[ "seat" ][ "server_url" ].endswith( ":8123/" )
    profile = run_profile.read_run_profile( seat_profile( tmp_path ) )
    os.remove( profile[ "seat" ][ "settings_file" ] )
    with pytest.raises( run_profile.RunProfileError, match="cannot be read" ): run_profile.seat_claude_args( profile )
    ( tmp_path / "settings.json" ).write_text( "[1]" )
    with pytest.raises( run_profile.RunProfileError, match="not a JSON object" ): run_profile.seat_claude_args( profile )


def test_the_environment_names_the_seat_of_a_run_and_a_profile_that_cannot_be_read_is_no_seat( tmp_path ):
    path = seat_profile( tmp_path )
    profile = run_profile.seat_of_environment( { run_profile.RUN_PROFILE_ENV : path } )
    assert profile[ "seat" ][ "server_url" ] == "http://127.0.0.1:8123" and run_profile.seat_key_path( profile, "/home/s" ) == "/home/s/runs/run-1/key"
    assert run_profile.seat_of_environment( {} ) is None and run_profile.seat_of_environment( { run_profile.RUN_PROFILE_ENV : str( tmp_path / "none" ) } ) is None


def test_a_profile_written_with_a_seat_object_reads_back_with_it( tmp_path ):
    ( tmp_path / "settings.json" ).write_text( "{}" )
    seat = dict( SEAT, settings_file=str( tmp_path / "settings.json" ), mcp_file=str( tmp_path / "mcp.json" ) )
    assert run_profile.write_run_profile( str( tmp_path / "w.json" ), "run-1", str( tmp_path ), "m", [], True, seat=seat )[ "seat" ] == seat


def test_a_profile_asked_for_with_a_seat_tree_needs_that_tree_named_and_not_seen( tmp_path ):
    ( tmp_path / "settings.json" ).write_text( "{}" )
    seat = dict( SEAT, settings_file=str( tmp_path / "settings.json" ), mcp_file=str( tmp_path / "mcp.json" ) )
    unseen = str( tmp_path / "closed" / "runs" / "run-1" / "tree" )
    made = run_profile.write_run_profile( str( tmp_path / "a.json" ), "run-1", unseen, "m", [], True, seat=seat, seat_tree=unseen )
    assert made[ "run_tree" ] == unseen and not os.path.exists( unseen )
    with pytest.raises( run_profile.RunProfileError, match="must be the seat account's tree" ):
        run_profile.write_run_profile( str( tmp_path / "b.json" ), "run-1", str( tmp_path ), "m", [], True, seat=seat, seat_tree=unseen )
    with pytest.raises( run_profile.RunProfileError, match="must be the seat account's tree" ):
        run_profile.write_run_profile( str( tmp_path / "c.json" ), "run-1", "closed/tree", "m", [], True, seat=seat, seat_tree="closed/tree" )
    with pytest.raises( run_profile.RunProfileError, match="must be an absolute path to a directory" ):
        run_profile.read_run_profile( str( tmp_path / "a.json" ) )
