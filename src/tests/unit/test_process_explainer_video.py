"""A process explainer's video: one path for the preview and the narration."""

import json
import math
import os
import shutil
import subprocess
from types import SimpleNamespace
from pathlib import Path

import pytest

from cosa.agents.demo_narration.job import CLOSING_KEY, TITLE_KEY
from cosa.agents.demo_narration.video_folder import is_narrated
from cosa.agents.podcast_generator import tts_client
from cosa.agents.podcast_generator.tts_client import PodcastTTSClient, TTSSegmentResult
from cosa.agents.process_explainer import video as mod
from cosa.agents.process_explainer import voices
from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.record import DRAWN_NAME
from cosa.agents.process_explainer.timing import times_for
from lupin_mcp.demo_video import compose
from lupin_mcp.demo_video.demo_script import ScriptError

FRAME     = 1 / compose.FRAME_RATE
SENTENCES = [ "Ann asks.", "Bob reads what she wrote.", "He answers.", "Both are done." ]
RATE      = 600     # words a minute, so that a test's video is short
CARDS     = { "title_card": { "heading": "Before", "lines": [ "One question" ] }, "closing_card": { "heading": "After" } }
MADE      = [ "cards.json", "drawn.mp4", "narration.txt" ]


def place( column, label ): return { "now": { "column": column, "row": 1, "label": label, "kind": "person" } }


def scene( motion, shows, lines, **more ):
    return { "name": f"{motion}-{shows}", "motion": motion, "state": "now", "shows": list( shows ), "quote": "q", "lines": [ { "text": text } for text in lines ], "pause": 0, **more }


def scenes_of( texts=tuple( SENTENCES ), label="Ann", **more ):
    """A chart of two people in two scenes; the second scene has all lines but the first."""
    return { "title": "T", "explainer": "r/e.md", "target_seconds": 9, "grid": { "columns": 5, "rows": 1 }, "misreadings": [], "states": [ "now" ],
             "elements": { "a": place( 1, label ), "b": place( 5, "Bob" ) }, "arrows": { "now": [ { "name": "ask", "from": "a", "to": "b" } ] },
             "scenes": [ scene( "still", "ab", texts[ :1 ] ), scene( "trace", "ab", texts[ 1: ], route=[ "a", "b" ] ) ], **more }


class CountingClient( PodcastTTSClient ):
    """The paid client with its one call to the service replaced by one that counts."""

    def __init__( self, failing=(), cut_off=() ):
        super().__init__( api_key="not-a-key", max_retries=1 )
        self.failing = failing
        self.cut_off = cut_off
        self.bought  = []
        self.voices  = []

    async def _generate_via_websocket( self, text, voice_config ):
        if text in self.failing: raise RuntimeError( "the service said no" )
        self.bought.append( text )
        self.voices.append( voice_config.name )
        return bytes( 2 * ( 5000 + 137 * len( text ) ) ), text not in self.cut_off


class Progress:
    """Keeps what the three callbacks were told, and says when to stop."""

    def __init__( self, stop=lambda progress: False ):
        self.stop, self.voiced, self.drawn = stop, [], []

    def callbacks( self ): return lambda *told: self.voiced.append( told ), lambda *told: self.drawn.append( told ), lambda: self.stop( self )


@pytest.fixture( autouse=True )
def setting( monkeypatch, tmp_path ):
    """Write in the test's folder, with short cards and no speech service."""
    def touched( *args, **kwargs ): raise AssertionError( "the speech service was called" )
    monkeypatch.setattr( tts_client.websockets, "connect", touched )
    monkeypatch.setattr( compose, "OUTPUT_DIRS", ( str( tmp_path ), ) )
    monkeypatch.setattr( mod, "required_non_negative_float", { TITLE_KEY: 0.6, CLOSING_KEY: 0.4 }.__getitem__ )


@pytest.fixture
def folder( tmp_path ):
    """An empty run folder."""
    ( tmp_path / "run" ).mkdir()
    return tmp_path / "run"


