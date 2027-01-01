"""The spoken opening: its words, screens and times, and the opening tab."""
import json

import pytest

from cosa.agents.process_explainer import edits, host_command, narrate, opening, run_folder as runs, scenes
from cosa.agents.process_explainer import video as mod
from cosa.agents.process_explainer.draw import draw
from lupin_mcp.demo_video import compose
from lupin_mcp.demo_video.demo_script import ScriptError
from tests.unit.test_process_explainer_redraw import door  # noqa: F401 -- fixture
from tests.unit.test_process_explainer_run_folder import RUN_ID, client, site  # noqa: F401 -- site is a fixture
from tests.unit.test_process_explainer_submit import PERSON, applied, both, submit
from tests.unit.test_process_explainer_video import FRAME, folder, make, quick_recorder, scenes_of, setting, silent  # noqa: F401 -- setting keeps the video in the test's folder

TOPIC = "Today we're talking about why a snooze is not a delete."
CARD  = { "heading": "How a snooze works", "lines": [ "One tap" ], "topic": TOPIC }
MARIA = [ "Hi!", "This is a Lupin AF process explainer.", "I'm Maria." ]
RADIO = "And I'm Mr. Radio."
SAID  = [ *MARIA, RADIO, TOPIC ]


def with_topic( **over ): return { **scenes_of(), "title_card": { **CARD, **over } }


def test_a_file_with_no_topic_sentence_has_no_opening_and_reads_no_setting( monkeypatch ):
    monkeypatch.setattr( opening, "required_text", None )
    assert opening.read_opening( scenes_of() ) is None
    assert opening.read_opening( { "title_card": { "heading": "A" } } ) is None


def test_a_topic_sentence_gives_one_line_a_sentence_two_screens_and_their_silences():
    found = opening.read_opening( { "title_card": { **CARD, "topic": "Today  we\ntalk." } } )
    assert [ ( line[ "speaker" ], line[ "text" ] ) for line in found[ "lines" ] ] == [
        *[ ( "Maria", text ) for text in MARIA ], ( "Mr. Radio", RADIO ), ( "Mr. Radio", "Today we talk." ) ]
    assert found[ "silences" ] == [ 0.0, 0.0, 0.3, 0.0, 1.0 ] and found[ "topic_at" ] == 4
    assert found[ "greetings" ] == [ { "speaker": "Maria", "text": " ".join( MARIA ) }, { "speaker": "Mr. Radio", "text": RADIO } ]
    assert found[ "screens" ] == [ { "heading": "Lupin AF", "lines": [ "Process Explainers", "with Maria and Mr. Radio" ] }, { "heading": CARD[ "heading" ], "lines": [ "One tap" ] } ]


def test_an_opening_screen_is_drawn_until_its_end_and_then_the_chart():
    data    = scenes_of()
    screens = [ { "end": 1.0, "heading": "Lupin AF", "lines": [ "Process Explainers" ] }, { "end": 2.0, "heading": "W" * 60, "lines": [] } ]
    times   = mod.times_for( data, [ 1 ] * 4, start=2.0 )
    first, second, chart = ( draw( data, times, t, screens ) for t in ( 0.5, 1.0, 2.0 ) )
    assert "Lupin AF" in first and "Process Explainers" in first and "W" * 60 in second and "Lupin AF" not in second
    assert "data-element" not in first + second and "data-element" in chart
    with pytest.raises( ScriptError, match="does not have" ):
        draw( data, times, 0.0, [ { "end": 1.0, "heading": "\U0001F600", "lines": [] } ] )


def test_the_video_opens_with_both_screens_speech_and_captions_before_the_first_scene( folder, quick_recorder, monkeypatch ):
    shown, titles = [], []
    real_srt = compose.build_srt
    def build_srt( sentences, durations, starts=None ):
        shown.extend( zip( sentences, starts, durations ) )
        return real_srt( sentences, durations, starts )
    monkeypatch.setattr( compose, "build_srt", build_srt )
    made  = make( folder, silent(), with_topic() )
    first = made[ "times" ][ 0 ][ "start" ]
    assert [ text.split( ": ", 1 )[ 1 ] for text, _, _ in shown[ :5 ] ] == SAID
    assert shown[ 0 ][ 0 ].startswith( "Maria: " ) and shown[ 4 ][ 0 ].startswith( "Mr. Radio: " )
    assert first == pytest.approx( shown[ 4 ][ 1 ] + shown[ 4 ][ 2 ] + 1.0, abs=0.001 )
    assert shown[ 5 ][ 1 ] == pytest.approx( first, abs=0.001 )
    assert made[ "title_seconds" ] == 0.0
    assert compose.read_video_seconds( folder / "preview.mp4" ) == pytest.approx( made[ "times" ][ -1 ][ "end" ], abs=2 * FRAME )
    assert ( folder / mod.NARRATION ).read_text().split( "\n\n" )[ :5 ] == SAID


