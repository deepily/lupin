"""
The code-health package: its re-exported rule modules, its commit gate and its hook chain.

Every repository here is a scratch `git init` under tmp_path. The word list comes from the real
checkout under test, as the installed hook reads it. The hook test links the real chain folder
into a scratch repository with the real install-git-hooks.sh and commits through git itself.

Venue: :7999-eligible. No server, no network, every write under tmp_path.
"""
import importlib
import io
import os
import subprocess
import sys

import pytest

import cosa.utils.util as cu
import code_health.doc_lint as chdl
from code_health import gate

ROOT      = cu.get_project_root()
INSTALLER = f"{ROOT}/src/scripts/install-git-hooks.sh"
CHAINS    = f"{ROOT}/src/code_health/hooks"
BAD_DART  = "/// This is VERY important.\nvoid f() {}\n"
GOOD_DART = "/// Returns nothing.\nvoid f() {}\n"


def _git( repo, *args ):
    return subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@example.com", "-c", "user.name=t", *args ],
                           capture_output=True, text=True )


def _repo( tmp_path, files=None ):
    """A scratch repository with one commit, then the given files written and staged."""
    repo = tmp_path / "repo"
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    ( repo / "README.txt" ).write_text( "start\n" )
    _git( repo, "add", "README.txt" )
    _git( repo, "commit", "-qm", "start" )
    for path, text in ( files or {} ).items():
        full = repo / path
        full.parent.mkdir( parents=True, exist_ok=True )
        full.write_bytes( text ) if isinstance( text, bytes ) else full.write_text( text )
        _git( repo, "add", path )
    return repo


# ── the re-exports ───────────────────────────────────────────────────────────

def test_every_re_exported_module_is_the_cosa_module_itself():
    assert len( chdl.MODULES ) == 9
    for name in chdl.MODULES:
        cosa_module = importlib.import_module( f"cosa.repo.doc_lint.{name}" )
        assert getattr( chdl, name ) is cosa_module
        assert sys.modules[ f"code_health.doc_lint.{name}" ] is cosa_module
        assert importlib.import_module( f"code_health.doc_lint.{name}" ) is cosa_module


# ── the gate, in process ─────────────────────────────────────────────────────

def test_a_finding_on_a_staged_dart_line_is_returned( tmp_path ):
    repo     = _repo( tmp_path, { "lib/a.dart": BAD_DART } )
    findings = gate.staged_findings( str( repo ), ROOT )
    assert [ ( f.path, f.line, f.rule ) for f in findings ] == [ ( "lib/a.dart", 1, "caps" ) ]


def test_a_finding_on_a_staged_markdown_line_is_returned( tmp_path ):
    repo = _repo( tmp_path, { "docs/page.md": "# Page\n\nThis is VERY important.\n" } )
    assert "caps" in [ f.rule for f in gate.staged_findings( str( repo ), ROOT ) ]


def test_clean_files_other_kinds_out_of_scope_paths_and_deletions_give_nothing( tmp_path ):
    repo = _repo( tmp_path, { "gone.md": "VERY\n", "lib/a.dart": GOOD_DART } )
    _git( repo, "commit", "-qm", "add" )
    _git( repo, "rm", "-q", "gone.md" )
    for path, text in { "notes.txt": "VERY loud\n", "tests/b.dart": BAD_DART, "lib/a.dart": GOOD_DART + "/// Also returns nothing.\nvoid g() {}\n" }.items():
        ( repo / path ).parent.mkdir( parents=True, exist_ok=True )
        ( repo / path ).write_text( text )
        _git( repo, "add", path )
    staged = _git( repo, "diff", "--cached", "--name-only" ).stdout.split()
    assert sorted( staged ) == [ "gone.md", "lib/a.dart", "notes.txt", "tests/b.dart" ]
    assert gate.staged_findings( str( repo ), ROOT ) == []


def test_an_unstaged_finding_on_another_line_is_not_reported( tmp_path ):
    repo = _repo( tmp_path, { "lib/a.dart": GOOD_DART } )
    _git( repo, "commit", "-qm", "add" )
    ( repo / "lib" / "a.dart" ).write_text( BAD_DART )
    assert gate.staged_findings( str( repo ), ROOT ) == []


def test_a_file_that_is_not_utf8_is_one_finding_not_a_skip( tmp_path ):
    repo     = _repo( tmp_path, { "lib/a.dart": b"/// \xff\xfe\nvoid f() {}\n" } )
    findings = gate.read_findings( str( repo ), "lib/a.dart" )
    assert [ ( f.line, f.rule ) for f in findings ] == [ ( 1, "unreadable" ) ]


