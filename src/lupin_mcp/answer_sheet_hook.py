"""
Let a run's answer sheet answer an ask tool before a card is sent.

It acts only when LUPIN_RUN_PROFILE names a profile with an answer_sheet object. Otherwise the
ask tool runs as it always has. In a sheet run no ask waits for a person: the reply comes back
at once and is recorded for the morning review. An unsettled ask also sends a notification.
An in-process caller that unwraps a tool, such as the self re-spin consent, is not answered
here.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import functools
import inspect
import json
import logging
import os
import uuid

from lupin_mcp import run_profile
from lupin_mcp.job_summary import iso_now

logger = logging.getLogger( __name__ )

MARKER = "[sheet]"


def _unanswered( send_card, decision, record=None ):
    """
    Send the card for the few asks a sheet run cannot settle and record itself.

    These are an unreadable profile, arguments that cannot be read and a register that
    cannot be written. Everything else is settled by decide, and no card is sent.

    Requires:
        - send_card runs the ask tool as written; record, when given, takes ( decision, result )

    Ensures:
        - returns the tool's result, recorded as Rick's when record is given
        - a failure to record never loses the result
    """
    logger.info( f"answer sheet sends this card: {decision[ 'reason' ]}" )
    result = send_card()
    if record is None: return result
    try:
        record( { **decision, "by": "rick" }, result )
    except Exception:  # the card has been answered; the answer must reach the seat
        logger.exception( "answer sheet could not record the card's answer" )
    return result


def _left( reason ):
    """Return the decision for an ask that has to go out as a card."""
    return { "by": "rick", "sources": [], "reason": reason, "entry_ids": [], "answers": [], "judgments": [] }


def _run_settings( path ):
    """
    Return ( profile, answer_sheet settings ) from a profile file, or None for no sheet.

    Raises:
        - RunProfileError when the profile cannot be read
    """
    profile  = run_profile.read_run_profile( path )
    settings = profile.get( "answer_sheet" )
    return None if settings is None else ( profile, settings )


def _run_row( profile, settings ):
    """Return the register's row for the run, from the profile."""
    keys = ( "arm", "phase", "learning", "freeze", "mode", "judge_model", "start_commit", "manifest_hash" )
    row  = { key: settings.get( key ) for key in keys }
    name = settings.get( "freeze" )
    if name:
        from cosa.agents.answer_sheet.freeze import verify
        from cosa.agents.answer_sheet.sheet import AnswerSheetError
        try: row[ "sheet_hash" ] = verify( settings[ "folder" ], name )[ "hash" ]
        except AnswerSheetError as e: row[ "sheet_hash" ] = f"unverified: {e}"
    return { **row, "run_id": profile[ "run_id" ] }


def _record( profile, settings, tool, ask, decision, result ):
    """Write this question, who answered it and what was answered to the run register."""
    from cosa.agents.answer_sheet.register import record_ask
    ask_row = { "ask_id": uuid.uuid4().hex, "seat": os.path.basename( os.getcwd() ), "tool": tool, "ask": ask,
                "by": decision[ "by" ], "sources": decision[ "sources" ], "reason": decision[ "reason" ], "entry_ids": decision[ "entry_ids" ],
                "answer": result, "judgments": decision[ "judgments" ] }
    record_ask( settings[ "folder" ], _run_row( profile, settings ), ask_row, iso_now() )


def _shape( tool, ask, answers ):
    """Return the sheet's answer in the shape the tool would return a person's."""
    if tool in ( "ask_multiple_choice", "ask_open_ended_batch" ):
        by_header = { question[ "header" ]: answer for question, answer in zip( ask[ "questions" ], answers ) }
        return { "answers": by_header, "default_used": False, "answered": True, "answer_source": "sheet" }
    return f"{MARKER} {answers[ 0 ]}"


