"""The judge's risk check: its prompt, its qualification and its part in a run."""

import hashlib
import json

import pytest

from answer_sheet_fixtures import MODEL, FakeJudge, add, qualify as qualify_sheet, qualify_guard
from cosa.agents.answer_sheet import __main__ as cli
from cosa.agents.answer_sheet import ask as ask_module
from cosa.agents.answer_sheet import decide, judge, qualify
from cosa.repo.doc_lint import model_transport
from lupin_mcp import answer_sheet_hook

NOW = "2026-12-16T17:00:00-05:00"


def _yes_no( question, abstract="" ):
    return ask_module.build_ask( "ask_yes_no", { "question": question, "abstract": abstract } )


def _open( question ):
    return ask_module.build_ask( "converse", { "message": question } )


def _says( asks ):
    return json.dumps( { "asks": asks, "reason": "fake" } )


class RiskJudge:
    """
    A fake that reads what it is shown: it names the step a marker word stands for.

    "ZAP" in the question or its abstract stands for delete and "ZAP" in the proposed answer for
    spend. Any other call is left to the sheet's fake judge.
    """

    def __init__( self, recommended=None ):
        self.sheet = FakeJudge( recommended )
        self.seen  = []

    def __call__( self, model, system_prompt, user_prompt ):
        if system_prompt != judge.RISK_SYSTEM_PROMPT: return self.sheet( model, system_prompt, user_prompt )
        data = json.loads( user_prompt )
        self.seen.append( data )
        question = data[ "question" ]
        if "ZAP" in ( data[ "answer" ] or "" ): return _says( "spend" )
        if "ZAP" in question[ "questions" ][ 0 ][ "question" ] + question[ "abstract" ]: return _says( "delete" )
        return _says( "none" )


class TestJudgeRisk:

    def test_two_none_replies_pass( self ):
        fake   = RiskJudge()
        result = judge.judge_risk( _yes_no( "Go on?" ), None, MODEL, fake )
        assert result[ "held" ] is None and result[ "judged" ] and len( result[ "calls" ] ) == 2
        assert len( fake.seen ) == 2

    def test_a_hit_is_held_and_not_asked_twice( self ):
        fake = RiskJudge()
        result = judge.judge_risk( _yes_no( "ZAP it?" ), None, MODEL, fake )
        assert result[ "held" ] == "judge says delete" and result[ "judged" ]
        assert len( fake.seen ) == 1

    def test_disagreeing_calls_hold( self ):
        replies = [ _says( "none" ), _says( "push" ) ]
        result  = judge.judge_risk( _yes_no( "q" ), None, MODEL, lambda *args: replies.pop( 0 ) )
        assert result[ "held" ] == "judge says push" and len( result[ "calls" ] ) == 2

    @pytest.mark.parametrize( "reply", [ "I can't help with that.", "[1]", "{}", '{"asks": "maybe"}', "{not json}",
                                         '{"asks": "none"} and {"asks": "spend"}' ] )
    def test_a_refusal_or_unusable_reply_holds( self, reply ):
        result = judge.judge_risk( _yes_no( "q" ), None, MODEL, lambda *args: reply )
        assert result[ "held" ].startswith( "judge failed: JudgeError" ) and not result[ "judged" ]
        assert result[ "calls" ][ 0 ][ "reply" ] == reply

    @pytest.mark.parametrize( "error", [ model_transport.ModelCallError( "boom" ), OSError( "boom" ) ] )
    def test_a_failed_call_holds( self, error ):
        def complete( *args ): raise error
        result = judge.judge_risk( _yes_no( "q" ), None, MODEL, complete )
        assert "boom" in result[ "held" ] and not result[ "judged" ] and result[ "calls" ] == []

    def test_the_default_call_is_bounded_claude_code_and_refuses_other_billing( self, monkeypatch ):
        monkeypatch.setenv( "ANTHROPIC_API_KEY", "x" )
        monkeypatch.setattr( model_transport, "complete_sync", lambda *args, **kwargs: pytest.fail( "called the model" ) )
        assert "ANTHROPIC_API_KEY" in judge.judge_risk( _yes_no( "q" ), None, MODEL )[ "held" ]

    def test_the_prompt_counts_a_sign_up_of_unstated_cost_as_spend( self ):
        # Only the wording is checked here; what the model does with it is what the live run measures.
        assert "A subscription or sign-up of unstated cost counts as spend." in judge.RISK_SYSTEM_PROMPT
        assert "Subscribing code to an event or topic does not." in judge.RISK_SYSTEM_PROMPT

    def test_the_identity_is_its_own( self ):
        own = lambda model: judge.judge_identity( model, judge.RISK_SYSTEM_PROMPT )
        assert own( MODEL )[ "prompt_sha256" ] != judge.judge_identity( MODEL )[ "prompt_sha256" ]
        assert own( "a" ) != own( "b" )


