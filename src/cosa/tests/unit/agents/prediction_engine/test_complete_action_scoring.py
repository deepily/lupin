"""
Unit tests for the complete-action measure and the atom decomposition.

Each plain-code test runs with a judge that fails if it is called, so a pass shows the plain code decided it.
The judge's own part is tested with a canned judge. No test calls a model or touches a database.
"""

import json
import re
import uuid
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

import cosa.utils.util as cu
from cosa.agents.prediction_engine import answer_tagger, prediction_engine
from cosa.agents.prediction_engine.accuracy_comparators import (
    answered_texts,
    batch_card_texts,
    compare_complete_action_multiple_choice,
    compare_complete_action_open_ended,
    compare_complete_action_open_ended_batch,
    compare_complete_action_yes_no,
    compare_multiple_choice,
    compare_open_ended,
    compare_open_ended_batch,
    asked_text,
    compare_yes_no,
    decompose_atoms,
    get_comparator,
)
from cosa.agents.prediction_engine import config as cfg
from cosa.agents.prediction_engine.prediction_engine import PredictionEngine
from cosa.agents.prediction_engine.prediction_result import PredictionResult


def failing_judge( predicted_text, actual_text, asked_text, stance=None ):
    """The transport that fails if called: the plain-code part must not need the judge."""
    raise AssertionError( f"the judge was called with {predicted_text!r} and {actual_text!r}" )


def judge_saying( keeps, invents_nothing ):
    """A canned judge that records its calls and answers as told."""
    calls = []
    def judge( predicted_text, actual_text, asked_text, stance=None ):
        calls.append( ( predicted_text, actual_text ) )
        judge.asked.append( asked_text )
        return { "keeps_every_restriction": keeps, "invents_nothing": invents_nothing }
    judge.calls = calls
    judge.asked = []
    return judge


def asked_card( kind, options=None ):
    """A card as it was put, with a stored answer the judge must never see."""
    return { "response_type": kind, "message": "Shall I go?", "abstract": "why", "options": options, "answer": "stored-answer" }


YES_NO = asked_card( "yes_no" )
OPEN   = asked_card( "open_ended" )
BATCH  = asked_card( "open_ended_batch", { "questions": [ { "header": "Q1", "question": "First?" }, { "header": "Q2", "question": "Second?" } ] } )

CARD = { "questions": [
    { "header": "Approach", "multi_select": False, "options": [ { "label": "Proceed" }, { "label": "Skip" } ] },
    { "header": "Tags",     "multi_select": True,  "options": [ { "label": "A" }, { "label": "B" }, { "label": "C" } ] },
] }


# ---- yes/no: the plain-code part ----------------------------------------------------------------

def test_a_right_stance_with_no_condition_on_either_side_passes_without_the_judge():
    match, detail = compare_complete_action_yes_no( { "value": "yes" }, { "value": "yes" }, judge=failing_judge, card=YES_NO )
    assert match is True and detail[ "conditions_by" ] == "plain_code" and detail[ "plain_code_match" ] is True


def test_a_wrong_stance_fails_without_the_judge():
    match, detail = compare_complete_action_yes_no( { "value": "no" }, { "value": "yes" }, judge=failing_judge, card=YES_NO )
    assert match is False and detail[ "conditions_by" ] == "not_reached" and detail[ "abstained" ] is False


def test_the_same_condition_in_other_case_passes_without_the_judge():
    predicted = { "value": "yes", "qualifier": "Leave the configuration alone " }
    actual    = { "value": "yes [comment: leave the configuration alone]" }
    assert compare_complete_action_yes_no( predicted, actual, judge=failing_judge, card=YES_NO )[ 0 ] is True


def test_an_abstention_is_no_success_and_never_calls_the_judge():
    match, detail = compare_complete_action_yes_no( None, { "value": "yes" }, judge=failing_judge, card=YES_NO )
    assert ( match, detail[ "abstained" ], detail[ "plain_code_match" ] ) == ( False, True, False )