def test_the_words_a_narrate_run_would_voice_open_with_the_same_ones( site, monkeypatch ):
    data = json.loads( ( site.run / runs.SCENES_NAME ).read_text() )
    data[ "title_card" ] = CARD
    ( site.run / runs.SCENES_NAME ).write_text( json.dumps( data ) )
    assert narrate.spoken_text( site.run, site.repos ).split( "\n\n" )[ :5 ] == SAID


def test_the_view_carries_the_title_card_and_the_series_screen( site ):
    def view(): return client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( view()[ "title_card" ], view()[ "intro" ] ) == ( None, None )
    # The greetings are shown on the opening tab even before there is a topic sentence.
    assert view()[ "greetings" ] == [ { "speaker": "Maria", "text": " ".join( MARIA ) }, { "speaker": "Mr. Radio", "text": RADIO } ]
    data = json.loads( ( site.run / runs.SCENES_NAME ).read_text() )
    data[ "title_card" ] = { "heading": "Only a heading" }
    ( site.run / runs.SCENES_NAME ).write_text( json.dumps( data ) )
    assert ( view()[ "title_card" ], view()[ "intro" ] ) == ( { "heading": "Only a heading", "lines": [], "topic": None }, None )
    data[ "title_card" ] = CARD
    ( site.run / runs.SCENES_NAME ).write_text( json.dumps( data ) )
    body = view()
    assert body[ "title_card" ] == CARD
    assert body[ "intro" ] == { "title": "Lupin AF", "subtitle": "Process Explainers", "hosts": "with Maria and Mr. Radio",
                                "lines": [ { "speaker": "Maria", "text": " ".join( MARIA ) }, { "speaker": "Mr. Radio", "text": RADIO } ] }


def test_a_closing_card_takes_no_topic():
    assert scenes._TITLE_FIELDS[ 1 ].keys() - scenes._CARD_FIELDS[ 1 ].keys() == { "topic" }


def test_a_submit_keeps_the_title_card_unless_the_opening_tab_sends_one( site ):
    data = { **json.loads( site.scene.read_text() ), "title_card": CARD }
    assert applied( data, both(), repos=site.repos )[ "title_card" ] == CARD
    sent = { "heading": " New ", "lines": [ " Two taps ", "  " ], "topic": " Why two taps. " }
    after = edits.apply_submission( data, both(), [], PERSON, site.repos, "Mr. Radio", sent )
    assert after[ "title_card" ] == { "heading": "New", "lines": [ "Two taps" ], "topic": "Why two taps." }
    cleared = edits.apply_submission( data, both(), [], PERSON, site.repos, "Mr. Radio", { **sent, "topic": " " } )
    assert "topic" not in cleared[ "title_card" ]
    with pytest.raises( edits.EditsRefused ):
        edits.apply_submission( data, both(), [], PERSON, site.repos, "Mr. Radio", { **sent, "heading": " " } )


def test_the_submit_door_writes_the_opening_tabs_title_card( door ):
    answer = submit( door, title_card={ "heading": "New", "lines": [], "topic": "Why." } )
    assert answer.status_code == 200, answer.text
    assert json.loads( ( door.run / runs.SCENES_NAME ).read_text() )[ "title_card" ] == { "heading": "New", "lines": [], "topic": "Why." }


def test_a_preview_with_no_opening_counts_the_silent_title_card( monkeypatch ):
    monkeypatch.setattr( host_command, "required_non_negative_float", lambda key, config_mgr=None: { host_command.TITLE_KEY: 4.0, host_command.CLOSING_KEY: 3.0 }[ key ] )
    data = scenes_of()
    said = sum( len( line[ "text" ].split() ) for scene in data[ "scenes" ] for line in scene[ "lines" ] ) * 60 / 203.9
    assert host_command.preview_seconds( data ) == pytest.approx( said + 7.0, abs=0.01 )
