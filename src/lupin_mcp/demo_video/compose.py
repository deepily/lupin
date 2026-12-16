"""
Join a voiced, captioned narration to a Playwright recording and write an mp4.

Without a timeline the narration sets the length of the result.
A longer video is cut to it, and a shorter one holds its last frame until the voice stops.
With the recording's timeline.json the video is cut a short tail after its last action.
The last frame is then held only when the voice runs past that point. Each sentence is voiced
on its own, so its caption is shown for the measured length of its audio.

A paragraph of the narration may start with `[at <text>]`. Its first sentence then starts at the
first timeline action whose target contains that text, searching after the previous anchor's action.
Silence fills the gap when the voice is early. When the voice is late, the frame just before the
action is held, so the action happens later.

Usage:
    python -m lupin_mcp.demo_video.compose video.webm narration.txt io/write-ups/demo.mp4 [--timeline timeline.json]
"""

import argparse
import asyncio
import dataclasses
import json
import math
import re
import sys
import tempfile
from pathlib import Path

import cosa.utils.util as cu
from cosa.agents.dm_quality_judge.xml_models_v2 import split_sentences as split_paragraph
from cosa.agents.podcast_generator.audio_stitcher import PodcastAudioStitcher
from cosa.agents.podcast_generator.state import ScriptSegment, strip_prosody_markers
from cosa.agents.podcast_generator.tts_client import PodcastTTSClient
from cosa.utils.command_runner import run_command

OUTPUT_DIRS     = ( "io/write-ups", "io/demo-videos" )
DEFAULT_SPEAKER = "Maria"
FRAME_RATE      = 25
BREAK_TAG_RE    = re.compile( r"<break\b[^>]*>" )
LOOK_ALIKES     = str.maketrans( { "{": "(", "}": ")", "<": "\u2039", ">": "\u203a", "\\": "\u2216" } )
PARAGRAPH_RE    = re.compile( r"\n\s*\n" )
ANCHOR_RE       = re.compile( r"\s*\[at ([^\]\n]*)\](?=\s|$)" )   # the one spelling a mark may take, at the start of its paragraph
MARK_LIKE_RE    = re.compile( r"\[at", re.IGNORECASE )              # anything left that looks like a mark, which would be voiced
SAMPLE_RATE     = 24000


class ComposeError( Exception ):
    """A demo video could not be built; the message says which step failed."""


def split_sentences( text ):
    """
    Split narration text into the sentences that are voiced and captioned.

    Requires:
        - text is a string

    Ensures:
        - a blank line always ends a sentence, so a heading is voiced on its own
        - inside a paragraph it splits as the DM judge's splitter does, keeping abbreviations whole
        - collapses whitespace inside each sentence and drops empty ones
    """
    return [ sentence for paragraph in PARAGRAPH_RE.split( text ) for sentence in split_paragraph( paragraph ) ]


def split_anchored( text ):
    """
    Split narration text into sentences, each with the anchor its paragraph starts with.

    Requires:
        - text is a string

    Ensures:
        - returns ( sentences, anchors ) of the same length; sentences are what split_sentences gives
          for the text with every `[at ...]` mark taken off the start of its paragraph
        - anchors[ n ] is the mark's text on the first sentence of a marked paragraph, else None

    Raises:
        - ComposeError when a mark is blank or has no sentence after it
        - ComposeError on any other `[at`, in any case, so a misspelled or misplaced mark is never voiced
    """
    sentences, anchors = [], []
    for paragraph in PARAGRAPH_RE.split( text ):
        mark = ANCHOR_RE.match( paragraph )
        if mark is None:
            rest, anchor = paragraph, None
        else:
            rest, anchor = paragraph[ mark.end(): ], mark.group( 1 ).strip()
        found = split_sentences( rest )
        if mark is not None and not ( anchor and found ):
            raise ComposeError( f"An [at ...] mark needs text to find and a sentence after it: {paragraph.strip()!r}" )
        if MARK_LIKE_RE.search( rest ):
            raise ComposeError( f"An [at ...] mark must start its paragraph and be written `[at text]`: {paragraph.strip()!r}" )
        sentences += found
        anchors   += [ anchor if number == 0 else None for number in range( len( found ) ) ]
    return sentences, anchors