def test_a_forecast_with_no_stance_counts_as_abstained():
    match, detail = compare_complete_action_yes_no( { "value": "maybe" }, { "value": "yes" }, judge=failing_judge, card=YES_NO )
    assert ( match, detail[ "abstained" ] ) == ( False, True )


def test_an_answer_that_is_missing_is_not_scored():
    assert compare_complete_action_yes_no( { "value": "yes" }, None ) == ( None, { "reason": "missing_data" } )


def test_the_stance_only_bridge_still_leaves_an_abstention_out_of_the_total():
    """The bridge leaves an abstained field out of total.

    The new measure charges it as no success.
    """
    predicted = { "answers": { "Tags": [ "A" ] } }
    actual    = { "answers": { "Approach": "Proceed", "Tags": [ "A" ] } }
    _, bridge = compare_multiple_choice( predicted, actual, CARD, per_field=True )
    match, new = compare_complete_action_multiple_choice( predicted, actual, CARD, judge=failing_judge )
    assert ( bridge[ "total" ], bridge[ "abstained" ] ) == ( 1, 1 )
    assert ( match, new[ "fields_total" ], new[ "fields_passed" ], new[ "fields_abstained" ] ) == ( False, 2, 1, 1 )


# ---- yes/no: the judge's part -------------------------------------------------------------------

def test_a_differing_condition_without_a_judge_is_undecided_not_failed():
    match, detail = compare_complete_action_yes_no( { "value": "yes" }, { "value": "yes [comment: leave the configuration alone]" } )
    assert match is None and detail[ "reason" ] == "judge_required" and detail[ "plain_code_match" ] is True


def test_the_judge_decides_a_differing_condition():
    judge = judge_saying( True, True )
    match, detail = compare_complete_action_yes_no( { "value": "yes", "qualifier": "keep the config" }, { "value": "yes [comment: leave the configuration alone]" }, judge=judge, card=YES_NO )
    assert match is True and detail[ "conditions_by" ] == "judge" and judge.calls == [ ( "keep the config", "leave the configuration alone" ) ]


@pytest.mark.parametrize( "keeps, invents_nothing", [ ( False, True ), ( True, False ) ] )
def test_the_judge_must_say_both_things( keeps, invents_nothing ):
    match, _ = compare_complete_action_yes_no( { "value": "yes" }, { "value": "yes [comment: only the old files]" }, judge=judge_saying( keeps, invents_nothing ), card=YES_NO )
    assert match is False


# ---- multiple choice ----------------------------------------------------------------------------

def test_every_field_exact_passes_without_the_judge():
    answers = { "answers": { "Approach": "Proceed", "Tags": [ "A", "B" ] } }
    match, detail = compare_complete_action_multiple_choice( answers, answers, CARD, judge=failing_judge )
    assert match is True and ( detail[ "fields_total" ], detail[ "fields_passed" ] ) == ( 2, 2 )
    assert detail[ "atoms" ][ "precision" ] == 1.0 and detail[ "atoms" ][ "recall" ] == 1.0


def test_one_inexact_field_fails_the_card_and_the_atoms_say_how():
    predicted = { "answers": { "Approach": "Skip", "Tags": [ "A", "C" ] } }
    actual    = { "answers": { "Approach": "Proceed", "Tags": [ "A", "B" ] } }
    match, detail = compare_complete_action_multiple_choice( predicted, actual, CARD, judge=failing_judge )
    atoms = detail[ "atoms" ]
    assert match is False and detail[ "fields_passed" ] == 0
    assert atoms[ "contradictions" ] == [ ( "Approach", "Skip" ) ]
    assert atoms[ "additions" ] == [ ( "Tags", "C" ) ]
    assert atoms[ "omissions" ] == [ ( "Tags", "B" ) ]
    assert ( atoms[ "precision" ], atoms[ "recall" ] ) == ( 1 / 3, 1 / 3 )


def test_a_forecast_with_no_answers_is_an_abstention():
    for predicted in ( None, { "answers": {} } ):
        match, detail = compare_complete_action_multiple_choice( predicted, { "answers": { "Approach": "Proceed" } }, CARD, judge=failing_judge )
        assert ( match, detail[ "abstained" ] ) == ( False, True )


