"""
Dart in the duplicate check, from the judged definitions to the proof wiring.

Real parses run through the pinned Dart analyzer, and a missing SDK fails the test.
"""
import pathlib
import shutil
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.repo.duplicate_check import blind, config as cfg_mod, errors as err, extract, frozen, structural
from cosa.repo.duplicate_check.proof import label_prep as lp
from cosa.repo.duplicate_check.proof import plant, proof_cli
from cosa.repo.symindex import dart_extractor as de
from cosa.repo.symindex import dups
from cosa.repo.symindex import spec as sp
from cosa.repo.symindex.errors import DependencyMissing
from tests.unit.test_dart_extractor import dart                                       # noqa: F401 - fixture

JUDGED = '''int topBlock(int a) {
  final b = a + 1;
  return clamp(b);
}
int topArrow(int a) => clamp(a + 1);

class Box {
  Box(this.value) : assert(value > 0);
  Box.named(int v) {
    value = scale(v);
  }
  factory Box.ofBlock(int v) {
    return Box(v);
  }
  factory Box.ofArrow(int v) => Box(v);
  int value = 0;
  int methodBlock(int n) {
    return value + n;
  }
  int methodArrow(int n) => value + n;
  int get sizeBlock {
    return value;
  }
  int get sizeArrow => value;
  set sizeSetBlock(int v) {
    value = v;
  }
  set sizeSetArrow(int v) => value = v;
  Box operator +(Box other) {
    return Box(value + other.value);
  }
  Box operator -(Box other) => Box(value - other.value);
  static int helper() {
    return 1;
  }
  @override
  String toString() => 'box';
}
'''

BLOCK  = "BlockFunctionBody Block "
ARROW  = "ExpressionFunctionBody "
# name, kind, first line, end line, calls, declared, body kinds, text
EXPECTED = [
    ( "topBlock", "function", 1, 4, [ "clamp" ], [ "a", "b" ],
      BLOCK + "VariableDeclarationStatement VariableDeclarationList VariableDeclaration BinaryExpression SimpleIdentifier Literal ReturnStatement MethodInvocation SimpleIdentifier ArgumentList SimpleIdentifier",
      "int topBlock(int a) {\n  final b = a + 1;\n  return clamp(b);\n}" ),
    ( "topArrow", "function", 5, 5, [ "clamp" ], [ "a" ], ARROW + "MethodInvocation SimpleIdentifier ArgumentList BinaryExpression SimpleIdentifier Literal",
      "int topArrow(int a) => clamp(a + 1);" ),
    ( "Box.Box.named", "constructor", 9, 11, [ "scale" ], [ "v" ], BLOCK + "ExpressionStatement AssignmentExpression SimpleIdentifier MethodInvocation SimpleIdentifier ArgumentList SimpleIdentifier",
      "Box.named(int v) {\n  value = scale(v);\n}" ),
    ( "Box.Box.ofBlock", "constructor", 12, 14, [ "Box" ], [ "v" ], BLOCK + "ReturnStatement MethodInvocation SimpleIdentifier ArgumentList SimpleIdentifier",
      "factory Box.ofBlock(int v) {\n  return Box(v);\n}" ),
    ( "Box.Box.ofArrow", "constructor", 15, 15, [ "Box" ], [ "v" ], ARROW + "MethodInvocation SimpleIdentifier ArgumentList SimpleIdentifier", "factory Box.ofArrow(int v) => Box(v);" ),
    ( "Box.methodBlock", "method", 17, 19, [], [ "n" ], BLOCK + "ReturnStatement BinaryExpression SimpleIdentifier SimpleIdentifier", "int methodBlock(int n) {\n  return value + n;\n}" ),
    ( "Box.methodArrow", "method", 20, 20, [], [ "n" ], ARROW + "BinaryExpression SimpleIdentifier SimpleIdentifier", "int methodArrow(int n) => value + n;" ),
    ( "Box.get sizeBlock", "method", 21, 23, [], [], BLOCK + "ReturnStatement SimpleIdentifier", "int get sizeBlock {\n  return value;\n}" ),
    ( "Box.get sizeArrow", "method", 24, 24, [], [], ARROW + "SimpleIdentifier", "int get sizeArrow => value;" ),
    ( "Box.set sizeSetBlock", "method", 25, 27, [], [ "v" ], BLOCK + "ExpressionStatement AssignmentExpression SimpleIdentifier SimpleIdentifier", "set sizeSetBlock(int v) {\n  value = v;\n}" ),
    ( "Box.set sizeSetArrow", "method", 28, 28, [], [ "v" ], ARROW + "AssignmentExpression SimpleIdentifier SimpleIdentifier", "set sizeSetArrow(int v) => value = v;" ),
    ( "Box.+", "method", 29, 31, [ "Box" ], [ "other" ],
      BLOCK + "ReturnStatement MethodInvocation SimpleIdentifier ArgumentList BinaryExpression SimpleIdentifier PrefixedIdentifier SimpleIdentifier SimpleIdentifier",
      "Box operator +(Box other) {\n  return Box(value + other.value);\n}" ),
    ( "Box.-", "method", 32, 32, [ "Box" ], [ "other" ],
      ARROW + "MethodInvocation SimpleIdentifier ArgumentList BinaryExpression SimpleIdentifier PrefixedIdentifier SimpleIdentifier SimpleIdentifier",
      "Box operator -(Box other) => Box(value - other.value);" ),
    ( "Box.helper", "method", 33, 35, [], [], BLOCK + "ReturnStatement Literal", "static int helper() {\n  return 1;\n}" ),
    ( "Box.toString", "method", 37, 37, [], [], ARROW + "Literal", "String toString() => 'box';" ),
]

