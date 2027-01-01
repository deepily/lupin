"""
Chart notes: what is wrong with a scene's chart, kept in the run folder as notes.json.

The viewer's Send notes saves one note per scene. The skill's session waits for that file.
It uses a background command, `python -m cosa.agents.process_explainer.notes <run folder>`, which refreshes a small `waiting` file every time it
looks. The viewer reads the age of `waiting` to say whether Claude is working on the notes. A new preview run that
answers the notes writes its own id into notes.json, and the old viewer then links to it.
"""

import datetime
import os
import sys
import time
from pathlib import Path

from cosa.agents.demo_narration import video_folder as folders
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.utils.polling import poll_until

NOTES_NAME            = "notes.json"
ADDITIONS_NAME        = "additions.json"   # sentences asked into the document beside a preview; they hold nothing up
WAITING_NAME          = "waiting"
WAITING_FRESH_SECONDS = 60     # the waiting file counts as fresh for a minute after the waiting command last looked
WAIT_TIMEOUT          = 4 * 60 * 60
WAIT_INTERVAL         = 15


class NotesRefused( ValueError ):
    """Raised when notes cannot be saved; the message is a sentence for the person."""


def read_notes( directory ):
    """
    Read the notes a run holds.

    Ensures:
        - returns None when notes.json is absent, unreadable, or not a JSON object
        - otherwise returns { sent_at, notes: { scene name: text }, answered_by } with each key present: sent_at and
          answered_by None when missing, notes {} when missing or not an object, a note that is not text read as ""
        - a file with a list of sentences to add to the document gives it as add_to_document, and any other gives no such key
        - so a file of {} counts as notes sent, the same for the view and for narration_refusal
    """
    held = load_json_dict( Path( directory ) / NOTES_NAME, default=None )
    if held is None: return None
    texts = held.get( "notes" )
    found = { "sent_at": held.get( "sent_at" ), "answered_by": held.get( "answered_by" ),
              "notes": { str( name ): text if isinstance( text, str ) else "" for name, text in texts.items() } if isinstance( texts, dict ) else { } }
    additions = held.get( "add_to_document" )
    if isinstance( additions, list ) and additions: found[ "add_to_document" ] = additions
    return found


def read_chart_notes( directory ):
    """
    Read the notes that hold a run until Claude has answered them.

    Ensures:
        - returns what read_notes returns, but None for an unanswered file of only sentences to add
        - an answered one is returned, so its run still links the run that answered it
    """
    held = read_notes( directory )
    if held is not None and held.get( "add_to_document" ) and not held[ "answered_by" ] and not any( held[ "notes" ].values() ): return None
    return held


