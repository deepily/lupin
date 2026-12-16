"""
What a run does with one ask: a refusal, the sheet, the recommendation, or no default.

Nobody answers during a run. A guarded ask is refused: the word list first, then, once it is
qualified, the judge's risk check, which also reads each open-ended answer. A matching sheet answer is used.
Anything else unsettled returns the recommended option at once, for Rick to review in the
morning. With nothing usable recommended, the seat is told to take the most conservative option.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

from cosa.agents.answer_sheet.ask import MULTIPLE_CHOICE, OPEN_ENDED, YES_NO, one_question
from cosa.agents.answer_sheet.freeze import DEFAULT_MODE, verify, view
from cosa.agents.answer_sheet.guard import guard_reason
from cosa.agents.answer_sheet.judge import RECOMMENDED_MARK, JudgeError, judge_identity, judge_question, judge_risk
from cosa.agents.answer_sheet.qualify import guard_qualification_refusal, qualification_refusal
from cosa.agents.answer_sheet.sheet import AnswerSheetError, effective, load_entries

SHEET          = "sheet"
RECOMMENDATION = "recommendation"
REFUSED        = "refused"
NO_DEFAULT     = "no_default"
# A batch is reported by its most urgent question, in this order.
URGENCY        = ( NO_DEFAULT, REFUSED, RECOMMENDATION, SHEET )

REFUSAL_TEXT    = ( "no [comment: this run never pushes, deletes or spends. Do not take that step, however the "
                    "question is worded. It is recorded for the morning review.]" )
NO_DEFAULT_TEXT = "no human available; take the most conservative option and record why"

# A yes or no that the ask's own text recommends: "Recommendation: yes", or "yes (recommended)".
STATED_YES_NO    = ( re.compile( r"\brecommend(?:ed|ation)?\b[\s:*_\-\"']*(?:is\s+|answer:?\s+)?[*\"']*(yes|no)\b", re.IGNORECASE ),
                     re.compile( r"\b(yes|no)\b[*\"']*\s*\(\s*recommended\s*\)", re.IGNORECASE ) )
# The free text an open-ended ask recommends: "Recommendation: <answer>", to the end of the line.
STATED_TEXT      = re.compile( r"\brecommend(?:ed|ation)?(?:\s+answer)?[*_]*\s*:[*_ \t]*([^\n]+)", re.IGNORECASE )


# Advice turned round, "I do not recommend: x" or "recommend against", and a hedge in place of an answer.
NEGATED = re.compile( r"(?:\b(?:not|never|cannot|without|neither|hardly|unable|unsure)\b|n['\u2019]t\b|\bno\b(?=\s+(?:\w+\s+){0,2}recommend))"
                      r"[^.!?;\n]{0,40}?\brecommend|\brecommend(?:s|ed|ing|ation)?\s+(?:not|against)\b", re.IGNORECASE )
UNCLEAR = re.compile( r"^(?:not sure|unsure|unclear|unknown|undecided|tbd|either|(?:it )?depends)\b|\?", re.IGNORECASE )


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


def recommended( ask, verdict=None ):
    """
    Return the labels the ask recommends, for an ask holding one question.

    Requires:
        - verdict, when given, is the judge's for this question

    Ensures:
        - labels marked as recommended come first
        - a batch question's default comes next; its title and abstract are shared, so only
          its own text is read
        - else, for a yes/no or open question, the one answer the title, question or abstract
          recommends
        - else the recommendation the judge read, except for multiple choice
        - [] when none of these names one
        - [], whatever the judge read, when the text negates a recommendation, hedges it or
          recommends two things
    """
    question = ask[ "questions" ][ 0 ]
    marked   = _marked( question )
    if marked: return marked
    batch = "default" in question
    if batch and question[ "default" ]: return [ question[ "default" ] ]
    text = question[ "question" ] if batch else "\n".join( ( ask[ "title" ], question[ "question" ], ask[ "abstract" ] ) )
    if ask[ "answer_type" ] != MULTIPLE_CHOICE:
        if NEGATED.search( text ): return []
        if ask[ "answer_type" ] == YES_NO: found = { match.lower() for pattern in STATED_YES_NO for match in pattern.findall( text ) }
        else: found = { match.strip().rstrip( ".*_ " ) for match in STATED_TEXT.findall( text ) } - { "" }
        if any( UNCLEAR.search( item ) for item in found ) or len( found ) > 1: return []
        if found: return list( found )
    if ask[ "answer_type" ] != MULTIPLE_CHOICE and verdict is not None and verdict[ "stated_recommendation" ]:
        return [ verdict[ "stated_recommendation" ] ]
    return []


def _unsettled( ask, verdict=None ):
    """
    Settle one question the sheet did not: its recommendation, or no default.

    Requires:
        - ask holds one question

    Ensures:
        - returns ( "recommendation", answer ) for a recommendation no never entry forbids;
          a never entry that covers an open question forbids any answer to it
        - returns ( "no_default", NO_DEFAULT_TEXT ) otherwise
    """
    question = ask[ "questions" ][ 0 ]
    chosen   = recommended( ask, verdict )
    blocked  = set( verdict[ "never" ] ) if verdict is not None else set()
    covered  = not question[ "options" ] and verdict is not None and bool( verdict[ "never_entries" ] )
    fits     = bool( chosen ) and not covered and not set( chosen ) & blocked and ( question[ "multi_select" ] or len( chosen ) == 1 )
    if not fits: return NO_DEFAULT, [ NO_DEFAULT_TEXT ] if question[ "multi_select" ] else NO_DEFAULT_TEXT
    return RECOMMENDATION, chosen if question[ "multi_select" ] else chosen[ 0 ]


def _from_sheet( ask, verdict, entries ):
    """
    Return ( answer, reason, entry_ids ) the sheet gives for one question.

    Requires:
        - ask holds one question and verdict is the judge's for it

    Ensures:
        - answer is None, and reason says why, when the sheet does not settle the question
    """
    question = ask[ "questions" ][ 0 ]
    if verdict[ "ask_me_entry" ] is not None: return None, "the sheet says ask me", []
    by_id = { entry[ "entry_id" ]: entry for entry in entries }
    match = verdict[ "answer_entry" ]
    if match is None: return None, "not on the sheet", []
    if ask[ "answer_type" ] == OPEN_ENDED:
        if verdict[ "never_entries" ]: return None, "a never entry covers this open question", []
        return by_id[ match ][ "action" ], "on the sheet", [ match ]
    chosen = verdict[ "options" ]
    if not chosen: return None, "no offered option does what the sheet's answer says", []
    if set( chosen ) & set( verdict[ "never" ] ): return None, "a never entry forbids the option", []
    if question[ "multi_select" ]: return chosen, "on the sheet", [ match ]
    if len( chosen ) != 1: return None, "more than one option fits a single choice", []
    return chosen[ 0 ], "on the sheet", [ match ]


class _RiskCheck:
    """
    The judge's part of the guard for one ask.

    It is off without settings, and for a sheet folder whose judge is not qualified for it.
    judgments keeps every call made, for the register.
    """

    def __init__( self, settings, complete ):
        """Read whether the check is on; a record that cannot be read holds everything."""
        self.judgments = []
        self.complete  = complete
        self.broken    = None
        self.model     = None
        if settings is None: return
        try:
            if guard_qualification_refusal( settings[ "folder" ], settings[ "judge_model" ] ) is None: self.model = settings[ "judge_model" ]
        except Exception as e:  # not knowing whether the check is on is a failure, and a failure holds
            self.broken = f"judge failed: {type( e ).__name__}: {e}"

    def held( self, ask, index, answer=None ):
        """
        Say why the judge holds one question, or its proposed answer, or None.

        Requires:
            - ask was built by build_ask and index names one of its questions
        """
        if self.broken: return self.broken
        if self.model is None: return None
        result = judge_risk( one_question( ask, index ), answer, self.model, self.complete )
        self.judgments.append( { "question": index, "risk": result[ "held" ], "calls": result[ "calls" ] } )
        return result[ "held" ]

    def held_ask( self, ask ):
        """Return the first reason any question of the ask is held, or None."""
        for index in range( len( ask[ "questions" ] ) ):
            reason = self.held( ask, index )
            if reason: return reason
        return None


def _decision( parts, ask, check, judgments=() ):
    """
    Put the per-question ( by, answer, reason, entry_ids ) parts into one decision.

    Requires:
        - parts holds one item per question of ask

    Ensures:
        - a recommended or sheet answer the guard holds, such as free text naming a push, is
          replaced by the conservative reply and flagged as no default
        - the word list reads every such answer; the judge reads the open-ended ones it passed
    """
    checked = []
    for index, ( by, answer, reason, entry_ids ) in enumerate( parts ):
        held = None
        if by in ( SHEET, RECOMMENDATION ):
            held = guard_reason( { "questions": [ { "question": str( answer ), "options": [] } ] } )
            if not held and ask[ "answer_type" ] == OPEN_ENDED: held = check.held( ask, index, str( answer ) )
        if held: by, answer, reason = NO_DEFAULT, NO_DEFAULT_TEXT, f"guard on the answer: {held}"
        checked.append( ( by, answer, reason, entry_ids ) )
    parts   = checked
    sources = [ part[ 0 ] for part in parts ]
    return { "by"        : min( sources, key=URGENCY.index ),
             "sources"   : sources,
             "answers"   : [ part[ 1 ] for part in parts ],
             "reason"    : "; ".join( dict.fromkeys( part[ 2 ] for part in parts ) ),
             "entry_ids" : [ entry_id for part in parts for entry_id in part[ 3 ] ],
             "judgments" : list( judgments ) + check.judgments }


def _refusal( ask, held, check ):
    """Return the decision that refuses the whole ask."""
    return _decision( [ ( REFUSED, [ REFUSAL_TEXT ] if question[ "multi_select" ] else REFUSAL_TEXT, f"guard: {held}", [] )
                        for question in ask[ "questions" ] ], ask, check )


def fallback_decision( ask, reason, settings=None, complete=None ):
    """
    Settle an ask without the sheet: refused, or each recommendation.

    Requires:
        - ask was built by build_ask
        - settings is the run profile's answer_sheet object, or None to use the word list alone

    Ensures:
        - an ask the word list or the judge's risk check holds is refused whole
        - a word-list hit calls no model
        - otherwise each question takes its recommendation or has no default
    """
    listed = guard_reason( ask )
    check  = _RiskCheck( None if listed else settings, complete )
    held   = listed or check.held_ask( ask )
    if held: return _refusal( ask, held, check )
    return _decision( [ ( *_unsettled( one_question( ask, index ) ), reason, [] ) for index in range( len( ask[ "questions" ] ) ) ], ask, check )


def decide( settings, ask, complete=None ):
    """
    Decide what a run is told in reply to one ask.

    Requires:
        - settings is the run profile's answer_sheet object
        - ask was built by build_ask
        - complete is the judge's model call, or None for bounded Claude Code

    Ensures:
        - returns { by, sources, answers, reason, entry_ids, judgments }, one source and
          answer per question; by is the most urgent source
        - a source is "sheet", "recommendation", "refused" or "no_default"
        - the guard's word list is checked before any model is called
        - the judge's risk check, once qualified, can refuse the ask or withhold a free-text answer
        - the judge does not read the sheet until it is qualified for this kind of run
        - a question the judge fails on is settled without it, still honouring any never
          either call reported

    Raises:
        - AnswerSheetError when the sheet or freeze point cannot be used
    """
    if guard_reason( ask ): return fallback_decision( ask, "" )
    model   = settings[ "judge_model" ]
    refusal = qualification_refusal( settings[ "folder" ], model, settings[ "learning" ] )
    if refusal: return fallback_decision( ask, refusal, settings, complete )
    check = _RiskCheck( settings, complete )
    held  = check.held_ask( ask )
    if held: return _refusal( ask, held, check )
    entries   = sheet_view( settings, model )
    parts     = []
    judgments = []
    for index in range( len( ask[ "questions" ] ) ):
        single = one_question( ask, index )
        try:
            verdict, calls = judge_question( single, entries, model, complete )
        except JudgeError as e:
            judgments.append( { "question": index, "calls": e.calls } )
            parts.append( ( *_unsettled( single, e.covered ), f"judge: {e}", [] ) )
            continue
        judgments.append( { "question": index, "calls": calls } )
        answer, reason, entry_ids = _from_sheet( single, verdict, entries )
        if answer is None: parts.append( ( *_unsettled( single, verdict ), reason, [] ) )
        else: parts.append( ( SHEET, answer, reason, entry_ids ) )
    return _decision( parts, ask, check, judgments )
