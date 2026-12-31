"""
The cards a demo video gains: a title card, a closing card and chapter captions.

A demo folder may hold a cards.json beside narration.txt.
It has `title` and `closing` (each a `heading` and `lines`) and `chapters` (each an `at` and a `caption`).
Every part is optional.
A chapter's `at` is matched like a narration `[at ...]` mark.
It names the first timeline action whose target contains it, searching after the previous chapter's action.
This module only reads and checks that file and does the sums.
compose.py draws the cards.
"""

import json
import math
from pathlib import Path

CARDS_NAME   = "cards.json"
CARD_COLOR   = "0x0f172a"
# force_style numbers Alignment the old SSA way: 10 is the middle of the picture and 6 is the top, both centred.
CARD_STYLE    = "Alignment=10,Bold=1,FontSize=28"
CHAPTER_STYLE = "Alignment=6,Bold=1,FontSize=18,BorderStyle=3,Outline=1,Shadow=0"
RESERVED     = ( "title", "closing" )


def read_card( entry, name ):
    """
    Check one title or closing card.

    Requires:
        - entry is whatever the file holds under name

    Ensures:
        - returns None for a missing card, else { "heading": str, "lines": [ str ] } with blank lines dropped

    Raises:
        - ValueError when the card is not an object, has no heading text, or its lines are not a list of text
    """
    if entry is None: return None
    if not isinstance( entry, dict ) or not isinstance( entry.get( "heading" ), str ) or not entry[ "heading" ].strip():
        raise ValueError( f"{name} must be an object with a heading" )
    lines = entry.get( "lines", [] )
    if not isinstance( lines, list ) or not all( isinstance( line, str ) for line in lines ):
        raise ValueError( f"{name} lines must be a list of text" )
    return { "heading": entry[ "heading" ].strip(), "lines": [ line.strip() for line in lines if line.strip() ] }


def read_chapters( entries ):
    """
    Check the chapter list.

    Requires:
        - entries is whatever the file holds under chapters

    Ensures:
        - returns [ { "at": str, "caption": str } ] in file order

    Raises:
        - ValueError when entries is not a list, or a chapter lacks text for `at` or `caption`
        - ValueError when `at` is a reserved narration mark, which would name no action
    """
    if entries is None: return []
    if not isinstance( entries, list ): raise ValueError( "chapters must be a list" )
    chapters = []
    for number, entry in enumerate( entries, start=1 ):
        if not isinstance( entry, dict ) or not all( isinstance( entry.get( key ), str ) and entry[ key ].strip() for key in ( "at", "caption" ) ):
            raise ValueError( f"chapter {number} needs text for `at` and for `caption`" )
        if entry[ "at" ].strip().casefold() in RESERVED:
            raise ValueError( f"chapter {number}: `at` cannot be {entry[ 'at' ].strip()!r}; it must name a recorded action" )
        chapters.append( { "at": entry[ "at" ].strip(), "caption": entry[ "caption" ].strip() } )
    return chapters


def read_cards( path ):
    """
    Read a demo folder's cards.json.

    Requires:
        - path is the file's path

    Ensures:
        - returns { "title": card or None, "closing": card or None, "chapters": [ ... ] }

    Raises:
        - ValueError when the file cannot be read, is not a JSON object, or any part fails its check; the
          message names the file
    """
    try:
        data = json.loads( Path( path ).read_text( encoding="utf-8" ) )
        if not isinstance( data, dict ): raise ValueError( "the top level must be an object" )
        return {
            "title"    : read_card( data.get( "title" ), "title" ),
            "closing"  : read_card( data.get( "closing" ), "closing" ),
            "chapters" : read_chapters( data.get( "chapters" ) ),
        }
    except ( OSError, ValueError ) as error:
        raise ValueError( f"Cards file unusable: {path}: {error}" ) from error


def card_length( setting_seconds, voice_seconds ):
    """
    Decide how long a card is shown.

    Requires:
        - setting_seconds is the INI duration, at least 0
        - voice_seconds is the length of the narration voiced over the card, at least 0

    Ensures:
        - returns 0 when the setting is 0, which omits the card and refuses any voice for it
        - otherwise the longer of the two, so the voice is never cut off
    """
    return 0.0 if setting_seconds <= 0 else max( setting_seconds, voice_seconds )


def finished_time( time, holds, frame_rate ):
    """
    Move a time in the recording to where it falls once frames have been held.

    Requires:
        - time is a time in the recording, at least 0
        - holds is the ( frame, count ) list of place_sentences, in order; each frame is numbered in the picture
          as the holds before it left it

    Ensures:
        - adds count / frame_rate for every hold whose frame comes before the frame at time, once the earlier holds have moved it
    """
    frame, added = round( time * frame_rate ), 0
    for held, count in holds:
        if held < frame + added: added += count
    return time + added / frame_rate


def group_sentences( anchors ):
    """
    Say which part of the video each sentence is voiced in.

    Requires:
        - anchors is split_anchored's anchor list: text or None, one per sentence

    Ensures:
        - returns one of "title", "main", "closing" per sentence
        - `[at title]` starts the title group, which runs until another mark; `[at closing]` starts the closing group, which runs to the end
        - a sentence with no mark stays in the group before it, and the first is "main" without a title mark
        - the marks are matched whatever the case

    Raises:
        - ValueError when `[at title]` is not on the first sentence, or any mark follows `[at closing]`
    """
    groups, current = [], "main"
    for number, anchor in enumerate( anchors ):
        word = None if anchor is None else anchor.casefold()
        if word == "title":
            if number != 0: raise ValueError( "[at title] must be the first paragraph of the narration" )
            current = "title"
        elif current == "closing" and anchor is not None:
            raise ValueError( f"[at {anchor}] comes after [at closing], which must be the last mark" )
        elif word == "closing":
            current = "closing"
        elif anchor is not None:
            current = "main"
        groups.append( current )
    return groups


def non_negative_seconds( value, name ):
    """
    Check a card duration.

    Requires:
        - value is a number

    Ensures:
        - returns it as a float

    Raises:
        - ValueError when it is not finite or is below 0
    """
    seconds = float( value )
    if not math.isfinite( seconds ) or seconds < 0:
        raise ValueError( f"{name} must be a finite number of seconds, at least 0, got {value!r}" )
    return seconds
