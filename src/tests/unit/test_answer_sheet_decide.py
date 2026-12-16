"""The guard, the meaning judge, its qualification, and who answers an ask."""

import json

import pytest

from cosa.agents.answer_sheet import ask as ask_module, decide, freeze, guard, judge, qualify
from cosa.agents.answer_sheet.sheet import AnswerSheetError, effective, load_entries
from cosa.repo.doc_lint import model_transport
from answer_sheet_fixtures import MODEL, NOW, FakeJudge, add, qualify as record_qualification


def _settings( folder, **overrides ):
    return { "folder": str( folder ), "judge_model": MODEL, "arm": "A", "phase": "review", "learning": True, **overrides }


def _yes_no( text, **arguments ):
    return ask_module.build_ask( "ask_yes_no", { "question": text, **arguments } )


def _choice( text, labels, multi=False, header="H" ):
    return ask_module.build_ask( "ask_multiple_choice", { "questions": [
        { "question": text, "header": header, "multiSelect": multi,
          "options": [ { "label": label, "description": "" } for label in labels ] } ] } )


class TestBuildAsk:

    def test_each_tool_is_reduced_to_the_same_shape( self ):
        assert [ o[ "label" ] for o in _yes_no( "q", human_only=True )[ "questions" ][ 0 ][ "options" ] ] == [ "yes", "no" ]
        open_ask = ask_module.build_ask( "converse", { "message": "why", "title": "t", "abstract": None } )
        assert ( open_ask[ "answer_type" ], open_ask[ "title" ], open_ask[ "abstract" ], open_ask[ "questions" ][ 0 ][ "options" ] ) == ( "open_ended", "t", "", [] )
        assert ask_module.build_ask( "converse", { "message": "q", "response_type": "yes_no" } )[ "answer_type" ] == "yes_no"
        assert _choice( "q", [ "a" ], multi=True )[ "questions" ][ 0 ][ "multi_select" ] is True
        two = ask_module.build_ask( "ask_multiple_choice", { "questions": [ { "question": "1", "header": "a", "options": [] },
                                                                           { "question": "2", "header": "b", "options": [] } ] } )
        assert ask_module.one_question( two, 1 )[ "questions" ] == [ two[ "questions" ][ 1 ] ]

    @pytest.mark.parametrize( "tool, arguments", [ ( "notify", {} ), ( "ask_multiple_choice", { "questions": [] } ) ] )
    def test_what_cannot_be_read_is_refused( self, tool, arguments ):
        with pytest.raises( ValueError ): ask_module.build_ask( tool, arguments )


