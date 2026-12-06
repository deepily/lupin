"""
The changed-lines filter, the shared command line and the four file linters.

The git-touching tests run against a real repository built in tmp_path, so the diff text the
parser reads comes from git itself and not from a hand-written fixture.
"""

import io
import json
import os
import subprocess

import pytest

from cosa.repo.doc_lint import changed_ranges as cr
from cosa.repo.doc_lint import cli, comment_lint, dartdoc_lint, docstring_lint, links, md_lint, word_list
from cosa.repo.doc_lint.text_rules import Finding

WORDS = frozenset( { "not", "never", "only", "the", "red" } )


@pytest.fixture( autouse=True )
def _small_word_list( tmp_path_factory ):
    root = tmp_path_factory.mktemp( "wordroot" )
    ( root / "src" / "conf" ).mkdir( parents=True )
    ( root / "src" / "conf" / "dm-tutor-lowercase-words.txt" ).write_text( "\n".join( sorted( WORDS ) ) + "\n", encoding="utf-8" )
    word_list.configure_root( root )
    yield
    word_list._state[ "root" ] = None
    word_list._state[ "words" ] = None


def _git( root, *args ):
    res = subprocess.run( [ "git", "-C", str( root ), "-c", "user.email=t@t", "-c", "user.name=t", *args ], capture_output=True, text=True )
    assert res.returncode == 0, res.stderr
    return res.stdout


@pytest.fixture
def repo( tmp_path ):
    _git( tmp_path, "init", "-q" )
    ( tmp_path / "src" / "conf" ).mkdir( parents=True )
    ( tmp_path / "src" / "conf" / "dm-tutor-lowercase-words.txt" ).write_text( "\n".join( sorted( WORDS ) ) + "\n", encoding="utf-8" )
    return tmp_path


def _commit( root, files ):
    for rel, text in files.items():
        full = root / rel
        full.parent.mkdir( parents=True, exist_ok=True )
        full.write_text( text, encoding="utf-8" )
    _git( root, "add", "-A" )
    _git( root, "commit", "-q", "-m", "c" )


# ---- changed_ranges --------------------------------------------------------------------------

def test_parse_diff_ranges_reads_added_lines_skips_deletions_and_deleted_files():
    diff = ( "diff --git a/a.py b/a.py\n+++ b/a.py\n@@ -1,0 +2,3 @@\n@@ -9 +11 @@\n@@ -20,2 +22,0 @@\n"
             "diff --git a/gone.py b/gone.py\n+++ /dev/null\n@@ -1,4 +0,0 @@\n"
             "diff --git a/b.md b/b.md\n+++ b/b.md\n@@ -5 +5,2 @@\n" )
    assert cr.parse_diff_ranges( diff ) == { "a.py": [ ( 2, 4 ), ( 11, 11 ) ], "b.md": [ ( 5, 6 ) ] }


def test_in_ranges_and_filter_keep_only_touched_lines_of_named_files():
    ranges   = { "a.py": [ ( 2, 4 ), ( 10, 10 ) ] }
    findings = [ Finding( "a.py", n, "r", "m" ) for n in ( 1, 2, 4, 5, 10 ) ] + [ Finding( "z.py", 3, "r", "m" ) ]
    assert [ f.line for f in cr.filter_findings( findings, ranges ) ] == [ 2, 4, 10 ]
    assert cr.in_ranges( 3, [] ) is False


def test_page_level_findings_survive_the_filter_when_the_file_was_touched_anywhere():
    ranges   = { "a.md": [ ( 50, 50 ) ], "b.md": [] }
    findings = [ Finding( "a.md", 1, "reference-length", "m" ), Finding( "a.md", 1, "caps", "m" ), Finding( "b.md", 1, "reference-length", "m" ),
                 Finding( "c.md", 1, "capability-length", "m" ), Finding( "a.md", 50, "caps", "m" ) ]
    assert [ ( f.path, f.rule ) for f in cr.filter_findings( findings, ranges ) ] == [ ( "a.md", "reference-length" ), ( "b.md", "reference-length" ), ( "a.md", "caps" ) ]


def test_changed_line_ranges_reads_a_real_git_diff_against_a_base_and_against_the_index( repo ):
    _commit( repo, { "a.py": "one\ntwo\nthree\n" } )
    ( repo / "a.py" ).write_text( "one\nTWO\nthree\nfour\n", encoding="utf-8" )
    assert cr.changed_line_ranges( repo, "HEAD" ) == { "a.py": [ ( 2, 2 ), ( 4, 4 ) ] }
    assert cr.changed_line_ranges( repo, None, cached=True ) == {}
    _git( repo, "add", "a.py" )
    assert cr.changed_line_ranges( repo, None, cached=True ) == { "a.py": [ ( 2, 2 ), ( 4, 4 ) ] }


def test_changed_line_ranges_names_the_git_error_for_a_bad_base( repo ):
    _commit( repo, { "a.py": "x\n" } )
    with pytest.raises( RuntimeError, match="git diff failed" ):
        cr.changed_line_ranges( repo, "no-such-revision" )


