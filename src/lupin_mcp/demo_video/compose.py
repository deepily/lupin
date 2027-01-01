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

In a narration with at least one such mark, a click, tap or key press waits for the sentence being spoken, marked or not.
The frame just before it is held until the sentence ends. One within a frame of a sentence's start, time 0 included,
is not held and happens as the sentence begins.
A narration with no such mark is not paused this way, and a `[at title]` or `[at closing]` mark does not count.
A page load is never held: it shows what the sentence describes, so holding it leaves the old page under those words.

A cards file (see cards.py) adds a title card before the recording, a closing card after it and a chapter
caption at each chapter's action. Their lengths are passed in, and a length of 0 leaves a card out.
A paragraph starting `[at title]` is voiced over the title card. One starting `[at closing]` is voiced over the closing card.
A card lasts as long as its length or its voice, whichever is longer.

Usage:
    python -m lupin_mcp.demo_video.compose video.webm narration.txt io/write-ups/demo.mp4 [--timeline timeline.json]
        [--cards cards.json --title-seconds 4 --closing-seconds 4]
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
from lupin_mcp.demo_video import cards as card_kit
from lupin_mcp.demo_video.timeline import CLICK_METHODS

OUTPUT_DIRS     = ( "io/write-ups", "io/demo-videos" )
DEFAULT_SPEAKER = "Maria"
FRAME_RATE      = 25
BREAK_TAG_RE    = re.compile( r"<break\b[^>]*>" )
LOOK_ALIKES     = str.maketrans( { "{": "(", "}": ")", "<": "\u2039", ">": "\u203a", "\\": "\u2216" } )
PARAGRAPH_RE    = re.compile( r"\n\s*\n" )
ANCHOR_RE       = re.compile( r"\s*\[at ([^\]\n]*)\](?=\s|$)" )   # the one spelling a mark may take, at the start of its paragraph
MARK_LIKE_RE    = re.compile( r"\[at", re.IGNORECASE )              # anything left that looks like a mark, which would be voiced
SAMPLE_RATE     = 24000
# The actions held until a sentence ends. Page loads (goto, reload, go_back) are left out: a load shows
# what the sentence describes, and holding it keeps the old page on screen under those words.
CHANGE_METHODS  = CLICK_METHODS + ( "press", )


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
        - actions is the timeline's action list, each with a target, a start time t and, from a demo replay, its step's name

    Ensures:
        - returns one time or None per anchor
        - an anchor matches the first action after the previous anchor's one whose step has that name, ignoring case
        - when no step has it, the first such action whose target contains it

    Raises:
        - ComposeError when no later action matches
        - ComposeError when the matched action starts before the previous anchor's action
    """
    times, after, previous = [], 0, 0.0
    for anchor in anchors:
        if anchor is None:
            times.append( None )
            continue
        wanted = anchor.casefold()
        later  = range( after, len( actions ) )
        index  = next( ( n for n in later if wanted == actions[ n ].get( "step", "" ).casefold() ), None )
        if index is None: index = next( ( n for n in later if wanted in actions[ n ][ "target" ].casefold() ), None )
        if index is None:
            raise ComposeError( f"[at {anchor}] matches no action after the previous [at ...]; anchors must follow the recording's order" )
        if actions[ index ][ "t" ] < previous:
            raise ComposeError( f"[at {anchor}] matches an action that starts before the previous [at ...]; anchors must follow the recording's order" )
        previous = actions[ index ][ "t" ]
        times.append( previous )
        after = index + 1
    return times


def place_sentences( durations, times, changes=(), silences=None ):
    """
    Decide when each sentence starts, and where the picture must be held for that.

    Requires:
        - durations and times have the same length; times holds the source times of find_anchor_times
        - times that are not None never go backwards
        - changes holds the source times of the clicks, taps and key presses, ascending
        - silences is None, or the seconds of silence after each sentence, used with no times and no changes

    Ensures:
        - returns ( starts, holds ): each sentence's start in the finished video, and ( frame, count )
          pairs saying which frame of the finished picture is repeated count more times
        - a sentence with no time starts when the one before it ends, and that one's silence has passed
        - a sentence with a time starts when its action happens in the finished video
        - when the voice before it runs past the action, the frame just before the action is held
          until the voice is done, so the action moves later
        - no held frame is earlier than the previous timed sentence's action, so that sentence stays on its action
        - a sentence still voiced at the first change more than a frame after its start holds the frame before that
          change until it ends; a change at or after the next timed sentence's action is left to that sentence
    """
    starts, holds, held, cursor, floor = [], [], 0.0, 0.0, 0
    for number, ( duration, time ) in enumerate( zip( durations, times, strict=True ) ):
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
        cursor = start + duration + ( 0.0 if silences is None else silences[ number ] )
        limit  = next( ( later for later in times[ number + 1: ] if later is not None ), math.inf )
        change = next( ( at for at in changes if at < limit and at + held > start + 1 / FRAME_RATE ), None )
        if change is not None and cursor > change + held:
            count = math.ceil( ( cursor - change - held ) * FRAME_RATE )
            holds.append( ( max( round( ( change + held ) * FRAME_RATE ) - 1, floor ), count ) )
            held += count / FRAME_RATE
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
        cues.append( ( start, start + duration, [ sentence ] ) )
        start += duration
    return build_cue_srt( cues )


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
        - returns the list of actions, each with a text target, a finite start time of at least 0, its step's name, or "",
          and its action name, such as "Locator.click", or ""

    Raises:
        - ComposeError when there is no timeline, or its actions cannot be read
    """
    if timeline_path is None:
        raise ComposeError( "The narration has [at ...] marks or the cards file has chapters, but the recording has no timeline.json" )
    try:
        data    = json.loads( Path( timeline_path ).read_text( encoding="utf-8" ) )
        actions = [ { "target": str( entry[ "target" ] ), "t": float( entry[ "t" ] ), "step": str( entry.get( "step", "" ) ),
                     "action": str( entry.get( "action", "" ) ) } for entry in data[ "actions" ] ]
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