def silent():
    """The silent voice, at a rate that keeps a test's video short."""
    keys = ( voices.rate_key( "female" ), voices.rate_key( "male" ) )
    return voices.PacingVoice( SimpleNamespace( get_required=lambda key, **options: { name: float( RATE ) for name in keys }[ key ] ) )


@pytest.fixture
def pacing( monkeypatch ):
    """The silent voice, with a paid client that cannot even be made."""
    def touched( *args, **kwargs ): raise AssertionError( "the paid client was touched" )
    for name in ( "__init__", "describe_request", "generate_segment_audio" ): monkeypatch.setattr( PodcastTTSClient, name, touched )
    return silent()


@pytest.fixture
def quick_recorder( monkeypatch ):
    """A recorder that writes one colour, as long as the times say, and keeps those times."""
    given = []
    def record( scenes, times, output_path, on_progress, should_stop, opening=None, pieces=None, workers=1 ):
        if should_stop(): return None
        given.append( times )
        subprocess.run( [ "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=red:size=64x36:rate={compose.FRAME_RATE}:duration={times[ -1 ][ 'end' ]}", str( output_path ) ], check=True )
        return { "frames": 1, "drawn": 1 }
    monkeypatch.setattr( mod, "record_video", record )
    monkeypatch.setattr( mod, "check_browser", lambda: None )
    return given


def make( folder, voice, data=None, name=mod.PREVIEW_NAME, progress=None ):
    return mod.make_video( data or scenes_of(), voice, folder / name, *( progress or Progress() ).callbacks() )


def names( folder ): return sorted( path.name for path in folder.iterdir() )


# ---- the two paths ----

def test_a_preview_is_made_without_the_paid_client( folder, pacing, monkeypatch ):
    progress = Progress()
    captions = []
    def build_srt( sentences, durations, starts=None ):
        captions.append( starts )
        return real_srt( sentences, durations, starts )
    real_srt = compose.build_srt
    monkeypatch.setattr( compose, "build_srt", build_srt )
    made     = make( folder, pacing, scenes_of( **CARDS ), progress=progress )
    words    = [ 2, 5, 2, 3 ]
    assert names( folder ) == sorted( [ *MADE, mod.PIECES_NAME, "preview.mp4" ] )
    assert [ line[ "end" ] for time in made[ "times" ] for line in time[ "lines" ] ] == pytest.approx( [ sum( words[ :number ] ) * 60 / RATE for number in ( 1, 2, 3, 4 ) ], abs=0.001 )
    assert made[ "unconfirmed" ] == []
    assert made[ "title_seconds" ] == pytest.approx( 0.6 )
    assert made[ "frames" ] == 30 and 1 < made[ "drawn" ] <= 30
    assert progress.voiced == [ ( 1, 4 ), ( 2, 4 ), ( 3, 4 ), ( 4, 4 ) ]
    assert progress.drawn[ 0 ][ :2 ] == ( 0, 2 ) and progress.drawn[ -1 ] == ( 2, 2, 30, 30 )   # how many calls come between depends on how many are drawn at once
    assert compose.read_video_seconds( folder / DRAWN_NAME )       == pytest.approx( 1.2, abs=FRAME )
    assert compose.read_video_seconds( folder / "preview.mp4" )    == pytest.approx( 0.6 + 1.2 + 0.4, abs=FRAME )
    assert compose.read_video_size( folder / "preview.mp4" )       == ( 1920, 1080 )
    assert captions[ 0 ][ 0 ] == pytest.approx( 0.6, abs=0.001 )   # the title card's length, not the closing card's
    assert json.loads( ( folder / "cards.json" ).read_text() )     == { "title": CARDS[ "title_card" ], "closing": CARDS[ "closing_card" ] }
    assert compose.split_sentences( ( folder / "narration.txt" ).read_text() ) == SENTENCES


