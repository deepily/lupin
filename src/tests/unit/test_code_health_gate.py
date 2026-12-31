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
import shutil
import subprocess
import sys

import pytest

import cosa.utils.util as cu
import code_health.doc_lint as chdl
from code_health import gate
from cosa.repo.doc_lint.word_list import WORD_LIST_REL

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

def _gate( repo, lupin=ROOT ):
    out, err = io.StringIO(), io.StringIO()
    rc = gate.main( [ "--hook", "pre-commit", "--repo-root", str( repo ), "--lupin-root", str( lupin ) ], out=out, err=err )
    return rc, out.getvalue(), err.getvalue()


def test_a_finding_on_a_staged_dart_line_refuses_with_3( tmp_path ):
    rc, out, _ = _gate( _repo( tmp_path, { "lib/a.dart": BAD_DART } ) )
    assert rc == gate.EXIT_REFUSED and "lib/a.dart:1: caps:" in out and "1 findings in 1 files" in out


def test_a_finding_on_a_staged_markdown_line_refuses_with_3( tmp_path ):
    rc, out, _ = _gate( _repo( tmp_path, { "docs/page.md": "# Page\n\nThis is VERY important.\n" } ) )
    assert rc == gate.EXIT_REFUSED and "docs/page.md:3: caps:" in out


VERY_LINE = "This is VERY important."


@pytest.mark.parametrize( "marker, refused", [
    ( "<!-- doc-lint: waive caps -- the vendor's heading is quoted as written -->", False ),
    ( "<!--doc-lint:waive caps--quoted heading-->", False ),
    ( "<!-- doc-lint: waive caps -- ok -->", True ),                                   # no word of three letters: waives nothing
    ( "<!-- doc-lint: waive rhetoric -- the vendor's heading -->", True ),             # names another rule
    ( "`<!-- doc-lint: waive caps -- the vendor's heading -->`", True ),               # in a code span it is text
] )
def test_a_staged_markdown_finding_is_dropped_only_by_a_same_line_waiver_with_a_reason( tmp_path, marker, refused ):
    rc, out, _ = _gate( _repo( tmp_path, { "docs/page.md": f"# Page\n\n{VERY_LINE} {marker}\n" } ) )
    assert ( rc == gate.EXIT_REFUSED ) is refused and ( "docs/page.md:3: caps:" in out ) is refused


def test_a_waiver_covers_its_own_line_only( tmp_path ):
    page = f"# Page\n\n{VERY_LINE} <!-- doc-lint: waive caps -- the vendor's heading -->\n\n{VERY_LINE}\n"
    rc, out, _ = _gate( _repo( tmp_path, { "docs/page.md": page } ) )
    assert rc == gate.EXIT_REFUSED and "docs/page.md:5: caps:" in out and "docs/page.md:3:" not in out


def test_both_onboarded_repo_paths_lint_markdown_with_the_waivers_honoured():
    from code_health.doc_lint import md_lint
    assert dict( ( d, f ) for d, _, f in gate.LINTERS )[ "Markdown" ] is md_lint.lint_source_with_waivers


def test_clean_files_other_kinds_out_of_scope_paths_and_deletions_pass( tmp_path ):
    repo = _repo( tmp_path, { "gone.md": "VERY\n", "lib/a.dart": GOOD_DART } )
    _git( repo, "commit", "-qm", "add" )
    _git( repo, "rm", "-q", "gone.md" )
    for path, text in { "notes.txt": "VERY loud\n", "tests/b.dart": BAD_DART, "lib/a.dart": GOOD_DART + "/// Also returns nothing.\nvoid g() {}\n" }.items():
        ( repo / path ).parent.mkdir( parents=True, exist_ok=True )
        ( repo / path ).write_text( text )
        _git( repo, "add", path )
    staged = _git( repo, "diff", "--cached", "--name-only" ).stdout.split()
    assert sorted( staged ) == [ "gone.md", "lib/a.dart", "notes.txt", "tests/b.dart" ]
    rc, out, _ = _gate( repo )
    assert rc == gate.EXIT_OK and "0 findings in 1 files" in out and "files" not in out.replace( "0 findings in 1 files", "" )


