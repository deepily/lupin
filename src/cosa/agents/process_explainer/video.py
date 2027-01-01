"""
Makes a process explainer's video: speech first, then a chart drawn to fit it, then both.

A preview and a narrated video are made by the same code. Only the voice and the file's name differ.
"""

import asyncio
import json
import math
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import cosa.utils.util as cu
from cosa.agents.demo_narration.job import CLOSING_KEY, TITLE_KEY
from cosa.agents.demo_narration.video_folder import CARDS, NARRATION
from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.record import DRAWN_NAME, check_browser, record_video
from cosa.agents.process_explainer.opening import read_opening
from cosa.agents.process_explainer.timing import times_for
from cosa.agents.process_explainer.voices import silences_of, speakers_of
from cosa.agents.shared.config_loader import required_non_negative_float, required_positive_int
from lupin_mcp.demo_video.compose import FRAME_RATE, ComposeError, compose, resolve_output_path, voice_sentences

PREVIEW_NAME = "preview.mp4"   # the silent video's name in a run folder; a narrated one is video_folder.NARRATED_NAME
PIECES_NAME  = "pieces"   # one video per scene, kept between recordings of one folder
WORKERS_KEY  = "process explainer drawing workers"
TIME_PLACES = 9           # decimals kept of a time in seconds


class _StopAsked( Exception ):
    """The caller asked to stop between two sentences."""


def list_sentences( scenes ):
    """
    Give the sentences of a scene file as they are voiced.

    Requires:
        - scenes is a scene file that passed scenes.check_scenes

    Ensures:
        - returns every line's text in file order, with its white space made single
    """
    return [ " ".join( line[ "text" ].split() ) for scene in scenes[ "scenes" ] for line in scene[ "lines" ] ]


def plan_words( scenes ):
    """
    List what a video says, opening first: each sentence, its speaker and its silence.

    Requires:
        - scenes is a scene file that passed scenes.check_scenes

    Ensures:
        - returns { opening, said, sentences, speakers, silences }: opening as read_opening gives it, said the number of
          the opening's sentences, and one entry of each list per sentence

    Raises:
        - MissingConfigKeyError or ValueError as read_opening, speakers_of or silences_of raise them
    """
    opening = read_opening( scenes )
    first   = opening[ "lines" ] if opening else []
    scene   = speakers_of( scenes )
    return {
        "opening"   : opening,
        "said"      : len( first ),
        "sentences" : [ line[ "text" ] for line in first ] + list_sentences( scenes ),
        "speakers"  : [ line[ "speaker" ] for line in first ] + scene,
        "silences"  : ( opening[ "silences" ] if opening else [] ) + silences_of( scenes, scene ),
    }


def place_words( scenes, words, spoken ):
    """
    Give the opening screens' ends and the scenes' times from the length of each sentence.

    Requires:
        - words holds plan_words' opening and silences, and spoken one length in seconds per sentence

    Ensures:
        - returns ( screens, times, silences ): screens as draw takes them, None without an opening, and times from
          times_for, starting where the last screen ends
        - silences is words' silences, the last of the opening and of each scene lengthened until the next one starts
          on a whole frame, so a scene's frames do not change when an earlier one changes its length
        - every start and end is rounded, so that adding up cannot move a frame into the scene before it
    """
    opening, silences = words[ "opening" ], list( words[ "silences" ] )
    first   = len( opening[ "lines" ] ) if opening else 0
    counts  = ( [ first ] if opening else [] ) + [ len( scene[ "lines" ] ) for scene in scenes[ "scenes" ] ]
    end, last = 0.0, -1
    for count in counts:
        end  += sum( spoken[ last + 1 : last + 1 + count ] ) + sum( silences[ last + 1 : last + 1 + count ] )
        last += count
        whole = math.ceil( round( end * FRAME_RATE, 6 ) ) / FRAME_RATE
        silences[ last ] += whole - end
        end = whole
    screens = None
    if opening:
        ends    = [ sum( spoken[ :count ] ) + sum( silences[ :count ] ) for count in ( opening[ "topic_at" ], first ) ]
        screens = [ { "end": end, **screen } for end, screen in zip( ends, opening[ "screens" ], strict=True ) ]
    times = times_for( scenes, spoken[ first: ], silences[ first: ], screens[ -1 ][ "end" ] if screens else 0.0 )
    for span in [ *times, *( line for time in times for line in time[ "lines" ] ) ]:
        span[ "start" ], span[ "end" ] = round( span[ "start" ], TIME_PLACES ), round( span[ "end" ], TIME_PLACES )
    return screens, times, silences


