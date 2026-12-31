"""
The actor-less answers switch: which old screen answers count as the owner's.

With the switch on, an answer with no recorded answerer counts, except one to a repeated prompt.

The wordings below are the ones the run 2 archive holds. A timeout default is skipped with the switch on or off.
An actor-less cancelled answer holds no words and is skipped.
"""
from types import SimpleNamespace

import pytest

import cosa.agents.principle_learner.extractor_job as job_module
from cosa.agents.principle_learner.extractor_prompt import ACTORLESS_KEY, ACTORLESS_TAG, PROMPT_VERSION
from cosa.agents.principle_learner.extractor_rules import REPEATED_PROMPTS, owners_own_answer, repeated_prompt_family
from cosa.rest.postgres_models import PreferenceEvidence
from tests.unit.test_principle_extractor_job import MODEL, Model, _ask, _hyp, _reply, _result, _run, db  # noqa: F401  (db is a fixture)

WORDINGS = [
    ( "stop_hook_anything_else",    "I'm finished \"...Wrapping up\". Is there anything else you want me to do?" ),
    ( "stop_hook_anything_else",    "I've finished the current task. Is there anything else you'd like me to do?" ),
    ( "respin_at_context_ceiling",  "maria is at their context ceiling. Re-spin maria now?" ),
    ( "respin_at_context_ceiling",  "You are at your context ceiling. Self-re-spin (clear + rehydrate) now?" ),
    ( "respin_at_context_ceiling",  "I've crossed my own context ceiling. Re-spin me now, or let me carry through?" ),
    ( "promote_from_holding_area",  "mr radio e97796db wants to promote a row out of the holding area. Allow it?" ),
    ( "job_confirm_or_review_gate", "Here's what I have for your Podcast Generator job. Does this look right?" ),
    ( "job_confirm_or_review_gate", "How does this narrative arc look for your presentation? If you don't respond I'll go on." ),
    ( "job_confirm_or_review_gate", "How does this slide outline look?" ),
    ( "job_confirm_or_review_gate", "How does the elaborated content look?" ),
    ( "job_confirm_or_review_gate", "Gate 4: 14 visuals rendered. Approve?" ),
    ( "job_confirm_or_review_gate", "Podcast script is ready. How would you like to proceed?" ),
    ( "job_confirm_or_review_gate", "How would you like to proceed with the Mexican Spanish script?" ),
]


def _switch( monkeypatch, on ):
    """
    Turn the actor-less switch on or off, and every other switch off.

    Ensures:
        - the job's one flag reader answers for every switch, the version tags included
    """
    monkeypatch.setattr( job_module.PrincipleExtractorJob, "_flag", lambda self, key: on and key == ACTORLESS_KEY )


def _extract( db, **ask ):
    """
    Run the extractor over one planted ask.

    Ensures:
        - returns ( summary status, the prompts the writer was sent )
    """
    model  = Model( _reply( _result( hypotheses=[ _hyp() ] ) ) )
    out, _ = _run( db, _ask( db, **ask ), model )
    return out[ "status" ], model.sent


def test_with_the_switch_on_an_actorless_screen_answer_reaches_the_writer_under_its_own_version( db, monkeypatch ):
    _switch( monkeypatch, True )
    status, sent = _extract( db, answered_by=None )
    assert status == "extracted" and len( sent ) == 1
    assert { row.extractor_version for row in db.query( PreferenceEvidence ) } == { f"{MODEL}:{PROMPT_VERSION}+{ACTORLESS_TAG}" }


def test_with_the_switch_off_an_actorless_answer_is_skipped( db, monkeypatch ):
    _switch( monkeypatch, False )
    assert _extract( db, answered_by=None ) == ( "skipped_not_attributed", [] )


@pytest.mark.parametrize( "ask", [ { "answered_by": None, "source": "timeout_default" }, { "source": "timeout_default" }, { "answered_by": None, "source": "proxy" } ] )
def test_with_the_switch_on_a_timeout_default_and_a_proxy_answer_stay_skipped( db, monkeypatch, ask ):
    _switch( monkeypatch, True )
    assert _extract( db, **ask ) == ( "skipped_not_attributed", [] )


@pytest.mark.parametrize( "family, message", WORDINGS )
def test_with_the_switch_on_a_repeated_prompt_stays_skipped( db, monkeypatch, family, message ):
    _switch( monkeypatch, True )
    assert repeated_prompt_family( message ) == family
    assert _extract( db, answered_by=None, message=message ) == ( "skipped_not_attributed", [] )


def test_the_owners_attributed_answer_to_a_repeated_prompt_still_counts( db, monkeypatch ):
    _switch( monkeypatch, True )
    assert _extract( db, message=WORDINGS[ 0 ][ 1 ] )[ 0 ] == "extracted"


@pytest.mark.parametrize( "message", [ None, "Approve it?", "Should a row sitting in the holding area expire on its own?", "Is the context ceiling too low?" ] )
def test_a_question_that_only_mentions_a_family_is_not_in_it( message ):
    assert repeated_prompt_family( message ) is None


def test_every_wording_has_a_planted_message():
    patterns = sum( len( p ) for p in REPEATED_PROMPTS.values() )
    assert patterns == 12 and { family for family, _ in WORDINGS } == set( REPEATED_PROMPTS )


CANCELLED = [ "[cancelled]", '{"cancelled":true,"answers":{}}' ]


@pytest.mark.parametrize( "on", [ True, False ] )
@pytest.mark.parametrize( "answer", CANCELLED )
def test_an_actorless_cancelled_answer_is_skipped_with_the_switch_on_or_off( db, monkeypatch, on, answer ):
    _switch( monkeypatch, on )
    assert _extract( db, answered_by=None, answer=answer, response_type="open_ended" ) == ( "skipped_not_attributed", [] )


@pytest.mark.parametrize( "on", [ True, False ] )
def test_the_owners_attributed_cancelled_answer_is_judged_as_before_under_either_switch_state( on ):
    row = SimpleNamespace( response_value={ "value": "[cancelled]", "source": "ui", "answered_by": { "user_id": "me" } }, recipient_id="me", message="Approve it?" )
    assert owners_own_answer( row, actorless_ui=on ) is True


@pytest.mark.parametrize( "value", [ "[cancelled] but go on", None, { "answers": {} } ] )
def test_an_actorless_answer_that_is_not_exactly_cancelled_is_admitted( value ):
    row = SimpleNamespace( response_value={ "value": value, "source": "ui" }, recipient_id="me", message="Approve it?" )
    assert owners_own_answer( row, actorless_ui=True ) is True
