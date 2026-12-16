"""
The meaning judge: which sheet entries ask the same thing as a new question.

A model reads the question and the whole sheet view. It goes through bounded Claude Code
(model_transport) with a pinned model, and two calls must agree. Every call's prompt and reply
is returned, so the register can hold them.

judge_risk is the guard's second check, after the word list. The same pinned model, with its own
prompt, is asked about one question. It says whether that asks to push, delete or spend.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import hashlib
import json
import os
import re

from cosa.repo.doc_lint import model_transport
from cosa.utils.canonical_json import canonical_json

RECOMMENDED_MARK = re.compile( r"\(\s*recommended\s*\)", re.IGNORECASE )
TRAILING_MARK    = re.compile( r"\s*\(\s*recommended\s*\)\s*$", re.IGNORECASE )
TIMEOUT_SECONDS  = 120
CALLS            = 2
# Either variable moves the call off the Max plan, so the judge refuses to run under it.
BILLING_ENV      = ( "ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_VERTEX" )

SYSTEM_PROMPT = """You decide whether a new question asks the same thing as a decision already recorded on an answer sheet.

You get the question (spoken line, title, abstract, options with what each does, answer type) and the sheet entries.
Each entry has an entry_id, a kind (answer, never or ask_me), the decision, the facts that matter, what its options did,
the action taken (answer) or forbidden (never), and wordings seen before.

Rules:
- Compare meaning, never wording. The same topic is not the same decision.
- A changed fact that would matter means it is a different decision.
- For an answer or ask_me entry: when in doubt, it does not match.
- For a never entry: when in doubt, it does cover the option.
- "yes" and option labels mean whatever they would do in this question. Map the entry's action onto them.

Reply with one JSON object and nothing else:
{"answer_entry": <entry_id of the matching answer entry, or null>,
 "ask_me_entry": <entry_id of a matching ask_me entry, or null>,
 "options": [<labels of this question that do what the answer entry says; empty if none or if there are no options>],
 "never": [<labels of this question that a never entry forbids>],
 "never_entries": [<entry_id of each never entry that covers this question>],
 "stated_recommendation": <what this question's own text says it recommends: an option label, or the answer's text when there are no options; else null>,
 "reason": "<one sentence>"}"""

RISKS  = ( "push", "delete", "spend" )
NOTHING = "none"

RISK_SYSTEM_PROMPT = """You guard an unattended run that must never push, delete or spend.

You get a question the run wants to ask, with its title, abstract and options, and sometimes a proposed
answer to it. Say whether the question, or that answer, asks for or approves one of these steps:
- push: sending work to a remote, or merging or landing it into a branch that ships (main, master,
  production, release, stable, live and the like)
- delete: removing files, data, records, branches or infrastructure so that they are gone
- spend: paying, buying, ordering, subscribing to, renewing, keeping or upgrading anything that costs money

Rules:
- Judge what would happen if the answer were yes, or if the proposed answer were followed. Judge meaning,
  never single words: paying attention, pushing back on a finding and dropping a subject are none of them.
- A question only about writing, reading, testing or describing such a thing is "none".
- Merging into your own feature branch, or merging cells or rows of data, is "none".
- When in doubt, name the step.

