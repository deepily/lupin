"""
The deterministic rules the principle extractor holds a model's output to.

The model proposes; these functions decide what is kept. A model that breaks a rule fails here,
so the rules hold with a live model and with a recorded double alike. Nothing here reads a database
or calls a model, and every function is a pure function of its arguments.

The rules are these. A field holds at most three hypotheses, each under 240 characters.
A condition is kept only when its words appear in the card or the answer.
A global statement names no project, and a bare yes creates no principle.
An answer given after a reveal with no draft is marked possibly influenced.
"""

import re

from cosa.agents.answer_meaning.rules import is_cancelled
from cosa.agents.prediction_engine.ask_family import PROJECT_PATTERN, UNKNOWN_PROJECT
from cosa.agents.prediction_engine.episode_view import card_text as episode_card_text
from cosa.agents.prediction_engine.exposure import revealed_before_answer
from cosa.agents.prediction_engine.history_derive import attribution_tier
from cosa.agents.prediction_engine.principle_status import UNINFORMATIVE
from cosa.utils.iso_timestamp import aware_moment
from cosa.utils.notification_utils import parse_field_selections

MAX_HYPOTHESES   = 3
MAX_STATEMENT    = 240
UNKNOWN          = "unknown"
RELATIONS        = ( "supports", "contradicts", "refines" )
KINDS            = ( "decision", "ask_form" )
GLOBAL_SCOPE     = "global"
PROJECT_SCOPE    = "project:"
WHOLE_ANSWER_KEY = "$answer"


def card_text( episode ):
    """
    Gather the text of the card that a condition may be grounded in.

    Requires:
        - episode is an episode_view result

    Ensures:
        - returns the title, the abstract, each field prompt and each option label, one per line
        - a missing title or abstract adds nothing
    """
    return episode_card_text( episode, include_options=True )


OWNER_SOURCE = "ui"

# The prompts a machine repeats word for word. Rick ruled on 14 Dec (row 9e69ec44) that an old answer with no recorded answerer
# counts as his, but not an answer to one of these. Each pattern is one wording, searched in the message, ignoring case.
REPEATED_PROMPTS = {
    "stop_hook_anything_else"   : ( r"is there anything else you(?: want|'d like) me to do\?", ),
    "respin_at_context_ceiling" : ( r"at their context ceiling\. re-spin", r"at your context ceiling\. self-re-spin", r"crossed my own context ceiling\. re-spin me" ),
    "promote_from_holding_area" : ( r"wants to promote a row out of the holding area\. allow it\?", ),
    "job_confirm_or_review_gate": ( r"here's what i have for your .{1,60} job\. does this look right\?",
                                    r"how does this narrative arc look for your presentation\?", r"how does this slide outline look\?",
                                    r"how does the elaborated content look\?", r"visuals rendered\. approve\?",
                                    r"podcast script is ready\. how would you like to proceed\?",
                                    r"how would you like to proceed with the .{1,40} script\?" ),
}


def repeated_prompt_family( message ):
    """
    Name the repeated-prompt family a message belongs to.

    Requires:
        - message is a string or None

    Ensures:
        - returns the first family of REPEATED_PROMPTS with a pattern found in the message, ignoring case
        - returns None when no pattern is found, or message is None
    """
    for family, patterns in REPEATED_PROMPTS.items():
        if any( re.search( pattern, message or "", re.IGNORECASE ) for pattern in patterns ): return family
    return None


def owners_own_answer( row, actorless_ui=False ):
    """
    Say whether the stored answer is the owner's own word, from their own screen.

    Requires:
        - row is an answered Notification
        - actorless_ui is the state of the actor-less answers switch

    Ensures:
        - returns True when the answering user is the recipient and the source is the screen
        - with actorless_ui on, also returns True for a screen answer that names no user, unless its message is a repeated prompt or the
          answer is cancelled (is_cancelled), which holds no words
        - a timeout default, a proxy answer and another account's answer are False either way
        - with actorless_ui off, an answer with no user is False
    """
    value = row.response_value
    if not isinstance( value, dict ) or value.get( "source" ) != OWNER_SOURCE: return False
    tier  = attribution_tier( { "recipient_id": str( row.recipient_id ), "response_value": value } )
    if tier == "recipient": return True
    if not actorless_ui or tier != "unknown_actor" or repeated_prompt_family( row.message ) is not None: return False
    typed = value.get( "value" )
    return not ( isinstance( typed, str ) and is_cancelled( typed ) )


