"""The kernel map of the addendum, drawn from a scene file with the new kinds and tags."""

import json
import subprocess
from xml.etree import ElementTree

import cosa.utils.util as cu
from cosa.agents.process_explainer import layout, scenes
from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.layout import lay_out
from cosa.rest.routers._scope_registry import ScopeConfig

MAP    = cu.get_project_root() + "/src/tests/unit/fixtures/process_explainer/kernel-architecture.scenes.json"
STYLE  = json.load( open( cu.get_project_root() + "/src/conf/process-explainer-style.json" ) )
SVG    = "{http://www.w3.org/2000/svg}"
TIMES  = [ { "start": 0, "end": 4, "lines": [ { "start": 0, "end": 4 } ] } ]
DATA   = json.load( open( MAP, encoding="utf-8" ) )
NAMES  = ( "browser", "api", "postgres", "sockets", "inbox", "sessions", "engine", "model", "hook", "gate", "trust-gate", "box", "programs", "disk" )


def test_the_map_holds_the_boxes_and_the_frames_of_the_addendum():
    kinds = { name: states[ "now" ][ "kind" ] for name, states in DATA[ "elements" ].items() }
    assert len( kinds ) == 17 and set( NAMES ) <= set( kinds )
    assert sorted( name for name, kind in kinds.items() if kind == "group" ) == [ "engine-frame", "kernel", "lupin" ]
    assert { kinds[ "postgres" ], kinds[ "inbox" ], kinds[ "disk" ] } == { "store" } and kinds[ "model" ] == "outside"
    assert { kinds[ "api" ], kinds[ "sockets" ], kinds[ "sessions" ], kinds[ "gate" ] } == { "service" }
    assert { kinds[ "engine" ], kinds[ "hook" ], kinds[ "trust-gate" ], kinds[ "box" ], kinds[ "programs" ] } == { "process" }


def test_every_arrow_of_the_eight_steps_is_drawn_with_its_two_way_ones_marked():
    arrows = DATA[ "arrows" ][ "now" ]
    assert len( arrows ) == 16
    assert sorted( arrow[ "name" ] for arrow in arrows if arrow.get( "two_way" ) ) == [ "engine-to-model", "engine-to-programs", "hook-to-gate" ]
    assert sorted( arrow[ "label" ] for arrow in arrows if arrow.get( "label", "" ).isdigit() ) == sorted( "1 1 2 2 3 3 4 5 6 6 7 7 8".split() )
    drawn = lay_out( DATA, STYLE )[ 0 ][ "arrows" ]
    assert len( drawn ) == 16 and all( len( arrow[ "points" ] ) >= 2 for arrow in drawn )


def test_the_trust_gate_and_the_box_are_marked_switched_off_on_the_box_and_on_the_arrows_into_them():
    marked = sorted( name for name, states in DATA[ "elements" ].items() if "status" in states[ "now" ] )
    assert marked == [ "box", "trust-gate" ]
    assert sorted( arrow[ "name" ] for arrow in DATA[ "arrows" ][ "now" ] if "status" in arrow ) == [ "gate-to-trust-gate", "trust-gate-to-box" ]
    svg = draw( DATA, TIMES, 1 )
    assert svg.count( ">built, switched off<" ) == 4 and svg.count( 'stroke-dasharray="9 6"' ) >= 4


def test_the_map_fits_its_canvas_and_the_picture_has_the_frame_of_the_canvas():
    frame = layout.find_frame( DATA[ "grid" ] )
    assert ( frame[ "width" ], frame[ "height" ], frame[ "reserve" ] ) == ( 3200, 1800, 0 )
    assert 'viewBox="0 0 3200 1800" width="1920" height="1080"' in draw( DATA, TIMES, 1 )
    boxes = [ element[ "box" ] for element in lay_out( DATA, STYLE )[ 0 ][ "elements" ].values() ]
    assert min( box[ 0 ] for box in boxes ) >= 0 and max( box[ 2 ] for box in boxes ) <= 3200 and max( box[ 3 ] for box in boxes ) <= 1800


def test_the_tags_of_the_two_arrows_touch_no_box_and_those_of_the_two_boxes_touch_only_their_own():
    root  = ElementTree.fromstring( draw( DATA, TIMES, 1 ) )
    tags  = [ ( float( rect.get( "x" ) ), float( rect.get( "y" ) ), float( rect.get( "x" ) ) + float( rect.get( "width" ) ), float( rect.get( "y" ) ) + float( rect.get( "height" ) ) )
              for rect in root.iter( SVG + "rect" ) if float( rect.get( "rx", 0 ) ) == STYLE[ "status" ][ "height" ] / 2 ]
    solid = [ element[ "box" ] for element in lay_out( DATA, STYLE )[ 0 ][ "elements" ].values() if element[ "kind" ] != "group" ]
    touched = sorted( sum( layout.meets( tag, box ) for box in solid ) for tag in tags )
    assert len( tags ) == 4 and touched == [ 0, 0, 1, 1 ]


def test_the_map_passes_the_scene_file_reader_when_its_explainer_exists( tmp_path ):
    root = tmp_path / "planning-is-prompting"
    page = root / "docs/explainer/2026.12.14-how-a-cascaded-plan-review-works.md"
    page.parent.mkdir( parents=True )
    page.write_text( "the gate is asked before every tool call", encoding="utf-8" )
    subprocess.run( [ "git", "init", "-q", str( root ) ], check=True )
    repos = { "planning-is-prompting": ScopeConfig( name="planning-is-prompting", root=str( root ), allowed_prefixes=() ) }
    assert scenes.check_scenes( DATA, repos ) is DATA


def test_every_box_and_arrow_of_the_map_says_where_its_claim_comes_from():
    boxes  = { name: states[ "now" ] for name, states in DATA[ "elements" ].items() if states[ "now" ][ "kind" ] != "group" }
    assert len( boxes ) == 14 and all( place[ "source" ] for place in boxes.values() )
    assert all( arrow[ "source" ] for arrow in DATA[ "arrows" ][ "now" ] )
    marked = [ thing[ "source" ] for thing in [ *boxes.values(), *DATA[ "arrows" ][ "now" ] ] if "status" in thing ]
    assert len( marked ) == 4 and all( source[ "setting" ] == { "kernel gate reader": "strings" } for source in marked )


def test_the_code_names_of_the_map_are_the_four_the_addendum_gives():
    named = sorted( thing[ "source" ][ "code" ] for thing in [ *( states[ "now" ] for states in DATA[ "elements" ].values() ), *DATA[ "arrows" ][ "now" ] ] if "code" in thing.get( "source", {} ) )
    assert named == [ "unified-headless-wrapper:uhw_kernel.gate.decide", "unified-headless-wrapper:uhw_kernel.shim.jetski_family_hook.run",
                      "unified-headless-wrapper:uhw_kernel.shim.jetski_family_hook.send_over_socket", "unified-headless-wrapper:uhw_trust_gate.act_rules.match_acts" ]
