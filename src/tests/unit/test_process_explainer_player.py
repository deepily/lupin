"""One scene drawn for the page, against the preview, and the door that serves it."""

import json

import pytest

from cosa.agents.process_explainer import player, run_folder as runs, video as mod, voices
from cosa.agents.process_explainer.draw import draw, split_font
from cosa.utils.file_hash import file_sha256
from lupin_mcp.demo_video import compose
from lupin_mcp.demo_video.demo_script import ScriptError
from tests.unit.test_process_explainer_opening import with_topic
from tests.unit.test_process_explainer_redraw import door  # noqa: F401 -- fixture
from tests.unit.test_process_explainer_run_folder import RUN_ID, client, site  # noqa: F401 -- site is a fixture
from tests.unit.test_process_explainer_submit import both
from tests.unit.test_process_explainer_video import SENTENCES, scenes_of, setting  # noqa: F401 -- setting keeps the speech service untouched

FPS = compose.FRAME_RATE


def previewed( data, monkeypatch, folder ):
    """The times and screens the preview's recorder is given, with nothing drawn."""
    seen = {}
    def record( scenes, times, output, on_progress, should_stop, screens=None, pieces=None, workers=1 ):
        seen.update( times=times, screens=screens )
    monkeypatch.setattr( mod, "record_video", record )
    monkeypatch.setattr( mod, "_check_tools", lambda: None )
    monkeypatch.setattr( mod, "resolve_output_path", lambda path, root: folder / "preview.mp4" )
    mod.make_video( data, voices.PacingVoice(), folder / "preview.mp4", lambda *_: None, lambda *_: None, lambda: False )
    return seen


def test_a_drawing_gives_up_its_font_and_takes_it_back():
    seen = draw( scenes_of(), [ { "start": 0, "end": 1, "lines": [ { "start": 0, "end": 1 } ] }, { "start": 1, "end": 2, "lines": [ { "start": 1, "end": 2 } ] * 3 } ], 0 )
    font, bare = split_font( seen )
    assert font.startswith( "<style>@font-face" ) and "@font-face" not in bare and "viewBox" in bare
    head, rest = bare.split( "\n", 1 )
    assert f"{head}\n{font}\n{rest}" == seen


@pytest.mark.parametrize( "data", [ scenes_of(), with_topic( topic="Why it matters." ) ], ids=[ "plain", "opening" ] )
def test_a_scene_plays_the_frames_and_times_the_preview_draws( data, monkeypatch, tmp_path ):
    seen = previewed( data, monkeypatch, tmp_path )
    shown = player.show_scene( data, "trace-ab" )
    span  = seen[ "times" ][ 1 ]
    begin = next( frame for frame in range( 100_000 ) if frame / FPS >= round( span[ "start" ], 6 ) )
    assert ( shown[ "fps" ], shown[ "width" ], shown[ "height" ], shown[ "start" ] ) == ( FPS, 1920, 1080, 0 )
    assert shown[ "end" ] == pytest.approx( span[ "end" ] - span[ "start" ], abs=0.001 )
    assert [ ( c[ "start" ], c[ "end" ] ) for c in shown[ "captions" ] ] == [ ( round( l[ "start" ] - span[ "start" ], 3 ), round( l[ "end" ] - span[ "start" ], 3 ) ) for l in span[ "lines" ] ]
    assert [ c[ "text" ] for c in shown[ "captions" ] ] == SENTENCES[ 1: ]
    assert shown[ "frames" ][ 0 ][ "at" ] == 0 and len( shown[ "frames" ] ) > 1
    playing = None
    for number in range( round( shown[ "end" ] * FPS ) - 1 ):
        playing = next( ( f[ "svg" ] for f in shown[ "frames" ] if f[ "at" ] == round( number / FPS, 3 ) ), playing )
        assert playing == split_font( draw( data, seen[ "times" ], ( begin + number ) / FPS, seen[ "screens" ] ) )[ 1 ]


def test_the_captions_name_who_speaks():
    data = scenes_of()
    data[ "scenes" ][ 1 ][ "lines" ][ 0 ][ "speaker" ] = "Maria"
    assert [ c[ "speaker" ] for c in player.show_scene( data, "trace-ab" )[ "captions" ] ] == [ "Maria", "Mr. Radio", "Mr. Radio" ]


def ask( door, scene="a-tap", sha=None, scenes=None, **more ):
    body = { "scenes_sha256": sha or file_sha256( door.run / runs.SCENES_NAME ), "scenes": scenes or both(), "scene": scene, **more }
    return door.client.post( "/api/explainers/frames", params={ "id": RUN_ID }, json=body )


def held( door ): return { path.name: path.read_bytes() for path in door.run.iterdir() if path.is_file() }


def test_the_door_draws_the_page_as_submit_would_save_it_and_saves_nothing( door ):
    before = held( door )
    tabs   = both()
    tabs[ 0 ][ "boxes" ][ 0 ] = "Ann types new words here."
    answer = ask( door, scenes=tabs )
    assert answer.status_code == 200, answer.text
    assert answer.json()[ "captions" ][ 0 ][ "text" ] == "Ann types new words here."
    assert held( door ) == before and door.flow.given == []


@pytest.mark.parametrize( "sent, status, code", [
    ( { "sha": "0" * 64 }, 409, "changed" ),
    ( { "scene": "nowhere" }, 409, "changed" ),
    ( { "scenes": [ { **both()[ 0 ], "boxes": [] } ] }, 409, "changed" ),
] )
def test_the_door_refuses_a_page_that_no_longer_fits( door, sent, status, code ):
    answer = ask( door, **sent )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( status, code ), answer.text


def test_the_door_says_which_box_cannot_be_drawn( door ):
    tabs = both()
    tabs[ 0 ][ "boxes" ][ 0 ] = "word " * 100 + "."
    answer = ask( door, scenes=tabs )
    assert answer.status_code == 422 and answer.json()[ "detail" ][ "refusals" ][ 0 ][ "box" ] == 1, answer.text


def test_a_chart_that_cannot_be_drawn_is_refused_in_words( door, monkeypatch ):
    def fails( scenes, name ): raise ScriptError( "a label is too wide" )
    monkeypatch.setattr( player, "show_scene", fails )
    answer = ask( door )
    assert answer.status_code == 422
    assert answer.json()[ "detail" ][ "refusals" ] == [ { "scene": "a-tap", "box": None, "message": "a label is too wide" } ]


def test_a_caption_reads_as_the_videos_does():
    data = scenes_of()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ] = 'Ann <break time="0.3s"/> asks {why}.'
    text = player.show_scene( data, "still-ab" )[ "captions" ][ 0 ][ "text" ]
    assert text == compose.caption_text( 'Ann <break time="0.3s"/> asks {why}.' ) and "<" not in text and "{" not in text
