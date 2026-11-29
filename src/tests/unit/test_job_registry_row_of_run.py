"""
Which registry row a scheduled run belongs to.

Venue: :7999-eligible. Every file is written under the test's temporary folder.
"""
import subprocess

import pytest

from cosa.rest import job_registry as jr

REGISTRY = { "jobs": [ { "job": "wiki-librarian" }, { "job": "wiki-librarian-scratch-app", "repo": "scratch-app" } ] }


@pytest.fixture
def roots( tmp_path, monkeypatch ):
    """Ensures: a temporary data folder, and two checkouts named for Lupin and for another repo."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    ( tmp_path / "lupin" ).mkdir()
    ( tmp_path / "scratch-app" ).mkdir()
    return tmp_path / "lupin", tmp_path / "scratch-app"


def test_a_named_run_gets_its_own_row_whatever_its_root( roots ):
    assert jr.row_of_run( REGISTRY, "wiki-librarian", "wiki-librarian-scratch-app", roots[ 1 ] )[ "repo" ] == "scratch-app"


@pytest.mark.parametrize( "name", [ None, "" ] )
def test_a_nameless_run_with_no_root_or_lupins_root_is_lupins_row( roots, name ):
    assert jr.row_of_run( REGISTRY, "wiki-librarian", name, None ) == { "job": "wiki-librarian" }
    assert jr.row_of_run( REGISTRY, "wiki-librarian", name, roots[ 0 ] ) == { "job": "wiki-librarian" }


def test_a_nameless_run_against_another_repo_is_refused_and_names_it( roots ):
    with pytest.raises( ValueError, match="'scratch-app'" ): jr.row_of_run( REGISTRY, "wiki-librarian", None, roots[ 1 ] )


def test_an_unknown_name_and_a_missing_default_row_are_refused( roots ):
    with pytest.raises( ValueError, match="'nope'" ): jr.row_of_run( REGISTRY, "wiki-librarian", "nope", None )
    with pytest.raises( ValueError, match="'duplicate-check'" ): jr.row_of_run( REGISTRY, "duplicate-check", None, None )


@pytest.mark.parametrize( "main_name, refused", [ ( "lupin", None ), ( "scratch-app", "'scratch-app'" ) ] )
def test_a_worktree_counts_as_its_main_checkout( roots, tmp_path, main_name, refused ):
    main = tmp_path / main_name
    run  = lambda *args, cwd: subprocess.run( [ "git", "-c", "user.name=t", "-c", "user.email=t@t", *args ], cwd=cwd, check=True, capture_output=True )
    run( "init", "-q", "-b", "main", cwd=main )
    run( "commit", "-q", "--allow-empty", "-m", "base", cwd=main )
    seat = tmp_path / "seat-x"
    run( "worktree", "add", "-q", "--detach", str( seat ), cwd=main )
    if refused is None: assert jr.row_of_run( REGISTRY, "wiki-librarian", None, seat ) == { "job": "wiki-librarian" }
    else:
        with pytest.raises( ValueError, match=refused ): jr.row_of_run( REGISTRY, "wiki-librarian", None, seat )