def test_a_narration_buys_each_sentence_once_and_draws_to_its_length( folder, tmp_path, quick_recorder ):
    client = CountingClient()
    made   = make( folder, voices.SavedVoice( client, tmp_path / "clips" ), name="narrated.mp4" )
    assert client.bought == SENTENCES
    assert names( folder ) == sorted( [ *MADE, "narrated.mp4" ] )
    seconds = [ ( 5000 + 137 * len( text ) ) / compose.SAMPLE_RATE for text in SENTENCES ]
    assert quick_recorder == [ made[ "times" ] ]
    assert made[ "title_seconds" ] == 0.0   # no title card, so nothing comes before the chart
    whole   = lambda at: math.ceil( round( at / FRAME, 6 ) ) * FRAME
    end     = whole( whole( seconds[ 0 ] ) + sum( seconds[ 1: ] ) )   # each scene ends on a whole frame
    assert made[ "times" ][ -1 ][ "end" ] == pytest.approx( end )
    assert compose.read_video_seconds( folder / "narrated.mp4" ) == pytest.approx( end, abs=FRAME )
    assert is_narrated( folder )

    again = CountingClient()
    make( folder, voices.SavedVoice( again, tmp_path / "clips" ), name="narrated.mp4" )
    assert again.bought == []


def test_the_composer_gets_the_very_voice_that_was_timed( folder, tmp_path, quick_recorder ):
    # The cut off sentence is not on disk, so only that object still has the sound the chart was drawn to.
    client = CountingClient( cut_off=( SENTENCES[ 1 ], SENTENCES[ 3 ] ) )
    made   = make( folder, voices.SavedVoice( client, tmp_path / "clips" ), name="narrated.mp4" )
    assert client.bought == SENTENCES
    assert made[ "unconfirmed" ] == [ 2, 4 ]


def test_odd_spacing_in_a_line_is_not_bought_twice( folder, tmp_path, quick_recorder ):
    client = CountingClient()
    make( folder, voices.SavedVoice( client, tmp_path / "clips" ), scenes_of( [ "Ann  asks.", "Bob\r\rreads\n it. " ] ), name="narrated.mp4" )
    assert client.bought == [ "Ann asks.", "Bob reads it." ]


@pytest.mark.parametrize( "more, spoken_by", [ ( {}, "Mr. Radio" ), ( { "speaker": "MARIA" }, "Maria" ), ( { "speaker": "Quinn" }, "Quinn" ) ] )
def test_the_scene_file_says_who_speaks( folder, quick_recorder, more, spoken_by ):
    asked = []
    class Voice( voices.PacingVoice ):
        """Keeps the speaker of every sentence, over both passes."""
        async def generate_segment_audio( self, segment, index, language="en" ):
            asked.append( segment.speaker )
            return await super().generate_segment_audio( segment, index, language )
    make( folder, Voice(), scenes_of( **more ) )
    assert asked == [ spoken_by ] * 8
    assert PodcastTTSClient( api_key="x" ).get_voice_config_for_speaker( asked[ 0 ] ).name == PodcastTTSClient( api_key="x" ).get_voice_config_for_speaker( spoken_by ).name


def test_a_wrong_default_narrator_is_refused_before_any_speech( folder, tmp_path, monkeypatch, quick_recorder ):
    monkeypatch.setattr( voices, "required_text", lambda key, config_mgr=None: "Morgan" )
    client = CountingClient()
    with pytest.raises( ValueError, match="which is no podcast voice" ):
        make( folder, voices.SavedVoice( client, tmp_path / "clips" ), scenes_of(), name="narrated.mp4" )
    assert client.bought == [ ]


def test_files_from_an_earlier_run_are_replaced( folder, pacing, quick_recorder ):
    ( folder / "narration.txt" ).write_text( "Words nobody checked." )
    ( folder / "cards.json" ).write_text( json.dumps( { "title": { "heading": "An old card" } } ) )
    ( folder / "preview.mp4" ).write_text( "an old video" )
    make( folder, pacing )
    assert json.loads( ( folder / "cards.json" ).read_text() ) == { "title": None, "closing": None }
    assert compose.split_sentences( ( folder / "narration.txt" ).read_text() ) == SENTENCES
    assert compose.read_video_seconds( folder / "preview.mp4" ) == pytest.approx( 1.2, abs=FRAME )


# ---- what stops it ----