def read_video_size( video_path ):
    """
    Measure how big a video's picture is, with ffprobe.

    Requires:
        - video_path is the path of a video file
        - ffprobe is installed

    Ensures:
        - returns ( width, height ) in pixels, each rounded down to an even number and at least 2

    Raises:
        - ComposeError if ffprobe fails or reports no usable size
    """
    command = [ "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str( video_path ) ]
    code, stdout, stderr = run_command( command, split=True )
    try:
        width, height = [ int( number ) for number in stdout.strip().split( "x" ) ] if code == 0 else ( 0, 0 )
    except ValueError:
        width, height = 0, 0
    if width < 2 or height < 2:
        raise ComposeError( f"Video size unreadable: {video_path}: {( stderr or stdout ).strip()[ -500: ]}" )
    return width // 2 * 2, height // 2 * 2


def build_cue_srt( cues ):
    """
    Build an SRT file from cues of one or more lines each.

    Requires:
        - cues is a list of ( start, end, lines ) with times in seconds and lines a list of text

    Ensures:
        - each line is cleaned as caption_text cleans a caption, and the lines stay on separate rows
        - a cue with no visible text is left out
    """
    blocks = []
    for start, end, lines in cues:
        shown = [ line for line in ( caption_text( text ) for text in lines ) if line ]
        if shown:
            blocks.append( f"{len( blocks ) + 1}\n{format_timestamp( start )} --> {format_timestamp( end )}\n" + "\n".join( shown ) + "\n" )
    return "\n".join( blocks )


def build_ffmpeg_command( video_path, audio_name, captions_name, duration, output_name, trim_seconds=None, holds=(),
                          chapters_name=None, cards=None ):
    """
    Build the ffmpeg command that joins video, audio and captions.

    Requires:
        - video_path is an absolute path to the recording
        - audio_name, captions_name and output_name are plain names in ffmpeg's working folder
        - duration is the narration length in seconds, above 0
        - trim_seconds is None or above 0
        - holds is the ( frame, count ) list of place_sentences, in ascending order
        - chapters_name is None or the name of the chapter caption file
        - cards is None, or a dict with size ( width, height ), title_seconds, closing_seconds, main_seconds
          (the picture's length between the cards) and cards_name, the card text file

    Ensures:
        - with trim_seconds the picture is cut there first, and the result lasts as long as the longer
          of the narration and that cut plus the held time, so no action is lost
        - each held frame is repeated after the cut and before the captions are drawn
        - the video is padded with its last frame, then both streams are cut at the result's length
        - the result is H.264 with even dimensions and AAC audio, playable in a browser
        - with no chapters_name and no cards the command is the one a plain narration has always had
        - chapter captions are drawn at the top, card text in the middle, and captions where they were
        - with cards, a still card of title_seconds comes before the picture and one of closing_seconds after it
          (a length of 0 leaves that card out), and the result lasts the three lengths together
    """
    held    = sum( count for _, count in holds ) / FRAME_RATE
    seconds = f"{max( duration, trim_seconds + held if trim_seconds else 0 ):.3f}"
    loops   = [ f"loop=loop={count}:size=1:start={frame}" for frame, count in holds ]
    # loop leaves the repeated frames' times unset, so every frame is numbered again.
    if loops: loops.append( f"setpts=N/{FRAME_RATE}/TB" )
    cut     = [] if trim_seconds is None else [ f"trim=duration={trim_seconds:.3f}" ]
    drawn   = [ f"subtitles={captions_name}" ]
    if chapters_name is not None: drawn.append( f"subtitles={chapters_name}:force_style='{card_kit.CHAPTER_STYLE}'" )
    if cards is None:
        filters = ",".join( cut + [ f"fps={FRAME_RATE}" ] + loops + [
            f"tpad=stop_mode=clone:stop_duration={seconds}",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        ] + drawn )
        picture, total = [ "-vf", filters ], seconds
    else:
        main    = f"{cards[ 'main_seconds' ]:.3f}"
        width, height = cards[ "size" ]
        parts   = [ "[0:v]" + ",".join( cut + [ f"fps={FRAME_RATE}" ] + loops + [
            f"tpad=stop_mode=clone:stop_duration={main}",
            f"trim=duration={main}",
            "setpts=PTS-STARTPTS",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "setsar=1",
            "format=yuv420p",
        ] ) + "[m]" ]
        labels  = []
        for label, length in ( ( "t", cards[ "title_seconds" ] ), ( "m", None ), ( "c", cards[ "closing_seconds" ] ) ):
            if length is None:
                labels.append( "[m]" )
            elif length > 0:
                parts.append( f"color=c={card_kit.CARD_COLOR}:s={width}x{height}:r={FRAME_RATE}:d={length:.3f},format=yuv420p,setsar=1[{label}]" )
                labels.append( f"[{label}]" )
        drawn.append( f"subtitles={cards[ 'cards_name' ]}:force_style='{card_kit.CARD_STYLE}'" )
        parts.append( "".join( labels ) + f"concat=n={len( labels )}:v=1:a=0[cat]" )
        parts.append( "[cat]" + ",".join( drawn ) + "[v]" )
        total   = f"{cards[ 'title_seconds' ] + cards[ 'closing_seconds' ] + cards[ 'main_seconds' ]:.3f}"
        picture = [ "-filter_complex", ";".join( parts ) ]
    return [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str( video_path ),
        "-i", audio_name,
        "-map", "0:v:0" if cards is None else "[v]", "-map", "1:a:0",
        *picture,
        "-af", "apad",
        "-t", total,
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
        - speaker is one name, or a list with one name per sentence
        - tts_client has the generate_segment_audio coroutine of PodcastTTSClient

    Ensures:
        - returns one successful result per sentence

    Raises:
        - ComposeError if any sentence fails, so no narration is left with a gap
    """
    results  = []
    speakers = [ speaker ] * len( sentences ) if isinstance( speaker, str ) else speaker
    for index, ( sentence, name ) in enumerate( zip( sentences, speakers, strict=True ) ):
        segment = ScriptSegment( speaker=name, role="expert", text=sentence )
        result  = await tts_client.generate_segment_audio( segment, index )
        if not result.success or not result.pcm_audio:
            raise ComposeError( f"Speech failed for sentence {index + 1}: {result.error_message}" )
        results.append( result )
    return results


def chain_starts( durations, base ):
    """
    Give the start of each of several sentences voiced one after the other.

    Requires:
        - durations are lengths in seconds and base the start of the first

    Ensures:
        - returns one start per duration, each where the one before ends
    """
    return [ base + sum( durations[ :number ] ) for number in range( len( durations ) ) ]


def compose( video_path, narration_path, output_path, speaker=DEFAULT_SPEAKER, tts_client=None, project_root=None,
             timeline_path=None, cards_path=None, title_seconds=0.0, closing_seconds=0.0, silences=None ):
    """
    Voice a narration file, caption it onto a recording and write the mp4.

    Requires:
        - video_path is a video ffmpeg can read
        - narration_path is a UTF-8 text file
        - output_path is an .mp4 under io/write-ups or io/demo-videos
        - timeline_path is None or the recording's timeline.json
        - cards_path is None or a cards.json (see cards.py)
        - title_seconds and closing_seconds are the card lengths, finite and at least 0
        - speaker is one name, or a list with one name per sentence of the narration
        - silences is None, or the seconds of silence after each sentence, for a narration with no `[at ...]` mark
        - ffmpeg and ffprobe are installed

    Ensures:
        - returns the Path of the written file
        - an existing file at output_path is replaced only when the whole run succeeds
        - tts_client defaults to PodcastTTSClient, which calls a paid service
        - with a timeline the cut is at most the video's length, so the result never outlasts both the voice and the held video
        - an `[at ...]` paragraph is voiced and captioned from its action on, as the module docstring says
        - with such a mark, a click, tap or key press waits for the sentence being spoken; one after the cut does not count
        - the marks are never voiced or shown
        - no speech is requested until the paths, the text, the timeline, the cards and the video length have been checked
        - a title card exists only when the cards file has a title and title_seconds is above 0, a closing card likewise;
          each lasts its length or its voice, whichever is longer, and the picture and its voice move later by the title card
        - every chapter's caption is shown from its action until the next chapter's, or the end of the picture
        - with no cards file and both lengths 0 the result is what the same call made before cards existed
        - when the speakers are not all one, each caption starts with its speaker's name, which is never voiced
        - no silence is added that the captions and the picture do not count: the stitcher's own gap is 0
        - the silence after the last sentence holds the picture and lengthens the video, with no caption

    Raises:
        - ComposeError on a bad path, timeline or cards file, empty narration, an `[at ...]` mark that finds no action
          or falls past the cut, an `[at title]` or `[at closing]` with no card to voice it, or a failed speech,
          stitch or ffmpeg step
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
    try:
        title_seconds   = card_kit.non_negative_seconds( title_seconds, "The title card length" )
        closing_seconds = card_kit.non_negative_seconds( closing_seconds, "The closing card length" )
        groups          = card_kit.group_sentences( anchors )
        cards           = { "title": None, "closing": None, "chapters": [] } if cards_path is None else card_kit.read_cards( cards_path )
    except ValueError as error:
        raise ComposeError( str( error ) ) from error
    shown = { "title": cards[ "title" ] is not None and title_seconds > 0, "closing": cards[ "closing" ] is not None and closing_seconds > 0 }
    for name, on in shown.items():
        if name in groups and not on:
            raise ComposeError( f"The narration has [at {name}], but there is no {name} card to voice it: "
                                f"the cards file needs a {name} and the {name} card length must be above 0" )
    chapters = cards[ "chapters" ]
    marks    = [ anchor for anchor, group in zip( anchors, groups, strict=True ) if group == "main" ]
    trim = None if timeline_path is None else read_trim_seconds( timeline_path )
    if trim is not None: trim = min( trim, read_video_seconds( video ) )
    size = read_video_size( video ) if any( shown.values() ) else None
    times, chapter_times, changes = marks, [], []
    if any( mark is not None for mark in marks ) or chapters:
        actions       = read_actions( timeline_path )
        times         = find_anchor_times( marks, actions )
        chapter_times = find_anchor_times( [ chapter[ "at" ] for chapter in chapters ], actions )
        end           = read_video_seconds( video ) if trim is None else trim
        if any( time is not None and time >= end for time in times + chapter_times ):
            raise ComposeError( f"An [at ...] action happens after the picture ends at {end:.3f} s" )
        if any( mark is not None for mark in marks ):
            changes = [ action[ "t" ] for action in actions if action[ "action" ].split( "." )[ -1 ] in CHANGE_METHODS and action[ "t" ] < end ]

    client  = tts_client if tts_client is not None else PodcastTTSClient()
    results = asyncio.run( voice_sentences( sentences, speaker, client ) )

    durations = [ result.duration_seconds for result in results ]
    voiced    = { name: [ length for length, group in zip( durations, groups, strict=True ) if group == name ] for name in ( "title", "main", "closing" ) }
    opening   = card_kit.card_length( title_seconds, sum( voiced[ "title" ] ) ) if shown[ "title" ] else 0.0
    ending    = card_kit.card_length( closing_seconds, sum( voiced[ "closing" ] ) ) if shown[ "closing" ] else 0.0
    inner, holds = place_sentences( voiced[ "main" ], times, changes, silences )
    held      = sum( count for _, count in holds ) / FRAME_RATE
    rest      = silences[ -1 ] if silences else 0.0
    picture   = max( inner[ -1 ] + voiced[ "main" ][ -1 ] + rest if inner else 0.0, trim + held if trim else 0.0 )
    if picture <= 0: picture = read_video_seconds( video )
    starts    = chain_starts( voiced[ "title" ], 0.0 ) + [ opening + start for start in inner ] + chain_starts( voiced[ "closing" ], opening + picture )

    chapter_starts = [ opening + card_kit.finished_time( time, holds, FRAME_RATE ) for time in chapter_times ]
    chapter_cues   = [ ( start, stop, [ chapter[ "caption" ] ] ) for chapter, start, stop in
                       zip( chapters, chapter_starts, ( chapter_starts[ 1: ] + [ opening + picture ] )[ :len( chapters ) ], strict=True ) if stop > start ]
    card_cues      = [ ( begin, begin + length, [ card[ "heading" ], *card[ "lines" ] ] ) for card, begin, length in (
                         ( cards[ "title" ], 0.0, opening ), ( cards[ "closing" ], opening + picture, ending ) ) if length > 0 ]

    output.parent.mkdir( parents=True, exist_ok=True )
    with tempfile.TemporaryDirectory( dir=output.parent, prefix=".compose-" ) as work:
        work   = Path( work )
        stitch = PodcastAudioStitcher( silence_between_speakers_ms=0 ).stitch_segments( pad_speech( results, starts ), str( work / "narration.mp3" ) )
        if not stitch.success:
            raise ComposeError( f"Audio stitching failed: {stitch.error_message}" )
        named = not isinstance( speaker, str ) and len( set( speaker ) ) > 1
        shows = [ f"{name}: {sentence}" for name, sentence in zip( speaker, sentences ) ] if named else sentences
        srt   = build_srt( shows, durations, starts )
        ( work / "captions.srt" ).write_text( srt, encoding="utf-8" )
        extras = { }
        if chapter_cues:
            ( work / "chapters.srt" ).write_text( build_cue_srt( chapter_cues ), encoding="utf-8" )
            extras[ "chapters_name" ] = "chapters.srt"
        if card_cues:
            ( work / "cards.srt" ).write_text( build_cue_srt( card_cues ), encoding="utf-8" )
            extras[ "cards" ] = { "size": size, "title_seconds": opening, "closing_seconds": ending, "main_seconds": picture, "cards_name": "cards.srt" }
        command = build_ffmpeg_command( video, "narration.mp3", "captions.srt", stitch.total_duration_seconds + rest, "out.mp4", trim_seconds=trim, holds=holds, **extras )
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
    parser.add_argument( "--cards", help="the cards.json holding the title card, closing card and chapters" )
    parser.add_argument( "--title-seconds", type=float, default=0.0, help="how long the title card is shown; 0 leaves it out" )
    parser.add_argument( "--closing-seconds", type=float, default=0.0, help="how long the closing card is shown; 0 leaves it out" )
    args = parser.parse_args( argv )
    try:
        written = compose( args.video, args.narration, args.output, speaker=args.speaker, timeline_path=args.timeline,
                           cards_path=args.cards, title_seconds=args.title_seconds, closing_seconds=args.closing_seconds )
    except ComposeError as error:
        print( f"compose: {error}", file=sys.stderr )
        return 1
    print( written )
    return 0


if __name__ == "__main__":  # pragma: no cover -- script entry, main() is tested directly
    sys.exit( main() )
