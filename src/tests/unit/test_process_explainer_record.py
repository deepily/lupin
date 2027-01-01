"""Tests of the process explainer's recorder, with the real Chromium and ffmpeg."""

import asyncio
import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageChops, ImageStat

import cosa.utils.util as cu
from cosa.agents.demo_narration import gallery
from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from cosa.agents.process_explainer import record as mod
from cosa.agents.process_explainer.draw import draw, split_font
from cosa.agents.process_explainer.layout import CAPTION_HEIGHT, HEIGHT, WIDTH
from cosa.agents.process_explainer.scenes import MAX_LINE_LENGTH
from cosa.agents.process_explainer.style import STYLE_FILE
from lupin_mcp.demo_video import compose
from lupin_mcp.demo_video.demo_script import ScriptError

FLOOR   = HEIGHT - CAPTION_HEIGHT
CAPITAL = "EVERY REVIEWER CHECKS ANOTHER SECTION WHILE THE MANAGER SORTS WHAT THEY FOUND AND THE HUMAN DECIDES ONLY WHAT NOBODY ELSE CAN DECIDE FOR US."


def at( column, label ): return { "column": column, "row": 1, "label": label, "kind": "cell" }


def scene( motion, shows, on=(), **more ):
    return { "name": f"{motion}-{shows}", "motion": motion, "state": "one", "shows": list( shows ), "quote": "q", "lines": [ { "text": "One.", "on": list( on ) } ], **more }


CHART = { "title": "T", "explainer": "r/e.md", "target_seconds": 9, "grid": { "columns": 5, "rows": 2 }, "misreadings": [], "states": [ "one" ],
          "elements": { "a": { "one": at( 1, "Ann" ) }, "b": { "one": at( 5, "Bob" ) } }, "arrows": { "one": [ { "name": "go", "from": "a", "to": "b", "label": "asks" } ] },
          "scenes": [ scene( "build", "a", "a" ), scene( "trace", "ab", route=[ "a", "b" ] ), scene( "still", "ab" ) ] }


def times_of( *ends ):
    """One scene per end, each with one line."""
    return [ { "start": start, "end": end, "lines": [ { "start": start, "end": end } ] } for start, end in zip( ( 0, *ends ), ends, strict=False ) ]


TIMES = times_of( 0.8, 1.6, 2.4 )


def record( folder, data=None, times=TIMES, on_progress=lambda *_: None, should_stop=lambda: False ):
    return mod.record_video( CHART if data is None else data, times, folder / mod.DRAWN_NAME, on_progress, should_stop )


def offspring():
    """The processes that descend from this one, by number, each with its name."""
    parents = {}
    for entry in Path( "/proc" ).glob( "[0-9]*/stat" ):
        with contextlib.suppress( OSError ):
            number, name, rest = re.match( r"(\d+) \((.*)\) (.*)", entry.read_text(), re.DOTALL ).groups()
            parents[ int( number ) ] = ( name, int( rest.split()[ 1 ] ) )
    found = { os.getpid() }
    while more := { number for number, ( _, parent ) in parents.items() if parent in found } - found: found |= more
    return { number: parents[ number ][ 0 ] for number in found - { os.getpid() } }


def kill( name, how=signal.SIGKILL ):
    """Kill this test's own processes whose name starts so, or freeze them with SIGSTOP."""
    victims = [ number for number, found in offspring().items() if found.startswith( name ) ]
    assert victims, f"no {name} among {offspring()}"
    for number in victims:
        with contextlib.suppress( ProcessLookupError ): os.kill( number, how )


@pytest.fixture
def clean( tmp_path ):
    """A folder that must be left empty, with no process of the recorder behind."""
    before = set( offspring() )
    yield tmp_path
    assert list( tmp_path.iterdir() ) == [] and set( offspring() ) == before


@pytest.fixture
def fake_ffmpeg( tmp_path_factory, monkeypatch ):
    """Put a Python program in ffmpeg's place."""
    def install( code ):
        folder = tmp_path_factory.mktemp( "bin" )
        ( folder / "ffmpeg" ).write_text( f"#!{sys.executable}\nimport sys, time\n{code}\n" )
        ( folder / "ffmpeg" ).chmod( 0o755 )
        monkeypatch.setenv( "PATH", f"{folder}:{os.environ[ 'PATH' ]}" )
    return install


class FakePage:
    """A page that takes pictures without a browser: as many colours as there are drawings."""

    def __init__( self ): self.shown = []
    context = SimpleNamespace( browser=SimpleNamespace( version="1" ) )

    def evaluate( self, script, svg ): self.shown.append( svg )

    def screenshot( self ):
        packed = io.BytesIO()
        Image.new( "RGB", ( WIDTH, HEIGHT ), ( len( self.shown ) * 4 % 256, 0, 0 ) ).save( packed, "PNG" )
        return packed.getvalue()


# Playwright runs its caller inside a greenlet, which coverage does not follow. So the recorder's own lines are
# measured with this page in the browser's place, and the tests with the real browser show that they work.
@pytest.fixture
def fake_page( monkeypatch ):
    page = FakePage()
    monkeypatch.setattr( mod, "_open_page", lambda deadline: contextlib.nullcontext( page ) )
    return page


@pytest.fixture( scope="module" )
def recorded( tmp_path_factory ):
    """One recording, with everything it said on the way."""
    folder = tmp_path_factory.mktemp( "recorded" )
    calls  = []
    return { "folder": folder, "video": folder / mod.DRAWN_NAME, "result": record( folder, on_progress=lambda *call: calls.append( call ) ), "calls": calls }


def probe( video, fields ):
    out = subprocess.run( [ "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries", f"stream={fields}", "-of", "json", str( video ) ], capture_output=True, text=True, check=True ).stdout
    return json.loads( out )[ "streams" ][ 0 ]


