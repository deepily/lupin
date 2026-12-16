"""
What a run does with one ask: the sheet, the recommendation, or Rick.

The order is: the fixed guard, an Ask me entry, an Answer entry, the recommended option unless a
Never covers it, and otherwise Rick. A batch of questions is answered whole or not at all.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

from cosa.agents.answer_sheet.ask import MULTIPLE_CHOICE, OPEN_ENDED, one_question
from cosa.agents.answer_sheet.freeze import DEFAULT_MODE, verify, view
from cosa.agents.answer_sheet.guard import guard_reason
from cosa.agents.answer_sheet.judge import JudgeError, judge_identity, judge_question
from cosa.agents.answer_sheet.qualify import qualification_refusal
from cosa.agents.answer_sheet.sheet import AnswerSheetError, effective, load_entries

SHEET          = "sheet"
RECOMMENDATION = "recommendation"
RICK           = "rick"

RECOMMENDED_MARK = re.compile( r"\(\s*recommended\s*\)", re.IGNORECASE )


def _left_to_rick( reason, judgments=() ):
    """Return the decision that sends the card to Rick."""
    return { "by": RICK, "reason": reason, "entry_ids": [], "answers": [], "judgments": list( judgments ) }


def sheet_view( settings, model ):
    """
    Return the entries this run sees.

    Requires:
        - settings is the run profile's answer_sheet object

    Ensures:
        - with no freeze point, every entry in force; only a learning run has none
        - with a freeze point, that point's view in the run's mode

    Raises:
        - AnswerSheetError when the freeze point is missing or altered, was cut for another
          judge, or a measured run names none
    """
    name = settings.get( "freeze" )
    if not name:
        if not settings[ "learning" ]: raise AnswerSheetError( "a measured run needs a freeze point" )
        return effective( load_entries( settings[ "folder" ] ) )
    if verify( settings[ "folder" ], name )[ "judge" ] != judge_identity( model ):
        raise AnswerSheetError( f"{name} was cut for another judge" )
    return view( settings[ "folder" ], name, settings.get( "mode", DEFAULT_MODE ) )


def _marked( question ):
    """Return the labels the question itself marks as recommended."""
    return [ option[ "label" ] for option in question[ "options" ] if RECOMMENDED_MARK.search( option[ "label" ] ) ]


def _resolve( ask, verdict, entries ):
    """
    Turn one question's verdict into ( by, answer, entry_ids ) or ( "rick", reason, [] ).

    Requires:
        - ask holds one question and verdict is the judge's for it
    """
    question = ask[ "questions" ][ 0 ]
    if verdict[ "ask_me_entry" ] is not None: return RICK, "the sheet says ask me", []
    by_id = { entry[ "entry_id" ]: entry for entry in entries }
    match = verdict[ "answer_entry" ]
    if ask[ "answer_type" ] == OPEN_ENDED:
        if match is None: return RICK, "no sheet answer for an open question", []
        if verdict[ "never_entries" ]: return RICK, "a never entry covers this open question", []
        return SHEET, by_id[ match ][ "action" ], [ match ]
    if match is not None:
        chosen, by, used = verdict[ "options" ], SHEET, [ match ]
        if not chosen: return RICK, "no offered option does what the sheet's answer says", []
    else:
        chosen, by, used = _marked( question ), RECOMMENDATION, []
        if not chosen and ask[ "answer_type" ] != MULTIPLE_CHOICE and verdict[ "stated_recommendation" ]:
            chosen = [ verdict[ "stated_recommendation" ] ]
        if not chosen: return RICK, "not on the sheet and nothing is recommended", []
    if set( chosen ) & set( verdict[ "never" ] ): return RICK, "a never entry forbids the option", []
    if not question[ "multi_select" ]:
        if len( chosen ) != 1: return RICK, "more than one option fits a single choice", []
        return by, chosen[ 0 ], used
    return by, chosen, used


def decide( settings, ask, complete=None ):
    """
    Decide who answers one ask, and with what.

    Requires:
        - settings is the run profile's answer_sheet object
        - ask was built by build_ask
        - complete is the judge's model call, or None for bounded Claude Code

    Ensures:
        - returns { by, reason, entry_ids, answers, judgments }
        - by is "sheet", "recommendation" or "rick"; answers holds one item per question and
          is empty when by is "rick"
        - the guard is checked before any model is called
        - the judge is not called until it is qualified for this kind of run
        - "recommendation" when any question took one and none was left to Rick

    Raises:
        - AnswerSheetError when the sheet or freeze point cannot be used
    """
    held = guard_reason( ask )
    if held: return _left_to_rick( f"guard: {held}" )
    model   = settings[ "judge_model" ]
    refusal = qualification_refusal( settings[ "folder" ], model, settings[ "learning" ] )
    if refusal: return _left_to_rick( refusal )
    entries   = sheet_view( settings, model )
    by        = SHEET
    answers   = []
    used      = []
    judgments = []
    for index in range( len( ask[ "questions" ] ) ):
        single = one_question( ask, index )
        try:
            verdict, calls = judge_question( single, entries, model, complete )
        except JudgeError as e:
            judgments.append( { "question": index, "calls": e.calls } )
            return _left_to_rick( f"judge: {e}", judgments )
        judgments.append( { "question": index, "calls": calls } )
        source, answer, entry_ids = _resolve( single, verdict, entries )
        if source == RICK: return _left_to_rick( answer, judgments )
        if source == RECOMMENDATION: by = RECOMMENDATION
        answers.append( answer )
        used += entry_ids
    return { "by": by, "reason": "answered", "entry_ids": used, "answers": answers, "judgments": judgments }