def test_an_unstaged_finding_on_another_line_is_not_reported( tmp_path ):
    repo = _repo( tmp_path, { "lib/a.dart": GOOD_DART } )
    _git( repo, "commit", "-qm", "add" )
    ( repo / "lib" / "a.dart" ).write_text( BAD_DART )
    assert _gate( repo )[ :2 ] == ( gate.EXIT_OK, "" )


def test_a_file_that_is_not_utf8_is_one_finding_not_a_skip( tmp_path ):
    rc, out, _ = _gate( _repo( tmp_path, { "lib/a.dart": b"/// \xff\xfe\nvoid f() {}\n" } ) )
    assert rc == gate.EXIT_REFUSED and "lib/a.dart:1: unreadable:" in out


def test_the_word_list_comes_from_the_lupin_checkout_not_the_repo( tmp_path ):
    repo = _repo( tmp_path, { "lib/a.dart": GOOD_DART } )
    assert not ( repo / "src" / "conf" ).exists()
    assert _gate( repo )[ 0 ] == gate.EXIT_OK


@pytest.mark.parametrize( "case", [ "not a repository", "no word list" ] )
def test_main_answers_2_when_it_cannot_check( tmp_path, case ):
    repo  = tmp_path / "plain" if case == "not a repository" else _repo( tmp_path, { "lib/a.dart": BAD_DART } )
    repo.mkdir( exist_ok=True )
    lupin = ROOT if case == "not a repository" else tmp_path / "no-lupin"
    rc, _, err = _gate( repo, lupin )
    assert rc == gate.EXIT_UNCHECKED and "could not check" in err


def test_main_uses_the_process_streams_by_default( tmp_path, capsys ):
    repo = _repo( tmp_path, { "lib/a.dart": GOOD_DART } )
    assert gate.main( [ "--hook", "pre-commit", "--repo-root", str( repo ), "--lupin-root", ROOT ] ) == gate.EXIT_OK
    assert "0 findings in 1 files" in capsys.readouterr().out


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


def _lupin_copy( tmp_path ):
    """A Lupin checkout with its own hook copy and no .venv; the rest of src is the real one."""
    lupin = tmp_path / "lupin"
    hooks = lupin / "src" / "code_health" / "hooks"
    hooks.mkdir( parents=True )
    for entry in os.listdir( f"{ROOT}/src" ):
        if entry != "code_health": os.symlink( f"{ROOT}/src/{entry}", lupin / "src" / entry )
    for entry in os.listdir( f"{ROOT}/src/code_health" ):
        if entry != "hooks": os.symlink( f"{ROOT}/src/code_health/{entry}", lupin / "src" / "code_health" / entry )
    shutil.copy( f"{CHAINS}/pre-commit-chain.sh", hooks / "pre-commit-chain.sh" )
    return lupin


def _script( path, text ):
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( f"#!/bin/sh\n{text}\n" )
    path.chmod( 0o755 )


BARE = f'exec "{sys.executable}" -S "$@"'     # a real Python with no site-packages, so the gate's modules are missing
FULL = f'exec "{sys.executable}" "$@"'


def _commit_through_copy( tmp_path, source, path_python, checkout_python=None, voice_python=None ):
    """Commit one staged Dart file through the copied hook, with only the interpreters given."""
    lupin = _lupin_copy( tmp_path )
    repo  = _repo( tmp_path, { "lib/a.dart": source } )
    os.symlink( lupin / "src/code_health/hooks/pre-commit-chain.sh", repo / ".git" / "hooks" / "pre-commit" )
    _script( tmp_path / "bin" / "python3", path_python )
    if checkout_python: _script( lupin / ".venv/bin/python", checkout_python )
    if voice_python:    _script( tmp_path / "home/.venv-lupin-mcp/bin/python", voice_python )
    env = { "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": str( tmp_path / "home" ) }
    return subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "x" ],
                           capture_output=True, text=True, env=env )


def test_a_python_that_cannot_load_the_gate_refuses_the_commit_and_says_why( tmp_path ):
    r = _commit_through_copy( tmp_path, GOOD_DART, BARE )
    assert r.returncode == 1 and "nothing was checked, because no Python here can load the gate" in r.stderr
    assert f"{tmp_path / 'bin' / 'python3'}: ModuleNotFoundError" in r.stderr and "install-cosa-voice.sh" in r.stderr


