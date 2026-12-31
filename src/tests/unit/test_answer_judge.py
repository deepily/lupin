"""
Tests for the answer judge: booleans, quote check, identity and the request sent.

The model is stood in for by a query that builds its reply from the prompt it is given. It goes
through the real transport.
"""

import json
import re
import shutil

import pytest
from claude_agent_sdk import AssistantMessage, TextBlock

import cosa.utils.util as cu
from cosa.agents.prediction_engine import accuracy_comparators, answer_judge as aj


def reply_of( actual=(), predicted=() ):
    """Write a reply from ( atom, status, evidence ) triples."""
    rows = lambda items: [ { "atom": a, "status": s, "evidence": e } for a, s, e in items ]
    return json.dumps( { "actual_atoms": rows( actual ), "predicted_atoms": rows( predicted ) } )


def echo_query( seen ):
    """A model that reads both tagged texts: same words are covered, others are not."""
    async def query( prompt, options ):
        seen.append( ( prompt, options ) )
        texts     = { label: re.search( rf"<{label}_\w+>\n(.*?)\n</{label}_", prompt, re.S ).group( 1 ) for label in ( "actual", "predicted" ) }
        a, p      = texts[ "actual" ], texts[ "predicted" ]
        same      = a == p
        actual    = [] if a == aj.NO_TEXT else [ ( a, "covered" if same else "missing", p if same else None ) ]
        predicted = [] if p == aj.NO_TEXT else [ ( p, "supported" if same else "unsupported", a if same else None ) ]
        yield AssistantMessage( content=[ TextBlock( text="```json\n" + reply_of( actual, predicted ) + "\n```" ) ], model=options.model )
    return query


def test_a_restatement_and_an_already_asked_condition_pass_on_a_quote_from_the_question():
    asked = "Question: Rotate the logs on the test box tonight?"
    reply = reply_of( actual=[ ( "tonight", "already_asked", "logs on the test box TONIGHT" ) ], predicted=[ ( "rotate", "restates", "Rotate the logs" ) ] )
    out   = aj.parse_verdict( reply, "rotate them", "tonight", asked )
    assert out[ "keeps_every_restriction" ] is True and out[ "invents_nothing" ] is True
    assert out[ "predicted_atoms" ][ 0 ][ "evidence" ] == "Rotate the logs"


@pytest.mark.parametrize( "side, status", [ ( "predicted", "restates" ), ( "actual", "already_asked" ) ] )
@pytest.mark.parametrize( "asked, evidence", [ ( None, "anything" ), ( "Go?", "not asked" ), ( "Go?", None ), ( "Go?", "x y" ) ] )
def test_an_asked_status_without_a_quote_from_the_question_is_refused( side, status, asked, evidence ):
    rows = { "actual": [ ( "a", "missing", None ) ], "predicted": [ ( "p", "unsupported", None ) ] }
    rows[ side ] = [ ( "a", status, evidence ) ]
    with pytest.raises( aj.JudgeReplyError, match="does not quote the question" ):
        aj.parse_verdict( reply_of( **rows ), "x y", "x y", asked )


def test_the_judge_sends_the_question_and_its_tags_are_not_forgeable_by_it( monkeypatch ):
    seen, given = [], []
    monkeypatch.setattr( aj.model_transport, "new_suffix", lambda *texts: given.extend( texts ) or "ab12" )
    aj.make_judge( "model-x", query_fn=echo_query( seen ) )( "p", "a", "Question: Go?" )
    assert given == [ "p", "a", "Question: Go?" ] and "<asked_ab12>\nQuestion: Go?\n</asked_ab12>" in seen[ 0 ][ 0 ]


def test_booleans_come_from_every_atom_status():
    reply = reply_of( actual=[ ( "a", "covered", "x" ), ( "b", "missing", "ignored" ) ], predicted=[ ( "c", "supported", "A  B" ) ] )
    out   = aj.parse_verdict( reply, "x y", "a b" )
    assert out[ "keeps_every_restriction" ] is False and out[ "invents_nothing" ] is True
    assert out[ "actual_atoms" ][ 1 ][ "evidence" ] is None