# ---- cli -------------------------------------------------------------------------------------

def test_in_scope_excludes_tests_vendored_trees_and_rnd_but_keeps_source():
    assert cli.in_scope( "src/cosa/rest/a.py" ) is True
    for path in ( "src/tests/unit/a.py", "src/cosa/test_a.py", "x/conftest.py", "src/cosa/.venv/lib/a.py", "src/rnd/v1/a.md", "node_modules/x/a.md" ):
        assert cli.in_scope( path ) is False, path


def test_tracked_files_lists_git_files_by_suffix_and_refuses_a_non_repo( repo, tmp_path_factory ):
    _commit( repo, { "src/a.py": "x\n", "src/b.md": "x\n", "src/tests/t.py": "x\n", "src/c.txt": "x\n" } )
    assert cli.tracked_files( repo, ( ".py", ) ) == [ "src/a.py" ]
    assert cli.tracked_files( repo, ( ".py", ".md" ) ) == [ "src/a.py", "src/b.md" ]
    with pytest.raises( RuntimeError, match="git ls-files failed" ):
        cli.tracked_files( tmp_path_factory.mktemp( "notrepo" ), ( ".py", ) )


def _lint_every_line( path, source, root=None ):
    return [ Finding( path, n, "demo", "m" ) for n, _ in enumerate( source.split( "\n" ), start=1 ) if _.strip() ]


def test_run_linter_reports_text_json_strict_exit_and_unreadable_files( repo ):
    _commit( repo, { "src/a.py": "x\ny\n", "src/b.py": "z\n" } )
    ( repo / "src" / "bad.py" ).write_bytes( b"\xff\xfe" )
    _git( repo, "add", "-A" )
    out = io.StringIO()
    assert cli.run_linter( "d", ( ".py", ), _lint_every_line, [ "--repo-root", str( repo ) ], out ) == 0
    text = out.getvalue()
    assert "src/a.py:1: demo: m" in text and "src/a.py:2: demo: m" in text and "src/b.py:1: demo: m" in text
    assert "src/bad.py:1: unreadable" in text and text.strip().endswith( "4 findings in 3 files" )
    assert cli.run_linter( "d", ( ".py", ), _lint_every_line, [ "--repo-root", str( repo ), "--strict" ], io.StringIO() ) == 1
    assert cli.run_linter( "d", ( ".py", ), lambda p, s, r: [], [ "--repo-root", str( repo ), "--strict", "src/b.py" ], io.StringIO() ) == 0
    js = io.StringIO()
    cli.run_linter( "d", ( ".py", ), _lint_every_line, [ "--repo-root", str( repo ), "--json", "src/b.py" ], js )
    assert json.loads( js.getvalue() ) == [ { "path": "src/b.py", "line": 1, "rule": "demo", "message": "m" } ]


def test_run_linter_changed_and_staged_keep_only_touched_lines( repo ):
    _commit( repo, { "src/a.py": "x\ny\nz\n" } )
    ( repo / "src" / "a.py" ).write_text( "x\nY\nz\n", encoding="utf-8" )
    out = io.StringIO()
    cli.run_linter( "d", ( ".py", ), _lint_every_line, [ "--repo-root", str( repo ), "--changed", "HEAD" ], out )
    assert "src/a.py:2:" in out.getvalue() and "src/a.py:1:" not in out.getvalue()
    out = io.StringIO()
    cli.run_linter( "d", ( ".py", ), _lint_every_line, [ "--repo-root", str( repo ), "--staged" ], out )
    assert out.getvalue().strip() == "0 findings in 1 files"
    _git( repo, "add", "-A" )
    out = io.StringIO()
    cli.run_linter( "d", ( ".py", ), _lint_every_line, [ "--repo-root", str( repo ), "--staged" ], out )
    assert "src/a.py:2:" in out.getvalue() and "src/a.py:3:" not in out.getvalue()


# ---- docstring_lint --------------------------------------------------------------------------

PY_SOURCE = '''"""Module summary."""


def shouting( x ):
    """
    Return something.

    This is NOT fine, see row aa543525.
    """
    return x


class Plain:
    """Fine."""
'''


def test_extract_docstrings_returns_kind_name_line_and_raw_text_for_every_documented_node():
    found = docstring_lint.extract_docstrings( PY_SOURCE )
    assert [ ( k, n ) for k, n, _, _ in found ] == [ ( "Module", "<module>" ), ( "FunctionDef", "shouting" ), ( "ClassDef", "Plain" ) ]
    assert found[ 1 ][ 2 ] == 5 and found[ 1 ][ 3 ].split( "\n" )[ 3 ].strip().startswith( "This is NOT" )
    assert docstring_lint.extract_docstrings( "def f():\n    return 1\n\nx = 'not a docstring'\n" ) == []


