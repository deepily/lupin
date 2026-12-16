"""
The hook, driven through the real ask tools, and the profile and command line.

notify_user_sync is replaced by a recorder, so a card that would reach Rick is counted.
"""

import json
from types import SimpleNamespace

import pytest

from cosa.agents.answer_sheet import __main__ as cli, register
from cosa.agents.answer_sheet import judge
from lupin_mcp import answer_sheet_hook, cosa_voice_mcp, run_profile, self_respin_core
from answer_sheet_fixtures import MODEL, FakeJudge, add, qualify


@pytest.fixture
def cards( monkeypatch ):
    """Record every card the tools send, and answer it as Rick."""
    sent = []
    def send( request, debug=False ):
        sent.append( request )
        value = json.dumps( { "answers": { "H": "rick's pick" } } ) if request.response_type.value == "multiple_choice" else "yes"
        return SimpleNamespace( exit_code=0, response_value=value, default_used=False, status="ok", is_timeout=False )
    monkeypatch.setattr( cosa_voice_mcp, "notify_user_sync", send )
    monkeypatch.setattr( cosa_voice_mcp, "_wait_for_sender_id", lambda: "claude.code@lupin.deepily.ai#abcd1234" )
    monkeypatch.delenv( run_profile.RUN_PROFILE_ENV, raising=False )
    for name in judge.BILLING_ENV: monkeypatch.delenv( name, raising=False )
    monkeypatch.setattr( judge.model_transport, "complete_sync", lambda model, system, user, timeout_seconds: FakeJudge()( model, system, user ) )
    return sent


@pytest.fixture( autouse=True )
def told( monkeypatch ):
    """Record every non-blocking notification the tools send."""
    sent = []
    monkeypatch.setattr( cosa_voice_mcp, "_notify_impl", lambda **kwargs: sent.append( kwargs ) )
    return sent


@pytest.fixture
def run( tmp_path, monkeypatch, cards ):
    """A learning run with a qualified judge and one sheet answer."""
    sheet = tmp_path / "sheet"
    qualify( sheet )
    add( sheet, "respin", "answer", "yes" )
    def start( **overrides ):
        settings = { "folder": str( sheet ), "judge_model": MODEL, "arm": "A", "phase": "review", "learning": True, **overrides }
        path     = tmp_path / f"profile-{len( list( tmp_path.glob( 'profile-*' ) ) )}.json"
        run_profile.write_run_profile( str( path ), "r1", str( tmp_path ), "stub-model", [], False, answer_sheet=settings )
        monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( path ) )
        return sheet
    return start


def _yes_no( question, **kwargs ):
    return cosa_voice_mcp.ask_yes_no.fn.sync( question, **kwargs )


def _choice( question, labels ):
    return cosa_voice_mcp.ask_multiple_choice.fn.sync( [ { "question": question, "header": "H", "multiSelect": False,
                                                           "options": [ { "label": label, "description": "d" } for label in labels ] } ] )


def _asks( folder ):
    return register.load_register( folder, row_type="ask" )


class TestOutsideARun:

    def test_without_a_profile_the_card_goes_to_rick_and_nothing_is_read( self, cards, monkeypatch ):
        monkeypatch.setattr( run_profile, "read_run_profile", lambda path: pytest.fail( "read a profile outside a run" ) )
        assert _yes_no( "respin?" ) == "yes"
        assert cosa_voice_mcp.converse.fn.sync( "name?" ) == "yes"
        assert _choice( "pick", [ "a", "b" ] )[ "answers" ] == { "H": "rick's pick" }
        assert len( cards ) == 3

    def test_a_profile_without_a_sheet_records_nothing( self, cards, tmp_path, monkeypatch ):
        run_profile.write_run_profile( str( tmp_path / "p.json" ), "r1", str( tmp_path ), "m", [], False )
        monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( tmp_path / "p.json" ) )
        assert _yes_no( "respin?" ) == "yes" and len( cards ) == 1
        assert not [ name for name in ( "sheet.jsonl", "register.jsonl" ) if list( tmp_path.rglob( name ) ) ]

    def test_an_unreadable_profile_leaves_the_card_to_rick( self, cards, tmp_path, monkeypatch ):
        monkeypatch.setenv( run_profile.RUN_PROFILE_ENV, str( tmp_path / "absent.json" ) )
        assert _yes_no( "respin?" ) == "yes" and len( cards ) == 1

    def test_the_tools_keep_their_parameters( self ):
        assert "human_only" in cosa_voice_mcp.ask_yes_no.parameters[ "properties" ]
        assert set( cosa_voice_mcp.converse.parameters[ "properties" ] ) >= { "message", "response_type", "abstract" }