def test_the_first_sentence_that_fails_stops_the_run_and_the_next_run_buys_the_rest( folder, tmp_path, quick_recorder ):
    client   = CountingClient( failing=( SENTENCES[ 2 ], ) )
    progress = Progress()
    with pytest.raises( compose.ComposeError, match="Speech failed for sentence 3: .*the service said no" ):
        make( folder, voices.SavedVoice( client, tmp_path / "clips" ), name="narrated.mp4", progress=progress )
    assert client.bought == SENTENCES[ :2 ] and progress.voiced == [ ( 1, 4 ), ( 2, 4 ) ]
    assert quick_recorder == [] and names( folder ) == []
    client = CountingClient()
    make( folder, voices.SavedVoice( client, tmp_path / "clips" ), name="narrated.mp4" )
    assert client.bought == SENTENCES[ 2: ]


def test_a_clip_that_cannot_be_saved_names_its_sentence( folder, tmp_path ):
    ( tmp_path / "clips" ).write_text( "a file where the folder should be" )
    client = CountingClient()
    with pytest.raises( compose.ComposeError, match="Speech failed for sentence 1: .*clips" ): make( folder, voices.SavedVoice( client, tmp_path / "clips" ) )
    assert client.bought == [] and names( folder ) == []


def test_nothing_is_bought_for_a_chart_that_cannot_be_drawn( folder, tmp_path ):
    client = CountingClient()
    with pytest.raises( ScriptError, match="Incomprehensibilities" ): make( folder, voices.SavedVoice( client, tmp_path / "clips" ), scenes_of( label="Incomprehensibilities" * 3 ) )
    assert client.bought == [] and names( folder ) == []


def test_nothing_is_bought_for_a_video_outside_the_demo_folders( folder, tmp_path ):
    client = CountingClient()
    with pytest.raises( compose.ComposeError, match="Output must be under" ): make( tmp_path.parent, voices.SavedVoice( client, tmp_path / "clips" ) )
    assert client.bought == []


def test_a_stop_between_two_sentences_buys_no_more( folder, tmp_path, quick_recorder ):
    client = CountingClient()
    assert make( folder, voices.SavedVoice( client, tmp_path / "clips" ), progress=Progress( lambda progress: len( progress.voiced ) == 2 ) ) is None
    assert client.bought == SENTENCES[ :2 ]
    assert quick_recorder == [] and names( folder ) == []


def test_a_stop_after_the_last_sentence_joins_nothing( folder, pacing, quick_recorder ):
    assert make( folder, pacing, progress=Progress( lambda progress: len( progress.voiced ) == 4 ) ) is None
    assert quick_recorder == [] and names( folder ) == []


def test_a_stop_while_drawing_leaves_the_folder_as_it_was( folder, pacing ):
    ( folder / "preview.mp4" ).write_text( "an old video" )
    assert make( folder, pacing, progress=Progress( lambda progress: len( progress.drawn ) == 1 ) ) is None
    assert names( folder ) == [ "preview.mp4" ] and ( folder / "preview.mp4" ).read_text() == "an old video"


def test_a_drawing_that_fails_names_the_time_and_leaves_no_video( folder, pacing, monkeypatch ):
    from cosa.agents.process_explainer import record
    def fail_late( scenes, times, t, opening=None ):
        if t >= 0.5: raise RuntimeError( "no more ink" )
        return draw( scenes, times, t )
    monkeypatch.setattr( record, "draw", fail_late )
    with pytest.raises( compose.ComposeError, match="stopped at 0.52 s: no more ink" ): make( folder, pacing )
    assert names( folder ) == []


def test_a_joining_that_fails_leaves_the_folder_as_it_was( folder, pacing, quick_recorder, monkeypatch ):
    old = { "drawn.mp4": "an old drawing", "narration.txt": "Old words.", "cards.json": "{}" }
    for name, text in old.items(): ( folder / name ).write_text( text )
    monkeypatch.setattr( compose, "run_command", lambda command, **more: ( 1, "", "disk full" ) if command[ 0 ] == "ffmpeg" else ( 0, "1920x1080", "" ) )
    with pytest.raises( compose.ComposeError, match="disk full" ): make( folder, pacing )
    assert { path.name: path.read_text() for path in folder.iterdir() } == old