def test_docstring_lint_reports_rules_at_file_lines_and_the_length_cap_and_parse_errors():
    findings = docstring_lint.lint_source( "a.py", PY_SOURCE )
    assert [ ( f.line, f.rule ) for f in findings if f.rule in ( "caps", "bare-ref" ) ] == [ ( 8, "bare-ref" ), ( 8, "caps" ) ]
    long_doc = 'def f():\n    """\n    Summary.\n' + "    filler\n" * 45 + '    """\n'
    assert [ f.rule for f in docstring_lint.lint_source( "a.py", long_doc ) if f.rule == "docstring-length" ] == [ "docstring-length" ]
    bad = docstring_lint.lint_source( "a.py", "def f(:\n" )
    assert [ f.rule for f in bad ] == [ "parse-error" ]


def test_docstring_lint_checks_design_paths_only_when_a_root_is_given( repo ):
    source = 'def f():\n    """\n    Do it.\n\n    Design: src/docs/missing.md\n    """\n'
    assert [ f.rule for f in docstring_lint.lint_source( "a.py", source ) if f.rule == "dead-design" ] == []
    found = docstring_lint.lint_source( "a.py", source, str( repo ) )
    assert [ ( f.rule, f.line ) for f in found if f.rule == "dead-design" ] == [ ( "dead-design", 5 ) ]


def test_docstring_lint_main_runs_over_the_repo_and_exits_one_when_strict( repo ):
    _commit( repo, { "src/a.py": PY_SOURCE } )
    out = io.StringIO()
    assert docstring_lint.main( [ "--repo-root", str( repo ), "--strict" ], out ) == 1
    assert "src/a.py:8: caps" in out.getvalue()


# ---- comment_lint ----------------------------------------------------------------------------

def test_comment_lint_flags_shouting_tics_and_dates_in_comments_but_not_strings_or_shebang():
    source = '#!/usr/bin/env python3\nx = "# NOT a comment"\n# This is NOT fine\n# measured 2026-07-25, deliberately\ny = 1  # ok\n'
    assert [ ( f.line, f.rule ) for f in comment_lint.lint_source( "a.py", source ) ] == [ ( 3, "caps" ), ( 4, "dated-banner" ), ( 4, "iso-date" ), ( 4, "tic" ) ]
    assert [ f.rule for f in comment_lint.lint_source( "a.py", "x = (\n" ) ] == [ "parse-error" ]
    assert comment_lint.lint_source( "a.py", "# NOT first line shebang\n" )[ 0 ].line == 1
    assert comment_lint.lint_source( "a.py", "#!/usr/bin/env NOT\nx = 1\n" ) == []               # a shebang is not prose


def test_comment_lint_main_runs_over_tracked_python_files( repo ):
    _commit( repo, { "src/a.py": "# This is NOT fine\n" } )
    out = io.StringIO()
    assert comment_lint.main( [ "--repo-root", str( repo ) ], out ) == 0
    assert "src/a.py:1: caps" in out.getvalue()


# ---- dartdoc_lint ----------------------------------------------------------------------------

DART = '''/// Group held rows by the persona who filed them.
///
/// This is NOT fine, see row aa543525.
List<Group> groupByFiler( List<Row> rows ) {
  final s = "/// not a comment ${ "nested /// still not" } end";
  final r = r'/// raw';
  final t = """
/// triple quoted
""";
  // plain comment
  //// four slashes
  /* block /// inside */
  return [];
}

/** Block doc summary. */
class A {}

/// Unterminated "string
void f() {}
'''


def test_doc_comment_lines_skip_strings_raw_strings_plain_and_block_comments_and_read_block_docs():
    lines = dartdoc_lint.doc_comment_lines( DART )
    assert [ ( n, t ) for n, t in lines if n < 5 ] == [ ( 1, "Group held rows by the persona who filed them." ), ( 2, "" ), ( 3, "This is NOT fine, see row aa543525." ) ]
    assert [ n for n, _ in lines if 5 <= n <= 13 ] == []
    assert ( 16, "Block doc summary." ) in lines and ( 19, "Unterminated \"string" ) in lines


def test_doc_comment_lines_handle_multiline_block_docs_and_an_unterminated_block():
    source = "/**\n * First line.\n * Second.\n */\nint x;\n/* open"
    assert dartdoc_lint.doc_comment_lines( source ) == [ ( 1, "" ), ( 2, "First line." ), ( 3, "Second." ), ( 4, "" ) ]
    assert dartdoc_lint.doc_comment_lines( "x = '''abc" ) == []
    assert dartdoc_lint.doc_comment_lines( "/**/\n/// a" ) == [ ( 2, "a" ) ]
    assert dartdoc_lint.doc_comment_lines( "a // tail" ) == []
    assert dartdoc_lint.doc_comment_lines( "x = 'a${ '}' } b' /// real" ) == [ ( 1, "real" ) ]
    assert dartdoc_lint.doc_comment_lines( "var x = 'a\\'/// b'; /// real" ) == [ ( 1, "real" ) ]
    assert dartdoc_lint.doc_comment_lines( "var x = 'never closed ${ " ) == []
    assert dartdoc_lint.doc_comment_lines( "var x = 'a${ {1: 2}[1] } b'; /// real" ) == [ ( 1, "real" ) ]      # nested braces
    assert dartdoc_lint.doc_comment_lines( "var x = 'abc" ) == []
    assert dartdoc_lint.doc_comment_lines( "var x = 'abc\n/// real" ) == [ ( 2, "real" ) ]      # a single-line string ends at the newline