def find_anchor_times( anchors, actions ):
    """
    Turn each anchor into the time its action starts in the recording.

    Requires:
        - anchors holds text or None, in narration order
        - actions is the timeline's action list, each with a target and a start time t

    Ensures:
        - returns one time or None per anchor
        - an anchor matches the first action whose target contains it, ignoring case, after the previous anchor's action

    Raises:
        - ComposeError when no later action matches
        - ComposeError when the matched action starts before the previous anchor's action
    """
    times, after, previous = [], 0, 0.0
    for anchor in anchors:
        if anchor is None:
            times.append( None )
            continue
        for index in range( after, len( actions ) ):
            if anchor.casefold() in actions[ index ][ "target" ].casefold():
                break
        else:
            raise ComposeError( f"[at {anchor}] matches no action after the previous [at ...]; anchors must follow the recording's order" )
        if actions[ index ][ "t" ] < previous:
            raise ComposeError( f"[at {anchor}] matches an action that starts before the previous [at ...]; anchors must follow the recording's order" )
        previous = actions[ index ][ "t" ]
        times.append( previous )
        after = index + 1
    return times


def place_sentences( durations, times ):
    """
    Decide when each sentence starts, and where the picture must be held for that.

    Requires:
        - durations and times have the same length; times holds the source times of find_anchor_times
        - times that are not None never go backwards

    Ensures:
        - returns ( starts, holds ): each sentence's start in the finished video, and ( frame, count )
          pairs saying which frame of the finished picture is repeated count more times
        - a sentence with no time starts when the one before it ends
        - a sentence with a time starts when its action happens in the finished video
        - when the voice before it runs past the action, the frame just before the action is held
          until the voice is done, so the action moves later
        - no held frame is earlier than the previous timed sentence's action, so that sentence stays on its action
    """
    starts, holds, held, cursor, floor = [], [], 0.0, 0.0, 0
    for duration, time in zip( durations, times, strict=True ):
        start = cursor
        if time is not None:
            start = time + held
            if cursor > start:
                count  = math.ceil( ( cursor - start ) * FRAME_RATE )
                holds.append( ( max( round( start * FRAME_RATE ) - 1, floor ), count ) )
                held  += count / FRAME_RATE
                start += count / FRAME_RATE
            floor = round( start * FRAME_RATE )
        starts.append( start )
        cursor = start + duration
    return starts, holds


def pad_speech( results, starts ):
    """
    Put silence in front of each sentence's audio so that it starts on time.

    Requires:
        - results and starts have the same length
        - each start is no earlier than the end of the audio before it

    Ensures:
        - returns results whose audio, joined in order, plays sentence n at starts[ n ], to one sample
    """
    padded, samples = [], 0
    for result, start in zip( results, starts, strict=True ):
        silence  = max( round( start * SAMPLE_RATE ) - samples, 0 )
        audio    = bytes( silence * 2 ) + result.pcm_audio
        samples += len( audio ) // 2
        padded.append( dataclasses.replace( result, pcm_audio=audio, duration_seconds=len( audio ) / 2 / SAMPLE_RATE ) )
    return padded


def caption_text( sentence ):
    """
    Turn a voiced sentence into the text shown on screen.

    Requires:
        - sentence is a string

    Ensures:
        - prosody markers and <break> tags are removed
        - braces, angle brackets and backslashes become look-alike characters
        - libass would otherwise read them as style commands, markup or line breaks
    """
    shown = BREAK_TAG_RE.sub( " ", strip_prosody_markers( sentence ) )
    return " ".join( shown.translate( LOOK_ALIKES ).split() )


