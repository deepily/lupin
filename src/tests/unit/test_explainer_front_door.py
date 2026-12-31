"""An explainer request at the front door: matched by phrase, asked on cards, never routed."""

import json
import types

import pytest

from cosa.rest.v2 import explainer_phrases as ep
from cosa.rest.v2 import flow as flow_mod
from cosa.rest.v2.explainer_front_door import ExplainerCards
from tests.unit.test_v2_flow import ( FakeAgent, FakeCache, FakeExecutor, FakeExpeditor, FakePending, FakeRouter,
                                      _make_flow, _RecordingAgenticFactory )

CTX = dict( user_id="u1", user_email="rick@example.com", session_id="s1", websocket_id="w1" )


class Confirmer:
    """Answers each card from a list and keeps the requests."""

    def __init__( self, *answers ):
        self.answers, self.requests = list( answers ), []

    def __call__( self, request ):
        self.requests.append( request )
        answer = self.answers.pop( 0 )
        if isinstance( answer, Exception ): raise answer
        status = "expired" if answer is None else "responded"
        return types.SimpleNamespace( status=status, response_value=answer )


@pytest.fixture( autouse=True )
def account( monkeypatch ):
    """The speaker's account, an admin person unless a test changes its roles."""
    from cosa.rest import user_service
    held = { "roles": [ "admin" ] }
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: held )
    return held


def test_a_card_answer_is_read_bare_or_from_an_answers_object():
    for answer in ( ep.KIND_VIDEO, json.dumps( { "answers": { "kind": ep.KIND_VIDEO } } ) ):
        confirmer = Confirmer( f" {answer} " )
        assert ExplainerCards( confirmer, "rick@example.com" ).choose( ep.KIND_QUESTION, ep.KIND_OPTIONS ) == ep.KIND_VIDEO
    card = confirmer.requests[ 0 ].response_options[ "questions" ][ 0 ]
    assert [ o[ "label" ] for o in card[ "options" ] ] == list( ep.KIND_OPTIONS )


@pytest.mark.parametrize( "answer", [ None, "", RuntimeError( "down" ), "{not json", "{\"answers\": 3}" ] )
def test_no_usable_answer_is_none( answer ):
    assert ExplainerCards( Confirmer( answer ), "rick@example.com" ).choose( ep.KIND_QUESTION, ep.KIND_OPTIONS ) is None


def test_the_topic_card_returns_the_words():
    confirmer = Confirmer( " holds " )
    assert ExplainerCards( confirmer, "rick@example.com" ).ask_topic( ep.TOPIC_QUESTION ) == "holds"
    assert confirmer.requests[ 0 ].message == ep.TOPIC_QUESTION


class Flow( flow_mod.AskFlow ):
    """The real ask(), with the doors behind it recorded and the router forbidden."""

    def __init__( self, confirmer, tmp_path ):
        router = types.SimpleNamespace( route=self._route )
        super().__init__( None, router, None, None, None, crud_enabled=False, confirmer=confirmer,
                          notifier=lambda request: None, trace_dir=str( tmp_path ) )
        self.routed, self.started = [], []

    def _route( self, question ):
        self.routed.append( question )
        raise LookupError( "routed" )

    def _submit_agentic( self, trace, spec, command, args, question, ctx, *rest ):
        self.started.append( ( command, args ) )
        return { "status": "waiting" }

    def _ask_agentic( self, trace, spec, command, raw_args, question, ctx, interactive ):
        self.started.append( ( command, raw_args ) )
        return { "status": "parked" }


def test_a_full_request_starts_the_video_job_without_the_router( tmp_path ):
    flow = Flow( Confirmer(), tmp_path )
    flow.ask( "make me a video process explainer about the cascaded review", **CTX )
    assert flow.started == [ ( flow_mod.VIDEO_EXPLAINER_COMMAND, { "topic": "the cascaded review" } ) ]
    assert flow.routed == [] and flow.confirmer.requests == []


def test_a_bare_explainer_asks_both_cards( tmp_path ):
    flow = Flow( Confirmer( ep.KIND_VIDEO, "holds" ), tmp_path )
    flow.ask( "explainer", **CTX )
    assert flow.started == [ ( flow_mod.VIDEO_EXPLAINER_COMMAND, { "topic": "holds" } ) ]
    assert len( flow.confirmer.requests ) == 2