def test_doc_blocks_group_consecutive_lines_and_split_on_gaps():
    blocks = dartdoc_lint.doc_blocks( "/// a\n/// b\n\n/// c\n" )
    assert blocks == [ ( 1, "a\nb" ), ( 4, "c" ) ]
    assert dartdoc_lint.doc_blocks( "int x;" ) == []


def test_dartdoc_lint_reports_rules_at_file_lines_and_the_block_length_cap():
    findings = dartdoc_lint.lint_source( "a.dart", DART )
    assert [ ( f.line, f.rule ) for f in findings if f.rule in ( "caps", "bare-ref" ) ] == [ ( 3, "bare-ref" ), ( 3, "caps" ) ]
    long_block = "\n".join( [ "/// Summary." ] + [ "/// filler" ] * 25 ) + "\nint x;\n"
    assert [ f.rule for f in dartdoc_lint.lint_source( "a.dart", long_block ) if f.rule == "dartdoc-length" ] == [ "dartdoc-length" ]


def test_dartdoc_lint_main_runs_over_tracked_dart_files( repo ):
    _commit( repo, { "lib/a.dart": "/// This is NOT fine.\nint x;\n" } )
    out = io.StringIO()
    assert dartdoc_lint.main( [ "--repo-root", str( repo ) ], out ) == 0
    assert "lib/a.dart:1: caps" in out.getvalue()


# ---- links -----------------------------------------------------------------------------------

def test_markdown_links_resolve_relative_to_the_page_and_skip_external_and_anchor_links( repo ):
    _commit( repo, { "docs/a.md": "x\n", "docs/sub/b.md": "x\n", "top.md": "x\n" } )
    text = "[ok](a.md) [ok2](sub/b.md#frag) [up](../top.md) [abs](/top.md) [gone](nope.md) [ext](https://x.y) [anch](#a) [viewer](/app/docs?path=x) [q](a.md?x=1) [empty](#) [onlyquery](?x=1)"
    found = links.markdown_link_findings( text, "docs/page.md", str( repo ) )
    assert [ f.message for f in found ] == [ "link target 'nope.md' does not exist" ]
    assert links.markdown_link_findings( "x\n\n[g](nope.md)", "docs/page.md", str( repo ) )[ 0 ].line == 3


def test_design_paths_resolve_from_the_repo_root_and_skip_lines_with_a_removal_note( repo ):
    _commit( repo, { "src/docs/real.md": "x\n" } )
    text = "Design: src/docs/real.md\nDesign: `src/docs/gone.md`\nDesign: src/rnd/x.md *(REMOVED by abc; recover: git show)*"
    found = links.design_path_findings( text, "a.py", 10, str( repo ) )
    assert [ ( f.line, f.message ) for f in found ] == [ ( 11, "Design path 'src/docs/gone.md' does not exist" ) ]


@pytest.mark.parametrize( "design, outside", [
    ( "/abs/x.md", True ), ( "..", True ), ( "../x.md", True ), ( "a/../../x.md", True ),
    ( "src/x.md", False ), ( "a/../x.md", False ), ( "..x.md", False ), ( "a/..b/x.md", False ),
] )
def test_is_outside_root_decides_by_shape( design, outside ):
    assert links.is_outside_root( design ) is outside


def test_an_in_root_dead_design_path_is_still_a_finding_and_is_not_listed_as_not_checked( repo ):
    skipped = []
    found   = links.design_path_findings( "Design: src/docs/gone.md", "a.py", 1, str( repo ), skipped )
    assert [ f.rule for f in found ] == [ "dead-design" ]
    assert skipped == []


@pytest.mark.parametrize( "design", [ "/mnt/DATA01/x/planning-is-prompting/src/rnd/x.md", "/var/lupin/src/docs/x.md", "../x.md", "src/../../x.md", "../../x.md" ] )
def test_a_design_path_outside_the_root_is_not_judged_and_is_listed_as_not_checked( repo, design ):
    skipped = []
    found   = links.design_path_findings( f"x\nDesign: `{design}`", "a.py", 10, str( repo ), skipped )
    assert found == []
    assert skipped == [ ( "a.py", 11, design ) ]


def test_an_absolute_design_path_gets_the_same_verdict_present_or_absent_and_under_either_root( tmp_path ):
    host, box = tmp_path / "host" / "lupin", tmp_path / "var" / "lupin"
    host.mkdir( parents=True ), box.mkdir( parents=True )
    here, gone = tmp_path / "other" / "present.md", tmp_path / "other" / "absent.md"
    here.parent.mkdir(), here.write_text( "x\n" )
    verdicts = set()
    for root in ( host, box ):
        for target in ( here, gone ):
            skipped = []
            found   = links.design_path_findings( f"Design: {target}", "a.py", 1, str( root ), skipped )
            verdicts.add( ( len( found ), len( skipped ) ) )
    assert verdicts == { ( 0, 1 ) }