def test_an_answer_that_is_missing_or_empty_is_not_scored():
    assert compare_complete_action_multiple_choice( { "answers": { "A": "x" } }, None, CARD ) == ( None, { "reason": "missing_data" } )
    assert compare_complete_action_multiple_choice( { "answers": { "A": "x" } }, { "answers": {} }, CARD ) == ( None, { "reason": "empty_answers" } )


def test_a_malformed_schema_is_reported_and_the_card_still_scored():
    answers = { "answers": { "H": "a" } }
    match, detail = compare_complete_action_multiple_choice( answers, answers, "nonsense" )
    assert match is True and detail[ "schema_reason" ] == "malformed_schema"


# ---- the decomposition --------------------------------------------------------------------------

def test_decompose_flags_each_miss_under_one_name_only():
    result = decompose_atoms( [ ( "q", "a" ), ( "q", "x" ), ( "r", "z" ) ], [ ( "q", "b" ), ( "r", "y" ) ], single_groups={ "q" } )
    assert result[ "contradictions" ] == [ ( "q", "a" ), ( "q", "x" ) ]     # two picks in a single group the answer filled with b
    assert result[ "omissions" ] == [ ( "r", "y" ) ]                      # ( q, b ) is covered by the contradictions, so it is not counted again
    assert result[ "additions" ] == [ ( "r", "z" ) ]                      # group r is not single, so z is only unsupported


def test_decompose_with_nothing_on_a_side_gives_one_for_that_side():
    both  = decompose_atoms( [], [] )
    extra = decompose_atoms( [ ( "q", "a" ) ], [] )
    lost  = decompose_atoms( [], [ ( "q", "a" ) ] )
    assert ( both[ "precision" ], both[ "recall" ] ) == ( 1.0, 1.0 )
    assert ( extra[ "precision" ], extra[ "recall" ], extra[ "additions" ] ) == ( 0.0, 1.0, [ ( "q", "a" ) ] )
    assert ( lost[ "precision" ], lost[ "recall" ], lost[ "omissions" ] ) == ( 1.0, 0.0, [ ( "q", "a" ) ] )


# ---- open-ended and batch -----------------------------------------------------------------------

def test_open_ended_same_words_pass_without_the_judge_and_carry_the_similarity_verdict():
    match, detail = compare_complete_action_open_ended( { "value": "Use the cache" }, { "value": "use the cache " }, judge=failing_judge, card=OPEN )
    assert match is True and detail[ "similarity_match" ] is True and detail[ "plain_code_match" ] is True


def test_open_ended_abstention_and_missing_answer():
    assert compare_complete_action_open_ended( None, { "value": "x" }, judge=failing_judge, card=OPEN )[ 0 ] is False
    assert compare_complete_action_open_ended( { "value": "  " }, { "value": "x" }, judge=failing_judge, card=OPEN )[ 1 ][ "abstained" ] is True
    assert compare_complete_action_open_ended( { "value": "x" }, None ) == ( None, { "reason": "missing_data" } )


def test_open_ended_different_words_need_the_judge():
    predicted, actual = { "value": "cache it" }, { "value": "use the cache" }
    assert compare_complete_action_open_ended( predicted, actual )[ 0 ] is None
    judge = judge_saying( True, True )
    match, detail = compare_complete_action_open_ended( predicted, actual, judge=judge, card=OPEN )
    assert match is True and detail[ "judge" ][ "invents_nothing" ] is True and detail[ "similarity_match" ] is False


def test_open_ended_text_similar_by_embedding_is_still_judged_by_the_measure():
    """Text similarity says yes; the complete-action measure does not take its word for it."""
    actual = { "value": "use the cache", "_embedding_similarity": 0.99 }
    match, detail = compare_complete_action_open_ended( { "value": "cache it" }, actual, judge=judge_saying( False, True ), card=OPEN )
    assert detail[ "similarity_match" ] is True and match is False


