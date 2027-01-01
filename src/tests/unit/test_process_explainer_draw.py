"""Tests of the process explainer's charts: what each moment shows, and where."""

import base64
import contextlib
import copy
import io
import itertools
import math
import json
import os
import random
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ElementTree

import pytest
from fontTools.ttLib import TTFont
from playwright.sync_api import sync_playwright

import cosa.utils.util as cu
from cosa.agents.process_explainer import draw as draw_module
from cosa.agents.process_explainer import layout
from cosa.agents.process_explainer.draw import NOTE, draw
from cosa.agents.process_explainer.layout import CAPTION_HEIGHT, HEIGHT, WIDTH, lay_out
from cosa.agents.process_explainer.scenes import ARCHITECTURE_KINDS, KINDS, PROCESS_KINDS
from cosa.agents.process_explainer.timing import times_for
from cosa.agents.process_explainer.style import STYLE_FILE, capital_height, embed_font, measure_text, wrap_label
from lupin_mcp.demo_video.demo_script import ScriptError

ROOT    = cu.get_project_root()
FIXTURE = json.load( open( ROOT + "/src/tests/unit/fixtures/process_explainer/cascaded-review.scenes.json" ) )
STYLE   = json.load( open( ROOT + STYLE_FILE ) )
FONT    = STYLE[ "font" ][ "file" ]
FLOOR   = HEIGHT - CAPTION_HEIGHT
LONG    = "AVAVA To Wave VAT, Ta. LTV 12x3 -> file office"   # pairs a browser would draw closer together, or join


def at( column, row=1, label="Box", kind="cell", **more ): return { "column": column, "row": row, "label": label, "kind": kind, **more }


def scene( motion, shows, state="one", lines=( (), ), **more ):
    """A scene whose lines name the elements given for each."""
    return { "name": f"{motion}-{state}", "motion": motion, "state": state, "shows": list( shows ), "quote": "q", "lines": [ { "text": "One.", "on": list( on ) } for on in lines ], **more }


def chart( elements, scenes, arrows=None, columns=8, rows=4 ):
    """A scene file's data; arrows is { state: [ ( from, to, label or None ) ] }."""
    states = list( dict.fromkeys( state for places in elements.values() for state in places ) )
    listed = { state: [ { "name": f"{start}-{end}", "from": start, "to": end, **( { "label": label } if label else {} ) } for start, end, label in ( arrows or {} ).get( state, [] ) ] for state in states }
    return { "title": "T", "explainer": "r/e.md", "target_seconds": 9, "grid": { "columns": columns, "rows": rows }, "misreadings": [], "states": states,
             "elements": elements, "arrows": listed, "scenes": scenes }


def times_of( data, seconds=4, words=None ):
    """Times in which a line takes as many seconds, or as long as at so many words a minute."""
    times, t = [], 0
    for entry in data[ "scenes" ]:
        takes = [ len( line[ "text" ].split() ) * 60 / words if words else seconds for line in entry[ "lines" ] ]
        lines = [ { "start": t + sum( takes[ :number ] ), "end": t + sum( takes[ :number + 1 ] ) } for number in range( len( takes ) ) ]
        t     = lines[ -1 ][ "end" ]
        times.append( { "start": lines[ 0 ][ "start" ], "end": t, "lines": lines } )
    return times


def edges( part ):
    """The left, top, right and bottom of the first rectangle inside a part of the SVG."""
    x, y, width, height = ( float( part.find( "{*}rect" ).get( name ) ) for name in ( "x", "y", "width", "height" ) )
    return ( x, y, x + width, y + height )


def middle( box ): return ( box[ 0 ] + box[ 2 ] ) / 2, ( box[ 1 ] + box[ 3 ] ) / 2


def look( data, t, seconds=4, words=None ):
    """Read what one moment shows: elements, arrows, lights and the note."""
    svg   = ElementTree.fromstring( draw( data, times_of( data, seconds, words ), t ) )
    seen  = { "elements": {}, "arrows": {}, "lit": {}, "note": NOTE in [ text.text for text in svg.findall( "{*}text" ) ] }
    for group in svg.findall( "{*}g" ):
        kind  = "elements" if group.get( "data-element" ) else "arrows"
        name  = group.get( "data-element" ) or group.get( "data-arrow" )
        light = group.find( "{*}g[@data-lit]" )
        if light is not None:
            seen[ "lit" ][ name ] = float( light.get( "data-lit" ) )
            group.remove( light )
        part  = { "opacity": float( group.get( "opacity" ) ), "text": [ text.text for text in group.iter( "{http://www.w3.org/2000/svg}text" ) ] }
        if kind == "elements":
            part[ "box" ] = edges( group )
            seen[ kind ].setdefault( name, [] ).append( part )
        else:
            part[ "at" ]     = [ ( float( text.get( "x" ) ), float( text.get( "y" ) ) ) for text in group.findall( "{*}text" ) ]
            part[ "points" ] = [ tuple( map( float, pair.split( "," ) ) ) for pair in re.findall( r"-?[\d.]+,-?[\d.]+", group.find( "{*}path" ).get( "d" ) ) ]
            seen[ kind ][ name ] = part
    return seen


def shown( data, t, seconds=4 ):
    """How clearly each element shows at a moment, for those that show at all."""
    return { name: parts[ -1 ][ "opacity" ] for name, parts in look( data, t, seconds )[ "elements" ].items() }


def settled_box( data, number, name ): return lay_out( data, STYLE )[ number ][ "elements" ][ name ][ "box" ]


@pytest.fixture( scope="module" )
def page():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser.new_page( viewport={ "width": WIDTH, "height": HEIGHT } )
        browser.close()


# ---------------------------------------------------------------- boxes, labels, the font and the style file

def test_the_fixture_draws_every_kind_of_element():
    drawn = set()
    for number, ( entry, time ) in enumerate( zip( FIXTURE[ "scenes" ], times_of( FIXTURE ), strict=True ) ):
        seen = look( FIXTURE, time[ "end" ] - 0.001 )
        assert set( seen[ "elements" ] ) == set( entry[ "shows" ] )
        for name, parts in seen[ "elements" ].items():
            place = FIXTURE[ "elements" ][ name ][ entry[ "state" ] ]
            assert parts[ -1 ][ "opacity" ] == 1 and parts[ -1 ][ "box" ] == settled_box( FIXTURE, number, name )
            assert " ".join( parts[ -1 ][ "text" ] ) == place[ "label" ]
            drawn.add( place[ "kind" ] )
    assert drawn == set( PROCESS_KINDS ) - { "blackbox" }   # the cascaded review has no black box
    assert set( PROCESS_KINDS ) == set( KINDS ) - set( ARCHITECTURE_KINDS )
    assert set( KINDS ) == set( STYLE[ "kinds" ] )


@pytest.mark.parametrize( "kind", KINDS )
def test_each_kind_has_its_own_look( kind ):
    data = chart( { "a": { "one": at( 1, label="Ann", kind=kind, width=2 ) } }, [ scene( "still", "a" ) ] )
    svg  = draw( data, times_of( data ), 1 )
    for value in ( STYLE[ "kinds" ][ kind ][ "fill" ], STYLE[ "kinds" ][ kind ][ "stroke" ], STYLE[ "kinds" ][ kind ][ "text" ] ): assert f'"{value}"' in svg
    assert ( "<circle" in svg ) == ( kind == "person" )
    assert ( "<rect" in svg.split( 'data-element' )[ 1 ] ) == ( kind not in ( "store", "outside" ) )
    assert ( "stroke-dasharray" in svg ) == ( kind == "group" )


def test_a_black_box_stays_black_when_a_line_names_it():
    data = chart( { "a": { "one": at( 1, label="Box", kind="blackbox", width=2 ) } }, [ scene( "build", "a", lines=( ( "a", ), ( "a", ) ) ) ] )
    lit  = ElementTree.fromstring( draw( data, times_of( data ), 6 ) ).find( ".//{*}g[@data-lit]" )
    look_, named = STYLE[ "kinds" ][ "blackbox" ], lit.find( "{*}rect" )
    assert float( lit.get( "data-lit" ) ) == 1
    assert ( named.get( "fill" ), named.get( "stroke" ), lit.find( ".//{*}text" ).get( "fill" ) ) == ( look_[ "fill" ], look_[ "lit" ][ "stroke" ], look_[ "text" ] )
    assert look_[ "fill" ] != STYLE[ "lit" ][ "fill" ] and look_[ "lit" ][ "stroke" ] != look_[ "stroke" ]


def test_an_element_is_one_cell_wide_and_high_unless_it_says_otherwise():
    data = chart( { "a": { "one": at( 1 ) }, "b": { "one": at( 3, width=2, height=3 ) } }, [ scene( "still", "ab" ) ] )
    grid = layout._measure_grid( data[ "grid" ], STYLE )
    small, large = ( settled_box( data, 0, name ) for name in "ab" )
    assert ( small[ 2 ] - small[ 0 ] + STYLE[ "spacing" ][ "gap" ], small[ 3 ] - small[ 1 ] + STYLE[ "spacing" ][ "gap" ] ) == ( grid[ "column" ], grid[ "row" ] )
    assert ( large[ 2 ] - large[ 0 ] + STYLE[ "spacing" ][ "gap" ], large[ 3 ] - large[ 1 ] + STYLE[ "spacing" ][ "gap" ] ) == ( 2 * grid[ "column" ], 3 * grid[ "row" ] )


@pytest.mark.parametrize( "label, cause", [ ( "Incomprehensibilities", "a word of it is too wide" ), ( "one two three four five six seven", "its 6 lines are too high" ) ] )
def test_a_label_too_long_for_its_box_is_refused_at_every_moment( label, cause ):
    data = chart( { "a": { "one": at( 1 ) }, "late": { "one": at( 2, label=label ) } }, [ scene( "still", "a" ), scene( "build", [ "a", "late" ] ) ] )
    for t in ( 0, 5 ):
        with pytest.raises( ScriptError, match=re.escape( f"element 'late' in state 'one': the label '{label}' does not fit its box: {cause}" ) ): draw( data, times_of( data ), t )


def test_every_fault_of_a_chart_is_listed_once():
    data = chart( { "a": { "one": at( 1, label="Incomprehensibilities" ) }, "b": { "one": at( 2, label="日" ) }, "c": { "one": at( 3 ) }, "d": { "one": at( 4 ) } },
                  [ scene( "still", "ab" ), scene( "still", "abcd" ), scene( "still", "cd" ) ], { "one": [ ( "c", "d", "far too long" ) ] } )
    with pytest.raises( ScriptError ) as error: lay_out( data, STYLE )
    assert str( error.value ).split( "\n" ) == [
        "element 'a' in state 'one': the label 'Incomprehensibilities' does not fit its box: a word of it is too wide",
        "element 'b' in state 'one': '日' has '日', which the charts' font does not have",
        "scene 'still-one': there is no clear place for the label 'far too long' of the arrow 'c-d'",
    ]


def test_the_wiki_page_says_how_many_rows_leave_room_for_a_one_line_label():
    most = {}
    for kind, rows in itertools.product( STYLE[ "kinds" ], range( 1, 15 ) ):
        data = chart( { "a": { "one": at( 1, label="I", kind=kind, width=4 ) } }, [ scene( "still", "a" ) ], rows=rows )
        with contextlib.suppress( ScriptError ):
            lay_out( data, STYLE )
            most[ kind ] = rows
    others = { most[ kind ] for kind in most if kind not in ( "cell", "group" ) }
    assert len( others ) == 1
    words = f"fits in a grid of up to {most[ 'cell' ]} rows for a `cell`, {most[ 'group' ]} for a `group` and {others.pop()} for the other kinds"
    assert words in open( ROOT + "/src/docs/wiki/capabilities/process-explainer-charts.md", encoding="utf-8" ).read()


def test_detail_lines_sit_under_the_label_in_smaller_text_inside_the_box():
    data  = chart( { "a": { "one": at( 1, label="Gate", kind="service", width=2, height=2, detail=[ "decides every call", "and records it" ] ) } }, [ scene( "still", "a" ) ] )
    svg   = ElementTree.fromstring( draw( data, times_of( data ), 1 ) )
    texts = [ text for text in svg.iter( "{http://www.w3.org/2000/svg}text" ) ]
    assert [ text.text for text in texts ] == [ "Gate", "decides every call", "and records it" ]
    assert [ float( text.get( "font-size" ) ) for text in texts ] == [ 34, STYLE[ "detail" ][ "size" ], STYLE[ "detail" ][ "size" ] ]
    heights = [ float( text.get( "y" ) ) for text in texts ]
    box     = settled_box( data, 0, "a" )
    assert heights == sorted( heights ) and len( set( heights ) ) == 3
    assert box[ 1 ] < heights[ 0 ] and heights[ 2 ] < box[ 3 ]
    assert all( text.get( "fill" ) == STYLE[ "kinds" ][ "service" ][ "text" ] for text in texts )


def one_box( kind ):
    """The SVG of one settled box of a kind, 2 cells wide and 2 high, and the box it stands in."""
    data = chart( { "a": { "one": at( 1, label="Box", kind=kind, width=2, height=2 ) } }, [ scene( "still", "a" ) ] )
    return draw( data, times_of( data ), 1 ), settled_box( data, 0, "a" )