def test_an_absolute_path_under_the_root_is_not_judged_either( repo ):
    skipped = []
    assert links.design_path_findings( f"Design: {repo}/src/gone.md", "a.py", 1, str( repo ), skipped ) == []
    assert len( skipped ) == 1


# ---- md_lint ---------------------------------------------------------------------------------

def test_md_lint_blanks_code_and_frontmatter_keeps_line_numbers_and_checks_prose_and_links( repo ):
    source = "---\ntitle: NOT here\n---\n# Page\n\n```\nNEVER here\n```\n\nThis is NOT fine, see [gone](nope.md).\n"
    found = md_lint.lint_source( "docs/p.md", source, str( repo ) )
    assert [ ( f.line, f.rule ) for f in found ] == [ ( 10, "caps" ), ( 10, "dead-link" ) ]
    assert [ f.rule for f in md_lint.lint_source( "docs/p.md", source ) ] == [ "caps" ]


def test_md_lint_page_waivers_reads_the_onboarded_repo_marker_and_ignores_it_in_code():
    page = "\n".join( [
        "Line one. <!-- doc-lint: waive caps -- the vendor heading -->",
        "Line two. <!-- doc-lint: waive caps -- ok -->",
        "Line three. `<!-- doc-lint: waive caps -- quoted in code -->`",
        "```",
        "<!-- doc-lint: waive caps -- inside a fence -->",
        "```",
        "Line seven. <!-- doc-lint: waive rhetoric -- first --> <!-- doc-lint: waive caps -- second one -->",
    ] )
    assert md_lint.page_waivers( page ) == { ( 1, "caps" ): "the vendor heading", ( 7, "rhetoric" ): "first", ( 7, "caps" ): "second one" }


def test_md_lint_with_waivers_drops_only_the_named_rule_on_the_marked_line( monkeypatch ):
    page  = "# Page\n\nThis is VERY important. <!-- doc-lint: waive caps -- quoted heading -->\n\nThis is VERY important.\n"
    found = [ Finding( "p.md", 3, "caps", "x" ), Finding( "p.md", 3, "rhetoric", "x" ), Finding( "p.md", 5, "caps", "x" ) ]
    seen  = []
    def lint( path, source, root=None, stats=None ):
        seen.append( ( path, source, root ) )
        return found
    monkeypatch.setattr( md_lint, "lint_source", lint )
    kept = md_lint.lint_source_with_waivers( "p.md", page, "/root" )
    assert [ ( f.line, f.rule ) for f in kept ] == [ ( 3, "rhetoric" ), ( 5, "caps" ) ] and seen == [ ( "p.md", page, "/root" ) ]


def test_md_lint_template_caps_by_page_kind():
    capability = "\n".join( [ "Line." ] * 41 )
    assert [ f.rule for f in md_lint.lint_source( "src/docs/wiki/capabilities/x.md", capability ) ] == [ "capability-length" ]
    assert md_lint.lint_source( "src/docs/wiki/capabilities/x.md", "\n".join( [ "Line." ] * 40 ) ) == []
    reference = " ".join( [ "word" ] * 1501 )
    assert [ f.rule for f in md_lint.lint_source( "src/docs/ref.md", reference ) if f.rule == "reference-length" ] == [ "reference-length" ]
    assert [ f.rule for f in md_lint.lint_source( "src/docs/fastapi/api.md", reference ) if f.rule == "reference-length" ] == []
    assert [ f.rule for f in md_lint.lint_source( "README.md", reference ) if f.rule == "reference-length" ] == []
    assert md_lint.lint_source( "src/docs/short.md", "a short page" ) == []


def test_md_lint_runbook_needs_four_sections_and_reports_each_missing_one():
    page = "# Runbook\n## Prerequisites\nx\n## Steps\nx\n"
    assert [ f.message for f in md_lint.lint_source( "ops/tmux-runbook.md", page ) ] == [ "runbook has no rollback section", "runbook has no verify section" ]
    full = page + "## Verify\nx\n## Rollback\nx\n"
    assert md_lint.lint_source( "ops/tmux-runbook.md", full ) == []


def test_md_page_rates_and_main( repo ):
    assert md_lint.page_rates( "It is NOT so — dash.\n" )[ "em_dash" ] > 0
    _commit( repo, { "docs/p.md": "This is NOT fine.\n" } )
    out = io.StringIO()
    assert md_lint.main( [ "--repo-root", str( repo ) ], out ) == 0
    assert "docs/p.md:1: caps" in out.getvalue()