LEFT_OUT = {
    "a bodiless member"                : "class C { void m(); }",
    "an abstract member"               : "abstract class C { int get g; }",
    "an external function"             : "external int f();",
    "a field formal constructor"       : "class C { int v; C(this.v); }",
    "an initializer only constructor"  : "class C { final int v; C(int x) : v = x; }",
    "a const constructor with no body" : "class C { const C(); }",
    "a redirecting constructor"        : "class C { C.a(); C.b() : this.a(); }",
    "a redirecting factory"            : "class C { factory C.f() = D; }",
    "a closure"                        : "final f = () => 1;",
    "a typedef"                        : "typedef Cb = void Function(int);",
    "a variable"                       : "int total = 0;",
    "a constant"                       : "const int limit = 3;",
}

CONTAINERS = {
    "class"          : ( "class C { int f() => 1; }", "C.f" ),
    "mixin"          : ( "mixin M { int f() => 1; }", "M.f" ),
    "enum"           : ( "enum E { a; int f() => 1; }", "E.f" ),
    "extension"      : ( "extension X on int { int f() => 1; }", "X.f" ),
    "extension type" : ( "extension type T(int v) { int f() => 1; }", "T.f" ),
}


@pytest.fixture
def tree( tmp_path, dart, monkeypatch ):
    monkeypatch.setenv( "LUPIN_DART", dart )
    root = tmp_path / "app"
    ( root / "lib" ).mkdir( parents=True )
    def write( name, text ):
        path = root / name
        path.parent.mkdir( parents=True, exist_ok=True )
        path.write_text( text, encoding="utf-8" )
        return path
    write.root, write.data = root, tmp_path / "data"
    return write


def _bodies( tree, text, name="lib/a.dart" ):
    return de.extract_dart( tree.root, [ tree( name, text ) ], tree.data, bodies=True )


def test_every_judged_kind_comes_back_with_its_lines_text_calls_declared_names_and_body_kinds( tree ):
    got = _bodies( tree, JUDGED )[ "defs" ]
    assert [ ( d[ "name" ], d[ "kind" ], d[ "line" ], d[ "end_line" ], d[ "calls" ], d[ "declared" ], " ".join( d[ "kinds" ] ), d[ "text" ] ) for d in got ] == EXPECTED
    assert all( d[ "nodes" ] == len( d[ "kinds" ] ) and d[ "lang" ] == "dart" and d[ "file" ] == "lib/a.dart" for d in got )


