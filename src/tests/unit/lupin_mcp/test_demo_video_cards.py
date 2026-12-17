"""Unit tests for the cards file, the card lengths and the sentence groups of a demo video."""

import json
import math

import pytest

from lupin_mcp.demo_video import cards as mod, compose


def write( tmp_path, data ):
    path = tmp_path / "cards.json"
    path.write_text( data if isinstance( data, str ) else json.dumps( data ), encoding="utf-8" )
    return path


def test_a_full_cards_file_is_read_with_blank_lines_dropped( tmp_path ):
    path = write( tmp_path, { "title": { "heading": " Fix ", "lines": [ "P1", " ", " one " ] }, "closing": { "heading": "Done" },
                              "chapters": [ { "at": " #go ", "caption": " Go " } ] } )
    assert mod.read_cards( path ) == { "title": { "heading": "Fix", "lines": [ "P1", "one" ] }, "closing": { "heading": "Done", "lines": [] },
                                       "chapters": [ { "at": "#go", "caption": "Go" } ] }


def test_an_empty_object_is_a_cards_file_with_nothing_in_it( tmp_path ):
    assert mod.read_cards( write( tmp_path, { } ) ) == { "title": None, "closing": None, "chapters": [] }


@pytest.mark.parametrize( "data, message", [
    ( "not json", "Cards file unusable" ),
    ( "[]", "top level must be an object" ),
    ( { "title": "Fix" }, "title must be an object with a heading" ),
    ( { "title": { "heading": " " } }, "title must be an object with a heading" ),
    ( { "closing": { "heading": "x", "lines": "one" } }, "closing lines must be a list of text" ),
    ( { "closing": { "heading": "x", "lines": [ 1 ] } }, "closing lines must be a list of text" ),
    ( { "chapters": { } }, "chapters must be a list" ),
    ( { "chapters": [ "go" ] }, "chapter 1 needs text" ),
    ( { "chapters": [ { "at": "a", "caption": "b" }, { "at": "a", "caption": " " } ] }, "chapter 2 needs text" ),
    ( { "chapters": [ { "at": "Title", "caption": "b" } ] }, "cannot be 'Title'" ),
    ( { "chapters": [ { "at": "closing", "caption": "b" } ] }, "cannot be 'closing'" ),
] )
def test_a_bad_cards_file_is_refused_and_names_the_file( tmp_path, data, message ):
    with pytest.raises( ValueError, match=message ) as raised:
        mod.read_cards( write( tmp_path, data ) )
    assert "cards.json" in str( raised.value )


def test_a_missing_cards_file_is_refused( tmp_path ):
    with pytest.raises( ValueError, match="Cards file unusable" ):
        mod.read_cards( tmp_path / "none.json" )


@pytest.mark.parametrize( "setting, voice, expected", [ ( 0, 9, 0.0 ), ( -1, 9, 0.0 ), ( 4, 1, 4 ), ( 4, 6, 6 ) ] )
def test_a_card_lasts_its_length_or_its_voice_and_a_zero_length_omits_it( setting, voice, expected ):
    assert mod.card_length( setting, voice ) == expected


def test_a_time_moves_by_the_holds_before_its_frame_only():
    holds = [ ( 9, 15 ), ( 49, 25 ) ]
    assert mod.finished_time( 0.0, holds, 25 ) == 0.0
    assert mod.finished_time( 0.4, holds, 25 ) == pytest.approx( 1.0 )   # frame 10 is after frame 9
    assert mod.finished_time( 0.36, holds, 25 ) == 0.36                  # frame 9 is the held frame itself
    assert mod.finished_time( 2.0, holds, 25 ) == pytest.approx( 3.6 )


def test_a_chapter_on_a_marked_action_starts_with_its_sentence_after_several_holds():
    times         = [ 2.0, 4.0, 6.0, 7.0 ]
    starts, holds = compose.place_sentences( [ 5.0, 5.0, 4.0, 1.0 ], times )
    assert len( holds ) == 3
    assert [ mod.finished_time( time, holds, compose.FRAME_RATE ) for time in times ] == pytest.approx( starts )


@pytest.mark.parametrize( "anchors, groups", [
    ( [ None ], [ "main" ] ),
    ( [ "Title", None, "btn", None, "CLOSING", None ], [ "title", "title", "main", "main", "closing", "closing" ] ),
    ( [ "closing" ], [ "closing" ] ),
    ( [ None, "btn", "other" ], [ "main", "main", "main" ] ),
] )
def test_sentences_fall_into_title_main_and_closing( anchors, groups ):
    assert mod.group_sentences( anchors ) == groups


@pytest.mark.parametrize( "anchors, message", [
    ( [ None, "title" ], "first paragraph" ),
    ( [ "closing", "btn" ], "last mark" ),
    ( [ "closing", "closing" ], "last mark" ),
] )
def test_marks_out_of_order_are_refused( anchors, message ):
    with pytest.raises( ValueError, match=message ):
        mod.group_sentences( anchors )


@pytest.mark.parametrize( "value, expected", [ ( 0, 0.0 ), ( "2.5", 2.5 ) ] )
def test_a_card_length_is_a_float( value, expected ):
    assert mod.non_negative_seconds( value, "x" ) == expected


@pytest.mark.parametrize( "value", [ -0.1, math.inf, math.nan ] )
def test_a_negative_or_infinite_card_length_is_refused( value ):
    with pytest.raises( ValueError, match="x must be a finite number" ):
        mod.non_negative_seconds( value, "x" )
