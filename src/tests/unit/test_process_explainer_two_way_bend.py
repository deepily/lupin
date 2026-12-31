"""Pins where a two-way arrow's first bend may start, so it never runs back into the head."""

import json
import re

import cosa.utils.util as cu
from cosa.agents.process_explainer import draw as draw_module
from cosa.agents.process_explainer.style import STYLE_FILE

STYLE = json.load( open( cu.get_project_root() + STYLE_FILE ) )


def line_of( points, two_way ):
    """The SVG path of the line of one arrow through the points."""
    arrow = { "data": { "name": "n", "from": "a", "to": "b", "two_way": two_way }, "points": points, "middle": None }
    path  = re.search( r'<path d="(M[^"]+)" fill="none"', draw_module._draw_line( arrow, STYLE[ "arrow" ], STYLE ) ).group( 1 )
    return path


def test_a_two_way_arrows_first_bend_starts_no_nearer_the_start_than_the_head_ends():
    head = STYLE[ "arrow" ][ "head" ]
    path = line_of( [ ( 0, 0 ), ( 0, 30 ), ( 100, 30 ) ], True )
    start, first = re.match( r"M0,([\d.]+) L0,([\d.]+) Q", path ).groups()
    assert float( start ) == head and head < 30
    assert float( first ) >= float( start ), path


def test_the_same_bend_on_a_one_way_arrow_may_start_a_head_closer_to_the_start():
    path = line_of( [ ( 0, 0 ), ( 0, 30 ), ( 100, 30 ) ], False )
    start, first = re.match( r"M0,([\d.]+) L0,([\d.]+) Q", path ).groups()
    assert float( start ) == 0 and float( first ) == 30 - STYLE[ "arrow" ][ "radius" ]