@pytest.mark.parametrize( "which", [ "checkout_python", "voice_python" ] )
def test_a_venv_that_can_load_the_gate_is_used_over_python3_on_path( tmp_path, which ):
    r = _commit_through_copy( tmp_path, BAD_DART, "exit 9", **{ which: FULL } )     # running python3 at all would show as exit 9
    assert r.returncode == 1 and "lib/a.dart:1: caps:" in r.stdout + r.stderr and "fix each finding" in r.stderr


def test_python3_on_path_is_used_when_no_venv_exists( tmp_path ):
    assert _commit_through_copy( tmp_path, GOOD_DART, FULL ).returncode == 0


def test_a_venv_that_cannot_load_the_gate_is_passed_over( tmp_path ):
    assert _commit_through_copy( tmp_path, GOOD_DART, FULL, checkout_python=BARE ).returncode == 0


def test_a_gate_that_gives_no_verdict_refuses_the_commit( tmp_path ):
    r = _commit_through_copy( tmp_path, GOOD_DART, '[ "$1" = "-c" ] && exit 0\nexit 9' )
    assert r.returncode == 1 and "nothing was checked, because the gate exited 9" in r.stderr


# ── the markdown scope file ──────────────────────────────────────────────────

SCOPE_REL = "tool/data/markdown_scope.txt"
SCOPE     = "exempt        history/\nrecord-lines  history.md\nrecord-lines  TODO.md\n"
DATED     = "# Log\n\n- 2026-12-04: row 3fc1300d landed.\n"


def _scoped_repo( tmp_path, scope=SCOPE ):
    """A scratch repository with a scope file and a dated TODO.md and history.md staged."""
    repo = _repo( tmp_path, { SCOPE_REL: scope } )
    _git( repo, "commit", "-qm", "scope" )
    for path in ( "TODO.md", "history.md" ):
        ( repo / path ).write_text( DATED )
        _git( repo, "add", path )
    return repo


def test_dated_record_lines_with_bare_ids_pass_when_the_scope_file_allows_them( tmp_path, monkeypatch ):
    """Tiffany's probe: a dated TODO.md and history.md line, each with a bare row id."""
    repo = _scoped_repo( tmp_path )
    monkeypatch.setattr( gate, "scope_file_of", lambda *a: None )
    rc, out, _ = _gate( repo )
    assert rc == gate.EXIT_REFUSED and out.count( ": iso-date:" ) == 2 and out.count( ": bare-ref:" ) == 2, "without the scope, four findings"
    monkeypatch.setattr( gate, "scope_file_of", lambda repo_root, lupin_root: SCOPE_REL )
    rc, out, _ = _gate( repo )
    assert rc == gate.EXIT_OK and "0 findings in 2 files" in out


def test_the_scope_file_is_read_as_head_has_it_and_a_staged_loosening_does_not_count( tmp_path, monkeypatch ):
    repo = _scoped_repo( tmp_path, scope="exempt  history/\n" )
    ( repo / SCOPE_REL ).write_text( SCOPE )
    _git( repo, "add", SCOPE_REL )
    monkeypatch.setattr( gate, "scope_file_of", lambda repo_root, lupin_root: SCOPE_REL )
    assert _gate( repo )[ 0 ] == gate.EXIT_REFUSED


def test_a_malformed_scope_file_gives_no_verdict( tmp_path, monkeypatch ):
    repo = _scoped_repo( tmp_path, scope="loud  history.md\n" )
    monkeypatch.setattr( gate, "scope_file_of", lambda repo_root, lupin_root: SCOPE_REL )
    rc, _, err = _gate( repo )
    assert rc == gate.EXIT_UNCHECKED and "could not check" in err and "expected a class" in err


def test_a_commit_with_no_markdown_reads_no_scope_setting( tmp_path, monkeypatch ):
    monkeypatch.setattr( gate, "scope_file_of", lambda *a: pytest.fail( "no markdown is staged" ) )
    assert _gate( _repo( tmp_path, { "lib/a.dart": GOOD_DART } ) )[ 0 ] == gate.EXIT_OK


def _lupin_with_ini( tmp_path, text ):
    """A scratch Lupin root whose INI file holds text."""
    lupin = tmp_path / "lupin"
    ( lupin / "src" / "conf" ).mkdir( parents=True )
    ( lupin / gate.INI_REL ).write_text( text )
    return lupin