@pytest.mark.parametrize( "actual", [ "", "a b" ] )
def test_a_harmless_addition_is_not_an_invention_and_needs_no_quote( actual ):
    rows  = [ ( "a b", "covered", "x" ) ] if actual else []
    reply = reply_of( actual=rows, predicted=[ ( "a remark", "harmless", "words nobody wrote" ) ] )
    out   = aj.parse_verdict( reply, "x", actual )
    assert out[ "invents_nothing" ] is True and out[ "predicted_atoms" ][ 0 ][ "evidence" ] is None


def test_a_harmless_atom_does_not_excuse_an_unsupported_one():
    reply = reply_of( predicted=[ ( "a remark", "harmless", None ), ( "a limit", "unsupported", None ) ] )
    assert aj.parse_verdict( reply, "x", None )[ "invents_nothing" ] is False


def test_harmless_is_not_a_status_of_the_answers_own_atoms():
    reply = reply_of( actual=[ ( "a", "harmless", None ) ], predicted=[ ( "c", "unsupported", None ) ] )
    with pytest.raises( aj.JudgeReplyError, match="unknown status" ):
        aj.parse_verdict( reply, "x", "a" )


@pytest.mark.parametrize( "status", [ "unsupported", "contradicted" ] )
def test_one_bad_predicted_atom_means_something_was_invented( status ):
    evidence = "a b" if status == "contradicted" else None
    out      = aj.parse_verdict( reply_of( actual=[ ( "a", "covered", "x" ) ], predicted=[ ( "c", status, evidence ) ] ), "x", "a b" )
    assert out[ "keeps_every_restriction" ] is True and out[ "invents_nothing" ] is False


@pytest.mark.parametrize( "reply, predicted, actual, words", [
    ( "no object here", "x", "a", "no JSON object" ),
    ( '{"actual_atoms": 1, "predicted_atoms": []}', "x", "a", "actual_atoms is not a list" ),
    ( reply_of(), "x", "a", "exactly when its text is not empty" ),
    ( reply_of( actual=[ ( "a", "missing", None ) ] ), "x", None, "exactly when its text is not empty" ),
    ( '{"actual_atoms": ["a"], "predicted_atoms": []}', "x", "a", "not an object" ),
    ( reply_of( actual=[ ( " ", "missing", None ) ] ), "x", "a", "no text" ),
    ( reply_of( actual=[ ( 3, "missing", None ) ] ), "x", "a", "no text" ),
    ( reply_of( actual=[ ( "a", "supported", "x" ) ] ), "x", "a", "unknown status" ),
    ( reply_of( actual=[ ( "a", "covered", None ) ] ), "x", "a", "does not quote" ),
    ( reply_of( actual=[ ( "a", "covered", "  " ) ] ), "x", "a", "does not quote" ),
    ( reply_of( actual=[ ( "a", "covered", "not there" ) ] ), "x", "a", "does not quote" ),
] )
def test_an_unreadable_reply_is_refused_and_kept( reply, predicted, actual, words ):
    with pytest.raises( aj.JudgeReplyError, match=words ) as caught:
        aj.parse_verdict( reply, predicted, actual )
    assert caught.value.raw_reply == reply


def test_the_prompt_shows_a_missing_text_as_none_inside_unforgeable_tags():
    prompt = aj.build_user_prompt( "  ", "only staging", "Go?", "ab12" )
    assert prompt.index( "<asked_ab12>\nGo?\n" ) < prompt.index( "<actual_ab12>" ) < prompt.index( "<predicted_ab12>" )
    assert aj.NO_TEXT in prompt and "only staging" in prompt


def test_the_judge_sends_the_rubric_and_reads_the_request_it_sent():
    seen    = []
    judge   = aj.make_judge( "model-x", query_fn=echo_query( seen ) )
    verdict = judge( "only staging", "only staging", None )
    assert verdict[ "keeps_every_restriction" ] and verdict[ "invents_nothing" ]
    prompt, options = seen[ 0 ]
    assert options.system_prompt == cu.get_file_as_string( cu.get_project_root() + aj.RUBRIC_PATH )
    assert options.tools == [] and options.model == "model-x"
    assert verdict[ "request_settings" ] == { "model": "model-x", "max_turns": 1, "tools": [], "permission_mode": "default", "sampling": {} }
    assert "temperature" not in { f for f in verdict[ "request_settings" ][ "sampling" ] }
    assert verdict[ "identity" ] == aj.judge_identity( "model-x" ) and verdict[ "raw_reply" ].startswith( "```json" )