def test_every_declared_form_is_listed_once_and_the_definitions_own_name_is_not( tree ):
    text = ( "class C { C(this.v, super.w, void cb(int x), [int y = 0]) {\n"
             "  int inner(int z) => z;\n  for (final i in []) {}\n  try {} catch (e, s) {}\n"
             "  var (p, q) = (1, 2);\n  final y = 1;\n} }" )
    got = _bodies( tree, text )[ "defs" ]
    assert got[ 0 ][ "declared" ] == [ "v", "w", "cb", "x", "y", "inner", "z", "i", "e", "s", "p", "q" ]


def test_calls_are_listed_once_each_and_a_constructor_call_by_its_last_name( tree ):
    got = _bodies( tree, "void f(a) { a.go(); go(); new List.filled(1, 0); const Duration(); const Box.named(); a[0](); }" )[ "defs" ]
    assert got[ 0 ][ "calls" ] == [ "go", "filled", "Duration", "named" ]


def test_a_comment_inside_a_body_adds_no_node_and_literal_kinds_are_folded( tree ):
    plain = _bodies( tree, "f() { var a = 1; var b = 'x'; var c = 1.5; return a; }", "lib/p.dart" )[ "defs" ][ 0 ]
    noted = _bodies( tree, "f() {\n  /// a doc comment\n  var a = 1; var b = 'x'; var c = 1.5; // trailing\n  return a; }", "lib/n.dart" )[ "defs" ][ 0 ]
    assert noted[ "kinds" ] == plain[ "kinds" ] and plain[ "kinds" ].count( "Literal" ) == 3


def test_an_annotation_is_left_out_of_the_line_and_text_and_indentation_is_removed( tree ):
    got = _bodies( tree, "class C {\n    @override\n    int f() {\n      return 1;\n    }\n}\n" )[ "defs" ][ 0 ]
    assert ( got[ "line" ], got[ "end_line" ], got[ "text" ] ) == ( 3, 5, "int f() {\n  return 1;\n}" )


@pytest.mark.parametrize( "container", sorted( CONTAINERS ) )
def test_a_member_of_every_container_is_judged_and_the_container_is_not( tree, container ):
    text, name = CONTAINERS[ container ]
    assert [ d[ "name" ] for d in _bodies( tree, text )[ "defs" ] ] == [ name ]


@pytest.mark.parametrize( "kind", sorted( LEFT_OUT ) )
def test_a_left_out_kind_is_not_judged_and_the_account_still_closes( tree, kind ):
    report = extract.extract_tree( tree.root, [ tree( "lib/a.dart", LEFT_OUT[ kind ] ) ], "new", tree.data )
    assert report[ "definitions" ] == []
    extract.completeness( report )


def test_classes_mixins_and_enums_stay_in_the_index_and_out_of_the_judged_set( tree ):
    path  = tree( "lib/a.dart", "class C {}\nmixin M {}\nenum E { a }\n" )
    index = de.extract_dart( tree.root, [ path ], tree.data )
    assert [ ( r[ "name" ], r[ "kind" ] ) for r in index ] == [ ( "C", "class" ), ( "M", "mixin" ), ( "E", "enum" ) ]
    assert de.extract_dart( tree.root, [ path ], tree.data, bodies=True )[ "defs" ] == []


def test_closures_and_local_functions_close_the_account_and_are_never_definitions( tree ):
    text = ( "final top = () => 1;\nclass C {\n  final cb = () {};\n  C() : d = (() => 2);\n  final d;\n"
             "  void f() { int local() => 1; [1].map((e) => local()); }\n}\n" )
    report = extract.extract_tree( tree.root, [ tree( "lib/a.dart", text ) ], "new", tree.data )
    assert report[ "dart_accounts" ] == [ { "file": "lib/a.dart", "function_like_total": 6, "anonymous_walked": 5, "reported": 1 } ]
    extract.completeness( report )


