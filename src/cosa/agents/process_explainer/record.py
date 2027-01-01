"""
Records a process explainer's chart as a silent video, one drawn moment at a time.

No clock is involved: frame n shows the chart at n / FRAME_RATE seconds, however long it takes to draw.
Headless Chromium turns each drawing into a picture, and ffmpeg makes the pictures into a video.
"""

import contextlib
import concurrent.futures
import fcntl
import hashlib
import itertools
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil
from fontTools import version as FONT_CUTTER
from playwright.sync_api import sync_playwright

import cosa.utils.util as cu
from cosa.agents.demo_narration.video_folder import NARRATED_NAME
from cosa.agents.process_explainer.draw import draw, split_font
from cosa.agents.process_explainer.layout import HEIGHT, WIDTH
from cosa.agents.process_explainer.style import STYLE_FILE
from cosa.utils.command_runner import RUN_TIMEOUT
from lupin_mcp.demo_video.compose import FRAME_RATE, ComposeError

DRAWN_NAME = "drawn.mp4"     # the silent video's name in a run folder; the gallery and the narrate door do not look for it
LOG_NAME   = "ffmpeg.log"
WORK_START = ".record-"    # the start of a working folder's name, beside the video
FRAME_SECONDS = 60         # the longest one frame may take, or closing the browser, before both programs are killed
LEFT_SECONDS  = 60         # how old an unlocked working folder must be before another run removes it
POLL_SECONDS  = 0.2        # how often a recording with several drawings at once asks whether to stop and reports

# Chromium loads a font only when text needs it, so the page is laid out before it is asked whether the fonts are in.
SHOW_SVG = """async svg => {
    document.body.innerHTML = svg;
    document.body.getBoundingClientRect();
    await document.fonts.ready;
    if ( [ ...document.fonts ].some( font => font.status === "error" ) ) throw new Error( "the chart's font did not load" );
}"""

# A new page may not have painted yet, and Chromium then cannot take its picture. Two animation frames make sure it has.
FIRST_PAINT = "() => new Promise( done => requestAnimationFrame( () => requestAnimationFrame( done ) ) )"

