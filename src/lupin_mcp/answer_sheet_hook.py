"""
Let a run's answer sheet answer an ask tool before a card is sent.

It acts only when LUPIN_RUN_PROFILE names a profile with an answer_sheet object. Otherwise the
ask tool runs as it always has. When the sheet does not answer, or anything here fails, the card
goes to Rick.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import datetime
import functools
import inspect
import logging
import os
import uuid

from lupin_mcp import run_profile

logger = logging.getLogger( __name__ )

MARKER = "[sheet]"


def _now():
    """Return the local time as ISO-8601 with its offset."""
    return datetime.datetime.now().astimezone().isoformat()


def _unanswered( send_card, decision, record=None ):
    """
    Handle every ask a sheet run does not answer itself. Today the card goes to Rick.

    A guard hit, an Ask me entry, a missing recommendation, an unqualified or disagreeing
    judge, an unreadable profile and any hook error all end here. Change what a run does
    with them in this function only.

    Requires:
        - send_card runs the ask tool as written; record, when given, takes ( decision, result )

    Ensures:
        - returns the tool's result, recorded as Rick's when record is given
        - a failure to record never loses the result
    """
    logger.info( f"answer sheet leaves this ask: {decision[ 'reason' ]}" )
    result = send_card()
    if record is None: return result
    try:
        record( { **decision, "by": "rick" }, result )
    except Exception:  # Rick has answered; his answer must reach the seat
        logger.exception( "answer sheet could not record Rick's answer" )
    return result


def _left( reason ):
    """Return the decision for an ask the sheet did not answer."""
    return { "by": "rick", "reason": reason, "entry_ids": [], "answers": [], "judgments": [] }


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
                "by": decision[ "by" ], "reason": decision[ "reason" ], "entry_ids": decision[ "entry_ids" ],
                "answer": result, "judgments": decision[ "judgments" ] }
    record_ask( settings[ "folder" ], _run_row( profile, settings ), ask_row, _now() )


def _shape( tool, ask, answers ):
    """Return the sheet's answer in the shape the tool would return a person's."""
    if tool == "ask_multiple_choice":
        by_header = { question[ "header" ]: answer for question, answer in zip( ask[ "questions" ], answers ) }
        return { "answers": by_header, "default_used": False, "answered": True, "answer_source": "sheet" }
    return f"{MARKER} {answers[ 0 ]}"


def _consult( tool, settings, arguments ):
    """
    Build the ask and decide it, turning any failure into a card for Rick.

    Ensures:
        - returns ( ask, decision ); ask is None when the arguments could not be read
    """
    ask = None
    try:
        from cosa.agents.answer_sheet.ask import build_ask
        from cosa.agents.answer_sheet.decide import decide
        ask = build_ask( tool, arguments )
        return ask, decide( settings, ask )
    except Exception as e:  # any failure here must leave the ask to Rick, never answer or lose it
        logger.exception( "answer sheet failed, card goes to Rick" )
        return ask, _left( f"error: {type( e ).__name__}: {e}" )


def sheet_answered( tool ):
    """
    Wrap an ask tool so a sheet run can answer it before any card is sent.

    Requires:
        - tool is the ask tool's name; the wrapped function is synchronous

    Ensures:
        - the wrapper keeps the function's name, docstring and signature
        - outside a sheet run it calls the function with the same arguments and returns its result
        - a sheet answer is returned only after it is written to the run register, and
          nothing is sent to the notification server
        - otherwise the function runs as usual and its result is recorded as Rick's
        - a failure in the sheet, the judge or the register never stops the card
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
            return answer

        return wrapper

    return decorate