def test_a_definition_record_carries_the_dart_language_and_the_body_node_count( tree ):
    report = extract.extract_tree( tree.root, [ tree( "lib/a.dart", "int f(int a) => a + 1;\n" ) ], "server", tree.data )
    d = report[ "definitions" ][ 0 ]
    assert ( d[ "lang" ], d[ "origin" ], d[ "name" ], d[ "nodes" ], d[ "line" ], d[ "end_line" ], d[ "public" ] ) == ( "dart", "server", "f", 4, 1, 1, True )
    assert d[ "id" ] == extract.definition_id( "server", "lib/a.dart", "f", "int f(int a) => a + 1;" )
    assert report[ "skipped_dart" ] == []


def test_a_file_the_analyzer_cannot_parse_makes_the_run_refused_and_names_it( tree ):
    good, bad = tree( "lib/a.dart", "int f() => 1;\n" ), tree( "lib/broken.dart", "class Broken {\n  void f( {\n}\n" )
    report    = extract.extract_tree( tree.root, [ good, bad ], "new", tree.data )
    assert report[ "skipped_dart" ] == [ "lib/broken.dart" ] and [ d[ "name" ] for d in report[ "definitions" ] ] == [ "f" ]
    with pytest.raises( err.DuplicateCheckError ) as caught:
        extract.completeness( report )
    assert caught.value.code == err.EXTRACT_INCOMPLETE and "lib/broken.dart did not parse" in caught.value.detail


def test_a_file_that_cannot_be_read_is_listed_as_skipped( tree ):
    got = de.extract_dart( tree.root, [ tree.root / "lib" / "gone.dart" ], tree.data, bodies=True )
    assert got == { "defs": [], "scanned": [], "skipped": [ "lib/gone.dart" ] }


@pytest.mark.parametrize( "kind", [ "FunctionDeclaration", "MethodDeclaration", "ConstructorDeclaration" ] )
def test_a_kind_removed_from_the_walk_over_declarations_makes_the_run_refused( tree, tmp_path, monkeypatch, kind ):
    real   = pathlib.Path( cu.get_project_root() + de.SCRIPT_REL ).read_text( encoding="utf-8" )
    anchor = "if ( body != null && hasBody( body ) )"
    assert real.count( anchor ) == 1
    fake = tmp_path / "fake-root"
    script = fake / de.SCRIPT_REL.lstrip( "/" )
    script.parent.mkdir( parents=True )
    script.write_text( real.replace( anchor, f"if ( node is! {kind} && body != null && hasBody( body ) )" ), encoding="utf-8" )
    monkeypatch.setattr( de.cu, "get_project_root", lambda: str( fake ) )
    path   = tree( "lib/a.dart", "int f() => 1;\nclass C { C() {} int m() => 1; }\n" )
    report = extract.extract_tree( tree.root, [ path ], "new", tmp_path / "mutant-data" )
    with pytest.raises( err.DuplicateCheckError ) as caught:
        extract.completeness( report )
    assert "lib/a.dart: 2 reported + 0 anonymous != 3 function-like nodes" in caught.value.detail


def test_dart_files_without_a_data_folder_are_refused_and_no_dart_files_need_none( tmp_path ):
    with pytest.raises( ValueError, match="data_root" ):
        extract.extract_tree( tmp_path, [ tmp_path / "a.dart" ], "new" )
    assert extract.extract_tree( tmp_path, [], "new" )[ "dart_accounts" ] == []
    assert extract.extract_dart_definitions( tmp_path, [], "new", None ) == { "definitions": [], "skipped": [], "accounts": [] }
    assert de.extract_dart( tmp_path, [], None, bodies=True ) == { "defs": [], "scanned": [], "skipped": [] }


def test_a_missing_sdk_is_reported_by_its_named_code_and_a_bad_origin_is_refused( tmp_path, monkeypatch ):
    def gone( *a, **k ): raise DependencyMissing( "dart", "not installed" )
    monkeypatch.setattr( extract.dart_extractor, "extract_dart", gone )
    with pytest.raises( err.DuplicateCheckError ) as caught:
        extract.extract_tree( tmp_path, [ tmp_path / "a.dart" ], "new", tmp_path )
    assert caught.value.code == err.DEPENDENCY_MISSING and "dart" in caught.value.detail
    with pytest.raises( ValueError, match="origin" ):
        extract.extract_dart_definitions( tmp_path, [], "old", tmp_path )


