"""
The per-repo code-health settings reach the services that act on them.

Each test changes one setting and shows the service behave differently. Lupin's own keys are blank for the index,
so Lupin's spec must be the detected one whether or not the configuration is read.

Venue: :7999-eligible. Every file is written under the test's temporary folder.
"""
import json
import os
import subprocess
import sys
import pathlib
import types

import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.duplicate_check import candidates, pipeline
from cosa.repo.symindex import __main__ as symindex_main
from cosa.repo.symindex import build
from cosa.repo.symindex import paths
from cosa.repo.symindex import spec as sp
from cosa.repo.symindex.candidates.errors import CandidateError
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import reuse_merge_gate, reuse_outcome, reuse_search, reuse_tools
from lupin_mcp.reuse_needset import smoke
from tests.unit import second_repo_helpers as sr
from tests.unit.symindex_helpers import make_lupin_repo, make_repo
from tests.unit.test_duplicate_check_daily import NOW, commit, git, history, parts_of, repo   # noqa: F401  (repo is a fixture)


def real_config():
    """Ensures: returns the process's own manager, over the real INI."""
    return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def test_lupins_spec_built_with_its_configuration_equals_the_spec_built_without_it():
    root = cu.get_project_root()
    bare = sp.spec_for( root )
    assert bare.py_roots and bare.js_roots and not bare.dart_roots
    assert vars( sp.spec_for( root, real_config(), "lupin" ) ) == vars( bare )
    assert vars( sp.tests_spec( root, real_config(), "lupin" ) ) == vars( sp.tests_spec( root ) )


@pytest.fixture
def settings( monkeypatch ):
    """
    Put values a test sets over the real INI, for every manager built afterwards.

    Ensures:
        - returns a function taking a repo name and { kind: value } that registers those keys
    """
    over    = {}
    layered = sr.LayeredSettings( over, real_config() )
    monkeypatch.setattr( "cosa.config.configuration_manager.ConfigurationManager", lambda *a, **k: layered )
    def put( name, values ): over.update( { chs.repo_key( name, kind ): value for kind, value in values.items() } )
    return put


def records_of( gen ):
    """Ensures: returns the files the index generation holds records for."""
    return { r[ "file" ] for r in build.read_symbols( gen, all_symbols=True ) }


def web_free( settings, name="repo" ):
    """Ensures: sets the exclude key of a repo so its `web` folder is skipped."""
    settings( name, { chs.EXCLUDE_KIND: "web,tests,node_modules" } )


def test_the_repo_name_of_a_worktree_is_its_main_checkouts( tmp_path ):
    root = make_repo( tmp_path, "main-repo" )
    git( root, "init", "-q", "-b", "main" )
    commit( root, { "a.txt": "x" }, "base", 48 )
    subprocess.run( [ "git", "-C", str( root ), "worktree", "add", "-q", "--detach", str( tmp_path / "seat" ) ], check=True )
    assert sp.repo_keys( tmp_path / "seat" )[ 1 ] == "main-repo"


def test_a_passed_configuration_is_the_one_returned( tmp_path ):
    config = object()
    assert sp.repo_keys( tmp_path, config ) == ( config, tmp_path.name )


def test_build_and_ensure_apply_the_repos_exclude_key( tmp_path, settings ):
    root = make_repo( tmp_path )
    assert "web/app.ts" in records_of( build.ensure( root, tmp_path / "before" ) )
    web_free( settings )
    for gen in ( build.ensure( root, tmp_path / "ensured" ), build.build( root, tmp_path / "built" )[ "gen_dir" ] ):
        found = records_of( gen )
        assert "pkg/util.py" in found and "web/app.ts" not in found


def test_the_index_command_line_applies_the_repos_exclude_key( tmp_path, settings, capsys ):
    root = make_repo( tmp_path )
    web_free( settings )
    symindex_main.main( [ "build", "--root", str( root ), "--out", str( tmp_path / "out" ) ] )
    found = records_of( build.current_generation( tmp_path / "out" ) )
    assert "pkg/util.py" in found and "web/app.ts" not in found
    capsys.readouterr()
    assert symindex_main.main( [ "fresh", "--root", str( root ), "--out", str( tmp_path / "out" ) ] ) == 0, "the freshness check reads the same keys"