def _consult( tool, settings, arguments ):
    """
    Build the ask and decide it, settling it without the sheet when that fails.

    Ensures:
        - returns ( ask, decision )
        - ask is None, and the decision sends the card, when the arguments cannot be read
        - any other failure still refuses a guarded ask and takes a recommendation, with the risk check on
    """
    ask = None
    try:
        from cosa.agents.answer_sheet.ask import build_ask
        from cosa.agents.answer_sheet.decide import decide, fallback_decision
        ask = build_ask( tool, arguments )
        return ask, decide( settings, ask )
    except Exception as e:  # nobody answers during a run, so a failure still has to settle the ask
        logger.exception( "answer sheet failed" )
        reason = f"error: {type( e ).__name__}: {e}"
        return ask, _left( reason ) if ask is None else fallback_decision( ask, reason, settings )


def _announcement( profile, ask, decision, answer ):
    """
    Return ( message, abstract ) telling Rick what a run took for an unsettled ask.

    Requires:
        - ask was built by build_ask; answer is what the seat was given

    Ensures:
        - the message is short enough to be spoken
        - the abstract holds every question, option, description, the ask's abstract and the reason
    """
    taken = json.dumps( answer[ "answers" ], ensure_ascii=False ) if isinstance( answer, dict ) else answer[ len( MARKER ) + 1: ]
    lines = [ f"Run {profile[ 'run_id' ]}: {decision[ 'reason' ]}", ask[ "title" ] ]
    for question in ask[ "questions" ]:
        lines.append( f"Q: {question[ 'question' ]}" )
        lines += [ f"- {option[ 'label' ]}: {option[ 'description' ]}" for option in question[ "options" ] ]
    lines += [ ask[ "abstract" ], f"Taken: {taken}" ]
    return f"Taken: {taken}"[ :300 ], "\n".join( line for line in lines if line )


def _tell( announce, profile, ask, decision, answer ):
    """Send the notification for an unsettled ask; a failure never holds up the seat."""
    if announce is None or decision[ "by" ] not in ( "recommendation", "no_default" ): return
    try:
        announce( *_announcement( profile, ask, decision, answer ) )
    except Exception:  # the answer is already recorded for the morning review
        logger.exception( "answer sheet could not send its notification" )


def sheet_answered( tool, announce=None ):
    """
    Wrap an ask tool so a sheet run can answer it before any card is sent.

    Requires:
        - tool is the ask tool's name; the wrapped function is synchronous
        - announce, when given, takes ( message, abstract ) and returns without waiting

    Ensures:
        - the wrapper keeps the function's name, docstring and signature
        - outside a sheet run it calls the function with the same arguments and returns its result
        - in a sheet run the reply is returned only after it is written to the run register
        - a recommendation or no-default reply is also announced; a sheet answer and a
          refusal are not
        - an ask that cannot be read or recorded goes out as a card
    """
    def decorate( function ):
        signature = inspect.signature( function )

        @functools.wraps( function )
        def wrapper( *args, **kwargs ):
            path = run_profile.run_profile_path_from_env()
            if path is None: return function( *args, **kwargs )
            send_card = functools.partial( function, *args, **kwargs )
            try:
                run = _run_settings( path )
            except run_profile.RunProfileError as e:
                return _unanswered( send_card, _left( f"profile: {e}" ) )
            if run is None: return send_card()
            profile, settings = run
            bound = signature.bind( *args, **kwargs )
            bound.apply_defaults()
            ask, decision = _consult( tool, settings, bound.arguments )
            record = functools.partial( _record, profile, settings, tool, ask )
            if decision[ "by" ] == "rick": return _unanswered( send_card, decision, record )
            answer = _shape( tool, ask, decision[ "answers" ] )
            try:
                record( decision, answer )
            except Exception as e:  # an unrecorded answer would be invisible to the morning review
                logger.exception( "answer sheet could not record" )
                return _unanswered( send_card, { **decision, "reason": f"register: {e}" }, record )
            _tell( announce, profile, ask, decision, answer )
            return answer

        return wrapper

    return decorate
