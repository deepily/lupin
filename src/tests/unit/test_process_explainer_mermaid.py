"""Tests of the process explainer's charts as Mermaid text."""

import json

import pytest

import cosa.utils.util as cu
from cosa.agents.process_explainer.mermaid import write_mermaid

FOLDER  = cu.get_project_root() + "/src/tests/unit/fixtures/process_explainer/"
FIXTURE = json.load( open( FOLDER + "cascaded-review.scenes.json" ) )


def at( column, row=1, label="Box", kind="cell", **more ): return { "column": column, "row": row, "label": label, "kind": kind, **more }


def write( places, *arrows, shows=None ):
    """The text of one scene with these elements, without its first two lines."""
    data = { "elements": { name: { "one": place } for name, place in places.items() }, "arrows": { "one": list( arrows ) }, "scenes": [ { "name": "s", "state": "one", "shows": shows or list( places ) } ] }
    return write_mermaid( data )[ 0 ].split( "\n", 2 )[ 2 ]


@pytest.mark.parametrize( "number, name", enumerate( scene[ "name" ] for scene in FIXTURE[ "scenes" ] ) )
def test_each_scene_of_the_fixture_gives_its_committed_text( number, name ):
    assert write_mermaid( FIXTURE )[ number ] == open( FOLDER + f"cascaded-review.{name}.mmd" ).read()


def test_every_element_and_arrow_of_a_scene_is_named_once_and_nothing_else():
    for scene, text in zip( FIXTURE[ "scenes" ], write_mermaid( FIXTURE ), strict=True ):
        lines  = [ line.strip() for line in text.splitlines() ]
        named  = [ line.split( " = " )[ 1 ].rsplit( " (", 1 )[ 0 ] for line in lines if " = " in line ]
        arrows = [ arrow[ "name" ] for arrow in FIXTURE[ "arrows" ][ scene[ "state" ] ] if { arrow[ "from" ], arrow[ "to" ] } <= set( scene[ "shows" ] ) ]
        assert sorted( named ) == sorted( scene[ "shows" ] )
        assert [ line.removeprefix( "%% arrow " ) for line in lines if line.startswith( "%% arrow" ) ] == arrows
        assert sum( "-->" in line for line in lines ) == len( arrows )
        for name in scene[ "shows" ]: assert f'["{FIXTURE[ "elements" ][ name ][ scene[ "state" ] ][ "label" ]}"]' in text


def test_an_element_keeps_its_id_in_every_scene():
    ids = { tuple( line.split( "%% " )[ 1 ].split( " (" )[ 0 ].split( " = " ) ) for text in write_mermaid( FIXTURE ) for line in text.splitlines() if " = " in line }
    assert len( ids ) == len( { number for number, _ in ids } ) == len( { name for _, name in ids } ) == len( FIXTURE[ "elements" ] )


@pytest.mark.parametrize( "label, written", [
    ( 'say "end"', "say #34;end#34;" ), ( "end", "end" ), ( "a [b] {c} |d|", "a #91;b#93; #123;c#125; #124;d#124;" ), ( "<b>x</b> & y", "#60;b#62;x#60;#47;b#62; #38; y" ),
    ( "#34; `x` *y* _z_", "#35;34#59; #96;x#96; #42;y#42; #95;z#95;" ), ( "%%{init: x}%%", "#37;#37;#123;init#58; x#125;#37;#37;" ), ( "1. first", "#49;. first" ), ( "12) last", "#49;2) last" ),
    ( "- item - two", "#45; item - two" ), ( "3 boxes, 1.5 each (it's so!)", "3 boxes, 1.5 each (it's so!)" ), ( " two\n  lines ", "two lines" ), ( "Prüfung → ok", "Prüfung #8594; ok" ),
] )
def test_no_mark_in_a_name_or_label_can_break_the_text( label, written ):
    text = write( { label: at( 1, label=label ), "b": at( 3 ) }, { "name": label, "from": label, "to": "b", "label": label } )
    assert text == f'    %% e1 = {written} (cell, column 1, row 1, 1 x 1)\n    e1["{written}"]\n    %% e2 = b (cell, column 3, row 1, 1 x 1)\n    e2["Box"]\n    %% arrow {written}\n    e1 -->|"{written}"| e2\n'


def test_an_arrow_shows_only_with_both_its_ends_and_may_have_no_label():
    places = { "a": at( 1 ), "b": at( 2 ), "c": at( 3 ) }
    arrows = [ { "name": "ab", "from": "a", "to": "b" }, { "name": "bc", "from": "b", "to": "c" }, { "name": "ca", "from": "c", "to": "a" } ]
    assert write( places, *arrows, shows=[ "a", "b" ] ).endswith( '    e2["Box"]\n    %% arrow ab\n    e1 --> e2\n' )


def test_an_element_is_written_in_the_smallest_group_that_holds_all_of_it():
    text = write( { "in": at( 2, 2, "In" ), "outer": at( 1, label="Outer", kind="group", width=4, height=4 ), "inner": at( 2, 2, "Inner", "group", width=2 ), "across": at( 4, 2, "Across", width=2 ), "empty": at( 6, label="Empty", kind="group" ) } )
    assert text == "\n".join( [
        "    %% e2 = outer (group, column 1, row 1, 4 x 4)", '    subgraph e2["Outer"]',
        "        %% e3 = inner (group, column 2, row 2, 2 x 1)", '        subgraph e3["Inner"]',
        "            %% e1 = in (cell, column 2, row 2, 1 x 1)", '            e1["In"]',
        "        end", "    end",
        "    %% e4 = across (cell, column 4, row 2, 2 x 1)", '    e4["Across"]',
        "    %% e5 = empty (group, column 6, row 1, 1 x 1)", '    e5["Empty"]', "" ] )


def test_of_two_groups_on_the_same_cells_the_first_is_the_outer_one():
    text = write( { "one": at( 1, kind="group" ), "two": at( 1, kind="group" ), "a": at( 1 ) } )
    assert [ line.strip().split( " (" )[ 0 ] for line in text.splitlines() if "%%" in line or line.strip() == "end" ] == [ "%% e1 = one", "%% e2 = two", "%% e3 = a", "end", "end" ]


def test_a_boxs_detail_lines_follow_its_label_in_the_node_text():
    text = write( { "a": at( 1, label="Gate", kind="service", detail=[ "decides every call", "and records it" ] ), "b": at( 3, label="Plain" ) } )
    assert '["Gate<br/>decides every call<br/>and records it"]' in text and '["Plain"]' in text


def test_a_two_way_arrow_is_written_with_a_head_at_each_end():
    text = write( { "a": at( 1 ), "b": at( 3 ) }, { "name": "n", "from": "a", "to": "b", "two_way": True, "label": "ask" }, { "name": "m", "from": "b", "to": "a" } )
    assert " <-->|\"ask\"| " in text and text.count( "-->" ) == 2 and text.count( "<-->" ) == 1


def test_a_status_is_named_in_the_comment_of_its_element_and_of_its_arrow():
    text = write( { "a": at( 1, status="planned" ), "b": at( 3 ) }, { "name": "n", "from": "a", "to": "b", "status": "built, switched off" } )
    assert "(cell, column 1, row 1, 1 x 1, planned)" in text and "%% arrow n (built, switched off)" in text
    assert "1 x 1)" in text