def test_the_outcome_check_calls_an_excluded_file_not_indexed( tmp_path, settings ):
    root = make_repo( tmp_path )
    assert reuse_outcome.is_indexed( "web/app.ts", root )
    web_free( settings )
    assert not reuse_outcome.is_indexed( "web/app.ts", root ) and reuse_outcome.is_indexed( "pkg/util.py", root )


def test_the_merge_gate_lists_no_definition_in_an_excluded_folder( tmp_path, settings ):
    root = make_repo( tmp_path )
    git( root, "init", "-q", "-b", "main" )
    commit( root, { ".gitignore": ".claude/\n" }, "base", 48 )
    base = subprocess.run( [ "git", "-C", str( root ), "rev-parse", "HEAD" ], capture_output=True, text=True, check=True ).stdout.strip()
    commit( root, { "pkg/added.py": "def added_here():\n    return 1\n", "web/more.ts": "export function addedThere() { return 1 }\n" }, "new", 2 )
    assert len( reuse_merge_gate.added_definition_ids( root, base ) ) == 2
    web_free( settings )
    ids = reuse_merge_gate.added_definition_ids( root, base )
    assert len( ids ) == 1 and ids[ 0 ].endswith( "added_here" )


def test_the_need_set_smoke_run_reads_the_repos_keys( tmp_path, settings, monkeypatch ):
    root, seen = make_lupin_repo( tmp_path ), []
    for rel in ( "src/app/widget.dart", "src/mathy/skipped.dart" ):
        ( root / rel ).parent.mkdir( parents=True, exist_ok=True ); ( root / rel ).write_text( "int f() => 1;\n", encoding="utf-8" )
    def find_duplicates( spec, files, js_files, dart_files, data_root ):
        """Ensures: records the spec and the Dart files the smoke run hands over, and finds nothing."""
        seen.append( ( spec, sorted( str( pathlib.Path( f ).relative_to( root ) ) for f in dart_files ) ) )
        return { "exact": [], "near": [] }
    monkeypatch.setattr( smoke.dups, "find_duplicates", find_duplicates )
    monkeypatch.setattr( smoke.pool, "measure", lambda root, records: {} )
    monkeypatch.setattr( smoke.pool, "eligible", lambda records, measures: ( [], [] ) )
    monkeypatch.setattr( smoke.pool, "twin_map", lambda found, prefix: {} )
    monkeypatch.setattr( smoke.strip, "bodies_for", lambda kept, root: {} )
    settings( "lupin", { chs.EXCLUDE_KIND: "mathy", chs.LANGUAGES_KIND: "py, dart", chs.SOURCE_DIRS_KIND: "src" } )
    smoke.index_parts( root, tmp_path / "idx" )
    spec, dart = seen[ 0 ]
    assert spec.skip_parts == frozenset( { "mathy" } ) and spec.dart_roots == ( root.resolve() / "src", )
    assert dart == [ "src/app/widget.dart" ], "the repo's languages and source dirs reach the Dart files, and its exclude drops mathy"


def test_the_search_freshness_check_reads_the_repos_keys( tmp_path, settings ):
    root, seen = make_repo( tmp_path ), []
    web_free( settings )
    reuse_search.run_search( types.SimpleNamespace( root=root, out_dir=tmp_path / "out" ), [], [], fresh=lambda spec, out: seen.append( spec ) or True )
    assert "web" in seen[ 0 ].skip_parts


def test_a_lookup_builds_the_configured_test_dirs( tmp_path, settings, monkeypatch ):
    root, seen = make_lupin_repo( tmp_path ), []
    ( root / "checks" ).mkdir()
    settings( "lupin", { chs.TEST_DIRS_KIND: "checks" } )
    def ensure( root, out_dir, spec=None ):
        """Ensures: records the tests spec, then stops the call as a stale index."""
        if spec is None: return out_dir
        seen.append( spec )
        raise RuntimeError( "stop here" )
    monkeypatch.setattr( reuse_tools.sx_build, "ensure", ensure )
    reuse_tools.prepare( reuse_tools.ReuseContext( root, tmp_path / "data" ), include_tests=True )
    assert seen[ 0 ].py_roots == ( root.resolve() / "checks", )


def spec_spy( built ):
    """Ensures: returns a spec_for stand-in that builds the real spec and keeps it."""
    real = sp.spec_for
    def spec_for( root, *keys ):
        """Ensures: returns the real answer for the same arguments, and records it."""
        built.append( real( root, *keys ) )
        return built[ -1 ]
    return spec_for


