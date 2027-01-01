"""The times of an explainer's scenes agree with what compose() makes of the same speech."""

import json
import math
import re
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from cosa.agents.process_explainer.timing import times_for
from lupin_mcp.demo_video import compose

FRAME   = 1 / compose.FRAME_RATE
REVIEW  = json.load( open( cu.get_project_root() + "/src/tests/unit/fixtures/process_explainer/cascaded-review.scenes.json" ) )
SAMPLES = ( 40001, 67333, 23999, 51007, 88888, 31415, 72001 )   # lengths of speech that are no whole number of frames or milliseconds


def scenes_of( *counts ):
    """As much of a scene file as times_for reads: one scene per count, with that many lines."""
    return { "scenes": [ { "lines": [ { "text": f"Scene {scene} says line {line}." } for line in range( count ) ] } for scene, count in enumerate( counts ) ] }


class MeasuredVoice:
    """A silent voice whose lines last the lengths given, in samples."""

    def __init__( self, samples ): self.samples = samples

    async def generate_segment_audio( self, segment, index, language="en" ):
        return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=bytes( 2 * self.samples[ index ] ), success=True )


def test_each_line_starts_as_the_one_before_it_ends_and_each_scene_as_the_one_before_it_ends():
    assert times_for( scenes_of( 1, 3, 1 ), [ 2.0, 1.0, 0.5, 4.0, 3.0 ] ) == [
        { "start": 0.0, "end": 2.0,  "lines": [ { "start": 0.0, "end": 2.0 } ] },
        { "start": 2.0, "end": 7.5,  "lines": [ { "start": 2.0, "end": 3.0 }, { "start": 3.0, "end": 3.5 }, { "start": 3.5, "end": 7.5 } ] },
        { "start": 7.5, "end": 10.5, "lines": [ { "start": 7.5, "end": 10.5 } ] },
    ]


def test_one_scene_with_one_line_lasts_as_long_as_the_line():
    assert times_for( scenes_of( 1 ), [ 1.25 ] ) == [ { "start": 0.0, "end": 1.25, "lines": [ { "start": 0.0, "end": 1.25 } ] } ]


def test_an_end_is_the_very_number_the_next_start_is():
    # Sums of such lengths differ in the last digit when they are added in another order.
    times = times_for( scenes_of( 2, 1, 4 ), [ samples / compose.SAMPLE_RATE for samples in SAMPLES ] )
    lines = [ line for time in times for line in time[ "lines" ] ]
    assert times[ 0 ][ "start" ] == 0
    assert [ time[ "end" ] for time in times[ :-1 ] ] == [ time[ "start" ] for time in times[ 1: ] ]
    assert [ line[ "end" ] for line in lines[ :-1 ] ] == [ line[ "start" ] for line in lines[ 1: ] ]
    assert times[ -1 ][ "end" ] == lines[ -1 ][ "end" ] == pytest.approx( sum( SAMPLES ) / compose.SAMPLE_RATE )


@pytest.mark.parametrize( "count", [ 0, 3, 5 ] )
def test_there_must_be_one_length_per_line( count ):
    with pytest.raises( ValueError, match=f"The scenes have 4 lines, but there are {count} lengths" ): times_for( scenes_of( 1, 3 ), [ 1.0 ] * count )


@pytest.mark.parametrize( "seconds", [ 0, 0.0, -1.5, math.nan, math.inf ] )
def test_a_line_without_a_length_is_refused_by_its_number( seconds ):
    with pytest.raises( ValueError, match=f"Line 3 must last a finite number of seconds above 0, got {seconds}" ): times_for( scenes_of( 2, 2 ), [ 1.0, 1.0, seconds, 1.0 ] )


def test_place_sentences_holds_no_picture_for_these_starts():
    seconds = [ samples / compose.SAMPLE_RATE for samples in SAMPLES ]
    starts, holds = compose.place_sentences( seconds, [ None ] * len( seconds ) )
    assert holds == []
    assert [ line[ "start" ] for time in times_for( scenes_of( 3, 4 ), seconds ) for line in time[ "lines" ] ] == pytest.approx( starts, abs=1e-9 )


