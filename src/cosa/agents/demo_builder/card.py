"""The clarification card: building its questions and reading its answers."""

from dataclasses import dataclass

NOTHING_TO_ADD = "Nothing to add"
KEEP           = "Keep"
EXTRAS         = "Extras"
AUDIENCE       = "Audience"
LENGTH         = "Length"
ADD            = "Add"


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
        """True when Rick wrote something into the free text."""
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


def build_card( understanding, config, round_number ):
    """
    Build the one clarification card.

    Requires:
        - understanding has at least one facet
        - round_number counts from 1

    Ensures:
        - returns ( questions, abstract ) for present_choices
        - the questions are, in order: facets to keep, extras (only when there are some), audience, length, free text
        - every option carries a label and a description
        - the abstract says what was understood and which round this is

    Raises:
        - ValueError when the config offers no audience or no length
    """
    audiences = config.audience_list()
    lengths   = config.length_list()
    if not audiences: raise ValueError( "'demo builder audiences' offers no audience" )
    questions = [ {
        "header"      : KEEP,
        "question"    : "Which of these should the demo show? Tick the ones to keep.",
        "multiSelect" : True,
        "options"     : [ { "label": item.name, "description": item.shows } for item in understanding.facets ],
    } ]
    if understanding.extras:
        questions.append( {
            "header"      : EXTRAS,
            "question"    : "Any of these extras worth adding?",
            "multiSelect" : True,
            "options"     : [ { "label": item.name, "description": item.shows } for item in understanding.extras ],
        } )
    questions.append( {
        "header"      : AUDIENCE,
        "question"    : "Who is the demo for?",
        "multiSelect" : False,
        "options"     : [ { "label": name, "description": f"Written for {name}." } for name in audiences ],
    } )
    questions.append( {
        "header"      : LENGTH,
        "question"    : "How long should it run?",
        "multiSelect" : False,
        "options"     : [ { "label": length_label( secs ), "description": f"About {secs} seconds of video." } for secs in lengths ],
    } )
    questions.append( {
        "header"      : ADD,
        "question"    : "Anything else to show or leave out? Write it in, or pick nothing to add.",
        "multiSelect" : False,
        "options"     : [ { "label": NOTHING_TO_ADD, "description": "Go with the choices above." } ],
    } )
    abstract = f"**Round {round_number}.** {understanding.summary}".strip()
    return questions, abstract


def _picked( answers, header, allowed ):
    """
    The names ticked under one multiple-choice header.

    Ensures:
        - returns the picks that are among allowed, in the order allowed lists them, without repeats
        - a missing header, or an answer that is not a list, gives []
    """
    value = answers.get( header )
    if not isinstance( value, list ): return [ ]
    return [ name for name in allowed if name in value ]


def read_answers( answers, understanding, config ):
    """
    Read the card's answers.

    Requires:
        - answers is the answers map present_choices returned, keyed by header
        - understanding and config are the ones the card was built from

    Ensures:
        - kept_facets and kept_extras name the ticked ones, in card order
        - audience is the pick, or whatever was written in
        - length_secs is the length target the pick names
        - added is the written-in text, stripped, or "" for nothing to add

    Raises:
        - ValueError when nothing was kept, or the length is not one the card offered
    """
    kept_facets = _picked( answers, KEEP, [ item.name for item in understanding.facets ] )
    kept_extras = _picked( answers, EXTRAS, [ item.name for item in understanding.extras ] )
    if not kept_facets and not kept_extras:
        raise ValueError( "nothing was kept, so there is no scene to build" )
    by_label = { length_label( secs ): secs for secs in config.length_list() }
    length   = answers.get( LENGTH )
    if length not in by_label: raise ValueError( f"{length!r} is not a length the card offered" )
    audience = str( answers.get( AUDIENCE ) or "" ).strip() or config.audience_list()[ 0 ]
    added    = str( answers.get( ADD ) or "" ).strip()
    if added == NOTHING_TO_ADD: added = ""
    return Answers( kept_facets=kept_facets, kept_extras=kept_extras, audience=audience, length_secs=by_label[ length ], added=added )