def test_the_merge_gate_builds_its_module_names_from_the_repos_keys( tmp_path, settings, monkeypatch ):
    root, built = make_repo( tmp_path ), []
    git( root, "init", "-q", "-b", "main" )
    commit( root, { ".gitignore": ".claude/\n" }, "base", 48 )
    base = subprocess.run( [ "git", "-C", str( root ), "rev-parse", "HEAD" ], capture_output=True, text=True, check=True ).stdout.strip()
    commit( root, { "pkg/added.py": "def added_here():\n    return 1\n" }, "new", 2 )
    web_free( settings )
    monkeypatch.setattr( reuse_merge_gate, "sp", types.SimpleNamespace( **{ **vars( sp ), "spec_for": spec_spy( built ) } ) )
    assert len( reuse_merge_gate.added_definition_ids( root, base ) ) == 1
    assert [ "web" in spec.skip_parts for spec in built ] == [ True ]


def test_a_lookup_builds_its_spec_from_the_repos_keys( tmp_path, settings, monkeypatch ):
    root, built = make_lupin_repo( tmp_path ), []
    settings( "lupin", { chs.EXCLUDE_KIND: "mathy" } )
    monkeypatch.setattr( reuse_tools, "spec_for", spec_spy( built ) )
    monkeypatch.setattr( reuse_tools.sx_build, "ensure", lambda *a, **k: ( _ for _ in () ).throw( RuntimeError( "stop here" ) ) )
    reuse_tools.prepare( reuse_tools.ReuseContext( root, tmp_path / "data" ) )
    assert [ spec.skip_parts for spec in built ] == [ frozenset( { "mathy" } ) ]


def test_the_wiki_folder_follows_the_repos_key( tmp_path, settings, monkeypatch ):
    root = make_repo( tmp_path )
    assert paths.wiki_root( root ) == root / "src" / "docs" / "wiki"
    settings( "repo", { chs.WIKI_DIR_KIND: "docs/wiki" } )
    assert paths.wiki_root( root ) == root / "docs" / "wiki"
    assert reuse_tools.ReuseContext( root, tmp_path / "data" ).wiki_dir == root / "docs" / "wiki"
    seen = []
    monkeypatch.setattr( symindex_main, "queue", lambda wiki, gen: seen.append( wiki ) or [] )
    symindex_main.main( [ "lint", "--root", str( root ), "--out", str( tmp_path / "out" ) ] )
    assert seen == [ root / "docs" / "wiki" ]


def test_a_process_with_no_loadable_configuration_refuses_instead_of_detecting( tmp_path, monkeypatch ):
    root = make_repo( tmp_path )
    def no_manager( *args, **kwargs ): raise ValueError( "[LUPIN_CONFIG_MGR_CLI_ARGS] is NOT set" )
    monkeypatch.setattr( "cosa.config.configuration_manager.ConfigurationManager", no_manager )
    with pytest.raises( CandidateError, match="no ConfigurationManager" ): build.ensure( root, tmp_path / "out" )
    assert not ( tmp_path / "out" ).exists()
    assert sp.spec_for( root ).py_roots, "a caller that asks for detection still gets it"


def test_a_process_started_in_another_folder_loads_lupins_configuration( tmp_path ):
    other = tmp_path / "lupin"
    other.mkdir()
    code = ( "import json; from cosa.repo.symindex import spec as sp; from cosa.repo import code_health_settings as chs; "
             "config, name = sp.repo_keys( '.' ); print( json.dumps( [ name, chs.duplicate_check_ceiling( config, name ), chs.filed_title_prefix( config, name ) ] ) )" )
    env  = { **os.environ, "PYTHONPATH": cu.get_project_root() + "/src", "LUPIN_ROOT": cu.get_project_root() }
    done = subprocess.run( [ sys.executable, "-c", code ], cwd=other, env=env, capture_output=True, text=True, check=True )
    assert json.loads( done.stdout ) == [ "lupin", chs.duplicate_check_ceiling( real_config(), "lupin" ), "[LUPIN]" ], "stdout holds only the answer"


def two_language_pool():
    """Ensures: returns a pool with a Python and a Dart neighbour, and partners."""
    defs = [ { "id": i, "file": f"{i}.x", "name": i, "sig": "total( items )", "text": "total of the marked items", "lang": lang, "origin": origin }
             for i, lang, origin in ( ( "a", "py", "new" ), ( "b", "dart", "server" ), ( "c", "py", "server" ) ) ]
    pool = candidates.build_pool( defs, { "a": [ 1.0, 0.0 ], "b": [ 1.0, 0.0 ], "c": [ 0.9, 0.1 ] } )
    return defs, pool, candidates.partner_map( [ { "ids": ( "a", "b" ) }, { "ids": ( "a", "c" ) } ] )