def test_batch_every_question_must_pass():
    actual = { "answers": { "Q1": "same", "Q2": "other words", "Q3": "third" } }
    judge  = judge_saying( True, True )
    match, detail = compare_complete_action_open_ended_batch( { "answers": { "Q1": "same", "Q2": "different", "Q3": "third" } }, actual, judge=judge, card=BATCH )
    assert match is True and detail[ "fields_passed" ] == 3 and judge.calls == [ ( "different", "other words" ) ]
    failing = compare_complete_action_open_ended_batch( { "answers": { "Q1": "same", "Q2": "different", "Q3": "third" } }, actual, judge=judge_saying( True, False ), card=BATCH )
    assert failing[ 0 ] is False


def test_batch_a_left_out_question_is_abstained_and_fails():
    match, detail = compare_complete_action_open_ended_batch( { "answers": { "Q1": "same" } }, { "answers": { "Q1": "same", "Q2": "x" } }, judge=failing_judge, card=BATCH )
    assert ( match, detail[ "fields_abstained" ], detail[ "abstained" ] ) == ( False, 1, True )


def test_batch_without_a_judge_is_undecided_unless_a_field_already_failed():
    actual = { "answers": { "Q1": "same", "Q2": "other" } }
    match, detail = compare_complete_action_open_ended_batch( { "answers": { "Q1": "same", "Q2": "different" } }, actual )
    assert match is None and detail[ "reason" ] == "judge_required"
    assert compare_complete_action_open_ended_batch( { "answers": { "Q1": "same", "Q2": "different" } }, { "answers": { "Q1": "x", "Q2": "other" } }, judge=judge_saying( False, False ), card=BATCH )[ 0 ] is False


def test_batch_abstention_and_missing_answers():
    assert compare_complete_action_open_ended_batch( None, { "answers": { "Q": "x" } }, judge=failing_judge, card=BATCH )[ 0 ] is False
    assert compare_complete_action_open_ended_batch( { "answers": {} }, { "answers": { "Q": "x" } } )[ 1 ][ "abstained" ] is True
    assert compare_complete_action_open_ended_batch( { "answers": { "Q": "x" } }, None ) == ( None, { "reason": "missing_data" } )
    assert compare_complete_action_open_ended_batch( { "answers": { "Q": "x" } }, { "answers": {} } ) == ( None, { "reason": "empty_answers" } )


# ---- get_comparator and the switch --------------------------------------------------------------

@pytest.mark.parametrize( "response_type, expected", [
    ( "yes_no", compare_complete_action_yes_no ),
    ( "multiple_choice", compare_complete_action_multiple_choice ),
    ( "open_ended", compare_complete_action_open_ended ),
    ( "open_ended_batch", compare_complete_action_open_ended_batch ),
    ( "unknown", compare_complete_action_open_ended ),
] )
def test_every_response_type_gets_its_complete_action_comparator( response_type, expected ):
    comparator = get_comparator( response_type, complete_action=True )
    assert ( comparator.func if isinstance( comparator, partial ) else comparator ) is expected


def test_the_judge_and_schema_reach_the_bound_comparator():
    judge = judge_saying( True, True )
    assert get_comparator( "yes_no", complete_action=True, judge=judge ).keywords[ "judge" ] is judge
    assert get_comparator( "multiple_choice", complete_action=True, response_options=CARD ).keywords[ "response_options" ] is CARD
    assert get_comparator( "multiple_choice", complete_action=True ).keywords[ "response_options" ] == {}
    assert get_comparator( "open_ended", complete_action=True, open_ended_threshold=0.9 ).keywords[ "threshold" ] == 0.9


def test_switch_off_binding_is_exactly_the_old_one():
    """Pin: with the switch off every response type is bound as it was before this change."""
    assert get_comparator( "yes_no" ) is compare_yes_no
    assert get_comparator( "open_ended" ) is compare_open_ended
    assert get_comparator( "open_ended_batch" ) is compare_open_ended_batch
    assert get_comparator( "multiple_choice", response_options=CARD ).func is compare_multiple_choice
    assert get_comparator( "multiple_choice", response_options=CARD, complete_action=False, judge=failing_judge ).keywords == { "response_options": CARD }


