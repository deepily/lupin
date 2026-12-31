"""
The shipped settings name the wrapper builder's page-class file.

With the key blank, the commit gate judged the builder's dated log as a reference page and refused every entry.
These tests read the real lupin-app.ini and run the real gate over a scratch repo with the builder's name.

Venue: :7999-eligible. No server, no network, every write under tmp_path.
"""
import io
import subprocess

import pytest

import cosa.utils.util as cu
from code_health import gate

ROOT  = cu.get_project_root()
REPO  = "unified-headless-wrapper-builder"
LOG   = "src/uhw_kernel/BUILD.md"
NOTE  = "src/uhw_kernel/docs/note.md"
SCOPE = f"warn {LOG}\nrecord src/uhw_kernel/docs/\n"     # the two lines the builder commits at the path the setting names
LONG  = " ".join( [ "word" ] * 40 )
ENTRY = f"# Build log\n\n## 2026-12-07 14:00\n\nRow 59876b85 is blocked. This {LONG}.\n"


def git( repo, *args ):
    """Ensures: runs git in repo and returns its output; raises when git fails."""
    done = subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@example.com", "-c", "user.name=t", *args ], capture_output=True, text=True, check=True )
    return done.stdout


def staged_repo( tmp_path, pages, scope=SCOPE ):
    """Ensures: returns a builder-named repo, scope committed (None for no file), pages staged."""
    repo = tmp_path / REPO
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    files = { "README.txt": "start\n" }
    if scope is not None: files[ gate.scope_file_of( str( repo ), ROOT ) ] = scope
    for path, text in files.items():
        ( repo / path ).parent.mkdir( parents=True, exist_ok=True )
        ( repo / path ).write_text( text, encoding="utf-8" )
    git( repo, "add", "." )
    git( repo, "commit", "-qm", "start" )
    for path, text in pages.items():
        ( repo / path ).parent.mkdir( parents=True, exist_ok=True )
        ( repo / path ).write_text( text, encoding="utf-8" )
        git( repo, "add", path )
    return repo


def run_gate( repo ):
    """Ensures: runs the commit gate with this checkout's settings; returns exit code and output."""
    out, err = io.StringIO(), io.StringIO()
    code = gate.main( [ "--hook", "pre-commit", "--repo-root", str( repo ), "--lupin-root", ROOT ], out=out, err=err )
    return code, out.getvalue() + err.getvalue()


def test_the_shipped_settings_name_the_builders_page_class_file( tmp_path ):
    repo = tmp_path / REPO
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    assert gate.scope_file_of( str( repo ), ROOT ) == "src/conf/markdown-scope.txt"


def test_a_dated_log_entry_is_warned_about_and_not_refused( tmp_path ):
    code, said = run_gate( staged_repo( tmp_path, { LOG: ENTRY } ) )
    assert code == gate.EXIT_OK, said
    assert f"{LOG}:" in said and "warn class, not refused" in said


def test_without_the_committed_file_the_same_entry_is_refused( tmp_path ):
    code, said = run_gate( staged_repo( tmp_path, { LOG: ENTRY }, scope=None ) )
    assert code == gate.EXIT_REFUSED, said
    assert "iso-date" in said and "bare-ref" in said and "sentence-length" in said


@pytest.mark.parametrize( "text, expected", [ ( "# Note\n\n## 2026-12-07\n\nRow 59876b85 is blocked.\n", gate.EXIT_OK ), ( f"# Note\n\nThis {LONG}.\n", gate.EXIT_REFUSED ) ], ids=[ "dates_and_ids", "long_sentence" ] )
def test_a_builder_note_may_hold_dates_and_ids_but_not_long_sentences( tmp_path, text, expected ):
    code, said = run_gate( staged_repo( tmp_path, { NOTE: text } ) )
    assert code == expected, said