def caption_starts( monkeypatch, folder, scenes, voice, **cards ):
    """Join with the real compose(), and read when the captions start and how long the video is."""
    seen = []
    build_srt = compose.build_srt
    with monkeypatch.context() as patch:
        patch.setattr( compose, "build_srt", lambda *args: seen.append( build_srt( *args ) ) or seen[ -1 ] )
        seconds = sum( voice.samples ) / compose.SAMPLE_RATE
        subprocess.run( [ "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=red:size=64x36:rate={compose.FRAME_RATE}:duration={seconds}", str( folder / "drawn.mp4" ) ], check=True )
        ( folder / "narration.txt" ).write_text( "\n\n".join( line[ "text" ] for scene in scenes[ "scenes" ] for line in scene[ "lines" ] ), encoding="utf-8" )
        written = compose.compose( folder / "drawn.mp4", folder / "narration.txt", "io/demo-videos/joined.mp4", tts_client=voice, project_root=str( folder ), **cards )
    clock = re.findall( r"(\d\d):(\d\d):(\d\d),(\d{3}) -->", seen[ 0 ] )
    return [ int( hours ) * 3600 + int( minutes ) * 60 + int( whole ) + int( millis ) / 1000 for hours, minutes, whole, millis in clock ], compose.read_video_seconds( written )


@pytest.mark.parametrize( "title, closing", [ ( 0, 0 ), ( 1.5, 0 ), ( 1.5, 0.7 ) ] )
def test_the_captions_of_the_joined_video_start_with_the_lines( tmp_path, monkeypatch, title, closing ):
    scenes = scenes_of( 2, 1, 4 )
    ( tmp_path / "cards.json" ).write_text( json.dumps( { "title": { "heading": "Before" }, "closing": { "heading": "After" } } ), encoding="utf-8" )
    starts, seconds = caption_starts( monkeypatch, tmp_path, scenes, MeasuredVoice( SAMPLES ), cards_path=tmp_path / "cards.json", title_seconds=title, closing_seconds=closing )
    times = times_for( scenes, [ samples / compose.SAMPLE_RATE for samples in SAMPLES ] )
    # A caption file counts in milliseconds, so this is closer than one frame.
    assert starts  == pytest.approx( [ title + line[ "start" ] for time in times for line in time[ "lines" ] ], abs=0.001 )
    assert seconds == pytest.approx( title + times[ -1 ][ "end" ] + closing, abs=FRAME )


def test_the_hand_written_scene_file_gets_a_time_for_every_line():
    counts = [ len( scene[ "lines" ] ) for scene in REVIEW[ "scenes" ] ]
    times  = times_for( REVIEW, [ 2.0 ] * sum( counts ) )
    assert [ len( time[ "lines" ] ) for time in times ] == counts
    assert times[ -1 ][ "end" ] == 2 * sum( counts )


def test_a_silence_moves_what_comes_after_it_and_ends_neither_line():
    times = times_for( scenes_of( 2, 1 ), [ 1.0, 2.0, 1.5 ], [ 0.5, 0.25, 0.0 ] )
    assert [ ( line[ "start" ], line[ "end" ] ) for time in times for line in time[ "lines" ] ] == [ ( 0.0, 1.0 ), ( 1.5, 3.5 ), ( 3.75, 5.25 ) ]
    assert [ ( time[ "start" ], time[ "end" ] ) for time in times ] == [ ( 0.0, 3.75 ), ( 3.75, 5.25 ) ]


def test_the_last_silence_ends_the_last_scene_and_no_line():
    times = times_for( scenes_of( 1, 1 ), [ 1.0, 2.0 ], [ 0.5, 1.0 ] )
    assert [ ( time[ "start" ], time[ "end" ], time[ "lines" ][ 0 ][ "end" ] ) for time in times ] == [ ( 0.0, 1.5, 1.0 ), ( 1.5, 4.5, 3.5 ) ]
