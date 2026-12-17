"""
Makes a process explainer's video: speech first, then a chart drawn to fit it, then both.

A preview and a narrated video are made by the same code. Only the voice and the file's name differ.
"""

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import cosa.utils.util as cu
from cosa.agents.demo_narration.job import CLOSING_KEY, TITLE_KEY
from cosa.agents.demo_narration.video_folder import CARDS, NARRATION
from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.record import DRAWN_NAME, record_video
from cosa.agents.process_explainer.timing import times_for
from cosa.agents.shared.config_loader import required_non_negative_float
from lupin_mcp.demo_video.compose import DEFAULT_SPEAKER, ComposeError, compose, resolve_output_path, voice_sentences

PREVIEW_NAME = "preview.mp4"   # the silent video's name in a run folder; a narrated one is video_folder.NARRATED_NAME


class _StopAsked( Exception ):
    """The caller asked to stop between two sentences."""


def make_video( scenes, voice, output_path, on_voiced, on_progress, should_stop ):
    """
    Make the video of a checked scene file, in the run folder that output_path is in.

    Requires:
        - scenes is what load_scenes returned
        - voice is a new PacingVoice for a preview, or a new SavedVoice for a narrated video
        - output_path is PREVIEW_NAME or NARRATED_NAME in a run folder that exists, under io/demo-videos
        - on_voiced takes ( sentence, sentence count ), counted from 1
        - on_progress and should_stop are as record_video takes them
        - the caller runs it in a thread of its own, because it starts event loops

    Ensures:
        - returns { "times", "unconfirmed", "frames", "drawn" }: the times of times_for, the numbers of the sentences
          whose speech may be cut off, counted from 1, and record_video's two counts
        - every sentence is voiced before anything is drawn, and compose() gets the same voice, so it buys nothing
        - the cards last as long as the INI settings of every demo video say, read now
        - on_voiced is called after each sentence, and on_progress as record_video calls it
        - should_stop is also asked before each sentence; a yes returns None
        - the folder gains the video, drawn.mp4, narration.txt and cards.json, and no other file
        - a stop or a failure leaves no new video, and one that was there before stays; speech already bought is saved
        - narration.txt and cards.json are written from scenes just before the joining, whatever they held before

    Raises:
        - ScriptError for a chart that cannot be drawn, and ComposeError for a wrong output_path, before any speech
        - ComposeError naming the sentence, counted from 1, whose speech failed or could not be saved
        - ComposeError naming the time the drawing stopped at, or saying why the joining failed
        - whatever a callback raises, unchanged
    """
    output    = resolve_output_path( output_path, cu.get_project_root() )
    folder    = output.parent
    # Spaced as compose() will read them back, so that both passes ask the voice for the same words.
    sentences = [ " ".join( line[ "text" ].split() ) for scene in scenes[ "scenes" ] for line in scene[ "lines" ] ]
    speaker   = scenes.get( "speaker", DEFAULT_SPEAKER )
    lengths   = { "title_seconds": required_non_negative_float( TITLE_KEY ), "closing_seconds": required_non_negative_float( CLOSING_KEY ) }
    draw( scenes, times_for( scenes, [ 1 ] * len( sentences ) ), 0 )
    try:
        results = asyncio.run( voice_sentences( sentences, speaker, _watch( voice, len( sentences ), on_voiced, should_stop ) ) )
    except _StopAsked:
        return None
    times = times_for( scenes, [ result.duration_seconds for result in results ] )
    with tempfile.TemporaryDirectory( dir=folder, prefix=".video-" ) as work:
        drawn  = Path( work ) / DRAWN_NAME
        counts = record_video( scenes, times, drawn, on_progress, should_stop )
        if counts is not None:
            ( folder / NARRATION ).write_text( "\n\n".join( sentences ) + "\n", encoding="utf-8" )
            ( folder / CARDS ).write_text( json.dumps( { "title": scenes.get( "title_card" ), "closing": scenes.get( "closing_card" ) }, indent=2 ), encoding="utf-8" )
            compose( drawn, folder / NARRATION, output, speaker=speaker, tts_client=voice, cards_path=folder / CARDS, **lengths )
            drawn.replace( folder / DRAWN_NAME )
    return None if counts is None else { "times": times, "unconfirmed": [ index + 1 for index in sorted( voice.unconfirmed ) ], **counts }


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