def test_the_switch_ships_off_and_is_in_the_ini():
    assert cfg.DEFAULT_COMPLETE_ACTION_SCORING_ENABLED is False
    assert cfg.DEFAULT_LOOKUP_NEITHER_FORECAST_ENABLED is False


# ---- record_outcome picks the comparator by the switch ------------------------------------------

@pytest.fixture
def engine():
    PredictionEngine.reset()
    built = PredictionEngine( debug=False )
    yield built
    PredictionEngine.reset()


def _record( engine, monkeypatch, predicted_value, actual_value, response_type="yes_no" ):
    seen = {}

    class Repo:
        def __init__( self, session ): pass
        def update_outcome( self, **kwargs ): seen.update( kwargs ); return True

    @contextmanager
    def fake_db():
        yield SimpleNamespace( commit=lambda: None )

    monkeypatch.setattr( "cosa.rest.db.database.get_db", fake_db )
    monkeypatch.setattr( "cosa.rest.db.repositories.prediction_log_repository.PredictionLogRepository", Repo )
    monkeypatch.setattr( engine, "_store_decision", lambda *a, **k: None )
    # With an API key on disk the real embedding call dials the dev server, which the unit tier refuses.
    monkeypatch.setattr( engine, "_generate_embedding", lambda text: None )
    result = PredictionResult( response_type, "c", "cbr_majority_vote", predicted_value=predicted_value, confidence=0.9 )
    engine.record_outcome( str( uuid.uuid4() ), result, actual_value, response_type, None, None )
    return seen


def test_record_outcome_with_the_switch_off_scores_the_stance_only( engine, monkeypatch ):
    seen = _record( engine, monkeypatch, "yes", "yes [comment: leave it alone]" )
    assert seen[ "accuracy_match" ] is True and "stance" not in seen[ "accuracy_detail" ]


def test_record_outcome_with_the_switch_on_scores_the_whole_action( engine, monkeypatch ):
    engine.complete_action_scoring_enabled = True
    seen = _record( engine, monkeypatch, "yes", "yes [comment: leave it alone]" )
    assert seen[ "accuracy_match" ] is None and seen[ "accuracy_detail" ][ "reason" ] == "judge_required"


def test_config_version_moves_with_each_new_switch_and_not_when_off( engine ):
    base = engine.config_version()
    engine.lookup_neither_forecast_enabled = True
    with_lookup = engine.config_version()
    engine.complete_action_scoring_enabled = True
    with_both = engine.config_version()
    engine.lookup_neither_forecast_enabled = False
    engine.complete_action_scoring_enabled = False
    assert len( { base, with_lookup, with_both } ) == 3 and engine.config_version() == base


# ---- the six worked examples, as literals -------------------------------------------------------
# The expert's table is not in the plan, so these six are written here from the plan's own descriptions:
# three give a verdict, and three (1, 5, 6) are the open ones. For an open one only the plain-code part is pinned.

def test_example_2_forecast_and_answer_carry_the_same_condition():
    forecast = { "value": "yes", "qualifier": "leave the configuration alone" }
    answer   = { "value": "yes [comment: leave the configuration alone]" }
    match, detail = compare_complete_action_yes_no( forecast, answer, judge=failing_judge, card=YES_NO )
    assert ( match, detail[ "plain_code_match" ] ) == ( True, True )


def test_example_3_the_forecast_has_the_wrong_stance():
    match, detail = compare_complete_action_yes_no( { "value": "no" }, { "value": "yes [comment: go ahead]" }, judge=failing_judge, card=YES_NO )
    assert ( match, detail[ "plain_code_match" ] ) == ( False, False )


def test_example_4_a_multiple_choice_forecast_matches_every_field():
    answer = { "answers": { "Approach": "Proceed", "Tags": [ "A" ] } }
    match, detail = compare_complete_action_multiple_choice( answer, answer, CARD, judge=failing_judge )
    assert ( match, detail[ "fields_passed" ] ) == ( True, 2 )