def test_store_draws_a_cylinder_with_a_rim_path():
    svg, ( left, top, right, bottom ) = one_box( "store" )
    n     = draw_module._number
    rim   = min( ( bottom - top ) * draw_module.CYLINDER_RIM, ( right - left ) / 4 )
    ends  = f"{n( ( right - left ) / 2 )},{n( rim )} 0 0"
    paths = re.findall( r'<path d="([^"]+)"', svg )
    assert paths == [ f"M{n( left )},{n( top + rim )} A{ends} 1 {n( right )},{n( top + rim )} L{n( right )},{n( bottom - rim )} A{ends} 1 {n( left )},{n( bottom - rim )} z",
                      f"M{n( left )},{n( top + rim )} A{ends} 0 {n( right )},{n( top + rim )}" ]
    assert "<rect" not in svg.split( "data-element" )[ 1 ] and svg.count( 'fill="none"' ) == 1


def test_outside_draws_the_cloud_path_with_a_fixed_stroke():
    svg, ( left, top, right, bottom ) = one_box( "outside" )
    n    = draw_module._number
    look = STYLE[ "kinds" ][ "outside" ]
    assert ( f'<path d="{draw_module.CLOUD}" transform="translate({n( left )},{n( top )}) '
             f'scale({n( ( right - left ) / draw_module.CLOUD_SIZE[ 0 ] )},{n( ( bottom - top ) / draw_module.CLOUD_SIZE[ 1 ] )})" '
             f'vector-effect="non-scaling-stroke" fill="{look[ "fill" ]}" stroke="{look[ "stroke" ]}" stroke-width="{n( look[ "stroke_width" ] )}"/>' ) in svg


def test_process_draws_a_rounded_box_of_its_own_radius():
    svg, ( left, top, right, bottom ) = one_box( "process" )
    box = ElementTree.fromstring( svg ).find( "{*}g/{*}rect" )
    assert float( box.get( "rx" ) ) == STYLE[ "kinds" ][ "process" ][ "radius" ] != STYLE[ "kinds" ][ "service" ][ "radius" ]
    assert ( float( box.get( "x" ) ), float( box.get( "y" ) ) ) == ( left, top ) and float( box.get( "width" ) ) == right - left


def test_a_shape_the_style_file_does_not_know_is_refused():
    look = { **STYLE[ "kinds" ][ "store" ], "shape": "pentagon" }
    with pytest.raises( ValueError, match = "gives the shape 'pentagon', which is not box, cylinder or cloud" ): draw_module._draw_shape( "pentagon", ( 0, 0, 100, 100 ), look, "" )


def two_way_chart( two, route=None, second=3, row=1 ):
    """Two boxes and one arrow, two-way or not, with a trace along route when one is given."""
    data  = chart( { "a": { "one": at( 1, label="A" ) }, "b": { "one": at( second, row, label="B" ) } }, [ scene( "still", "ab" ) ], arrows={ "one": [ ( "a", "b", None ) ] } )
    data[ "arrows" ][ "one" ][ 0 ][ "two_way" ] = two
    if route: data[ "scenes" ][ 0 ].update( motion="trace", route=route, lines=[ { "text": "One.", "on": route } ] )
    return data


def heads_of( data ):
    """The tips of the arrow heads drawn: the closed paths filled in the arrow colour."""
    svg = draw( data, times_of( data ), 1 )
    return [ tuple( map( float, re.findall( r"-?[\d.]+", head )[ :2 ] ) ) for head in re.findall( r'<path d="(M[^"]+? z)" fill="' + STYLE[ "arrow" ][ "stroke" ] + '"', svg ) ]


def test_a_two_way_arrow_has_a_head_at_each_end_and_a_one_way_arrow_at_one():
    one, two = two_way_chart( False ), two_way_chart( True )
    points   = lay_out( two, STYLE )[ 0 ][ "arrows" ][ 0 ][ "points" ]
    assert heads_of( one ) == [ points[ -1 ] ] and heads_of( two ) == [ points[ -1 ], points[ 0 ] ]


def test_a_two_way_line_stops_a_head_short_of_both_ends():
    svg    = draw( two_way_chart( True ), times_of( two_way_chart( True ) ), 1 )
    points = lay_out( two_way_chart( True ), STYLE )[ 0 ][ "arrows" ][ 0 ][ "points" ]
    start, end = [ tuple( map( float, pair.split( "," ) ) ) for pair in re.search( r'<path d="M([\d.]+,[\d.]+) L([\d.]+,[\d.]+)"', svg ).groups() ]
    assert points[ 0 ][ 0 ] + STYLE[ "arrow" ][ "head" ] == pytest.approx( start[ 0 ] ) and points[ -1 ][ 0 ] - STYLE[ "arrow" ][ "head" ] == pytest.approx( end[ 0 ] )


def test_a_two_way_arrow_that_bends_keeps_its_first_bend_clear_of_the_head():
    data  = two_way_chart( True, second=3, row=3 )
    svg   = draw( data, times_of( data ), 1 )
    assert len( heads_of( data ) ) == 2 and "Q" in svg and draw( two_way_chart( True, second=3, row=3 ), times_of( data ), 1 ) == svg


def test_a_trace_lights_a_two_way_arrow_either_way_and_a_one_way_arrow_only_forward():
    for route, two, lit in ( ( [ "a", "b" ], False, True ), ( [ "b", "a" ], False, False ), ( [ "b", "a" ], True, True ), ( [ "a", "b" ], True, True ) ):
        data = two_way_chart( two, route )
        assert ( "a-b" in look( data, 3 )[ "lit" ] ) == lit, ( route, two )


def status_chart( status="built, switched off" ):
    """One box with a status, and a second box joined to it by an arrow with one too."""
    data = chart( { "a": { "one": at( 1, label="Zq", kind="process", status=status ) }, "b": { "one": at( 3, 3, label="Zq" ) } }, [ scene( "still", "ab" ) ], arrows={ "one": [ ( "a", "b", None ) ] } )
    data[ "arrows" ][ "one" ][ 0 ][ "status" ] = "planned"
    return data


def test_a_status_draws_a_dashed_outline_and_a_tag_on_the_top_edge_of_its_box():
    data = status_chart()
    svg  = ElementTree.fromstring( draw( data, times_of( data ), 1 ) )
    a, b = ( next( group for group in svg.findall( "{*}g" ) if group.get( "data-element" ) == name ) for name in "ab" )
    box  = settled_box( data, 0, "a" )
    look = STYLE[ "status" ]
    tag  = look[ "tags" ][ "built, switched off" ]
    rects = a.findall( "{*}rect" )
    assert rects[ 0 ].get( "stroke-dasharray" ) == look[ "dash" ] and b.find( "{*}rect" ).get( "stroke-dasharray" ) is None
    words = lambda group: [ text.text for text in group.iter( "{http://www.w3.org/2000/svg}text" ) ]
    assert words( a ) == [ "Zq", "built, switched off" ] and words( b ) == [ "Zq" ]
    pill = rects[ 1 ]
    assert float( pill.get( "y" ) ) + look[ "height" ] / 2 == pytest.approx( box[ 1 ], abs=0.01 ) and float( pill.get( "x" ) ) + float( pill.get( "width" ) ) / 2 == pytest.approx( ( box[ 0 ] + box[ 2 ] ) / 2, abs=0.01 )
    assert float( pill.get( "width" ) ) == pytest.approx( measure_text( "built, switched off", look[ "size" ], FONT ) + 2 * look[ "pad" ], abs=0.01 )
    assert ( pill.get( "fill" ), pill.get( "stroke" ) ) == ( tag[ "fill" ], tag[ "stroke" ] ) and list( a.iter( "{http://www.w3.org/2000/svg}text" ) )[ 1 ].get( "fill" ) == tag[ "text" ]


def test_a_status_on_an_arrow_dashes_its_line_and_puts_the_tag_on_its_longest_run():
    data   = status_chart()
    svg    = ElementTree.fromstring( draw( data, times_of( data ), 1 ) )
    arrow  = next( group for group in svg.findall( "{*}g" ) if group.get( "data-arrow" ) )
    points = lay_out( data, STYLE )[ 0 ][ "arrows" ][ 0 ][ "points" ]
    runs   = list( itertools.pairwise( points ) )
    one, other = max( runs, key=lambda run: math.dist( *run ) )
    pill   = arrow.find( "{*}rect" )
    assert len( runs ) > 1 and arrow.find( "{*}path" ).get( "stroke-dasharray" ) == STYLE[ "status" ][ "dash" ]
    assert [ text.text for text in arrow.findall( "{*}text" ) ] == [ "planned" ]
    assert ( float( pill.get( "x" ) ) + float( pill.get( "width" ) ) / 2, float( pill.get( "y" ) ) + STYLE[ "status" ][ "height" ] / 2 ) == pytest.approx( ( ( one[ 0 ] + other[ 0 ] ) / 2, ( one[ 1 ] + other[ 1 ] ) / 2 ), abs=0.01 )


def test_an_arrows_status_tag_never_touches_its_label():
    for label in ( "asks", "may this run?" ):
        data = chart( { "a": { "one": at( 1, label="A" ) }, "b": { "one": at( 4, label="B" ) } }, [ scene( "still", "ab" ) ], arrows={ "one": [ ( "a", "b", label ) ] } )
        data[ "arrows" ][ "one" ][ 0 ][ "status" ] = "planned"
        arrow = lay_out( data, STYLE )[ 0 ][ "arrows" ][ 0 ]
        svg   = ElementTree.fromstring( draw( data, times_of( data ), 1 ) )
        pill  = next( group for group in svg.findall( "{*}g" ) if group.get( "data-arrow" ) ).find( "{*}rect" )
        tag   = ( float( pill.get( "x" ) ), float( pill.get( "y" ) ), float( pill.get( "x" ) ) + float( pill.get( "width" ) ), float( pill.get( "y" ) ) + float( pill.get( "height" ) ) )
        words = layout.surround( arrow[ "middle" ], measure_text( label, STYLE[ "arrow" ][ "size" ], FONT ), STYLE[ "arrow" ][ "size" ] )
        assert not layout.meets( tag, words ), ( label, tag, words )


def test_an_arrows_status_tag_keeps_clear_of_the_boxes_it_is_given():
    arrow = { "data": { "name": "n", "from": "a", "to": "b", "status": "planned" }, "points": [ ( 0, 0 ), ( 400, 0 ) ], "middle": None }
    def pill_of( boxes ):
        rect = ElementTree.fromstring( "<g xmlns='http://www.w3.org/2000/svg'>" + draw_module._draw_arrow( arrow, 1, 0, STYLE, boxes ) + "</g>" ).findall( ".//{*}rect" )[ 0 ]
        return float( rect.get( "x" ) ), float( rect.get( "x" ) ) + float( rect.get( "width" ) )
    free, blocked = pill_of( [] ), pill_of( [ ( 150, -30, 250, 30 ) ] )
    assert free[ 0 ] < 200 < free[ 1 ] and not ( blocked[ 0 ] < 250 and 150 < blocked[ 1 ] )


def test_a_stores_label_sits_lower_than_a_services_by_the_height_of_its_lid():
    def label_y( kind ):
        data = chart( { "a": { "one": at( 1, 1, label="Zq", kind=kind ) } }, [ scene( "still", "a" ) ] )
        text = ElementTree.fromstring( draw( data, times_of( data ), 1 ) ).find( ".//{*}g[@data-element='a']//{*}text" )
        return float( text.get( "y" ) ) if text.get( "y" ) is not None else float( text.find( "{*}tspan" ).get( "y" ) )
    box = lay_out( chart( { "a": { "one": at( 1, 1, label="Zq", kind="store" ) } }, [ scene( "still", "a" ) ] ), STYLE )[ 0 ][ "elements" ][ "a" ][ "box" ]
    assert label_y( "store" ) - label_y( "service" ) == pytest.approx( min( ( box[ 3 ] - box[ 1 ] ) * draw_module.CYLINDER_RIM, ( box[ 2 ] - box[ 0 ] ) / 4 ), abs=0.01 )


def test_a_tag_tries_the_places_along_its_run_in_the_order_of_the_style_constant():
    run      = [ ( 0, 0 ), ( 1000, 0 ) ]
    expected = ( 500, 250, 750, 350, 650, 150, 850 )   # the order is written out here, so a swap in the constant is seen
    taken    = []
    for place in expected:
        spot = draw_module._find_tag_spot( run, ( 10, 10 ), taken )
        assert spot == ( place, 0 )
        taken.append( ( place - 5, -5, place + 5, 5 ) )
    assert draw_module.TAG_PARTS == tuple( place / 1000 for place in expected )


def pill_of( data, moment ):
    """The status tag's box, from the one pill in the picture at the moment."""
    pill = next( rect for rect in ElementTree.fromstring( draw( data, times_of( data ), moment ) ).iter( "{http://www.w3.org/2000/svg}rect" ) if float( rect.get( "rx", 0 ) ) == STYLE[ "status" ][ "height" ] / 2 )
    return ( float( pill.get( "x" ) ), float( pill.get( "y" ) ), float( pill.get( "x" ) ) + float( pill.get( "width" ) ), float( pill.get( "y" ) ) + float( pill.get( "height" ) ) )


def tagged_chart( state_of_c, group=False ):
    """A tagged arrow down column 1 and a tall box beside its middle, in each state of the box."""
    places   = { "a": { state: at( 1, 1, label="A" ) for state in state_of_c }, "b": { state: at( 1, 5, label="B" ) for state in state_of_c }, "c": state_of_c }
    if group: places[ "g" ] = { state: at( 1, 1, label="G", kind="group", width=3, height=5 ) for state in state_of_c }
    scenes   = [ scene( "still" if number == 0 else "morph", "abc" + ( "g" if group else "" ), state=state ) for number, state in enumerate( state_of_c ) ]
    data     = chart( places, scenes, arrows={ state: [ ( "a", "b", None ) ] for state in state_of_c }, columns=14, rows=5 )
    for entries in data[ "arrows" ].values(): entries[ 0 ][ "status" ] = "built, switched off"
    return data


