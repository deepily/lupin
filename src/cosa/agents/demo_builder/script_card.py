"""The script card: every spoken line in a box to edit, and the recording after a yes."""

import json
import os
import shutil
import tempfile
from pathlib import Path

from cosa.agents.demo_builder import explore
from cosa.agents.demo_builder.card import length_label
from cosa.agents.demo_narration import video_folder as folders
from cosa.utils.atomic_json import write_json_atomic
from cosa.utils.notification_utils import extract_qualifier_comment

RECORD = "Record"
SILENT = "-"      # a box must hold something before the card can be sent, so a lone dash means no words


def build_script_card( directory, summary, lines, problem="" ):
    """
    Build the one card shown before recording.

    Requires:
        - directory is the demo's folder, and summary exploration.json's content
        - lines are talk track lines, each { at, scene, say }, with the last card's edits in them

    Ensures:
        - returns ( questions, abstract ) for edit_texts
        - one question per line holds its words, or a dash when it is silent; the last asks whether to record
        - a question's header is the line's mark, which is unique in a talk track
        - the abstract says what went wrong with the last answer, then shows the scenes with links to their
          stills, what was left out and each refused step
    """
    questions = [ { "header": line[ "at" ], "question": f"{line[ 'scene' ]}: the words at \"{line[ 'at' ]}\"", "default_value": line[ "say" ] or SILENT } for line in lines ]
    questions.append( { "header": RECORD, "question": "Record this demo? Yes records it; no stops here and keeps the script.", "default_value": "yes" } )
    notes = [ f"**{problem}**" ] if problem else [ ]
    notes.append( f"About {length_label( round( summary[ 'estimated_seconds' ] ) )} long, for a target of {length_label( summary[ 'target_seconds' ] )}. "
                  f"Edit any line; a lone dash makes it silent. Recording buys no speech." )
    for scene in summary[ "scenes" ]:
        stills = ", ".join( folders.view_link( directory, still, f"picture {n}" ) for n, still in enumerate( scene[ "stills" ], start=1 ) )
        notes.append( f"- Scene {scene[ 'number' ]}, {scene[ 'name' ]}: about {length_label( round( scene[ 'seconds' ] ) )}. {stills}" )
    return questions, "\n\n".join( notes + left_out_notes( summary ) )


def left_out_notes( summary ):
    """Name each scene that was left out and each step that was refused, one line each."""
    return [ f"- Left out: {entry[ 'name' ]}. Why: {entry[ 'reason' ]}." for entry in summary[ "dropped" ] ] \
         + [ f"- Refused step in {entry[ 'scene' ]}: {entry[ 'step' ]}. Why: {entry[ 'reason' ]}." for entry in summary[ "refused" ] ]


def read_script_answers( answers, lines, limit ):
    """
    Read the script card's answers.

    Requires:
        - answers maps each question's header to its text; lines are the ones the card was built from
        - limit is the most characters the narration may hold

    Ensures:
        - returns ( record, lines, problem ): lines with his words in them, cleaned as the model's are
        - record is True only for a yes with no comment, and False for a no
        - a comment beside a yes sends the card again, because the job cannot act on it; problem says so
        - a comment beside a no is returned as problem, so the job can repeat it
        - record is None, and problem says why in plain words, when the answer is neither or the talk track is too long

    Raises:
        - RuntimeError when the answers do not hold every question, as when the card could not be read
    """
    missing = [ header for header in [ *( line[ "at" ] for line in lines ), RECORD ] if header not in answers ]
    if missing: raise RuntimeError( f"the script card's answers could not be read; missing: {', '.join( missing )}" )
    edited = [ { **line, "say": explore.spoken_line( answers[ line[ "at" ] ] ) } for line in lines ]
    stance, comment = extract_qualifier_comment( str( answers[ RECORD ] ).strip().rstrip( ".!" ) )
    if stance == "no": return False, edited, f"You wrote: {comment}" if comment else ""
    if stance == "yes" and comment: return None, edited, f"You wrote \"{comment}\". This card can only change words. Say yes alone to record it as it is, or no to stop."
    if stance != "yes": return None, edited, f"The last box needs yes or no; it said \"{answers[ RECORD ]}\"."
    length = len( explore.narration_text( edited ) )
    if length > limit: return None, edited, f"The words come to {length} characters and the limit is {limit}. Please shorten them."
    return True, edited, ""


def save_lines( directory, lines ):
    """Write the talk track he approved to narration.txt, leaving silent lines out."""
    ( Path( directory ) / folders.NARRATION ).write_text( explore.narration_text( lines ), encoding="utf-8" )


async def record_demo( directory, user_id, timeout, cancelled, replay=None ):
    """
    Replay the approved script and put the silent video in the demo's folder.

    Requires:
        - directory holds script.json and no recording, and cancelled says whether to stop
        - replay is a stand-in for make_replay's function, or None

    Ensures:
        - writes title.txt and timeline.json under the demo's own title and id, then video.webm in one move
        - so the gallery never lists a half-written or nameless video
        - returns True, or False when cancelled during the replay, in which case nothing is written
        - the replay's own files are removed, also when it fails

    Raises:
        - ExploreError when the replay did not run to its end; the folder then has no video
    """
    directory = Path( directory )
    script    = json.loads( ( directory / explore.SCRIPT_NAME ).read_text( encoding="utf-8" ) )
    with tempfile.TemporaryDirectory( prefix="demo-record-" ) as scratch:
        result  = await ( replay or explore.make_replay( user_id, scratch, timeout ) )( script )
        trouble = explore.trouble_in( result )
        if trouble is not None:
            raise explore.ExploreError( f"the recording stopped at {trouble[ 0 ] or 'the start'}: {trouble[ 1 ]}" )
        stopped = cancelled()
        if not stopped:
            folders.write_title( directory, script[ "title" ] )
            write_json_atomic( directory / folders.TIMELINE, { **result[ "timeline" ], "demo_id": directory.name }, indent=2 )
            partial = directory / f".{folders.VIDEO_NAME}.partial"
            shutil.copyfile( result[ "folder" ] / folders.VIDEO_NAME, partial )
            os.replace( partial, directory / folders.VIDEO_NAME )
    return not stopped