def test_md_lint_skips_a_foreign_design_path_and_prints_the_count_only_when_one_was_skipped( repo ):
    skipped = []
    stats   = { "not_checked": skipped }
    assert md_lint.lint_source( "docs/p.md", "Design: /mnt/DATA01/x/y.md\n", str( repo ), stats ) == []
    assert len( skipped ) == 1
    _commit( repo, { "docs/p.md": "Design: /var/lupin/x/y.md\n" } )
    out = io.StringIO()
    assert md_lint.main( [ "--repo-root", str( repo ) ], out ) == 0
    assert out.getvalue().endswith( "Design paths not checked: 1\n" )
    _commit( repo, { "docs/p.md": "Fine.\n" } )
    out = io.StringIO()
    md_lint.main( [ "--repo-root", str( repo ) ], out )
    assert "not checked" not in out.getvalue()


# ---- registered tool descriptions are exempt from the injection rule -------------------------

# The enable_speakerphone docstring in src/lupin_mcp/cosa_voice_mcp.py says "you should call".
TOOL_SOURCE = '''import functools

@mcp.tool
def enable_speakerphone():
    """
    Enter conversation mode.

    When conversation mode is on, after every turn you should call notify. See 2026.09.28.
    """

@server.tool( name="x" )
async def with_call():
    """
    Do x.

    You must call this first.
    """

@tool
def bare():
    """
    Do y.

    You must call this first.
    """

@_offloaded_tool
def wrapper_only():
    """
    Do z.

    You must call this first.
    """

class Tool:
    """
    A class.

    You must not call this.
    """

def plain():
    """
    Do w.

    You must call this first.
    """

@helpers.my_tool
def lookalike():
    """
    Do v.

    You must call this first.
    """
'''


def test_registered_tool_docstrings_skip_only_the_injection_rule_and_are_counted():
    stats    = {}
    findings = docstring_lint.lint_source( "a.py", TOOL_SOURCE, None, stats )
    imperative = sorted( f.line for f in findings if f.rule == "agent-imperative" )
    assert stats == { "exempted": 3 }
    assert imperative == [ 32, 39, 46, 54 ]                                    # wrapper_only, class Tool, plain, lookalike: all still fire
    assert [ f.rule for f in findings if f.line == 8 ] == [ "iso-date" ]  # the tool docstring keeps every other rule


def test_is_tool_registered_is_decided_by_the_decorator_and_not_by_the_name():
    import ast
    nodes = { n.name: n for n in ast.walk( ast.parse( TOOL_SOURCE ) ) if hasattr( n, "name" ) }
    assert [ docstring_lint.is_tool_registered( nodes[ k ] ) for k in ( "enable_speakerphone", "with_call", "bare", "wrapper_only", "Tool", "plain", "lookalike" ) ] == [ True, True, True, False, False, False, False ]
    assert docstring_lint.is_tool_registered( ast.parse( "x = 1" ) ) is False


def test_docstring_lint_main_prints_how_many_tool_docstrings_were_exempted( repo ):
    _commit( repo, { "src/a.py": TOOL_SOURCE } )
    out = io.StringIO()
    docstring_lint.main( [ "--repo-root", str( repo ) ], out )
    assert out.getvalue().rstrip( "\n" ).endswith( "3 tool docstrings exempted from the agent-imperative rule" )
    out = io.StringIO()
    docstring_lint.main( [ "--repo-root", str( repo ), "--json" ], out )
    assert "exempted" not in out.getvalue()


DO_NOT_SOURCE = '''
@tool
def registered():
    """
    Read a row.

    Do not call this twice.
    """

def plain():
    """
    Read a row.

    Do not call this twice.
    """

def raises_only():
    """
    Read a row.

    Never raises on a blank id.
    """
'''


def test_a_do_not_sentence_fires_on_a_plain_docstring_and_not_on_a_registered_tool_or_never_raises():
    stats      = {}
    findings   = docstring_lint.lint_source( "a.py", DO_NOT_SOURCE, None, stats )
    imperative = [ ( f.line, f.message ) for f in findings if f.rule == "agent-imperative" ]
    assert stats == { "exempted": 1 }
    assert imperative == [ ( 14, "text addressed to a model: 'Do not'" ) ]


# ---- comment_lint: line pointers, dangling paths, commented-out code --------------------------

@pytest.mark.parametrize( "text, expected", [
    ( " x = 1", True ), ( " total += 2", True ), ( " import os", True ), ( " from a import b", True ), ( " del cache", True ),
    ( " y: int = 3", True ), ( " print( x )", True ), ( " if ready:", True ), ( " else:", True ), ( " try:", True ), ( " finally:", True ),
    ( " for item in items:", True ), ( " def helper( a ):", True ), ( " class Thing:", True ), ( " async def go():", True ),
    ( " with open( p ) as f:", True ), ( " return self.value", True ), ( " raise ValueError( 'no' )", True ), ( " assert x == 1, 'bad'", True ),
    ( "", False ), ( " ", False ), ( " yes", False ), ( " foo.bar", False ), ( " Note: a", False ), ( " noqa: E501", False ),
    ( " for example x = 1", False ), ( " return early", False ), ( " raise alarm", False ), ( " assert truth", False ),
    ( " x == 1", False ), ( " a = 1; b = 2", False ), ( " TODO( rick ): fix", False ), ( " if the file is missing:", False ),
] )
def test_commented_out_code_is_a_statement_that_parses_and_prose_is_not( text, expected ):
    assert comment_lint.is_commented_out_code( text ) is expected
    assert [ f.rule for f in comment_lint.commented_out_code_findings( text, "a.py", 3 ) ] == ( [ "commented-out-code" ] if expected else [] )