def format_timestamp( seconds ):
    """
    Format a time in seconds as an SRT timestamp, HH:MM:SS,mmm.

    Requires:
        - seconds is a number of at least 0

    Ensures:
        - the time is rounded to the nearest millisecond
    """
    millis          = round( seconds * 1000 )
    hours, millis   = divmod( millis, 3_600_000 )
    minutes, millis = divmod( millis, 60_000 )
    secs, millis    = divmod( millis, 1000 )
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_srt( sentences, durations, starts=None ):
    """
    Build an SRT caption file that follows the voiced sentences.

    Requires:
        - sentences and durations have the same length
        - durations are the audio lengths in seconds
        - starts is None, or one start time per sentence

    Ensures:
        - cue n starts at starts[ n ]; with no starts, where cue n-1 ended
        - a sentence with no visible text takes its time but gets no cue

    Raises:
        - ValueError if the two lengths differ
    """
    cues  = []
    start = 0.0
    given = [ None ] * len( sentences ) if starts is None else starts
    for sentence, duration, at in zip( sentences, durations, given, strict=True ):
        if at is not None: start = at
        end   = start + duration
        shown = caption_text( sentence )
        if shown:
            cues.append( f"{len( cues ) + 1}\n{format_timestamp( start )} --> {format_timestamp( end )}\n{shown}\n" )
        start = end
    return "\n".join( cues )


def resolve_output_path( output_path, project_root ):
    """
    Resolve the output path and confirm it is an mp4 under io/write-ups or io/demo-videos.

    Requires:
        - output_path and project_root are path strings
        - a relative output_path is read from project_root

    Ensures:
        - returns the resolved absolute Path

    Raises:
        - ComposeError if the path leaves both folders or does not end in .mp4
    """
    root     = Path( project_root ).resolve()
    resolved = ( root / output_path ).resolve()
    if not any( resolved.is_relative_to( ( root / folder ).resolve() ) for folder in OUTPUT_DIRS ):
        raise ComposeError( f"Output must be under {' or '.join( OUTPUT_DIRS )}, got {resolved}" )
    if resolved.suffix.lower() != ".mp4":
        raise ComposeError( f"Output must end in .mp4, got {resolved.name}" )
    return resolved


def read_trim_seconds( timeline_path ):
    """
    Read where a recording's picture should be cut: its last action plus the tail.

    Requires:
        - timeline_path is the timeline.json written beside the recording

    Ensures:
        - returns last_action_seconds plus tail_seconds, or None when no action was noted
        - both numbers are finite and at least 0

    Raises:
        - ComposeError if the file cannot be read, or either number is missing, negative or not finite
    """
    try:
        data = json.loads( Path( timeline_path ).read_text( encoding="utf-8" ) )
        last = float( data[ "last_action_seconds" ] )
        tail = float( data[ "tail_seconds" ] )
    except ( OSError, ValueError, KeyError, TypeError ) as error:
        raise ComposeError( f"Timeline unreadable: {timeline_path}: {error!r}" ) from error
    if not all( math.isfinite( value ) and value >= 0 for value in ( last, tail ) ):
        raise ComposeError( f"Timeline unreadable: {timeline_path}: last action {last} and tail {tail} must be finite and at least 0" )
    return last + tail if last > 0 else None


def read_actions( timeline_path ):
    """
    Read the recording's actions, for a narration that anchors to them.

    Requires:
        - timeline_path is the timeline.json written beside the recording, or None

    Ensures:
        - returns the list of actions, each with a text target and a finite start time of at least 0

    Raises:
        - ComposeError when there is no timeline, or its actions cannot be read
    """
    if timeline_path is None:
        raise ComposeError( "The narration has [at ...] marks, but the recording has no timeline.json" )
    try:
        data    = json.loads( Path( timeline_path ).read_text( encoding="utf-8" ) )
        actions = [ { "target": str( entry[ "target" ] ), "t": float( entry[ "t" ] ) } for entry in data[ "actions" ] ]
    except ( OSError, ValueError, KeyError, TypeError ) as error:
        raise ComposeError( f"Timeline unreadable: {timeline_path}: {error!r}" ) from error
    if not all( math.isfinite( entry[ "t" ] ) and entry[ "t" ] >= 0 for entry in actions ):
        raise ComposeError( f"Timeline unreadable: {timeline_path}: every action time must be finite and at least 0" )
    return actions


