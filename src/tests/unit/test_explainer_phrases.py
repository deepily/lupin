"""Which spoken requests start a video process explainer, and what Lupin asks first."""

import pytest

from cosa.rest.v2 import explainer_phrases as ep


@pytest.mark.parametrize( "utterance, topic", [
    ( "make me a video process explainer about the cascaded review",   "the cascaded review" ),
    ( "Make me a video process explainer about the Cascaded Review.",  "the Cascaded Review" ),
    ( "create a video process explainer on the job queue",             "the job queue" ),
    ( "generate a video process explainer for the merge gate",         "the merge gate" ),
    ( "build a video-process explainer about re-spins",                "re-spins" ),
    ( "I want a process explainer video about the judge",              "the judge" ),
    ( "Hey Lupin, can you make me a quick video process explainer for me about holds, please?", "holds" ),
    ( "make me a video process explainer explaining how a reap works", "how a reap works" ),
] )
def test_a_request_with_all_three_words_starts( utterance, topic ):
    assert ep.classify( utterance ) == ep.Outcome( ep.START, topic )


@pytest.mark.parametrize( "utterance", [
    "make me a video process explainer",
    "video process explainer",
] )
def test_a_start_without_a_topic( utterance ):
    assert ep.classify( utterance ) == ep.Outcome( ep.START, None )


@pytest.mark.parametrize( "utterance, topic", [
    ( "explainer",                                  None ),
    ( "Explainer.",                                 None ),
    ( "make me an explainer about the queue",       "the queue" ),
    ( "make me a process explainer about the queue", "the queue" ),
    ( "make me an explainer video about the queue", "the queue" ),
    ( "I'd like a video explainer on the queue",    "the queue" ),
] )
def test_an_unclear_kind_asks( utterance, topic ):
    assert ep.classify( utterance ) == ep.Outcome( ep.ASK_KIND, topic )


@pytest.mark.parametrize( "utterance", [
    "make an explainer podcast about the queue",
    "make me an explainer-style podcast of the queue",
    "research the queue and make an explainer podcast",
    "make a status report podcast on the queue",
    "make a presentation about the queue",
    "explain the queue to me",
    "how does the explainer judge work",
    "what is a video process explainer",
    "make a video about the queue",
    "make a demo video",
    "narrate my demo video",
    "redo the explainer video",
    "the process explainer video for the queue is broken",
    "video process explainer about the queue",
    "",
] )
def test_near_misses_go_to_the_router( utterance ):
    assert ep.classify( utterance ) == ep.Outcome( ep.PASS_THROUGH )


def test_every_noun_in_the_table_is_recognised():
    assert len( ep.NOUN_PHRASES ) > 0
    for noun, kind in ep.NOUN_PHRASES.items():
        assert ep.classify( f"make me a {noun} about X" ) == ep.Outcome( kind, "X" ), noun


class Asker:
    """Answers both questions from fixed values and records what was asked."""

    def __init__( self, kind=None, topic=None ):
        self.kind, self.topic, self.asked = kind, topic, []

    def choose( self, question, options ):
        self.asked.append( ( question, options ) )
        return self.kind

    def ask_topic( self, question ):
        self.asked.append( question )
        return self.topic


def _resolve( utterance, asker ):
    return ep.resolve( utterance, asker.choose, asker.ask_topic )


def test_a_full_request_asks_nothing():
    asker = Asker()
    assert _resolve( "make me a video process explainer about holds", asker ) == ep.Outcome( ep.START, "holds" )
    assert asker.asked == []


def test_an_unrelated_request_asks_nothing():
    asker = Asker()
    assert _resolve( "what time is it", asker ) == ep.Outcome( ep.PASS_THROUGH )
    assert asker.asked == []


def test_a_missing_topic_is_asked_for():
    asker = Asker( topic="About the cascaded review." )
    assert _resolve( "make me a video process explainer", asker ) == ep.Outcome( ep.START, "the cascaded review" )
    assert asker.asked == [ ep.TOPIC_QUESTION ]


@pytest.mark.parametrize( "answer", [ None, "", "  ", "never mind", "Cancel." ] )
def test_no_topic_starts_nothing( answer ):
    assert _resolve( "make me a video process explainer", Asker( topic=answer ) ) == ep.Outcome( ep.NOTHING )


def test_choosing_video_then_asks_for_the_topic():
    asker = Asker( kind=ep.KIND_VIDEO, topic="holds" )
    assert _resolve( "explainer", asker ) == ep.Outcome( ep.START, "holds" )
    assert asker.asked == [ ( ep.KIND_QUESTION, ep.KIND_OPTIONS ), ep.TOPIC_QUESTION ]


def test_choosing_video_keeps_a_topic_already_said():
    asker = Asker( kind=ep.KIND_VIDEO )
    assert _resolve( "make me an explainer about holds", asker ) == ep.Outcome( ep.START, "holds" )
    assert asker.asked == [ ( ep.KIND_QUESTION, ep.KIND_OPTIONS ) ]


def test_choosing_podcast():
    asker = Asker( kind=ep.KIND_PODCAST )
    assert _resolve( "make me an explainer about holds", asker ) == ep.Outcome( ep.PODCAST, "holds" )


@pytest.mark.parametrize( "kind", [ None, ep.KIND_NEITHER, "something else" ] )
def test_no_choice_starts_nothing( kind ):
    asker = Asker( kind=kind, topic="holds" )
    assert _resolve( "explainer", asker ) == ep.Outcome( ep.NOTHING )
    assert asker.asked == [ ( ep.KIND_QUESTION, ep.KIND_OPTIONS ) ]