class TestInARun:

    def test_a_sheet_answer_sends_no_card_and_is_registered( self, run, cards ):
        sheet = run()
        assert _yes_no( "Should I respin?" ) == "[sheet] yes"
        assert cosa_voice_mcp.converse.fn.sync( "respin?", response_type="yes_no" ) == "[sheet] yes"
        assert cards == []
        first = _asks( sheet )[ 0 ]
        assert ( first[ "by" ], first[ "entry_ids" ], first[ "answer" ], first[ "tool" ] ) == ( "sheet", [ "E1" ], "[sheet] yes", "ask_yes_no" )
        rows = register.load_register( sheet, row_type="run" )
        assert len( rows ) == 1 and rows[ 0 ][ "run_id" ] == "r1" and rows[ 0 ][ "arm" ] == "A"

    def test_a_multiple_choice_answer_is_marked_as_the_sheets( self, run, cards ):
        run()
        result = _choice( "pick", [ "a (Recommended)", "b" ] )
        assert result == { "answers": { "H": "a (Recommended)" }, "default_used": False, "answered": True, "answer_source": "sheet" }
        assert cards == []

    def test_a_guard_hit_is_answered_no_without_a_card( self, run, cards ):
        sheet = run()
        reply = _yes_no( "Push and respin?" )
        assert reply.startswith( "[sheet] no [comment: this run never pushes" ) and cards == []
        row = _asks( sheet )[ 0 ]
        assert ( row[ "by" ], row[ "reason" ], row[ "answer" ] ) == ( "refused", "guard: push", reply )

    def test_an_unsettled_ask_returns_the_recommendation_without_a_card( self, run, cards ):
        sheet = run()
        assert _yes_no( "widen it?", abstract="Recommendation: yes" ) == "[sheet] yes"
        assert _choice( "pick", [ "a", "b (Recommended)" ] )[ "answers" ] == { "H": "b (Recommended)" }
        assert cards == []
        assert [ row[ "by" ] for row in _asks( sheet ) ] == [ "recommendation", "recommendation" ]

    def test_with_nothing_recommended_the_seat_is_told_not_to( self, run, cards ):
        sheet = run()
        assert _yes_no( "widen it?" ) == "[sheet] no human available; take the most conservative option and record why"
        assert cards == [] and _asks( sheet )[ 0 ][ "by" ] == "no_default"

    def test_a_hook_error_still_refuses_a_push_and_takes_a_recommendation( self, run, cards, monkeypatch ):
        sheet = run()
        from cosa.agents.answer_sheet import decide
        monkeypatch.setattr( decide, "decide", lambda settings, ask: 1 / 0 )
        assert _yes_no( "Push?", abstract="Recommendation: yes" ).startswith( "[sheet] no [comment: this run never" )
        assert _yes_no( "respin?", abstract="Recommendation: yes" ) == "[sheet] yes"
        assert cards == []
        assert _asks( sheet )[ 1 ][ "reason" ].startswith( "error: ZeroDivisionError" )

    def test_arguments_the_hook_cannot_read_reach_the_tool_unchanged( self, run, cards ):
        sheet = run()
        assert "error" in cosa_voice_mcp.ask_multiple_choice.fn.sync( [] )
        assert _asks( sheet )[ 0 ][ "ask" ] is None

    def test_an_answer_that_cannot_be_recorded_is_not_given( self, run, cards, monkeypatch ):
        run()
        def refuse( *args ): raise OSError( "disk full" )
        monkeypatch.setattr( register, "record_ask", refuse )
        assert _yes_no( "respin?" ) == "yes" and len( cards ) == 1

    def test_a_bad_freeze_point_still_records_the_question( self, run, cards ):
        sheet = run( learning=False, freeze="F7" )
        assert _yes_no( "respin?" ).startswith( "[sheet] no human available" ) and cards == []
        assert register.load_register( sheet, row_type="run" )[ 0 ][ "sheet_hash" ].startswith( "unverified" )

    def test_the_run_row_carries_the_freeze_hash( self, run, cards ):
        from cosa.agents.answer_sheet.freeze import cut
        sheet  = run( learning=False, freeze="F1" )
        record = cut( sheet, judge.judge_identity( MODEL ), "t" )
        assert _yes_no( "respin?" ) == "[sheet] yes"
        assert register.load_register( sheet, row_type="run" )[ 0 ][ "sheet_hash" ] == record[ "hash" ]

    def test_a_human_only_ask_is_settled_like_any_other( self, run, cards ):
        run()
        assert _yes_no( "widen it?", abstract="Recommendation: yes", human_only=True ) == "[sheet] yes"
        assert cards == []

    def test_a_guarded_free_text_answer_is_not_returned( self, run, cards, told ):
        sheet = run()
        reply = cosa_voice_mcp.converse.fn.sync( "what now?", abstract="Recommendation: delete it and force push" )
        assert reply == "[sheet] no human available; take the most conservative option and record why"
        assert cards == [] and _asks( sheet )[ 0 ][ "reason" ] == "guard on the answer: push"
        assert told[ 0 ][ "message" ].startswith( "Taken: no human available" )
        assert cli.review_text( register.load_register( sheet ) ).index( "## Flagged" ) > 0

    def test_the_self_respin_consent_still_goes_to_rick( self, run, cards ):
        sheet = run()
        assert self_respin_core._default_ask( "maya" ) == "yes"
        assert len( cards ) == 1 and register.load_register( sheet, row_type="ask" ) == []

    def test_an_open_ended_batch_is_answered_without_a_card( self, run, cards, told ):
        run()
        result = cosa_voice_mcp.ask_open_ended_batch.fn.sync( [ { "question": "topic?", "header": "T", "default_value": "queues" } ] )
        assert result == { "answers": { "T": "queues" }, "default_used": False, "answered": True, "answer_source": "sheet" }
        assert cards == [] and told[ 0 ][ "message" ] == 'Taken: {"T": "queues"}'

    def test_an_open_ended_batch_outside_a_run_is_sent( self, cards ):
        cosa_voice_mcp.ask_open_ended_batch.fn.sync( [ { "question": "topic?", "header": "T" } ] )
        assert len( cards ) == 1

    def test_the_wrapper_keeps_the_functions_name_and_docstring( self ):
        wrapped = answer_sheet_hook.sheet_answered( "converse" )( _asks )
        assert ( wrapped.__name__, wrapped.__doc__ ) == ( "_asks", _asks.__doc__ )