def test_dart_comment_lines_with_a_tool_name_are_scrubbed_before_the_judge_sees_them():
    d = { "id": "d-1", "lang": "dart", "file": "lib/a.dart", "name": "f", "sig": "()",
          "text": "int f() {\n  // check_exists said so\n  /* fetch_similar\n   * record_search\n   */\n  return 1; // kept\n}" }
    assert blind.blind_definition( d, blind.scrub_tokens( [] ) )[ "text" ] == "int f() {\n   */\n  return 1; // kept\n}"


def test_a_generated_mock_file_is_skipped_by_the_index():
    assert sp.skip_rule( "lib/a.mocks.dart", frozenset() ) == ".mocks.dart" and sp.skip_rule( "lib/a.dart", frozenset() ) is None


COPY = '''int total(List<int> items, int base) {
  var sum = base;
  for (final item in items) {
    if (item > 0) {
      sum += item * 2;
    } else {
      sum -= item;
    }
  }
  print(sum);
  return sum;
}
'''


def _pair_defs( tree ):
    paths  = [ tree( "lib/a.dart", COPY ), tree( "lib/b.dart", COPY.replace( "total", "other" ) ) ]
    report = extract.extract_tree( tree.root, paths, "server", tree.data )
    return paths, report, report[ "definitions" ]


def test_the_copied_block_tool_alone_finds_a_dart_pair_and_says_it_did( tree ):
    paths, _, defs = _pair_defs( tree )
    cfg    = frozen.live_config()
    found  = structural.run_jscpd( tree.root, [ "lib" ], cfg, formats=structural.JSCPD_DART )
    assert structural.parse_jscpd( found, defs, cfg[ "clone_cover" ] ) == [ { "ids": sorted( d[ "id" ] for d in defs ), "size": found[ "duplicates" ][ 0 ][ "tokens" ], "source": "jscpd" } ]
    assert structural.parse_jscpd( structural.run_jscpd( tree.root, [ "lib" ], cfg ), defs, cfg[ "clone_cover" ] ) == []


def test_the_shingles_alone_find_a_dart_pair_and_say_it_was_them( tree ):
    paths, report, defs = _pair_defs( tree )
    found = structural.dart_clones( sp.spec_for( tree.root ), paths, defs, tree.data, cfg_mod.dups.DEFAULT_MIN_NODE, repeated=report[ "repeated_ids" ] )
    assert found == [ { "ids": sorted( d[ "id" ] for d in defs ), "size": min( d[ "nodes" ] for d in defs ), "source": "dups" } ]


def test_dups_names_dart_among_its_languages_and_keeps_private_ones_out_only_when_asked( tree ):
    paths = [ tree( "lib/a.dart", COPY ), tree( "lib/b.dart", COPY.replace( "total", "_other" ) ), tree( "lib/broken.dart", "class {" ) ]
    spec  = sp.spec_for( tree.root )
    every = dups.find_duplicates( spec, [], dart_files=paths, data_root=tree.data )
    assert every[ "exact" ] == [ [ "lib/a.dart#total", "lib/b.dart#_other" ] ] and every[ "provenance" ][ "languages" ] == [ "python", "dart" ]
    assert every[ "provenance" ][ "files_skipped" ] == [ "lib/broken.dart" ] and every[ "provenance" ][ "files_scanned" ] == 2
    public = dups.find_duplicates( spec, [], dart_files=paths, data_root=tree.data, include_private=False )
    assert public[ "exact" ] == [] and public[ "provenance" ][ "considered" ] == 1


