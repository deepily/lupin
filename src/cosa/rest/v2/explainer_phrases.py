"""
Which spoken requests start a video process explainer, and what Lupin asks first.

The rule: a sentence that asks for an explainer starts the video, asks which kind, or stays a podcast.
It asks when a making verb governs the word explainer, or when the sentence is only the noun and a topic.
A question, a negation, another verb, or a topic word between the verb and explainer leaves the router in charge.
"""

import re
from dataclasses import dataclass
from typing import Callable, Optional

START        = "start"               # a video process explainer was asked for
ASK_KIND     = "ask_kind"            # an explainer was asked for, and it is not clear which kind
PASS_THROUGH = "pass_through"        # not ours: the voice router handles it as before
PODCAST      = "explainer_podcast"   # the answer to "which kind" was the podcast
NOTHING      = "nothing"             # a question went unanswered or was declined

# ── The words of the rule ─────────────────────────────────────────────────────

# Verbs that ask for something to be made.
MAKING_VERBS = r"make|create|generate|build|produce|do|give|want|need|would\s+like|i'd\s+like|draw|put\s+together"

# Words that may stand before a noun phrase said on its own, with no verb.
FILLERS = ( "a", "an", "another", "new", "quick", "short", "brief", "animated" )

# Words that may come before the request and change nothing.
OPENERS = ( "hey", "okay", "ok", "so", "now", "well", "lupin", "please" )

# Words that lead into the topic.
TOPIC_WORDS = ( "about", "on", "for", "of", "regarding", "explaining", "covering", "that covers", "that explains" )

# Between the verb and explainer, these mean the sentence is about something else.
NOT_A_REQUEST = TOPIC_WORDS + ( "to", "you", "podcast", "fix", "redo", "delete", "remove", "open", "show", "watch",
                                "play", "find", "send", "narrate", "review", "check", "update", "edit", "read" )

# A sentence that opens with one of these is a question, not a request.
QUESTION_WORDS = ( "how", "what", "why", "when", "where", "who", "which", "is", "are", "was", "were", "does",
                   "did", "has", "have", "should", "do you" )

# An answer to the topic card that reads as a refusal: a no, or a giving-up verb that names nothing.
_HEDGES  = r"(?:(?:oh|um|uh|well|actually|okay|ok|sorry|lupin|no|nah|nope)\b(?!-)[\s,.!]*)"
_REFUSAL = re.compile(
    rf"^{_HEDGES}*(?:$"
    r"|(?:never\s*mind|nothing|none|neither|not\s+(?:now|sure|really|yet)|i\s+do\s*n[o']?t|i'?m\s+not|do\s*n[o']?t)\b.*"
    r"|(?:thanks|thank\s+you)"
    r"|(?:cancel|stop|forget|skip|drop|scratch|leave|abort|quit)(?:\s+(?:that|it|this|about\s+it|the\s+whole\s+thing))?"
    r"(?:\s+(?:please|thanks|for\s+now))?"
    r")[\s.!?]*$",
    re.IGNORECASE,
)

# ── The two questions ─────────────────────────────────────────────────────────

KIND_QUESTION  = "Which kind of explainer?"
KIND_VIDEO     = "Video process explainer"
KIND_PODCAST   = "Explainer podcast"
KIND_NEITHER   = "Neither"
KIND_OPTIONS   = ( KIND_VIDEO, KIND_PODCAST, KIND_NEITHER )
TOPIC_QUESTION = "What should the video explain?"


def _any_of( phrases ):
    """A regex group matching any one phrase, longest first, spaced or hyphenated."""
    ordered = sorted( phrases, key=len, reverse=True )
    return "(?:" + "|".join( r"[\s-]+".join( map( re.escape, p.split() ) ) for p in ordered ) + ")"


def _words( pattern ):
    """A compiled search for `pattern` as whole words, ignoring case."""
    return re.compile( rf"(?<![\w-])(?:{pattern})(?![\w-])", re.IGNORECASE )


_VERB      = _words( MAKING_VERBS )
_NOUN      = _words( r"(?:(?:video|process)[\s-]+){0,2}explainers?(?:[\s-]+videos?)?" )
_BLOCKED   = _words( _any_of( NOT_A_REQUEST ) )
_QUESTION  = re.compile( rf"^(?:{_any_of( QUESTION_WORDS )})\b", re.IGNORECASE )
_NEGATED   = _words( r"not|never|\w+n't" )
_PODCAST   = re.compile( r"^[\s,-]*(?:(?:style|type)[\s-]+)?podcast\b", re.IGNORECASE )
_OPENING   = re.compile( rf"^\W*(?:{_any_of( OPENERS )}\b[\s,.!;:-]*)*", re.IGNORECASE )
_BARE_HEAD = re.compile( rf"^(?:{_any_of( FILLERS )}\s+)*$", re.IGNORECASE )
_COURTESY  = re.compile( r"[\s,]*\b(?:for\s+(?:me|us)|please)\b", re.IGNORECASE )
_TOPIC     = re.compile( rf"^[\s,.;:!?-]*(?:{_any_of( TOPIC_WORDS )})\b(?P<topic>.*)$", re.IGNORECASE | re.DOTALL )