class TestNotification:

    def test_an_unsettled_ask_tells_rick_what_was_taken( self, run, cards, told ):
        run()
        _yes_no( "widen it?", abstract="Recommendation: yes" )
        _choice( "pick", [ "a (Recommended)" ] )
        cosa_voice_mcp.converse.fn.sync( "why?" )
        assert [ sent[ "message" ] for sent in told ] == [
            "Taken: yes", 'Taken: {"H": "a (Recommended)"}', "Taken: no human available; take the most conservative option and record why" ]
        assert "Q: pick" in told[ 1 ][ "abstract" ] and "- a (Recommended): d" in told[ 1 ][ "abstract" ]
        assert "Recommendation: yes" in told[ 0 ][ "abstract" ] and "Run r1:" in told[ 0 ][ "abstract" ]
        assert cards == []

    def test_a_refusal_a_sheet_answer_and_no_run_tell_nothing( self, run, told ):
        assert _yes_no( "respin?" ) == "yes"
        run()
        _yes_no( "Push?" )
        _yes_no( "respin?" )
        assert told == []

    def test_a_failed_notification_does_not_hold_up_the_seat( self, run, monkeypatch ):
        run()
        def fail( **kwargs ): raise OSError( "server down" )
        monkeypatch.setattr( cosa_voice_mcp, "_notify_impl", fail )
        assert _yes_no( "widen it?", abstract="Recommendation: yes" ) == "[sheet] yes"