def test_a_stop_asked_while_joining_moves_nothing_in( folder, pacing, quick_recorder, monkeypatch ):
    # compose() cannot be stopped part way, so the stop is honoured as soon as it returns.
    progress = Progress( lambda progress: progress.joined )
    progress.joined = False
    def join( *args, **kwargs ):
        real_compose( *args, **kwargs )
        progress.joined = True
    real_compose = mod.compose
    monkeypatch.setattr( mod, "compose", join )
    ( folder / "preview.mp4" ).write_text( "an old video" )
    assert make( folder, pacing, progress=progress ) is None
    assert progress.joined and names( folder ) == [ "preview.mp4" ] and ( folder / "preview.mp4" ).read_text() == "an old video"


# ---- nothing is bought before the tools are known to work ----

def tools_only( tmp_path, *tools ):
    """A search path for programs that holds only the named tools."""
    found = tmp_path / "bin"
    found.mkdir()
    for tool in tools: ( found / tool ).symlink_to( shutil.which( tool ) )
    return str( found )


@pytest.mark.parametrize( "tools, missing", [ ( (), "ffmpeg, ffprobe" ), ( ( "ffmpeg", ), "ffprobe" ), ( ( "ffprobe", ), "ffmpeg" ) ] )
def test_nothing_is_bought_without_ffmpeg( folder, tmp_path, monkeypatch, tools, missing ):
    monkeypatch.setenv( "PATH", tools_only( tmp_path, *tools ) )
    client = CountingClient()
    with pytest.raises( compose.ComposeError, match=f"not installed: {missing}$" ): make( folder, voices.SavedVoice( client, tmp_path / "clips" ) )
    assert client.bought == [] and names( folder ) == []


def test_nothing_is_bought_without_a_browser( folder, tmp_path, monkeypatch ):
    monkeypatch.setenv( "PLAYWRIGHT_BROWSERS_PATH", str( tmp_path / "no-browsers" ) )
    client = CountingClient()
    with pytest.raises( compose.ComposeError, match="Chromium did not start" ): make( folder, voices.SavedVoice( client, tmp_path / "clips" ) )
    assert client.bought == [] and names( folder ) == []


def test_nothing_is_bought_when_the_recorder_s_browser_check_refuses( folder, tmp_path, monkeypatch ):
    def slow(): raise compose.ComposeError( "Chromium took longer than 60 s to open a page" )
    monkeypatch.setattr( mod, "check_browser", slow )
    client = CountingClient()
    with pytest.raises( compose.ComposeError, match="took longer than 60 s" ): make( folder, voices.SavedVoice( client, tmp_path / "clips" ) )
    assert client.bought == [] and names( folder ) == []


def test_nothing_is_bought_for_a_run_folder_that_cannot_be_written( folder, tmp_path ):
    client = CountingClient()
    folder.chmod( 0o555 )
    try:
        with pytest.raises( compose.ComposeError, match=f"Cannot write in {folder}" ): make( folder, voices.SavedVoice( client, tmp_path / "clips" ) )
    finally:
        folder.chmod( 0o755 )
    assert client.bought == [] and names( folder ) == []


def test_nothing_is_bought_when_the_disk_is_full( folder, tmp_path, monkeypatch ):
    ( folder / "cards.json" ).write_text( "{}" )
    def write_text( path, *args, **kwargs ):
        if path.name == "cards.json": raise OSError( 28, "No space left on device" )
        return real_write( path, *args, **kwargs )
    real_write = Path.write_text
    monkeypatch.setattr( Path, "write_text", write_text )
    client = CountingClient()
    with pytest.raises( compose.ComposeError, match=f"Cannot write in {folder}: .*No space left" ): make( folder, voices.SavedVoice( client, tmp_path / "clips" ) )
    assert client.bought == [] and names( folder ) == [ "cards.json" ] and ( folder / "cards.json" ).read_text() == "{}"


# ---- what the gallery reads ----