def test_a_pair_in_two_languages_is_a_candidate_unless_the_repo_asks_for_one_language():
    defs, pool, partners = two_language_pool()
    d, index = defs[ 0 ], candidates.word_index( pool )
    for lists in ( lambda same: candidates.embedding_list( d, pool, 5, same ), lambda same: candidates.word_list( d, pool, index, 5, same ),
                   lambda same: candidates.structural_list( d, pool, partners, 5, same ) ):
        assert sorted( lists( False ) ) == [ "b", "c" ]
        assert lists( True ) == [ "c" ]


@pytest.mark.parametrize( "wiring, offered", [ ( {}, [ "b", "c" ] ), ( { "same_language_only": False }, [ "b", "c" ] ), ( { "same_language_only": True }, [ "c" ] ) ] )
def test_the_pipeline_passes_the_repos_one_language_setting_to_the_candidates( monkeypatch, wiring, offered ):
    defs, pool, partners = two_language_pool()
    seen = {}
    async def judge_run( judged, cands, *rest ):
        seen.update( { i: sorted( c[ "id" ] for c in rows ) for i, rows in cands.items() } )
        return { "verdicts": [], "unjudged": [] }
    monkeypatch.setattr( pipeline.judge, "judge_run", judge_run )
    monkeypatch.setattr( pipeline.blind, "breaching_ids", lambda *a: [] )
    monkeypatch.setattr( pipeline.body_vectors, "ensure_vectors", lambda *a: { "vectors": { "a": [ 1.0, 0.0 ], "b": [ 1.0, 0.0 ], "c": [ 0.9, 0.1 ] } } )
    cfg  = { "body_chars": 100, "list_depth": 5, "max_candidates": 5, "min_candidates": 1, "fusion_head": 1 }
    base = { "scrub": [], "client": None, "cache_dir": None, "structural_pairs": lambda all_defs: [], "backend": None, "ledger": None, "parallel": 1 }
    pipeline.judge_all( [ defs[ 0 ] ], defs, cfg, { **base, **wiring }, 0 )
    assert seen == { "a": offered }


def test_the_ceiling_and_its_text_are_the_target_repos( settings ):
    settings( "scratch", { chs.CEILING_KIND: "77" } )
    settings( "lupin", { chs.CEILING_KIND: "800" } )
    config = sp.repo_keys( "." )[ 0 ]
    assert ( dd.resolve_ceiling( None, None, config, "scratch" ), dd.resolve_ceiling( None, None, config ) ) == ( 77, 800 )
    key  = "external repo scratch duplicate check ceiling"
    text = dd.reinstall_command( "/m", "/py", None, "/c", "b", config=config, repo="scratch" )
    assert key in text and text.endswith( "and is 77 now." )


def test_the_command_reads_the_ceiling_of_the_root_it_was_given( tmp_path, settings, monkeypatch ):
    settings( "scratch", { chs.CEILING_KIND: "77" } )
    root, seen = tmp_path / "scratch", []
    root.mkdir()
    class Stop( Exception ): pass
    def resolve( ceiling, cap, config=None, repo="lupin" ):
        seen.append( repo )
        raise Stop
    monkeypatch.setattr( dd, "resolve_ceiling", resolve )
    for argv in ( [ "--root", str( root ) ], [] ):
        with pytest.raises( Stop ): dd.main( argv )
    assert seen == [ "scratch", "lupin" ]


@pytest.mark.parametrize( "word, passed", [ ( "", False ), ( "true", True ) ] )
def test_the_daily_check_hands_the_one_language_setting_to_the_pipeline( repo, tmp_path, monkeypatch, word, passed ):
    history( repo )
    parts, seen = parts_of( tmp_path ), []
    parts[ "config" ].values[ chs.repo_key( "repo", chs.SAME_LANGUAGE_KIND ) ] = word
    def judge_all( judged, all_defs, cfg, wiring, slot, **kwargs ):
        seen.append( wiring[ "same_language_only" ] )
        return { "verdicts": [], "unjudged": [], "dropped": { "count": 0, "ids": [] } }
    monkeypatch.setattr( dd.pipeline, "judge_all", judge_all )
    dd.run( repo, NOW, "hand", 10, "/bin/claude", parts )
    assert seen == [ passed ]