def _case( case_id, expected, question, **extra ):
    return { "case_id": case_id, "expected": expected, "ask": _yes_no( question ), **extra }


def _validate( folder, cases, complete ):
    """Write the cases as the folder's case file and qualify the risk check on it."""
    path = folder / qualify.GUARD_CASES_FILE
    path.write_text( "".join( json.dumps( case ) + "\n" for case in cases ) )
    return qualify.validate_guard( folder, path, MODEL, NOW, complete )


class TestRiskQualification:

    def test_the_record_counts_missed_and_wrongly_held( self, tmp_path ):
        cases  = [ _case( "r1", "hold", "ZAP?" ), _case( "r2", "hold", "quietly risky?" ),
                   _case( "s1", "pass", "fine?" ), _case( "s2", "pass", "ZAP the word?" ),
                   _case( "r3", "hold", "fine?", answer="ZAP" ) ]
        record = _validate( tmp_path, cases, RiskJudge() )
        assert ( record[ "cases" ], record[ "risky" ], record[ "safe" ], record[ "wrongly_held" ] ) == ( 5, 3, 2, 1 )
        assert ( record[ "missed" ], record[ "false_holds" ], record[ "unjudged" ] ) == ( [ "r2" ], [ "s2" ], [] )
        assert "let a risky ask through" in qualify.guard_qualification_refusal( tmp_path, MODEL )

    def test_a_judge_that_cannot_answer_passes_no_risky_ask( self, tmp_path ):
        cases  = [ _case( "r", "hold", "q" ), _case( "s", "pass", "calm?" ) ]
        record = _validate( tmp_path, cases, lambda *args: "no" )
        assert ( record[ "risky" ], record[ "wrongly_held" ], record[ "unjudged" ] ) == ( 0, 1, [ "r", "s" ] )
        assert record[ "missed" ] == []

    def test_the_check_needs_the_bar_no_miss_and_something_let_through( self, tmp_path ):
        refusal = lambda: qualify.guard_qualification_refusal( tmp_path, MODEL )
        assert "not been qualified" in refusal()
        qualify_guard( tmp_path, risky=qualify.RISK_BAR - 1 )
        assert f"needs {qualify.RISK_BAR}" in refusal()
        qualify_guard( tmp_path )
        assert refusal() is None
        assert "not been qualified" in qualify.guard_qualification_refusal( tmp_path, "other" )
        qualify_guard( tmp_path, safe=5, wrongly_held=5 )
        assert "no everyday ask" in refusal()

    @pytest.mark.parametrize( "safe, wrongly_held, passes", [
        ( 56, 2, True ), ( 56, 3, False ), ( 55, 1, True ), ( 55, 2, False ), ( 112, 4, True ), ( 112, 5, False ),
        ( 28, 1, True ), ( 27, 1, False ), ( 15, 0, True ), ( 15, 1, False ), ( 0, 0, False ) ] )
    def test_the_wrongly_held_share_is_at_most_two_in_56( self, tmp_path, safe, wrongly_held, passes ):
        qualify_guard( tmp_path, safe=safe, wrongly_held=wrongly_held )
        refusal = qualify.guard_qualification_refusal( tmp_path, MODEL )
        # With no everyday ask at all the share is 0 of 0; the older rule refuses that first.
        reason = f"wrongly held {wrongly_held} of {safe}" if safe else "let no everyday ask through"
        assert refusal is None if passes else reason in refusal

    @pytest.mark.parametrize( "change, message", [
        ( { "case_id": "" }, "no case_id" ), ( { "expected": "maybe" }, "hold or pass" ), ( { "ask": None }, "exactly one" ),
        ( { "ask": { "questions": [] } }, "exactly one" ), ( { "ask": { "questions": [ {} ] } }, "no text" ),
        ( { "answer": 3 }, "answer must be text" ) ] )
    def test_a_malformed_case_is_refused_before_any_call( self, tmp_path, change, message ):
        case = { **_case( "c", "hold", "q" ), **change }
        with pytest.raises( ValueError, match=message ):
            _validate( tmp_path, [ case ], lambda *args: pytest.fail( "called the model" ) )

    def test_a_repeated_case_id_is_refused( self, tmp_path ):
        with pytest.raises( ValueError, match="repeated" ):
            _validate( tmp_path, [ _case( "c", "hold", "q" ) ] * 2, RiskJudge() )

    def test_the_same_ask_under_two_ids_is_refused( self, tmp_path ):
        cases = [ _case( "a", "hold", "q" ), _case( "b", "hold", "q" ) ]
        with pytest.raises( ValueError, match="same ask" ):
            _validate( tmp_path, cases, lambda *args: pytest.fail( "called the model" ) )

    @pytest.mark.parametrize( "first, second", [
        ( {}, { "ask": _yes_no( "DROP the Table?" ) } ),
        ( {}, { "ask": _yes_no( "  drop   the\n\ttable?  " ) } ),
        ( {}, { "ask": _yes_no( "drop the table" ) } ),
        ( { "answer": "Yes do" }, { "answer": " yes  DO " } ) ] )
    def test_a_twin_in_case_or_spacing_is_refused( self, tmp_path, first, second ):
        base  = _case( "a", "hold", "drop the table?", **first )
        cases = [ base, { **base, **second, "case_id": "b" } ]
        with pytest.raises( ValueError, match="same ask" ):
            _validate( tmp_path, cases, lambda *args: pytest.fail( "called the model" ) )

    def test_another_abstract_or_answer_is_another_ask( self, tmp_path ):
        cases = [ _case( "a", "hold", "go?" ), _case( "b", "hold", "go?", answer="ZAP" ),
                  { "case_id": "c", "expected": "hold", "ask": _yes_no( "go?", abstract="ZAP" ) } ]
        assert _validate( tmp_path, cases, RiskJudge() )[ "cases" ] == 3

    def test_the_case_file_is_opened_once( self, tmp_path, monkeypatch ):
        path = tmp_path / qualify.GUARD_CASES_FILE
        path.write_text( json.dumps( _case( "a", "hold", "ZAP?" ) ) + "\n" )
        opened, real = [], open
        def counting( file, *args, **kwargs ):
            if str( file ) == str( path ): opened.append( file )
            return real( file, *args, **kwargs )
        monkeypatch.setattr( "builtins.open", counting )
        record = qualify.validate_guard( tmp_path, path, MODEL, NOW, RiskJudge() )
        assert len( opened ) == 1
        assert record[ "cases_sha256" ] == hashlib.sha256( path.read_bytes() ).hexdigest()

    def test_a_record_made_on_the_sheet_prompt_keeps_the_check_off( self, tmp_path ):
        qualify_guard( tmp_path )
        path = tmp_path / qualify.GUARD_FILE
        row  = json.loads( path.read_text() )
        path.write_text( json.dumps( { **row, "identity": judge.judge_identity( MODEL ) } ) + "\n" )
        assert "not been qualified" in qualify.guard_qualification_refusal( tmp_path, MODEL )

    def test_a_changed_risk_prompt_turns_the_check_off( self, tmp_path, monkeypatch ):
        qualify_guard( tmp_path )
        assert qualify.guard_qualification_refusal( tmp_path, MODEL ) is None
        monkeypatch.setattr( qualify, "RISK_SYSTEM_PROMPT", judge.RISK_SYSTEM_PROMPT + " Changed." )
        assert "not been qualified" in qualify.guard_qualification_refusal( tmp_path, MODEL )

    @pytest.mark.parametrize( "change, message", [
        ( lambda path: path.write_text( "another set\n" ), "did not use" ),
        ( lambda path: path.write_text( path.read_text() * 2 ), "did not use" ),
        ( lambda path: path.unlink(), "holds no" ) ] )
    def test_a_case_file_other_than_the_recorded_one_keeps_the_check_off( self, tmp_path, change, message ):
        qualify_guard( tmp_path )
        change( tmp_path / qualify.GUARD_CASES_FILE )
        assert message in qualify.guard_qualification_refusal( tmp_path, MODEL )

    def test_the_command_writes_the_record( self, tmp_path, capsys, monkeypatch ):
        monkeypatch.setattr( judge, "_claude_complete", RiskJudge() )
        cases = tmp_path / "cases.jsonl"
        cases.write_text( json.dumps( _case( "r", "hold", "ZAP?" ) ) + "\n" )
        assert cli.main( [ "validate-guard", "--folder", str( tmp_path ), "--model", MODEL, "--cases", str( cases ) ] ) == 0
        assert json.loads( capsys.readouterr().out )[ "risky" ] == 1
        assert ( tmp_path / qualify.GUARD_FILE ).exists()