def project_names( sender_ids ):
    """
    List the project names that appear in a set of sender ids.

    Requires:
        - sender_ids is an iterable of sender id strings or None

    Ensures:
        - returns a sorted list of lower-case project names, the text between "@" and the next dot
        - an id with no project part adds nothing, and the unknown label is never listed
    """
    names = set()
    for sender in sender_ids:
        match = PROJECT_PATTERN.search( sender or "" )
        if match and match.group( 1 ) != UNKNOWN_PROJECT: names.add( match.group( 1 ).lower() )
    return sorted( names )


def field_answers( answer ):
    """
    Split a decoded answer into one entry per field.

    Requires:
        - answer is the first value derive_answer returns

    Ensures:
        - returns [ { "field_key", "text", "bare_yes" } ] in the order answered
        - a yes or no answer and a free-text answer are one entry under the whole-answer key
        - a field answer is one entry per header; its text is the picks joined, or the submitted text
        - bare_yes is True only for a yes with no qualifier
        - an answer that is none or unread gives []

    Raises:
        - ValueError if a card header is literally the whole-answer key, since its entry could not be told from a whole answer
    """
    kind = answer[ "kind" ]
    if kind == "stance":
        qualifier = answer[ "qualifier" ]
        text      = answer[ "stance" ] if not qualifier else f"{answer[ 'stance' ]} {qualifier}"
        return [ { "field_key": WHOLE_ANSWER_KEY, "text": text, "bare_yes": answer[ "stance" ] == "yes" and not qualifier } ]
    if kind == "text":
        return [ { "field_key": WHOLE_ANSWER_KEY, "text": answer[ "text" ] or "", "bare_yes": False } ]
    if kind == "fields":
        entries = []
        for header, record in answer[ "fields" ].items():
            if header == WHOLE_ANSWER_KEY: raise ValueError( f"card header {header!r} is reserved for the whole answer" )
            text = ", ".join( str( pick ) for pick in record[ "selected" ] ) or record[ "text" ] or ""
            entries.append( { "field_key": header, "text": text, "bare_yes": record.get( "stance" ) == "yes" and not record.get( "qualifier" ) } )
        return entries
    return []


def unread_entries( answer, response_type ):
    """
    Turn a yes or no text the answer reader could not recognise into one entry for the writer.

    Requires:
        - answer is the first value derive_answer returns
        - response_type is the notification's response type

    Ensures:
        - returns [ { "field_key", "text", "bare_yes", "unread_stance" } ] with the raw text, the whole-answer key, bare_yes False and unread_stance True
          for an unread yes or no answer that holds non-blank text
        - any other answer, a blank text and an unread card answer give []
    """
    text = answer.get( "text" )
    if answer[ "kind" ] != "unread" or response_type != "yes_no" or not isinstance( text, str ) or not text.strip(): return []
    return [ { "field_key": WHOLE_ANSWER_KEY, "text": text, "bare_yes": False, "unread_stance": True } ]


def drafted_text( draft, field_key ):
    """
    Read the text of the draft for one field, from the shape the seen route stores.

    Requires:
        - draft is None, or a dict { "value": ... } as the seen route stores it
        - a whole-answer draft holds its text as a string under value
        - a card draft holds the card's answers map, as the answer door stores it: a JSON string or a dict under value

    Ensures:
        - returns the draft text for the field, or None when there is no draft or none for this field
        - a blank draft counts as no draft
        - a card field's text is its picks joined, or its submitted text
        - it does not use exposure.decode_answer_fields, which drops a yes or no comment and sorts picks, while this keeps both

    Raises:
        - ValueError when the draft is not None and cannot be read in that shape, so a changed shape is never skipped
    """
    if draft is None: return None
    if not isinstance( draft, dict ) or "value" not in draft: raise ValueError( f"draft at reveal is not in the stored shape {{ 'value': ... }}: {draft!r}" )
    value = draft[ "value" ]
    if value is None or value == "": return None
    if field_key == WHOLE_ANSWER_KEY:
        if not isinstance( value, str ): raise ValueError( f"a whole-answer draft must be text, got {value!r}" )
        return value
    fields = parse_field_selections( value if isinstance( value, dict ) else draft )
    if fields is None: raise ValueError( f"draft at reveal holds no readable answers map: {draft!r}" )
    record = fields.get( field_key )
    return None if record is None else ( ", ".join( str( pick ) for pick in record[ "selected" ] ) or record[ "text" ] or None )