def save_additions( directory, additions ):
    """
    Add sentences to the run's list of those to put into the document.

    Requires:
        - directory is what find_run_folder returned; additions lists { scene, text }

    Ensures:
        - additions.json holds { sent_at, add_to_document }, with every earlier entry and each new one once
        - returns what it holds now

    Raises:
        - OSError when a file cannot be written
    """
    path = Path( directory ) / ADDITIONS_NAME
    with folders._folder_lock( directory ):
        listed = load_json_dict( path, default={ } ).get( "add_to_document" )
        kept   = list( listed ) if isinstance( listed, list ) else []
        for entry in additions:
            if entry not in kept: kept.append( dict( entry ) )
        saved = { "sent_at": datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" ), "add_to_document": kept }
        write_json_atomic( path, saved, indent=2, trailing_newline=True )
    return saved


def save_notes( directory, scene_names, texts, additions=() ):
    """
    Save the notes of one run, replacing any earlier unanswered ones.

    Requires:
        - directory is what find_run_folder returned; scene_names are the run's scene names in order
        - texts maps a scene name to the note the person wrote
        - additions lists { scene, text }: each sentence the person wants added to the document

    Ensures:
        - notes.json holds one text per scene, trimmed, with "" for a scene with no note, answered_by None and sent_at in UTC
        - with additions, notes.json holds them as add_to_document
        - returns what notes.json holds now

    Raises:
        - NotesRefused for a note about a scene the run does not have, for notes that are all empty with nothing to add, and for notes whose
          earlier version a new run has already answered
        - OSError when a file cannot be written
    """
    unknown = [ name for name in texts if name not in scene_names ]
    if unknown: raise NotesRefused( f"The run has no scene called {unknown[ 0 ]}, so the notes were not saved." )
    kept = { name: texts.get( name, "" ).strip() for name in scene_names }
    if not any( kept.values() ) and not additions: raise NotesRefused( "There is nothing to send: every note is empty." )
    with folders._folder_lock( directory ):
        earlier  = read_notes( directory )
        answered = earlier is not None and bool( earlier.get( "answered_by" ) )
        saved    = { "sent_at": datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" ), "notes": kept, "answered_by": None }
        if additions: saved[ "add_to_document" ] = list( additions )
        if not answered: write_json_atomic( Path( directory ) / NOTES_NAME, saved, indent=2, trailing_newline=True )
    if answered: raise NotesRefused( "A new preview run has already answered the notes on this run, so they cannot be changed." )
    return saved


def mark_answered( directory, run_id ):
    """
    Record, under the folder's lock, that the new run run_id answers this run's notes.

    Ensures:
        - an unanswered notes.json gains answered_by run_id and True is returned
        - no notes, or notes already answered, are left as they are and False is returned
    """
    path = Path( directory ) / NOTES_NAME
    with folders._folder_lock( directory ):
        held     = load_json_dict( path, default=None )
        marking  = held is not None and not held.get( "answered_by" )
        if marking:
            held[ "answered_by" ] = run_id
            write_json_atomic( path, held, indent=2, trailing_newline=True )
    return marking


def is_unanswered( notes ):
    """Say whether notes (what read_notes returned) were sent and no new run has answered them."""
    return notes is not None and not notes.get( "answered_by" )


def touch_waiting( directory ):
    """Refresh the waiting file: create it if needed and set its time to now."""
    path = Path( directory ) / WAITING_NAME
    path.touch()
    os.utime( path, None )


def claude_is_working( directory, now=None ):
    """
    Say whether the waiting command looked within WAITING_FRESH_SECONDS.

    Ensures:
        - False when there is no waiting file; reads the file's time and changes nothing
    """
    try:
        age = ( time.time() if now is None else now ) - ( Path( directory ) / WAITING_NAME ).stat().st_mtime
    except OSError:
        return False
    return age < WAITING_FRESH_SECONDS


def wait_for_notes( directory, timeout_s=WAIT_TIMEOUT, interval_s=WAIT_INTERVAL, sleep=time.sleep, clock=time.monotonic ):
    """
    Wait until the run holds unanswered notes, refreshing the waiting file at every look.

    Ensures:
        - returns the notes as read_notes gives them, or None when timeout_s passed without any
        - the waiting file is refreshed before every look, and removed when the wait ends
    """
    def probe():
        touch_waiting( directory )
        held = read_notes( directory )
        return held if is_unanswered( held ) else None
    try:
        return poll_until( probe, timeout_s, interval_s, sleep=sleep, clock=clock )
    finally:
        ( Path( directory ) / WAITING_NAME ).unlink( missing_ok=True )


def main( argv=None ):
    """
    The waiting command: print the notes of the run folder in argv[ 0 ] once there are any.

    Ensures:
        - prints the notes as `scene: text` lines and returns 0; prints a sentence and returns 1 when none arrived
        - returns 2 with a usage line when no folder was given
    """
    args = sys.argv[ 1: ] if argv is None else argv
    if len( args ) != 1:
        print( "usage: python -m cosa.agents.process_explainer.notes <run folder>" )
        return 2
    held = wait_for_notes( args[ 0 ] )
    if held is None:
        print( "No notes arrived before the wait ended." )
        return 1
    for name, text in held[ "notes" ].items():
        if text: print( f"{name}: {text}" )
    for entry in held.get( "add_to_document", [] ):
        print( f"add to the document, {entry[ 'scene' ]}: {entry[ 'text' ]}" )
    return 0


if __name__ == "__main__":
    sys.exit( main() )