def test_dups_without_dart_files_never_looks_for_dart_and_names_a_missing_sdk_when_it_does( tree, monkeypatch ):
    monkeypatch.setattr( dups.dart_extractor, "extract_dart", lambda *a, **k: pytest.fail( "no dart files given" ) )
    spec = sp.spec_for( tree.root )
    assert dups.find_duplicates( spec, [] )[ "provenance" ][ "languages" ] == [ "python" ]
    def gone( *a, **k ): raise DependencyMissing( "dart", "x" )
    monkeypatch.setattr( dups.dart_extractor, "extract_dart", gone )
    got = dups.find_duplicates( spec, [], dart_files=[ tree.root / "lib" / "a.dart" ], data_root=tree.data )
    assert got[ "provenance" ][ "missing_dependencies" ] == [ "dart" ]


def test_a_missing_node_compiler_does_not_lose_the_dart_pass( tree, monkeypatch ):
    def gone( *a, **k ): raise DependencyMissing( "node", "x" )
    monkeypatch.setattr( dups, "extract_js_shapes", gone )
    paths = [ tree( "lib/a.dart", COPY ), tree( "lib/b.dart", COPY.replace( "total", "other" ) ) ]
    got   = dups.find_duplicates( sp.spec_for( tree.root ), [], dart_files=paths, data_root=tree.data )
    assert got[ "provenance" ][ "missing_dependencies" ] == [ "node" ] and len( got[ "exact" ] ) == 1


def test_the_proof_stages_dart_through_both_sources_with_the_data_folder_of_the_real_tree( tree, tmp_path, monkeypatch ):
    paths, _, defs = _pair_defs( tree )
    asked, seen = [], {}
    monkeypatch.setattr( proof_cli.sx_paths, "data_dir", lambda root: asked.append( str( root ) ) or tree.data )
    def jscpd( root, dirs, cfg, formats="unset" ):
        seen[ "formats" ] = formats
        return { "duplicates": [] }
    found = proof_cli.staged_pairs( tree.root, defs, {}, frozen.live_config(), jscpd )
    assert seen[ "formats" ] == "typescript,javascript,dart" and asked == [ str( tree.root ) ]
    assert found == [ { "ids": sorted( d[ "id" ] for d in defs ), "size": min( d[ "nodes" ] for d in defs ), "source": "dups" } ]


def test_the_proof_stages_a_pool_without_dart_with_no_data_folder_and_no_format_argument( tree, monkeypatch ):
    tree( "lib/m.py", "def f( a ):\n    return a\n" )
    defs = extract.extract_tree( tree.root, [ tree.root / "lib" / "m.py" ], "server" )[ "definitions" ]
    monkeypatch.setattr( proof_cli.sx_paths, "data_dir", lambda root: pytest.fail( "no dart in the pool" ) )
    assert proof_cli.staged_pairs( tree.root, defs, {}, frozen.live_config(), lambda root, dirs, cfg: { "duplicates": [] } ) == []


def _synthetic( lang, i ):
    return { "id": f"{lang}-{i:03d}", "lang": lang, "nodes": 40, "name": f"n{i}", "file": f"f{i}.x", "declared": [], "text": "x", "sig": "", "kind": "function" }


def test_a_pool_with_dart_is_drawn_by_its_own_language_shares_whatever_the_order():
    pool = [ _synthetic( "dart", i ) for i in range( 30 ) ] + [ _synthetic( "py", i ) for i in range( 20 ) ] + [ _synthetic( "ts", i ) for i in range( 10 ) ]
    got  = plant.select_originals( pool, 12, 5, 25 )
    assert [ sum( 1 for d in got if d[ "lang" ] == lang ) for lang in ( "dart", "py", "ts" ) ] == [ 6, 4, 2 ]
    assert plant.select_originals( list( reversed( pool ) ), 12, 5, 25 ) == got
    with pytest.raises( ValueError, match="need 70 definitions, found 60" ):
        plant.select_originals( pool, 70, 5, 25 )


def test_a_rewrite_is_wrapped_in_a_class_named_for_its_owner_and_a_top_level_one_is_bare():
    assert plant.wrap_dart( "Box.named() {}", "Box.Box.named" ) == "class Box {\nBox.named() {}\n}\n"
    assert plant.wrap_dart( "int f() => 1;", "f" ) == "int f() => 1;\n"


