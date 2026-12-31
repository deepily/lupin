"""
Freeze points: named, read-only cuts of the answer sheet that a measured run points at.

A freeze point records how many sheet entries it covers, the judge's identity, and one sha256
over both. Cutting one appends a line; no line is ever rewritten. A run reads a freeze point in
cumulative mode (every entry in force) or only mode (the Answers added since the previous cut).

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import hashlib
import os

from cosa.agents.answer_sheet.sheet import AnswerSheetError, effective, load_entries
from cosa.utils.canonical_json import canonical_json
from cosa.utils.jsonl_file import append_jsonl, read_jsonl

FREEZE_FILE  = "freezes.jsonl"
MODES        = ( "cumulative", "only" )
DEFAULT_MODE = "cumulative"


def freeze_hash( entries, judge_identity ):
    """
    Return the sha256 hex digest over a list of stored entries and a judge identity.

    Ensures:
        - equal entries and an equal identity give the same digest, whatever the key order
    """
    payload = canonical_json( { "entries" : entries, "judge" : judge_identity } )
    return hashlib.sha256( payload.encode( "utf-8" ) ).hexdigest()


def load_freezes( folder ):
    """
    Return the freeze points in cut order, checking each is named for its position.

    Ensures:
        - returns [] when the folder has no freeze file yet

    Raises:
        - AnswerSheetError when a name is out of order, which means the file was edited
    """
    freezes = read_jsonl( os.path.join( folder, FREEZE_FILE ), missing_ok=True )
    for position, record in enumerate( freezes, start=1 ):
        if record.get( "name" ) != f"F{position}":
            raise AnswerSheetError( f"freeze line {position} is named {record.get( 'name' )!r}; the freeze file was edited" )
    return freezes


def cut( folder, judge_identity, now ):
    """
    Cut the next freeze point over every entry now on the sheet and the given judge.

    Requires:
        - judge_identity is a non-empty dict naming the judge's model and prompt
        - now is the cut time as an ISO-8601 string

    Ensures:
        - appends and returns { name, upto_seq, judge, hash, cut_at }

    Raises:
        - AnswerSheetError when the judge identity is empty or not a dict
        - AnswerSheetError when neither the sheet nor the judge changed since the last cut
    """
    if not isinstance( judge_identity, dict ) or not judge_identity:
        raise AnswerSheetError( "a freeze point needs the judge's identity: a non-empty dict" )
    entries = load_entries( folder )
    freezes = load_freezes( folder )
    if freezes and freezes[ -1 ][ "upto_seq" ] == len( entries ) and freezes[ -1 ][ "judge" ] == judge_identity:
        raise AnswerSheetError( f"nothing changed since {freezes[ -1 ][ 'name' ]}: same entries, same judge" )
    record = { "name"     : f"F{len( freezes ) + 1}",
               "upto_seq" : len( entries ),
               "judge"    : judge_identity,
               "hash"     : freeze_hash( entries, judge_identity ),
               "cut_at"   : now }
    append_jsonl( os.path.join( folder, FREEZE_FILE ), record )
    return record


def verify( folder, name ):
    """
    Return a freeze point after recomputing its hash from the sheet as stored now.

    Raises:
        - AnswerSheetError when no freeze point has that name
        - AnswerSheetError when the sheet is shorter than the freeze point or its hash differs
    """
    freezes = load_freezes( folder )
    matches = [ record for record in freezes if record[ "name" ] == name ]
    if not matches: raise AnswerSheetError( f"no freeze point named {name!r}" )
    record  = matches[ 0 ]
    entries = load_entries( folder )
    if len( entries ) < record[ "upto_seq" ]:
        raise AnswerSheetError( f"{name} covers {record[ 'upto_seq' ]} entries but the sheet holds {len( entries )}" )
    if freeze_hash( entries[ : record[ "upto_seq" ] ], record[ "judge" ] ) != record[ "hash" ]:
        raise AnswerSheetError( f"{name}'s hash no longer matches the sheet; an entry it covers was changed" )
    return record


def view( folder, name, mode=DEFAULT_MODE ):
    """
    Return the entries a run pointed at this freeze point sees, in sheet order.

    Cumulative mode gives every entry in force at the cut. Only mode gives the Answers added
    since the previous cut, plus every Never and Ask me in force at the cut.

    Raises:
        - AnswerSheetError for an unknown mode, or anything verify raises
    """
    if mode not in MODES: raise AnswerSheetError( f"mode must be one of {MODES}, got {mode!r}" )
    record  = verify( folder, name )
    freezes = load_freezes( folder )
    in_force = effective( load_entries( folder )[ : record[ "upto_seq" ] ] )
    if mode == "cumulative": return in_force
    index    = [ held[ "name" ] for held in freezes ].index( name )
    previous = freezes[ index - 1 ][ "upto_seq" ] if index > 0 else 0
    return [ entry for entry in in_force if entry[ "kind" ] != "answer" or entry[ "seq" ] > previous ]
