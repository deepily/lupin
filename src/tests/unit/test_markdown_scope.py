"""
The page classes of an onboarded repo's markdown pages: parse, match, read and filter.

The scope text is the mobile app's own file as committed, copied here as a fixture.
So the parser is measured on the real producer's format. Repositories are scratch `git init` folders under tmp_path.

Venue: :7999-eligible. No server, no network, every write under tmp_path.
"""
import io
import subprocess

import pytest

from cosa.repo.doc_lint import markdown_scope as ms
from cosa.repo.doc_lint.text_rules import Finding

# The mobile app's tool/data/markdown_scope.txt entries, as committed in lupin-mobile at a1ab10e.
MOBILE_SCOPE = """# The class of each markdown page, read by tool/markdown_gate.py.
#
#   reference     every rule, on every line of the file

exempt        history/
exempt        todo-archive/
exempt        src/rnd/

warn          .claude/
reference     .claude/commands/

record-lines  src/docs/decisions/README.md
record        bug-fix-queue.md

record-lines  history.md
record-lines  TODO.md
"""


def _git( repo, *args ):
    return subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@example.com", "-c", "user.name=t", *args ], capture_output=True, text=True, check=True )


# ── parsing and matching ────────────────────────────────────────────────────

def test_the_mobile_file_parses_into_entries_in_file_order():
    entries = ms.parse_scope( MOBILE_SCOPE, "scope.txt" )
    assert entries[ 0 ] == ( "history/", "exempt" ) and entries[ -1 ] == ( "TODO.md", "record-lines" ) and len( entries ) == 9


@pytest.mark.parametrize( "text, message", [
    ( "loud  a.md\n",              "scope.txt:1: expected a class" ),
    ( "exempt a.md b.md\n",        "scope.txt:1: expected a class" ),
    ( "\nexempt notes.txt\n",      "scope.txt:2: notes.txt must be a .md file or a folder" ),
    ( "exempt a.md\nwarn a.md\n",  "scope.txt:2: a.md is listed twice" ),
] )
def test_a_malformed_line_is_refused_with_the_line_named( text, message ):
    with pytest.raises( ms.ScopeError, match=message ): ms.parse_scope( text, "scope.txt" )


@pytest.mark.parametrize( "path, cls", [
    ( "history/2026-11.md",          "exempt" ),
    ( ".claude/skills/x.md",         "warn" ),
    ( ".claude/commands/plan.md",    "reference" ),       # the longer folder wins
    ( "history.md",                  "record-lines" ),
    ( "src/history.md",              "reference" ),       # a file entry matches that one path only
    ( "README.md",                   "reference" ),       # unlisted
] )
def test_class_of_takes_the_longest_match_and_defaults_to_reference( path, cls ):
    assert ms.class_of( path, ms.parse_scope( MOBILE_SCOPE, "scope.txt" ) ) == cls


# ── the filter ──────────────────────────────────────────────────────────────

def _f( path, rule ):
    return Finding( path, 3, rule, f"{rule} message" )


def test_the_filter_holds_each_finding_to_its_page_class():
    out     = io.StringIO()
    keep    = ms.scope_filter( ms.parse_scope( MOBILE_SCOPE, "scope.txt" ), out )
    given   = [ _f( "history/a.md", "caps" ),                    # exempt: dropped
                _f( "TODO.md", "iso-date" ), _f( "TODO.md", "bare-ref" ), _f( "TODO.md", "caps" ),
                _f( "bug-fix-queue.md", "reference-length" ),     # record: a record allowance
                _f( "history.md", "capability-length" ),          # record-lines: a page-level rule
                _f( "README.md", "reference-length" ),            # reference: a page-level rule stays
                _f( ".claude/skills/x.md", "caps" ) ]             # warn: printed, not refused
    kept    = keep( given )
    assert kept == [ _f( "TODO.md", "caps" ), _f( "README.md", "reference-length" ) ]
    assert out.getvalue() == ".claude/skills/x.md:3: caps: caps message (warn class, not refused)\n"


def test_a_warn_finding_on_a_page_level_rule_is_dropped_before_it_is_printed():
    out = io.StringIO()
    assert ms.scope_filter( [ ( "w/", "warn" ) ], out )( [ _f( "w/a.md", "reference-length" ) ] ) == [] and out.getvalue() == ""


# ── reading at a revision ───────────────────────────────────────────────────

def test_read_scope_reads_the_revision_not_the_working_tree( tmp_path ):
    repo = tmp_path / "repo"
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    ( repo / "scope.txt" ).write_text( "exempt history/\n" )
    _git( repo, "add", "scope.txt" )
    _git( repo, "commit", "-qm", "scope" )
    ( repo / "scope.txt" ).write_text( "exempt history/\nexempt TODO.md\n" )   # a loosening that is not committed
    assert ms.read_scope( repo, "HEAD", "scope.txt" ) == ( [ ( "history/", "exempt" ) ], None )


def test_read_scope_with_no_file_at_the_revision_gives_no_entries_and_says_so( tmp_path ):
    repo = tmp_path / "repo"
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    ( repo / "a.md" ).write_text( "# A\n" )
    _git( repo, "add", "a.md" )
    _git( repo, "commit", "-qm", "a" )
    entries, notice = ms.read_scope( repo, "HEAD", "tool/data/markdown_scope.txt" )
    assert entries == [] and notice == "NOTICE  tool/data/markdown_scope.txt is not in HEAD; every markdown page is a reference page"