def test_draw_gives_every_tag_the_boxes_of_the_picture_to_keep_clear_of():
    data = tagged_chart( { "one": at( 2, 2, label="C", height=2 ) } )
    side = lay_out( data, STYLE )[ 0 ][ "elements" ][ "c" ][ "box" ]
    tag  = pill_of( data, 1 )
    assert not layout.meets( tag, side ) and tag[ 1 ] > side[ 3 ]


def test_a_group_around_the_arrow_is_not_a_box_for_its_tag_to_keep_clear_of():
    data = tagged_chart( { "one": at( 2, 2, label="C", height=2 ) }, group=True )
    side = lay_out( data, STYLE )[ 0 ][ "elements" ][ "c" ][ "box" ]
    tag  = pill_of( data, 1 )
    assert not layout.meets( tag, side ) and tag[ 1 ] > side[ 3 ]


def test_a_tag_keeps_clear_of_the_boxes_where_a_morph_leaves_them_and_not_where_it_found_them():
    data  = tagged_chart( { "one": at( 2, 2, label="C", height=2 ), "two": at( 10, 2, label="C", height=2 ) } )
    run   = lay_out( data, STYLE )[ 1 ][ "arrows" ][ 0 ][ "points" ]
    tag   = pill_of( data, 7 )   # the second scene begins at 4 s and its move takes 1.6 s
    assert ( tag[ 1 ] + tag[ 3 ] ) / 2 == pytest.approx( ( run[ 0 ][ 1 ] + run[ -1 ][ 1 ] ) / 2 )


def test_an_arrows_status_tag_stays_on_the_middle_of_its_run_when_nothing_is_in_the_way():
    spot = draw_module._find_tag_spot( [ ( 0, 0 ), ( 100, 0 ), ( 100, 40 ) ], ( 50, 30 ), [] )
    assert spot == ( 50, 0 )
    assert draw_module._find_tag_spot( [ ( 0, 0 ), ( 100, 0 ) ], ( 50, 30 ), [ ( 40, -20, 60, 20 ) ] ) == ( 15, 0 )
    assert draw_module._find_tag_spot( [ ( 0, 0 ), ( 100, 0 ) ], ( 50, 30 ), [ ( -10, -20, 110, 20 ) ] ) == ( 50, 0 )


def test_a_lit_box_keeps_its_status_tag_on_top():
    data = chart( { "a": { "one": at( 1, label="Zq", kind="process", status="planned" ) } }, [ scene( "still", "a", lines=( ( "a", ), ) ) ] )
    svg  = draw( data, times_of( data ), 2 )
    assert svg.index( "data-lit" ) < svg.index( ">planned<" )


def test_the_embedded_font_holds_the_characters_of_a_status_only_when_one_is_used():
    def letters( data ):
        face = base64.b64decode( re.search( r"base64,([^)]+)\)", draw( data, times_of( data ), 1 ) ).group( 1 ) )
        return TTFont( io.BytesIO( face ) ).getBestCmap()
    plain = chart( { "a": { "one": at( 1, label="Zq" ) } }, [ scene( "still", "a" ) ] )
    with_status = chart( { "a": { "one": at( 1, label="Zq", status="built, switched off" ) } }, [ scene( "still", "a" ) ] )
    assert ord( "w" ) not in letters( plain ) and ord( "," ) not in letters( plain )
    assert ord( "w" ) in letters( with_status ) and ord( "," ) in letters( with_status )


def canvas_chart( captions=True, width=2400, height=1800 ):
    """A chart of 2 by 2 boxes on a canvas of the given size, with a trace so its note shows."""
    data = chart( { "a": { "one": at( 1, 1, label="A" ) }, "d": { "one": at( 2, 2, label="D" ) } }, [ scene( "trace", "ad", route=[ "a", "d" ], lines=( ( "a", "d" ), ) ) ], columns=2, rows=2 )
    data[ "grid" ][ "canvas" ] = { "width": width, "height": height, **( {} if captions else { "captions": False } ) }
    return data


def test_the_frame_is_the_picture_without_a_canvas_and_the_canvas_fitted_to_it_with_one():
    assert layout.find_frame( {} ) == { "width": 1920, "height": 1080, "reserve": 216, "captions": True, "view": ( 0, 0, 1920, 1080 ) }
    kept = layout.find_frame( canvas_chart()[ "grid" ] )
    free = layout.find_frame( canvas_chart( captions=False )[ "grid" ] )
    assert ( kept[ "width" ], kept[ "height" ], kept[ "reserve" ] ) == ( 2400, 1800, 0 ) and kept[ "view" ] == pytest.approx( ( -800, 0, 4000, 2250 ) )
    assert free[ "view" ] == pytest.approx( ( -400, 0, 3200, 1800 ) )


def test_a_canvas_draws_in_its_own_size_and_the_view_fills_the_frame():
    data = canvas_chart()
    svg  = draw( data, times_of( data ), 1 )
    assert 'viewBox="-800 0 4000 2250" width="1920" height="1080"' in svg
    assert f'<rect x="-800" y="0" width="4000" height="2250" fill="{STYLE[ "background" ]}"/>' in svg
    assert 'viewBox="0 0 1920 1080"' in draw( chart( { "a": { "one": at( 1 ) } }, [ scene( "still", "a" ) ] ), times_of( data ), 1 )


def test_a_canvas_with_captions_ends_above_them_in_the_frame_and_without_them_fills_the_frame():
    for captions, room in ( ( True, HEIGHT - CAPTION_HEIGHT ), ( False, HEIGHT ) ):
        data  = canvas_chart( captions )
        frame = layout.find_frame( data[ "grid" ] )
        scale = WIDTH / frame[ "view" ][ 2 ]
        low   = max( element[ "box" ][ 3 ] for element in lay_out( data, STYLE )[ 0 ][ "elements" ].values() )
        assert low <= frame[ "height" ] and ( low - frame[ "view" ][ 1 ] ) * scale <= room
        assert frame[ "height" ] * scale == pytest.approx( room )


def test_a_canvas_wider_than_the_frame_is_scaled_to_its_width_and_its_cells_are_cut_from_its_width():
    data  = canvas_chart( captions=False, width=6000, height=1000 )
    frame = layout.find_frame( data[ "grid" ] )
    assert frame[ "view" ] == pytest.approx( ( 0, 0, 6000, 3375 ) )
    wide = canvas_chart( width=2400 )
    wide[ "grid" ][ "columns" ] = 12
    grid = layout._measure_grid( wide[ "grid" ], STYLE )
    assert ( grid[ "column" ], grid[ "left" ] ) == ( 193, 42 )   # ( 2400 - 2 * 40 ) // 12, and the rest shared by both sides


def test_a_canvas_grid_uses_the_whole_canvas_and_the_note_sits_at_the_bottom_of_it():
    data  = canvas_chart( captions=False )
    grid  = layout._measure_grid( data[ "grid" ], STYLE )
    svg   = ElementTree.fromstring( draw( data, times_of( data ), 1 ) )
    note  = next( text for text in svg.iter( "{http://www.w3.org/2000/svg}text" ) if text.text == NOTE )
    assert grid[ "left" ] + grid[ "column" ] * grid[ "columns" ] <= 2400 and grid[ "top" ] + grid[ "row" ] * grid[ "rows" ] > HEIGHT
    assert float( note.get( "x" ) ) == 1200 and float( note.get( "y" ) ) > 1700 and float( note.get( "y" ) ) < 1800


def test_an_arrow_label_may_not_cross_the_edge_of_the_canvas_but_may_pass_the_frames():
    data = canvas_chart( captions=False, width=6000, height=1800 )
    data[ "grid" ].update( columns=4, rows=2 )
    data[ "elements" ][ "d" ][ "one" ].update( column=4, row=1 )
    data[ "arrows" ][ "one" ] = [ { "name": "a-d", "from": "a", "to": "d", "label": "across the wide canvas" } ]
    label = lay_out( data, STYLE )[ 0 ][ "arrows" ][ 0 ][ "middle" ]
    assert label is not None and WIDTH < label[ 0 ] < 6000


def camera_chart( **more ):
    """Three boxes far apart, and two scenes: one shows all, the second frames the last."""
    data = chart( { "a": { "one": at( 1, 1, label="A" ) }, "b": { "one": at( 4, 2, label="B" ) }, "c": { "one": at( 8, 4, label="C" ) } },
                  [ scene( "still", "abc", state="one" ), { **scene( "still", "abc", state="one" ), "name": "second", "view": [ "c" ] } ], **more )
    return data


def view_of( svg ):
    """The four numbers of the picture's viewBox."""
    return tuple( float( number ) for number in re.search( r'viewBox="([^"]+)"', svg ).group( 1 ).split() )


def test_a_scene_with_a_view_frames_its_elements_with_the_margin_above_the_captions():
    data  = camera_chart()
    svg   = draw( data, times_of( data ), 5.5 )   # long after the glide of the second scene, which begins at 4 s
    left, top, width, height = view_of( svg )
    box   = lay_out( data, STYLE )[ 1 ][ "elements" ][ "c" ][ "box" ]
    margin, room = STYLE[ "camera" ][ "margin" ], HEIGHT - CAPTION_HEIGHT
    scale = min( WIDTH / ( box[ 2 ] - box[ 0 ] + 2 * margin ), room / ( box[ 3 ] - box[ 1 ] + 2 * margin ) )
    assert width / height == pytest.approx( WIDTH / HEIGHT ) and width == pytest.approx( WIDTH / scale )
    assert ( box[ 0 ] - margin >= left - 0.01 and box[ 2 ] <= left + width + 0.01 )   # the margin on the right is cut off by the edge
    assert ( box[ 1 ] - margin >= top - 0.01 and box[ 3 ] + margin <= top + room / scale + 0.01 )
    assert left + width == pytest.approx( WIDTH )   # centred it would pass the right edge of the drawing, so it is moved in as far as the edge
    assert ( top + room / scale / 2 ) == pytest.approx( ( box[ 1 ] + box[ 3 ] ) / 2 )


def test_the_view_of_a_scene_is_pinned_to_numbers_written_out_here():
    data = camera_chart()
    box  = lay_out( data, STYLE )[ 1 ][ "elements" ][ "c" ][ "box" ]
    assert box == ( 1672.0, 636.0, 1858.0, 782.0 )   # so the frame is 346 by 306: the height limits the scale, 864 / 306, to 2.82
    assert view_of( draw( data, times_of( data ), 6 ) ) == ( 1240.0, 556.0, 680.0, 382.5 )   # the box and 80 on each side, in 864 of the 1080 pixels; centred it would start at 1425 and pass the edge


def test_the_camera_glides_from_the_view_before_to_the_new_one_in_the_style_glide_time():
    data   = camera_chart()
    times  = times_of( data )
    start, glide = times[ 1 ][ "start" ], STYLE[ "camera" ][ "glide" ]
    before = view_of( draw( data, times, start - 0.01 ) )
    first  = view_of( draw( data, times, start ) )
    middle = view_of( draw( data, times, start + glide / 2 ) )
    after  = view_of( draw( data, times, start + glide ) )
    assert before == first == ( 0, 0, 1920, 1080 ) and after != first
    assert middle == pytest.approx( tuple( ( one + two ) / 2 for one, two in zip( first, after, strict=True ) ), abs=0.01 )
    quarter = view_of( draw( data, times, start + glide / 4 ) )
    assert quarter == pytest.approx( tuple( one + ( two - one ) * 0.15625 for one, two in zip( first, after, strict=True ) ), abs=0.01 )   # 3 * 0.25 ** 2 - 2 * 0.25 ** 3
    assert view_of( draw( data, times, start + glide / 2 ) ) == middle and view_of( draw( data, times, start + 3 ) ) == after


def test_scenes_with_no_view_show_the_whole_drawing_and_a_first_scene_starts_on_its_own_view():
    plain = camera_chart()
    del plain[ "scenes" ][ 1 ][ "view" ]
    assert { view_of( draw( plain, times_of( plain ), moment ) ) for moment in ( 0, 3, 4, 4.5, 7 ) } == { ( 0, 0, 1920, 1080 ) }
    first = camera_chart()
    first[ "scenes" ][ 0 ][ "view" ] = [ "a" ]
    assert view_of( draw( first, times_of( first ), 0 ) ) == view_of( draw( first, times_of( first ), 1 ) ) != ( 0, 0, 1920, 1080 )


def test_a_view_on_a_canvas_without_captions_uses_the_whole_frame_height():
    data = camera_chart()
    data[ "grid" ][ "canvas" ] = { "width": 3200, "height": 1800, "captions": False }
    box  = lay_out( data, STYLE )[ 1 ][ "elements" ][ "c" ][ "box" ]
    left, top, width, height = view_of( draw( data, times_of( data ), 6 ) )
    assert ( top + height / 2 ) == pytest.approx( ( box[ 1 ] + box[ 3 ] ) / 2 )

def dot_chart( route=( "a", "b", "c" ), dot=True, two_way=False, second=( 5, 3 ) ):
    """A trace along two arrows, the second of which bends when its end is off the first row."""
    data = chart( { "a": { "one": at( 1, 1, label="A" ) }, "b": { "one": at( 5, 1, label="B" ) }, "c": { "one": at( *second, label="C" ) } },
                  [ scene( "trace", "abc", route=list( route ), lines=( ( "a", ), ( "b", ), ( "c", ) ), **( { "dot": True } if dot else {} ) ) ], arrows={ "one": [ ( "a", "b", None ), ( "b", "c", None ) ] } )
    if two_way: data[ "arrows" ][ "one" ][ 0 ][ "two_way" ] = True
    return data