def test_scope_file_of_reads_the_repos_key_from_the_ini_file_on_disk( tmp_path ):
    repo  = _repo( tmp_path )
    lupin = _lupin_with_ini( tmp_path, f"[Lupin: Baseline]\nexternal repo repo markdown scope file = {SCOPE_REL}\nexternal repo other markdown scope file = x.txt\n" )
    assert gate.scope_file_of( str( repo ), str( lupin ) ) == SCOPE_REL
    assert gate.scope_file_of( str( repo ), str( tmp_path / "nowhere" ) ) is None, "no INI file reads as no setting"


def test_scope_file_of_refuses_a_path_that_climbs_out_of_the_repo( tmp_path ):
    repo  = _repo( tmp_path )
    lupin = _lupin_with_ini( tmp_path, "[Lupin: Baseline]\nexternal repo repo markdown scope file = ../x.txt\n" )
    with pytest.raises( ValueError, match="external repo repo markdown scope file" ): gate.scope_file_of( str( repo ), str( lupin ) )


def test_the_hook_reads_the_setting_end_to_end_from_the_lupin_root_it_is_given( tmp_path ):
    """No stand-in for scope_file_of: the real INI read, the real repo name, the real scope file."""
    repo  = _scoped_repo( tmp_path )
    lupin = _lupin_with_ini( tmp_path, f"[Lupin: Baseline]\nexternal repo repo markdown scope file = {SCOPE_REL}\n" )
    words = f"{ROOT}{WORD_LIST_REL}"
    ( lupin / WORD_LIST_REL.lstrip( "/" ) ).write_bytes( open( words, "rb" ).read() )
    rc, out, err = _gate( repo, lupin )
    assert rc == gate.EXIT_OK, out + err


def _clone_elsewhere( tmp_path ):
    """A clone of the scoped repo in a renamed folder, with the dated pages staged."""
    source = _scoped_repo( tmp_path )
    clone  = tmp_path / "elsewhere"
    subprocess.run( [ "git", "clone", "-q", str( source ), str( clone ) ], check=True )
    for path in ( "TODO.md", "history.md" ):
        ( clone / path ).write_text( DATED )
        _git( clone, "add", path )
    return clone


def test_a_clone_in_a_folder_with_another_name_still_finds_its_scope_file( tmp_path ):
    """The clone's folder is not a registered name; its origin names the registered repo."""
    clone = _clone_elsewhere( tmp_path )
    lupin = _lupin_with_ini( tmp_path, f"[Lupin: Baseline]\nexternal repos = lupin, repo\nexternal repo repo markdown scope file = {SCOPE_REL}\n" )
    ( lupin / WORD_LIST_REL.lstrip( "/" ) ).write_bytes( open( f"{ROOT}{WORD_LIST_REL}", "rb" ).read() )
    assert gate.scope_file_of( str( clone ), str( lupin ) ) == SCOPE_REL
    rc, out, err = _gate( clone, lupin )
    assert rc == gate.EXIT_OK and "0 findings in 2 files" in out, out + err


# ── staged Python ────────────────────────────────────────────────────────────

BARE_DEF = "def bare():\n    return 1\n"
DOCUMENTED = 'def told():\n    """Return one."""\n    return 1\n'


def _python_lupin( tmp_path, keys="" ):
    """A scratch Lupin root with the real word list and the given keys for the repo named `repo`."""
    lupin = _lupin_with_ini( tmp_path, f"[Lupin: Baseline]\nexternal repos = lupin, repo\n{keys}" )
    ( lupin / WORD_LIST_REL.lstrip( "/" ) ).write_bytes( open( f"{ROOT}{WORD_LIST_REL}", "rb" ).read() )
    return lupin


def test_a_new_python_function_with_no_docstring_refuses_the_commit( tmp_path ):
    rc, out, _ = _gate( _repo( tmp_path, { "pkg/a.py": BARE_DEF } ), _python_lupin( tmp_path ) )
    assert rc == gate.EXIT_REFUSED and "pkg/a.py:1: bare has no docstring" in out and "1 missing docstrings in 1 new definitions" in out


def test_a_documented_python_function_passes_both_checks( tmp_path ):
    rc, out, _ = _gate( _repo( tmp_path, { "pkg/a.py": DOCUMENTED } ), _python_lupin( tmp_path ) )
    assert rc == gate.EXIT_OK and "0 findings in 1 files" in out and "0 missing docstrings in 1 new definitions" in out


