"""
Records a process explainer's chart as a silent video, one drawn moment at a time.

No clock is involved: frame n shows the chart at n / FRAME_RATE seconds, however long it takes to draw.
Headless Chromium turns each drawing into a picture, and ffmpeg makes the pictures into a video.
"""

import contextlib
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from cosa.agents.demo_narration.video_folder import NARRATED_NAME
from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.layout import HEIGHT, WIDTH
from cosa.utils.command_runner import RUN_TIMEOUT
from lupin_mcp.demo_video.compose import FRAME_RATE, ComposeError

DRAWN_NAME = "drawn.mp4"     # the silent video's name in a run folder; the gallery and the narrate door do not look for it
LOG_NAME   = "ffmpeg.log"

# Chromium loads a font only when text needs it, so the page is laid out before it is asked whether the fonts are in.
SHOW_SVG = """async svg => {
    document.body.innerHTML = svg;
    document.body.getBoundingClientRect();
    await document.fonts.ready;
    if ( [ ...document.fonts ].some( font => font.status === "error" ) ) throw new Error( "the chart's font did not load" );
}"""

# The colours are written the way players read a large picture, and the file says so. Four threads give the same
# file on every machine.
ENCODE = [ "ffmpeg", "-y", "-loglevel", "error", "-xerror", "-f", "image2pipe", "-framerate", str( FRAME_RATE ), "-c:v", "png", "-i", "-",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-threads", "4", "-movflags", "+faststart" ]


def record_video( scenes, times, output_path, on_progress, should_stop ):
    """
    Draw every moment of the chart into a silent mp4.

    Requires:
        - scenes and times are as draw takes them, and the last scene ends after 0
        - output_path is an .mp4 in a folder that exists, and not narrated.mp4, which would list it as narrated
        - on_progress takes ( scene, scene count, frame, frame count ), each counted from 1
        - should_stop takes nothing and says whether to stop
        - the caller runs it in a thread of its own, because Playwright refuses a thread with a running event loop

    Ensures:
        - returns { "frames", "drawn" }: how many frames the video has, and how many of them had to be drawn
        - a frame that shows the same as the one before it is written again, not drawn again
        - the video lasts until the last scene ends, to one frame, and is 1920 by 1080 at FRAME_RATE, as compose() takes it
        - on_progress is called as each scene starts and once for each second of video
        - should_stop is asked before every frame and once at the end; a yes returns None
        - output_path is written in one move, and only when the video is whole; what was there before stays until then
        - the browser, ffmpeg and the working folder are gone on every path, also when a callback raises

    Raises:
        - ScriptError as draw raises it, before anything is started
        - ComposeError for a wrong output_path, or a browser or ffmpeg that does not start
        - ComposeError naming the time the drawing stopped at, with ffmpeg's own words when ffmpeg failed
        - whatever a callback raises, unchanged
    """
    output = Path( output_path ).resolve()
    if output.suffix != ".mp4" or output.name == NARRATED_NAME: raise ComposeError( f"A silent video must end in .mp4 and not be {NARRATED_NAME}, got {output}" )
    draw( scenes, times, 0 )
    with tempfile.TemporaryDirectory( dir=output.parent, prefix=".record-" ) as work, _start_encoder( work ) as encoder, _open_page() as page:
        result = _write_frames( scenes, times, page, encoder, work, on_progress, should_stop )
        if result is not None: ( Path( work ) / DRAWN_NAME ).replace( output )
    return result


def _write_frames( scenes, times, page, encoder, work, on_progress, should_stop ):
    """
    Give ffmpeg the picture of every frame, and wait until it has finished the video.

    Requires:
        - page is what _open_page gives, encoder what _start_encoder gives, and work the folder it works in
        - the others are as record_video takes them

    Ensures:
        - returns what record_video returns; the video is whole when that is not None

    Raises:
        - as record_video, for what happens after the start
    """
    total  = max( round( times[ -1 ][ "end" ] * FRAME_RATE ), 1 )
    before = shown = None
    drawn  = 0
    for frame in range( total ):
        t     = frame / FRAME_RATE
        scene = max( sum( time[ "start" ] <= t for time in times ), 1 )
        if should_stop(): return None
        if scene != before or frame % FRAME_RATE == 0: on_progress( scene, len( times ), frame + 1, total )
        before = scene
        try:
            svg = draw( scenes, times, t )
            if svg != shown:
                page.evaluate( SHOW_SVG, svg )
                picture = page.screenshot()
                shown   = svg
                drawn  += 1
            encoder.stdin.write( picture )
            encoder.stdin.flush()
        except BrokenPipeError as error:
            raise ComposeError( f"The drawing stopped at {t:.2f} s: {_end_encoder( encoder, work )}" ) from error
        except Exception as error:   # whatever went wrong, the message must say when
            raise ComposeError( f"The drawing stopped at {t:.2f} s: {error}" ) from error
    ending = _end_encoder( encoder, work )
    if encoder.returncode != 0: raise ComposeError( f"The drawing stopped at {t:.2f} s: {ending}" )
    return None if should_stop() else { "frames": total, "drawn": drawn }


@contextlib.contextmanager
def _start_encoder( folder ):
    """
    Start ffmpeg, which reads PNG pictures and writes DRAWN_NAME in folder.

    Ensures:
        - its messages go to a file, so however many there are, they never hold the drawing up
        - it has ended when the context does, whatever happened inside

    Raises:
        - ComposeError when it cannot be started
    """
    with open( Path( folder ) / LOG_NAME, "wb" ) as log:
        try:
            encoder = subprocess.Popen( [ *ENCODE, DRAWN_NAME ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log, cwd=folder )
        except OSError as error:
            raise ComposeError( f"ffmpeg did not start: {error}" ) from error
    try:
        yield encoder
    finally:
        encoder.kill()
        with contextlib.suppress( BrokenPipeError ): encoder.stdin.close()
        encoder.wait()


def _end_encoder( encoder, folder ):
    """
    Tell ffmpeg there are no more pictures, and wait until it has finished the video.

    Ensures:
        - returns its exit code and its own messages, as text
        - one that does not finish within RUN_TIMEOUT is stopped, and its exit code then says so
    """
    with contextlib.suppress( BrokenPipeError ): encoder.stdin.close()
    try:
        encoder.wait( timeout=RUN_TIMEOUT )
    except subprocess.TimeoutExpired:
        encoder.kill()
    return f"ffmpeg exited {encoder.wait()}: {( Path( folder ) / LOG_NAME ).read_text( encoding='utf-8', errors='replace' ).strip()[ -2000: ]}"


@contextlib.contextmanager
def _open_page():
    """
    Open an empty page of the video's size in headless Chromium.

    Ensures:
        - the browser has closed when the context ends, whatever happened inside

    Raises:
        - ComposeError when the browser cannot be started
    """
    with contextlib.ExitStack() as stack:
        try:
            browser = stack.enter_context( sync_playwright() ).chromium.launch()
            stack.callback( browser.close )
            page = browser.new_page( viewport={ "width": WIDTH, "height": HEIGHT } )
            page.set_content( "<body style='margin:0'></body>" )
        except PlaywrightError as error:
            raise ComposeError( f"Chromium did not start: {error}" ) from error
        yield page