def read_video_seconds( video_path ):
    """
    Measure how long a video is, with ffprobe.

    Requires:
        - video_path is the path of a video file
        - ffprobe is installed

    Ensures:
        - returns the length in seconds, finite and above 0

    Raises:
        - ComposeError if ffprobe fails or reports no usable length
    """
    command = [ "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str( video_path ) ]
    code, stdout, stderr = run_command( command, split=True )
    try:
        seconds = float( stdout.strip() ) if code == 0 else math.nan
    except ValueError:
        seconds = math.nan
    if not math.isfinite( seconds ) or seconds <= 0:
        raise ComposeError( f"Video length unreadable: {video_path}: {( stderr or stdout ).strip()[ -500: ]}" )
    return seconds


def build_ffmpeg_command( video_path, audio_name, captions_name, duration, output_name, trim_seconds=None, holds=() ):
    """
    Build the ffmpeg command that joins video, audio and captions.

    Requires:
        - video_path is an absolute path to the recording
        - audio_name, captions_name and output_name are plain names in ffmpeg's working folder
        - duration is the narration length in seconds, above 0
        - trim_seconds is None or above 0
        - holds is the ( frame, count ) list of place_sentences, in ascending order

    Ensures:
        - with trim_seconds the picture is cut there first, and the result lasts as long as the longer
          of the narration and that cut plus the held time, so no action is lost
        - each held frame is repeated after the cut and before the captions are drawn
        - the video is padded with its last frame, then both streams are cut at the result's length
        - the result is H.264 with even dimensions and AAC audio, playable in a browser
    """
    held    = sum( count for _, count in holds ) / FRAME_RATE
    seconds = f"{max( duration, trim_seconds + held if trim_seconds else 0 ):.3f}"
    loops   = [ f"loop=loop={count}:size=1:start={frame}" for frame, count in holds ]
    # loop leaves the repeated frames' times unset, so every frame is numbered again.
    if loops: loops.append( f"setpts=N/{FRAME_RATE}/TB" )
    cut     = [] if trim_seconds is None else [ f"trim=duration={trim_seconds:.3f}" ]
    filters = ",".join( cut + [
        f"fps={FRAME_RATE}",
    ] + loops + [
        f"tpad=stop_mode=clone:stop_duration={seconds}",
        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        f"subtitles={captions_name}",
    ] )
    return [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str( video_path ),
        "-i", audio_name,
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", filters,
        "-af", "apad",
        "-t", seconds,
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-movflags", "+faststart",
        output_name,
    ]


async def voice_sentences( sentences, speaker, tts_client ):
    """
    Voice every sentence in order, stopping at the first failure.

    Requires:
        - sentences is a list of non-empty strings
        - tts_client has the generate_segment_audio coroutine of PodcastTTSClient

    Ensures:
        - returns one successful result per sentence

    Raises:
        - ComposeError if any sentence fails, so no narration is left with a gap
    """
    results = []
    for index, sentence in enumerate( sentences ):
        segment = ScriptSegment( speaker=speaker, role="expert", text=sentence )
        result  = await tts_client.generate_segment_audio( segment, index )
        if not result.success or not result.pcm_audio:
            raise ComposeError( f"Speech failed for sentence {index + 1}: {result.error_message}" )
        results.append( result )
    return results


def compose( video_path, narration_path, output_path, speaker=DEFAULT_SPEAKER, tts_client=None, project_root=None,
             timeline_path=None ):
    """
    Voice a narration file, caption it onto a recording and write the mp4.

    Requires:
        - video_path is a video ffmpeg can read
        - narration_path is a UTF-8 text file
        - output_path is an .mp4 under io/write-ups or io/demo-videos
        - timeline_path is None or the recording's timeline.json
        - ffmpeg and ffprobe are installed

    Ensures:
        - returns the Path of the written file
        - an existing file at output_path is replaced only when the whole run succeeds
        - tts_client defaults to PodcastTTSClient, which calls a paid service
        - with a timeline the cut is at most the video's length, so the result never outlasts both the voice and the held video
        - an `[at ...]` paragraph is voiced and captioned from its action on, as the module docstring says
        - the marks are never voiced or shown
        - no speech is requested until the paths, the text, the timeline and the video length have been checked

    Raises:
        - ComposeError on a bad path or timeline, empty narration, an `[at ...]` mark that finds no action
          or falls past the cut, or a failed speech, stitch or ffmpeg step
    """
    output = resolve_output_path( output_path, project_root or cu.get_project_root() )
    video  = Path( video_path ).resolve()
    if not video.is_file():
        raise ComposeError( f"Video not found: {video}" )
    narration = Path( narration_path )
    if not narration.is_file():
        raise ComposeError( f"Narration file not found: {narration}" )
    sentences, anchors = split_anchored( narration.read_text( encoding="utf-8" ) )
    if not sentences:
        raise ComposeError( f"Narration file is empty: {narration}" )
    trim = None if timeline_path is None else read_trim_seconds( timeline_path )
    if trim is not None: trim = min( trim, read_video_seconds( video ) )
    times = anchors
    if any( anchor is not None for anchor in anchors ):
        times = find_anchor_times( anchors, read_actions( timeline_path ) )
        end   = read_video_seconds( video ) if trim is None else trim
        if any( time is not None and time >= end for time in times ):
            raise ComposeError( f"An [at ...] action happens after the picture ends at {end:.3f} s" )

    client  = tts_client if tts_client is not None else PodcastTTSClient()
    results = asyncio.run( voice_sentences( sentences, speaker, client ) )

    durations     = [ result.duration_seconds for result in results ]
    starts, holds = place_sentences( durations, times )

    output.parent.mkdir( parents=True, exist_ok=True )
    with tempfile.TemporaryDirectory( dir=output.parent, prefix=".compose-" ) as work:
        work   = Path( work )
        stitch = PodcastAudioStitcher().stitch_segments( pad_speech( results, starts ), str( work / "narration.mp3" ) )
        if not stitch.success:
            raise ComposeError( f"Audio stitching failed: {stitch.error_message}" )
        srt = build_srt( sentences, durations, starts )
        ( work / "captions.srt" ).write_text( srt, encoding="utf-8" )
        command = build_ffmpeg_command( video, "narration.mp3", "captions.srt", stitch.total_duration_seconds, "out.mp4", trim_seconds=trim, holds=holds )
        code, _, stderr = run_command( command, cwd=str( work ), split=True )
        if code != 0:
            raise ComposeError( f"ffmpeg exited {code}: {stderr.strip()[ -2000: ]}" )
        ( work / "out.mp4" ).replace( output )
    return output


def main( argv=None ):
    """
    Run compose from the command line.

    Requires:
        - argv is a list of arguments, or None to read sys.argv

    Ensures:
        - returns 0 and prints the output path, or returns 1 and prints the error
    """
    parser = argparse.ArgumentParser( prog="python -m lupin_mcp.demo_video.compose", description="Narrate and caption a recording." )
    parser.add_argument( "video", help="the .webm recording" )
    parser.add_argument( "narration", help="a text file holding the narration" )
    parser.add_argument( "output", help="the .mp4 to write, under io/write-ups/ or io/demo-videos/" )
    parser.add_argument( "--timeline", help="the recording's timeline.json, to cut the picture after its last action" )
    parser.add_argument( "--speaker", default=DEFAULT_SPEAKER, help="podcast voice name" )
    args = parser.parse_args( argv )
    try:
        written = compose( args.video, args.narration, args.output, speaker=args.speaker, timeline_path=args.timeline )
    except ComposeError as error:
        print( f"compose: {error}", file=sys.stderr )
        return 1
    print( written )
    return 0


if __name__ == "__main__":  # pragma: no cover -- script entry, main() is tested directly
    sys.exit( main() )
