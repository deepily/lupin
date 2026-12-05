"""
The answer sheet: an append-only list of Rick's decisions, one json line per entry.

An entry stores the decision, not the question text. A later entry for the same slot replaces
the earlier one, and the earlier line is never rewritten. A decision has two slots. One holds its
Answer or its Ask me, the other its Never, so one decision can carry an Answer and a Never together.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import json
import os

from cosa.utils.jsonl_file import read_jsonl

SHEET_FILE       = "sheet.jsonl"
KINDS            = ( "answer", "never", "ask_me" )
ACTION_KINDS     = ( "answer", "never" )
SLOT_DISPOSITION = "disposition"
SLOT_NEVER       = "never"


class AnswerSheetError( ValueError ):
    """A sheet, freeze point or register record broke one of the package's rules."""


def canonical_json( value ):
    """
    Return one stable json text for a value, so equal values hash equally.

    Requires:
        - value is made of dicts, lists, strings, numbers, booleans and None

    Ensures:
        - keys are sorted and no optional whitespace is written
        - non-ASCII characters are kept as they are
    """
    return json.dumps( value, sort_keys=True, separators=( ",", ":" ), ensure_ascii=False )


def append_record( path, record ):
    """
    Append one record as a json line, creating the file and its folder when absent.

    Requires:
        - record is a dict accepted by canonical_json

    Ensures:
        - the file gains exactly one line, ending in a newline
        - lines already in the file are left as they were
    """
    folder = os.path.dirname( path )
    if folder: os.makedirs( folder, exist_ok=True )
    with open( path, "a", encoding="utf-8" ) as handle:
        handle.write( canonical_json( record ) + "\n" )


def _require_text( value, field ):
    """Raise AnswerSheetError unless value is a string holding more than whitespace."""
    if not isinstance( value, str ) or not value.strip():
        raise AnswerSheetError( f"{field} must be a non-empty string, got {value!r}" )


def _require_text_list( value, field, allow_empty ):
    """Raise AnswerSheetError unless value is a list of non-empty strings."""
    if not isinstance( value, list ) or ( not value and not allow_empty ):
        raise AnswerSheetError( f"{field} must be a list of strings{'' if allow_empty else ' with at least one item'}" )
    for item in value: _require_text( item, field )


def new_entry( decision_id, kind, decision, wordings, verdict_ref, action=None, facts=None, options=None, reason="" ):
    """
    Build and check one sheet entry, before it is numbered and stored.

    The verdict_ref names the morning review or card where Rick gave this verdict.
    Nothing reaches the sheet without one.

    Requires:
        - kind is answer, never or ask_me
        - action is a non-empty string for answer and never, and None for ask_me
        - options maps each offered label to what that option does

    Ensures:
        - returns a dict holding every field, with facts [] and options {} when not given

    Raises:
        - AnswerSheetError naming the first field that breaks a rule
    """
    _require_text( decision_id, "decision_id" )
    if kind not in KINDS: raise AnswerSheetError( f"kind must be one of {KINDS}, got {kind!r}" )
    _require_text( decision, "decision" )
    _require_text_list( wordings, "wordings", allow_empty=False )
    _require_text( verdict_ref, "verdict_ref" )
    if kind in ACTION_KINDS:
        _require_text( action, "action" )
    elif action is not None:
        raise AnswerSheetError( "an ask_me entry carries no action" )
    facts   = [] if facts is None else facts
    options = {} if options is None else options
    _require_text_list( facts, "facts", allow_empty=True )
    if not isinstance( options, dict ): raise AnswerSheetError( "options must map each label to what it does" )
    for label, does in options.items():
        _require_text( label, "option label" )
        _require_text( does, f"option {label!r}" )
    if not isinstance( reason, str ): raise AnswerSheetError( "reason must be a string" )
    return { "decision_id" : decision_id, "kind" : kind, "decision" : decision, "wordings" : wordings,
             "verdict_ref" : verdict_ref, "action" : action, "facts" : facts, "options" : options, "reason" : reason }


def slot_of( entry ):
    """Return the ( decision_id, slot ) pair an entry occupies; a later entry there replaces it."""
    slot = SLOT_NEVER if entry[ "kind" ] == "never" else SLOT_DISPOSITION
    return ( entry[ "decision_id" ], slot )


def load_entries( folder ):
    """
    Return the sheet's stored entries in order, checking they are numbered 1, 2, 3 and so on.

    Ensures:
        - returns [] when the folder has no sheet file yet

    Raises:
        - AnswerSheetError when an entry's seq is not its position, which means the file was edited
        - json.JSONDecodeError for a line that is not json
    """
    entries = read_jsonl( os.path.join( folder, SHEET_FILE ), missing_ok=True )
    for position, entry in enumerate( entries, start=1 ):
        if entry.get( "seq" ) != position:
            raise AnswerSheetError( f"sheet line {position} carries seq {entry.get( 'seq' )!r}; the sheet was edited" )
    return entries


def effective( entries ):
    """
    Return the entries still in force: the latest entry in each slot, in sheet order.

    Requires:
        - entries are stored entries in sheet order
    """
    latest = {}
    for entry in entries: latest[ slot_of( entry ) ] = entry
    return sorted( latest.values(), key=lambda entry: entry[ "seq" ] )


def append_entry( folder, entry, now ):
    """
    Number an entry, link it to the entry it replaces, and append it to the sheet.

    Requires:
        - entry was built by new_entry
        - now is the recording time as an ISO-8601 string

    Ensures:
        - the stored entry gains seq, entry_id ("E" plus seq), recorded_at and replaces
        - replaces is the entry_id that held the same slot, or None

    Raises:
        - AnswerSheetError when the stored sheet fails load_entries' check
    """
    entries  = load_entries( folder )
    holders  = { slot_of( held ) : held[ "entry_id" ] for held in entries }
    seq      = len( entries ) + 1
    stored   = dict( entry )
    stored.update( { "seq" : seq, "entry_id" : f"E{seq}", "recorded_at" : now, "replaces" : holders.get( slot_of( entry ) ) } )
    append_record( os.path.join( folder, SHEET_FILE ), stored )
    return stored
