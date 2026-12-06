"""
The need set's Dart path, from measuring a member to a registered repo's index parts.

No Dart process is started: the Dart extractor is replaced by a stand-in that answers in its bodies shape.

Venue: :7999 (unit, no server, tmp_path only).
"""
import json
import pathlib
import re
import types

import numpy as np
import pytest

from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import need_writer
from lupin_mcp.reuse_needset import errors as er
from lupin_mcp.reuse_needset import pool, quota, smoke, strip
from tests.unit.test_reuse_needset_pool import rec

DART_TEXT = "void run( String item, int count ) {\n  final total = count + item.length;\n  helper( total );\n}"


def body( file, name, line, kinds=( "Block", "Return" ), text=DART_TEXT, declared=( "item", "count", "total" ) ):
    """Return one entry of the Dart extractor's bodies answer."""
    return { "file": file, "name": name, "line": line, "kinds": list( kinds ), "text": text, "declared": list( declared ) }


def extractor( defs, calls ):
    """Return a stand-in for dart_extractor.extract_dart that records each call and answers defs."""
    def extract( root, files, data_root, bodies=False ):
        calls.append( { "files": [ pathlib.Path( f ).name for f in files ], "bodies": bodies } )
        return { "defs": defs, "scanned": [], "skipped": [] }
    return extract


# ---- pool ----

def test_dart_records_are_measured_from_the_extractors_body_kinds_and_a_dart_class_stays_unmeasured( tmp_path ):
    records = [ rec( "m:lib.a.A.run", "lib/a.dart", "A.run", "dart", line=3 ), rec( "m:lib.a.A.run#2", "lib/a.dart", "A.run", "dart", line=9 ),
                rec( "m:lib.a.A", "lib/a.dart", "A", "dart", kind="class", line=1 ) ]
    calls   = []
    defs    = [ body( "lib/a.dart", "A.run", 3, kinds=( "Block", ) * 6 ), body( "lib/a.dart", "A.run", 9, kinds=( "Block", ) * 4 ), body( "lib/a.dart", "A.run", 20 ) ]
    got     = pool.measure( tmp_path, records, extract_dart=extractor( defs, calls ) )
    assert calls == [ { "files": [ "a.dart" ], "bodies": True } ]
    assert { i: m.nodes for i, m in got.items() } == { "m:lib.a.A.run": 6, "m:lib.a.A.run#2": 4 }, "the third body has no record; the class has no body"


def test_a_repo_without_dart_files_never_calls_the_dart_extractor( tmp_path ):
    ( tmp_path / "a.py" ).write_text( "def f( x ):\n    return x\n", encoding="utf-8" )
    got = pool.measure( tmp_path, [ rec( "a.f", "a.py", "f" ) ], extract_dart=lambda *a, **k: pytest.fail( "dart started" ) )
    assert list( got ) == [ "a.f" ]


def test_a_dart_record_is_eligible_like_any_other_language():
    big  = pool.Measure( 40, frozenset() )
    kept, dropped = pool.eligible( [ rec( "m:lib.a.run", "lib/a.dart", "run", "dart" ) ], { "m:lib.a.run": big } )
    assert [ r[ "id" ] for r in kept ] == [ "m:lib.a.run" ] and dropped == {}


def test_the_partner_screen_has_dart_cells_and_dart_crosses_to_python():
    kept     = [ rec( "d1", "lib/a.dart", "d1", "dart" ), rec( "d2", "lib/a.dart", "d2", "dart" ), rec( "p1", "tool/p.py", "p1" ) ]
    measures = { i: pool.Measure( 40, frozenset( { n } ) ) for n, i in enumerate( ( "d1", "d2", "p1" ) ) }
    vectors  = types.SimpleNamespace( ids=[ "d1", "d2", "p1" ], matrices={ "concat": np.array( [ [ 1.0, 0.0 ], [ 0.95, 0.31 ], [ 0.9, 0.44 ] ], dtype=np.float32 ) } )
    got      = pool.partner_screen( kept, measures, vectors, 0.85, 0.5, "concat" )
    assert got[ ( "work_alike", "dart" ) ] == [ "d1", "d2" ] and got[ ( "cross_language", "dart" ) ] == [ "d1", "d2" ]
    assert got[ ( "work_alike", "ts" ) ] == [] and got[ ( "cross_language", "py" ) ] == [], "py crosses to ts, and this repo has none"


# ---- quota ----

SPLIT = { "near_copy": 40, "work_alike": 372, "cross_language": 0 }


def test_the_first_named_language_takes_the_share_and_the_table_names_only_the_two_languages():
    table = quota.plan_quota( 512, 412, 100, 0.82, SPLIT, ( "dart", "py" ) )
    assert quota.langs_of( table ) == ( "dart", "py" )
    assert sum( row[ "dart" ] for row in table.values() ) == 420 and sum( row[ "py" ] for row in table.values() ) == 92
    assert table[ "cross_language" ] == { "dart": 0, "py": 0 } and table[ "nothing" ] == { "dart": 82, "py": 18 }