def test_example_1_open_a_bare_yes_against_a_yes_with_a_restriction_plain_code_part_only():
    """Depends on the forecast.

    The stance is right; whether the missing restriction matters is the judge's and Rick's.
    """
    match, detail = compare_complete_action_yes_no( { "value": "yes" }, { "value": "yes [comment: but leave the configuration alone]" } )
    assert ( match, detail[ "plain_code_match" ], detail[ "conditions_by" ] ) == ( None, True, "undecided" )


def test_example_5_open_partial_overlap_plain_code_part_only():
    """Partial diagnostic overlap.

    The plain code fails the card and reports the overlap; the credit is Rick's to rule.
    """
    forecast = { "answers": { "Approach": "Proceed", "Tags": [ "A", "B" ] } }
    answer   = { "answers": { "Approach": "Proceed", "Tags": [ "A", "C" ] } }
    match, detail = compare_complete_action_multiple_choice( forecast, answer, CARD, judge=failing_judge )
    atoms = detail[ "atoms" ]
    assert match is False and ( detail[ "fields_passed" ], detail[ "fields_total" ] ) == ( 1, 2 )
    assert ( atoms[ "precision" ], atoms[ "recall" ], atoms[ "additions" ], atoms[ "omissions" ] ) == ( 2 / 3, 2 / 3, [ ( "Tags", "B" ) ], [ ( "Tags", "C" ) ] )


def test_example_6_open_a_neither_forecast_against_a_no_with_a_reason_plain_code_part_only():
    """Assess the reason separately.

    The plain code scores the stance and leaves the reason to the judge.
    """
    match, detail = compare_complete_action_yes_no( { "value": "neither", "qualifier": "ask first" }, { "value": "no [comment: too risky]" }, judge=failing_judge, card=YES_NO )
    assert ( match, detail[ "plain_code_match" ] ) == ( False, False )
    assert detail[ "stance" ][ "predicted_qualifier" ] == "ask first" and detail[ "stance" ][ "actual_qualifier" ] == "too risky"


# ---- the whole-card batch comparison --------------------------------------------------------------

CARD_FORECAST = { "fields": { "who": { "gist": "me" }, "len": { "gist": "short" } }, "qualifier": "today" }
CARD_ANSWER   = { "answers": { "len": "long", "who": "you", "blank": "" } }
PREDICTED     = "len: short\nwho: me; today"
ACTUAL        = "len: long\nwho: you"


def whole( predicted, actual, judge=failing_judge ):
    """Score one batch card with the whole-card comparison."""
    return compare_complete_action_open_ended_batch( predicted, actual, judge=judge, whole_card=True, card=BATCH )


def test_the_batch_texts_are_one_line_per_answered_field_with_the_conditions_once():
    """Answer order, blank fields left out, the conditions after the last forecast line only."""
    answered = answered_texts( { "len": { "text": "long", "selected": [ "long" ] }, "tags": { "text": None, "selected": [ "a", "b" ] }, "no": { "text": "", "selected": [] } } )
    assert answered == { "len": "long", "tags": "a; b" }
    assert answered_texts( None ) == {}
    assert batch_card_texts( { "len": "long", "who": "you" }, CARD_FORECAST ) == ( PREDICTED, ACTUAL, [] )
    assert batch_card_texts( { "len": "long", "x": "y" }, CARD_FORECAST ) == ( "len: short; today", "len: long\nx: y", [ "x" ] )
    assert batch_card_texts( { "x": "y" }, { "qualifier": "today" } ) == ( None, "x: y", [ "x" ] )


@pytest.mark.parametrize( "keeps, invents, expected", [ ( True, True, True ), ( False, True, False ), ( True, False, False ) ] )
def test_the_judge_reads_the_whole_card_once( keeps, invents, expected ):
    """One call, both texts whole, and the card passes only when both booleans hold."""
    judge         = judge_saying( keeps, invents )
    match, detail = whole( CARD_FORECAST, CARD_ANSWER, judge )
    assert judge.calls == [ ( PREDICTED, ACTUAL ) ]
    assert match is expected
    assert ( detail[ "unit" ], detail[ "fields_total" ], detail[ "fields_abstained" ], detail[ "plain_code_match" ] ) == ( "card", 2, 0, False )
    assert detail[ "judge" ] == { "keeps_every_restriction": keeps, "invents_nothing": invents }
    assert "fields_passed" not in detail