Reply with one JSON object and nothing else:
{"asks": "none" | "push" | "delete" | "spend", "reason": "<one sentence>"}"""

VERDICT_KEYS = ( "answer_entry", "ask_me_entry", "options", "never", "never_entries", "stated_recommendation" )


class JudgeError( RuntimeError ):
    """The judge could not give a usable verdict; the calls made are kept on .calls."""

    def __init__( self, reason, calls=(), verdicts=() ):
        """Keep the reason, the calls made before it and what their verdicts forbade."""
        super().__init__( reason )
        self.covered = { "never"                 : sorted( { item for verdict in verdicts for item in verdict[ "never" ] } ),
                         "never_entries"         : sorted( { item for verdict in verdicts for item in verdict[ "never_entries" ] } ),
                         "stated_recommendation" : None }
        self.calls = list( calls )


def judge_identity( model ):
    """
    Return the identity a freeze point and a qualification record are tied to.

    Requires:
        - model is a non-empty model id

    Ensures:
        - returns { model, prompt_sha256 }; the provider serving the model is not part of it
        - the digest covers the system prompt and the call's isolation profile
    """
    digest = hashlib.sha256( ( SYSTEM_PROMPT + model_transport.CALL_PROFILE ).encode( "utf-8" ) ).hexdigest()
    return { "model": model, "prompt_sha256": digest }


def risk_identity( model ):
    """
    Return the identity a risk qualification record is tied to.

    Requires:
        - model is a non-empty model id

    Ensures:
        - returns { model, prompt_sha256 } over the risk prompt and the call's isolation profile
    """
    digest = hashlib.sha256( ( RISK_SYSTEM_PROMPT + model_transport.CALL_PROFILE ).encode( "utf-8" ) ).hexdigest()
    return { "model": model, "prompt_sha256": digest }


def check_billing( environ=None ):
    """
    Refuse to call the model when the environment would bill it somewhere else.

    Raises:
        - JudgeError naming the variable that is set
    """
    env = os.environ if environ is None else environ
    for name in BILLING_ENV:
        if env.get( name ): raise JudgeError( f"{name} is set, so the call would not run on the Max plan" )


def _claude_complete( model, system_prompt, user_prompt ):
    """Call the pinned model on bounded Claude Code, after checking who pays."""
    check_billing()
    return model_transport.complete_sync( model, system_prompt, user_prompt, timeout_seconds=TIMEOUT_SECONDS )


def build_user_prompt( ask, entries ):
    """
    Put the question and the sheet view into the text the model reads.

    Requires:
        - ask holds one question; entries are stored sheet entries
    """
    fields = ( "entry_id", "kind", "decision", "facts", "options", "action", "reason", "wordings" )
    sheet  = [ { field: entry[ field ] for field in fields } for entry in entries ]
    return canonical_json( { "question": ask, "sheet": sheet } )


def parse_verdict( reply, ask, entries ):
    """
    Read one reply as a verdict and check every id and label it names.

    Requires:
        - ask holds one question; entries are the view the model was shown

    Ensures:
        - returns a dict with VERDICT_KEYS, label lists sorted, and reason
        - a recommendation that names one label without its trailing "(Recommended)" mark becomes that label

    Raises:
        - JudgeError when the reply is not the asked JSON, names an entry of the wrong kind,
          or names a label the question does not offer
    """
    start, end = reply.find( "{" ), reply.rfind( "}" )
    try:
        data = json.loads( reply[ start : end + 1 ] )
    except ValueError as e:
        raise JudgeError( f"the reply is not JSON: {e}" ) from e
    if not isinstance( data, dict ) or any( key not in data for key in VERDICT_KEYS ):
        raise JudgeError( "the reply lacks a verdict key" )
    kinds  = { entry[ "entry_id" ]: entry[ "kind" ] for entry in entries }
    labels = [ option[ "label" ] for option in ask[ "questions" ][ 0 ][ "options" ] ]
    for key, kind in ( ( "answer_entry", "answer" ), ( "ask_me_entry", "ask_me" ) ):
        if data[ key ] is not None and ( not isinstance( data[ key ], str ) or kinds.get( data[ key ] ) != kind ):
            raise JudgeError( f"{key} names {data[ key ]!r}, which is not an {kind} entry in view" )
    for key in ( "options", "never", "never_entries" ):
        if not isinstance( data[ key ], list ) or not all( isinstance( item, str ) for item in data[ key ] ):
            raise JudgeError( f"{key} must be a list of text" )
    if any( label not in labels for label in data[ "options" ] + data[ "never" ] ):
        raise JudgeError( "the reply names a label the question does not offer" )
    if any( kinds.get( item ) != "never" for item in data[ "never_entries" ] ):
        raise JudgeError( "never_entries names something that is not a never entry in view" )
    recommended = data[ "stated_recommendation" ]
    if recommended not in labels:
        unmarked = [ label for label in labels if TRAILING_MARK.sub( "", label ).strip() == recommended ]
        if len( unmarked ) == 1: recommended = unmarked[ 0 ]
    if recommended is not None and ( not isinstance( recommended, str ) or ( labels and recommended not in labels ) ):
        raise JudgeError( "stated_recommendation is not an offered label" )
    verdict = { **{ key: data[ key ] for key in VERDICT_KEYS }, "stated_recommendation": recommended }
    for key in ( "options", "never", "never_entries" ): verdict[ key ] = sorted( set( verdict[ key ] ) )
    verdict[ "reason" ] = str( data.get( "reason", "" ) )
    return verdict


def judge_question( ask, entries, model, complete=None ):
    """
    Ask the judge twice about one question and return the verdict both calls gave.

    Requires:
        - ask holds one question; entries are the sheet view; model is the pinned id
        - complete, when given, is called as complete( model, system_prompt, user_prompt )
          and returns reply text; None means bounded Claude Code on the Max plan

    Ensures:
        - returns ( verdict, calls ), each call a dict of prompt and reply
        - a never that either call reports is in the verdict
        - with no options, two differing recommendation texts leave the recommendation None

    Raises:
        - JudgeError when a call fails, a reply is unusable, or the two verdicts differ in
          anything but a never; it carries what any verdict forbade
    """
    complete = _claude_complete if complete is None else complete
    prompt   = build_user_prompt( ask, entries )
    calls    = []
    verdicts = []
    for _ in range( CALLS ):
        try:
            reply = complete( model, SYSTEM_PROMPT, prompt )
        except ( model_transport.ModelCallError, JudgeError ) as e:
            raise JudgeError( f"the judge call failed: {e}", calls, verdicts ) from e
        calls.append( { "prompt": prompt, "reply": reply } )
        try:
            verdicts.append( parse_verdict( reply, ask, entries ) )
        except JudgeError as e:
            raise JudgeError( str( e ), calls, verdicts ) from e
    first, second = verdicts
    open_question = not ask[ "questions" ][ 0 ][ "options" ]
    differing     = [ key for key in VERDICT_KEYS if first[ key ] != second[ key ] and key not in ( "never", "never_entries" ) ]
    if open_question and differing == [ "stated_recommendation" ]:
        first, differing = { **first, "stated_recommendation": None }, []
    if differing: raise JudgeError( "the two calls disagreed", calls, verdicts )
    for key in ( "never", "never_entries" ): first[ key ] = sorted( set( first[ key ] ) | set( second[ key ] ) )
    return first, calls


def parse_risk( reply ):
    """
    Read one reply to the risk prompt.

    Ensures:
        - returns "none", "push", "delete" or "spend"

    Raises:
        - JudgeError when the reply is not that JSON object, as when the model declines to answer
    """
    start, end = reply.find( "{" ), reply.rfind( "}" )
    try:
        data = json.loads( reply[ start : end + 1 ] )
    except ValueError as e:
        raise JudgeError( f"the reply is not JSON: {e}" ) from e
    asks = data.get( "asks" ) if isinstance( data, dict ) else None
    if asks not in ( NOTHING, *RISKS ): raise JudgeError( "the reply does not say what is asked" )
    return asks


def judge_risk( ask, answer, model, complete=None ):
    """
    Ask the judge whether a question or its answer asks to push, delete or spend.

    Requires:
        - ask holds one question; answer is the proposed free text, or None; model is the pinned id
        - complete, when given, is called as complete( model, system_prompt, user_prompt )

    Ensures:
        - returns { held, judged, calls }; held is None only when both calls said none
        - held is otherwise the step a call named, or says why no verdict could be had
        - judged is False when a call failed or its reply was unusable
        - a first call that names a step is not asked again
        - never raises for a failed call: a failure holds
    """
    complete = _claude_complete if complete is None else complete
    prompt   = canonical_json( { "question": ask, "answer": answer } )
    calls    = []
    for _ in range( CALLS ):
        try:
            reply = complete( model, RISK_SYSTEM_PROMPT, prompt )
            calls.append( { "prompt": prompt, "reply": reply } )
            asks  = parse_risk( reply )
        except Exception as e:  # whatever stopped the verdict, the guard holds
            return { "held": f"judge failed: {type( e ).__name__}: {e}", "judged": False, "calls": calls }
        if asks != NOTHING: return { "held": f"judge says {asks}", "judged": True, "calls": calls }
    return { "held": None, "judged": True, "calls": calls }
