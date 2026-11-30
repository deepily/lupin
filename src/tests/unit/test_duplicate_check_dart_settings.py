"""
The duplicate check reads a repo's judged languages, source dirs and exclude keys.

Each test sets one key and shows the check read different files. A repo with blank keys behaves
as before, which the Lupin pins hold.

Venue: :7999-eligible. Every file is written under the test's temporary folder.
"""
import json

import pytest

from cosa.repo import code_health_settings as chs
from cosa.repo.duplicate_check import errors as err
from cosa.repo.duplicate_check import extract
from cosa.repo.duplicate_check.proof import label_prep
from cosa.repo.symindex import spec as sp
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import reuse_merge_gate, reuse_outcome
from tests.unit.symindex_helpers import make_repo
from tests.unit.test_code_health_settings_connected import settings                    # noqa: F401 - fixture
from tests.unit.test_dart_extractor import dart                                       # noqa: F401 - fixture
from tests.unit.test_duplicate_check_daily import NOW, commit, git, parts_of, repo         # noqa: F401 - fixture
from tests.unit.test_duplicate_check_score_run import function

PY   = "def totalled( items ):\n    total = 0\n    for item in items:\n        total += item * 3\n    return total\n"
JS   = "export function summed( items ) { let total = 0; for ( const i of items ) { total += i * 3; } return total; }\n"
DART = "int doubled( List<int> items ) {\n  var total = 0;\n  for ( final i in items ) { total += i * 2; }\n  return total;\n}\n"
FILES = { "lib/a.dart": DART, "lib/b.py": PY, "web/c.js": JS, "extra/d.py": PY.replace( "totalled", "other" ), "lib/skip/e.py": PY.replace( "totalled", "hidden" ) }


def window_of( root ):
    """Ensures: commits a base and the fixture files; returns the base sha and the window."""
    if not ( root / ".git" ).exists(): git( root, "init", "-q", "-b", "main" )
    commit( root, { ".gitignore": ".claude/\n" }, "base", 48 )
    base = git( root, "rev-parse", "HEAD" ).strip()
    end  = commit( root, FILES, "new", 2 )
    return base, { "start": base, "end": end, "commits": [ end ] }


def test_blank_keys_judge_python_and_script_and_leave_dart_out( repo ):
    _, window = window_of( repo )
    assert dd.changed_files( repo, window ) == [ "extra/d.py", "lib/b.py", "lib/skip/e.py", "web/c.js" ]


def test_the_judged_languages_key_chooses_the_changed_files( repo, settings ):
    _, window = window_of( repo )
    settings( "repo", { chs.CHECK_LANGUAGES_KIND: "py,dart" } )
    assert dd.changed_files( repo, window ) == [ "extra/d.py", "lib/a.dart", "lib/b.py", "lib/skip/e.py" ]


def test_a_file_outside_the_source_dirs_or_under_an_excluded_name_is_left_out( repo, settings ):
    _, window = window_of( repo )
    settings( "repo", { chs.SOURCE_DIRS_KIND: "lib", chs.LANGUAGES_KIND: "py,dart", chs.CHECK_LANGUAGES_KIND: "py,dart" } )
    assert dd.changed_files( repo, window ) == [ "lib/a.dart", "lib/b.py", "lib/skip/e.py" ]
    settings( "repo", { chs.EXCLUDE_KIND: "skip" } )
    assert dd.changed_files( repo, window ) == [ "lib/a.dart", "lib/b.py" ]


def test_the_exclude_key_alone_also_filters( repo, settings ):
    _, window = window_of( repo )
    settings( "repo", { chs.EXCLUDE_KIND: "skip" } )
    assert dd.changed_files( repo, window ) == [ "extra/d.py", "lib/b.py", "web/c.js" ]


def test_a_passed_configuration_decides_what_the_index_holds( tmp_path ):
    root = make_repo( tmp_path )
    config = { chs.repo_key( "named", chs.EXCLUDE_KIND ): "web" }
    class Settings:
        def get( self, key, default="", **kwargs ): return config.get( key, default )
    assert reuse_outcome.is_indexed( "web/app.ts", root )
    assert not reuse_outcome.is_indexed( "web/app.ts", root, Settings(), "named" )


def test_new_definitions_hold_the_dart_functions_of_a_repo_that_judges_dart( repo, settings, dart ):
    _, window = window_of( repo )
    settings( "repo", { chs.CHECK_LANGUAGES_KIND: "dart" } )
    assert [ ( d[ "file" ], d[ "name" ], d[ "lang" ] ) for d in dd.new_definitions( repo, repo, window )[ "defs" ] ] == [ ( "lib/a.dart", "doubled", "dart" ) ]