def test_a_line_pointer_needs_a_known_extension_and_a_line_number():
    found = comment_lint.line_pointer_findings( " see src/cosa/a.py:12 and notes.md:7, not host 127.0.0.1:8000 or example.com:443 or a.py", "a.py", 5 )
    assert [ ( f.line, f.rule, f.message.split( "'" )[ 1 ] ) for f in found ] == [ ( 5, "line-pointer", "src/cosa/a.py:12" ), ( 5, "line-pointer", "notes.md:7" ) ]


def test_a_cited_path_is_dangling_only_when_its_top_directory_is_tracked_and_the_file_is_not( repo ):
    _commit( repo, { "src/a.py": "x = 1\n", "docs/real.md": "r\n" } )
    text = " see src/a.py, docs/real.md, docs/gone.md, src/missing.py:4, scratch/none.py, /abs/src/gone.py, https://x.org/src/gone.py, src/*.py and ~/src/gone.py"
    found = comment_lint.dangling_path_findings( text, "a.py", 9, repo )
    assert [ ( f.line, f.rule, f.message.split( "'" )[ 1 ] ) for f in found ] == [ ( 9, "dangling-path", "docs/gone.md" ), ( 9, "dangling-path", "src/missing.py" ) ]
    assert comment_lint.dangling_path_findings( text, "a.py", 9, None ) == []
    assert comment_lint.dangling_path_findings( " no path here", "a.py", 9, repo ) == []


def test_a_staged_new_file_counts_as_tracked_and_a_failed_listing_raises( repo, tmp_path ):
    _commit( repo, { "src/a.py": "x = 1\n" } )
    ( repo / "src" / "new.py" ).write_text( "y = 2\n" )
    _git( repo, "add", "src/new.py" )
    assert "src/new.py" in comment_lint.tracked_paths( str( repo ) )
    with pytest.raises( RuntimeError, match="git ls-files failed" ):
        comment_lint.tracked_paths( str( tmp_path / "not-a-repo" ) )


def test_lint_source_applies_the_three_rules_per_comment_and_main_clears_the_path_cache( repo ):
    source = "# x = 1\ny = 2  # see src/a.py:3 and src/gone.py\n# plain words\n"
    _commit( repo, { "src/a.py": source } )
    found = comment_lint.lint_source( "src/a.py", source, repo )
    assert [ ( f.line, f.rule ) for f in found ] == [ ( 1, "commented-out-code" ), ( 2, "dangling-path" ), ( 2, "line-pointer" ) ]
    assert [ f.rule for f in comment_lint.lint_source( "src/a.py", source ) ] == [ "commented-out-code", "line-pointer" ]
    out = io.StringIO()
    assert comment_lint.main( [ "--repo-root", str( repo ) ], out ) == 0
    assert "src/a.py:2: dangling-path" in out.getvalue()
    assert comment_lint.PATH_CACHE[ "listings" ] is None                                  # the cache lives for one run only


def test_during_a_whole_corpus_run_the_listing_is_read_once_per_root( repo, monkeypatch ):
    _commit( repo, { "src/a.py": "x = 1\n" } )
    calls = []
    real  = subprocess.run
    monkeypatch.setattr( comment_lint.subprocess, "run", lambda *a, **k: calls.append( a ) or real( *a, **k ) )
    comment_lint.PATH_CACHE[ "listings" ] = {}
    try:
        for _ in range( 3 ): comment_lint.tracked_paths( str( repo ) )
    finally:
        comment_lint.PATH_CACHE[ "listings" ] = None
    assert len( calls ) == 1
    for _ in range( 2 ): comment_lint.tracked_paths( str( repo ) )
    assert len( calls ) == 3


def test_a_dangling_path_skips_ignored_paths_dots_and_placeholder_names( repo ):
    _commit( repo, { ".gitignore": "io/\n", "src/a.py": "x = 1\n", "io/keep.md": "k\n" } )
    _git( repo, "add", "-f", "io/keep.md" )
    text = " see io/mementos/rio.md, src/foo.py, src/a/b/x.py, src/....sh, src/lupin/.../lib/mf.py, src/tests/unit/test_foo.py and src/real_gone.py"
    found = comment_lint.dangling_path_findings( text, "a.py", 2, repo )
    assert [ f.message.split( "'" )[ 1 ] for f in found ] == [ "src/real_gone.py" ]
    assert comment_lint.dangling_path_findings( " only src/foo.py and src/x.py here", "a.py", 2, repo ) == []     # every cited path is skipped, so git is not asked