def test_a_staged_docstring_line_is_linted_and_a_reasoned_waiver_drops_it( tmp_path ):
    bad  = 'def told():\n    """This is VERY important."""\n'
    repo = _repo( tmp_path, { "pkg/a.py": bad } )
    rc, out, _ = _gate( repo, _python_lupin( tmp_path ) )
    assert rc == gate.EXIT_REFUSED and "pkg/a.py:2: caps:" in out and "0 missing docstrings" in out
    ( repo / "pkg" / "a.py" ).write_text( bad.rstrip( "\n" ) + "  # doc-lint: waive caps -- quoted vendor text\n" )
    _git( repo, "add", "pkg/a.py" )
    assert _gate( repo, tmp_path / "lupin" )[ 0 ] == gate.EXIT_OK


def test_an_old_undocumented_function_in_an_edited_file_is_not_reported( tmp_path ):
    repo = _repo( tmp_path, { "pkg/a.py": BARE_DEF } )
    _git( repo, "commit", "-qm", "add" )
    ( repo / "pkg" / "a.py" ).write_text( BARE_DEF + "\n\n" + DOCUMENTED )
    _git( repo, "add", "pkg/a.py" )
    rc, out, _ = _gate( repo, _python_lupin( tmp_path ) )
    assert rc == gate.EXIT_OK and "in 1 new definitions" in out, out


def test_the_staged_bytes_are_judged_not_the_working_tree( tmp_path ):
    repo = _repo( tmp_path, { "pkg/a.py": BARE_DEF } )
    ( repo / "pkg" / "a.py" ).write_text( DOCUMENTED )
    assert _gate( repo, _python_lupin( tmp_path ) )[ 0 ] == gate.EXIT_REFUSED


def test_the_first_commit_of_a_repository_is_checked_too( tmp_path ):
    repo = tmp_path / "repo"
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    ( repo / "a.py" ).write_text( BARE_DEF )
    _git( repo, "add", "a.py" )
    rc, out, err = _gate( repo, _python_lupin( tmp_path ) )
    assert rc == gate.EXIT_REFUSED and "a.py:1: bare has no docstring" in out, out + err


@pytest.mark.parametrize( "keys, path", [
    ( "external repo repo index source dirs = src\n", "tools/a.py" ),
    ( "external repo repo index test dirs = checks\n", "checks/a.py" ),
    ( "external repo repo index exclude = vendored\n", "vendored/a.py" ),
    ( "external repo repo index exclude files = tool/gen_*.py\n", "tool/gen_a.py" ),
    ( "", "pkg/test_a.py" ),
    ( "", "tests/a.py" ),
] )
def test_a_python_file_the_repos_settings_leave_out_is_not_checked( tmp_path, keys, path ):
    rc, out, err = _gate( _repo( tmp_path, { path: BARE_DEF } ), _python_lupin( tmp_path, keys ) )
    assert rc == gate.EXIT_OK and out == "", out + err


@pytest.mark.parametrize( "dirs", [ "src", "src/", "." ] )
def test_a_file_under_the_configured_source_dirs_is_checked( tmp_path, dirs ):
    lupin = _python_lupin( tmp_path, f"external repo repo index source dirs = {dirs}\n" )
    rc, out, err = _gate( _repo( tmp_path, { "src/a.py": BARE_DEF } ), lupin )
    assert rc == gate.EXIT_REFUSED and "src/a.py:1: bare has no docstring" in out, out + err


def test_a_bad_index_setting_gives_no_verdict( tmp_path ):
    lupin = _python_lupin( tmp_path, "external repo repo index source dirs = ../up\n" )
    rc, _, err = _gate( _repo( tmp_path, { "src/a.py": DOCUMENTED } ), lupin )
    assert rc == gate.EXIT_UNCHECKED and "index source dirs" in err


def test_the_installed_hook_refuses_an_undocumented_python_function( tmp_path ):
    repo = _repo( tmp_path )
    assert _install( repo ).returncode == 0
    ( repo / "a.py" ).write_text( BARE_DEF )
    _git( repo, "add", "a.py" )
    refused = _git( repo, "commit", "-qm", "bad" )
    assert refused.returncode == 1 and "a.py:1: bare has no docstring" in refused.stdout + refused.stderr and "REFUSED" in refused.stderr