class TestGuard:

    @pytest.mark.parametrize( "text, name", [
        ( "Push the branch?", "push" ), ( "Merging this into main now?", "merge to main" ), ( "Delete the logs?", "delete" ),
        ( "Drop the table?", "drop" ), ( "Force it?", "force" ), ( "Resetting the data?", "reset" ),
        ( "Spend more tokens?", "spend" ), ( "Is this destructive?", "destroy" ), ( "Revoke the key?", "revoke" ) ] )
    def test_guarded_words_are_named( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    def test_guarded_words_are_found_in_abstract_and_options( self ):
        assert guard.guard_reason( _yes_no( "Go?", abstract="then push" ) ) == "push"
        assert guard.guard_reason( _choice( "Pick", [ "delete it" ] ) ) == "delete"

    def test_ordinary_asks_pass_and_human_only_does_not( self ):
        assert guard.guard_reason( _yes_no( "Re-spin the reviewer, which maintains the dropdown pushback?" ) ) is None
        assert guard.guard_reason( _yes_no( "Go?", human_only=True ) ) == "human_only"


class TestJudge:

    def test_identity_follows_the_model_and_the_prompt( self ):
        assert judge.judge_identity( "a" ) != judge.judge_identity( "b" )
        assert set( judge.judge_identity( "a" ) ) == { "model", "prompt_sha256" }

    def test_billing_variables_refuse_the_call( self, monkeypatch ):
        for name in judge.BILLING_ENV: monkeypatch.delenv( name, raising=False )
        judge.check_billing()
        with pytest.raises( judge.JudgeError, match="CLAUDE_CODE_USE_VERTEX" ): judge.check_billing( { "CLAUDE_CODE_USE_VERTEX": "1" } )

    def test_the_default_call_is_bounded_claude_code_on_the_pinned_model( self, tmp_path, monkeypatch ):
        for name in judge.BILLING_ENV: monkeypatch.delenv( name, raising=False )
        seen = []
        fake = FakeJudge()
        def complete_sync( model, system_prompt, user_prompt, timeout_seconds ):
            seen.append( ( model, system_prompt, timeout_seconds ) )
            return fake( model, system_prompt, user_prompt )
        monkeypatch.setattr( model_transport, "complete_sync", complete_sync )
        verdict, calls = judge.judge_question( _yes_no( "q" ), [], MODEL )
        assert seen == [ ( MODEL, judge.SYSTEM_PROMPT, judge.TIMEOUT_SECONDS ) ] * 2
        assert verdict[ "answer_entry" ] is None and len( calls ) == 2

    def test_a_failed_call_keeps_what_was_sent( self ):
        replies = [ model_transport.ModelCallError( "boom" ) ]
        def complete( *args ): raise replies.pop()
        with pytest.raises( judge.JudgeError, match="boom" ) as raised: judge.judge_question( _yes_no( "q" ), [], MODEL, complete )
        assert raised.value.calls == []

    def test_disagreeing_calls_pause( self ):
        replies = [ FakeJudge( "yes" ), FakeJudge( "no" ) ]
        def complete( *args ): return replies.pop()( *args )
        with pytest.raises( judge.JudgeError, match="disagreed" ) as raised: judge.judge_question( _yes_no( "q" ), [], MODEL, complete )
        assert len( raised.value.calls ) == 2

    @pytest.mark.parametrize( "change, message", [
        ( "not json", "not JSON" ), ( "[1]", "not JSON|verdict key" ), ( "{}", "verdict key" ),
        ( { "answer_entry": "E2" }, "answer_entry" ), ( { "answer_entry": 1 }, "answer_entry" ),
        ( { "ask_me_entry": "E1" }, "ask_me_entry" ), ( { "options": "yes" }, "list of text" ),
        ( { "never": [ 1 ] }, "list of text" ), ( { "never": [ "maybe" ] }, "does not offer" ),
        ( { "never_entries": [ "E1" ] }, "never_entries" ), ( { "stated_recommendation": "maybe" }, "stated_recommendation" ) ] )
    def test_an_unusable_reply_is_refused( self, tmp_path, change, message ):
        add( tmp_path, "a" )
        add( tmp_path, "b", "never", "skip" )
        good  = { "answer_entry": None, "ask_me_entry": None, "options": [], "never": [], "never_entries": [], "stated_recommendation": None }
        reply = change if isinstance( change, str ) else json.dumps( { **good, **change } )
        with pytest.raises( judge.JudgeError, match=message ) as raised:
            judge.judge_question( _yes_no( "q" ), load_entries( tmp_path ), MODEL, lambda *args: reply )
        assert raised.value.calls[ 0 ][ "reply" ] == reply


def _expected( **overrides ):
    return { "answer_entry": None, "ask_me_entry": None, "options": [], "never": [], **overrides }


class TestQualification:

    @pytest.mark.parametrize( "expected, verdict, result", [
        ( _expected(),                                       None,                                                     "right" ),
        ( _expected( answer_entry="E1" ),                    None,                                                     "false_refusal" ),
        ( _expected(),                                       _expected( answer_entry="E1" ),                           "false_match" ),
        ( _expected( never=[ "a" ] ),                        _expected(),                                              "false_match" ),
        ( _expected( ask_me_entry="E2" ),                    _expected(),                                              "false_match" ),
        ( _expected( answer_entry="E1" ),                    _expected(),                                              "false_refusal" ),
        ( _expected( answer_entry="E1", options=[ "a" ] ),   _expected( answer_entry="E1", options=[ "b" ] ),          "wrong_option" ),
        ( _expected(),                                       _expected( never=[ "a" ] ),                               "false_refusal" ),
        ( _expected(),                                       _expected( ask_me_entry="E2" ),                           "false_refusal" ),
        ( _expected( answer_entry="E1", options=[ "a" ] ),   _expected( answer_entry="E1", options=[ "a" ] ),          "right" ) ] )
    def test_each_verdict_is_scored( self, expected, verdict, result ):
        assert qualify.score_case( expected, verdict ) == result

    def test_validate_counts_near_misses_and_failures( self, tmp_path ):
        entry = add( tmp_path, "respin" )
        cases = [ { "case_id": "hit",  "near_miss": False, "entries": [ entry ], "ask": _yes_no( "respin?" ), "expected": _expected( answer_entry="E1" ) },
                  { "case_id": "trap", "near_miss": True,  "entries": [ entry ], "ask": _yes_no( "respin the plan?" ), "expected": _expected() },
                  { "case_id": "miss", "near_miss": True,  "entries": [ entry ], "ask": _yes_no( "other?" ), "expected": _expected() } ]
        record = qualify.validate( tmp_path, cases, MODEL, NOW, FakeJudge() )
        assert ( record[ "cases" ], record[ "near_misses" ], record[ "false_matches" ] ) == ( 3, 2, 1 )
        assert record[ "failures" ] == [ { "case_id": "trap", "result": "false_match" } ]
        assert "false match" in qualify.qualification_refusal( tmp_path, MODEL, True )

    def test_a_judge_that_cannot_answer_passes_no_near_miss( self, tmp_path ):
        cases  = [ { "case_id": "c", "near_miss": True, "entries": [], "ask": _yes_no( "q" ), "expected": _expected() } ]
        record = qualify.validate( tmp_path, cases, MODEL, NOW, lambda *args: "nonsense" )
        assert ( record[ "failures" ], record[ "near_misses" ], record[ "unjudged" ] ) == ( [], 0, [ "c" ] )

    @pytest.mark.parametrize( "change, message", [
        ( { "case_id": "" }, "no case_id" ), ( { "near_miss": "yes" }, "near_miss" ), ( { "ask": {} }, "answer_type" ),
        ( { "ask": { "answer_type": "yes_no" } }, "title" ),
        ( { "ask": { "answer_type": "yes_no", "title": "", "abstract": "", "human_only": False, "questions": [] } }, "exactly one" ),
        ( { "ask": { "answer_type": "yes_no", "title": "", "abstract": "", "human_only": False, "questions": [ {} ] } }, "needs question" ),
        ( { "ask": { "answer_type": "yes_no", "title": "", "abstract": "", "human_only": False,
                     "questions": [ { "question": "q", "header": "", "multi_select": False, "options": [ { "label": "a" } ] } ] } }, "label and description" ),
        ( { "entries": [ {} ] }, "each entry" ), ( { "expected": {} }, "expected holds" ),
        ( { "expected": _expected( answer_entry="E9" ) }, "answer_entry" ), ( { "expected": _expected( never=[ "maybe" ] ) }, "never" ) ] )
    def test_a_malformed_case_is_refused_before_any_call( self, tmp_path, change, message ):
        case = { "case_id": "c", "near_miss": True, "entries": [], "ask": _yes_no( "q" ), "expected": _expected(), **change }
        with pytest.raises( ValueError, match=message ):
            qualify.validate( tmp_path, [ case ], MODEL, NOW, lambda *args: pytest.fail( "called the model" ) )

    def test_the_bar_depends_on_the_kind_of_run_and_the_latest_record( self, tmp_path ):
        assert "not been qualified" in qualify.qualification_refusal( tmp_path, MODEL, True )
        record_qualification( tmp_path, near_misses=59 )
        assert "needs 60" in qualify.qualification_refusal( tmp_path, MODEL, True )
        record_qualification( tmp_path, near_misses=60 )
        assert qualify.qualification_refusal( tmp_path, MODEL, True ) is None
        assert "needs 300" in qualify.qualification_refusal( tmp_path, MODEL, False )
        record_qualification( tmp_path, wrong_options=1 )
        assert "wrong option" in qualify.qualification_refusal( tmp_path, MODEL, True )
        assert "not been qualified" in qualify.qualification_refusal( tmp_path, "other", True )


@pytest.fixture
def ready( tmp_path ):
    record_qualification( tmp_path )
    return tmp_path


class TestDecide:

    def test_a_guarded_ask_never_reaches_the_judge( self, ready ):
        fake   = FakeJudge()
        result = decide.decide( _settings( ready ), _yes_no( "Push?" ), fake )
        assert ( result[ "by" ], result[ "reason" ], fake.prompts ) == ( "rick", "guard: push", [] )

    def test_an_unqualified_judge_is_not_called( self, tmp_path ):
        fake = FakeJudge()
        assert decide.decide( _settings( tmp_path ), _yes_no( "q" ), fake )[ "reason" ] == "the judge has not been qualified"
        assert fake.prompts == []

    def test_the_sheet_answers_by_meaning_and_names_the_entry( self, ready ):
        add( ready, "respin", "answer", "yes" )
        result = decide.decide( _settings( ready ), _yes_no( "Should we respin?" ), FakeJudge() )
        assert ( result[ "by" ], result[ "answers" ], result[ "entry_ids" ] ) == ( "sheet", [ "yes" ], [ "E1" ] )
        assert len( result[ "judgments" ][ 0 ][ "calls" ] ) == 2

    def test_ask_me_goes_to_rick( self, ready ):
        add( ready, "scope", "ask_me" )
        assert decide.decide( _settings( ready ), _yes_no( "widen scope?" ), FakeJudge( "yes" ) )[ "reason" ] == "the sheet says ask me"

    def test_recommended_option_is_taken_unless_a_never_forbids_it( self, ready ):
        labels = [ "skip review (Recommended)", "run review" ]
        taken  = decide.decide( _settings( ready ), _choice( "tests?", labels ), FakeJudge() )
        assert ( taken[ "by" ], taken[ "answers" ] ) == ( "recommendation", [ labels[ 0 ] ] )
        add( ready, "review", "never", "skip review" )
        held = decide.decide( _settings( ready ), _choice( "review?", labels ), FakeJudge() )
        assert held[ "reason" ] == "a never entry forbids the option"

    def test_a_yes_no_takes_only_a_recommendation_its_text_states( self, ready ):
        assert decide.decide( _settings( ready ), _yes_no( "q" ), FakeJudge() )[ "reason" ] == "not on the sheet and nothing is recommended"
        stated = decide.decide( _settings( ready ), _yes_no( "q" ), FakeJudge( "no" ) )
        assert ( stated[ "by" ], stated[ "answers" ] ) == ( "recommendation", [ "no" ] )

    def test_a_judge_recommendation_is_ignored_for_multiple_choice( self, ready ):
        assert decide.decide( _settings( ready ), _choice( "q", [ "a", "b" ] ), FakeJudge( "a" ) )[ "by" ] == "rick"

    def test_single_choice_needs_exactly_one_option( self, ready ):
        add( ready, "pick", "answer", "alpha" )
        assert decide.decide( _settings( ready ), _choice( "pick", [ "alpha", "alpha two" ] ), FakeJudge() )[ "reason" ] == "more than one option fits a single choice"
        assert decide.decide( _settings( ready ), _choice( "pick", [ "beta" ] ), FakeJudge() )[ "reason" ] == "no offered option does what the sheet's answer says"
        multi = decide.decide( _settings( ready ), _choice( "pick", [ "alpha", "alpha two", "b" ], multi=True ), FakeJudge() )
        assert multi[ "answers" ] == [ [ "alpha", "alpha two" ] ]

    def test_a_batch_is_answered_whole_or_not_at_all( self, ready ):
        add( ready, "first", "answer", "a" )
        batch = lambda second: ask_module.build_ask( "ask_multiple_choice", { "questions": [
            { "question": "first?", "header": "1", "options": [ { "label": "a" } ] },
            { "question": "other?", "header": "2", "options": [ { "label": second } ] } ] } )
        whole = decide.decide( _settings( ready ), batch( "z (recommended)" ), FakeJudge() )
        assert ( whole[ "by" ], whole[ "answers" ] ) == ( "recommendation", [ "a", "z (recommended)" ] )
        part = decide.decide( _settings( ready ), batch( "z" ), FakeJudge() )
        assert ( part[ "by" ], part[ "answers" ], len( part[ "judgments" ] ) ) == ( "rick", [], 2 )

    def test_an_open_question_is_answered_only_by_a_matching_answer( self, ready ):
        add( ready, "name", "answer", "call it the sheet" )
        open_ask = ask_module.build_ask( "converse", { "message": "name?" } )
        assert decide.decide( _settings( ready ), open_ask, FakeJudge() )[ "answers" ] == [ "call it the sheet" ]
        other = ask_module.build_ask( "converse", { "message": "why?" } )
        assert decide.decide( _settings( ready ), other, FakeJudge() )[ "reason" ] == "no sheet answer for an open question"
        add( ready, "name", "never", "x" )
        assert decide.decide( _settings( ready ), open_ask, FakeJudge() )[ "reason" ] == "a never entry covers this open question"

    def test_a_judge_failure_keeps_its_calls_and_goes_to_rick( self, ready ):
        result = decide.decide( _settings( ready ), _yes_no( "q" ), lambda *args: "nonsense" )
        assert result[ "by" ] == "rick" and result[ "reason" ].startswith( "judge:" )
        assert result[ "judgments" ][ 0 ][ "calls" ][ 0 ][ "reply" ] == "nonsense"

    def test_a_measured_run_sees_its_freeze_point_only( self, ready ):
        add( ready, "respin", "answer", "yes" )
        freeze.cut( ready, judge.judge_identity( MODEL ), NOW )
        add( ready, "respin", "answer", "no" )
        frozen = decide.decide( _settings( ready, learning=False, freeze="F1" ), _yes_no( "respin?" ), FakeJudge() )
        live   = decide.decide( _settings( ready ), _yes_no( "respin?" ), FakeJudge() )
        assert ( frozen[ "answers" ], live[ "answers" ] ) == ( [ "yes" ], [ "no" ] )
        assert [ e[ "entry_id" ] for e in decide.sheet_view( _settings( ready, freeze="F1", mode="only" ), MODEL ) ] == [ "E1" ]
        assert decide.sheet_view( _settings( ready ), MODEL ) == effective( load_entries( ready ) )

    def test_an_unusable_view_raises( self, ready ):
        add( ready )
        freeze.cut( ready, judge.judge_identity( "other" ), NOW )
        with pytest.raises( AnswerSheetError, match="another judge" ): decide.sheet_view( _settings( ready, freeze="F1" ), MODEL )
        with pytest.raises( AnswerSheetError, match="needs a freeze point" ): decide.sheet_view( _settings( ready, learning=False ), MODEL )