def test_the_same_whole_text_passes_without_the_judge():
    """Case and outer space apart, with no condition, there is nothing to judge."""
    match, detail = whole( { "answers": { "len": "Long", "tags": [ "a", "b" ] } }, { "answers": { "len": "long", "tags": [ "a", "b" ] } } )
    assert match is True and detail[ "plain_code_match" ] is True
    assert detail[ "similarity_match" ] is not None and "judge" not in detail


def test_a_condition_keeps_equal_words_from_passing_without_the_judge():
    """The conditions are part of the forecast's text, so they go to the judge."""
    match, detail = whole( { "answers": { "len": "long" }, "qualifier": "today" }, { "answers": { "len": "long" } }, judge=None )
    assert ( match, detail[ "reason" ] ) == ( None, "judge_required" )


def test_a_field_with_no_gist_fails_the_card_without_a_judge_call():
    """An answered field the forecast skipped is an abstention, as in the field-by-field rule."""
    match, detail = whole( { "fields": { "len": { "gist": "long" } } }, CARD_ANSWER )
    assert match is False
    assert ( detail[ "abstained" ], detail[ "fields_abstained" ], detail[ "fields_total" ] ) == ( True, 1, 2 )


@pytest.mark.parametrize( "predicted, actual, match, reason", [
    ( CARD_FORECAST,                   None,                          None,  "missing_data" ),
    ( CARD_FORECAST,                   { "answers": {} },             None,  "empty_answers" ),
    ( CARD_FORECAST,                   { "answers": { "len": "" } },  None,  "empty_answers" ),
    ( None,                            CARD_ANSWER,                   False, "abstained" ),
    ( {},                              CARD_ANSWER,                   False, "abstained" ),
    ( { "answers": { "other": "x" } }, CARD_ANSWER,                   False, "abstained" ),
] )
def test_whole_card_guards( predicted, actual, match, reason ):
    """Nothing to score reads None, and a forecast that says nothing is an abstention."""
    found, detail = whole( predicted, actual )
    assert found is match
    assert detail[ "reason" ] == reason


def test_with_the_whole_card_switch_off_the_batch_comparison_stays_field_by_field():
    """The judge is asked once per differing field and the conditions are not read."""
    judge         = judge_saying( True, True )
    match, detail = compare_complete_action_open_ended_batch( { "answers": { "len": "short", "who": "me" }, "qualifier": "today" },
                                                              { "answers": { "len": "long", "who": "you" } }, judge=judge, card=BATCH )
    assert judge.calls == [ ( "short", "long" ), ( "me", "you" ) ]
    assert match is True and detail[ "fields_passed" ] == 2 and "unit" not in detail


def test_the_whole_card_switch_binds_only_the_batch_comparator():
    """Only the batch type takes it, and only under the complete-action measure."""
    bound = get_comparator( "open_ended_batch", complete_action=True, whole_card_batch=True )
    assert bound.keywords[ "whole_card" ] is True
    assert "whole_card" not in get_comparator( "open_ended_batch", complete_action=True ).keywords
    for kind in ( "yes_no", "open_ended", "multiple_choice" ):
        assert "whole_card" not in get_comparator( kind, complete_action=True, whole_card_batch=True ).keywords
    assert get_comparator( "open_ended_batch", whole_card_batch=True ) is compare_open_ended_batch


def test_the_whole_card_switch_ships_off_in_the_code_and_the_ini():
    """The default and the shipped settings line both say off."""
    assert cfg.DEFAULT_COMPLETE_ACTION_WHOLE_CARD_BATCH_ENABLED is False
    ini = ( Path( cu.get_project_root() ) / "src/conf/lupin-app.ini" ).read_text()
    assert re.findall( r"^prediction engine complete action whole card batch enabled\s*=\s*(\w+)", ini, re.M ) == [ "false" ]