def dots_at( data, moment ):
    """The ( progress, x, y, opacity ) of every dot in the picture at the moment."""
    return [ tuple( float( part ) for part in found ) for found in re.findall( r'<circle data-dot="([^"]+)" cx="([^"]+)" cy="([^"]+)"[^>]*opacity="([^"]+)"', draw( data, times_of( data ), moment ) ) ]


def test_a_dot_runs_along_the_lit_arrow_from_its_start_to_its_end_in_the_time_of_the_step():
    data   = dot_chart()
    points = lay_out( data, STYLE )[ 0 ][ "arrows" ][ 0 ][ "points" ]
    for moment, part in ( ( 5, 0.25 ), ( 6, 0.5 ), ( 7, 0.75 ) ):   # the step from a to b is the second line, 4 s to 8 s
        found = dots_at( data, moment )
        assert len( found ) == 1 and found[ 0 ][ 0 ] == pytest.approx( part )
        assert found[ 0 ][ 1:3 ] == pytest.approx( ( points[ 0 ][ 0 ] + part * ( points[ -1 ][ 0 ] - points[ 0 ][ 0 ] ), points[ 0 ][ 1 ] ), abs=0.01 )
    assert dots_at( data, 2 ) == [] and dots_at( data, 3.99 ) == []


def test_a_dot_goes_at_one_speed_round_a_bend():
    data   = dot_chart( second=( 7, 3 ) )
    data[ "arrows" ][ "one" ][ 1 ] = { "name": "bend", "from": "b", "to": "c" }
    points = lay_out( data, STYLE )[ 0 ][ "arrows" ][ 1 ][ "points" ]
    legs   = [ abs( one[ 0 ] - other[ 0 ] ) + abs( one[ 1 ] - other[ 1 ] ) for one, other in itertools.pairwise( points ) ]
    assert len( points ) >= 3
    found  = dots_at( data, 10 )[ 0 ]   # half way through the step from b to c, which runs 8 s to 12 s
    gone, spot = sum( legs ) / 2, None
    for ( one, other ), leg in zip( itertools.pairwise( points ), legs, strict=True ):
        if gone <= leg: spot = ( one[ 0 ] + ( other[ 0 ] - one[ 0 ] ) * gone / leg, one[ 1 ] + ( other[ 1 ] - one[ 1 ] ) * gone / leg ); break
        gone -= leg
    assert found[ 1:3 ] == pytest.approx( spot, abs=0.01 )


def test_a_dot_runs_back_along_a_two_way_arrow_when_the_trace_goes_the_other_way():
    data   = dot_chart( route=( "b", "a", "c" ), two_way=True )
    points = lay_out( data, STYLE )[ 0 ][ "arrows" ][ 0 ][ "points" ]
    found  = dots_at( data, 6.5 )   # the step from b to a runs from 6 s to 8 s
    assert len( found ) == 1 and found[ 0 ][ 0 ] == pytest.approx( 0.25 )
    assert found[ 0 ][ 1 ] == pytest.approx( points[ -1 ][ 0 ] - 0.25 * ( points[ -1 ][ 0 ] - points[ 0 ][ 0 ] ), abs=0.01 )


def test_the_dot_has_the_radius_and_colours_of_the_style_file():
    data = dot_chart()
    root = ElementTree.fromstring( draw( data, times_of( data ), 6 ) )
    dot  = next( circle for circle in root.iter( "{http://www.w3.org/2000/svg}circle" ) if circle.get( "data-dot" ) )
    assert STYLE[ "dot" ] == { "radius": 11, "fill": "#059669", "stroke": "#FFFFFF" }
    assert ( dot.get( "r" ), dot.get( "fill" ), dot.get( "stroke" ) ) == ( "11", "#059669", "#FFFFFF" )


def test_a_repeated_point_on_a_line_does_not_stop_the_dot_where_it_starts_or_ends():
    assert draw_module._find_dot( [ ( 0, 0 ), ( 0, 0 ), ( 100, 0 ) ], 0, False ) == ( 0, 0 )
    assert draw_module._find_dot( [ ( 0, 0 ), ( 100, 0 ), ( 100, 0 ), ( 100, 100 ) ], 0.75, False ) == ( 100, 50 )
    assert draw_module._find_dot( [ ( 0, 0 ), ( 100, 0 ), ( 100, 0 ), ( 100, 100 ) ], 0.75, True ) == ( 50, 0 )
    assert draw_module._find_dot( [ ( 0, 0 ), ( 100, 0 ), ( 100, 100 ) ], 1, False ) == ( 100, 100 )


def test_the_dot_is_as_bright_as_its_arrow_is_lit_and_only_a_scene_with_a_dot_has_one():
    data = dot_chart()
    root = ElementTree.fromstring( draw( data, times_of( data ), 4.05 ) )
    lit  = float( root.find( ".//{*}g[@data-arrow='a-b']/{*}g[@data-lit]" ).get( "data-lit" ) )
    assert 0 < lit < 1 and dots_at( data, 4.05 )[ 0 ][ 3 ] == pytest.approx( lit, abs=0.01 )
    plain = dot_chart( dot=False )
    assert all( dots_at( plain, moment ) == [] for moment in ( 5, 6, 7, 9, 10 ) )

def dim_chart( dim=True, motion="still", route=None ):
    """Three boxes in a frame, two arrows, and one scene whose lines name a, b and c in turn."""
    names = { "a": at( 1, 1, label="A" ), "b": at( 5, 1, label="B" ), "c": at( 5, 3, label="C" ), "g": at( 1, 1, label="G", kind="group", width=6, height=3 ) }
    extra = { "dim": True } if dim else {}
    if route: extra[ "route" ] = route
    data  = chart( { name: { "one": place } for name, place in names.items() }, [ scene( motion, "abcg", lines=( ( "a", ), ( "b", ), ( "c", ) ), **extra ) ],
                   arrows={ "one": [ ( "a", "b", None ), ( "b", "c", None ) ] } )
    return data


def opacities_at( data, moment ):
    """The opacity of every element and arrow of the picture at the moment, by name."""
    root = ElementTree.fromstring( draw( data, times_of( data ), moment ) )
    return { group.get( "data-element" ) or group.get( "data-arrow" ): float( group.get( "opacity" ) ) for group in root.findall( "{*}g" ) if group.get( "opacity" ) is not None }


def test_a_scene_that_dims_fades_what_its_line_does_not_name_to_the_style_opacity():
    floor = STYLE[ "dim" ][ "opacity" ]
    seen  = opacities_at( dim_chart(), 2 )   # the first line, which names a, is spoken from 0 s to 4 s
    assert ( seen[ "a" ], seen[ "b" ], seen[ "c" ] ) == ( 1, floor, floor ) and seen[ "g" ] == 1
    assert seen[ "a-b" ] == floor and seen[ "b-c" ] == floor
    assert opacities_at( dim_chart(), 6 ) [ "b" ] == 1 and opacities_at( dim_chart(), 6 )[ "a" ] == floor


def test_nothing_is_dimmed_as_a_scene_starts_or_ends_and_the_fade_follows_the_light():
    floor = STYLE[ "dim" ][ "opacity" ]
    assert set( opacities_at( dim_chart(), 0 ).values() ) == { 1 } and set( opacities_at( dim_chart(), 12 ).values() ) == { 1 }
    ramp  = opacities_at( dim_chart(), 0.075 )   # the light of the first line is half way up
    assert ramp[ "a" ] == pytest.approx( 1 - ( 1 - floor ) * 0.5 * ( 1 - 0.5 ), abs=0.01 )   # lit by half, with half of the dimming in force
    assert ramp[ "b" ] == pytest.approx( 1 - ( 1 - floor ) * 0.5, abs=0.01 ) and floor < ramp[ "b" ] < ramp[ "a" ] < 1


def test_a_scene_without_dim_draws_every_element_at_full_opacity():
    plain = dim_chart( dim=False )
    assert all( set( opacities_at( plain, moment ).values() ) == { 1 } for moment in ( 0, 2, 6, 10 ) )


def test_a_trace_that_dims_keeps_both_ends_of_the_step_and_its_arrow_and_fades_the_rest():
    floor = STYLE[ "dim" ][ "opacity" ]
    data  = dim_chart( motion="trace", route=[ "a", "b", "c" ] )
    seen  = opacities_at( data, 6 )   # the step from a to b runs from 4 s to 8 s
    assert ( seen[ "a" ], seen[ "b" ], seen[ "a-b" ] ) == ( 1, 1, 1 )
    assert ( seen[ "c" ], seen[ "b-c" ] ) == ( floor, floor ) and seen[ "g" ] == 1


def test_the_embedded_font_holds_every_character_of_the_detail_lines():
    data = chart( { "a": { "one": at( 1, label="Gate", kind="service", width=2, height=2, detail=[ "zq" ] ) } }, [ scene( "still", "a" ) ] )
    face = base64.b64decode( re.search( r"base64,([^)]+)\)", draw( data, times_of( data ), 1 ) ).group( 1 ) )
    cmap = TTFont( io.BytesIO( face ) ).getBestCmap()
    assert ord( "z" ) in cmap and ord( "q" ) in cmap


def test_a_box_with_detail_keeps_its_label_box_around_both():
    data  = chart( { "a": { "one": at( 1, label="Gate", kind="service", height=2, detail=[ "x" ] ) }, "b": { "one": at( 3, label="Gate", kind="service", height=2 ) } },
                   [ scene( "still", [ "a", "b" ] ) ] )
    laid  = lay_out( data, STYLE )[ 0 ][ "elements" ]
    plain = laid[ "b" ][ "label_box" ]
    both  = laid[ "a" ][ "label_box" ]
    assert both[ 3 ] - both[ 1 ] > plain[ 3 ] - plain[ 1 ] and "detail" not in laid[ "b" ]
    assert laid[ "a" ][ "detail" ][ "label_dy" ] < 0 < laid[ "a" ][ "detail" ][ "dy" ]


def test_the_label_and_detail_block_is_laid_out_to_the_pixel():
    """A label and two detail lines, with the gap of 8 between them, make a block of 109.48."""
    data   = chart( { "a": { "one": at( 1, label="Gate", kind="service", height=2, detail=[ "one", "two" ] ) } }, [ scene( "still", "a" ) ] )
    placed = lay_out( data, STYLE )[ 0 ][ "elements" ][ "a" ]
    _, top, _, bottom = placed[ "label_box" ]
    assert STYLE[ "font" ][ "line_height" ] == 1.18 and STYLE[ "detail" ] == { "size": 26, "gap": 8 }
    assert bottom - top == pytest.approx( 109.48 )
    assert placed[ "detail" ][ "label_dy" ] == pytest.approx( -34.68 ) and placed[ "detail" ][ "dy" ] == pytest.approx( 24.06 )


def test_the_label_box_is_as_wide_as_the_widest_detail_line_when_that_is_wider_than_the_label():
    data   = chart( { "a": { "one": at( 1, label="Go", kind="service", width=2, height=2, detail=[ "short", "the widest of the detail lines" ] ) } }, [ scene( "still", "a" ) ] )
    left, _, right, _ = lay_out( data, STYLE )[ 0 ][ "elements" ][ "a" ][ "label_box" ]
    assert right - left == pytest.approx( measure_text( "the widest of the detail lines", STYLE[ "detail" ][ "size" ], FONT ) )
    assert right - left > measure_text( "Go", 34, FONT )


def test_a_detail_line_too_wide_or_too_many_for_the_box_is_refused_naming_the_element():
    wide = chart( { "a": { "one": at( 1, label="Gate", kind="service", detail=[ "a very long line of detail that cannot fit" ] ) } }, [ scene( "still", "a" ) ] )
    with pytest.raises( ScriptError, match = "the detail line 'a very long line of detail that cannot fit' of 'Gate' does not fit its box: it is too wide" ): draw( wide, times_of( wide ), 1 )
    tall = chart( { "a": { "one": at( 1, label="Gate", kind="service", detail=[ "one", "two", "three", "four", "five" ] ) } }, [ scene( "still", "a" ) ] )
    with pytest.raises( ScriptError, match = "the label 'Gate' and its detail do not fit its box: together they are too high" ): draw( tall, times_of( tall ), 1 )


def test_a_lit_box_writes_its_detail_in_the_lit_colour():
    data = chart( { "a": { "one": at( 1, label="Gate", kind="service", width=2, height=2, detail=[ "one line" ] ) } }, [ scene( "still", "a", lines=( ( "a", ), ) ) ] )
    svg  = draw( data, times_of( data ), 2 )
    lit  = svg.split( "data-lit" )[ 1 ]
    assert lit.count( f'fill="{STYLE[ "lit" ][ "text" ]}"' ) == 2


def test_a_label_keeps_its_distance_from_the_top_and_bottom_of_its_box():
    data = chart( { "a": { "one": at( 1, label="I" ) } }, [ scene( "still", "a" ) ] )
    box  = settled_box( data, 0, "a" )
    for space, fits in ( ( 7, False ), ( 9, True ) ):
        style = copy.deepcopy( STYLE )
        style[ "kinds" ][ "cell" ][ "size" ] = ( box[ 3 ] - box[ 1 ] - 2 * space ) / style[ "font" ][ "line_height" ]
        if fits: lay_out( data, style )
        else:
            with pytest.raises( ScriptError, match="the label 'I' does not fit its box: its 1 line is too high" ): lay_out( data, style )