def test_a_preview_with_the_same_words_keeps_a_narrated_folder_narrated( folder, tmp_path, quick_recorder ):
    make( folder, voices.SavedVoice( CountingClient(), tmp_path / "clips" ), scenes_of( **CARDS ), name="narrated.mp4" )
    kept = { name: ( folder / name ).stat().st_mtime_ns for name in ( "narration.txt", "cards.json" ) }
    make( folder, silent(), scenes_of( **CARDS ) )
    assert is_narrated( folder )
    assert { name: ( folder / name ).stat().st_mtime_ns for name in kept } == kept


@pytest.mark.parametrize( "changed", [ { "texts": ( "Ann asks again.", *SENTENCES[ 1: ] ) }, { "closing_card": { "heading": "Later" } } ] )
def test_a_preview_with_new_words_or_cards_makes_a_narrated_folder_narratable_again( folder, tmp_path, quick_recorder, changed ):
    make( folder, voices.SavedVoice( CountingClient(), tmp_path / "clips" ), scenes_of( **CARDS ), name="narrated.mp4" )
    make( folder, silent(), scenes_of( **{ **CARDS, **changed } ) )
    assert not is_narrated( folder )
    assert compose.split_sentences( ( folder / "narration.txt" ).read_text() ) == list( changed.get( "texts", SENTENCES ) )
    assert json.loads( ( folder / "cards.json" ).read_text() )[ "closing" ] == { **CARDS, **changed }[ "closing_card" ]


def test_an_exception_in_a_callback_comes_through_unchanged( folder, pacing ):
    def lost( *told ): raise LookupError( "the claim is lost" )
    with pytest.raises( LookupError, match="the claim is lost" ): mod.make_video( scenes_of(), pacing, folder / "preview.mp4", lost, lost, lambda: False )
    assert names( folder ) == []


def test_the_preview_s_name_is_not_one_the_gallery_or_the_narrate_door_look_for():
    assert Path( mod.PREVIEW_NAME ).suffix == ".mp4" and mod.PREVIEW_NAME not in ( "narrated.mp4", "video.webm" )


def test_the_sentences_are_every_line_in_file_order_with_single_spaces():
    scenes = scenes_of( ( "Ann  asks.", " Bob reads\nwhat she wrote. ", "He answers.", "Both are done." ) )
    assert mod.list_sentences( scenes ) == SENTENCES


# ---- two voices ----

def two_voices():
    data = scenes_of()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "speaker" ] = "Maria"
    data[ "scenes" ][ 1 ][ "lines" ][ 1 ][ "speaker" ] = "Maria"
    return data


def test_every_scene_starts_on_a_whole_frame_and_the_silences_say_so():
    words = mod.plan_words( scenes_of() )
    screens, times, silences = mod.place_words( scenes_of(), words, [ 0.21, 0.33, 0.5, 0.1 ] )
    assert screens is None and [ time[ "start" ] for time in times ] == pytest.approx( [ 0.0, 0.24 ] ) and times[ -1 ][ "end" ] == pytest.approx( 1.2 )
    assert silences == pytest.approx( [ 0.03, 0.0, 0.0, 0.03 ] ) and words[ "silences" ] == [ 0, 0, 0, 0 ]


def test_the_sentence_times_of_two_speakers_agree_with_the_joined_sound( folder, quick_recorder, monkeypatch ):
    joined, shown = [], []
    real_stitch, real_srt = compose.PodcastAudioStitcher.stitch_segments, compose.build_srt
    def stitch( self, results, output_path ):
        made = real_stitch( self, results, output_path )
        joined.append( made.total_duration_seconds )
        return made
    def build_srt( sentences, durations, starts=None ):
        shown.extend( zip( sentences, starts ) )
        return real_srt( sentences, durations, starts )
    monkeypatch.setattr( compose.PodcastAudioStitcher, "stitch_segments", stitch )
    monkeypatch.setattr( compose, "build_srt", build_srt )
    made  = make( folder, silent(), two_voices() )
    lines = [ line for time in made[ "times" ] for line in time[ "lines" ] ]
    words, breaths = [ 2, 5, 2, 3 ], [ 0.32, 0.3, 0.3 ]   # a breath at each change of voice; the first also ends its scene on a whole frame
    assert [ line[ "start" ] for line in lines ] == pytest.approx( [ sum( words[ :n ] ) * 60 / RATE + sum( breaths[ :n ] ) for n in range( 4 ) ], abs=0.001 )
    assert joined == pytest.approx( [ lines[ -1 ][ "end" ] ], abs=0.002 )
    assert [ at for _, at in shown ] == pytest.approx( [ line[ "start" ] for line in lines ], abs=0.001 )
    assert [ text for text, _ in shown ] == [ "Maria: Ann asks.", "Mr. Radio: Bob reads what she wrote.", "Maria: He answers.", "Mr. Radio: Both are done." ]