def test_a_changed_dart_file_that_does_not_parse_makes_the_read_refused_and_names_it( repo, settings, dart ):
    _, window = window_of( repo )
    settings( "repo", { chs.CHECK_LANGUAGES_KIND: "dart", chs.LANGUAGES_KIND: "dart", chs.SOURCE_DIRS_KIND: "lib" } )
    ( repo / "lib" / "a.dart" ).write_text( "int broken( {\n", encoding="utf-8" )
    for read in ( lambda: dd.new_definitions( repo, repo, window ), lambda: label_prep.tree_definitions( repo ) ):
        with pytest.raises( err.DuplicateCheckError, match="lib/a.dart did not parse" ): read()


def test_the_pool_and_the_baseline_hold_the_dart_of_a_repo_that_judges_it( repo, settings, dart ):
    window_of( repo )
    settings( "repo", { chs.CHECK_LANGUAGES_KIND: "py,dart", chs.LANGUAGES_KIND: "py,dart", chs.SOURCE_DIRS_KIND: "lib", chs.EXCLUDE_KIND: "skip" } )
    pool = label_prep.tree_definitions( repo )
    assert [ d[ "file" ] for d in pool[ "server_defs" ] ] == [ "lib/b.py" ]
    assert [ d[ "file" ] for d in pool[ "client_defs" ] ] == [ "lib/a.dart" ]
    got = dd.baseline_definitions( repo, dd.baseline_window( repo ) )
    assert [ d[ "name" ] for d in got[ "defs" ] ] == [ "doubled", "totalled" ]


def test_a_tree_without_the_judged_key_pools_its_script_files_and_no_dart( repo ):
    window_of( repo )
    pool = label_prep.tree_definitions( repo )
    assert sorted( d[ "file" ] for d in pool[ "client_defs" ] ) == [ "web/c.js" ]
    assert "lib/a.dart" not in { d[ "file" ] for d in pool[ "server_defs" ] }


def test_the_merge_gate_lists_a_new_dart_definition( repo, settings, dart ):
    base, _ = window_of( repo )
    settings( "repo", { chs.CHECK_LANGUAGES_KIND: "dart", chs.LANGUAGES_KIND: "dart", chs.SOURCE_DIRS_KIND: "lib" } )
    assert [ i.rsplit( ".", 1 )[ -1 ] for i in reuse_merge_gate.added_definition_ids( repo, base ) ] == [ "doubled" ]


def test_a_source_dir_missing_at_the_windows_start_commit_counts_as_empty( repo, settings ):
    git( repo, "init", "-q", "-b", "main" )
    commit( repo, { ".gitignore": ".claude/\n", "pkg/a.py": PY }, "base", 48 )
    start = git( repo, "rev-parse", "HEAD" ).strip()
    end   = commit( repo, { "later/b.py": PY.replace( "totalled", "added_later" ), "pkg/a.py": PY + "\n\ndef second():\n    return 2\n" }, "a new folder", 2 )
    settings( "repo", { chs.SOURCE_DIRS_KIND: "pkg,later" } )
    window = { "start": start, "end": end, "commits": [ end ] }
    names  = sorted( d[ "name" ] for d in dd.new_definitions( repo, repo, window )[ "defs" ] )
    assert names == [ "added_later", "second" ], "the old function is held at the start, so only the new two are judged"
    with pytest.raises( chs.CodeHealthSettingError ): sp.spec_for( repo.parent / "gone", *sp.repo_keys( repo ) )


def test_every_source_dir_missing_leaves_no_roots_where_detection_would_have_filled_them( tmp_path, settings ):
    root = make_repo( tmp_path )
    settings( "repo", { chs.SOURCE_DIRS_KIND: "nowhere" } )
    spec = sp.spec_for( root, *sp.repo_keys( root ), missing_ok=True )
    assert ( spec.py_roots, spec.js_roots, spec.dart_roots ) == ( (), (), () )
    with pytest.raises( chs.CodeHealthSettingError, match="not a directory" ): sp.spec_for( root, *sp.repo_keys( root ) )


def test_extraction_reads_the_repos_index_keys( tmp_path, settings ):
    root = make_repo( tmp_path )
    ( root / "pkg" / "a.py" ).write_text( PY, encoding="utf-8" )
    assert extract.extract_python( root, root / "pkg" / "a.py", "new" )
    settings( "repo", { chs.EXCLUDE_KIND: "a/b" } )
    with pytest.raises( chs.CodeHealthSettingError, match="is a path" ): extract.extract_python( root, root / "pkg" / "a.py", "new" )


MARKED = "List<int> {name}( List<int> items ) {{\n  final tags = <String>[ \"MARKA\" ];\n  final out = <int>[];\n  for ( final item in items ) {{ out.add( item * {n} + tags.length ); }}\n  return out;\n}}\n"