@pytest.mark.parametrize( "question,raw_args", [
    ( 'make me an explainer about the "holds" file', 'script_type="explainer" topic="the holds file"' ),
    ( "explainer",                                   'script_type="explainer"' ),
] )
def test_choosing_the_podcast_goes_to_the_podcast_generator( tmp_path, question, raw_args ):
    flow = Flow( Confirmer( ep.KIND_PODCAST ), tmp_path )
    flow.ask( question, **CTX )
    assert flow.started == [ ( flow_mod.PODCAST_COMMAND, raw_args ) ]


def test_silence_starts_nothing( tmp_path ):
    flow   = Flow( Confirmer( None ), tmp_path )
    result = flow.ask( "explainer", speak=False, **CTX )
    assert ( result[ "status" ], result[ "route_reason" ], result[ "answer" ] ) == ( "rejected", "explainer_not_started", "Okay, nothing was started." )
    assert flow.started == [] and flow.routed == []


@pytest.mark.parametrize( "question,asked", [ ( "explainer", ep.KIND_QUESTION ), ( "make me a video process explainer", ep.TOPIC_QUESTION ) ] )
def test_with_nobody_to_ask_the_question_is_returned( tmp_path, question, asked ):
    flow   = Flow( Confirmer(), tmp_path )
    result = flow.ask( question, interactive=False, speak=False, **CTX )
    assert ( result[ "status" ], result[ "answer" ] ) == ( "needs_input", asked )
    assert flow.started == [] and flow.confirmer.requests == []


def test_with_nobody_to_ask_a_full_request_still_starts( tmp_path ):
    flow = Flow( Confirmer(), tmp_path )
    flow.ask( "make me a video process explainer about holds", interactive=False, **CTX )
    assert flow.started == [ ( flow_mod.VIDEO_EXPLAINER_COMMAND, { "topic": "holds" } ) ]


def test_another_request_still_reaches_the_router( tmp_path ):
    flow = Flow( Confirmer(), tmp_path )
    with pytest.raises( LookupError, match="routed" ):
        flow.ask( "make an explainer podcast about holds", **CTX )
    assert flow.routed == [ "make an explainer podcast about holds" ]


def test_the_real_submit_path_builds_the_video_job( tmp_path ):
    """The flow's own submit code runs, with the registry's entry; its collaborators are faked."""
    factory = _RecordingAgenticFactory( FakeAgent( routing_command=flow_mod.VIDEO_EXPLAINER_COMMAND ) )
    flow    = _make_flow( tmp_path, FakeCache(), FakeRouter(), FakeExpeditor(), FakeExecutor(), FakePending(),
                          lambda request: None, agentic_factory=factory )
    result  = flow.ask( "make me a video process explainer about holds", **CTX )
    assert [ ( c[ "command" ], c[ "args_dict" ] ) for c in factory.calls ] == [ ( flow_mod.VIDEO_EXPLAINER_COMMAND, { "topic": "holds" } ) ]
    assert result[ "command" ] == flow_mod.VIDEO_EXPLAINER_COMMAND and result[ "status" ] != "failed"


@pytest.mark.parametrize( "question", [ "explainer", "make me a video process explainer", "make me a video process explainer about holds" ] )
def test_a_non_admin_is_refused_before_any_card( tmp_path, account, question ):
    account[ "roles" ] = [ "user" ]
    confirmer = Confirmer( "ok" )
    flow      = _make_flow( tmp_path, FakeCache(), FakeRouter(), FakeExpeditor(), FakeExecutor(), FakePending(), confirmer )
    result    = flow.ask( question, **CTX )
    assert result[ "status" ] == "rejected"
    assert [ r.message for r in confirmer.requests ] == [ result[ "answer" ] ]   # the spoken refusal, no card
    assert result[ "answer" ].startswith( "Only an admin" )


def test_a_second_request_is_refused_while_a_session_runs( tmp_path ):
    from cosa.agents.video_explainer import job as job_mod
    confirmer = Confirmer( "ok" )
    flow      = _make_flow( tmp_path, FakeCache(), FakeRouter(), FakeExpeditor(), FakeExecutor(), FakePending(), confirmer )
    with job_mod._SESSION:
        result = flow.ask( "explainer", **CTX )
    assert [ r.message for r in confirmer.requests ] == [ job_mod.BUSY ] and result[ "answer" ] == job_mod.BUSY