def test_lupins_table_is_unchanged_by_the_language_argument():
    split = { "near_copy": 2, "work_alike": 4, "cross_language": 2 }
    assert quota.plan_quota( 10, 8, 2, 0.6, split ) == quota.plan_quota( 10, 8, 2, 0.6, split, ( "ts", "py" ) )
    assert quota.langs_of( quota.plan_quota( 10, 8, 2, 0.6, split ) ) == ( "py", "ts" )


@pytest.mark.parametrize( "langs", [ ( "dart", ), ( "dart", "dart" ), ( "dart", "py", "ts" ) ] )
def test_languages_that_are_not_two_distinct_names_are_refused( langs ):
    with pytest.raises( er.NeedsetError ) as e: quota.plan_quota( 10, 8, 2, 0.5, { "near_copy": 2, "work_alike": 6, "cross_language": 0 }, langs )
    assert e.value.code == er.QUOTA_INVALID and "two distinct" in e.value.detail


def test_the_census_and_the_draw_read_the_tables_languages():
    table = quota.plan_quota( 4, 3, 1, 0.75, { "near_copy": 0, "work_alike": 3, "cross_language": 0 }, ( "dart", "py" ) )
    cells = { ( "work_alike", "dart" ): [ "d1", "d2", "d3" ], ( "work_alike", "py" ): [ "p1" ], ( "nothing", "dart" ): [ "lib/a.dart" ], ( "nothing", "py" ): [ "x.py" ] }
    assert quota.census( cells, quota.langs_of( table ) )[ "work_alike" ] == { "dart": 3, "py": 1 }
    assert quota.census( cells )[ "work_alike" ] == { "ts": 0, "py": 1 }, "the default census counts Lupin's languages"
    drawn = quota.draw( cells, table, 7 )
    assert { cell for cell in drawn } == { ( kind, lang ) for kind in quota.ALL_KINDS for lang in ( "dart", "py" ) }
    assert sum( len( row[ "primary" ] ) for row in drawn.values() ) == 4


# ---- strip ----

def dart_rec( name="Basket.run", file="lib/shop/basket.dart", line=3 ):
    """Return a Dart index record."""
    return rec( f"m:{file}:{name}", file, name, "dart", kind="method", line=line )


def test_dart_placeholders_follow_the_script_step_and_drop_short_names():
    got = strip.dart_placeholders( dart_rec(), [ "item", "count", "id" ] )
    assert got == { "run": "NAME", "Basket": "CLASS", "lib": "MODULE", "shop": "MODULE", "basket": "MODULE", "item": "ARG1", "count": "ARG2" }
    assert strip.dart_placeholders( dart_rec( name="Basket.Basket" ), [] )[ "Basket" ] == "NAME", "a constructor's name is first given NAME"


def test_dart_strip_replaces_whole_identifiers_only_and_lists_the_longest_first():
    got = strip.dart_strip( dart_rec(), { "text": DART_TEXT + "\nrunner();", "declared": [ "item", "count", "total" ] } )
    assert got[ "text" ].startswith( "void NAME( String ARG1, int ARG2 )" ) and "runner();" in got[ "text" ] and "ARG3 = ARG2 + ARG1.length" in got[ "text" ]
    assert got[ "forbidden" ][ :2 ] == [ "Basket", "basket" ] and got[ "replaced" ][ "total" ] == "ARG3"


def test_dart_strip_replaces_a_name_inside_an_interpolation_but_not_inside_a_longer_dollar_name():
    got = strip.dart_strip( dart_rec(), { "text": 'log( "$item ${count} a$item item$ $total" );', "declared": [ "item", "count", "total" ] } )
    assert got[ "text" ] == 'log( "$ARG1 ${ARG2} a$item item$ $ARG3" );'


def test_a_real_dart_body_stripped_holds_none_of_its_forbidden_names():
    captured = json.loads( ( pathlib.Path( __file__ ).parents[ 1 ] / "data" / "reuse_needset" / "dart-body-describe-failure.json" ).read_text() )[ "def" ]
    assert "$offset" in captured[ "text" ], "control: the captured body interpolates a declared name"
    r   = rec( "lupin-mobile:lib.core.logging.error_summary.describeFailure", captured[ "file" ], captured[ "name" ], "dart", line=captured[ "line" ] )
    got = strip.dart_strip( r, captured )
    assert "offset" in got[ "forbidden" ] and "describeFailure" in got[ "forbidden" ]
    assert [ name for name in got[ "forbidden" ] if re.search( r"(?<![A-Za-z0-9_])" + re.escape( name ) + r"(?![A-Za-z0-9_])", got[ "text" ] ) ] == []
    assert "$ARG" in got[ "text" ]