def test_a_new_dart_function_that_repeats_an_old_untouched_one_is_filed( repo, tmp_path, dart ):
    git( repo, "init", "-q", "-b", "main" )
    commit( repo, { ".gitignore": ".claude/\n", "lib/old.dart": MARKED.format( name="oldTimes", n=3 ) }, "old", 48 )
    commit( repo, { "lib/new.dart": MARKED.format( name="newTimes", n=5 ) }, "new", 2 )
    parts = parts_of( tmp_path )
    parts[ "config" ].values[ chs.repo_key( "repo", chs.CHECK_LANGUAGES_KIND ) ] = "dart"
    parts[ "config" ].values[ chs.repo_key( "repo", chs.LANGUAGES_KIND ) ] = "dart"
    parts[ "config" ].values[ chs.repo_key( "repo", chs.SOURCE_DIRS_KIND ) ] = "lib"
    doc = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts )
    assert doc[ "status" ] == "ok" and doc[ "judged" ] == 1, doc
    assert [ len( group ) for group in doc[ "clusters" ] ] == [ 2 ] and len( doc[ "findings" ] ) == 1


@pytest.mark.parametrize( "held_in_this_repo, groups", [ ( False, [] ), ( True, [ 2 ] ) ] )
def test_a_pair_never_crosses_repos( repo, tmp_path, held_in_this_repo, groups ):
    other = tmp_path / "other"
    other.mkdir()
    git( other, "init", "-q", "-b", "main" )
    commit( other, { "pkg/twin.py": function( "twin", [ "MARKA" ], 3 ) }, "the twin in another repo", 48 )
    git( repo, "init", "-q", "-b", "main" )
    old = { "pkg/old.py": function( "old", [ "MARKA" ], 4 ) } if held_in_this_repo else { "pkg/old.py": function( "old", [ "MARKB" ], 4 ) }
    commit( repo, old, "old", 48 )
    commit( repo, { "pkg/new.py": function( "new", [ "MARKA" ], 5 ) }, "new", 2 )
    parts = parts_of( tmp_path )
    parts[ "config" ].values[ "external repos" ]             = "repo, other"
    parts[ "config" ].values[ "external repo other path" ]   = str( other )
    doc = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts )
    assert doc[ "status" ] == "ok" and doc[ "judged" ] == 1, doc
    assert [ len( group ) for group in doc[ "clusters" ] ] == groups
    assert "twin" not in json.dumps( doc[ "findings" ] ) and "other/" not in json.dumps( doc[ "findings" ] )


def test_the_pool_reads_only_judged_languages_though_the_index_holds_more( repo, settings ):
    window_of( repo )
    settings( "repo", { chs.LANGUAGES_KIND: "py,ts,dart", chs.SOURCE_DIRS_KIND: "lib,web", chs.CHECK_LANGUAGES_KIND: "py" } )
    held = { f.relative_to( repo ).as_posix() for f in sp.all_files( sp.spec_for( repo, *sp.repo_keys( repo ) ) ) }
    assert held == { "lib/a.dart", "lib/b.py", "lib/skip/e.py", "web/c.js" }, "the index holds all three languages"
    pool = label_prep.tree_definitions( repo )
    assert [ d[ "file" ] for d in pool[ "server_defs" ] ] == [ "lib/b.py", "lib/skip/e.py" ] and pool[ "client_defs" ] == []


# R8: the mobile app's judged folders, and the exclude list the plan's Files (R8) row gives
APP_DIRS    = "lib,tool,src/scripts"
APP_EXCLUDE = "test,integration_test,generated,build,android,ios,linux,macos,windows,web,.dart_tool,tests,.venv,node_modules"
R8_KEPT     = ( "lib/a.dart", "tool/b.dart", "src/scripts/c.py" )
R8_LEFT_OUT = tuple( f"lib/{folder}/x.dart" for folder in APP_EXCLUDE.split( "," ) ) + (
    "lib/m.g.dart", "lib/m.freezed.dart", "lib/m.mocks.dart", "src/tests/t.py", "bin/out.dart" )


@pytest.mark.parametrize( "path, kept", [ *( ( p, True ) for p in R8_KEPT ), *( ( p, False ) for p in R8_LEFT_OUT ) ] )
def test_each_r8_folder_and_suffix_is_indexed_or_left_out( repo, settings, path, kept ):
    for each in ( *R8_KEPT, path ):                      # every source dir must exist
        ( repo / each ).parent.mkdir( parents=True, exist_ok=True )
        ( repo / each ).write_text( "int f() => 1;\n", encoding="utf-8" )
    settings( "repo", { chs.LANGUAGES_KIND: "py,dart", chs.SOURCE_DIRS_KIND: APP_DIRS, chs.EXCLUDE_KIND: APP_EXCLUDE } )
    config, name = sp.repo_keys( repo )
    held         = { f.relative_to( repo ).as_posix() for f in sp.all_files( sp.spec_for( repo, config, name ) ) }
    assert ( path in held ) is kept and reuse_outcome.is_indexed( path, repo, config, name ) is kept