@pytest.mark.parametrize( "name, text", [ ( d[ 0 ], d[ 7 ] ) for d in EXPECTED ] )
def test_every_judged_kind_survives_planting_under_the_wrapper_rule( tree, name, text ):
    original = { "id": "d-o", "lang": "dart", "file": "lib/a.dart", "name": name }
    made     = lp.rewrite_record( { "rewrite_text": text }, original, tree.data.parent / "rewrites", 1, tree.data )
    assert ( made[ "name" ], made[ "text" ], made[ "lang" ], made[ "origin" ] ) == ( name, text, "dart", "new" )
    assert lp.dart_shape( text, tree.data, name ) is not None


def test_a_dart_rewrite_that_does_not_parse_has_no_shape_and_no_record( tree ):
    original = { "id": "d-o", "lang": "dart", "file": "lib/a.dart", "name": "Box.f" }
    assert lp.dart_shape( "int f( {", tree.data, "Box.f" ) is None
    with pytest.raises( ValueError, match="no definition could be extracted" ):
        lp.rewrite_record( { "rewrite_text": "int f( {" }, original, tree.data.parent / "rewrites", 1, tree.data )
    assert lp.checked( original, { "original": "d-o", "stratum": "s", "rewrite_text": "int f( {" }, tree.data )[ "status" ] == "failed"


def test_a_dart_shape_differs_with_the_body_and_ignores_the_names( tree ):
    shape = lambda text: lp.dart_shape( text, tree.data, "f" )
    assert shape( "int f(int a) => a + 1;" ) == shape( "int g(int z) => z + 9;" ) != shape( "int f(int a) { return a; }" )


def test_the_live_wiring_reads_dart_shapes_with_the_data_folder_of_the_root( tree, monkeypatch ):
    monkeypatch.setattr( lp, "tree_definitions", lambda root: {} )
    monkeypatch.setattr( lp.chs, "model_id", lambda key, config=None: "m" )
    asked = []
    monkeypatch.setattr( lp.sx_paths, "data_dir", lambda root: asked.append( root ) or tree.data )
    got = lp.live_wiring( tree.root, tree.root / "vec", client=object() )
    assert asked == []
    assert got[ "shape_of" ][ "dart" ]( "int f() => 1;", name="f" ) is not None and asked == [ tree.root ]


def test_planting_a_dart_original_asks_in_dart_and_reads_its_shape_under_its_name( tree, monkeypatch ):
    monkeypatch.setattr( lp.sx_paths, "data_dir", lambda root: tree.data )
    original = extract.extract_tree( tree.root, [ tree( "lib/a.dart", "class Box {\n  int twice(int n) {\n    return n * 2;\n  }\n}\n" ) ], "server", tree.data )[ "definitions" ][ 0 ]
    names = []
    def shape( text, name ):
        names.append( name )
        return { len( text ) }
    prompts = []
    asks = { "rewrite": lambda system, user: prompts.append( user ) or "int add(int k) => k + k;" }
    made = lp.plant_one( original, tree.root, lp.STRATA[ 0 ], asks, shape )
    assert made[ "status" ] == "planted" and names == [ "Box.twice", "Box.twice" ]
    sentences = []
    asks = { "sentence": lambda system, user: sentences.append( ( system, user ) ) or "A method that doubles a given number and hands the result back to its caller.",
             "alike": lambda system, user: sentences.append( user ) or "int add(int k) => k + k;" }
    made = lp.plant_one( original, tree.root, lp.STRATA[ 1 ], asks, shape )
    assert made[ "status" ] == "planted" and "Dart code" in sentences[ 0 ][ 0 ] and sentences[ -1 ].startswith( "Language: Dart\n" )