def test_dart_strip_with_nothing_to_replace_returns_the_text_as_written():
    got = strip.dart_strip( rec( "m:x", "x.dart", "go", "dart" ), { "text": "go() {}", "declared": [ "a" ] } )
    assert got == { "forbidden": [], "replaced": {}, "text": "go() {}" }


def test_dart_results_answer_each_mode_in_the_script_steps_shape( tmp_path ):
    r     = dart_rec()
    calls = []
    fake  = extractor( [ body( r[ "file" ], r[ "name" ], 3 ) ], calls )
    assert strip.dart_results( tmp_path, [ r ], strip.MODE_TEXT, extract_dart=fake ) == [ { "ok": True, "kind": "method", "text": DART_TEXT } ]
    assert strip.dart_results( tmp_path, [ r ], strip.MODE_SHAPE, extract_dart=fake ) == [ { "ok": True, "kind": "method", "kinds": [ "Block", "Return" ] } ]
    stripped = strip.dart_results( tmp_path, [ r ], strip.MODE_STRIP, extract_dart=fake )[ 0 ]
    assert stripped[ "ok" ] is True and "run" not in stripped[ "text" ] and "run" in stripped[ "forbidden" ]
    assert calls == [ { "files": [ "basket.dart" ], "bodies": True } ] * 3
    assert strip.dart_results( tmp_path, [], strip.MODE_TEXT, extract_dart=lambda *a, **k: pytest.fail( "dart started" ) ) == []


def test_a_dart_constructor_strips_to_a_kind_the_need_form_has_an_opener_for( tmp_path ):
    r    = { **dart_rec( "Basket.Basket.fromJson" ), "kind": "constructor" }
    fake = extractor( [ body( r[ "file" ], r[ "name" ], 3 ) ], [] )
    got  = strip.dart_results( tmp_path, [ r ], strip.MODE_STRIP, extract_dart=fake )[ 0 ]
    assert got[ "kind" ] == "method" and got[ "kind" ] in need_writer.OPENERS
    assert "constructor" not in need_writer.OPENERS, "control: the raw Dart kind has no opener, which is why it is mapped"
    assert { k: strip.DART_FORMS[ k ] in need_writer.OPENERS for k in strip.DART_FORMS } == dict.fromkeys( strip.DART_FORMS, True )
    assert strip.dart_results( tmp_path, [ r ], strip.MODE_SHAPE, extract_dart=fake )[ 0 ][ "kind" ] == "constructor", "only the strip mode, which feeds the drafter, is mapped"


def test_a_dart_member_with_no_body_is_strip_failed_by_name_or_not_ok_when_not_strict( tmp_path ):
    r    = dart_rec( line=99 )
    fake = extractor( [], [] )
    with pytest.raises( er.NeedsetError ) as e: strip.dart_results( tmp_path, [ r ], strip.MODE_STRIP, extract_dart=fake )
    assert e.value.code == er.STRIP_FAILED and r[ "id" ] in e.value.detail
    got = strip.dart_results( tmp_path, [ r ], strip.MODE_SHAPE, strict=False, extract_dart=fake )
    assert got == [ { "ok": False, "error": "no Dart body at lib/shop/basket.dart:99" } ]


def test_strip_members_and_bodies_route_dart_records_to_the_dart_step( tmp_path, monkeypatch ):
    r = dart_rec()
    monkeypatch.setattr( strip.dart_extractor, "extract_dart", extractor( [ body( r[ "file" ], r[ "name" ], 3 ) ], [] ) )
    monkeypatch.setattr( strip, "script_results", lambda root, recs, mode, strict=True: [] if not recs else pytest.fail( "node started for dart" ) )
    got = strip.strip_members( [ r ], tmp_path )[ r[ "id" ] ]
    assert got[ "kind" ] == "method" and got[ "text" ].startswith( "void NAME(" ) and "Basket" in got[ "forbidden" ]
    assert strip.bodies_for( [ r ], tmp_path ) == { r[ "id" ]: DART_TEXT }


# ---- smoke: a registered repo's index parts and the command line ----

def test_a_tree_that_is_neither_lupin_nor_registered_is_refused_before_anything_is_built( tmp_path, monkeypatch ):
    def unregistered( root ): raise chs.CodeHealthSettingError( "not in external repos" )
    monkeypatch.setattr( smoke.build, "build", lambda *a, **k: pytest.fail( "built" ) )
    with pytest.raises( er.NeedsetError ) as e: smoke.index_parts( tmp_path, tmp_path / "idx", context=unregistered )
    assert e.value.code == er.NOT_LUPIN_TREE and "neither the lupin tree nor a registered repo" in e.value.detail


