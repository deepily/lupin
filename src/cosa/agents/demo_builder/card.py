"""The clarification card: building its questions and reading its answers."""

import re
from dataclasses import dataclass

from cosa.agents.demo_builder.config import LONGEST

NOTHING_TO_ADD = "Nothing to add"
SUGGEST_OTHERS = "Suggest other ideas"
NONE_OF_THESE  = "None of these"
KEEP           = "Keep"
EXTRAS         = "Extras"
AUDIENCE       = "Audience"
LENGTH         = "Length"
ADD            = "Add"
CLOCK_RE       = re.compile( r"(\d+):([0-5]\d)" )
DURATION_RE    = re.compile( r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m)(?![a-z])" )
ONLY_LENGTH_RE = re.compile( rf"(?:(?:about|around|roughly)\s+)?(?:{CLOCK_RE.pattern}|{DURATION_RE.pattern}(?:[\s,]*(?:and\s+)?{DURATION_RE.pattern})*)\.?" )
LONGEST_TEXT   = 200
MAX_LENGTHS    = 20


@dataclass
class Answers:
    """What Rick chose on the card."""

    kept_facets  : list
    kept_extras  : list
    audience     : str
    length_secs  : int
    added        : str

    @property
    def added_something( self ):
        """True when Rick wrote something in, or asked for other ideas."""
        return bool( self.added )


def length_label( seconds ):
    """
    The card's name for a length target.

    Ensures:
        - returns "N seconds" under two minutes and "N minutes" from two, "1 minute" for sixty seconds
    """
    if seconds == 60: return "1 minute"
    if seconds % 60 == 0 and seconds >= 120: return f"{seconds // 60} minutes"
    return f"{seconds} seconds"


def length_seconds( text ):
    """
    Read a length picked from the card or written in by hand.

    Ensures:
        - returns whole seconds for text such as "90 seconds", "1.5 min", "1 minute 30 seconds" or "1:30"
        - returns None when the text names no length above zero, one over an hour, or is longer than 200 characters
        - returns None when a number in it has no unit, such as "1 minute 30", rather than guess
    """
    lowered = str( text or "" ).strip().lower()
    if len( lowered ) > LONGEST_TEXT: return None
    clock   = CLOCK_RE.fullmatch( lowered )
    if clock: seconds = int( clock[ 1 ] ) * 60 + int( clock[ 2 ] )
    elif re.search( r"\d", DURATION_RE.sub( "", lowered ) ): return None
    else: seconds = int( sum( float( number ) * ( 60 if unit.startswith( "m" ) else 1 ) for number, unit in DURATION_RE.findall( lowered ) ) )
    return seconds if 0 < seconds <= LONGEST else None


def _tick_question( header, question, items ):
    """One tick-any question offering items, with a last option that declines them all."""
    options = [ { "label": item.name, "description": item.shows } for item in items ]
    options.append( { "label": NONE_OF_THESE, "description": "Leave all of them out." } )
    return { "header": header, "question": question, "multiSelect": True, "options": options }


def build_card( understanding, config, round_number, kept=(), added="", length=None ):
    """
    Build the one clarification card.

    Requires:
        - understanding has at least one facet
        - round_number counts from 1
        - kept, added and length are what the last round's card gave, empty or None for the first

    Ensures:
        - returns ( questions, abstract ) for present_choices
        - the questions are, in order: facets to keep, extras (only when there are some), audience, length, free text
        - the free text question is left out of the last round, which has no round after it to act on the answer
        - a length he wrote in last round is offered first
        - every question has at least two options, because the notification model refuses fewer
        - the abstract says which round this is, what was understood, and what the last round kept and added

    Raises:
        - ValueError when the config offers fewer than two audiences or lengths
    """
    questions = [ _tick_question( KEEP, "Which of these should the demo show? Tick the ones to keep.", understanding.facets ) ]
    if understanding.extras:
        questions.append( _tick_question( EXTRAS, "Any of these extras worth adding?", understanding.extras ) )
    questions.append( {
        "header"      : AUDIENCE,
        "question"    : "Who is the demo for?",
        "multiSelect" : False,
        "options"     : [ { "label": name, "description": f"Written for {name}." } for name in config.audience_list() ],
    } )
    lengths = config.length_list()
    if length and length not in lengths: lengths = [ length, *lengths ][ :MAX_LENGTHS ]
    questions.append( {
        "header"      : LENGTH,
        "question"    : "How long should it run?",
        "multiSelect" : False,
        "options"     : [ { "label": length_label( secs ), "description": f"About {secs} seconds of video." } for secs in lengths ],
    } )
    if round_number < config.max_card_rounds:
        questions.append( {
            "header"      : ADD,
            "question"    : "Anything else to show or leave out? Write it in under Other.",
            "multiSelect" : False,
            "options"     : [
                { "label": NOTHING_TO_ADD, "description": "Go with the choices above." },
                { "label": SUGGEST_OTHERS, "description": "Send a second card with different facets and extras." },
            ],
        } )
    lines = [ f"**Round {round_number}.** {understanding.summary}".strip() ]
    if kept:  lines.append( f"You kept: {'; '.join( kept )}. Tick them again to keep them." )
    if added: lines.append( f"You added: {added}" )
    return questions, "\n\n".join( lines )


def _picked( answers, header, items ):
    """
    Split one tick-any answer into the offered names and the text written in.

    Ensures:
        - returns ( names, written ): the ticked names in the order items lists them, without repeats, and any other text
        - the "None of these" option is neither
        - a missing header, or an answer that is not a list, gives two empty lists
    """
    value = answers.get( header )
    if not isinstance( value, list ): return [ ], [ ]
    allowed = [ item.name for item in items ]
    written = [ str( entry ).strip() for entry in value if entry not in allowed and entry != NONE_OF_THESE ]
    return [ name for name in allowed if name in value ], [ text for text in written if text ]


def read_answers( answers, understanding, config ):
    """
    Read the card's answers.

    Requires:
        - answers is the answers map present_choices returned, keyed by header
        - understanding and config are the ones the card was built from

    Ensures:
        - kept_facets and kept_extras name the ticked ones, in card order; both may be empty
        - audience is the pick, or whatever was written in
        - length_secs is the length picked or written in
        - a length that cannot be read becomes the first one offered, and added says what was written
        - words written beside a length are kept in added too
        - added joins everything else written in, under any question but the audience, or is "" for nothing to add

    Raises:
        - RuntimeError when the answers do not hold the facets question, so they are not this card's
    """
    if KEEP not in answers: raise RuntimeError( "the card's answers could not be read" )
    kept_facets, facets_written = _picked( answers, KEEP, understanding.facets )
    kept_extras, extras_written = _picked( answers, EXTRAS, understanding.extras )
    added    = facets_written + extras_written
    length   = length_seconds( answers.get( LENGTH ) )
    if length is None or not ONLY_LENGTH_RE.fullmatch( str( answers[ LENGTH ] ).strip().lower() ): added.append( f"length: {answers.get( LENGTH )}" )
    audience = str( answers.get( AUDIENCE ) or "" ).strip() or config.audience_list()[ 0 ]
    more     = str( answers.get( ADD ) or "" ).strip()
    if more == SUGGEST_OTHERS: added.append( "suggest different facets and extras" )
    elif more and more != NOTHING_TO_ADD: added.append( more )
    return Answers( kept_facets=kept_facets, kept_extras=kept_extras, audience=audience, length_secs=length or config.length_list()[ 0 ], added="; ".join( added ) )