def make_video( scenes, voice, output_path, on_voiced, on_progress, should_stop, on_joining=None ):
    """
    Make the video of a checked scene file, in the run folder that output_path is in.

    Requires:
        - scenes is what load_scenes returned
        - voice is a new PacingVoice for a preview, or a new SavedVoice for a narrated video
        - output_path is PREVIEW_NAME or NARRATED_NAME in a run folder that exists, under io/demo-videos
        - on_voiced takes ( sentence, sentence count ), counted from 1
        - on_progress and should_stop are as record_video takes them
        - on_joining is None, or takes nothing
        - the caller runs it in a thread of its own, because it starts event loops

    Ensures:
        - returns { "times", "title_seconds", "unconfirmed", "frames", "drawn" }: the times of times_for, the length of
          the title card before them (0 with no card), the numbers of the sentences whose speech may be cut off, counted
          from 1, and record_video's two counts
        - each line is voiced by the one speakers_of names, the same in a preview and a narrated video
        - after each scene, and where the speaker changes, the picture, the captions and the sound all wait as silences_of says
        - nothing is voiced until the run folder takes files and ffmpeg, ffprobe and Chromium are there
        - every sentence is voiced before anything is drawn, and compose() gets the same voice, so it buys nothing
        - the cards last as long as the INI settings of every demo video say, read now
        - on_voiced is called after each sentence, and on_progress as record_video calls it
        - on_joining, when given, is called once, between the drawing and the joining
        - should_stop is also asked before each sentence, and once the joining has ended; a yes returns None
        - the joining itself is not stopped part way, because compose() takes no stop
        - everything is made in a working folder, and moved into the run folder only when the video is whole
        - the folder gains the video, drawn.mp4, narration.txt, cards.json and the pieces folder, and no other file
        - narration.txt and cards.json are written from scenes, but moved only when their bytes changed, so a
          redraw with the same words leaves a narrated folder narrated
        - a stop or a failure leaves the folder as it was; speech already bought is saved, and so is a finished piece

    Raises:
        - ScriptError for a chart that cannot be drawn, before any speech
        - MissingConfigKeyError or ValueError as speakers_of or silences_of raise them, before any speech
        - ComposeError, before any speech, for a wrong output_path, a folder that takes no files, or a missing tool
        - ComposeError naming the sentence, counted from 1, whose speech failed or could not be saved
        - ComposeError naming the time the drawing stopped at, or saying why the joining failed
        - whatever a callback raises, unchanged
    """
    output    = resolve_output_path( output_path, cu.get_project_root() )
    folder    = output.parent
    # Spaced as compose() will read them back, so that both passes ask the voice for the same words.
    words     = plan_words( scenes )
    opening, sentences, speakers, silences, said = ( words[ key ] for key in ( "opening", "sentences", "speakers", "silences", "said" ) )
    lengths   = { "title_seconds": required_non_negative_float( TITLE_KEY ), "closing_seconds": required_non_negative_float( CLOSING_KEY ) }
    texts     = { NARRATION: "\n\n".join( sentences ) + "\n", CARDS: json.dumps( { "title": scenes.get( "title_card" ), "closing": scenes.get( "closing_card" ) }, indent=2 ) }
    draw( scenes, times_for( scenes, [ 1 ] * ( len( sentences ) - said ) ), 0 )
    for screen in opening[ "screens" ] if opening else []: draw( scenes, [], 0, [ { "end": 1, **screen } ] )
    try:
        holder = tempfile.TemporaryDirectory( dir=folder, prefix=".video-" )
    except OSError as error:
        raise ComposeError( f"Cannot write in {folder}: {error}" ) from error
    with holder as work:
        made = _make_in( Path( work ), texts, scenes, opening, sentences, speakers, silences, voice, output, lengths, on_voiced, on_progress, should_stop, on_joining )
    return made