def test_a_persons_label_leaves_room_for_the_figure():
    def lay( kind, space ):
        """Lay out a label that leaves so much of its box free, the figure not counted."""
        data  = chart( { "a": { "one": at( 1, label="Alexandra", kind=kind, width=2 ) } }, [ scene( "still", "a" ) ] )
        box   = settled_box( data, 0, "a" )
        style = copy.deepcopy( STYLE )
        style[ "kinds" ][ kind ][ "size" ] = ( box[ 2 ] - box[ 0 ] - 2 * style[ "spacing" ][ "padding" ] - space ) / measure_text( "Alexandra", 1, FONT )
        return lay_out( data, style )[ 0 ][ "elements" ][ "a" ], measure_text( "Alexandra", style[ "kinds" ][ kind ][ "size" ], FONT )

    icon = STYLE[ "kinds" ][ "person" ][ "icon" ]
    lay( "section", icon )
    with pytest.raises( ScriptError, match="a word of it is too wide" ): lay( "person", icon )
    element, width = lay( "person", 2 * icon )
    assert element[ "label_box" ][ 2 ] - element[ "label_box" ][ 0 ] > width + icon


def test_an_arrows_label_the_font_cannot_write_is_refused():
    data = chart( { "a": { "one": at( 1 ) }, "b": { "one": at( 5 ) } }, [ scene( "still", "ab" ) ], { "one": [ ( "a", "b", "go 🚀" ) ] } )
    with pytest.raises( ScriptError, match="scene 'still-one': 'go 🚀' has '🚀', which the charts' font does not have" ): lay_out( data, STYLE )


def test_a_groups_label_is_in_its_first_row_and_nothing_may_cover_it():
    group = at( 1, label="The plan", kind="group", width=3, height=2 )
    data  = chart( { "g": { "one": group }, "a": { "one": at( 2, 2 ) } }, [ scene( "still", "ga" ) ] )
    box   = lay_out( data, STYLE )[ 0 ][ "elements" ][ "g" ]
    assert box[ "label_box" ][ 3 ] < settled_box( data, 0, "a" )[ 1 ]
    data[ "elements" ][ "a" ][ "one" ][ "row" ] = 1
    with pytest.raises( ScriptError, match="scene 'still-one': the label of 'g' is under 'a'" ): lay_out( data, STYLE )


def test_groups_lie_at_the_back_the_largest_first():
    data = chart( { "a": { "one": at( 2, 3 ) }, "small": { "one": at( 2, 2, kind="group", width=2, height=2 ) }, "large": { "one": at( 1, kind="group", width=4, height=3 ) } },
                  [ scene( "still", [ "a", "small", "large" ] ) ] )
    assert list( look( data, 1 )[ "elements" ] ) == [ "large", "small", "a" ]


def test_two_groups_one_below_the_other_stand_clearly_apart_and_the_margins_are_even():
    plan, steps = ( settled_box( FIXTURE, 1, name ) for name in ( "plan", "steps" ) )
    assert steps[ 1 ] - plan[ 3 ] >= 20
    assert plan[ 1 ] == pytest.approx( WIDTH - plan[ 2 ], abs=6 ) and plan[ 1 ] >= 40
    assert min( look[ "size" ] for look in ( *STYLE[ "kinds" ].values(), STYLE[ "arrow" ], STYLE[ "note" ] ) ) >= 30


def test_a_label_breaks_only_at_spaces_into_the_fewest_and_most_even_lines():
    width = measure_text( "Use the existing time", 34, FONT )
    assert wrap_label( "Use the existing time helper", 34, width, FONT ) == [ "Use the existing", "time helper" ]
    assert wrap_label( "  Use   it ", 34, width, FONT ) == [ "Use it" ]
    assert wrap_label( "Use the existing", 34, measure_text( "existing", 34, FONT ), FONT ) == [ "Use the", "existing" ]
    assert wrap_label( "Use the existing", 34, measure_text( "existing", 34, FONT ) - 1, FONT ) is None


def test_every_label_of_the_fixture_stays_inside_its_box():
    for laid in lay_out( FIXTURE, STYLE ):
        for element in laid[ "elements" ].values():
            for low, high in ( ( 0, 2 ), ( 1, 3 ) ):
                assert element[ "box" ][ low ] < element[ "label_box" ][ low ] and element[ "label_box" ][ high ] < element[ "box" ][ high ]


def test_the_measured_width_is_the_width_chromium_draws( page ):
    data = chart( { "a": { "one": at( 1, label=LONG, kind="section", width=8 ) } }, [ scene( "still", "a" ) ] )
    size = STYLE[ "kinds" ][ "section" ][ "size" ]
    page.set_content( draw( data, times_of( data ), 1 ) )
    page.evaluate( "() => document.fonts.ready" )
    assert page.evaluate( "() => [ ...document.fonts ].map( font => [ font.family.replaceAll( '\"', '' ), font.status ] )" ) == [ [ "Inter", "loaded" ] ]
    drawn = page.evaluate( "() => document.querySelector( '[data-element] text' ).getComputedTextLength()" )
    assert abs( drawn - measure_text( LONG, size, FONT ) ) <= 1

    # The same text with the whole font and the browser's own settings is narrower, so the test can tell.
    whole = base64.b64encode( open( ROOT + FONT, "rb" ).read() ).decode()
    page.set_content( f"<style>@font-face{{font-family:Whole;src:url(data:font/ttf;base64,{whole})}}</style><span style='font:{size}px Whole;white-space:nowrap'>{LONG.replace( '>', '&gt;' )}</span>" )
    page.evaluate( "() => document.fonts.ready" )
    assert page.evaluate( "() => document.querySelector( 'span' ).getBoundingClientRect().width" ) < measure_text( LONG, size, FONT ) - 5


def test_the_svg_names_its_font_and_turns_kerning_and_ligatures_off():
    svg = draw( FIXTURE, times_of( FIXTURE ), 0 )
    assert "@font-face{font-family:'Inter';src:url(data:font/ttf;base64," in svg
    for setting in ( "font-family:'Inter'", "font-kerning:none", "font-variant-ligatures:none" ): assert setting in svg.split( ">", 1 )[ 0 ]


def test_the_font_an_svg_carries_holds_its_letters_and_no_kerning():
    packed = embed_font( " AVfi", FONT ).split( ",", 1 )[ 1 ]
    font   = TTFont( io.BytesIO( base64.b64decode( packed ) ) )
    assert sorted( font.getBestCmap() ) == sorted( map( ord, " AVfi" ) )
    assert not { "GPOS", "GSUB", "kern" } & set( font.keys() )
    assert capital_height( 100, FONT ) == pytest.approx( 72.75, abs=0.1 )


def test_the_font_an_svg_carries_keeps_the_date_of_the_font_file():
    with TTFont( ROOT + FONT ) as whole, TTFont( io.BytesIO( base64.b64decode( embed_font( "A", FONT ).split( ",", 1 )[ 1 ] ) ) ) as cut:
        assert cut[ "head" ].modified == whole[ "head" ].modified


def test_the_font_and_its_licence_are_in_git():
    licence = "src/conf/fonts/Inter-LICENSE.txt"
    listed  = subprocess.run( [ "git", "-C", ROOT, "ls-files", FONT[ 1: ], licence ], capture_output=True, text=True, check=True ).stdout.split()
    assert sorted( listed ) == sorted( [ FONT[ 1: ], licence ] )
    assert "SIL OPEN FONT LICENSE Version 1.1" in open( f"{ROOT}/{licence}" ).read()
    with TTFont( ROOT + FONT ) as font: assert font[ "name" ].getDebugName( 1 ).startswith( "Inter" )


def test_changing_the_style_file_changes_the_look( tmp_path, monkeypatch ):
    before = draw( FIXTURE, times_of( FIXTURE ), 1 )
    for file in ( STYLE_FILE, FONT ):
        os.makedirs( os.path.dirname( f"{tmp_path}{file}" ), exist_ok=True )
        shutil.copy( ROOT + file, f"{tmp_path}{file}" )
    monkeypatch.setenv( "LUPIN_ROOT", str( tmp_path ) )
    assert draw( FIXTURE, times_of( FIXTURE ), 1 ) == before
    changed = copy.deepcopy( STYLE )
    changed[ "kinds" ][ "group" ].update( fill="#123456", size=30 )
    changed[ "seconds" ][ "fade" ] = 4
    ( tmp_path / STYLE_FILE[ 1: ] ).write_text( json.dumps( changed ) )
    after = draw( FIXTURE, times_of( FIXTURE ), 1 )
    assert "#123456" in after and 'font-size="30"' in after and "#123456" not in before
    assert 'data-element="plan" opacity="1"' in before and 'data-element="plan" opacity="1"' not in after


def test_names_and_labels_may_hold_any_letters_of_the_font():
    data = chart( { 'a "<&>\' b': { "one": at( 1, label="<&> \"'", width=3 ) } }, [ scene( "still", [ 'a "<&>\' b' ] ) ] )
    assert look( data, 1 )[ "elements" ][ 'a "<&>\' b' ][ 0 ][ "text" ] == [ "<&> \"'" ]


# ---------------------------------------------------------------- arrows

def crosses( one, other, box ):
    """Whether a stretch between two points enters the inside of a box."""
    return min( one[ 0 ], other[ 0 ] ) < box[ 2 ] and max( one[ 0 ], other[ 0 ] ) > box[ 0 ] and min( one[ 1 ], other[ 1 ] ) < box[ 3 ] and max( one[ 1 ], other[ 1 ] ) > box[ 1 ]


def check_arrows( laid ):
    """Check that every arrow keeps to its own ends, clear of boxes, labels and captions."""
    count = 0
    for arrow in laid[ "arrows" ]:
        ends = [ laid[ "elements" ][ arrow[ "data" ][ end ] ][ "box" ] for end in ( "from", "to" ) ]
        for box, ( x, y ) in zip( ends, ( arrow[ "points" ][ 0 ], arrow[ "points" ][ -1 ] ), strict=True ):
            assert ( x in ( box[ 0 ], box[ 2 ] ) and y == middle( box )[ 1 ] ) or ( y in ( box[ 1 ], box[ 3 ] ) and x == middle( box )[ 0 ] )
        for one, other in itertools.pairwise( arrow[ "points" ] ):
            count += 1
            assert ( one[ 0 ] == other[ 0 ] ) != ( one[ 1 ] == other[ 1 ] )
            assert max( one[ 1 ], other[ 1 ] ) < FLOOR
            for element in laid[ "elements" ].values():
                assert not crosses( one, other, element[ "label_box" ] if element[ "kind" ] == "group" else element[ "box" ] )
    return count


def test_no_arrow_of_the_fixture_runs_through_a_box():
    assert sum( check_arrows( laid ) for laid in lay_out( FIXTURE, STYLE ) ) > 7


def test_no_arrow_of_many_crowded_charts_runs_through_a_box():
    dice, count = random.Random( 9 ), 0
    for _ in range( 25 ):
        cells    = dice.sample( [ ( column, row ) for column in range( 1, 9 ) for row in range( 2, 7 ) ], 16 )
        elements = { f"e{number}": { "one": at( *cell, label="A" ) } for number, cell in enumerate( cells ) } | { "g": { "one": at( 2, 1, "Group", "group", width=5, height=4 ) } }
        arrows   = [ ( *dice.sample( list( elements ), 2 ), None ) for _ in range( 12 ) ]
        data     = chart( elements, [ scene( "still", elements ) ], { "one": list( dict.fromkeys( arrows ) ) }, rows=6 )
        count   += check_arrows( lay_out( data, STYLE )[ 0 ] )
    assert count > 500


def test_an_arrow_goes_round_a_box_that_stands_between_its_ends():
    data   = chart( { "a": { "one": at( 1, 2 ) }, "b": { "one": at( 3, 2 ) }, "c": { "one": at( 5, 2 ) } }, [ scene( "still", "ac" ), scene( "still", "abc" ) ], { "one": [ ( "a", "c", None ) ] } )
    free, busy = ( laid[ "arrows" ][ 0 ][ "points" ] for laid in lay_out( data, STYLE ) )
    assert len( free ) == 2 and len( busy ) > 2


def test_an_arrow_takes_the_way_with_the_fewest_bends():
    data = chart( { "a": { "one": at( 1, 1 ) }, "b": { "one": at( 6, 4 ) } }, [ scene( "still", "ab" ) ], { "one": [ ( "a", "b", None ) ] } )
    assert len( lay_out( data, STYLE )[ 0 ][ "arrows" ][ 0 ][ "points" ] ) == 3


def test_an_arrow_goes_round_another_arrow_when_that_costs_no_more_than_a_small_detour():
    # The straight way down crosses the first arrow; the way round its end does not.
    elements = { "a": at( 1, 2 ), "b": at( 4, 2 ), "c": at( 3, 1, "C" ), "d": at( 5, 3, "D" ) }
    data     = chart( { name: { "one": place } for name, place in elements.items() }, [ scene( "still", "abcd" ) ], { "one": [ ( "a", "b", None ), ( "c", "d", None ) ] } )
    first, second = ( arrow[ "points" ] for arrow in lay_out( data, STYLE )[ 0 ][ "arrows" ] )
    assert not any( crosses( *step, ( *first[ 0 ], *first[ 1 ] ) ) or step[ 0 ][ 1 ] == step[ 1 ][ 1 ] == first[ 0 ][ 1 ] for step in itertools.pairwise( second ) )