def test_main_refuses_with_3_and_prints_each_finding( tmp_path ):
    repo, out = _repo( tmp_path, { "lib/a.dart": BAD_DART } ), io.StringIO()
    rc = gate.main( [ "--hook", "pre-commit", "--repo-root", str( repo ), "--lupin-root", ROOT ], out=out )
    assert rc == gate.EXIT_REFUSED
    assert "lib/a.dart:1: caps:" in out.getvalue() and "1 findings on staged lines" in out.getvalue()


def test_main_passes_with_0_when_nothing_is_found( tmp_path ):
    repo, out = _repo( tmp_path, { "lib/a.dart": GOOD_DART } ), io.StringIO()
    rc = gate.main( [ "--hook", "pre-commit", "--repo-root", str( repo ), "--lupin-root", ROOT ], out=out )
    assert rc == gate.EXIT_OK and "0 findings on staged lines" in out.getvalue()


@pytest.mark.parametrize( "case", [ "not a repository", "no word list" ] )
def test_main_answers_2_when_it_cannot_check( tmp_path, case ):
    repo  = tmp_path / "plain" if case == "not a repository" else _repo( tmp_path, { "lib/a.dart": BAD_DART } )
    repo.mkdir( exist_ok=True )
    lupin = ROOT if case == "not a repository" else str( tmp_path / "no-lupin" )
    err   = io.StringIO()
    rc    = gate.main( [ "--hook", "pre-commit", "--repo-root", str( repo ), "--lupin-root", lupin ], out=io.StringIO(), err=err )
    assert rc == gate.EXIT_UNCHECKED and "could not check" in err.getvalue()


def test_main_uses_the_process_streams_by_default( tmp_path, capsys ):
    repo = _repo( tmp_path, { "lib/a.dart": GOOD_DART } )
    assert gate.main( [ "--hook", "pre-commit", "--repo-root", str( repo ), "--lupin-root", ROOT ] ) == gate.EXIT_OK
    assert "0 findings" in capsys.readouterr().out


# ── the hook chain, through git ──────────────────────────────────────────────

def _install( repo ):
    return subprocess.run( [ "bash", INSTALLER, "--target", str( repo ), "--chain-dir", CHAINS ], capture_output=True, text=True, timeout=30 )


def test_the_installed_hook_refuses_a_commit_with_a_finding_and_allows_a_clean_one( tmp_path ):
    repo = _repo( tmp_path )
    r    = _install( repo )
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink( repo / ".git" / "hooks" / "pre-commit" ) == f"{CHAINS}/pre-commit-chain.sh"
    ( repo / "lib" ).mkdir()
    ( repo / "lib" / "a.dart" ).write_text( BAD_DART )
    _git( repo, "add", "lib/a.dart" )
    refused = _git( repo, "commit", "-qm", "bad" )
    assert refused.returncode == 1 and "REFUSED" in refused.stderr and "lib/a.dart:1: caps:" in refused.stdout + refused.stderr
    ( repo / "lib" / "a.dart" ).write_text( GOOD_DART )
    _git( repo, "add", "lib/a.dart" )
    assert _git( repo, "commit", "-qm", "good" ).returncode == 0


def test_the_installed_pre_push_hook_says_there_is_no_gate_yet( tmp_path ):
    repo = _repo( tmp_path )
    assert _install( repo ).returncode == 0
    r = subprocess.run( [ str( repo / ".git" / "hooks" / "pre-push" ) ], capture_output=True, text=True, cwd=repo, input="" )
    assert r.returncode == 0 and "no pre-push gate for this repository yet" in r.stderr


def test_a_gate_that_gives_no_verdict_lets_the_commit_through_loudly( tmp_path ):
    repo = _repo( tmp_path )
    assert _install( repo ).returncode == 0
    ( repo / "lib" ).mkdir()
    ( repo / "lib" / "a.dart" ).write_text( BAD_DART )
    _git( repo, "add", "lib/a.dart" )
    env = { **os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ[ 'PATH' ]}" }
    ( tmp_path / "bin" ).mkdir()
    ( tmp_path / "bin" / "python3" ).write_text( "#!/bin/sh\nexit 9\n" )
    ( tmp_path / "bin" / "python3" ).chmod( 0o755 )
    r = subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "x" ],
                        capture_output=True, text=True, env=env )
    assert r.returncode == 0 and "exited 9 without a verdict" in r.stderr
