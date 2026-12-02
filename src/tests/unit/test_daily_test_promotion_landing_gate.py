"""
The landing gate: at most one new-tip promotion an hour, and never for a docs-only change.

Rick, 2 December 2026: "Hourly, code changes only". The gate runs against a real git repository in tmp_path,
so the changed paths come from the same `git diff` the host watcher's call reads.
"""
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout

import pytest

from lupin_mcp import daily_test_promotion as dtp

GIT_ENV = { "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com" }
NOW     = 2_000_000


class Repo:
    """A repository on branch wip-x whose first commit holds one code file and one doc."""

    def __init__( self, root ):
        self.root = str( root )
        self.git( "init", "-q", "-b", "wip-x" )
        self.write( "src/cosa/app.py", "x = 1\n" )
        self.write( "src/docs/guide.md", "one\n" )
        self.first = self.commit( "one" )

    def git( self, *args ):
        return subprocess.run( [ "git", *args ], cwd=self.root, check=True, capture_output=True, text=True,
                               env={ **os.environ, **GIT_ENV } ).stdout.strip()

    def write( self, rel, text ):
        path = os.path.join( self.root, rel )
        os.makedirs( os.path.dirname( path ), exist_ok=True )
        with open( path, "w" ) as f: f.write( text )

    def commit( self, message, *rels ):
        for rel in rels or ( "-A", ): self.git( "add", rel )
        self.git( "commit", "-q", "--allow-empty", "-m", message )
        return self.git( "rev-parse", "HEAD" )


@pytest.fixture
def repo( tmp_path ):
    return Repo( tmp_path )


def _gate( repo, state, started=None, now=NOW, gap=dtp.LANDING_MIN_GAP, **kw ):
    return dtp.landing_gate( repo.root, "wip-x", state, now, started, gap, **kw )


# ── is_docs_only ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize( "path", [
    "src/docs/wiki/capabilities/x.md", "src/docs/a.png", "src/rnd/v0.2/plan.md", "src/cosa/rnd/note.md",
    "io/tmp/brief.md", "history/2026-11-history.md", "todo-history/a.md", "src/cosa/history/b.md",
    "history.md", "TODO.md", "src/cosa/history.md",
] )
def test_every_named_docs_path_is_docs_only( path ):
    assert dtp.is_docs_only( path ) is True


@pytest.mark.parametrize( "path", [
    "README.md", "src/cosa/README.md", "src/lupin_mcp/x.py", "src/conf/lupin-app.ini", "iox/a.md",
    "src/docsy/a.md", "src/scripts/bounce-watcher.sh", "CLAUDE.md", "history.md.bak",
] )
def test_anything_else_is_not( path ):
    assert dtp.is_docs_only( path ) is False


# ── landing_gate ─────────────────────────────────────────────────────────────

def test_with_nothing_stored_the_tip_is_promoted( repo ):
    verdict, sha, left, _ = _gate( repo, {} )
    assert ( verdict, sha, left ) == ( dtp.GATE_PROMOTE, repo.first, 0 )


def test_a_docs_only_change_since_the_last_promotion_is_skipped( repo ):
    repo.write( "src/docs/guide.md", "two\n" )
    repo.write( "TODO.md", "- a\n" )
    tip = repo.commit( "docs" )
    verdict, sha, left, detail = _gate( repo, { "last_promoted_sha": repo.first } )
    assert ( verdict, sha, left ) == ( dtp.GATE_SKIP, tip, 0 )
    assert "2 path(s)" in detail and repo.first[ :12 ] in detail


def test_code_anywhere_in_the_range_is_promoted_even_when_the_tip_is_docs( repo ):
    repo.write( "src/cosa/app.py", "x = 2\n" )
    repo.commit( "code" )
    repo.write( "src/docs/guide.md", "two\n" )
    repo.commit( "docs on top" )
    assert _gate( repo, { "last_promoted_sha": repo.first } )[ 0 ] == dtp.GATE_PROMOTE


def test_an_empty_range_is_promoted_and_left_to_the_run( repo ):
    repo.commit( "empty" )
    assert _gate( repo, { "last_promoted_sha": repo.first } )[ 0 ] == dtp.GATE_PROMOTE