def test_request_settings_reads_a_temperature_the_options_class_has():
    import dataclasses
    options = dataclasses.make_dataclass( "Options", [ "model", "max_turns", "tools", "permission_mode", "temperature" ] )( "m", 1, [], "default", 0 )
    assert aj.request_settings( options )[ "sampling" ] == { "temperature": 0 }


def test_the_model_is_read_from_the_ini_file():
    assert aj.judge_identity()[ "model" ] == aj.judge_model() == "claude-opus-5-5"  # model-literal: pins the committed INI value, a full id


def test_two_empty_texts_pass_without_a_model_call():
    def never( *args, **kwargs ): raise AssertionError( "called" )
    verdict = aj.make_judge( complete=never )( None, "  ", "Go?" )
    assert verdict[ "keeps_every_restriction" ] and verdict[ "invents_nothing" ] and verdict[ "raw_reply" ] is None


def test_a_complete_that_sends_no_request_leaves_the_settings_empty():
    judge = aj.make_judge( complete=lambda model, system, user, query_fn=None: reply_of( predicted=[ ( "x", "unsupported", None ) ] ) )
    assert judge( "x", None, None )[ "request_settings" ] is None


def test_the_comparator_takes_the_judge_for_two_different_conditions():
    judge         = aj.make_judge( query_fn=echo_query( [] ) )
    match, detail = accuracy_comparators.compare_complete_action_open_ended( { "value": "on staging" }, { "value": "on production" }, judge=judge,
                                                                       card={ "response_type": "open_ended", "message": "Where?", "abstract": None, "options": None } )
    assert match is False and detail[ "judge" ][ "keeps_every_restriction" ] is False


def test_changing_one_character_of_the_rubric_is_refused( tmp_path ):
    rubric = tmp_path / "rubric.txt"
    shutil.copy( cu.get_project_root() + aj.RUBRIC_PATH, rubric )
    recorded = aj.judge_identity( rubric_path=str( rubric ) )
    aj.make_judge( rubric_path=str( rubric ), expected_identity=recorded )
    rubric.write_text( rubric.read_text( encoding="utf-8" ).replace( "must", "Must", 1 ), encoding="utf-8" )
    with pytest.raises( aj.JudgeHashMismatch, match="rubric_sha256, prompt_sha256" ):
        aj.make_judge( rubric_path=str( rubric ), expected_identity=recorded )


@pytest.mark.parametrize( "owner, name", [
    ( aj, "build_user_prompt" ), ( aj, "_plain" ), ( aj, "_read_atoms" ), ( aj, "parse_verdict" ), ( aj.model_transport, "wrap" ),
    ( aj, "NO_TEXT" ), ( aj, "ACTUAL_STATUSES" ), ( aj, "PREDICTED_STATUSES" ), ( aj, "EVIDENCED_STATUSES" ),
    ( aj, "ASKED_STATUSES" ), ( aj, "asked_text" ), ( aj, "options_text" ),
    ( aj.model_transport, "CALL_PROFILE" ) ] )
def test_changing_anything_that_shapes_a_verdict_changes_the_identity( monkeypatch, owner, name ):
    recorded = aj.judge_identity( "m" )
    def changed( *args ): return "changed"
    monkeypatch.setattr( owner, name, changed if callable( getattr( owner, name ) ) else "changed" )
    assert aj.judge_identity( "m" )[ "prompt_sha256" ] != recorded[ "prompt_sha256" ]


def test_another_model_is_refused():
    with pytest.raises( aj.JudgeHashMismatch, match="in model$" ):
        aj.make_judge( "model-y", expected_identity=aj.judge_identity( "model-x" ) )


def test_smoke_test_prints_its_verdict( capsys ):
    aj.quick_smoke_test()
    assert "keeps=True invents_nothing=True" in capsys.readouterr().out