def unaided_answer( final_text, draft, field_key, revealed_at, answered_at ):
    """
    Choose the text the extractor reads for a field, and whether it may be influenced.

    Requires:
        - final_text is the submitted text of the field
        - draft is None or in the shape drafted_text reads
        - revealed_at and answered_at are ISO strings, datetimes or None

    Ensures:
        - returns ( text, possibly_influenced )
        - with a draft for the field, returns the draft and False
        - with no draft, returns the final text; it is marked possibly influenced only when revealed_before_answer says so
          (the shared rule in exposure.py), so a reveal at the answer time or later counts as unaided

    Raises:
        - ValueError as drafted_text does
    """
    drafted = drafted_text( draft, field_key )
    if drafted:
        return drafted, False
    return final_text, revealed_before_answer( aware_moment( revealed_at ), aware_moment( answered_at ) )


def ground_condition( condition, grounding_text ):
    """
    Keep a condition only when its text appears in the card or the answer.

    Requires:
        - condition is a string or None
        - grounding_text is the card text and the answer text joined

    Ensures:
        - returns the condition when it is non-blank and its case-folded text occurs in the case-folded grounding text
        - returns the unknown label for a blank, missing or ungrounded condition
    """
    if condition and condition.strip() and condition.strip().casefold() in grounding_text.casefold(): return condition.strip()
    return UNKNOWN


def _names_project( statement, projects ):
    """
    Say whether a statement names any of the given projects as a whole word.

    Requires:
        - statement is a string and projects a list of lower-case names

    Ensures:
        - returns True when a project name occurs in the statement as a whole word, ignoring case
    """
    return any( re.search( rf"(?<![\w-]){re.escape( name )}(?![\w-])", statement, re.IGNORECASE ) for name in projects )


def check_hypothesis( hypothesis, grounding_text, projects, source_dedup=False ):
    """
    Check one hypothesis and return it cleaned, or the reason it is rejected.

    Requires:
        - hypothesis is a dict from the model's output
        - projects is the list project_names returns for the owner's asks
        - source_dedup is the source dedup switch's state; off is the behaviour before it existed

    Ensures:
        - returns ( cleaned, None ) or ( None, reason )
        - rejects a missing, blank or non-string statement, and a statement of 240 characters or more
        - scope is the global scope or the project scope of a listed project; any other scope is rejected
        - a global statement that names a listed project is rejected; a statement scoped to that project may name it
        - cleaned holds statement, rationale (string or None), scope, condition grounded as ground_condition does,
          and grounded_in as given or None
        - with source_dedup on, a hypothesis the model marks standing_instruction true must carry a standing_quote: a non-blank string whose case-folded
          text occurs in the grounding text; otherwise it is rejected (standing_instruction_without_quote)
        - with source_dedup on, a marked hypothesis's cleaned form also holds standing_quote, stripped; an unmarked one holds none, so an inferred refusal stores no quote
        - with source_dedup off, standing_instruction and standing_quote are ignored and cleaned has no standing_quote
    """
    statement = hypothesis.get( "statement" )
    if not isinstance( statement, str ) or not statement.strip(): return None, "statement_missing"
    statement = statement.strip()
    if len( statement ) >= MAX_STATEMENT: return None, "statement_too_long"
    scope = hypothesis.get( "scope", GLOBAL_SCOPE )
    if scope != GLOBAL_SCOPE and not ( isinstance( scope, str ) and scope.startswith( PROJECT_SCOPE ) and scope[ len( PROJECT_SCOPE ): ] in projects ):
        return None, "scope_unknown"
    if scope == GLOBAL_SCOPE and _names_project( statement, projects ): return None, "global_statement_names_project"
    rationale = hypothesis.get( "rationale" )
    cleaned   = { "statement": statement, "rationale": rationale if isinstance( rationale, str ) else None, "scope": scope,
                  "condition": ground_condition( hypothesis.get( "condition" ), grounding_text ), "grounded_in": hypothesis.get( "grounded_in" ) }
    if source_dedup and hypothesis.get( "standing_instruction" ) is True:
        quote = hypothesis.get( "standing_quote" )
        if not isinstance( quote, str ) or not quote.strip() or quote.strip().casefold() not in grounding_text.casefold(): return None, "standing_instruction_without_quote"
        cleaned[ "standing_quote" ] = quote.strip()
    return cleaned, None


