"""
Which spoken requests start a video process explainer, and what Lupin asks first.

Every phrase is in the tables below, so a change of wording is a change to one table. Nothing calls
this module yet: how a start reaches a Claude session is not decided.
"""

import re
from dataclasses import dataclass
from typing import Callable, Optional

START        = "start"               # a video process explainer was asked for
ASK_KIND     = "ask_kind"            # an explainer was asked for, and it is not clear which kind
PASS_THROUGH = "pass_through"        # not ours: the voice router handles it as before
PODCAST      = "explainer_podcast"   # the answer to "which kind" was the podcast
NOTHING      = "nothing"             # a question went unanswered or was declined

# ── The phrase tables ─────────────────────────────────────────────────────────

# What is asked for, and what Lupin does about it.
NOUN_PHRASES = {
    "video process explainer" : START,
    "process explainer video" : START,
    "process explainer"       : ASK_KIND,
    "explainer video"         : ASK_KIND,
    "video explainer"         : ASK_KIND,
    "explainer"               : ASK_KIND,
}

# Words that may come before the request.
OPENERS = ( "hey", "okay", "ok", "lupin", "please", "can you", "could you", "would you", "will you" )

# Ways of asking. A request with a topic needs one of these.
REQUEST_VERBS = ( "make me", "make", "create me", "create", "generate me", "generate", "build me", "build",
                  "give me", "i want", "i need", "i'd like", "i would like" )

# Words that may sit between the verb and what is asked for.
FILLERS = ( "a", "an", "another", "new", "quick", "short", "brief" )

# Words that lead into the topic.
TOPIC_WORDS = ( "about", "on", "for", "of", "explaining", "covering" )

# A spoken answer to the topic question that means "stop".
DECLINES = ( "cancel", "never mind", "nevermind", "none", "nothing", "stop", "no" )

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


_REQUEST = re.compile(
    rf"^\W*(?:{_any_of( OPENERS )}\b[\s,]*)*"
    rf"(?P<verb>{_any_of( REQUEST_VERBS )}\s+)?"
    rf"(?:{_any_of( FILLERS )}\s+)*"
    rf"(?P<noun>{_any_of( NOUN_PHRASES )})\b"
    rf"(?:[\s,]+for\s+me\b)?(?:[\s,]+please\b)?"
    rf"(?:[\s,]+{_any_of( TOPIC_WORDS )}\b(?P<topic>.*?))?"
    rf"(?:[\s,]+please)?\W*$",
    re.IGNORECASE | re.DOTALL,
)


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


def classify( utterance ):
    """
    Sort one spoken request by the phrase tables, asking nothing.

    Requires:
        - utterance is a string

    Ensures:
        - returns `START` or `ASK_KIND` only when the whole utterance is a request for a noun in `NOUN_PHRASES`
        - returns `PASS_THROUGH` for everything else, including a topic given without a request verb
        - the topic keeps the speaker's own words, and is None when none was given
    """
    match = _REQUEST.match( utterance )
    if match is None: return Outcome( PASS_THROUGH )
    topic = _clean_topic( match.group( "topic" ) )
    if topic is not None and match.group( "verb" ) is None: return Outcome( PASS_THROUGH )
    noun = " ".join( re.split( r"[\s-]+", match.group( "noun" ).lower() ) )
    return Outcome( NOUN_PHRASES[ noun ], topic )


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
        topic = _clean_topic( ask_topic( TOPIC_QUESTION ) )
        if topic is None or topic.lower() in DECLINES: return Outcome( NOTHING )
    return Outcome( START, topic )