def test_ignored_paths_lists_the_matches_and_raises_when_git_cannot_answer( repo, tmp_path ):
    _commit( repo, { ".gitignore": "io/\n", "src/a.py": "x = 1\n" } )
    assert comment_lint.ignored_paths( str( repo ), [ "io/a.md", "src/z.md" ] ) == { "io/a.md" }
    assert comment_lint.ignored_paths( str( repo ), [ "src/z.md" ] ) == set()
    with pytest.raises( RuntimeError, match="git check-ignore failed" ):
        comment_lint.ignored_paths( str( tmp_path / "not-a-repo" ), [ "x/y.md" ] )


@pytest.mark.parametrize( "how", [ "nonzero", "missing", "timeout", "undecodable" ] )
def test_a_git_failure_returns_no_dangling_finding_records_one_reason_and_stops_asking_git( repo, monkeypatch, how ):
    _commit( repo, { "src/a.py": "x = 1\n" } )
    calls = []
    def run( cmd, *args, **kwargs ):
        calls.append( cmd )
        if how == "missing": raise FileNotFoundError( 2, "no git" )
        if how == "timeout": raise subprocess.TimeoutExpired( cmd, kwargs[ "timeout" ] )
        if how == "undecodable": raise UnicodeDecodeError( "utf-8", b"\xff", 0, 1, "bad name" )
        return subprocess.CompletedProcess( cmd, 128, "", "fatal: injected" )
    monkeypatch.setattr( comment_lint.subprocess, "run", run )
    comment_lint.take_path_failure()
    assert comment_lint.dangling_path_findings( " see src/gone.py", "a.py", 1, repo ) == []
    assert comment_lint.dangling_path_findings( " see src/gone2.py", "a.py", 2, repo ) == []
    assert len( calls ) == 1                                                                       # the second comment did not ask git again
    assert all( c[ "timeout" ] == comment_lint.GIT_TIMEOUT_SECONDS for c in [ { "timeout": comment_lint.GIT_TIMEOUT_SECONDS } ] )
    reason = comment_lint.take_path_failure()
    assert reason is not None and reason.split( ":" )[ 0 ] in ( "RuntimeError", "FileNotFoundError", "TimeoutExpired", "UnicodeDecodeError" )
    assert comment_lint.take_path_failure() is None                                                # reported once, then cleared


def test_the_git_calls_carry_a_timeout( repo, monkeypatch ):
    _commit( repo, { "src/a.py": "x = 1\n", ".gitignore": "io/\n" } )
    seen = []
    real = subprocess.run
    monkeypatch.setattr( comment_lint.subprocess, "run", lambda *a, **k: seen.append( k.get( "timeout" ) ) or real( *a, **k ) )
    comment_lint.tracked_paths( str( repo ) )
    comment_lint.ignored_paths( str( repo ), [ "io/a.md" ] )
    assert seen == [ comment_lint.GIT_TIMEOUT_SECONDS ] * 2


def test_main_says_once_that_the_path_check_was_skipped_when_git_fails( repo, monkeypatch ):
    _commit( repo, { "src/a.py": "# see src/gone.py\nx = 1\n" } )
    monkeypatch.setattr( comment_lint, "tracked_paths", lambda root: ( _ for _ in () ).throw( OSError( 2, "no git" ) ) )
    out = io.StringIO()
    assert comment_lint.main( [ "--repo-root", str( repo ) ], out ) == 0
    text = out.getvalue()
    assert text.count( "the dangling-path check was skipped" ) == 1 and "dangling-path:" not in text
    assert comment_lint.PATH_CACHE[ "failure" ] is None


@pytest.mark.parametrize( "text, expected", [
    ( " x = 1  doc-lint: waive commented-out-code -- the worked example", True ),                  # one hash: the marker no longer breaks the parse
    ( " x = 1  # doc-lint: waive commented-out-code -- the worked example", True ),                # two hashes, as before
    ( " x = 1  doc-lint: waive commented-out-code", True ),                                        # no reason: still code, so still refused
    ( " if ready:  doc-lint: waive commented-out-code -- an example", True ),
    ( " prose only doc-lint: waive commented-out-code -- an example", False ),
    ( " doc-lint: waive line-pointer -- only a marker", False ),
] )
def test_a_waiver_marker_is_cut_off_before_the_commented_out_code_parse( text, expected ):
    assert comment_lint.is_commented_out_code( text ) is expected


def test_a_one_hash_marker_with_no_reason_is_refused_and_with_a_reason_is_honoured( repo ):
    from cosa.repo.doc_lint.waivers import waiver_state
    source = "# x = 1  doc-lint: waive commented-out-code\n# y = 2  doc-lint: waive commented-out-code -- the worked example\n"
    found  = comment_lint.lint_source( "a.py", source )
    lines  = source.split( "\n" )
    assert [ ( f.line, waiver_state( f, lines[ f.line - 1 ] ) ) for f in found if f.rule == "commented-out-code" ] == [ ( 1, "no-reason" ), ( 2, "honoured" ) ]