def test_a_label_is_refused_rather_than_put_where_the_note_is():
    # The only ways round the walls are along the top and the bottom of the grid, with boxes on their other side.
    elements = { f"w{column}": { "one": at( column, 1, "W", height=4 ) } for column in range( 2, 8 ) } | { "a": { "one": at( 1, 1, height=4 ) }, "b": { "one": at( 8, 1, height=4 ) } }
    arrows   = [ ( "a", "b", "over" ), ( "b", "a", "under" ) ]
    with pytest.raises( ScriptError ) as error: lay_out( chart( elements, [ scene( "still", elements ) ], { "one": arrows } ), STYLE )
    assert [ re.search( "'(over|under)'", line ).group( 1 ) for line in str( error.value ).split( "\n" ) ] == [ "over", "under" ]


def test_two_labels_on_one_shared_stretch_stand_apart():
    elements = { "a": at( 1, 3 ), "above": at( 1, 2 ), "below": at( 1, 4 ), "b": at( 7, 2 ), "c": at( 7, 4 ) }
    data     = chart( { name: { "one": place } for name, place in elements.items() }, [ scene( "still", elements ) ], { "one": [ ( "a", "b", "one" ), ( "a", "c", "two" ) ] } )
    arrows   = lay_out( data, STYLE )[ 0 ][ "arrows" ]
    assert arrows[ 0 ][ "points" ][ :2 ] == arrows[ 1 ][ "points" ][ :2 ]
    places   = [ layout.surround( arrow[ "middle" ], 60, STYLE[ "arrow" ][ "size" ] ) for arrow in arrows ]
    assert not crosses( places[ 0 ][ :2 ], places[ 0 ][ 2: ], places[ 1 ] )


def test_two_arrows_between_one_pair_of_boxes_do_not_lie_on_each_other():
    data = chart( { "a": { "one": at( 1, 2 ) }, "b": { "one": at( 4, 2 ) } }, [ scene( "still", "ab" ) ], { "one": [ ( "a", "b", "go" ), ( "b", "a", "back" ) ] } )
    there, back = lay_out( data, STYLE )[ 0 ][ "arrows" ]
    for step, other in itertools.product( itertools.pairwise( there[ "points" ] ), itertools.pairwise( back[ "points" ] ) ):
        assert not set( step ) & set( other )


def test_arrows_to_one_element_may_run_together():
    arrows = { arrow[ "data" ][ "from" ]: arrow[ "points" ] for arrow in lay_out( FIXTURE, STYLE )[ 3 ][ "arrows" ] }
    assert arrows[ "time-helper" ][ -1 ] == arrows[ "dismissed" ][ -1 ] and arrows[ "time-helper" ][ -2 ][ 0 ] == arrows[ "dismissed" ][ -2 ][ 0 ]


def test_an_arrows_label_touches_no_box_no_arrow_and_no_other_label():
    data = chart( { "a": { "one": at( 1, 2 ) }, "b": { "one": at( 4, 2 ) }, "c": { "one": at( 4, 4 ) }, "g": { "one": at( 6, 1, kind="group", height=4, width=2 ) } }, [ scene( "still", "abcg" ) ],
                  { "one": [ ( "a", "b", "go" ), ( "b", "a", "back" ), ( "b", "c", "down" ), ( "c", "g", "in" ), ( "a", "c", None ) ] } )
    laid   = lay_out( data, STYLE )[ 0 ]
    size   = STYLE[ "arrow" ][ "size" ]
    places = [ layout.surround( arrow[ "middle" ], measure_text( arrow[ "data" ][ "label" ], size, FONT ), size ) for arrow in laid[ "arrows" ] if "label" in arrow[ "data" ] ]
    assert len( places ) == 4
    for one, other in itertools.combinations( places, 2 ): assert not crosses( one[ :2 ], one[ 2: ], other )
    for place in places:
        assert 0 <= place[ 0 ] and place[ 2 ] <= WIDTH and 0 <= place[ 1 ] and place[ 3 ] < FLOOR
        for name, element in laid[ "elements" ].items(): assert not crosses( place[ :2 ], place[ 2: ], element[ "label_box" if name == "g" else "box" ] )
        for arrow in laid[ "arrows" ]:
            for step in itertools.pairwise( arrow[ "points" ] ): assert not crosses( *step, place )


def test_an_arrow_into_a_group_comes_in_straight():
    data = chart( { "a": { "one": at( 1, 4 ) }, "g": { "one": at( 4, 1, kind="group", width=3, height=2 ) } }, [ scene( "still", "ag" ) ], { "one": [ ( "a", "g", None ) ] } )
    points = lay_out( data, STYLE )[ 0 ][ "arrows" ][ 0 ][ "points" ]
    assert abs( points[ -1 ][ 0 ] - points[ -2 ][ 0 ] ) + abs( points[ -1 ][ 1 ] - points[ -2 ][ 1 ] ) > STYLE[ "arrow" ][ "head" ]


def test_an_arrows_label_does_not_lie_across_the_border_of_a_group():
    data  = chart( { "a": { "one": at( 2, 2 ) }, "b": { "one": at( 5, 2 ) }, "g": { "one": at( 1, 1, kind="group", height=3, width=3 ) } }, [ scene( "still", "abg" ) ], { "one": [ ( "a", "b", "go" ) ] } )
    laid  = lay_out( data, STYLE )[ 0 ]
    size  = STYLE[ "arrow" ][ "size" ]
    place = layout.surround( laid[ "arrows" ][ 0 ][ "middle" ], measure_text( "go", size, FONT ), size )
    edge  = laid[ "elements" ][ "g" ][ "box" ][ 2 ]
    assert laid[ "arrows" ][ 0 ][ "points" ][ 0 ][ 0 ] < edge < laid[ "arrows" ][ 0 ][ "points" ][ -1 ][ 0 ]
    assert place[ 2 ] < edge or place[ 0 ] > edge


def test_an_arrow_with_a_short_last_stretch_gets_a_small_head_and_a_small_corner():
    svg   = draw_module._draw_line( { "data": {}, "points": [ ( 0, 0 ), ( 100, 0 ), ( 100, 12 ) ], "middle": None }, STYLE[ "arrow" ], STYLE )
    line, head = ( [ tuple( map( float, pair.split( "," ) ) ) for pair in re.findall( r"-?[\d.]+,-?[\d.]+", path ) ] for path in re.findall( r' d="([^"]+)"', svg ) )
    assert head == [ ( 100, 12 ), ( 94.15, 3 ), ( 105.85, 3 ) ]
    assert line == [ ( 0, 0 ), ( 97, 0 ), ( 100, 0 ), ( 100, 3 ), ( 100, 3 ) ]


# ---------------------------------------------------------------- motion

BUILD = chart( { "a": { "one": at( 1 ) }, "b": { "one": at( 2 ) }, "c": { "one": at( 3 ) }, "d": { "one": at( 4 ) }, "e": { "one": at( 5 ) } },
               [ scene( "build", "ab", lines=( "a", (), "b" ) ), scene( "build", "bcde", lines=( "c", "dec", () ) ) ], { "one": [ ( "a", "b", None ), ( "b", "c", None ) ] } )


def test_a_first_build_starts_empty_and_each_element_arrives_with_its_line():
    assert shown( BUILD, 0 ) == shown( BUILD, -1 ) == {}
    assert shown( BUILD, 6 ) == { "a": 1 }
    assert shown( BUILD, 11.99 ) == { "a": 1, "b": 1 }
    assert 0 < shown( BUILD, 0.2 )[ "a" ] < 1


def test_a_later_build_starts_from_the_scene_before_fades_what_is_gone_and_ends_with_its_own():
    assert shown( BUILD, 12 ) == { "a": 1, "b": 1 }
    assert shown( BUILD, 18 ) == { "b": 1, "c": 1, "d": 1 }
    assert shown( BUILD, 23.99 ) == shown( BUILD, 24 ) == shown( BUILD, 99 ) == { "b": 1, "c": 1, "d": 1, "e": 1 }
    seen = [ shown( BUILD, 12 + step / 50 ) for step in range( 100 ) ]
    assert any( 0 < moment.get( "a", 0 ) < 1 for moment in seen )
    assert not any( "a" in moment and "c" in moment for moment in seen )
    assert all( moment[ "b" ] == 1 for moment in seen )


def test_an_arrow_shows_when_both_its_ends_do():
    assert set( look( BUILD, 6 )[ "arrows" ] ) == set()
    assert look( BUILD, 11.99 )[ "arrows" ][ "a-b" ][ "opacity" ] == 1
    for t in ( 8.2, 12.2, 12.8 ):
        moment = look( BUILD, t )
        for name, arrow in moment[ "arrows" ].items(): assert arrow[ "opacity" ] == min( moment[ "elements" ][ end ][ 0 ][ "opacity" ] for end in name.split( "-" ) )
        assert moment[ "arrows" ]
    assert set( look( BUILD, 23 )[ "arrows" ] ) == { "b-c" }


def test_what_no_line_names_arrives_at_the_start():
    data = chart( { "a": { "one": at( 1 ) }, "b": { "one": at( 2 ) } }, [ scene( "build", "ab", lines=( (), "b" ) ) ] )
    assert shown( data, 0 ) == {} and shown( data, 1 ) == { "a": 1 }


def test_a_line_that_takes_no_time_still_brings_its_element():
    data = chart( { "a": { "one": at( 1 ) } }, [ scene( "build", "a", lines=( "a", ) ) ] )
    assert shown( data, 0, seconds=0 ) == { "a": 1 }


SPLIT = { "whole": { "one": at( 1, 1, kind="group", width=4, height=2 ), "two": at( 5, 1, kind="group", width=4, height=2 ) }, "part": { "one": at( 4, 2, splits_from="whole" ), "two": at( 8, 4, splits_from="whole" ) } }


@pytest.mark.parametrize( "scenes, start, state", [
    ( [ scene( "build", [ "whole" ] ), scene( "build", [ "whole", "part" ], lines=( [ "part" ], ) ) ], 4, "one" ),
    ( [ scene( "build", [ "whole", "part" ], lines=( [ "whole" ], [ "part" ] ) ) ], 4, "one" ),
    ( [ scene( "build", [ "whole" ] ), scene( "morph", [ "whole", "part" ], "two", lines=( (), [ "part" ] ) ) ], 8, "two" ),
    ( [ scene( "build", [ "whole" ] ), scene( "morph", [ "part" ], "two", lines=( (), [ "part" ] ) ) ], 8, "one" ),
] )
def test_a_split_starts_from_where_its_source_is_or_was_last( scenes, start, state ):
    data   = chart( SPLIT, scenes )
    places = [ middle( look( data, start + later )[ "elements" ][ "part" ][ 0 ][ "box" ] ) for later in ( 0.02, 0.8, 3.9 ) ]
    source = middle( layout._place_box( SPLIT[ "whole" ][ state ], layout._measure_grid( data[ "grid" ], STYLE ), STYLE ) )
    assert places[ 0 ] == pytest.approx( source, abs=2 )
    assert places[ 2 ] == middle( settled_box( data, len( scenes ) - 1, "part" ) )
    assert source[ 0 ] + 50 < places[ 1 ][ 0 ] < places[ 2 ][ 0 ] - 50


@pytest.mark.parametrize( "motion, state, lines", [ ( "build", "one", ( (), [ "part" ] ) ), ( "build", "one", ( (), ) ), ( "morph", "two", ( (), [ "part" ] ) ) ] )
def test_an_arrow_to_a_box_that_splits_off_shows_only_once_the_box_is_there( motion, state, lines ):
    data  = chart( SPLIT, [ scene( "build", [ "whole" ] ), scene( motion, [ "whole", "part" ], state, lines=lines ) ], { "one": [ ( "whole", "part", None ) ], "two": [ ( "whole", "part", None ) ] } )
    steps = [ look( data, 4 + step / 20 ) for step in range( 80 * len( lines ) ) ]
    with_arrow = [ moment for moment in steps if moment[ "arrows" ] ]
    assert all( moment[ "elements" ][ "part" ][ 0 ][ "box" ] == settled_box( data, 1, "part" ) for moment in with_arrow )
    assert 0 < with_arrow[ 0 ][ "arrows" ][ "whole-part" ][ "opacity" ] < 1
    assert with_arrow[ -1 ][ "arrows" ][ "whole-part" ][ "opacity" ] == pytest.approx( 1, abs=0.05 )


def test_an_arrow_to_a_split_shows_by_the_end_of_a_line_that_is_hardly_long_enough():
    data = chart( SPLIT, [ scene( "build", [ "whole" ] ), scene( "build", [ "whole", "part" ], lines=( [ "part" ], ) ) ], { "one": [ ( "whole", "part", None ) ] } )
    assert look( data, 1.999, seconds=1 )[ "arrows" ][ "whole-part" ][ "opacity" ] > 0.99


def test_what_arrives_passes_under_what_is_there():
    data = chart( { "whole": { "one": at( 1, kind="group", width=8, height=2 ) }, "a": { "one": at( 4, 2 ) }, "b": { "one": at( 8, 2, splits_from="whole" ) } },
                  [ scene( "build", [ "whole", "a", "b" ], lines=( [ "whole", "a" ], [ "b" ] ) ) ] )
    assert list( look( data, 4.5 )[ "elements" ] ) == [ "whole", "b", "a" ]
    assert list( look( data, 7.9 )[ "elements" ] ) == [ "whole", "a", "b" ]


def test_a_small_group_that_fades_stays_in_front_of_a_large_one():
    data = chart( { "large": { "one": at( 1, kind="group", width=5, height=4 ) }, "small": { "one": at( 2, 2, kind="group", width=2 ) } }, [ scene( "build", [ "large", "small" ] ), scene( "build", [ "large" ] ) ] )
    assert list( look( data, 4.1 )[ "elements" ] ) == [ "large", "small" ]