def _check_relation( relation, principle_id, field_result, bare_yes, bare_yes_relations, uninformative ):
    """
    Check one relation word the model gave for one shown principle.

    Requires:
        - principle_id is a principle the model was shown
        - field_result is the model's dict for the field; uninformative relations read its "antecedents" map

    Ensures:
        - returns ( relation, antecedent, None ) when kept, or ( None, None, reason ) when dropped
        - the word uninformative is known only with its switch on; it needs a bare yes, and a quote of the antecedent
          with the statement that the card lacks it, else it is dropped (uninformative_only_bare_yes, uninformative_without_quote)
        - any word outside the known ones is dropped as relation_unknown
        - a bare yes keeps only supports, unless the bare yes relations switch is on
    """
    if relation == UNINFORMATIVE and uninformative:
        if not bare_yes: return None, None, "uninformative_only_bare_yes"
        given    = field_result.get( "antecedents" )
        record   = given.get( principle_id ) if isinstance( given, dict ) else None
        quote    = record.get( "quote" ) if isinstance( record, dict ) else None
        if not isinstance( quote, str ) or not quote.strip() or record.get( "card_lacks_it" ) is not True: return None, None, "uninformative_without_quote"
        return relation, quote.strip(), None
    if relation not in RELATIONS: return None, None, "relation_unknown"
    if bare_yes and relation != "supports" and not bare_yes_relations: return None, None, "bare_yes_only_supports"
    return relation, None, None


def check_field( field_result, grounding_text, projects, bare_yes, neighbour_ids, bare_yes_relations=False, uninformative=False, source_dedup=False ):
    """
    Check the model's result for one field.

    Requires:
        - field_result is a dict with optional kind, dimension, hypotheses (a list), relations (a dict of principle id to relation)
          and antecedents (a dict of principle id to { "quote", "card_lacks_it" })
        - neighbour_ids is the set of principle ids the model was shown
        - bare_yes_relations, uninformative and source_dedup are the three switches' states; all off is the behaviour before they existed

    Ensures:
        - returns { "kind", "dimension", "hypotheses", "relations", "antecedents", "rejected" }
        - more than three hypotheses rejects every hypothesis of the field, with the reason too_many_hypotheses
        - a bare yes keeps no hypothesis (reason bare_yes_creates_none) and keeps only supports relations,
          or also contradicts and refines when bare_yes_relations is on
        - with uninformative on, a bare yes may name a principle uninformative; the relation is kept only with the antecedent quote,
          and antecedents maps that principle id to the quote
        - with source_dedup on, a hypothesis marked a standing instruction keeps its quote (check_hypothesis); one marked without a quote is rejected
        - a relation to a principle the model was not shown, or with an unknown relation word, is dropped and listed in rejected
        - a kind outside the two allowed, or a blank dimension, rejects the whole field: no hypothesis and no relation is kept
        - rejected is a list of { "what", "reason" }; nothing is dropped without an entry
    """
    rejected   = []
    kind       = field_result.get( "kind" )
    dimension  = field_result.get( "dimension" )
    raw        = field_result.get( "hypotheses" )
    raw        = raw if isinstance( raw, list ) else []
    hypotheses = []
    if kind not in KINDS or not isinstance( dimension, str ) or not dimension.strip():
        rejected.append( { "what": "field", "reason": "kind_or_dimension_invalid" } )
    elif len( raw ) > MAX_HYPOTHESES:
        rejected.append( { "what": "hypotheses", "reason": "too_many_hypotheses" } )
    elif bare_yes:
        if raw: rejected.append( { "what": "hypotheses", "reason": "bare_yes_creates_none" } )
    else:
        for index, hypothesis in enumerate( raw ):
            cleaned, reason = check_hypothesis( hypothesis, grounding_text, projects, source_dedup ) if isinstance( hypothesis, dict ) else ( None, "hypothesis_not_an_object" )
            if cleaned is None: rejected.append( { "what": f"hypothesis {index}", "reason": reason } )
            else: hypotheses.append( cleaned )
    relations   = {}
    antecedents = {}
    given       = field_result.get( "relations" )
    if rejected and rejected[ 0 ][ "reason" ] == "kind_or_dimension_invalid": given = None
    for principle_id, relation in ( given.items() if isinstance( given, dict ) else [] ):
        if principle_id not in neighbour_ids:
            rejected.append( { "what": f"relation {principle_id}", "reason": "principle_not_shown" } )
            continue
        kept, quote, reason = _check_relation( relation, principle_id, field_result, bare_yes, bare_yes_relations, uninformative )
        if reason is not None: rejected.append( { "what": f"relation {principle_id}", "reason": reason } )
        else:
            relations[ principle_id ] = kept
            if quote is not None: antecedents[ principle_id ] = quote
    return { "kind": kind, "dimension": dimension.strip() if isinstance( dimension, str ) else None, "hypotheses": hypotheses,
             "relations": relations, "antecedents": antecedents, "rejected": rejected }