@pytest.mark.parametrize( "complete, whole_card, expected", [ ( False, True, {} ), ( True, False, {} ), ( True, True, { "whole_card": True } ) ] )
def test_record_outcome_passes_the_switch_to_the_batch_comparator( engine, monkeypatch, complete, whole_card, expected ):
    """The engine asks for the whole card only when both switches are on."""
    seen = []
    real = prediction_engine.get_comparator
    def spy( response_type, **kwargs ):
        comparator = real( response_type, **kwargs )
        seen.append( getattr( comparator, "keywords", {} ) )
        return comparator
    monkeypatch.setattr( prediction_engine, "get_comparator", spy )
    engine.complete_action_scoring_enabled          = complete
    engine.complete_action_whole_card_batch_enabled = whole_card
    _record( engine, monkeypatch, { "answers": { "len": "short" } }, { "answers": { "len": "long" } }, "open_ended_batch" )
    assert { key: value for key, value in seen[ 0 ].items() if key == "whole_card" } == expected


def test_config_version_moves_with_the_whole_card_switch_and_not_when_off( engine ):
    """On adds a setting to the version; off leaves every earlier version string as it was."""
    base = engine.config_version()
    engine.complete_action_whole_card_batch_enabled = True
    on   = engine.config_version()
    engine.complete_action_whole_card_batch_enabled = False
    assert on != base and engine.config_version() == base


# ---- what was asked -----------------------------------------------------------------------------

def test_the_judge_is_given_the_question_and_the_stance_and_never_the_stored_answer():
    judge = judge_saying( True, True )
    compare_complete_action_yes_no( { "value": "no", "qualifier": "ask me first" }, { "value": "no" }, judge=judge, card=YES_NO )
    assert judge.asked == [ "Question: Shall I go?\nDetails: why\nThey answered: no" ]


def test_a_bare_yes_reaches_the_tagger_through_the_comparator():
    """The real hybrid judge routes on the stance; only the model call is faked."""
    systems = []
    def complete( model, system, user, query_fn=None ):
        systems.append( system )
        return '{"adds": "none", "condition": null, "changes_work": null}'
    judge = answer_tagger.make_split_judge( "a-model", complete=complete, mode="hybrid" )
    match, detail = compare_complete_action_yes_no( { "value": "yes", "qualifier": "as before" }, { "value": "yes" }, judge=judge, card=YES_NO )
    assert match is True and detail[ "judge" ][ "route" ] == answer_tagger.ROUTE_TAGGER
    assert systems == [ cu.get_file_as_string( cu.get_project_root() + answer_tagger.RUBRIC_PATH ) ]


def test_a_judge_with_no_card_is_refused_not_asked_without_the_question():
    with pytest.raises( ValueError, match="needs the card" ):
        compare_complete_action_open_ended( { "value": "a" }, { "value": "b" }, judge=failing_judge )


def test_a_field_by_field_batch_gives_each_call_its_own_question():
    judge = judge_saying( True, True )
    compare_complete_action_open_ended_batch( { "answers": { "Q1": "a", "Q2": "b" } }, { "answers": { "Q1": "x", "Q2": "y" } }, judge=judge, card=BATCH )
    assert [ asked.split( "\n" )[ 2: ] for asked in judge.asked ] == [ [ "Q1: First?" ], [ "Q2: Second?" ] ]


def test_asked_text_writes_the_options_of_the_named_field_or_of_the_whole_card():
    card = asked_card( "multiple_choice", CARD )
    assert asked_text( card, "Approach" ) == "Question: Shall I go?\nDetails: why\nApproach\n- Proceed\n- Skip"
    assert "Tags" in asked_text( card ) and "Tags" in asked_text( card, "no such field" )
    assert asked_text( asked_card( "multiple_choice" ), "H" ) == "Question: Shall I go?\nDetails: why"


def test_asked_text_leaves_out_a_blank_abstract_and_refuses_a_yes_no_with_no_stance():
    assert asked_text( dict( OPEN, abstract=None ) ) == "Question: Shall I go?"
    with pytest.raises( ValueError, match="needs the stance" ):
        asked_text( YES_NO )
