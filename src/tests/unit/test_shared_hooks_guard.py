"""
Unit tests of the guard that fails a pytest run which changes the git hooks folder.

Each repository here is made under tmp_path. Nothing touches this repository's hooks.
"""
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from cosa.utils import shared_hooks_guard as guard

SRC = str( Path( __file__ ).resolve().parents[ 2 ] )


def scratch_env():
    """Return the environment without GIT_ variables, so git stays in the scratch repository."""
    return { key : value for key, value in os.environ.items() if not key.startswith( "GIT_" ) }


def git_in( root, *args ):
    """Run git in a scratch repository."""
    subprocess.run( [ "git", "-C", str( root ), "-c", "user.name=t", "-c", "user.email=t@example.com", *args ], check=True, capture_output=True, env=scratch_env() )


@pytest.fixture
def repo( tmp_path ):
    """A scratch repository with one commit."""
    root = tmp_path / "repo"
    root.mkdir()
    git_in( root, "init", "-q" )
    git_in( root, "commit", "-q", "--allow-empty", "-m", "start" )
    return root


class Lines:
    """A terminal reporter that keeps what is written."""

    def __init__( self ):
        """Start empty."""
        self.lines = []

    def write_line( self, line ):
        """Keep one line."""
        self.lines.append( line )


def test_the_hooks_folder_of_a_worktree_is_the_main_checkouts( repo, tmp_path ):
    git_in( repo, "worktree", "add", "-q", "--detach", str( tmp_path / "tree" ) )
    assert guard.find_hooks_dirs( tmp_path / "tree" ) == [ os.path.realpath( repo / ".git" / "hooks" ) ]


def test_a_git_dir_in_the_environment_does_not_move_the_folder( repo, tmp_path, monkeypatch ):
    monkeypatch.setenv( "GIT_DIR", str( tmp_path / "elsewhere" ) )
    assert guard.find_hooks_dirs( repo ) == [ os.path.realpath( repo / ".git" / "hooks" ) ]


def test_no_folder_is_named_outside_a_repository_or_without_git( tmp_path, monkeypatch ):
    monkeypatch.setenv( "GIT_CEILING_DIRECTORIES", str( tmp_path.parent ) )
    assert guard.find_hooks_dirs( tmp_path / "missing" ) == []
    monkeypatch.setenv( "PATH", str( tmp_path ) )
    assert guard.find_hooks_dirs( tmp_path ) == []


def test_new_changed_and_removed_files_are_each_named( tmp_path ):
    ( tmp_path / "kept" ).write_text( "a" )
    ( tmp_path / "edited" ).write_text( "a" )
    ( tmp_path / "gone" ).write_text( "a" )
    ( tmp_path / "link" ).symlink_to( "kept" )
    before = guard.take_snapshot( [ str( tmp_path ), str( tmp_path / "no-such-folder" ) ] )
    ( tmp_path / "edited" ).write_text( "longer" )
    ( tmp_path / "gone" ).unlink()
    ( tmp_path / "added" ).write_text( "a" )
    ( tmp_path / "link" ).unlink()
    ( tmp_path / "link" ).symlink_to( "edited" )
    after = guard.take_snapshot( [ str( tmp_path ) ] )
    assert guard.list_changes( before, after ) == [ f"changed {tmp_path}/edited", f"changed {tmp_path}/link", f"new {tmp_path}/added", f"removed {tmp_path}/gone" ]
    assert guard.list_changes( after, after ) == []


@pytest.mark.parametrize( "status, wanted", [ ( 0, 1 ), ( 5, 1 ), ( 2, 2 ) ] )
def test_a_change_fails_a_passing_run_and_keeps_another_failing_status( repo, status, wanted ):
    watching = guard.SharedHooksGuard( repo )
    ( repo / ".git" / "hooks" / "post-checkout" ).write_text( "#!/bin/sh\n" )
    session, lines = SimpleNamespace( exitstatus=status ), Lines()
    watching.pytest_sessionfinish( session )
    watching.pytest_terminal_summary( lines )
    assert session.exitstatus == wanted
    assert "FAILED" in lines.lines[ 0 ] and lines.lines[ 1: ] == [ f"{guard.PREFIX}   new {os.path.realpath( repo )}/.git/hooks/post-checkout" ]


def test_an_untouched_folder_passes_and_says_so( repo ):
    watching = guard.SharedHooksGuard( repo )
    session, lines = SimpleNamespace( exitstatus=0 ), Lines()
    watching.pytest_sessionfinish( session )
    watching.pytest_terminal_summary( lines )
    assert session.exitstatus == 0 and lines.lines == [ f"{guard.PREFIX} unchanged: {os.path.realpath( repo )}/.git/hooks" ]


def test_a_run_with_no_repository_says_it_is_not_watching( tmp_path, monkeypatch ):
    monkeypatch.setenv( "GIT_CEILING_DIRECTORIES", str( tmp_path.parent ) )
    watching, lines = guard.SharedHooksGuard( tmp_path / "missing" ), Lines()
    watching.pytest_terminal_summary( lines )
    assert "NOT WATCHING" in lines.lines[ 0 ]


def test_the_guard_is_registered_once( repo ):
    registered = {}
    manager = SimpleNamespace( has_plugin=lambda name : name in registered, register=lambda plugin, name : registered.__setitem__( name, plugin ) )
    guard.install_guard( manager, repo )
    first = registered[ guard.PLUGIN_NAME ]
    guard.install_guard( manager, repo )
    assert registered == { guard.PLUGIN_NAME : first }


def test_this_run_is_watched( request ):
    plugin = request.config.pluginmanager.get_plugin( guard.PLUGIN_NAME )
    assert plugin is not None and plugin.folders == guard.find_hooks_dirs( SRC )


@pytest.mark.parametrize( "body, code", [ ( "pass", 0 ), ( "( pathlib.Path( '.git/hooks/post-checkout' ) ).write_text( '#!/bin/sh' )", 1 ) ], ids=[ "clean", "leaking" ] )
def test_a_real_pytest_run_fails_only_when_one_of_its_tests_writes_a_hook( repo, body, code ):
    ( repo / "conftest.py" ).write_text( "from cosa.utils.shared_hooks_guard import install_guard\ndef pytest_configure( config ): install_guard( config.pluginmanager, str( config.rootpath ) )\n" )
    ( repo / "test_it.py" ).write_text( f"import pathlib\ndef test_it():\n    {body}\n" )
    done = subprocess.run( [ sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str( repo ), "-c", os.devnull, "test_it.py" ],
                           cwd=repo, env={ **scratch_env(), "PYTHONPATH" : SRC }, capture_output=True, text=True, timeout=120 )
    assert done.returncode == code, done.stdout + done.stderr
    assert "1 passed" in done.stdout and ( "new " in done.stdout ) == ( code == 1 )