def test_a_registered_repo_reads_its_dart_files_for_twins_and_prefixes_their_ids( tmp_path, monkeypatch ):
    a, b    = rec( "app:lib.a.run", "lib/a.dart", "run", "dart" ), rec( "app:lib.b.run", "lib/b.dart", "run", "dart" )
    seen    = {}
    spec    = types.SimpleNamespace( py_roots=[ "py" ], js_roots=[ "js" ], dart_roots=[ "dart" ] )
    monkeypatch.setattr( smoke.build, "build", lambda root, out: { "gen_dir": "g" } )
    monkeypatch.setattr( smoke.pool, "read_pool_symbols", lambda gen: ( [ a, b ], pool.READER ) )
    monkeypatch.setattr( smoke.pool, "measure", lambda root, records: { r[ "id" ]: pool.Measure( 40, frozenset() ) for r in records } )
    monkeypatch.setattr( smoke.sp, "repo_keys", lambda root: ( "config", "app" ) )
    monkeypatch.setattr( smoke.sp, "spec_for", lambda root, config, name: spec )
    monkeypatch.setattr( smoke.sp, "iter_files", lambda s, roots, suffixes: [ f"{roots[ 0 ]}-file" ] )
    def find( s, paths, js_files=(), dart_files=(), data_root=None ):
        seen.update( paths=paths, js=js_files, dart=dart_files, data_root=data_root )
        return { "exact": [ [ "lib/a.dart#run", "lib/b.dart#run" ] ], "near": [] }
    monkeypatch.setattr( smoke.dups, "find_duplicates", find )
    monkeypatch.setattr( smoke.strip, "bodies_for", lambda kept, root: { r[ "id" ]: "text" for r in kept } )
    by_id, kept, measures, twins, bodies = smoke.index_parts( tmp_path, tmp_path / "idx", context=lambda root: { "name": "app" } )
    assert seen[ "dart" ] == [ "dart-file" ] and seen[ "data_root" ] is not None and seen[ "js" ] == [ "js-file" ]
    assert twins[ "app:lib.a.run" ] == [ "app:lib.b.run" ] and set( bodies ) == set( by_id )


def test_the_command_line_names_the_count_the_nothing_needs_and_the_languages( tmp_path, monkeypatch ):
    seen = {}
    def plan( total, matched, none, share, split, langs ):
        seen.update( total=total, matched=matched, none=none, langs=langs )
        raise er.NeedsetError( er.QUOTA_INVALID, "stop here" )
    monkeypatch.setattr( smoke.quota, "plan_quota", plan )
    line = [ "--root", "/r", "--out-dir", str( tmp_path ), "--source-commit", "c", "--seed", "1", "--vectors-dir", "/v", "--query-cache-dir", "/q",
             "--near-copy", "40", "--work-alike", "372", "--cross-language", "0", "--second-model", "m" ]
    with pytest.raises( er.NeedsetError ): smoke.main( line + [ "--total", "512", "--none", "100", "--langs", "dart,py" ], build_env=lambda *a: pytest.fail( "built" ) )
    assert seen == { "total": 512, "matched": 412, "none": 100, "langs": ( "dart", "py" ) }
    with pytest.raises( er.NeedsetError ): smoke.main( line, build_env=lambda *a: pytest.fail( "built" ) )
    assert seen == { "total": smoke.TOTAL, "matched": smoke.TOTAL - smoke.NONE, "none": smoke.NONE, "langs": ( "ts", "py" ) }


# ---- seed lists and routes for a repo that writes Dart ----

def test_interleave_alternates_the_languages_it_is_given_and_keeps_ts_then_py_by_default():
    from lupin_mcp.reuse_needset import stage_seeds
    assert stage_seeds.interleave( { "ts": [ "t1", "t2" ], "py": [ "p1" ] } ) == [ "t1", "p1", "t2" ]
    assert stage_seeds.interleave( { "dart": [ "d1", "d2", "d3" ], "py": [ "p1" ] }, ( "dart", "py" ) ) == [ "d1", "p1", "d2", "d3" ]


def test_route_table_routes_every_seed_of_the_languages_a_stage_lists():
    from lupin_mcp.reuse_needset import stage_parts, stage_seeds, stages
    lists = { stages.ATTRIBUTION: { "dart": [], "py": [], "order": [] },
              stages.YIELD: { "py": [ "m:p1", "m:p2" ], "dart": [ "m:d1", "m:d2" ], "order": [ "m:d1", "m:p1", "m:d2", "m:p2" ] } }
    assert stage_seeds.langs_listed( lists[ stages.YIELD ] ) == [ "dart", "py" ]
    routes = stage_parts.route_table( lists, 7 )
    assert sorted( routes ) == [ "m:d1", "m:d2", "m:p1", "m:p2" ]