MORPH = chart(
    { "stays": { "one": at( 1 ), "two": at( 5, 3 ) }, "also": { "one": at( 3 ), "two": at( 7, 3 ) }, "gone": { "one": at( 5 ) }, "new": { "two": at( 1, 2 ) }, "absent": { "one": at( 8, 4 ), "two": at( 1, 4 ) } },
    [ scene( "build", [ "stays", "also", "gone" ] ), scene( "morph", [ "stays", "also", "new", "absent" ], "two", lines=( (), [ "new" ] ) ) ],
    { "one": [ ( "stays", "also", "x" ), ( "also", "gone", None ) ], "two": [ ( "stays", "also", "x" ), ( "new", "stays", None ) ] } )


def test_a_morph_moves_what_is_in_both_states_and_fades_what_is_in_one():
    start, half, end = ( look( MORPH, t ) for t in ( 4, 5.3, 11.99 ) )
    assert { name: part[ 0 ][ "opacity" ] for name, part in start[ "elements" ].items() } == { "stays": 1, "also": 1, "gone": 1 }
    assert set( half[ "elements" ] ) == { "stays", "also" }
    assert { name: part[ 0 ][ "opacity" ] for name, part in end[ "elements" ].items() } == { "stays": 1, "also": 1, "new": 1, "absent": 1 }
    for name in ( "stays", "also" ):
        old, new = settled_box( MORPH, 0, name ), settled_box( MORPH, 1, name )
        assert start[ "elements" ][ name ][ 0 ][ "box" ] == old and end[ "elements" ][ name ][ 0 ][ "box" ] == new
        assert half[ "elements" ][ name ][ 0 ][ "box" ] == pytest.approx( [ ( one + other ) / 2 for one, other in zip( old, new, strict=True ) ], abs=0.01 )
    assert 0 < shown( MORPH, 4.2 )[ "gone" ] < 1
    assert "new" not in shown( MORPH, 7.9 ) and 0 < shown( MORPH, 8.2 )[ "new" ] < 1


def test_a_fade_and_a_move_leave_time_in_a_short_first_line():
    # Four lines of one second: the fade has a quarter of the first and the move half of it.
    start, half, end = ( look( MORPH, t, seconds=1 ) for t in ( 1.1, 1.26, 1.76 ) )
    assert 0 < start[ "elements" ][ "gone" ][ 0 ][ "opacity" ] < 1 and "gone" not in half[ "elements" ]
    for name in ( "stays", "also" ):
        assert half[ "elements" ][ name ][ 0 ][ "box" ] != settled_box( MORPH, 1, name )
        assert end[ "elements" ][ name ][ 0 ][ "box" ] == settled_box( MORPH, 1, name )


def test_an_arrow_in_both_states_moves_with_its_boxes_and_the_others_fade():
    for t in ( 4, 4.9, 5.3, 5.7, 7, 11 ):
        moment = look( MORPH, t )
        arrow  = moment[ "arrows" ][ "stays-also" ]
        left, right = ( moment[ "elements" ][ name ][ 0 ][ "box" ] for name in ( "stays", "also" ) )
        assert arrow[ "opacity" ] == 1 and arrow[ "text" ] == [ "x" ]
        assert arrow[ "at" ][ 0 ][ 0 ] == pytest.approx( ( left[ 2 ] + right[ 0 ] ) / 2, abs=0.02 )
        assert arrow[ "points" ][ 0 ] == pytest.approx( ( left[ 2 ], middle( left )[ 1 ] ), abs=0.02 )
        assert arrow[ "points" ][ -1 ][ 1 ] == pytest.approx( middle( right )[ 1 ], abs=0.02 )
    assert "also-gone" in look( MORPH, 4.2 )[ "arrows" ] and "also-gone" not in look( MORPH, 5.3 )[ "arrows" ]
    assert "new-stays" not in look( MORPH, 7.9 )[ "arrows" ] and look( MORPH, 11 )[ "arrows" ][ "new-stays" ][ "opacity" ] == 1


def test_a_new_arrow_between_two_that_stay_arrives_after_the_move():
    data = chart( { name: { "one": at( column ), "two": at( column, 2 ) } for name, column in ( ( "a", 1 ), ( "b", 4 ) ) }, [ scene( "build", "ab" ), scene( "morph", "ab", "two" ) ], { "two": [ ( "a", "b", None ) ] } )
    assert look( data, 5 )[ "arrows" ] == {}
    assert look( data, 7.9 )[ "arrows" ][ "a-b" ][ "opacity" ] == 1


def change( old, new, shows="a", **more ):
    """One element that a morph changes from one place to another."""
    return chart( { "a": { "one": old, "two": new }, **more }, [ scene( "build", shows ), scene( "morph", shows, "two" ) ] )


def test_a_label_that_changes_stays_until_its_box_has_moved():
    data = change( at( 1, label="Old", width=2 ), at( 4, label="New", width=2 ) )
    seen = { t: look( data, t )[ "elements" ][ "a" ] for t in ( 4, 4.8, 5.5, 5.7, 5.75, 6, 7.9 ) }
    assert { t: [ part[ "text" ] for part in parts ] for t, parts in seen.items() } == { 4: [ [ "Old" ] ], 4.8: [ [ "Old" ] ], 5.5: [ [ "Old" ] ], 5.7: [ [ "Old" ] ], 5.75: [ [ "Old" ] ], 6: [ [ "New" ] ], 7.9: [ [ "New" ] ] }
    assert all( part[ "opacity" ] == 1 for parts in seen.values() for part in parts )
    assert seen[ 4 ][ 0 ][ "box" ] != seen[ 4.8 ][ 0 ][ "box" ] != seen[ 5.7 ][ 0 ][ "box" ]


@pytest.mark.parametrize( "old, new", [ ( { "width": 3 }, {} ), ( { "height": 3 }, { "width": 2 } ) ] )
def test_a_label_too_wide_or_too_high_for_the_new_box_goes_before_the_move( old, new ):
    data = change( at( 1, label="A long old label", **old ), at( 4, label="New", **new ) )
    assert [ [ part[ "text" ] for part in look( data, t )[ "elements" ][ "a" ] ] for t in ( 4, 5.3, 7.9 ) ] == [ [ lay_out( data, STYLE )[ 0 ][ "elements" ][ "a" ][ "lines" ] ], [ [] ], [ [ "New" ] ] ]


def test_a_label_too_wide_for_the_new_box_is_gone_before_the_box_moves():
    data  = change( at( 1, label="A long old label", width=3 ), at( 4, label="New" ) )
    seen  = { 4 + step / 50: look( data, 4 + step / 50 )[ "elements" ][ "a" ][ 0 ] for step in range( 100 ) }
    shows = [ t for t, part in seen.items() if part[ "text" ] == [ "A long old label" ] ]
    moves = [ t for t, part in seen.items() if part[ "box" ] != seen[ 4 ][ "box" ] ]
    assert len( shows ) > 10 and max( shows ) < min( moves )


def test_the_fixtures_steps_are_never_without_a_label_while_they_slide():
    start = times_of( FIXTURE )[ 2 ][ "start" ]
    texts = [ look( FIXTURE, start + step / 25 )[ "elements" ][ "steps" ][ 0 ][ "text" ] for step in range( 41 ) ]
    assert texts == [ [ "12 steps, one after another" ] ] * 41
    assert look( FIXTURE, start + 2.5 )[ "elements" ][ "steps" ][ 0 ][ "text" ] == [ "The same 12 steps, 6 steps long" ]


def test_a_kind_that_changes_turns_smoothly_into_the_new_one():
    data  = change( at( 1, label="Pull request", kind="person", width=2 ), at( 4, label="Merge", kind="reviewer", width=2 ) )
    seen  = [ look( data, 4 + step / 25 )[ "elements" ][ "a" ] for step in range( 99 ) ]
    assert len( seen[ 0 ] ) == len( seen[ -1 ] ) == 1 and max( map( len, seen ) ) == 2
    for parts in seen: assert sum( part[ "opacity" ] for part in parts ) == pytest.approx( 1, abs=0.02 )
    for one, other in itertools.pairwise( seen ): assert abs( one[ 0 ][ "opacity" ] - other[ 0 ][ "opacity" ] ) < 0.2 or len( one ) > len( other )
    assert min( parts[ 0 ][ "opacity" ] for parts in seen if len( parts ) == 2 ) < 0.1


def test_boxes_that_change_places_draw_at_every_moment():
    data = chart( { "a": { "one": at( 1 ), "two": at( 5 ) }, "b": { "one": at( 5 ), "two": at( 1 ) } }, [ scene( "build", "ab" ), scene( "morph", "ab", "two" ) ], { state: [ ( "a", "b", None ) ] for state in ( "one", "two" ) } )
    for t in ( 4, 4.2, 5, 7, 8 ): assert set( look( data, t )[ "elements" ] ) == { "a", "b" }
    assert draw_module._draw_line( { "data": {}, "points": [ ( 5, 5 ), ( 5, 5 ) ], "middle": None }, STYLE[ "arrow" ], STYLE ) == ""


def test_an_arrow_that_gains_a_bend_moves_smoothly():
    data = chart( { "a": { "one": at( 1 ), "two": at( 1 ) }, "b": { "one": at( 4 ), "two": at( 4, 3 ) } }, [ scene( "build", "ab" ), scene( "morph", "ab", "two" ) ], { state: [ ( "a", "b", None ) ] for state in ( "one", "two" ) } )
    tips = [ look( data, 4 + step / 25 )[ "arrows" ][ "a-b" ][ "points" ][ -1 ] for step in range( 100 ) ]
    assert tips[ 0 ] != tips[ -1 ]
    svg  = draw( data, times_of( data ), 4.02 )
    tip, wing = re.search( r'<path d="M([\d.]+),[\d.]+ L([\d.]+),', svg.split( 'stroke-width="4"/>' )[ -1 ] ).groups()
    assert float( tip ) - float( wing ) == STYLE[ "arrow" ][ "head" ]   # the head is whole from the first moment
    assert max( abs( one[ axis ] - other[ axis ] ) for one, other in itertools.pairwise( tips ) for axis in ( 0, 1 ) ) < 30


ROUTE = [ "a", "m", "b", "m" ]
TRACE = chart( { "a": { "one": at( 1 ) }, "b": { "one": at( 1, 3 ) }, "m": { "one": at( 5, 2 ) }, "side": { "one": at( 8 ) } },
               [ scene( "trace", [ "a", "b", "m", "side" ], lines=( [ "a" ], [ "b", "side" ], () ), route=ROUTE ) ], { "one": [ ( "a", "m", None ), ( "b", "m", None ) ] } )


def test_a_trace_shows_its_own_elements_throughout_and_lights_its_route_one_by_one():
    for t in ( 0, 6, 11.99 ): assert shown( TRACE, t ) == dict.fromkeys( [ "a", "b", "m", "side" ], 1 )
    order = []
    for step in range( 600 ):
        lit = [ name for name in look( TRACE, step / 50 )[ "lit" ] if name in ROUTE ]
        assert len( lit ) <= 1
        if lit and lit != order[ -1: ]: order += lit
    assert order == ROUTE


def test_a_trace_lights_an_element_while_a_line_names_it_and_the_arrow_it_came_by():
    assert "a" in look( TRACE, 1 )[ "lit" ] and "b" in look( TRACE, 5 )[ "lit" ]
    assert look( TRACE, 6 )[ "lit" ][ "side" ] == 1 and "side" not in look( TRACE, 2 )[ "lit" ] | look( TRACE, 10 )[ "lit" ]
    for t in ( step / 50 for step in range( 600 ) ):
        lit = look( TRACE, t )[ "lit" ]
        for arrow in ( "a-m", "b-m" ): assert lit.get( arrow, lit.get( "m" ) ) == lit.get( "m" )
        assert not ( "a-m" in lit and "b-m" in lit )
    assert "b-m" in look( TRACE, 11 )[ "lit" ]


def test_a_lit_arrow_lies_over_the_others():
    first = { name: next( step / 50 for step in range( 600 ) if name in look( TRACE, step / 50 )[ "lit" ] ) for name in ( "a-m", "b-m" ) }
    for name, t in first.items(): assert list( look( TRACE, t )[ "arrows" ] )[ -1 ] == name


@pytest.mark.parametrize( "named, spans, starts", [
    ( ( "a", "b", "c" ), ( ( 0, 1 ), ( 1, 2 ), ( 2, 3 ) ), [ 0, 1, 2 ] ),
    ( ( "", "abc", "" ), ( ( 0, 3 ), ( 3, 6 ), ( 6, 9 ) ), [ 3, 4, 5 ] ),
    ( ( "", "", "" ), ( ( 0, 2 ), ( 2, 3 ), ( 3, 3 ) ), [ 0, 1, 2 ] ),
    ( ( "", ), ( ( 5, 5 ), ), [ 5, 5, 5 ] ),
    ( ( "", "c" ), ( ( 0, 1 ), ( 1, 10 ) ), [ 0, 0.5, 1 ] ),
    ( ( "", "z" ), ( ( 0, 1 ), ( 1, 3 ) ), [ 0, 1, 2 ] ),
    ( ( "ab", "a", "" ), ( ( 0, 1 ), ( 1, 8 ), ( 8, 9 ) ), [ 0, 0.5, 8 ] ),
] )
def test_the_steps_of_a_route_follow_the_lines_that_name_them( named, spans, starts ):
    assert draw_module._time_route( ( "a", "b", "c" ), tuple( map( frozenset, named ) ), spans ) == starts