def test_a_switched_speaker_buys_only_that_sentence_again_in_the_other_voice( folder, tmp_path, quick_recorder ):
    first = CountingClient()
    make( folder, voices.SavedVoice( first, tmp_path / "clips" ), name="narrated.mp4" )
    data = scenes_of()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "speaker" ] = "Maria"
    second = CountingClient()
    make( folder, voices.SavedVoice( second, tmp_path / "clips" ), data, name="narrated.mp4" )
    assert second.bought == SENTENCES[ :1 ] and second.voices != first.voices[ :1 ]


# ---- the pause after a scene ----

def test_a_scenes_pause_holds_the_picture_with_no_caption_the_last_one_too( folder, quick_recorder, monkeypatch ):
    joined, shown = [], []
    real_stitch, real_srt = compose.PodcastAudioStitcher.stitch_segments, compose.build_srt
    def stitch( self, results, output_path ):
        made = real_stitch( self, results, output_path )
        joined.append( made.total_duration_seconds )
        return made
    def build_srt( sentences, durations, starts=None ):
        shown.extend( zip( starts, durations ) )
        return real_srt( sentences, durations, starts )
    monkeypatch.setattr( compose.PodcastAudioStitcher, "stitch_segments", stitch )
    monkeypatch.setattr( compose, "build_srt", build_srt )
    data = scenes_of()
    data[ "scenes" ][ 0 ][ "pause" ] = 0.8
    del data[ "scenes" ][ 1 ][ "pause" ]   # the INI pause, 1 second
    made  = make( folder, silent(), data )
    words = [ 2, 5, 2, 3 ]
    said  = [ count * 60 / RATE for count in words ]
    assert [ ( time[ "start" ], time[ "end" ] ) for time in made[ "times" ] ] == pytest.approx( [ ( 0.0, 1.0 ), ( 1.0, 3.0 ) ], abs=0.001 )
    assert [ duration for _, duration in shown ] == pytest.approx( said, abs=0.001 )
    assert shown[ 1 ][ 0 ] == pytest.approx( 1.0, abs=0.001 )
    assert joined == pytest.approx( [ 2.0 ], abs=0.002 )   # the sound ends with the last word
    assert compose.read_video_seconds( folder / "preview.mp4" ) == pytest.approx( 3.0, abs=FRAME )


@pytest.mark.parametrize( "motion", [ "still", "trace" ] )
def test_nothing_in_the_picture_moves_once_a_pause_has_begun( motion ):
    data = scenes_of( texts=( "Ann asks.", "Bob reads what she wrote.", "He answers." ) )
    data[ "scenes" ][ 1 ][ "motion" ] = motion
    data[ "scenes" ][ 1 ][ "dot" ]    = True
    if motion == "still": del data[ "scenes" ][ 1 ][ "route" ], data[ "scenes" ][ 1 ][ "dot" ]
    times = times_for( data, [ 1.0, 2.0, 2.0 ], [ 0.0, 0.0, 3.0 ] )
    assert draw( data, times, 5.0 ) == draw( data, times, 6.5 ) == draw( data, times, 7.9 )


def test_a_whole_frame_start_is_exactly_that_frame_however_long_the_earlier_scenes_were():
    scenes  = { "scenes": [ { "name": str( n ), "motion": "still", "lines": [ { "text": "One." } ] } for n in range( 40 ) ] }
    words   = mod.plan_words( scenes )
    _, times, _ = mod.place_words( scenes, words, [ 0.1 + n * 0.0137 for n in range( 40 ) ] )
    assert all( time[ "start" ] == round( time[ "start" ] * mod.FRAME_RATE ) / mod.FRAME_RATE for time in times )