# The colours are written the way players read a large picture, and the file says so. Four threads give the same
# file on every machine.
ENCODE = [ "ffmpeg", "-y", "-loglevel", "error", "-xerror", "-f", "image2pipe", "-framerate", str( FRAME_RATE ), "-c:v", "png", "-i", "-",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-threads", "4", "-movflags", "+faststart" ]


def record_video( scenes, times, output_path, on_progress, should_stop, opening=None, pieces=None, workers=1 ):
    """
    Draw every moment of the chart into a silent mp4.

    Requires:
        - scenes, times and opening are as draw takes them, and the last scene ends after 0
        - output_path is an .mp4 in a folder that exists, and not narrated.mp4, which would list it as narrated
        - pieces is None, or a folder beside output_path that keeps one video per scene between recordings
        - on_progress takes ( scenes done, scene count, frames done, frame count ); the opening screens count in the
          frames and not in the scenes, and without pieces the scenes are all done at once
        - workers is how many pieces may be drawn at once, 1 or more
        - should_stop takes nothing and says whether to stop
        - the caller runs it in a thread of its own, because Playwright refuses a thread with a running event loop

    Ensures:
        - returns { "frames", "drawn" }: how many frames the video has, and how many of them had to be drawn
        - a frame that shows the same as the one before it is written again, not drawn again
        - with pieces, the opening and each scene is a video of its own there, named by what decides its pixels: every
          frame's drawing with its font, the browser, ffmpeg and its settings. One already there is used and not
          drawn again, the video is the pieces joined without encoding them again, and the others are removed
        - the video lasts until the last scene ends, to one frame, and is 1920 by 1080 at FRAME_RATE, as compose() takes it
        - with workers above 1, up to count_workers( workers ) pieces are drawn at once, each with a browser and an
          ffmpeg of its own; the video is the same as one drawn with 1, and the first piece to fail stops the others
        - on_progress and should_stop are called only on the caller's thread, and neither count ever goes down
        - on_progress is called first with 0 scenes done, when a piece finishes, about once for each second of video
          and at the end; frames done equals the frame count only when nothing is left to draw
        - should_stop is asked before every frame, or every POLL_SECONDS when pieces are drawn at once, and once at
          the end; a yes returns None
        - output_path is written in one move, and only when the video is whole; what was there before stays until then
        - the browser, ffmpeg and the working folder are gone on every path, also when a callback raises
        - a frame that takes longer than FRAME_SECONDS kills the browser and ffmpeg, so a frozen program cannot hold it
        - a working folder that a killed run left beside output_path is removed once it is LEFT_SECONDS old

    Raises:
        - ScriptError as draw raises it, before anything is started
        - ComposeError for a wrong output_path, or a browser or ffmpeg that does not start
        - ComposeError naming the time the drawing stopped at, with ffmpeg's own words when ffmpeg failed,
          or saying that a frame took longer than FRAME_SECONDS
        - whatever a callback raises, unchanged
    """
    output = Path( output_path ).resolve()
    if output.suffix != ".mp4" or output.name == NARRATED_NAME: raise ComposeError( f"A silent video must end in .mp4 and not be {NARRATED_NAME}, got {output}" )
    draw( scenes, times, 0, opening )
    _remove_left_folders( output.parent )
    with tempfile.TemporaryDirectory( dir=output.parent, prefix=WORK_START ) as work, _hold( work ), _watch( None ) as deadline, _open_page( deadline ) as page:
        result = _write_frames( scenes, times, page, work, on_progress, should_stop, deadline, opening, pieces, workers )
        if result is not None: ( Path( work ) / DRAWN_NAME ).replace( output )
    return result


def write_stills( scenes, times, folder, lead ):
    """
    Draw one still of each scene as a PNG, for the judge.

    Requires:
        - scenes and times are as draw takes them; folder exists
        - lead is how many seconds before a scene ends its still is taken, so every light has come up
        - the caller runs it in a thread with no running event loop, as record_video

    Ensures:
        - returns the paths scene-1.png, scene-2.png and so on in folder, one per scene, 1920 by 1080
        - a still is taken at its scene's end less lead, and never before the scene starts
        - the browser is gone on every path

    Raises:
        - ScriptError as draw raises it, before the browser starts
        - ComposeError when Chromium does not start, or a still takes longer than FRAME_SECONDS, naming the scene
    """
    moments = [ max( time[ "start" ], time[ "end" ] - lead ) for time in times ]
    drawn   = [ draw( scenes, times, moment ) for moment in moments ]
    paths   = []
    with _watch( None ) as deadline, _open_page( deadline ) as page:
        for number, svg in enumerate( drawn, start=1 ):
            deadline.renew()
            try:
                page.evaluate( SHOW_SVG, svg )
                picture = page.screenshot()
            except Exception as error:   # whatever went wrong, the message must say which scene
                raise ComposeError( f"The still of scene {number} could not be drawn: {deadline.reason or error}" ) from error
            paths.append( Path( folder ) / f"scene-{number}.png" )
            paths[ -1 ].write_bytes( picture )
    return paths


def check_browser():
    """
    Open and close a page as the recorder does, to show that Chromium starts here.

    Requires:
        - the caller runs it in a thread with no running event loop, as record_video

    Ensures:
        - returns None when a page opened and closed; nothing is left running

    Raises:
        - ComposeError when Chromium does not start, or takes longer than FRAME_SECONDS to open or close
    """
    with _watch( None ) as deadline, _open_page( deadline ):
        deadline.renew()


def count_workers( asked ):
    """
    Give how many pieces to draw at once on this machine now.

    Requires:
        - asked is a whole number of 1 or more

    Ensures:
        - returns asked, or fewer when this process has fewer free cores: the cores it may run on, less the load of the
          last minute rounded up; never less than 1
    """
    free = len( os.sched_getaffinity( 0 ) ) - math.ceil( os.getloadavg()[ 0 ] )
    return max( 1, min( asked, free ) )


def _write_frames( scenes, times, page, work, on_progress, should_stop, deadline, opening, pieces, workers ):
    """
    Draw every frame that has no kept piece, and wait until the video is whole.

    Requires:
        - page is what _open_page gives, and work the working folder
        - deadline is what _watch gives; it is renewed before each frame
        - the others are as record_video takes them

    Ensures:
        - returns what record_video returns; work/DRAWN_NAME is whole when that is not None

    Raises:
        - as record_video, for what happens after the start
    """
    total = max( round( times[ -1 ][ "end" ] * FRAME_RATE ), 1 )
    drawings, places = [], []
    for frame in range( total ):
        t = frame / FRAME_RATE
        deadline.renew()
        try:
            drawings.append( draw( scenes, times, t, opening ) )
        except Exception as error:   # whatever went wrong, the message must say when
            raise ComposeError( f"The drawing stopped at {t:.2f} s: {deadline.reason or error}" ) from error
        places.append( sum( time[ "start" ] <= t for time in times ) )
    tools  = None if pieces is None else _read_tools( page )
    used, todo, count, done = [], {}, len( times ), 0
    for _, group in itertools.groupby( range( total ), key=lambda frame: 0 if pieces is None else places[ frame ] ):
        frames = list( group )
        target = None if pieces is None else Path( pieces ) / f"{_name_piece( tools, [ drawings[ frame ] for frame in frames ] )}.mp4"
        scened = count if target is None else int( places[ frames[ 0 ] ] > 0 )   # the scenes this part finishes
        if target is not None:
            used.append( target )
            if target.is_file():
                done += scened
                continue
        todo.setdefault( target, [] ).append( ( frames, scened ) )   # parts that look the same are one piece, drawn once
    written = total - sum( len( frames ) for same in todo.values() for frames, _ in same )
    workers = min( count_workers( workers ), len( todo ) ) if workers > 1 else 1

    def tell():
        """Report how many scenes and frames are finished."""
        on_progress( done, count, written, total )

    tell()
    if workers > 1:
        state = { "written": 0, "done": 0, "drawn": 0 }
        before = ( done, written )

        def look():
            """Ask whether to stop, and report when a scene or another second of video is finished."""
            nonlocal done, written
            deadline.renew()
            if should_stop(): return False
            now = ( before[ 0 ] + state[ "done" ], before[ 1 ] + state[ "written" ] )
            if now[ 0 ] != done or now[ 1 ] // FRAME_RATE > written // FRAME_RATE:
                done, written = now
                tell()
            return True

        if not _draw_at_once( todo, drawings, work, workers, state, look ): return None
        drawn = state[ "drawn" ]
    else:
        last = { "drawing": None, "picture": None, "drawn": 0 }

        def announce( frame ):
            """Ask whether to stop, and report each second of video; returns False to stop."""
            nonlocal written
            if should_stop(): return False
            if written and written % FRAME_RATE == 0: tell()
            written += 1
            return True

        for target, same in todo.items():
            with _start_encoder( work ) as encoder:
                deadline.encoder = encoder
                whole = _fill_video( same[ 0 ][ 0 ], drawings, last, page, encoder, work, announce, deadline )
            deadline.encoder = None
            if not whole: return None
            if target is not None:
                target.parent.mkdir( exist_ok=True )
                ( Path( work ) / DRAWN_NAME ).replace( target )
            done    += sum( scened for _, scened in same )
            written += sum( len( frames ) for frames, _ in same[ 1: ] )
            tell()
        drawn = last[ "drawn" ]
    deadline.renew()   # joining, and closing the browser, are watched too
    if should_stop(): return None
    if pieces is not None:
        _join_pieces( used, work )
        for left in set( Path( pieces ).glob( "*.mp4" ) ) - set( used ): left.unlink()
    return { "frames": total, "drawn": drawn }


def _draw_at_once( todo, drawings, work, workers, state, look ):
    """
    Draw pieces in threads of their own, each with its own browser, ffmpeg and working folder.

    Requires:
        - todo maps each missing piece's path to one ( frame numbers, scenes it finishes ) per part that looks like it
        - state holds the numbers written, done and drawn, all 0
        - look takes nothing, is called on this thread every POLL_SECONDS, and returns False to stop

    Ensures:
        - returns True when every piece is at its path, and False when look said stop
        - a piece is moved to its path only when it is whole, so a finished one stays whatever happens to the others
        - the longest piece is started first
        - every thread, browser and ffmpeg has ended when this returns or raises

    Raises:
        - what the first piece to fail raised, after the others have stopped
        - whatever look raises, unchanged
    """
    stop, guard, failures = threading.Event(), threading.Lock(), []

    def count( key, more ):
        """Add to one of state's numbers."""
        with guard: state[ key ] += more

    def announce( frame ):
        """Count a frame, unless the drawing is to stop."""
        if stop.is_set(): return False
        count( "written", 1 )
        return True

    def draw_one( number, target, same ):
        """Draw one piece, and keep the first failure."""
        if stop.is_set(): return
        try:
            folder = Path( work ) / f"part-{number}"
            folder.mkdir()
            last = { "drawing": None, "picture": None, "drawn": 0 }
            with _watch( None ) as deadline, _open_page( deadline ) as page, _start_encoder( folder ) as encoder:
                deadline.encoder = encoder
                whole = _fill_video( same[ 0 ][ 0 ], drawings, last, page, encoder, folder, announce, deadline )
                deadline.encoder = None
            if not whole: return
            target.parent.mkdir( exist_ok=True )
            ( folder / DRAWN_NAME ).replace( target )
            count( "drawn", last[ "drawn" ] )
            count( "written", sum( len( frames ) for frames, _ in same[ 1: ] ) )
            count( "done", sum( scened for _, scened in same ) )
        except BaseException as error:
            with guard: failures.append( error )
            stop.set()

    ordered = sorted( todo.items(), key=lambda item: -len( item[ 1 ][ 0 ][ 0 ] ) )
    asked   = True
    with concurrent.futures.ThreadPoolExecutor( workers, thread_name_prefix="record-piece" ) as pool:
        try:
            waiting = { pool.submit( draw_one, number, target, same ) for number, ( target, same ) in enumerate( ordered ) }
            while waiting and asked and not failures:
                waiting = concurrent.futures.wait( waiting, timeout=POLL_SECONDS ).not_done
                if not failures: asked = look()
        finally:
            if not asked or failures or sys.exc_info()[ 0 ] is not None: stop.set()
    if failures: raise failures[ 0 ]
    return asked


def _fill_video( frames, drawings, last, page, encoder, work, announce, deadline ):
    """
    Give ffmpeg the picture of each frame of one video, and wait until it has finished.

    Requires:
        - frames are frame numbers, and drawings one drawing per frame of the whole video
        - last holds the drawing and picture made last, and how many pictures were drawn; it is kept up to date
        - announce takes a frame number and returns False to stop

    Ensures:
        - returns False when announce said stop, and True when work/DRAWN_NAME is whole

    Raises:
        - ComposeError naming the time the drawing stopped at
    """
    for frame in frames:
        t = frame / FRAME_RATE
        if not announce( frame ): return False
        deadline.renew()
        try:
            if drawings[ frame ] != last[ "drawing" ]:
                page.evaluate( SHOW_SVG, drawings[ frame ] )
                last[ "picture" ] = page.screenshot()
                last[ "drawing" ] = drawings[ frame ]
                last[ "drawn" ]  += 1
            encoder.stdin.write( last[ "picture" ] )
            encoder.stdin.flush()
        except BrokenPipeError as error:
            raise ComposeError( f"The drawing stopped at {t:.2f} s: {deadline.reason or _end_encoder( encoder, work )}" ) from error
        except Exception as error:   # whatever went wrong, the message must say when
            raise ComposeError( f"The drawing stopped at {t:.2f} s: {deadline.reason or error}" ) from error
    deadline.renew()   # ffmpeg's last frames and the end of the file
    ending = _end_encoder( encoder, work )
    if encoder.returncode != 0: raise ComposeError( f"The drawing stopped at {t:.2f} s: {deadline.reason or ending}" )
    return True


def _read_tools( page ):
    """
    Say which programs and settings turn a drawing into video.

    Requires:
        - page is what _open_page gives

    Ensures:
        - returns one string holding the browser's version, what ffmpeg says of itself, its settings, how a drawing
          is shown, the frame's size, a hash of the charts' font file and the version of what cuts it down

    Raises:
        - ComposeError when ffmpeg does not answer
    """
    try:
        ffmpeg = subprocess.run( [ "ffmpeg", "-version" ], capture_output=True, text=True, timeout=FRAME_SECONDS, check=True ).stdout
    except ( OSError, subprocess.SubprocessError ) as error:
        raise ComposeError( f"ffmpeg did not start: {error}" ) from error
    font = cu.get_file_as_json( cu.get_project_root() + STYLE_FILE )[ "font" ][ "file" ]
    face = hashlib.sha256( Path( cu.get_project_root() + font ).read_bytes() ).hexdigest()
    return json.dumps( [ page.context.browser.version, ffmpeg, ENCODE, SHOW_SVG, WIDTH, HEIGHT, face, FONT_CUTTER ] )


def _name_piece( tools, drawings ):
    """
    Name a piece of video by everything that decides its pixels.

    Requires:
        - tools is what _read_tools gave, and drawings one drawing per frame of the piece

    Ensures:
        - returns 64 hex digits; any other tool, setting, drawing or number of frames gives another name
        - the font inside a drawing is left out: it holds the characters of the whole file, so one new letter anywhere
          would rename every piece, and the tools already name the font file it is cut from
    """
    name = hashlib.sha256( tools.encode() )
    for svg in drawings: name.update( b"\0" + hashlib.sha256( split_font( svg )[ 1 ].encode() ).digest() )
    return name.hexdigest()


def _join_pieces( pieces, work ):
    """
    Join the pieces of a video into work/DRAWN_NAME, without encoding any frame again.

    Requires:
        - pieces are videos that the encoder made with one set of settings, in the order they play

    Raises:
        - ComposeError with ffmpeg's own words when the joining fails
    """
    listed = Path( work ) / "pieces.txt"
    quoted = ( str( piece ).replace( "'", "'\\''" ) for piece in pieces )
    listed.write_text( "".join( f"file '{piece}'\n" for piece in quoted ), encoding="utf-8" )
    call = [ "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str( listed ), "-c", "copy", "-movflags", "+faststart", DRAWN_NAME ]
    done = subprocess.run( call, capture_output=True, text=True, cwd=work, timeout=RUN_TIMEOUT )
    if done.returncode != 0: raise ComposeError( f"The pieces of the video could not be joined: {done.stderr.strip()[ -2000: ]}" )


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
def _open_page( deadline ):
    """
    Open an empty page of the video's size in headless Chromium.

    Requires:
        - deadline is what _watch gives; it is told which helper program to kill with ffmpeg

    Ensures:
        - the browser has closed when the context ends, whatever happened inside
        - the browser is not asked to close once its helper is dead or the deadline has killed it, because then the asking
          never ends

    Raises:
        - ComposeError when the browser cannot be started
    """
    with contextlib.ExitStack() as stack:
        try:
            playwright = stack.enter_context( sync_playwright() )
            helper     = _find_helper( playwright )
            deadline.guard( helper )
            browser = playwright.chromium.launch()
            stack.callback( lambda: deadline.reason is None and process_alive( helper ) and browser.close() )
            page = browser.new_page( viewport={ "width": WIDTH, "height": HEIGHT } )
            page.set_content( "<body style='margin:0'></body>" )
            page.evaluate( FIRST_PAINT )
        except Exception as error:   # Playwright raises a bare Exception when its helper is gone
            raise ComposeError( f"Chromium did not start: {deadline.reason or error}" ) from error
        yield page


def _find_helper( playwright ):
    """
    Give the process number of the Node program that runs the browser for Playwright.

    Requires:
        - playwright is a started sync Playwright

    Ensures:
        - returns the number; Playwright has no public way to say it, so its private fields are read
    """
    return playwright._impl_obj._connection._transport._proc.pid


def process_alive( pid ):
    """
    Say whether a process still runs and has not ended as a zombie.

    Requires:
        - pid is a process number

    Ensures:
        - returns False for a process that is gone or has ended, True otherwise
    """
    try:
        return psutil.Process( pid ).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def descendants_of( pid ):
    """
    Give the numbers of every process under a process, at any depth.

    Requires:
        - pid is a process number

    Ensures:
        - returns a list of numbers, empty when the process is gone or has no children
    """
    try:
        return [ child.pid for child in psutil.Process( pid ).children( recursive=True ) ]
    except psutil.NoSuchProcess:
        return []


class _Deadline:
    """The time by which the next frame must be done, and what to kill when it is not."""

    def __init__( self, encoder ):
        """
        Watch an ffmpeg that is running, or None when there is none.

        Ensures:
            - the first frame is due FRAME_SECONDS from now, and reason is None
        """
        self.encoder = encoder
        self.helper  = None
        self.reason  = None
        self.renew()

    def renew( self ):
        """Move the deadline to FRAME_SECONDS from now."""
        self.due = time.monotonic() + FRAME_SECONDS

    def guard( self, helper ):
        """Kill this helper program, and everything it started, with ffmpeg."""
        self.helper = helper

    def expire( self ):
        """
        Kill ffmpeg, the helper and the browser, and say why.

        Ensures:
            - reason says how long the frame was allowed; a process that is already gone is passed over
        """
        self.reason = f"one frame took more than {FRAME_SECONDS} s, so Chromium and ffmpeg were stopped"
        victims     = ( [] if self.encoder is None else [ self.encoder.pid ] ) + ( [] if self.helper is None else [ self.helper, *descendants_of( self.helper ) ] )
        for number in victims:
            with contextlib.suppress( ProcessLookupError ): os.kill( number, signal.SIGKILL )


@contextlib.contextmanager
def _watch( encoder ):
    """
    Watch the drawing from a thread of its own, and kill its programs when a frame is late.

    Requires:
        - encoder is a running ffmpeg, or None

    Ensures:
        - yields a _Deadline; a call the programs never answer then fails, so the drawing ends with an error
        - the thread has ended when the context does
    """
    deadline = _Deadline( encoder )
    done     = threading.Event()

    def look():
        while not done.wait( max( deadline.due - time.monotonic(), 0 ) ):
            if time.monotonic() >= deadline.due: return deadline.expire()

    watcher = threading.Thread( target=look, name="record-deadline", daemon=True )
    watcher.start()
    try:
        yield deadline
    finally:
        done.set()
        watcher.join()


@contextlib.contextmanager
def _hold( work ):
    """
    Lock a working folder while its run lives, so no other run takes it for a dead one.

    Ensures:
        - the lock goes with the run, however the run ends, because the system drops it when the process ends
    """
    folder = os.open( work, os.O_RDONLY | os.O_DIRECTORY )
    try:
        fcntl.flock( folder, fcntl.LOCK_EX )
        yield
    finally:
        os.close( folder )


def _remove_left_folders( parent ):
    """
    Remove the working folders that killed runs left in a folder.

    Ensures:
        - a folder named WORK_START… is removed when no run holds its lock and it is LEFT_SECONDS old
        - a younger one is left, since a run may not have locked it yet
    """
    for left in sorted( Path( parent ).glob( WORK_START + "*" ) ):
        if not left.is_dir() or time.time() - left.stat().st_mtime < LEFT_SECONDS: continue
        folder = os.open( left, os.O_RDONLY | os.O_DIRECTORY )
        try:
            fcntl.flock( folder, fcntl.LOCK_EX | fcntl.LOCK_NB )
            shutil.rmtree( left )
        except BlockingIOError:
            continue
        finally:
            os.close( folder )
