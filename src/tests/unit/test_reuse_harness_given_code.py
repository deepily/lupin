"""
Unit tests of the definitions a run started with, against real git and the real extractor.
"""
import subprocess

import pytest

from lupin_mcp.reuse_harness import given_code
from lupin_mcp.reuse_harness import worktree

LIBRARY = "js/multiplexer/auth/jwt.ts"
PAGE    = "html/auth/js/auth.js"


def git_in( root, *args ):
    """Run git in a test repository and return its output."""
    return subprocess.run( [ "git", "-C", str( root ), "-c", "user.name=t", "-c", "user.email=t@example.com", *args ], check=True, capture_output=True, text=True ).stdout.strip()


def source_of( relative ):
    """Return one function for a script file, none for a style sheet or a page."""
    stem = "".join( char if char.isalnum() else "_" for char in relative )
    return f"export function f_{stem}() {{ return 1; }}\n" if relative.endswith( ( ".js", ".ts" ) ) and not relative.endswith( ".d.ts" ) else "/* nothing */\n"


@pytest.fixture
def tree( tmp_path ):
    """Build a tree holding every host file, with START_REF on its first commit."""
    git_in( tmp_path, "init", "-q", "-b", "main" )
    for relative in worktree.HOST_FILES:
        target = tmp_path / worktree.CLIENT_ROOT / relative
        target.parent.mkdir( parents=True, exist_ok=True )
        target.write_text( source_of( relative ) )
    git_in( tmp_path, "add", "." )
    git_in( tmp_path, "commit", "-q", "-m", "start" )
    git_in( tmp_path, "update-ref", worktree.START_REF, "HEAD" )
    return tmp_path


def test_every_script_file_of_the_host_and_library_is_read_as_existing_code( tree ):
    found  = given_code.given_definitions( str( tree ) )
    wanted = { f"{worktree.CLIENT_ROOT}/{name}" for name in worktree.HOST_FILES if name.endswith( ( ".js", ".ts" ) ) and not name.endswith( ".d.ts" ) }
    assert wanted and { d[ "file" ] for d in found } == wanted and { d[ "origin" ] for d in found } == { "server" }
    assert f"{worktree.CLIENT_ROOT}/{LIBRARY}" in wanted and f"{worktree.CLIENT_ROOT}/{PAGE}" in wanted


def test_what_the_run_later_changed_or_deleted_does_not_alter_the_definitions( tree ):
    before = given_code.given_definitions( str( tree ) )
    ( tree / worktree.CLIENT_ROOT / LIBRARY ).write_text( "export function other() { return 2; }\n" )
    ( tree / worktree.CLIENT_ROOT / PAGE ).unlink()
    git_in( tree, "commit", "-q", "-a", "-m", "the run" )
    assert given_code.given_definitions( str( tree ) ) == before


def test_a_tree_with_no_start_commit_is_refused( tree ):
    git_in( tree, "update-ref", "-d", worktree.START_REF )
    with pytest.raises( RuntimeError ):
        given_code.given_definitions( str( tree ) )
