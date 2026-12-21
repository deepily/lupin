"""The kernel round trip: thirteen scenes of the kernel map play as a silent preview."""
import json
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.record import write_stills
from tests.unit.test_process_explainer_draw import times_of

FIXTURE = Path( __file__ ).parent / "fixtures" / "process_explainer" / "kernel-architecture.scenes.json"


def load():
    """Read the kernel map and the times of its scenes."""
    data = json.loads( FIXTURE.read_text() )
    return data, times_of( data )


def test_the_round_trip_has_thirteen_scenes_from_the_whole_map_to_the_whole_map():
    data, _ = load()
    names   = [ scene[ "name" ] for scene in data[ "scenes" ] ]
    assert len( names ) == 13 and names[ 0 ] == "opening" and names[ -1 ] == "closing"
    assert [ scene[ "motion" ] for scene in data[ "scenes" ] ].count( "trace" ) == 10


def test_no_scene_shows_more_than_a_margin_of_blank_space_beyond_the_canvas():
    data, times = load()
    canvas      = ( 3200, 1800 )
    for scene, time in zip( data[ "scenes" ], times ):
        for moment in ( time[ "start" ] + 0.3, ( time[ "start" ] + time[ "end" ] ) / 2, time[ "end" ] - 1 ):
            x, y, width, height = map( float, re.search( r'viewBox="([^"]+)"', draw( data, times, moment ) ).group( 1 ).split() )
            if scene[ "name" ] in ( "the-reply", "ask-the-model", "loop-back" ) and moment < time[ "start" ] + 1: continue   # a glide
            assert x >= -1 and y >= -13 and x + width <= canvas[ 0 ] + 20, ( scene[ "name" ], moment, x, y, width, height )


def test_the_same_moment_draws_the_same_picture_twice():
    data, times = load()
    moment      = times[ 4 ][ "start" ] + 3
    assert draw( data, times, moment ) == draw( data, times, moment )


def test_two_sets_of_stills_of_the_thirteen_scenes_are_the_same_pictures( tmp_path ):
    data, times = load()
    prints      = []
    for run in ( "one", "two" ):
        folder = tmp_path / run
        folder.mkdir()
        prints.append( [ path.read_bytes() for path in write_stills( data, times, folder, 1.0 ) ] )
    assert len( prints[ 0 ] ) == 13 and prints[ 0 ] == prints[ 1 ] and len( set( prints[ 0 ] ) ) > 8


def test_every_leg_of_every_route_has_an_arrow_that_it_can_light():
    data, _ = load()
    arrows  = { ( arrow[ "from" ], arrow[ "to" ] ): arrow for arrow in data[ "arrows" ][ "now" ] }
    legs    = [ ( scene[ "name" ], start, end ) for scene in data[ "scenes" ] if "route" in scene for start, end in zip( scene[ "route" ], scene[ "route" ][ 1: ] ) ]
    assert len( legs ) == 21
    missing = [ leg for leg in legs if ( leg[ 1 ], leg[ 2 ] ) not in arrows and not ( ( leg[ 2 ], leg[ 1 ] ) in arrows and arrows[ ( leg[ 2 ], leg[ 1 ] ) ].get( "two_way" ) ) ]
    assert missing == []


def test_each_trace_has_a_dot_and_the_scenes_with_a_view_or_a_dim_are_these_ones():
    data, _ = load()
    scenes  = data[ "scenes" ]
    assert all( scene.get( "dot" ) is True for scene in scenes if scene[ "motion" ] == "trace" )
    assert [ scene[ "name" ] for scene in scenes if "view" in scene ] == [ "push-to-the-inbox", "the-next-turn", "ask-the-model", "ask-the-gate", "the-gate-status", "the-reply" ]
    assert [ scene[ "name" ] for scene in scenes if scene.get( "dim" ) ] == [ "the-gate-status" ]


def test_the_dot_is_drawn_in_the_traces_and_the_dimming_in_the_gate_status_scene():
    data, times = load()
    named       = { scene[ "name" ]: time for scene, time in zip( data[ "scenes" ], times ) }
    middle      = lambda name, share: named[ name ][ "start" ] + ( named[ name ][ "end" ] - named[ name ][ "start" ] ) * share
    assert 'data-dot="' in draw( data, times, middle( "push-to-the-inbox", 0.3 ) )
    assert 'data-dot="' not in draw( data, times, middle( "opening", 0.5 ) )
    gate = ElementTree.fromstring( draw( data, times, named[ "the-gate-status" ][ "start" ] + 1.5 ) )
    assert min( float( group.get( "opacity" ) ) for group in gate.findall( "{*}g" ) if group.get( "opacity" ) ) < 1