def _make_in( work, texts, scenes, opening, sentences, speakers, silences, voice, output, lengths, on_voiced, on_progress, should_stop, on_joining ):
    """
    Write, check, voice, draw and join in work, then move what changed into output's folder.

    Requires:
        - work is an empty folder in output's folder; texts maps narration.txt and cards.json to their text, from sentences

    Ensures:
        - returns what make_video returns, and nothing is voiced before the texts are written and the tools checked
    """
    try:
        for name, text in texts.items(): ( work / name ).write_text( text, encoding="utf-8" )
    except OSError as error:
        raise ComposeError( f"Cannot write in {output.parent}: {error}" ) from error
    _check_tools()
    try:
        results = asyncio.run( voice_sentences( sentences, speakers, _watch( voice, len( sentences ), on_voiced, should_stop ) ) )
    except _StopAsked:
        return None
    spoken  = [ result.duration_seconds for result in results ]
    screens, times, silences = place_words( scenes, { "opening": opening, "silences": silences }, spoken )
    if opening: lengths = { **lengths, "title_seconds": 0.0 }   # the drawn opening takes the silent title card's place
    counts = record_video( scenes, times, work / DRAWN_NAME, on_progress, should_stop, screens, output.parent / PIECES_NAME, required_positive_int( WORKERS_KEY ) )
    if counts is None: return None
    if on_joining is not None: on_joining()
    compose( work / DRAWN_NAME, work / NARRATION, work / output.name, speaker=speakers, silences=silences, tts_client=voice, cards_path=work / CARDS, **lengths )
    if should_stop(): return None
    # The video goes last, so a failure part way never leaves it beside files it was not made from.
    for name in ( NARRATION, CARDS ):
        if not ( output.parent / name ).is_file() or ( output.parent / name ).read_bytes() != ( work / name ).read_bytes(): ( work / name ).replace( output.parent / name )
    ( work / DRAWN_NAME ).replace( output.parent / DRAWN_NAME )
    ( work / output.name ).replace( output )
    title_seconds = lengths[ "title_seconds" ] if scenes.get( "title_card" ) and not opening else 0.0
    return { "times": times, "title_seconds": title_seconds, "unconfirmed": [ index + 1 for index in sorted( voice.unconfirmed ) ], **counts }


def _check_tools():
    """
    Make sure the drawing and the joining can run, before any speech is bought.

    Raises:
        - ComposeError naming ffmpeg or ffprobe when shutil.which cannot find it, or as check_browser raises it
    """
    missing = [ tool for tool in ( "ffmpeg", "ffprobe" ) if shutil.which( tool ) is None ]
    if missing: raise ComposeError( f"Needed but not installed: {', '.join( missing )}" )
    check_browser()


def _watch( voice, count, on_voiced, should_stop ):
    """
    Wrap a voice for voice_sentences, to report each sentence and to stop between two.

    Ensures:
        - the result has only generate_segment_audio, which gives what the voice gives
        - an exception from the voice becomes a ComposeError that names the sentence; one from a callback stays as it is
    """
    async def generate_segment_audio( segment, index ):
        """Voice one sentence, unless the caller asks to stop first."""
        if should_stop(): raise _StopAsked()
        try:
            result = await voice.generate_segment_audio( segment, index )
        except Exception as error:   # whatever went wrong, the message must say where
            raise ComposeError( f"Speech failed for sentence {index + 1}: {error}" ) from error
        if result.success and result.pcm_audio: on_voiced( index + 1, count )
        return result
    return SimpleNamespace( generate_segment_audio=generate_segment_audio )