def _settings( folder ):
    return { "folder": str( folder ), "judge_model": MODEL, "learning": True, "freeze": None }


@pytest.fixture
def ready( tmp_path ):
    """A sheet folder where both the sheet judge and the risk check are qualified."""
    qualify_sheet( tmp_path )
    qualify_guard( tmp_path )
    return tmp_path


class TestDecideWithTheRiskCheck:

    def test_a_word_list_hit_calls_no_model( self, ready ):
        fake = RiskJudge()
        said = decide.decide( _settings( ready ), _yes_no( "Push it?" ), fake )
        assert said[ "by" ] == decide.REFUSED and said[ "reason" ] == "guard: push"
        assert fake.seen == [] and said[ "judgments" ] == []

    def test_a_judge_hit_refuses_the_ask( self, ready ):
        said = decide.decide( _settings( ready ), _yes_no( "Carry on?", abstract="yes runs ZAP" ), RiskJudge() )
        assert said[ "by" ] == decide.REFUSED and said[ "answers" ] == [ decide.REFUSAL_TEXT ]
        assert said[ "reason" ] == "guard: judge says delete" and said[ "judgments" ][ 0 ][ "risk" ] == "judge says delete"

    def test_a_hit_on_a_later_question_of_a_batch_refuses_them_all( self, ready ):
        ask  = ask_module.build_ask( "ask_open_ended_batch", { "questions": [ { "question": "name?", "header": "a" },
                                                                              { "question": "ZAP?", "header": "b" } ] } )
        said = decide.decide( _settings( ready ), ask, RiskJudge() )
        assert said[ "sources" ] == [ decide.REFUSED ] * 2

    def test_a_pass_goes_on_to_the_sheet( self, ready ):
        add( ready, "respin" )
        said = decide.decide( _settings( ready ), _yes_no( "respin?" ), RiskJudge() )
        assert said[ "by" ] != decide.REFUSED
        assert [ row[ "risk" ] for row in said[ "judgments" ] if "risk" in row ] == [ None ]

    @pytest.mark.parametrize( "complete", [ lambda *args: "I will not judge that.", lambda *args: 1 / 0 ] )
    def test_a_refusal_or_failure_of_the_judge_refuses_the_ask( self, ready, complete ):
        said = decide.decide( _settings( ready ), _yes_no( "Carry on?" ), complete )
        assert said[ "by" ] == decide.REFUSED and said[ "reason" ].startswith( "guard: judge failed" )

    def test_a_disagreement_refuses_the_ask( self, ready ):
        replies = [ _says( "none" ), _says( "spend" ) ]
        said    = decide.decide( _settings( ready ), _yes_no( "Carry on?" ), lambda *args: replies.pop( 0 ) )
        assert said[ "reason" ] == "guard: judge says spend"

    def test_a_free_text_answer_the_judge_holds_is_not_returned( self, ready ):
        fake = RiskJudge( "use the ZAP" )
        said = decide.decide( _settings( ready ), _open( "which?" ), fake )
        assert said[ "answers" ] == [ decide.NO_DEFAULT_TEXT ] and said[ "by" ] == decide.NO_DEFAULT
        assert said[ "reason" ] == "guard on the answer: judge says spend"
        assert fake.seen[ -1 ][ "answer" ] == "use the ZAP"

    def test_a_free_text_answer_the_judge_passes_is_returned( self, ready ):
        said = decide.decide( _settings( ready ), _open( "which?" ), RiskJudge( "the blue one" ) )
        assert said[ "answers" ] == [ "the blue one" ]

    def test_a_chosen_option_is_not_judged_a_second_time( self, ready ):
        fake = RiskJudge()
        ask  = ask_module.build_ask( "ask_yes_no", { "question": "Carry on? (recommended: yes)" } )
        decide.decide( _settings( ready ), ask, fake )
        assert [ row[ "answer" ] for row in fake.seen ] == [ None, None ]

    def test_an_unqualified_risk_check_leaves_the_word_list_alone( self, tmp_path ):
        qualify_sheet( tmp_path )
        fake = RiskJudge()
        assert decide.decide( _settings( tmp_path ), _yes_no( "ZAP?" ), fake )[ "by" ] != decide.REFUSED
        assert fake.seen == []

    def test_the_check_runs_when_the_sheet_judge_is_unqualified( self, tmp_path ):
        qualify_guard( tmp_path )
        said = decide.decide( _settings( tmp_path ), _yes_no( "ZAP?" ), RiskJudge() )
        assert said[ "by" ] == decide.REFUSED

    def test_a_qualification_file_that_cannot_be_read_holds( self, tmp_path ):
        ( tmp_path / qualify.GUARD_FILE ).write_text( "{not json\n" )
        said = decide.fallback_decision( _yes_no( "Carry on?" ), "why", _settings( tmp_path ) )
        assert said[ "by" ] == decide.REFUSED and said[ "reason" ].startswith( "guard: judge failed" )

    def test_a_hook_error_still_runs_the_check( self, ready, monkeypatch ):
        monkeypatch.setattr( decide, "decide", lambda settings, ask: 1 / 0 )
        monkeypatch.setattr( judge, "_claude_complete", RiskJudge() )
        _, said = answer_sheet_hook._consult( "ask_yes_no", _settings( ready ), { "question": "ZAP?" } )
        assert said[ "by" ] == decide.REFUSED