def test_the_stored_sha_equal_to_the_tip_is_promoted_and_left_to_the_run( repo ):
    assert _gate( repo, { "last_promoted_sha": repo.first } )[ 0 ] == dtp.GATE_PROMOTE


def test_an_unreadable_diff_is_promoted( repo ):
    def broken( root, base, head ):
        raise RuntimeError( "git diff failed" )
    repo.write( "src/docs/guide.md", "two\n" )
    repo.commit( "docs" )
    assert _gate( repo, { "last_promoted_sha": repo.first }, changed_fn=broken )[ 0 ] == dtp.GATE_PROMOTE


def test_a_stored_sha_git_does_not_know_is_promoted( repo ):
    assert _gate( repo, { "last_promoted_sha": "f" * 40 } )[ 0 ] == dtp.GATE_PROMOTE


def test_a_landing_inside_the_hour_waits_for_the_rest_of_it( repo ):
    verdict, sha, left, detail = _gate( repo, {}, started=NOW - 600 )
    assert ( verdict, sha, left ) == ( dtp.GATE_WAIT, repo.first, 3000 )
    assert "600s ago" in detail


def test_the_hour_boundary( repo ):
    assert _gate( repo, {}, started=NOW - 3599 )[ :3 ] == ( dtp.GATE_WAIT, repo.first, 1 )
    assert _gate( repo, {}, started=NOW - 3600 )[ 0 ] == dtp.GATE_PROMOTE


def test_docs_only_is_decided_before_the_wait( repo ):
    repo.write( "history.md", "x\n" )
    repo.commit( "history" )
    assert _gate( repo, { "last_promoted_sha": repo.first }, started=NOW - 10 )[ 0 ] == dtp.GATE_SKIP


def test_a_bad_branch_raises( repo ):
    with pytest.raises( RuntimeError ):
        dtp.landing_gate( repo.root, "no-such-branch", {}, NOW, None )


# ── read_landing_started and the command line ────────────────────────────────

def test_read_landing_started( tmp_path ):
    assert dtp.read_landing_started( tmp_path ) is None
    ( tmp_path / dtp.LANDING_STARTED ).write_text( "garbage\n" )
    assert dtp.read_landing_started( tmp_path ) is None
    ( tmp_path / dtp.LANDING_STARTED ).write_text( "12345\n" )
    assert dtp.read_landing_started( tmp_path ) == 12345


def _main( repo, *argv ):
    out = io.StringIO()
    with redirect_stdout( out ):
        code = dtp.main( [ "--branch", "wip-x", "--landing-gate", *argv ], environ={ "LUPIN_ROOT": repo.root } )
    return code, out.getvalue().strip()


def test_the_command_line_reads_the_job_folder_and_prints_one_line( repo ):
    folder = os.path.join( repo.root, "io", "jobs", dtp.JOB )
    os.makedirs( folder )
    with open( os.path.join( folder, "state.json" ), "w" ) as f: json.dump( { "last_promoted_sha": repo.first }, f )
    with open( os.path.join( folder, dtp.LANDING_STARTED ), "w" ) as f: f.write( f"{NOW - 100}\n" )
    repo.write( "src/cosa/app.py", "x = 3\n" )
    tip = repo.commit( "code", "src/cosa/app.py" )
    code, line = _main( repo, "--min-gap", "3600", "--now", str( NOW ) )
    assert code == 0
    assert line.split( " ", 3 )[ :3 ] == [ dtp.GATE_WAIT, tip, "3500" ]
    code, line = _main( repo, "--min-gap", "60", "--now", str( NOW ) )
    assert line.split( " ", 3 )[ :3 ] == [ dtp.GATE_PROMOTE, tip, "0" ]


def test_the_command_line_without_now_uses_the_clock( repo ):
    code, line = _main( repo )
    assert code == 0 and line.split()[ 0 ] == dtp.GATE_PROMOTE


def test_the_gate_writes_nothing( repo ):
    before = repo.git( "status", "--porcelain", "--ignored" )
    _main( repo, "--now", str( NOW ) )
    assert repo.git( "status", "--porcelain", "--ignored" ) == before