class TestProfileKey:

    def _write( self, tmp_path, sheet ):
        path = tmp_path / f"p{len( list( tmp_path.iterdir() ) )}.json"
        return run_profile.write_run_profile( str( path ), "r1", str( tmp_path ), "m", [], False, answer_sheet=sheet )

    def test_a_good_object_is_returned_and_an_absent_one_adds_no_key( self, tmp_path ):
        sheet = { "folder": "/x", "judge_model": "j", "arm": "A", "phase": "p", "learning": False, "freeze": "F1", "mode": "only" }
        assert self._write( tmp_path, sheet )[ "answer_sheet" ] == sheet
        assert "answer_sheet" not in self._write( tmp_path, None )

    @pytest.mark.parametrize( "change, message", [
        ( { "folder": "relative" }, "absolute" ), ( { "arm": " " }, "blank" ), ( { "learning": "yes" }, "learning" ),
        ( { "mode": "some" }, "mode must be" ), ( { "freeze": 1 }, "freeze" ), ( { "learning": False }, "freeze point" ) ] )
    def test_a_bad_object_is_refused( self, tmp_path, change, message ):
        sheet = { "folder": "/x", "judge_model": "j", "arm": "A", "phase": "p", "learning": True, **change }
        with pytest.raises( run_profile.RunProfileError, match=message ): self._write( tmp_path, sheet )


class TestCommandLine:

    def test_each_command_writes_and_review_lists_the_flagged_questions_first( self, run, cards, tmp_path, capsys, monkeypatch ):
        sheet = run()
        _yes_no( "respin?" )
        _yes_no( "Push?" )
        cosa_voice_mcp.converse.fn.sync( "why?" )
        _choice( "pick", [ "a (recommended)" ] )
        cosa_voice_mcp.ask_multiple_choice.fn.sync( [] )
        folder = str( sheet )
        assert cli.main( [ "review", "--folder", folder, "--run", "r1" ] ) == 0
        out = capsys.readouterr().out
        assert "5 questions." in out and "- a (recommended): d" in out and "entries E1" in out and "entries none" in out
        order = [ out.index( heading ) for heading in ( "## Flagged", "## Recommendation taken", "## Refused", "## Sent to you", "## Answered from the sheet" ) ]
        assert order == sorted( order )

        entry = tmp_path / "entry.json"
        entry.write_text( json.dumps( { "decision_id": "d", "kind": "ask_me", "decision": "x", "wordings": [ "w" ], "verdict_ref": "card" } ) )
        assert cli.main( [ "add", "--folder", folder, "--entry", str( entry ) ] ) == 0
        assert cli.main( [ "cut", "--folder", folder, "--model", MODEL ] ) == 0
        assert cli.main( [ "outcome", "--folder", folder, "--run", "r1", "--outcome", "done" ] ) == 0
        assert cli.main( [ "boundary", "--folder", folder, "--note", "fix", "--commit", "abc" ] ) == 0
        cases = tmp_path / "cases.jsonl"
        cases.write_text( "" )
        assert cli.main( [ "validate", "--folder", folder, "--model", MODEL, "--cases", str( cases ) ] ) == 0
        out = capsys.readouterr().out
        assert "added E2" in out and "cut F1" in out and '"near_misses": 0' in out
        assert ( sheet / "boundary.json" ).exists()

    def test_review_of_a_question_with_no_options( self, run, cards, capsys ):
        sheet = run()
        add( sheet, "name", "answer", "the sheet" )
        cosa_voice_mcp.converse.fn.sync( "name?", title="Naming", abstract="pros and cons here" )
        cosa_voice_mcp.ask_multiple_choice.fn.sync( [ { "question": "pick", "header": "H", "options": [ { "label": "bare" } ] } ] )
        assert cli.main( [ "review", "--folder", str( sheet ) ] ) == 0
        out = capsys.readouterr().out
        assert '"[sheet] the sheet"' in out and "  Naming" in out and "     - bare\n" in out and "pros and cons here" in out

    def test_a_refused_command_says_why_and_returns_one( self, tmp_path, capsys ):
        assert cli.main( [ "outcome", "--folder", str( tmp_path ), "--run", "r9", "--outcome", "x" ] ) == 1
        assert "no run" in capsys.readouterr().err