def test_a_bad_one_language_word_fails_the_run_at_setup_naming_the_key( repo, tmp_path ):
    history( repo )
    parts = parts_of( tmp_path )
    parts[ "config" ].values[ chs.repo_key( "repo", chs.SAME_LANGUAGE_KIND ) ] = "yes"
    doc = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts )
    assert doc[ "status" ] == "failed" and doc[ "stage" ] == dd.STAGE_SETUP and "same language only" in doc[ "error" ]


# ── index exclude files: a path pattern, for test modules that sit beside the source (row 3fc1300d) ──

def beside( root ):
    """Ensures: writes a test module beside pkg/util.py and one in pkg/deep/; returns root."""
    ( root / "pkg" / "test_util.py" ).write_text( "def test_beside():\n    assert True\n", encoding="utf-8" )
    ( root / "pkg" / "deep" ).mkdir()
    ( root / "pkg" / "deep" / "test_deep.py" ).write_text( "def test_deeper():\n    assert True\n", encoding="utf-8" )
    return root


def test_the_index_skips_a_file_the_exclude_files_key_names_and_keeps_its_neighbours( tmp_path, settings ):
    root = beside( make_repo( tmp_path ) )
    assert { "pkg/test_util.py", "pkg/deep/test_deep.py" } <= records_of( build.build( root, tmp_path / "before" )[ "gen_dir" ] )
    settings( "repo", { chs.EXCLUDE_FILES_KIND: "pkg/test_*.py" } )
    found = records_of( build.build( root, tmp_path / "after" )[ "gen_dir" ] )
    assert "pkg/test_util.py" not in found and "pkg/util.py" in found
    assert "pkg/deep/test_deep.py" in found, "a single star stays inside one folder"


def test_iter_files_names_the_pattern_that_dropped_a_file( tmp_path, settings ):
    root = beside( make_repo( tmp_path ) )
    settings( "repo", { chs.EXCLUDE_FILES_KIND: "pkg/**/test_*.py" } )
    spec    = sp.spec_for( root, *sp.repo_keys( root ) )
    dropped = {}
    sp.iter_files( spec, spec.py_roots, { ".py" }, dropped )
    assert dropped == { "pkg/test_util.py": "pkg/**/test_*.py", "pkg/deep/test_deep.py": "pkg/**/test_*.py", "pkg/tests/test_skip.py": "tests" }


def test_the_outcome_check_calls_a_pattern_excluded_file_not_indexed( tmp_path, settings ):
    root = beside( make_repo( tmp_path ) )
    assert reuse_outcome.is_indexed( "pkg/test_util.py", root )
    settings( "repo", { chs.EXCLUDE_FILES_KIND: "pkg/test_*.py" } )
    assert not reuse_outcome.is_indexed( "pkg/test_util.py", root ) and reuse_outcome.is_indexed( "pkg/util.py", root )


def test_the_daily_check_drops_a_changed_file_the_pattern_excludes( repo, settings ):
    commit( repo, { "client/a.py": "def a():\n    return 1\n" }, "base", 48 )
    c1 = subprocess.run( [ "git", "-C", str( repo ), "rev-parse", "HEAD" ], capture_output=True, text=True, check=True ).stdout.strip()
    commit( repo, { "client/b.py": "def b():\n    return 2\n", "client/test_b.py": "def test_b():\n    assert True\n" }, "add", 4 )
    window = dd.window_of( repo, { "commit": c1 }, NOW )
    assert dd.changed_files( repo, window ) == [ "client/b.py", "client/test_b.py" ]
    settings( "repo", { chs.EXCLUDE_FILES_KIND: "client/test_*.py" } )
    assert dd.changed_files( repo, window ) == [ "client/b.py" ]


def test_the_shipped_mobile_setting_skips_its_tool_tests_and_no_tool_script():
    patterns = chs.index_exclude_files( real_config(), "lupin-mobile" )
    assert patterns == [ "tool/test_*.py" ]
    skip = sp.skip_rule
    assert skip( "tool/test_merge_gate.py", frozenset(), patterns ) == "tool/test_*.py"
    assert skip( "tool/merge_gate.py", frozenset(), patterns ) is None and skip( "lib/test_widget.py", frozenset(), patterns ) is None

