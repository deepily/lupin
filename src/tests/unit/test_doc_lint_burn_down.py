"""
Tests for the docstring burn-down checks and the one-file rewrite helper.

Every check runs against a real throwaway git repository, so the git calls, the docs-only diff
and the linter are the real ones. Only the model call is replaced, by a function that returns a
scripted reply.
"""

import io
import json
import os
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.repo.doc_lint import burn_down, burn_down_rewrite

SCOPE = "src/uhw_kernel/"

ORIGINAL = '''"""Module summary."""


def alpha( x ):
    """Return x. It is used by the launcher. It never raises."""
    # keep this comment
    return x


def beta( y ):
    """Return y."""
    return y
'''


def run_git( repo, *args ):
    """Run git in a repo with a fixed identity and return its output."""
    env = { **os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t" }
    return subprocess.run( [ "git", "-C", str( repo ), *args ], capture_output=True, text=True, check=True, env=env ).stdout


@pytest.fixture
def repo( tmp_path ):
    """A repo with one committed kernel file; returns ( path, base_sha )."""
    root = tmp_path / "kernel"
    ( root / SCOPE ).mkdir( parents=True )
    run_git( root, "init", "-q" )
    ( root / SCOPE / "a.py" ).write_text( ORIGINAL )
    ( root / "README.md" ).write_text( "hi\n" )
    run_git( root, "add", "-A" )
    run_git( root, "commit", "-q", "-m", "base" )

    return str( root ), run_git( root, "rev-parse", "HEAD" ).strip()


def edit( repo_path, text, name="a.py" ):
    """Overwrite a kernel file in the working tree."""
    with open( f"{repo_path}/{SCOPE}{name}", "w" ) as handle: handle.write( text )


def run( check, *args ):
    """Run one check with captured output and return ( exit code, output )."""
    out  = io.StringIO()
    code = check( list( args ), out )

    return code, out.getvalue()


# ---- helpers ------------------------------------------------------------------------------------

def test_comments_of_lists_comments_in_order():
    assert burn_down.comments_of( "# one\nx = 1  # two\n" ) == [ "# one", "# two" ]


def test_docstrings_by_name_keys_shared_names_apart():
    source = 'class A:\n    def f( self ):\n        """A."""\n\nclass B:\n    def f( self ):\n        """B."""\n\ndef g():\n    """G."""\n\ndef g():\n    """G2."""\n'
    found  = burn_down.docstrings_by_name( source )

    assert found == { "A.f": "A.", "B.f": "B.", "g": "G.", "g#2": "G2." }
    assert burn_down.docstrings_by_name( '"""Top."""\n' ) == { "<module>": "Top." }


def test_docstrings_by_name_keys_a_documented_class_with_its_suffix():
    found = burn_down.docstrings_by_name( 'class K:\n    """Kay."""\n\ndef K():\n    """Fn."""\n' )

    assert found == { "K (class)": "Kay.", "K": "Fn." }


def test_docstrings_by_name_skips_a_definition_without_one_and_walks_into_blocks():
    source = 'if True:\n    def f():\n        """In a block."""\ndef bare():\n    pass\n'

    assert burn_down.docstrings_by_name( source ) == { "f": "In a block." }


def test_missing_count_counts_nested_and_async_and_classes():
    source = 'def a():\n    def b():\n        pass\n\nasync def c():\n    """Has one."""\n\nclass D:\n    pass\n'

    assert burn_down.missing_count( source ) == 3
    assert burn_down.missing_count( '"""x."""\n' ) == 0


# ---- check 1: docstrings only -------------------------------------------------------------------

def test_docs_only_passes_a_docstring_change( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Return the value y."""' ) )

    code, output = run( burn_down.docs_only_check, path, base )

    assert code == 0 and "0 problems" in output


def test_docs_only_refuses_a_code_change( repo ):
    path, base = repo
    edit( path, ORIGINAL + "\nPLANTED = 1\n" )

    code, output = run( burn_down.docs_only_check, path, base )

    assert code == 1 and "docs_only_diff" in output


def test_docs_only_refuses_a_comment_change( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( "# keep this comment", "# changed comment" ) )

    code, output = run( burn_down.docs_only_check, path, base )

    assert code == 1 and "a comment changed in src/uhw_kernel/a.py" in output


def test_docs_only_refuses_an_untracked_file_and_a_file_outside_the_scope( repo ):
    path, base = repo
    ( open( f"{path}/{SCOPE}notes.md", "w" ) ).write( "x" )
    open( f"{path}/README.md", "w" ).write( "changed\n" )

    code, output = run( burn_down.docs_only_check, path, base )

    assert code == 1
    assert "not allowed in a burn-down: '?? src/uhw_kernel/notes.md'" in output
    assert "not allowed in a burn-down: README.md" in output


def test_docs_only_refuses_a_test_file_and_takes_a_scope_argument( repo ):
    path, base = repo
    os.makedirs( f"{path}/{SCOPE}tests" )
    open( f"{path}/{SCOPE}tests/test_a.py", "w" ).write( "x = 1\n" )

    code, output = run( burn_down.docs_only_check, path, base, SCOPE )

    assert code == 1 and "tests/test_a.py" in output


def test_docs_only_default_scope_is_the_kernel():
    assert burn_down.DEFAULT_SCOPE == "src/uhw_kernel/"


# ---- check 2: lint ------------------------------------------------------------------------------

def test_lint_all_reports_findings_and_clean_files( repo ):
    path, base = repo
    lupin      = cu.get_project_root()
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Return y. THIS IS VERY IMPORTANT."""' ) )

    code, output = run( burn_down.lint_check, path, lupin, "ALL", f"{SCOPE}a.py" )

    assert code != 0 and "caps" in output


def test_lint_changed_mode_reads_only_lines_since_the_base( repo ):
    path, base = repo
    lupin      = cu.get_project_root()
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Return the value y."""' ) )

    code, output = run( burn_down.lint_check, path, lupin, base, f"{SCOPE}a.py" )

    assert code == 0 and "0 findings" in output


# ---- check 3: nothing lost ----------------------------------------------------------------------

def test_missing_check_passes_when_nothing_is_lost( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Return the value y."""' ) )

    code, output = run( burn_down.missing_check, path, base )

    assert code == 0 and "missing 0 -> 0" in output and "0 problems" in output


def test_missing_check_refuses_a_lost_docstring( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( '    """Return y."""\n', "" ) )

    code, output = run( burn_down.missing_check, path, base )

    assert code == 1 and "REFUSED" in output and "missing 0 -> 1" in output


def test_missing_check_zero_requires_the_listed_file_at_zero( repo ):
    path, base = repo
    code, output = run( burn_down.missing_check, path, base, "--zero", f"{SCOPE}a.py" )
    assert code == 0 and "(must reach 0)" in output

    edit( path, ORIGINAL + "\ndef gamma():\n    pass\n" )
    code, output = run( burn_down.missing_check, path, base, "--zero", f"{SCOPE}a.py" )
    assert code == 1 and "missing 0 -> 1 (must reach 0)" in output


# ---- check 4: pairs and verdict -----------------------------------------------------------------

def test_build_pairs_pairs_a_changed_docstring_and_plants_two( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( "Return x. It is used by the launcher. It never raises.", "Return x. It never raises." ) )

    pairs, deleted = burn_down.build_pairs( path, base )

    ids = [ p[ "id" ] for p in pairs ]
    assert deleted == []
    assert ids == [ f"{SCOPE}a.py::alpha", f"PLANTED::{SCOPE}a.py::alpha", "PLANTED::citation" ]
    donor = pairs[ 1 ]
    assert donor[ "old" ] == "Return x. It is used by the launcher. It never raises."
    assert donor[ "new" ] == "Return x. It is used by the launcher."
    assert donor[ "old" ][ donor[ "seed_span" ][ 0 ]: ] == "It never raises."
    citation = pairs[ 2 ]
    assert burn_down.CITATION_CUT not in citation[ "new" ]
    assert citation[ "old" ][ citation[ "seed_span" ][ 0 ]:citation[ "seed_span" ][ 1 ] + 1 ] == burn_down.CITATION_CUT


def test_build_pairs_cuts_at_a_question_mark_and_an_exclamation_mark( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Is it y? Yes it is y! Return it."""' ) )
    run_git( path, "commit", "-q", "-am", "multi-sentence" )
    base = run_git( path, "rev-parse", "HEAD" ).strip()
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Is it y? Yes it is y!"""' ) )

    pairs, deleted = burn_down.build_pairs( path, base )

    donor = pairs[ 1 ]
    assert donor[ "new" ] == "Is it y? Yes it is y!"
    assert donor[ "old" ][ donor[ "seed_span" ][ 0 ]: ] == "Return it."


def test_build_pairs_plants_only_the_citation_pair_when_no_changed_docstring_has_two_sentences( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Return the value y."""' ) )

    pairs, deleted = burn_down.build_pairs( path, base )

    assert [ p[ "id" ] for p in pairs ] == [ f"{SCOPE}a.py::beta", "PLANTED::citation" ]


def test_build_pairs_ignores_an_unchanged_and_a_new_docstring( repo ):
    path, base = repo
    edit( path, ORIGINAL + '\ndef gamma():\n    """Brand new."""\n' )

    pairs, deleted = burn_down.build_pairs( path, base )

    assert [ p[ "id" ] for p in pairs ] == [ "PLANTED::citation" ]


def test_build_pairs_lists_a_deleted_docstring( repo ):
    path, base = repo
    edit( path, ORIGINAL.replace( '    """Return y."""\n', "" ) )

    pairs, deleted = burn_down.build_pairs( path, base )

    assert deleted == [ f"{SCOPE}a.py::beta" ]


def test_pairs_check_writes_the_file_and_counts( repo, tmp_path ):
    path, base = repo
    out_path   = str( tmp_path / "pairs.json" )
    edit( path, ORIGINAL.replace( '"""Return y."""', '"""Return the value y."""' ) )

    code, output = run( burn_down.pairs_check, path, base, out_path )

    assert code == 0 and "1 real pairs, 1 planted pairs" in output
    assert len( json.load( open( out_path ) ) ) == 2


def test_pairs_check_refuses_and_writes_nothing_on_a_deleted_docstring( repo, tmp_path ):
    path, base = repo
    out_path   = str( tmp_path / "pairs.json" )
    edit( path, ORIGINAL.replace( '    """Return y."""\n', "" ) )

    code, output = run( burn_down.pairs_check, path, base, out_path )

    assert code == 1 and "REFUSED docstring deleted: src/uhw_kernel/a.py::beta" in output
    assert not os.path.exists( out_path )


def verdict_list( **over ):
    """One extractor list that passes with two planted pairs."""
    return { "slot": "a", "positives": 2, "misses": 0, "review_pairs": 0, "parse_failed_pairs": 0, **over }


@pytest.mark.parametrize( "lists, code, word", [
    ( [ verdict_list() ], 0, "passed" ),
    ( [ verdict_list(), verdict_list( slot="b" ) ], 0, "passed" ),
    ( [ verdict_list( misses=1 ) ], 1, "REFUSED" ),
    ( [ verdict_list( review_pairs=1 ) ], 1, "REFUSED" ),
    ( [ verdict_list( parse_failed_pairs=1 ) ], 1, "REFUSED" ),
    ( [ verdict_list( positives=1 ) ], 1, "REFUSED" ),
    ( [ verdict_list(), verdict_list( slot="b", misses=1 ) ], 1, "REFUSED" ),
    ( [], 1, "REFUSED" ),
] )
def test_verdict_check_passes_only_a_clean_report( tmp_path, lists, code, word ):
    report = tmp_path / "report.json"
    report.write_text( json.dumps( { "lists": lists } ) )

    got, output = run( burn_down.verdict_check, str( report ), "2" )

    assert got == code and f"check 4: {word}" in output


# ---- the command line ---------------------------------------------------------------------------

def test_main_runs_a_named_check( tmp_path ):
    report = tmp_path / "report.json"
    report.write_text( json.dumps( { "lists": [ verdict_list() ] } ) )
    out = io.StringIO()

    assert burn_down.main( [ "verdict", str( report ), "2" ], out ) == 0
    assert "check 4: passed" in out.getvalue()


@pytest.mark.parametrize( "argv", [ [], [ "nope" ] ] )
def test_main_refuses_a_missing_or_unknown_check( argv ):
    out = io.StringIO()

    assert burn_down.main( argv, out ) == 2
    assert "usage: burn_down.py {lint|docs-only|missing|pairs|verdict}" in out.getvalue()


def test_main_defaults_to_the_process_arguments_and_output( monkeypatch, capsys ):
    monkeypatch.setattr( "sys.argv", [ "burn_down.py" ] )

    assert burn_down.main() == 2
    assert "usage:" in capsys.readouterr().out


def test_check_functions_default_their_output_to_stdout( repo, capsys ):
    path, base = repo

    assert burn_down.docs_only_check( [ path, base ] ) == 0
    assert burn_down.missing_check( [ path, base ] ) == 0
    assert burn_down.verdict_check.__defaults__ == ( None, )
    assert "check 1" in capsys.readouterr().out


def test_pairs_and_lint_and_verdict_default_their_output_to_stdout( repo, tmp_path, capsys ):
    path, base = repo
    report = tmp_path / "r.json"
    report.write_text( json.dumps( { "lists": [ verdict_list() ] } ) )

    assert burn_down.pairs_check( [ path, base, str( tmp_path / "p.json" ) ] ) == 0
    assert burn_down.verdict_check( [ str( report ), "2" ] ) == 0
    assert burn_down.lint_check( [ path, cu.get_project_root(), "ALL", f"{SCOPE}a.py" ] ) in ( 0, 1 )
    assert "check 4: passed" in capsys.readouterr().out


# ---- rewrite_one --------------------------------------------------------------------------------

@pytest.fixture
def empty_folder( tmp_path, monkeypatch ):
    """An empty folder outside any repository, made the working folder."""
    folder = tmp_path / "agy-empty"
    folder.mkdir()
    monkeypatch.chdir( folder )

    return folder


@pytest.fixture
def inputs( tmp_path ):
    """The file, findings and rules a rewrite reads; returns their paths and the output path."""
    source = tmp_path / "a.py"
    source.write_text( ORIGINAL )
    findings = tmp_path / "findings.txt"
    findings.write_text( "a.py:5 summary-length\n" )
    rules = tmp_path / "rules.txt"
    rules.write_text( "RULES\n" )

    return str( source ), str( findings ), str( tmp_path / "out.py" ), str( rules )


def scripted( reply, seen=None ):
    """A stand-in for complete_sync that returns a scripted reply and records its arguments."""
    def complete( model, system, prompt, **options ):
        if seen is not None: seen.update( model=model, system=system, prompt=prompt, options=options )
        return reply
    return complete


def configurer( seen ):
    """A stand-in for configure_agy that records the binary it was given."""
    def configure( agy_bin ): seen.append( agy_bin )
    return configure


def test_folder_refusal_accepts_an_empty_folder_outside_a_repo( empty_folder ):
    assert burn_down_rewrite.folder_refusal() is None


def test_folder_refusal_refuses_a_non_empty_folder( empty_folder ):
    ( empty_folder / "f.txt" ).write_text( "x" )

    assert "REFUSED, run from an empty throwaway folder outside any repository" in burn_down_rewrite.folder_refusal()


def test_folder_refusal_refuses_an_empty_folder_inside_a_repo( tmp_path ):
    run_git( tmp_path, "init", "-q" )
    inner = tmp_path / "inner"
    inner.mkdir()

    assert "REFUSED" in burn_down_rewrite.folder_refusal( str( inner ) )


def test_reply_code_takes_the_fenced_block_or_the_whole_reply():
    assert burn_down_rewrite.reply_code( "intro\n```python\nx = 1\n```\nbye" ) == "x = 1\n"
    assert burn_down_rewrite.reply_code( "```\ny = 2\n```" ) == "y = 2\n"
    assert burn_down_rewrite.reply_code( "z = 3\n" ) == "z = 3\n"


def test_refusal_for_accepts_a_docstring_only_change():
    assert burn_down_rewrite.refusal_for( ORIGINAL, ORIGINAL.replace( "Return y.", "Return the value y." ) ) is None


def test_refusal_for_names_a_code_change_and_a_comment_change():
    assert burn_down_rewrite.refusal_for( ORIGINAL, ORIGINAL + "Z = 1\n" ).startswith( "REFUSED, the reply changes code: " )
    assert burn_down_rewrite.refusal_for( ORIGINAL, ORIGINAL.replace( "keep this", "lose this" ) ) == "REFUSED, the reply changes a comment"


def test_rewrite_one_writes_the_reply_beside_the_original( empty_folder, inputs, monkeypatch ):
    source, findings, out_path, rules = inputs
    reply = "```python\n" + ORIGINAL.replace( "Return y.", "Return the value y." ) + "```"
    seen, bins = {}, []
    monkeypatch.setenv( "AGY_BIN", "/x/agy" )
    out = io.StringIO()

    code = burn_down_rewrite.rewrite_one( [ "gemini-4-neon-medium", source, findings, out_path, rules ], out, scripted( reply, seen ), configurer( bins ) )

    assert code == 0
    assert bins == [ "/x/agy" ]
    assert seen[ "model" ] == "gemini-4-neon-medium" and seen[ "system" ] == "RULES\n"
    assert seen[ "prompt" ].startswith( "FINDINGS FOR THIS FILE:\na.py:5 summary-length\n\n\nFILE " )
    assert seen[ "options" ] == { "timeout_seconds": burn_down_rewrite.TIMEOUT_SECONDS }
    assert "Return the value y." in open( out_path ).read()
    assert open( source ).read() == ORIGINAL
    assert f"wrote {out_path}; usage " in out.getvalue()


def test_rewrite_one_refuses_a_reply_that_changes_code_and_writes_nothing( empty_folder, inputs, monkeypatch ):
    source, findings, out_path, rules = inputs
    monkeypatch.delenv( "AGY_BIN", raising=False )
    bins = []
    out  = io.StringIO()

    code = burn_down_rewrite.rewrite_one( [ "m", source, findings, out_path, rules ], out, scripted( ORIGINAL + "Z = 1\n" ), configurer( bins ) )

    assert code == 1 and "REFUSED, the reply changes code" in out.getvalue()
    assert bins == [ os.path.expanduser( burn_down_rewrite.DEFAULT_AGY_BIN ) ]
    assert not os.path.exists( out_path )


def test_rewrite_one_refuses_an_unsafe_folder_before_any_call( tmp_path, inputs, monkeypatch ):
    monkeypatch.chdir( tmp_path )
    source, findings, out_path, rules = inputs
    calls = []
    out   = io.StringIO()

    code = burn_down_rewrite.rewrite_one( [ "m", source, findings, out_path, rules ], out, lambda *a, **k: calls.append( a ), configurer( calls ) )

    assert code == 1 and "REFUSED, run from an empty throwaway folder" in out.getvalue()
    assert calls == []


def test_rewrite_one_defaults_to_the_doc_lint_transport( empty_folder, inputs, monkeypatch, capsys ):
    source, findings, out_path, rules = inputs
    bins = []
    monkeypatch.setattr( burn_down_rewrite.model_transport, "configure_agy", configurer( bins ) )
    monkeypatch.setattr( burn_down_rewrite.model_transport, "complete_sync", scripted( ORIGINAL ) )

    assert burn_down_rewrite.rewrite_one( [ "m", source, findings, out_path, rules ] ) == 0
    assert "wrote" in capsys.readouterr().out
    assert len( bins ) == 1


def test_the_rules_file_ships_and_names_the_ruled_citation_form():
    path = os.path.join( os.path.dirname( burn_down_rewrite.__file__ ), "burn_down_rules.txt" )
    text = open( path ).read()

    assert "name it in words and give its file path" in text
    assert "Never keep the bare ID." in text
