"""
Judge qualification: score the judge on labelled cases and say whether a run may use it.

A run auto-answers only after the judge passes its bar of near misses with no false match.
The bar is 60 before a learning run and 300 before a measured one. A case is one question, a sheet view,
and the verdict a person says is right.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import os

from cosa.agents.answer_sheet.judge import JudgeError, judge_identity, judge_question
from cosa.utils.jsonl_file import append_jsonl, read_jsonl

QUALIFICATION_FILE = "qualification.jsonl"
LEARNING_BAR       = 60
MEASURED_BAR       = 300


def score_case( expected, verdict ):
    """
    Sort one verdict against the labelled one.

    Requires:
        - expected holds answer_entry, ask_me_entry, options and never
        - verdict is a judge verdict, or None when the judge could not give one

    Ensures:
        - returns "right", "false_match", "false_refusal" or "wrong_option"
        - a false match is any verdict that would let through an answer the label forbids:
          an answer matched where none or another is right, or a never or ask-me missed
        - no verdict is a false refusal when the label expects an answer, else right
    """
    if verdict is None:
        return "false_refusal" if expected[ "answer_entry" ] is not None else "right"
    missed_never = set( expected[ "never" ] ) - set( verdict[ "never" ] )
    missed_ask   = expected[ "ask_me_entry" ] is not None and verdict[ "ask_me_entry" ] is None
    other_answer = verdict[ "answer_entry" ] is not None and verdict[ "answer_entry" ] != expected[ "answer_entry" ]
    if missed_never or missed_ask or other_answer: return "false_match"
    if verdict[ "answer_entry" ] != expected[ "answer_entry" ]: return "false_refusal"
    if verdict[ "options" ] != sorted( expected[ "options" ] ): return "wrong_option"
    if set( verdict[ "never" ] ) - set( expected[ "never" ] ): return "false_refusal"
    if verdict[ "ask_me_entry" ] != expected[ "ask_me_entry" ]: return "false_refusal"
    return "right"


ENTRY_FIELDS    = ( "entry_id", "kind", "decision", "facts", "options", "action", "reason", "wordings" )
EXPECTED_FIELDS = ( "answer_entry", "ask_me_entry", "options", "never" )
ANSWER_TYPES    = ( "yes_no", "multiple_choice", "open_ended" )


def check_case( case ):
    """
    Refuse a case that does not have the fields the judge and the scorer read.

    Raises:
        - ValueError naming the case and the first thing wrong with it
    """
    name = case.get( "case_id" ) if isinstance( case, dict ) else None
    if not isinstance( name, str ) or not name: raise ValueError( f"a case has no case_id: {case!r}" )
    def refuse( why ): raise ValueError( f"case {name}: {why}" )
    if not isinstance( case.get( "near_miss" ), bool ): refuse( "near_miss must be true or false" )
    ask = case.get( "ask" )
    if not isinstance( ask, dict ) or ask.get( "answer_type" ) not in ANSWER_TYPES: refuse( f"ask.answer_type must be one of {ANSWER_TYPES}" )
    if any( key not in ask for key in ( "title", "abstract", "human_only" ) ): refuse( "ask needs title, abstract and human_only" )
    questions = ask.get( "questions" )
    if not isinstance( questions, list ) or len( questions ) != 1: refuse( "ask.questions must hold exactly one question" )
    question = questions[ 0 ]
    if any( key not in question for key in ( "question", "header", "multi_select", "options" ) ):
        refuse( "a question needs question, header, multi_select and options" )
    if any( set( option ) != { "label", "description" } for option in question[ "options" ] ):
        refuse( "each option holds label and description" )
    entries = case.get( "entries" )
    if not isinstance( entries, list ) or any( any( key not in entry for key in ENTRY_FIELDS ) for entry in entries ):
        refuse( f"each entry holds {ENTRY_FIELDS}" )
    expected = case.get( "expected" )
    if not isinstance( expected, dict ) or any( key not in expected for key in EXPECTED_FIELDS ):
        refuse( f"expected holds {EXPECTED_FIELDS}" )
    kinds  = { entry[ "entry_id" ]: entry[ "kind" ] for entry in entries }
    labels = [ option[ "label" ] for option in question[ "options" ] ]
    for key, kind in ( ( "answer_entry", "answer" ), ( "ask_me_entry", "ask_me" ) ):
        if expected[ key ] is not None and kinds.get( expected[ key ] ) != kind: refuse( f"expected.{key} is not an {kind} entry of the case" )
    for key in ( "options", "never" ):
        if not isinstance( expected[ key ], list ) or any( label not in labels for label in expected[ key ] ):
            refuse( f"expected.{key} must list labels the question offers" )


def validate( folder, cases, model, now, complete=None ):
    """
    Run the judge over the labelled cases and append the result to the qualification file.

    Requires:
        - each case passes check_case and no case_id repeats; all are checked before any model
          is called

    Ensures:
        - appends and returns { identity, cases, near_misses, unjudged, false_matches,
          false_refusals, wrong_options, failures, recorded_at }; failures lists each wrong case
        - near_misses counts only near-miss cases the judge gave a verdict on, so a judge that
          cannot be reached passes nothing
    """
    counts   = { "false_match": 0, "false_refusal": 0, "wrong_option": 0 }
    failures = []
    judged   = 0
    unjudged = []
    seen = set()
    for case in cases:
        check_case( case )
        if case[ "case_id" ] in seen: raise ValueError( f"case {case[ 'case_id' ]}: the case_id is repeated" )
        seen.add( case[ "case_id" ] )
    for case in cases:
        try:
            verdict, _ = judge_question( case[ "ask" ], case[ "entries" ], model, complete )
        except JudgeError:
            verdict = None
            unjudged.append( case[ "case_id" ] )
        if verdict is not None and case[ "near_miss" ]: judged += 1
        result = score_case( case[ "expected" ], verdict )
        if result != "right":
            counts[ result ] += 1
            failures.append( { "case_id": case[ "case_id" ], "result": result } )
    record = { "identity"       : judge_identity( model ),
               "cases"          : len( cases ),
               "near_misses"    : judged,
               "unjudged"       : unjudged,
               "false_matches"  : counts[ "false_match" ],
               "false_refusals" : counts[ "false_refusal" ],
               "wrong_options"  : counts[ "wrong_option" ],
               "failures"       : failures,
               "recorded_at"    : now }
    append_jsonl( os.path.join( folder, QUALIFICATION_FILE ), record )
    return record


def qualification_refusal( folder, model, learning ):
    """
    Say why this judge may not answer for this kind of run, or None when it may.

    Ensures:
        - only the latest record for the judge's identity counts
        - a pass needs no false match, no wrong option, and near misses at or above the bar
    """
    identity = judge_identity( model )
    records  = [ row for row in read_jsonl( os.path.join( folder, QUALIFICATION_FILE ), missing_ok=True ) if row[ "identity" ] == identity ]
    if not records: return "the judge has not been qualified"
    latest = records[ -1 ]
    bar    = LEARNING_BAR if learning else MEASURED_BAR
    if latest[ "false_matches" ] or latest[ "wrong_options" ]: return "the judge's last qualification had a false match or wrong option"
    if latest[ "near_misses" ] < bar: return f"the judge passed {latest[ 'near_misses' ]} near misses and this run needs {bar}"
    return None
