"""
The documentation backlog command: findings by rule, and the missing docstrings.

Each test builds a scratch git checkout under tmp_path. The word list is the real one of this tree.

Venue: :7999-eligible. No server, no network, every write under tmp_path.
"""
import io
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.repo.doc_lint import backlog

LOUD = "Do NOT do this."


def _git( repo, *args ):
    subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@example.com", "-c", "user.name=t", *args ], capture_output=True, check=True )


@pytest.fixture
def repo( tmp_path ):
    """A committed checkout with loud docstrings and Markdown, and three bare definitions."""
    root = tmp_path / "demo"
    root.mkdir()
    ( root / "a.py" ).write_text( f'"""{LOUD}"""\ndef one():\n    """{LOUD}"""\ndef two(): pass\nclass Three:\n    async def four( self ): pass\n' )
    ( root / "test_a.py" ).write_text( "def not_counted(): pass\n" )
    ( root / "page.md" ).write_text( f"# Page\n\n{LOUD}\n" )
    _git( root, "init", "-q" )
    _git( root, "add", "." )
    _git( root, "commit", "-qm", "start" )
    return root


def _measure( root ):
    out = io.StringIO()
    rc  = backlog.main( [ str( root ) ], out=out )
    return rc, out.getvalue()


def test_the_backlog_lists_findings_by_rule_and_the_missing_docstrings_at_a_commit( repo ):
    sha = subprocess.run( [ "git", "-C", str( repo ), "rev-parse", "HEAD" ], capture_output=True, text=True ).stdout.strip()
    rc, out = _measure( repo )
    lines = out.splitlines()
    assert rc == backlog.EXIT_MEASURED, out
    assert lines[ 0 ] == f"documentation backlog of {repo} at {sha}"
    assert lines[ 1: 3 ] == [ "docstring findings: 2 in 1 files", "  caps: 2" ]
    assert lines[ 3: 5 ] == [ "Markdown findings: 1 in 1 files", "  caps: 1" ]
    assert "missing docstrings: 3 in 1 files" in lines
    assert not any( line.startswith( "not counted" ) for line in lines )


def test_a_changed_tree_is_said_and_a_file_that_does_not_parse_is_named( repo ):
    ( repo / "bad.py" ).write_text( "def (:\n" )
    _git( repo, "add", "bad.py" )
    rc, out = _measure( repo )
    assert rc == backlog.EXIT_MEASURED and "plus uncommitted changes" in out.splitlines()[ 0 ]
    assert "not counted, could not be read or parsed: bad.py" in out and "parse-error: 1" in out


def test_an_untracked_file_is_not_a_change( repo ):
    ( repo / "scratch.py" ).write_text( "def x(): pass\n" )
    rc, out = _measure( repo )
    assert rc == backlog.EXIT_MEASURED and "uncommitted" not in out and "missing docstrings: 3 in 1 files" in out


def test_a_folder_that_is_not_a_checkout_is_refused( tmp_path ):
    rc, out = _measure( tmp_path )
    assert rc == backlog.EXIT_NOT_MEASURED and out.startswith( "REFUSING: the backlog could not be measured." )


def test_the_default_output_is_standard_output( repo, capsys ):
    assert backlog.main( [ str( repo ) ], words_root=cu.get_project_root() ) == backlog.EXIT_MEASURED
    assert "missing docstrings: 3" in capsys.readouterr().out