def test_a_pool_with_dart_selects_a_dart_group_and_a_pool_without_has_two_groups():
    cfg    = { "min_nodes": 25 }
    server = [ _synthetic( "py", i ) for i in range( 20 ) ]
    client = [ _synthetic( "ts", i ) for i in range( 10 ) ] + [ _synthetic( "dart", i ) for i in range( 30 ) ]
    pools  = lp.select_pools( server, client, cfg, 7, 12 )
    assert { name: len( members ) for name, members in pools.items() } == { "script": 4, "python": 8, "dart": 12 }
    assert all( d[ "lang" ] == "ts" for d in pools[ "script" ] ) and all( d[ "lang" ] == "dart" for d in pools[ "dart" ] )


def test_a_run_over_a_pool_with_dart_plants_each_group_by_its_share( tmp_path, monkeypatch ):
    pools = { "script": [ _synthetic( "ts", i ) for i in range( 2 ) ], "python": [ _synthetic( "py", i ) for i in range( 4 ) ], "dart": [ _synthetic( "dart", i ) for i in range( 6 ) ] }
    asked, written = [], []
    monkeypatch.setattr( lp, "select_pools", lambda *a: pools )
    monkeypatch.setattr( lp.sx_paths, "data_dir", lambda root: tmp_path / "data" )
    def plant_all( originals, root, asks, shape_of, want ):
        asked.append( ( originals[ 0 ][ "lang" ], shape_of, want ) )
        return { "planted": [ { "original": originals[ 0 ][ "id" ], "stratum": lp.STRATA[ 0 ] } ], "failed": [] }
    monkeypatch.setattr( lp, "plant_all", plant_all )
    monkeypatch.setattr( lp, "rewrite_record", lambda r, original, folder, i, data: written.append( ( original[ "lang" ], i, data ) ) or { "id": f"r{i}" } )
    monkeypatch.setattr( lp, "top_up_alikes", lambda *a, **k: 0 )
    monkeypatch.setattr( lp, "monolith_candidates", lambda *a: pytest.fail( "only Lupin has a monolith" ) )
    monkeypatch.setattr( lp, "prepare", lambda *a: {} )
    wiring = { "server_defs": [], "client_defs": [], "asks": {}, "shape_of": { "py": "P", "ts": "T", "dart": "D" }, "client": None, "cache_dir": tmp_path }
    lp.run( tmp_path, tmp_path / "out", { "config_sha": "c", "min_nodes": 25 }, wiring, count=6, provenance={} )
    assert asked == [ ( "ts", "T", 1 ), ( "py", "P", 2 ), ( "dart", "D", 3 ) ]
    assert written == [ ( "ts", 0, tmp_path / "data" ), ( "py", 1, tmp_path / "data" ), ( "dart", 2, tmp_path / "data" ) ]


def test_work_alikes_are_topped_up_for_the_dart_group_too( tmp_path, monkeypatch ):
    pools = { "script": [ _synthetic( "ts", i ) for i in range( 9 ) ], "python": [ _synthetic( "py", i ) for i in range( 9 ) ], "dart": [ _synthetic( "dart", i ) for i in range( 18 ) ] }
    shapes, written = [], []
    monkeypatch.setattr( lp.sx_paths, "data_dir", lambda root: tmp_path / "data" )
    def plant_one( rec, root, method, asks, shape_of ):
        shapes.append( ( rec[ "lang" ], shape_of ) )
        return { "original": rec[ "id" ], "stratum": method, "status": "planted" }
    monkeypatch.setattr( lp, "plant_one", plant_one )
    monkeypatch.setattr( lp, "rewrite_record", lambda r, original, folder, i, data: written.append( ( original[ "lang" ], data ) ) or {} )
    doc = { "planted": [], "failed": [] }
    added = lp.top_up_alikes( doc, pools, tmp_path, { "asks": {}, "shape_of": { "py": "P", "ts": "T", "dart": "D" } }, tmp_path, count=12, threads=1 )
    assert added == 4 and sorted( shapes ) == [ ( "dart", "D" ), ( "dart", "D" ), ( "py", "P" ), ( "ts", "T" ) ]
    assert sorted( written, key=str ) == sorted( [ ( "ts", None ), ( "py", None ), ( "dart", tmp_path / "data" ), ( "dart", tmp_path / "data" ) ], key=str )