def test_the_fixtures_first_trace_finishes_section_a_before_the_next_line():
    number, line = 1, times_of( FIXTURE )[ 1 ][ "lines" ][ 0 ]
    lit = { name for step in range( 200 ) for name in look( FIXTURE, line[ "start" ] + step / 50 )[ "lit" ] }
    assert lit == { "a-reuse", "a-viability", "a-ownership" } == set( FIXTURE[ "scenes" ][ number ][ "lines" ][ 0 ][ "on" ] )


def test_the_fixtures_problem_that_reaches_the_human_opens_on_the_problem():
    line = times_of( FIXTURE, words=185 )[ 3 ][ "lines" ][ 2 ]
    assert look( FIXTURE, line[ "start" ] + 0.2, words=185 )[ "lit" ] == { "restart": 1 }


def test_a_still_is_the_same_at_its_start_middle_and_end():
    data = chart( { "a": { "one": at( 1 ) }, "b": { "one": at( 3 ) } }, [ scene( "build", "a" ), scene( "still", "ab", lines=( (), () ) ) ], { "one": [ ( "a", "b", None ) ] } )
    start, half, end = ( draw( data, times_of( data ), t ) for t in ( 4, 8, 12 ) )
    assert start == half == end and shown( data, 4 ) == { "a": 1, "b": 1 }


@pytest.mark.parametrize( "motion", [ "still", "build", "trace", "morph" ] )
def test_what_a_line_names_is_lit_while_it_is_spoken_and_nothing_is_lit_between_scenes( motion ):
    extra = { "route": [ "b" ] } if motion == "trace" else {}
    state = "two" if motion == "morph" else "one"
    data  = chart( { name: { "one": at( column ), "two": at( column ) } for name, column in ( ( "a", 1 ), ( "b", 3 ) ) }, [ scene( "still", "ab" ), scene( motion, "ab", state, lines=( (), "a", () ), **extra ) ] )
    assert look( data, 10 )[ "lit" ][ "a" ] == 1 and shown( data, 10 ) == { "a": 1, "b": 1 }
    for t in ( 4, 6, 14, 16 ): assert "a" not in look( data, t )[ "lit" ]
    for t in ( 4, 16 ): assert look( data, t )[ "lit" ] == {}


def test_a_light_goes_on_through_lines_that_follow_each_other_and_comes_back_after_a_pause():
    data   = chart( { "a": { "one": at( 1 ) } }, [ scene( "still", "a", lines=( "a", "a", (), "a" ) ) ] )
    levels = { t: look( data, t )[ "lit" ].get( "a", 0 ) for t in ( 0, 2, 3.95, 4, 4.05, 6, 8, 10, 12, 14, 16 ) }
    assert levels == { 0: 0, 2: 1, 3.95: 1, 4: 1, 4.05: 1, 6: 1, 8: 0, 10: 0, 12: 0, 14: 1, 16: 0 }


def test_the_card_the_human_chooses_does_not_blink_between_two_lines():
    first, second = times_of( FIXTURE )[ 4 ][ "lines" ][ :2 ]
    assert { look( FIXTURE, first[ "start" ] + 1 + step / 50 )[ "lit" ][ "store" ] for step in range( 300 ) if first[ "start" ] + 1 + step / 50 < second[ "end" ] - 0.2 } == { 1 }


def test_an_element_is_not_lit_in_the_line_it_arrives_in_but_may_be_later():
    data = chart( { "a": { "one": at( 1 ) } }, [ scene( "build", "a", lines=( "a", "a" ) ) ] )
    assert look( data, 2 )[ "lit" ] == {} and look( data, 6 )[ "lit" ] == { "a": 1 }


@pytest.mark.parametrize( "motion", [ "trace", "still" ] )
def test_a_trace_or_a_still_may_be_in_another_state_than_the_scene_before_it( motion ):
    extra = { "route": [ "a" ] } if motion == "trace" else {}
    data  = chart( { "a": { "one": at( 1 ), "two": at( 5, label="Two" ) } }, [ scene( "build", "a" ), scene( motion, "a", "two", **extra ) ] )
    part, = look( data, 4 )[ "elements" ][ "a" ]
    assert part[ "box" ] == settled_box( data, 1, "a" ) and part[ "text" ] == [ "Two" ] and part[ "opacity" ] == 1


def test_the_note_is_on_a_trace_and_on_a_scene_that_asks_for_it_and_on_no_other():
    elements = { "a": { "one": at( 1 ), "two": at( 2 ) } }
    for motion, setting, expected in itertools.product( ( "build", "trace", "morph", "still" ), ( {}, { "scale_note": True }, { "scale_note": False } ), ( None, ) ):
        more     = setting | ( { "route": [ "a" ] } if motion == "trace" else {} )
        data     = chart( elements, [ scene( "still", "a" ), scene( motion, "a", "two" if motion == "morph" else "one", **more ) ] )
        expected = motion == "trace" or setting.get( "scale_note", False )
        assert [ look( data, t )[ "note" ] for t in ( 2, 4, 6, 8 ) ] == [ False, expected, expected, expected ]
    assert [ look( FIXTURE, time[ "start" ] )[ "note" ] for time in times_of( FIXTURE ) ] == [ False, True, True, True, False ]


# ---------------------------------------------------------------- the picture as a whole

def moments( data, every=0.5 ):
    return [ step * every for step in range( int( times_of( data )[ -1 ][ "end" ] / every ) + 1 ) ]


def test_no_element_reaches_the_space_of_the_captions():
    for t in moments( FIXTURE ):
        for parts in look( FIXTURE, t )[ "elements" ].values():
            for part in parts: assert 0 < part[ "box" ][ 0 ] and part[ "box" ][ 2 ] < WIDTH and 0 < part[ "box" ][ 1 ] and part[ "box" ][ 3 ] < FLOOR


def test_chromium_paints_nothing_but_the_background_in_the_space_of_the_captions( page ):
    tall = chart( { "a": { "one": at( 1, 3 ) }, "b": { "one": at( 8, 3 ) }, "wall": { "one": at( 4, height=3 ) } }, [ scene( "trace", [ "a", "b", "wall" ], route=[ "a", "b" ] ) ], { "one": [ ( "a", "b", "under" ), ( "b", "a", "and back" ) ] }, rows=3 )
    for data, t in [ ( tall, 1 ), *( ( FIXTURE, time[ "end" ] - 0.001 ) for time in times_of( FIXTURE ) ) ]:
        page.set_content( f"<body style='margin:0'>{draw( data, times_of( data ), t )}</body>" )
        page.evaluate( "() => document.fonts.ready" )
        low = page.evaluate( "() => Math.max( ...[ ...document.querySelectorAll( 'svg path, svg text, svg g rect, svg circle' ) ].map( part => part.getBoundingClientRect().bottom ) )" )
        assert 0 < low <= FLOOR


def test_the_same_moment_always_gives_the_same_text():
    first = [ draw( FIXTURE, times_of( FIXTURE ), t ) for t in moments( FIXTURE, 2 ) ]
    draw( TRACE, times_of( TRACE ), 3 )
    assert first == [ draw( copy.deepcopy( FIXTURE ), times_of( FIXTURE ), t ) for t in moments( FIXTURE, 2 ) ]
    code = ( "import json, sys, hashlib; sys.path.insert( 0, sys.argv[ 1 ] ); from cosa.agents.process_explainer.draw import draw; data, times = json.load( sys.stdin );"
             "print( hashlib.sha256( ''.join( draw( data, times, t ) for t in range( 0, 80, 4 ) ).encode() ).hexdigest() )" )
    prints = { subprocess.run( [ sys.executable, "-c", code, ROOT + "/src" ], input=json.dumps( [ FIXTURE, times_of( FIXTURE ) ] ), env={ **os.environ, "PYTHONHASHSEED": seed },
                               capture_output=True, text=True, check=True ).stdout for seed in ( "1", "2" ) }
    assert len( prints ) == 1


def test_a_gap_between_two_scenes_keeps_the_end_of_the_first():
    data  = chart( { "a": { "one": at( 1 ) }, "b": { "one": at( 2 ) } }, [ scene( "build", "a", lines=( "a", ) ), scene( "build", "ab", lines=( "b", ) ) ] )
    times = times_of( data )
    times[ 1 ] = { "start": 9, "end": 13, "lines": [ { "start": 9, "end": 13 } ] }
    assert draw( data, times, 6 ) == draw( data, times, 4 ) and 'data-element="b"' not in draw( data, times, 9 )



def camera_of( names, moment=3.5, flat=False ):
    """The viewBox near a scene's end, with the view given, and the viewBox of the whole drawing."""
    data = chart( { "a": { "one": at( 1, 1, label="A" ) }, "c": { "one": at( 8, 1, label="C" ) }, "d": { "one": at( 8, 4, label="D" ) },
                    "f": { "one": at( 2, 4, label="F" ) }, "g": { "one": at( 7, 4, label="G" ) } },
                  [ scene( "still", "acdfg", view=names ) ] )
    if flat: data[ "grid" ][ "canvas" ] = { "width": 3200, "height": 1800, "captions": False }
    plain = copy.deepcopy( data )
    del plain[ "scenes" ][ 0 ][ "view" ]
    box  = lambda drawn, at_: tuple( float( number ) for number in re.search( r'viewBox="([^"]+)"', draw( drawn, times_of( drawn ), at_ ) ).group( 1 ).split() )
    return box( data, moment ), box( plain, 0 )


def test_a_view_near_the_edge_of_the_drawing_is_moved_in_and_never_shows_blank_space_beyond_it():
    ( left, top, width, height ), ( x, y, whole_width, whole_height ) = camera_of( [ "c" ] )
    assert width < whole_width and left == pytest.approx( x + whole_width - width, abs=0.01 ) and top >= y - 0.01 and top + height <= y + whole_height + 0.01


def test_a_view_too_wide_for_the_drawing_shows_the_whole_drawing():
    seen, whole = camera_of( [ "a", "d" ] )
    assert seen == pytest.approx( whole, abs=0.01 )


def test_a_view_at_the_left_and_top_edges_starts_at_the_edge_of_the_drawing():
    ( left, top, width, height ), ( x, y, _, _ ) = camera_of( [ "a" ] )
    assert ( left, top ) == ( pytest.approx( x, abs=0.01 ), pytest.approx( y, abs=0.01 ) )


def test_a_view_at_the_bottom_right_corner_ends_at_the_bottom_and_right_edges_of_the_drawing():
    ( left, top, width, height ), ( x, y, whole_width, whole_height ) = camera_of( [ "f", "g" ], flat=True )   # wide, and centred on the bottom row
    assert width < whole_width and height < whole_height   # so it is a view and not the whole drawing
    assert top + height == pytest.approx( y + whole_height, abs=0.01 )


@pytest.mark.parametrize( "names", [ [ "a", "c" ], [ "c", "d" ] ], ids=[ "wide but not tall", "tall but not wide" ] )
def test_a_view_too_wide_or_too_tall_alone_shows_the_whole_drawing( names ):
    seen, whole = camera_of( names )
    assert seen == pytest.approx( whole, abs=0.01 )


# ---------------------------------------------------------------- the travelling dot

@pytest.mark.parametrize( "progress", [ 0, 0.5, 1 ] )
@pytest.mark.parametrize( "backwards", [ False, True ] )
def test_a_dot_on_a_line_of_no_length_stays_on_its_one_point( progress, backwards ):
    """Repeated points are one point, so there is no leg to travel along."""
    assert draw_module._find_dot( [ ( 3, 4 ), ( 3, 4 ) ], progress, backwards ) == ( 3, 4 )


# ---- the key point ----

def keyed( **more ):
    data = chart( { "a": { "one": at( 1 ) } }, [ scene( "still", [ "a" ], **more ) ] )
    return data, times_for( data, [ 2.0 ], [ 3.0 ] )


def card( svg ): return ElementTree.fromstring( svg ).find( ".//{http://www.w3.org/2000/svg}g[@data-key-point]" )


def test_a_key_point_fades_in_only_once_the_speech_has_ended():
    data, times = keyed( key_point="Nothing is lost" )
    assert card( draw( data, times, 1.9 ) ) is None and card( draw( data, times, 2.0 ) ) is None
    assert 0 < float( card( draw( data, times, 2.1 ) ).get( "opacity" ) ) < 1
    shown = card( draw( data, times, 4.0 ) )
    assert shown.get( "opacity" ) == "1" and "".join( shown.itertext() ) == "Nothing is lost"
    assert float( shown.find( "{http://www.w3.org/2000/svg}rect" ).get( "opacity" ) ) == STYLE[ "key_point" ][ "dim" ]
    assert card( draw( *keyed(), 4.0 ) ) is None


def test_a_full_page_key_point_covers_the_chart():
    shown = card( draw( *keyed( key_point="Nothing is lost", key_point_page=True ), 4.0 ) )
    assert shown.find( "{http://www.w3.org/2000/svg}rect" ).get( "opacity" ) == "1"


def test_a_word_too_wide_for_the_card_is_drawn_smaller():
    shown = card( draw( *keyed( key_point="W" * 60 ), 4.0 ) )
    text  = shown.find( "{http://www.w3.org/2000/svg}text" )
    assert float( text.get( "font-size" ) ) < STYLE[ "key_point" ][ "size" ]
    assert measure_text( "W" * 60, float( text.get( "font-size" ) ), STYLE[ "font" ][ "file" ] ) <= STYLE[ "key_point" ][ "width" ]


def test_a_letter_the_font_lacks_in_a_key_point_stops_the_first_frame():
    with pytest.raises( ScriptError, match="does not have" ):
        draw( *keyed( key_point="\U0001F600" ), 0.0 )