@dataclass( frozen=True )
class Outcome:
    """What to do with an utterance: one of the kinds above, and the topic when one was given."""

    kind  : str
    topic : Optional[ str ] = None


def _clean_topic( text ):
    """The topic without punctuation or a leading topic word, or None when empty."""
    text = re.sub( rf"^\W*(?:{_any_of( TOPIC_WORDS )}\b)?", "", text or "", flags=re.IGNORECASE )
    text = text.strip( " \t\n.,!?;:" )
    return text or None


def _asked_noun( text, noun ):
    """
    Judge one mention of explainer: the outcome it asks for, or None when it asks for nothing.

    Requires:
        - noun is a match of the explainer noun in text

    Ensures:
        - a making verb must govern the noun, or the sentence must be the noun phrase and an optional topic
        - a question, a negation, a podcast, or another verb or topic word before the noun give None
    """
    head  = _COURTESY.sub( "", text[ :noun.start() ] )
    tail  = _COURTESY.sub( "", text[ noun.end(): ] )
    verbs = list( _VERB.finditer( head ) )
    topic = _TOPIC.match( tail )
    if _PODCAST.match( tail ): return None
    if verbs:
        verb = verbs[ -1 ]
        lead = _OPENING.sub( "", re.split( r"[.!?]\s+(?=\S)", head[ :verb.start() ] )[ -1 ] )
        gap  = head[ verb.end(): ]
        if _QUESTION.match( lead or head[ verb.start(): ] ) or _NEGATED.search( lead ): return None
        if _BLOCKED.search( gap ) or re.search( r"[.!?;:]", gap ) or len( gap.split() ) > 6: return None
    else:
        if not _BARE_HEAD.match( _OPENING.sub( "", head ) ): return None
        if topic is None and tail.strip( " \t\n.,!?;:" ):     return None
    said  = " ".join( re.split( r"[\s-]+", noun.group( 0 ).lower() ) ).replace( "explainers", "explainer" ).replace( "videos", "video" )
    kind  = START if said.startswith( ( "video process explainer", "process explainer video" ) ) else ASK_KIND
    return Outcome( kind, _clean_topic( topic.group( "topic" ) ) if topic else None )


def classify( utterance ):
    """
    Sort one spoken request by the rule at the top of this module, asking nothing.

    Requires:
        - utterance is a string

    Ensures:
        - returns `START` only for a request naming video, process and explainer in that order or as
          "process explainer video", and `ASK_KIND` for any other request for an explainer
        - returns `PASS_THROUGH` for everything else
        - the topic keeps the speaker's own words, and is None when none was given
    """
    text = utterance.replace( "\u2019", "'" )
    for noun in _NOUN.finditer( text ):
        outcome = _asked_noun( text, noun )
        if outcome is not None: return outcome
    return Outcome( PASS_THROUGH )


def resolve( utterance, choose: Callable, ask_topic: Callable ):
    """
    Sort one spoken request and ask whatever is missing.

    Requires:
        - utterance is a string
        - choose( question, options ) returns one of the options, or None when nobody answered
        - ask_topic( question ) returns the spoken answer, or None when nobody answered

    Ensures:
        - returns `START` with a topic, `PODCAST`, `PASS_THROUGH` or `NOTHING`
        - asks "which kind" only for `ASK_KIND`, and the topic only for a video with none
        - silence, "Neither", an unknown option and a declining answer all give `NOTHING`
    """
    outcome = classify( utterance )
    if outcome.kind == PASS_THROUGH: return outcome

    if outcome.kind == ASK_KIND:
        choice = choose( KIND_QUESTION, KIND_OPTIONS )
        if choice == KIND_PODCAST: return Outcome( PODCAST, outcome.topic )
        if choice != KIND_VIDEO:   return Outcome( NOTHING )

    topic = outcome.topic
    if topic is None:
        answer = ( ask_topic( TOPIC_QUESTION ) or "" ).replace( "\u2019", "'" ).strip()
        topic  = None if _REFUSAL.match( answer ) else _clean_topic( answer )
        if topic is None: return Outcome( NOTHING )
    return Outcome( START, topic )