def frame_of( video, number ):
    """One frame of a video as a picture."""
    out = subprocess.run( [ "ffmpeg", "-loglevel", "error", "-i", str( video ), "-vf", f"select=eq(n\\,{number}),scale=in_color_matrix=bt709", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-" ],
                          capture_output=True, check=True ).stdout
    return Image.open( io.BytesIO( out ) ).convert( "RGB" )


def distance( one, other ):
    """How much two pictures differ, leaving out the small steps a video rounds its colours by."""
    return ImageStat.Stat( ImageChops.difference( one, other ).convert( "L" ).point( lambda level: level if level > 8 else 0 ) ).mean[ 0 ]


# ---------------------------------------------------------------- the video

def test_two_recordings_have_identical_frames( recorded, tmp_path ):
    record( tmp_path )
    prints = [ subprocess.run( [ "ffmpeg", "-loglevel", "error", "-i", str( video ), "-f", "framemd5", "-" ], capture_output=True, text=True, check=True ).stdout for video in ( recorded[ "video" ], tmp_path / mod.DRAWN_NAME ) ]
    assert prints[ 0 ] == prints[ 1 ] and len( { line.split( "," )[ -1 ] for line in prints[ 0 ].splitlines() if not line.startswith( "#" ) } ) > 10


def test_the_video_is_what_the_composer_takes( recorded ):
    seen = probe( recorded[ "video" ], "codec_name,width,height,r_frame_rate,nb_read_frames,pix_fmt,color_space" )
    assert seen == { "codec_name": "h264", "width": 1920, "height": 1080, "pix_fmt": "yuv420p", "color_space": "bt709", "r_frame_rate": f"{compose.FRAME_RATE}/1", "nb_read_frames": "60" }
    assert compose.read_video_size( recorded[ "video" ] ) == ( WIDTH, HEIGHT )
    assert subprocess.run( [ "ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str( recorded[ "video" ] ) ], capture_output=True, text=True ).stdout.split() == [ "video" ]


def test_each_frame_shows_the_chart_at_its_own_moment( recorded ):
    numbers = ( 2, 8, 30, 50 )
    frames  = [ frame_of( recorded[ "video" ], number ) for number in numbers ]
    with mod._watch( None ) as deadline, mod._open_page( deadline ) as page:
        pictures = []
        for number in numbers:
            page.evaluate( mod.SHOW_SVG, draw( CHART, TIMES, number / compose.FRAME_RATE ) )
            pictures.append( Image.open( io.BytesIO( page.screenshot() ) ).convert( "RGB" ) )
    for place, frame in enumerate( frames ):
        gaps = [ distance( frame, picture ) for picture in pictures ]
        assert all( gaps[ place ] * 3 < gap for other, gap in enumerate( gaps ) if other != place ), gaps
    background = json.load( open( cu.get_project_root() + STYLE_FILE ) )[ "background" ]
    for frame in frames: assert distance( frame.crop( ( 0, FLOOR, WIDTH, HEIGHT ) ), Image.new( "RGB", ( WIDTH, CAPTION_HEIGHT ), background ) ) == 0


def test_a_frame_that_repeats_the_last_one_is_not_drawn_again( monkeypatch, tmp_path, recorded ):
    shots, opened = [], mod._open_page

    @contextlib.contextmanager
    def count( deadline ):
        with opened( deadline ) as page:
            take = page.screenshot
            monkeypatch.setattr( page, "screenshot", lambda: shots.append( 1 ) or take() )
            yield page

    monkeypatch.setattr( mod, "_open_page", count )
    assert record( tmp_path, { **CHART, "scenes": [ scene( "still", "ab" ) ] }, times_of( 1 ) ) == { "frames": 25, "drawn": 1 } and len( shots ) == 1
    assert probe( tmp_path / mod.DRAWN_NAME, "nb_read_frames" ) == { "nb_read_frames": "25" }
    svgs = [ draw( CHART, TIMES, number / compose.FRAME_RATE ) for number in range( 60 ) ]
    assert recorded[ "result" ] == { "frames": 60, "drawn": 1 + sum( one != other for one, other in zip( svgs, svgs[ 1: ], strict=False ) ) }
    assert 10 < recorded[ "result" ][ "drawn" ] < 60


@pytest.mark.parametrize( "end", [ 0.01, 0.5, 1.03, 1.97 ] )
def test_the_video_is_as_long_as_the_last_time_to_one_frame( end, tmp_path ):
    record( tmp_path, { **CHART, "scenes": [ scene( "still", "ab" ) ] }, times_of( end ) )
    assert abs( compose.read_video_seconds( tmp_path / mod.DRAWN_NAME ) - end ) <= 1 / compose.FRAME_RATE + 1e-6


def test_progress_is_told_as_each_scene_starts_and_once_a_second( recorded ):
    assert recorded[ "calls" ] == [ ( 0, 3, 0, 60 ), ( 0, 3, 25, 60 ), ( 0, 3, 50, 60 ), ( 3, 3, 60, 60 ) ]


def test_the_video_appears_only_when_it_is_whole( tmp_path ):
    old = tmp_path / mod.DRAWN_NAME
    old.write_bytes( b"the one before" )
    seen = []
    record( tmp_path, on_progress=lambda *_: seen.append( old.read_bytes() ) )
    assert set( seen ) == { b"the one before" } and old.read_bytes() != b"the one before"
    assert [ entry.name for entry in tmp_path.iterdir() ] == [ mod.DRAWN_NAME ]


def test_the_gallery_does_not_list_a_folder_with_only_a_drawn_video( recorded, tmp_path ):
    folder = tmp_path / "io/demo-videos/v1/demo-20261217T120000Z-abcd"
    folder.mkdir( parents=True )
    ( folder / mod.DRAWN_NAME ).write_bytes( recorded[ "video" ].read_bytes() )
    assert gallery.list_videos( project_root=str( tmp_path ) ) == []
    ( folder / "narrated.mp4" ).write_bytes( b"" )
    assert len( gallery.list_videos( project_root=str( tmp_path ) ) ) == 1


# ---------------------------------------------------------------- with the composer

class SilentVoice:
    """A voice that buys nothing and says nothing, for so many seconds a sentence."""

    def __init__( self, seconds ): self.seconds = seconds

    async def generate_segment_audio( self, segment, index ):
        return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=bytes( 2 * round( self.seconds * compose.SAMPLE_RATE ) ), success=True )


def compose_with( video, root, text, seconds, **more ):
    ( root / "narration.txt" ).write_text( text )
    return compose.compose( video, root / "narration.txt", "io/demo-videos/x/preview.mp4", tts_client=SilentVoice( seconds ), project_root=str( root ), **more )


def test_the_composer_joins_the_drawn_video_to_a_voice( recorded, tmp_path ):
    ( tmp_path / "cards.json" ).write_text( json.dumps( { "title": { "heading": "Title" } } ) )
    joined = compose_with( recorded[ "video" ], tmp_path, "One.\n\nTwo.\n\nThree.", 0.8, cards_path=tmp_path / "cards.json", title_seconds=1 )
    assert abs( compose.read_video_seconds( joined ) - 3.4 ) <= 1 / compose.FRAME_RATE + 1e-6
    top = ( 0, 0, WIDTH, FLOOR )
    for number in ( 8, 30, 50 ): assert distance( frame_of( joined, number + 25 ).crop( top ), frame_of( recorded[ "video" ], number ).crop( top ) ) < 0.1


def test_a_caption_of_the_longest_line_in_capitals_stays_in_the_space_left_for_it( recorded, tmp_path ):
    assert len( CAPITAL ) == MAX_LINE_LENGTH
    joined  = frame_of( compose_with( recorded[ "video" ], tmp_path, CAPITAL, 2.4 ), 50 )
    changed = ImageChops.difference( joined, frame_of( recorded[ "video" ], 50 ) ).convert( "L" ).point( lambda level: 255 if level > 60 else 0 ).getbbox()
    assert FLOOR <= changed[ 1 ] < HEIGHT - 160, "three lines of caption, all of them below the chart"


# ---------------------------------------------------------------- stops and failures

@pytest.mark.parametrize( "asks", [ 1, 30, 61 ] )
def test_a_stop_leaves_nothing_behind( asks, clean ):
    asked = []
    assert record( clean, should_stop=lambda: asked.append( 1 ) or len( asked ) == asks ) is None
    assert len( asked ) == asks


@pytest.mark.parametrize( "which", [ "on_progress", "should_stop" ] )
def test_an_exception_in_a_callback_comes_through_and_leaves_nothing_behind( which, clean ):
    class Surprise( Exception ): pass
    calls = []

    def callback( *_ ):
        calls.append( 1 )
        if len( calls ) == 3: raise Surprise

    with pytest.raises( Surprise ): record( clean, **{ which: callback } )


def test_a_drawing_that_fails_partway_names_the_time( clean, monkeypatch, fake_page ):
    def fail_late( scenes, times, t, opening=None ):
        if t >= 1: raise RuntimeError( "no more ink" )
        return draw( scenes, times, t )

    monkeypatch.setattr( mod, "draw", fail_late )
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at 1\.00 s: no more ink$" ): record( clean )


def test_a_chart_whose_font_does_not_load_is_not_recorded( clean, monkeypatch ):
    monkeypatch.setattr( mod, "draw", lambda *moment: re.sub( "base64,[^)]*", "base64,AAAA", draw( *moment ) ) )
    with pytest.raises( compose.ComposeError, match=r"stopped at 0\.\d\d s: .*the chart's font did not load" ): record( clean )


def test_a_dead_ffmpeg_is_noticed_at_once( clean ):
    # A killed process takes a moment to go, and a frame that repeats is written in far less than that.
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at 1\.[01]\d s: ffmpeg exited -9: $" ):
        record( clean, on_progress=lambda scene, scenes, frame, frames: kill( "ffmpeg" ) if frame == 25 else None )


def test_a_dead_chromium_ends_the_recording( clean ):
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at 1\.\d\d s: .*closed" ):
        record( clean, on_progress=lambda scene, scenes, frame, frames: kill( "chrome" ) if frame == 25 else None )


def test_what_ffmpeg_says_as_it_gives_up_is_in_the_error( clean, fake_ffmpeg, fake_page ):
    fake_ffmpeg( "sys.stdin.buffer.read( 9 ); print( 'no room on the disk', file=sys.stderr ); sys.exit( 3 )" )
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at 0\.\d\d s: ffmpeg exited 3: no room on the disk$" ): record( clean )


def test_a_talkative_ffmpeg_does_not_hold_the_drawing_up( clean, fake_ffmpeg, fake_page ):
    fake_ffmpeg( "sys.stderr.write( 'x' * 1_000_000 ); sys.stderr.flush(); sys.stdin.buffer.read(); print( 'cannot finish', file=sys.stderr ); sys.exit( 4 )" )
    with pytest.raises( compose.ComposeError ) as error: record( clean )
    assert str( error.value ) == "The drawing stopped at 2.36 s: ffmpeg exited 4: " + "x" * 1987 + "cannot finish"


def test_an_ffmpeg_that_never_finishes_is_stopped( clean, fake_ffmpeg, monkeypatch, fake_page ):
    fake_ffmpeg( "sys.stdin.buffer.read(); time.sleep( 600 )" )
    monkeypatch.setattr( mod, "RUN_TIMEOUT", 0.3 )
    with pytest.raises( compose.ComposeError, match="ffmpeg exited -9" ): record( clean, times=times_of( 0.2 ), data={ **CHART, "scenes": [ scene( "still", "ab" ) ] } )


def test_a_picture_ffmpeg_cannot_read_is_an_error_and_not_a_missing_frame( clean, monkeypatch ):
    opened = mod._open_page

    @contextlib.contextmanager
    def spoil( deadline ):
        with opened( deadline ) as page:
            take = page.screenshot
            monkeypatch.setattr( page, "screenshot", lambda: take()[ :-3000 ] + bytes( 3000 ) )
            yield page

    monkeypatch.setattr( mod, "_open_page", spoil )
    with pytest.raises( compose.ComposeError, match=r"The drawing stopped at .* s: ffmpeg exited [1-9]" ): record( clean )


def test_a_missing_ffmpeg_is_said_in_plain_words( clean, monkeypatch ):
    monkeypatch.setenv( "PATH", str( clean ) )
    with pytest.raises( compose.ComposeError, match="^ffmpeg did not start: .*ffmpeg" ): record( clean )


def test_a_thread_with_a_running_event_loop_is_refused_and_ffmpeg_is_gone( clean ):
    async def inside(): record( clean )
    with pytest.raises( compose.ComposeError, match="^Chromium did not start: .*asyncio loop" ): asyncio.run( inside() )


def test_a_fault_in_the_scene_file_is_refused_before_anything_starts( clean, monkeypatch ):
    monkeypatch.setattr( mod, "_start_encoder", None )
    bad = { **CHART, "elements": { **CHART[ "elements" ], "b": { "one": at( 5, "Incomprehensibilities" ) } } }
    with pytest.raises( ScriptError, match="element 'b' in state 'one'" ): record( clean, bad )


@pytest.mark.parametrize( "name", [ "video.webm", "narrated.mp4" ] )
def test_a_name_the_demo_folders_readers_look_for_is_refused( name, clean ):
    with pytest.raises( compose.ComposeError, match=f"must end in .mp4 and not be narrated.mp4, got .*{name}" ): mod.record_video( CHART, TIMES, clean / name, None, None )


# ---------------------------------------------------------------- the same without a browser

def test_each_new_picture_is_drawn_once_and_each_frame_written( tmp_path, fake_page ):
    result = record( tmp_path )
    assert result[ "drawn" ] == len( fake_page.shown ) and all( one != other for one, other in zip( fake_page.shown, fake_page.shown[ 1: ], strict=False ) )
    assert result[ "frames" ] == 60 == int( probe( tmp_path / mod.DRAWN_NAME, "nb_read_frames" )[ "nb_read_frames" ] )


@pytest.mark.parametrize( "asks", [ 1, 30, 61 ] )
def test_a_stop_is_seen_at_every_frame_and_at_the_end( asks, clean, fake_page ):
    asked = []
    assert record( clean, should_stop=lambda: asked.append( 1 ) or len( asked ) == asks ) is None


@pytest.mark.parametrize( "alive", [ True, False ] )
def test_the_browser_is_closed_whatever_happens_to_the_page_unless_its_helper_is_dead( alive, monkeypatch ):
    done = []

    class Browser:
        def new_page( self, viewport ): return done.append( viewport ) or self
        def set_content( self, html ): done.append( html )
        def evaluate( self, script ): done.append( script )
        def close( self ): done.append( "closed" )

    class Playwright:
        chromium = property( lambda self: self )
        def launch( self ): return Browser()

    @contextlib.contextmanager
    def start():
        try: yield Playwright()
        finally: done.append( "ended" )

    monkeypatch.setattr( mod, "sync_playwright", start )
    monkeypatch.setattr( mod, "_find_helper", lambda playwright: 12345 )
    monkeypatch.setattr( mod, "process_alive", lambda number: done.append( number ) or alive )
    deadline = SimpleNamespace( guard=done.append, reason=None )
    with pytest.raises( KeyError ), mod._open_page( deadline ): raise KeyError
    assert done == [ 12345, { "width": 1920, "height": 1080 }, "<body style='margin:0'></body>", mod.FIRST_PAINT, 12345, *( [ "closed" ] if alive else [] ), "ended" ]




# ---------------------------------------------------------------- a program that dies or freezes

def test_a_dead_browser_helper_ends_the_recording_without_hanging( clean, monkeypatch ):
    helpers, real = [], mod._find_helper
    monkeypatch.setattr( mod, "_find_helper", lambda playwright: helpers.append( real( playwright ) ) or helpers[ -1 ] )
    started = time.monotonic()
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at 1\.0\d s: .*Connection closed" ):
        record( clean, on_progress=lambda scene, scenes, frame, frames: os.kill( helpers[ 0 ], signal.SIGKILL ) if frame == 25 else None )
    assert time.monotonic() - started < 30


@pytest.mark.parametrize( "name", [ "chrome", "ffmpeg" ] )
def test_a_frozen_program_is_killed_when_a_frame_is_late( name, clean, monkeypatch ):
    monkeypatch.setattr( mod, "FRAME_SECONDS", 2 )
    started = time.monotonic()
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at \d\.\d\d s: one frame took more than 2 s, so Chromium and ffmpeg were stopped$" ):
        record( clean, on_progress=lambda scene, scenes, frame, frames: kill( name, signal.SIGSTOP ) if frame == 25 else None )
    assert time.monotonic() - started < 30


def test_a_frozen_ffmpeg_is_killed_before_the_browser_starts_too( clean, fake_ffmpeg, monkeypatch, fake_page ):
    fake_ffmpeg( "time.sleep( 600 )" )
    monkeypatch.setattr( mod, "FRAME_SECONDS", 1 )
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at 0\.\d\d s: one frame took more than 1 s" ): record( clean )


def test_a_deadline_shorter_than_the_video_is_kept_by_each_frame( tmp_path, monkeypatch, fake_page ):
    monkeypatch.setattr( mod, "FRAME_SECONDS", 1 )
    assert record( tmp_path )[ "frames" ] == 60


def test_the_helper_is_read_from_playwright_itself():
    playwright = SimpleNamespace( _impl_obj=SimpleNamespace( _connection=SimpleNamespace( _transport=SimpleNamespace( _proc=SimpleNamespace( pid=77 ) ) ) ) )
    assert mod._find_helper( playwright ) == 77


# ---------------------------------------------------------------- folders that killed runs left

def test_a_folder_a_killed_run_left_is_removed_by_the_next_run( tmp_path ):
    old = time.time() - mod.LEFT_SECONDS - 5
    for name in ( ".record-killed", ".record-held", ".record-young", ".record-file", "keep" ):
        ( tmp_path / name ).mkdir() if name != ".record-file" else ( tmp_path / name ).write_text( "x" )
        ( tmp_path / name / "part.mp4" ).write_text( "x" ) if name != ".record-file" else None
    for name in ( ".record-killed", ".record-held", ".record-file", "keep" ): os.utime( tmp_path / name, ( old, old ) )
    with mod._hold( tmp_path / ".record-held" ): record( tmp_path )
    assert sorted( path.name for path in tmp_path.iterdir() ) == [ ".record-file", ".record-held", ".record-young", mod.DRAWN_NAME, "keep" ]


# ---------------------------------------------------------------- the check that a browser starts

def test_the_browser_check_opens_and_closes_a_page_and_leaves_nothing( clean ):
    assert mod.check_browser() is None


def test_the_browser_check_says_when_chromium_cannot_start( clean, monkeypatch ):
    monkeypatch.setenv( "PLAYWRIGHT_BROWSERS_PATH", str( clean / "none" ) )
    with pytest.raises( compose.ComposeError, match="^Chromium did not start: .*Executable doesn't exist" ): mod.check_browser()


def test_a_browser_that_does_not_answer_the_check_is_killed( clean, monkeypatch ):
    monkeypatch.setattr( mod, "FRAME_SECONDS", 2 )
    real = mod._find_helper

    def freeze_on_launch( playwright ):
        number = real( playwright )
        threading.Timer( 0.05, os.kill, ( number, signal.SIGSTOP ) ).start()
        return number

    monkeypatch.setattr( mod, "_find_helper", freeze_on_launch )
    with pytest.raises( compose.ComposeError, match="^Chromium did not start: one frame took more than 2 s, so Chromium and ffmpeg were stopped$" ): mod.check_browser()


def test_the_browser_check_opens_the_page_under_a_deadline( monkeypatch ):
    seen = []
    monkeypatch.setattr( mod, "_open_page", lambda deadline: seen.append( deadline ) or contextlib.nullcontext() )
    assert mod.check_browser() is None and seen[ 0 ].due > time.monotonic() and seen[ 0 ].reason is None


# ---- the two process helpers, on real processes ----

def test_a_running_process_is_alive_and_a_reaped_or_unknown_one_is_not():
    child = subprocess.Popen( [ "sleep", "30" ] )
    try:
        assert mod.process_alive( child.pid ) is True
    finally:
        child.kill()
        child.wait()
    assert mod.process_alive( child.pid ) is False


def test_a_child_that_ended_unreaped_is_not_alive():
    child = subprocess.Popen( [ "true" ] )
    deadline = time.monotonic() + 10
    while mod.psutil.Process( child.pid ).status() != mod.psutil.STATUS_ZOMBIE and time.monotonic() < deadline: time.sleep( 0.05 )
    try:
        assert mod.process_alive( child.pid ) is False
    finally:
        child.wait()


def test_the_descendants_are_found_at_every_depth_and_none_for_a_gone_process():
    shell = subprocess.Popen( [ "sh", "-c", "sleep 30 & wait" ] )
    try:
        deadline = time.monotonic() + 10
        while not mod.descendants_of( shell.pid ) and time.monotonic() < deadline: time.sleep( 0.05 )
        under = mod.descendants_of( shell.pid )
        assert len( under ) == 1 and mod.psutil.Process( under[ 0 ] ).name() == "sleep"
        assert under[ 0 ] in mod.descendants_of( os.getpid() ) and shell.pid in mod.descendants_of( os.getpid() )
    finally:
        for number in mod.descendants_of( shell.pid ): os.kill( number, signal.SIGKILL )
        shell.kill()
        shell.wait()
    assert mod.descendants_of( shell.pid ) == []


def test_a_still_of_each_scene_is_a_png_of_the_videos_size_taken_before_the_scene_ends( tmp_path ):
    paths = mod.write_stills( CHART, TIMES, tmp_path, 0.2 )
    assert [ path.name for path in paths ] == [ "scene-1.png", "scene-2.png", "scene-3.png" ]
    images = [ Image.open( path ) for path in paths ]
    assert [ image.size for image in images ] == [ ( WIDTH, HEIGHT ) ] * 3 and [ image.format for image in images ] == [ "PNG" ] * 3
    assert ImageChops.difference( images[ 0 ].convert( "RGB" ), images[ 1 ].convert( "RGB" ) ).getbbox() is not None   # the scenes differ
    ( tmp_path / "late" ).mkdir()
    late = mod.write_stills( CHART, TIMES, tmp_path / "late", 0.0 )
    assert Image.open( late[ 0 ] ).tobytes() != images[ 0 ].tobytes()   # the lead matters: a light that is still coming up shows differently


def test_a_still_is_drawn_at_the_scenes_end_less_the_lead_and_never_before_it_starts( tmp_path ):
    taken = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr( mod, "draw", lambda scenes, times, moment: taken.append( moment ) or draw( scenes, times, moment ) )
        mod.write_stills( CHART, times_of( 0.1, 1.6, 2.4 ), tmp_path, 0.2 )
    assert taken == pytest.approx( [ 0, 1.4, 2.2 ] )


def test_a_still_that_cannot_be_drawn_names_its_scene_and_leaves_no_browser( tmp_path, monkeypatch ):
    monkeypatch.setattr( mod, "SHOW_SVG", "svg => { throw new Error( 'no font' ); }" )
    with pytest.raises( compose.ComposeError, match="The still of scene 1 could not be drawn: .*no font" ): mod.write_stills( CHART, TIMES, tmp_path, 0.2 )
    assert offspring() == {} or not any( name.startswith( "chrom" ) for name in offspring().values() )


def test_a_fault_in_the_scene_file_stops_the_stills_before_the_browser_starts( tmp_path, monkeypatch ):
    monkeypatch.setattr( mod, "_open_page", None )
    bad = { **CHART, "elements": { **CHART[ "elements" ], "b": { "one": at( 5, "Incomprehensibilities" ) } } }
    with pytest.raises( ScriptError, match="element 'b' in state 'one'" ): mod.write_stills( bad, TIMES, tmp_path, 0.2 )
    assert list( tmp_path.iterdir() ) == []


# ---------------------------------------------------------------- the stills

def test_each_still_is_taken_just_before_its_scene_ends( tmp_path, fake_page ):
    paths = mod.write_stills( CHART, TIMES, tmp_path, 0.25 )

    assert paths == [ tmp_path / f"scene-{number}.png" for number in ( 1, 2, 3 ) ]
    assert fake_page.shown == [ draw( CHART, TIMES, time[ "end" ] - 0.25 ) for time in TIMES ]
    assert [ Image.open( path ).getpixel( ( 0, 0 ) )[ 0 ] for path in paths ] == [ 4, 8, 12 ]   # each file holds its own picture


def test_a_lead_longer_than_a_scene_takes_the_still_at_its_start( tmp_path, fake_page ):
    mod.write_stills( CHART, TIMES, tmp_path, 60 )

    assert fake_page.shown == [ draw( CHART, TIMES, time[ "start" ] ) for time in TIMES ]


@pytest.mark.parametrize( "reason, said", [ ( None, "the page closed" ), ( "one frame took too long", "one frame took too long" ) ] )
def test_a_still_that_cannot_be_drawn_names_its_scene( tmp_path, monkeypatch, reason, said ):
    """A deadline that stopped the browser is named over the error the dead browser raised."""
    class Breaking( FakePage ):
        def screenshot( self ):
            if len( self.shown ) < 2: return super().screenshot()
            self.deadline.reason = reason
            raise RuntimeError( "the page closed" )

    page = Breaking()

    def open_page( deadline ):
        page.deadline = deadline
        return contextlib.nullcontext( page )

    monkeypatch.setattr( mod, "_open_page", open_page )

    with pytest.raises( compose.ComposeError, match=f"^The still of scene 2 could not be drawn: {said}$" ): mod.write_stills( CHART, TIMES, tmp_path, 0.25 )
    assert [ path.name for path in tmp_path.iterdir() ] == [ "scene-1.png" ]


def test_the_real_browser_draws_the_stills_the_video_shows( tmp_path, recorded ):
    before  = set( offspring() )
    moments = [ 0.5, 1.3, 2.1 ]                                # each scene's end less 0.3 s, on a frame of the video
    paths   = mod.write_stills( CHART, TIMES, tmp_path, 0.3 )
    stills  = [ Image.open( path ).convert( "RGB" ) for path in paths ]

    assert [ still.size for still in stills ] == [ ( WIDTH, HEIGHT ) ] * 3
    assert all( distance( still, frame_of( recorded[ "video" ], round( moment * compose.FRAME_RATE ) ) ) < 1 for still, moment in zip( stills, moments, strict=True ) )
    assert distance( stills[ 0 ], stills[ 1 ] ) > 1 and distance( stills[ 1 ], stills[ 2 ] ) > 1   # so a swapped moment would show
    assert set( offspring() ) == before


def test_the_recording_shows_the_opening_screens_before_the_first_scene( tmp_path, fake_page ):
    times   = [ { "start": start, "end": start + 0.8, "lines": [ { "start": start, "end": start + 0.8 } ] } for start in ( 0.8, 1.6, 2.4 ) ]
    opening = [ { "end": 0.4, "heading": "Series", "lines": [] }, { "end": 0.8, "heading": "Today", "lines": [] } ]
    mod.record_video( CHART, times, tmp_path / mod.DRAWN_NAME, lambda *_: None, lambda: False, opening=opening )
    assert fake_page.shown[ :2 ] == [ draw( CHART, times, moment, opening ) for moment in ( 0, 0.4 ) ]
    assert fake_page.shown[ 0 ] != draw( CHART, times, 0 )


def test_the_real_recorder_puts_both_opening_screens_in_the_frames( tmp_path ):
    times   = [ { "start": start, "end": start + 0.8, "lines": [ { "start": start, "end": start + 0.8 } ] } for start in ( 0.8, 1.6, 2.4 ) ]
    opening = [ { "end": 0.4, "heading": "Lupin AF", "lines": [ "Process Explainers" ] }, { "end": 0.8, "heading": "How a review works", "lines": [] } ]
    mod.record_video( CHART, times, tmp_path / mod.DRAWN_NAME, lambda *_: None, lambda: False, opening=opening )
    frames = [ frame_of( tmp_path / mod.DRAWN_NAME, number ) for number in ( 2, 12 ) ]
    with mod._watch( None ) as deadline, mod._open_page( deadline ) as page:
        pictures = []
        for svg in ( draw( CHART, times, 0, opening ), draw( CHART, times, 0.4, opening ), draw( CHART, times, 0 ) ):
            page.evaluate( mod.SHOW_SVG, svg )
            pictures.append( Image.open( io.BytesIO( page.screenshot() ) ).convert( "RGB" ) )
    for place, frame in enumerate( frames ):
        gaps = [ distance( frame, picture ) for picture in pictures ]
        assert all( gaps[ place ] * 3 < gap for other, gap in enumerate( gaps ) if other != place ), gaps


# ---------------------------------------------------------------- one piece of video per scene

def kept( folder, data=None, times=TIMES ):
    folder.mkdir( exist_ok=True )
    return mod.record_video( CHART if data is None else data, times, folder / mod.DRAWN_NAME, lambda *_: None, lambda: False, pieces=folder / "pieces" )


def prints_of( video ):
    return subprocess.run( [ "ffmpeg", "-loglevel", "error", "-i", str( video ), "-f", "framemd5", "-" ], capture_output=True, text=True, check=True ).stdout


def names_of( folder ): return sorted( path.name for path in ( folder / "pieces" ).iterdir() )


def test_a_partial_rebuild_draws_one_scene_and_gives_the_frames_of_a_full_one( tmp_path ):
    changed = { **CHART, "scenes": [ *CHART[ "scenes" ][ :2 ], scene( "still", "a" ) ] }
    first   = kept( tmp_path / "part" )
    before  = names_of( tmp_path / "part" )
    part    = kept( tmp_path / "part", changed )
    full    = kept( tmp_path / "full", changed )
    assert first[ "frames" ] == part[ "frames" ] == full[ "frames" ] == 60
    assert 0 < part[ "drawn" ] < full[ "drawn" ]
    assert prints_of( tmp_path / "part" / mod.DRAWN_NAME ) == prints_of( tmp_path / "full" / mod.DRAWN_NAME )
    assert len( before ) == 3 and len( set( before ) & set( names_of( tmp_path / "part" ) ) ) == 2 and len( names_of( tmp_path / "part" ) ) == 3
    assert probe( tmp_path / "part" / mod.DRAWN_NAME, "nb_read_frames" ) == { "nb_read_frames": "60" }


def test_nothing_changed_draws_nothing( tmp_path ):
    kept( tmp_path )
    before = prints_of( tmp_path / mod.DRAWN_NAME )
    assert kept( tmp_path ) == { "frames": 60, "drawn": 0 } and prints_of( tmp_path / mod.DRAWN_NAME ) == before


def faced( text, font="x" ): return f"<svg>\n<style>@font-face{{{font}}}</style>\n{text}</svg>"


def test_a_piece_is_named_by_the_tools_the_drawings_and_their_number():
    a, b, c = faced( "a" ), faced( "b" ), faced( "c" )
    names   = [ mod._name_piece( "tools", [ a, b ] ), mod._name_piece( "other", [ a, b ] ), mod._name_piece( "tools", [ a, c ] ), mod._name_piece( "tools", [ a, b, b ] ) ]
    assert len( set( names ) ) == 4 and names[ 0 ] == mod._name_piece( "tools", [ faced( "a", "y" ), faced( "b", "y" ) ] )


def test_a_new_letter_in_one_scene_leaves_the_other_pieces_and_draws_the_same_frames( tmp_path ):
    changed = { **CHART, "scenes": [ *CHART[ "scenes" ][ :2 ], { **CHART[ "scenes" ][ 2 ], "key_point": "Quiz: 98% Éxact & Zyg?" } ] }
    times   = [ *TIMES[ :2 ], { **TIMES[ 2 ], "end": TIMES[ 2 ][ "end" ] + 1.0 } ]
    fonts   = [ split_font( draw( data, times, 0.0 ) )[ 0 ] for data in ( CHART, changed ) ]
    assert fonts[ 0 ] != fonts[ 1 ]   # the font in the first scene's drawings did change
    kept( tmp_path / "part", times=times )
    before = set( names_of( tmp_path / "part" ) )
    part   = kept( tmp_path / "part", changed, times )
    full   = kept( tmp_path / "full", changed, times )
    assert len( before & set( names_of( tmp_path / "part" ) ) ) == 2 and 0 < part[ "drawn" ] < full[ "drawn" ]
    assert prints_of( tmp_path / "part" / mod.DRAWN_NAME ) == prints_of( tmp_path / "full" / mod.DRAWN_NAME )


def test_the_tools_name_the_browser_ffmpeg_and_its_settings( monkeypatch ):
    told = json.loads( mod._read_tools( FakePage() ) )
    assert told[ 0 ] == "1" and told[ 1 ].startswith( "ffmpeg version" ) and told[ 2 ] == mod.ENCODE and told[ 3:6 ] == [ mod.SHOW_SVG, WIDTH, HEIGHT ]
    assert len( told[ 6 ] ) == 64 and told[ 7 ] == mod.FONT_CUTTER
    monkeypatch.setenv( "PATH", "/nowhere" )
    with pytest.raises( compose.ComposeError, match="^ffmpeg did not start: " ): mod._read_tools( FakePage() )


def test_pieces_that_cannot_be_joined_say_why( tmp_path ):
    ( tmp_path / "broken.mp4" ).write_bytes( b"no video" )
    with pytest.raises( compose.ComposeError, match="^The pieces of the video could not be joined: .+" ): mod._join_pieces( [ tmp_path / "broken.mp4" ], tmp_path )


def test_each_piece_is_encoded_once_and_a_kept_one_still_counts_its_frames( tmp_path, fake_page ):
    told = []
    kept( tmp_path )
    result = mod.record_video( CHART, TIMES, tmp_path / mod.DRAWN_NAME, lambda *call: told.append( call ), lambda: False, pieces=tmp_path / "pieces" )
    assert result == { "frames": 60, "drawn": 0 } and told == [ ( 3, 3, 60, 60 ) ]


def test_a_stop_is_seen_while_kept_pieces_are_counted( tmp_path, fake_page ):
    kept( tmp_path )
    before = ( tmp_path / mod.DRAWN_NAME ).stat().st_mtime_ns
    assert mod.record_video( CHART, TIMES, tmp_path / mod.DRAWN_NAME, lambda *_: None, lambda: True, pieces=tmp_path / "pieces" ) is None
    assert ( tmp_path / mod.DRAWN_NAME ).stat().st_mtime_ns == before and len( names_of( tmp_path ) ) == 3


def test_a_page_that_cannot_take_a_picture_names_the_time( clean, fake_page ):
    def refuses(): raise RuntimeError( "no film" )
    fake_page.screenshot = refuses
    with pytest.raises( compose.ComposeError, match=r"^The drawing stopped at 0\.00 s: no film$" ): record( clean )


# ---------------------------------------------------------------- several pieces at once

@pytest.fixture
def every_core( monkeypatch ):
    """Draw as many at once as asked, however busy the machine is."""
    monkeypatch.setattr( mod, "count_workers", lambda asked: asked )


@pytest.fixture
def fake_pages( monkeypatch ):
    """A page of its own for each browser opened; gives the list of them."""
    pages = []

    def open_page( deadline ):
        pages.append( FakePage() )
        return contextlib.nullcontext( pages[ -1 ] )

    monkeypatch.setattr( mod, "_open_page", open_page )
    return pages


def at_once( folder, data=None, times=TIMES, on_progress=lambda *_: None, should_stop=lambda: False, workers=3, opening=None ):
    folder.mkdir( exist_ok=True )
    return mod.record_video( CHART if data is None else data, times, folder / mod.DRAWN_NAME, on_progress, should_stop, opening=opening, pieces=folder / "pieces", workers=workers )


def no_thread_of_a_piece():
    return not [ thread for thread in threading.enumerate() if thread.name.startswith( "record-piece" ) ]


def test_as_many_are_drawn_at_once_as_asked_and_the_free_cores_allow( monkeypatch ):
    monkeypatch.setattr( mod.os, "sched_getaffinity", lambda pid: set( range( 8 ) ) )
    for load, asked, given in ( ( 0.0, 4, 4 ), ( 5.2, 4, 2 ), ( 30.0, 4, 1 ), ( 0.0, 20, 8 ) ):
        monkeypatch.setattr( mod.os, "getloadavg", lambda: ( load, 0.0, 0.0 ) )
        assert mod.count_workers( asked ) == given, ( load, asked )


def test_pieces_drawn_at_once_give_the_frames_of_pieces_drawn_one_by_one( tmp_path, every_core ):
    one  = kept( tmp_path / "one" )
    many = at_once( tmp_path / "many" )
    assert one[ "frames" ] == many[ "frames" ] == 60 and many[ "drawn" ] > 0
    assert prints_of( tmp_path / "one" / mod.DRAWN_NAME ) == prints_of( tmp_path / "many" / mod.DRAWN_NAME )
    assert names_of( tmp_path / "one" ) == names_of( tmp_path / "many" ) and no_thread_of_a_piece()


def test_progress_from_several_drawings_comes_on_the_callers_thread_and_only_goes_up( tmp_path, every_core, fake_pages ):
    told, threads = [], set()

    def hear( *call ):
        told.append( call )
        threads.add( threading.current_thread() )

    at_once( tmp_path, on_progress=hear )
    assert threads == { threading.current_thread() } and len( fake_pages ) == 4   # one to name the pieces, one each
    assert told[ 0 ] == ( 0, 3, 0, 60 ) and told[ -1 ] == ( 3, 3, 60, 60 )
    assert all( a[ 0 ] <= b[ 0 ] and a[ 2 ] <= b[ 2 ] for a, b in zip( told, told[ 1: ] ) )
    told.clear()
    at_once( tmp_path, on_progress=hear )
    assert told == [ ( 3, 3, 60, 60 ) ]


def test_the_opening_screens_count_in_the_frames_and_not_in_the_scenes( tmp_path, fake_page ):
    times   = [ { "start": time[ "start" ] + 0.4, "end": time[ "end" ] + 0.4, "lines": [ { key: value + 0.4 for key, value in line.items() } for line in time[ "lines" ] ] } for time in TIMES ]
    told    = []
    at_once( tmp_path, times=times, opening=[ { "end": 0.4, "heading": "Lupin AF", "lines": [] } ], on_progress=lambda *call: told.append( call ), workers=1 )
    assert told[ 0 ] == ( 0, 3, 0, 70 ) and told[ 1 ] == ( 0, 3, 10, 70 ) and told[ -1 ] == ( 3, 3, 70, 70 )


def test_two_parts_that_look_the_same_are_one_piece_drawn_once( tmp_path, every_core, fake_pages, monkeypatch ):
    monkeypatch.setattr( mod, "_name_piece", lambda tools, drawings: "same" )
    told = []
    at_once( tmp_path, on_progress=lambda *call: told.append( call ) )
    assert names_of( tmp_path ) == [ "same.mp4" ] and len( fake_pages ) == 1 and told[ -1 ] == ( 3, 3, 60, 60 )


def test_the_first_piece_to_fail_stops_the_rest_and_says_why( tmp_path, every_core, monkeypatch, fake_pages ):
    real, begun = mod._fill_video, threading.Event()

    def fill( frames, drawings, last, page, encoder, work, announce, deadline ):
        if work.name == "part-0":
            assert begun.wait( 10 )
            raise compose.ComposeError( "no film in part 0" )

        def slowly( frame ):
            begun.set()
            time.sleep( 0.3 )
            return announce( frame )

        return real( frames, drawings, last, page, encoder, work, slowly, deadline )

    monkeypatch.setattr( mod, "_fill_video", fill )
    started = time.monotonic()
    with pytest.raises( compose.ComposeError, match="^no film in part 0$" ): at_once( tmp_path, workers=2 )
    assert time.monotonic() - started < 4 and not ( tmp_path / mod.DRAWN_NAME ).exists() and not ( tmp_path / "pieces" ).exists()
    assert no_thread_of_a_piece() and not list( tmp_path.glob( ".record-*" ) )


def test_a_stop_ends_every_drawing_and_writes_no_video( tmp_path, every_core, fake_pages, monkeypatch ):
    real = mod._fill_video

    def fill( frames, drawings, last, page, encoder, work, announce, deadline ):
        def slowly( frame ):
            time.sleep( 0.1 )
            return announce( frame )
        return real( frames, drawings, last, page, encoder, work, slowly, deadline )

    monkeypatch.setattr( mod, "_fill_video", fill )
    assert at_once( tmp_path, should_stop=lambda: True, workers=2 ) is None
    assert not ( tmp_path / mod.DRAWN_NAME ).exists() and not ( tmp_path / "pieces" ).exists() and no_thread_of_a_piece()


def test_an_exception_from_a_callback_ends_every_drawing( tmp_path, every_core, fake_pages ):
    def refuses(): raise KeyError( "gone" )

    def slow_page( deadline ):
        page = FakePage()
        real = page.screenshot
        page.screenshot = lambda: time.sleep( 0.3 ) or real()
        return contextlib.nullcontext( page )

    mod._open_page = slow_page   # fake_pages puts the real one back
    with pytest.raises( KeyError, match="gone" ): at_once( tmp_path, should_stop=refuses )
    assert not ( tmp_path / mod.DRAWN_NAME ).exists() and no_thread_of_a_piece()
