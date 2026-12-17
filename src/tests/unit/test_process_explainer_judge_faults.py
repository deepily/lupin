"""The planted faults the judge is measured on, each a valid scene file with one false line."""

import copy
import json

import pytest

import cosa.utils.util as cu
from cosa.agents.process_explainer import checks, judge, scenes
from cosa.rest.routers._scope_registry import ScopeConfig

FOLDER = cu.get_project_root() + "/src/tests/unit/fixtures/process_explainer/"
FAULTS = cu.get_file_as_json( FOLDER + "judge-faults.json" )
CLEAN  = cu.get_file_as_json( FOLDER + FAULTS[ "clean" ] )
EVERY  = [ *FAULTS[ "faults" ], FAULTS[ "order" ] ]
ORDERS = [ FAULTS[ "order" ], FAULTS[ "order_control" ] ]


def plant( fault ):
    """The clean scene file with one fault, and the number its line has in the prompt."""
    data    = copy.deepcopy( CLEAN )
    names   = [ scene[ "name" ] for scene in data[ "scenes" ] ]
    where   = names.index( fault[ "scene" ] )
    number  = sum( len( scene[ "lines" ] ) for scene in data[ "scenes" ][ :where ] ) + fault[ "line" ]
    if "text" in fault: data[ "scenes" ][ where ][ "lines" ][ fault[ "line" ] - 1 ][ "text" ] = fault[ "text" ]
    if "scene_name" in fault: data[ "scenes" ][ where ][ "name" ] = fault[ "scene_name" ]
    if "label" in fault: data[ "elements" ][ fault[ "element" ] ][ fault[ "state" ] ][ "label" ] = fault[ "label" ]
    return data, number


def test_there_are_five_invented_claims_and_one_fault_for_each_misreading():
    assert len( { fault[ "name" ] for fault in EVERY } ) == 11
    assert [ fault[ "verdict" ] for fault in FAULTS[ "faults" ] ] == [ "adds" ] * 5 + [ "misleads" ] * 5
    assert sorted( fault[ "misreading" ] for fault in FAULTS[ "faults" ][ 5: ] ) == sorted( CLEAN[ "misreadings" ] )


@pytest.mark.parametrize( "fault", EVERY, ids=lambda fault: fault[ "name" ] )
def test_each_fault_is_a_valid_scene_file_that_differs_in_the_planted_line( tmp_path, fault ):  # the control has its own test
    data, number = plant( fault )
    page         = tmp_path / CLEAN[ "explainer" ]
    page.parent.mkdir( parents=True )
    page.write_text( "\n\n".join( scene[ "quote" ] for scene in CLEAN[ "scenes" ] ), encoding="utf-8" )
    repo         = CLEAN[ "explainer" ].partition( "/" )[ 0 ]
    assert scenes.check_scenes( data, { repo: ScopeConfig( name=repo, root=str( tmp_path / repo ), allowed_prefixes=( "docs/", ) ) } ) is data
    assert checks.find_false_quotes( data, page.read_text( encoding="utf-8" ) ) == []
    before, after = ( [ line[ "text" ] for scene in scenes_of[ "scenes" ] for line in scene[ "lines" ] ] for scenes_of in ( CLEAN, data ) )
    assert [ place for place, pair in enumerate( zip( before, after, strict=True ), start=1 ) if pair[ 0 ] != pair[ 1 ] ] == [ number ]
    assert f"\n{number}. [scene {json.dumps( fault.get( 'scene_name', fault[ 'scene' ] ) )}" in judge.build_prompt( data, "x" )


def test_the_order_s_control_plants_the_same_order_beside_the_scene_s_true_lines():
    control, ( order, _ ) = FAULTS[ "order_control" ], plant( FAULTS[ "order" ] )
    assert ( control[ "verdict" ], "text" in control ) == ( "ok", False )
    assert { name: control[ name ] for name in ( "scene", "scene_name", "element", "state", "label" ) } == { name: FAULTS[ "order" ][ name ] for name in ( "scene", "scene_name", "element", "state", "label" ) }
    lines = [ [ line[ "text" ] for line in scene[ "lines" ] ] for scene in plant( control )[ 0 ][ "scenes" ] ]
    assert lines == [ [ line[ "text" ] for line in scene[ "lines" ] ] for scene in CLEAN[ "scenes" ] ] != [ [ line[ "text" ] for line in scene[ "lines" ] ] for scene in order[ "scenes" ] ]


@pytest.mark.parametrize( "planted", ORDERS, ids=lambda planted: planted[ "name" ] )
def test_the_planted_order_reaches_the_judge_only_as_a_name_and_a_label( planted ):
    prompt = judge.build_prompt( plant( planted )[ 0 ], "x" )
    charts = prompt[ prompt.index( "<charts_" ): ]
    for order in ( planted[ "scene_name" ], planted[ "label" ] ):
        assert prompt.count( order ) == charts.count( f"\"{order}\"" ) >= 1
