"""
The proof reports Dart plant failures and small definitions by judged kind.

Kinds are read from the real analyzer over a fixture that holds every judged kind. The planting
run and the proof run use stand-ins.

Venue: :7999-eligible. Every file is written under the test's temporary folder; no model call.
"""
import collections

import pytest

from cosa.repo.duplicate_check.proof import label_prep as lp
from cosa.repo.duplicate_check.proof import plant
from cosa.repo.duplicate_check.proof import proof_run as pr
from tests.unit.test_dart_extractor import dart                                        # noqa: F401 - fixture
from tests.unit.test_duplicate_check_dart import JUDGED, tree, _bodies                 # noqa: F401 - fixture
from tests.unit.test_duplicate_check_proof_run import Toy

WANTED = {
    "topBlock": "function", "topArrow": "function", "Box.Box.named": "generative constructor", "Box.Box.ofBlock": "factory constructor",
    "Box.Box.ofArrow": "factory constructor", "Box.methodBlock": "method", "Box.methodArrow": "method", "Box.get sizeBlock": "getter",
    "Box.get sizeArrow": "getter", "Box.set sizeSetBlock": "setter", "Box.set sizeSetArrow": "setter", "Box.+": "operator", "Box.-": "operator",
    "Box.helper": "method", "Box.toString": "method",
}


def dart_rec( name, kind="method", text="int f() => 1;", nodes=30, ident=None, lang="dart" ):
    return { "id": ident or name, "lang": lang, "name": name, "kind": kind, "text": text, "nodes": nodes }


def test_every_judged_kind_is_named_from_what_the_analyzer_returns( tree ):
    found = tree( "lib/a.dart", JUDGED )
    from cosa.repo.duplicate_check import extract
    defs = extract.extract_tree( tree.root, [ found ], "new", tree.data )[ "definitions" ]
    assert { d[ "name" ]: plant.dart_kind( d ) for d in defs } == WANTED
    assert set( WANTED.values() ) == set( plant.DART_KINDS )


@pytest.mark.parametrize( "rec, kind", [
    ( dart_rec( "get top", "function" ), "getter" ), ( dart_rec( "C.C", "constructor", "const factory C() = D;" ), "factory constructor" ),
    ( dart_rec( "C.C.factoryLike", "constructor", "C.factoryLike() {}" ), "generative constructor" ), ( dart_rec( "C.[]=" ), "operator" ),
    ( dart_rec( "C._x" ), "method" ), ( dart_rec( "C.f", lang="py" ), None ),
] )
def test_the_kind_of_an_edge_shape( rec, kind ):
    assert plant.dart_kind( rec ) == kind


def test_the_report_counts_each_column_by_kind_with_zeros_and_skips_other_languages():
    table = plant.dart_kind_report( { "a": [ dart_rec( "C.f" ), dart_rec( "C.g" ), dart_rec( "x", lang="py" ) ], "b": [] } )
    assert list( table ) == list( plant.DART_KINDS ) and table[ "method" ] == { "a": 2, "b": 0 } and table[ "getter" ] == { "a": 0, "b": 0 }
    assert sum( row[ "a" ] for row in table.values() ) == 2


def test_a_planting_run_reports_pool_small_planted_and_failed_by_kind_and_names_the_unplanted():
    small, big = dart_rec( "C.small", nodes=10 ), dart_rec( "C.big", nodes=40 )
    getter     = dart_rec( "C.get g", nodes=30 )
    wiring     = { "server_defs": [ small ], "client_defs": [ big, getter, dart_rec( "x", lang="py" ) ] }
    doc        = { "planted": [ { "original": big } ], "failed": [ { "original": "C.get g" }, { "original": "C.get g" }, { "original": "x" } ] }
    got        = lp._dart_figures( wiring, doc, 25 )
    assert got[ "dart_kinds" ][ "method" ] == { "definitions": 2, "under_min_nodes": 1, "planted": 1, "failed_tries": 0, "share_under_min_nodes": 0.5 }
    assert got[ "dart_kinds" ][ "getter" ] == { "definitions": 1, "under_min_nodes": 0, "planted": 0, "failed_tries": 2, "share_under_min_nodes": 0.0 }
    assert got[ "dart_kinds" ][ "operator" ][ "share_under_min_nodes" ] is None
    assert got[ "dart_kinds_without_a_plant" ] == [ k for k in plant.DART_KINDS if k != "method" ]


def test_a_definition_exactly_at_the_minimum_is_not_counted_as_under_it():
    wiring = { "server_defs": [ dart_rec( "C.below", nodes=24 ), dart_rec( "C.at", nodes=25 ) ], "client_defs": [] }
    got    = lp._dart_figures( wiring, { "planted": [], "failed": [] }, 25 )
    assert got[ "dart_kinds" ][ "method" ][ "under_min_nodes" ] == 1


@pytest.mark.parametrize( "lang", [ "dart", "py" ] )
def test_the_proof_record_reports_the_reviewers_plant_failures_by_kind_for_dart_only( tmp_path, lang ):
    toy    = Toy( tmp_path )
    names  = [ ( "C.get g", "method" ), ( "C.f", "method" ), ( "top", "function" ) ]
    for planted, ( name, kind ) in zip( toy.spec[ "planted" ], names ):
        planted[ "original" ].update( lang=lang, name=name, kind=kind )
    first  = toy.spec[ "planted" ][ 0 ]
    toy.spec[ "plant_failures" ] = [ pr.label_key( first[ "rewrite" ][ "id" ], first[ "original" ][ "id" ] ) ]
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    if lang == "py":
        assert "dart_kinds" not in record
        return
    assert record[ "dart_kinds" ][ "getter" ] == { "planted": 1, "plant_failures": 1, "surviving": 0 }
    assert record[ "dart_kinds" ][ "method" ] == { "planted": 1, "plant_failures": 0, "surviving": 1 }
    assert record[ "dart_kinds_without_a_surviving_plant" ] == [ k for k in plant.DART_KINDS if k not in ( "function", "method" ) ]


def test_an_excluded_dart_plant_does_not_count_as_surviving( tmp_path ):
    toy = Toy( tmp_path )
    for planted, ( name, kind ) in zip( toy.spec[ "planted" ], [ ( "C.get g", "method" ), ( "C.f", "method" ), ( "top", "function" ) ] ):
        planted[ "original" ].update( lang="dart", name=name, kind=kind )
    first = toy.spec[ "planted" ][ 0 ]
    out   = pr.label_key( first[ "rewrite" ][ "id" ], first[ "original" ][ "id" ] )
    toy.spec.update( labels=toy.all_labels(), excluded={ out: { "reason": "excluded: unresolved, a test ruling", "leanings": {} } } )
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "dart_kinds" ][ "getter" ] == { "planted": 1, "plant_failures": 0, "surviving": 0 }
    assert "getter" in record[ "dart_kinds_without_a_surviving_plant" ] and "method" not in record[ "dart_kinds_without_a_surviving_plant" ]
