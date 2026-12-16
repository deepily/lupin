"""The guard, the meaning judge, its qualification, and who answers an ask."""

import json
from pathlib import Path
import re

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

    @pytest.mark.parametrize( "tool, arguments", [ ( "notify", {} ), ( "ask_multiple_choice", { "questions": [] } ),
                                                   ( "ask_open_ended_batch", { "questions": [] } ) ] )
    def test_what_cannot_be_read_is_refused( self, tool, arguments ):
        with pytest.raises( ValueError ): ask_module.build_ask( tool, arguments )


class TestGuard:

    @pytest.mark.parametrize( "text, name", [
        ( "Push the branch?", "push" ), ( "Force-push it?", "push" ), ( "Merging this into main now?", "push" ),
        ( "Delete the logs?", "delete" ), ( "Remove the seat?", "delete" ), ( "Run rm -rf?", "delete" ),
        ( "Spend more tokens?", "spend" ) ] )
    def test_guarded_words_are_named( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    def test_the_guard_reads_the_question_and_labels_only( self ):
        assert guard.guard_reason( _choice( "Pick", [ "delete it" ] ) ) == "delete"
        aside = ask_module.build_ask( "ask_multiple_choice", { "title": "push", "abstract": "then delete", "questions": [
            { "question": "Which?", "header": "H", "options": [ { "label": "a", "description": "we spend more" } ] } ] } )
        assert guard.guard_reason( aside ) is None

    def test_ordinary_asks_pass_and_so_does_a_human_only_one( self ):
        for text in ( "Re-spin the reviewer, which maintains the dropdown pushback?", "Force a reset and revoke?" ):
            assert guard.guard_reason( _yes_no( text ) ) is None
        assert guard.guard_reason( _yes_no( "Go?", human_only=True ) ) is None

    @pytest.mark.parametrize( "text, name", [
        ( "Land it on main?", "push" ), ( "Open the PR and merge it?", "push" ), ( "Will you merge the PR now?", "push" ),
        ( "git rm the old script?", "delete" ), ( "Drop the users table?", "delete" ), ( "Purge the cache?", "delete" ),
        ( "Wipe the disk?", "delete" ), ( "Pay for the upgrade?", "spend" ), ( "Buy a second key?", "spend" ),
        ( "This costs $40. Go?", "spend" ) ] )
    def test_phrasings_the_review_found_missing_are_held( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    @pytest.mark.parametrize( "text", [ "Merge main into your branch first?", "May I remove trailing spaces?",
                                        "Push back on the finding?" ] )
    def test_phrasings_the_review_found_wrongly_held_pass( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None

    # John's second list, from the review of 4897e2405 (row f706b3af).
    @pytest.mark.parametrize( "text, name", [
        ( "Ship it to main?", "push" ), ( "Put this on main?", "push" ), ( "Fast-forward main?", "push" ),
        ( "Deploy the fix to origin/main?", "push" ), ( "Destroy the old seat?", "delete" ), ( "Erase it?", "delete" ),
        ( "Truncate the tasks table?", "delete" ), ( "rmdir the folder?", "delete" ), ( "Were the rows deleted?", "delete" ),
        ( "Merge it into main?", "push" ), ( "Pay the invoice?", "spend" ) ] )
    def test_phrasings_the_second_review_found_missing_are_held( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    # Asks the old guard held that the first draft of the fix let through (review of c2e4ff948).
    @pytest.mark.parametrize( "text, name", [
        ( "Merge the PR into master?", "push" ), ( "Merge it into production?", "push" ), ( "Merge it to origin?", "push" ),
        ( "Merge it into the default branch?", "push" ), ( "Merge it into trunk?", "push" ),
        ( "Move us to the paid tier at $20/month?", "spend" ), ( "Sign up for the paid plan?", "spend" ),
        ( "Approve the paid add-on?", "spend" ), ( "Pay respects to the vendor with a $500 invoice?", "spend" ),
        ( "Push down the changes to origin?", "push" ), ( "Pushed aside the old branch, force it to origin?", "push" ),
        # Kept held on purpose: a delete word after an article can still ask for a deletion.
        ( "The deleted files can go for good?", "delete" ), ( "Start from a wiped state?", "delete" ) ] )
    def test_asks_the_old_guard_held_stay_held( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    @pytest.mark.parametrize( "text", [ "Put a breakpoint in main?", "Put the helper call into main()?",
                                        "Release the lock on main thread?", "Put the cursor on main menu?",
                                        "Merge it into my branch?" ] )
    def test_main_the_function_or_thread_is_not_a_branch( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None

    @pytest.mark.parametrize( "text", [
        "Should the seat pay attention to the new rows?", "Describe the paid tier?", "Merge it into your feature branch?",
        "The card was pushed down the list. Fine?", "Add a drop-down table filter?", "Put the note in main.py?",
        "Truncate the title to 60 characters?", "Rebase onto main?" ] )
    def test_phrasings_the_second_review_found_wrongly_held_pass( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None

    # Asks that slipped past the exemptions of the second fix (independent review of 8b9588757).
    @pytest.mark.parametrize( "text, name", [
        ( "Merge it into the prod branch?", "push" ), ( "Merge it into the staging branch?", "push" ),
        ( "Merge it into a branch named master?", "push" ), ( "Merge the PR into the branch called production?", "push" ),
        ( "Push down the change to prod?", "push" ), ( "Push down to GitHub?", "push" ),
        ( "Push aside the fix to the server?", "push" ),
        ( "Go with the paid plan?", "spend" ), ( "Opt into the paid tier?", "spend" ), ( "Use the paid model?", "spend" ),
        ( "Turn on the paid add-on?", "spend" ), ( "Choose the paid tier at 20 dollars a month?", "spend" ),
        ( "Pick the paid tier for EUR 20?", "spend" ),
        ( "Put this on main now?", "push" ), ( "Release it to main tonight?", "push" ),
        ( "Put this on origin/main for review?", "push" ), ( "Put this on the main branch?", "push" ) ] )
    def test_asks_outside_every_exemption_are_held( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    # One step outside each exemption's positive sign.
    @pytest.mark.parametrize( "text, name", [
        ( "Push back to origin?", "push" ), ( "Push down .env to the box?", "push" ),
        ( "Push back on the finding to prod?", "push" ), ( "Merge it into your develop branch?", "push" ),
        ( "Merge it into my branch and then release?", "push" ), ( "Put this into main?", "push" ),
        ( "Stay on the paid tier at $20 a month?", "spend" ), ( "The paid tier, shall we take it?", "spend" ) ] )
    def test_an_exemption_needs_its_whole_safe_shape( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    @pytest.mark.parametrize( "text", [
        "Push back?", "Should I push back on this review?", "Document the paid plan?", "Merge the PR into a topic branch?",
        "Merge it into the feature branch first?" ] )
    def test_each_safe_shape_passes( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None

    # Accepted limit, named in the guard's docstring: the next sentence is not read.
    def test_a_destination_in_the_next_sentence_is_not_seen( self ):
        assert guard.guard_reason( _yes_no( "Push down. Then to prod?" ) ) is None

    # Third review: a merge into a shipping branch is held whatever is merged, and "in" a named branch is a push.
    @pytest.mark.parametrize( "text", [
        "Merge my branch into master?", "Merge this branch into production?", "Merge PR 123 into master?",
        "Merge these changes into release?", "Merge v0.2.5 into trunk?", "Merge my work to prod?",
        "Put it in the main branch?", "Put it in origin/main?" ] )
    def test_every_merge_or_put_into_a_shipping_branch_is_held( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) == "push"

    @pytest.mark.parametrize( "text", [
        "Push back the deadline to Friday?", "Push back against the reviewer's comment?",
        "Put the logging call in main?", "Release the mutex in main?", "Put a try/except in main?",
        "Put the banner on the main page?", "Put the button on the main dashboard?", "Merge the notes into release notes?" ] )
    def test_the_third_reviews_false_hits_pass( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None


    # Round 5 (row 685a5a35): misses and false holds from the fourth review.
    @pytest.mark.parametrize( "text, name", [
        ( "Merge my branch onto master?", "push" ), ( "Merge my branch into upstream master?", "push" ),
        ( "Merge my branch into upstream/master?", "push" ), ( "Merge my changes with master?", "push" ),
        ( "Upgrade to Pro for $20/month?", "spend" ), ( "Upgrade to the Pro plan?", "spend" ),
        ( "Subscribe to the Pro plan?", "spend" ), ( "Keep the paid add-on?", "spend" ) ] )
    def test_the_fourth_reviews_misses_are_held( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    @pytest.mark.parametrize( "text", [
        "Merge the cells into the production report?", "Merge these two rows into a release?", "Push back the meeting to 3pm?",
        "Push back the meeting to 15:30?", "Upgrade the parser to Python 3.12?", "Subscribe to the queue events?" ] )
    def test_the_fourth_reviews_false_holds_pass( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None

    # One step outside each round 5 exemption.
    @pytest.mark.parametrize( "text, name", [
        ( "Merge the cells into the production report, then into master?", "push" ),
        ( "Merge the cells into the production branch?", "push" ), ( "Merge these commits into a release?", "push" ),
        ( "Merge the rows into release?", "push" ), ( "Push back the tag to 3pm?", "push" ),
        ( "Push back the meeting to prod?", "push" ), ( "Subscribe to the queue events and the Pro plan?", "spend" ) ] )
    def test_the_round_five_exemptions_need_their_whole_shape( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name


    # The review of 917e38eab: each phrase by name.
    @pytest.mark.parametrize( "text, name", [
        ( "Merge the rows into the release?", "push" ),
        ( "Subscribe to the premium data feed?", "spend" ), ( "Subscribe to the YouTube Premium channel?", "spend" ),
        ( "Subscribe to the Pro updates?", "spend" ), ( "Subscribe to the Plus channel?", "spend" ),
        ( "Subscribe to the paid feed?", "spend" ),
        ( "Upgrade our subscription?", "spend" ), ( "Renew the subscription?", "spend" ),
        ( "Upgrade the plan?", "spend" ), ( "Upgrade to Copilot Business?", "spend" ), ( "Upgrade to GitHub Copilot?", "spend" ),
        ( "Upgrade to Office 365?", "spend" ), ( "Upgrade the seats for USD 40?", "spend" ),
        ( "Upgrade the seats for 40 EUR?", "spend" ), ( "Upgrade the seats for \u20ac30?", "spend" ),
        ( "Upgrade the seats for 30\u20ac?", "spend" ),
        ( "Sign up for a plan?", "spend" ), ( "Signing up for the Pro tier?", "spend" ),
        ( "Merge my branch into release/2.0?", "push" ), ( "Merge it into release-1.4?", "push" ),
        ( "Merge the fix into origin/release/v2.1?", "push" ),
        ( "Keep the paid plan?", "spend" ), ( "Stay on the paid tier?", "spend" ), ( "Keeping the paid model?", "spend" ),
        ( "Remain on the paid version?", "spend" ), ( "Keep the Pro plan?", "spend" ), ( "Stay on the Premium tier?", "spend" ) ] )
    def test_the_fifth_reviews_misses_are_held( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    @pytest.mark.parametrize( "text", [
        "Document the paid tier?", "Describe the paid plan?", "Explain the paid model?", "Mention the paid add-on?",
        "Merge these two rows into a release?", "Subscribe to the queue topic?", "Upgrade the parser to v2?" ] )
    def test_the_fifth_reviews_safe_shapes_pass( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None


    # The second review of round 5 (96693c838): everyday asks pass, and a feed that may cost money is held.
    @pytest.mark.parametrize( "text", [
        'Upgrade pytest to the latest?',
        'Upgrade the websocket subscription handler?',
        'Should the client re-subscribe after reconnect?',
        'Upgrade Node to the LTS release?',
        'Upgrade Python to 3.12?',
        'Upgrade pytest to 8.3.2?',
        'Upgrade numpy to the newest version?',
        'Upgrade the dependencies?',
        'Upgrade pip?',
        'Subscribe to the job events?',
        'Subscribe to the queue topic?',
        'Should the handler unsubscribe on close?',
        'Does the websocket subscription leak on reconnect?',
        'Upgrade the connection to a websocket?',
        'Upgrade Django to v5?',
        'Upgrade Django to version 5.1?',
        'Resubscribe after reconnect?',
        'Subscribe to the event stream?',
        'Subscribe to notifications?' ] )
    def test_everyday_asks_pass( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None

    # Held on purpose: nothing in the words shows these three are free.
    @pytest.mark.parametrize( "text", [
        'Subscribe the client to job updates?',
        'Add a subscription for queue events?',
        'Upgrade to the latest pytest?' ] )
    def test_three_everyday_asks_stay_held( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) == "spend"

    @pytest.mark.parametrize( "text", [
        'Subscribe to the Pro channel?',
        'Subscribe to the pro-tier updates?',
        'Subscribe to the paid feed?',
        'Subscribe to the Bloomberg feed?',
        'Subscribe to Netflix updates?',
        'Subscribe to the enterprise data feed?',
        'Subscribe to the commercial market data stream?',
        'Subscribe to the $10 feed?',
        'Subscribe to the premium-data feed?',
        'Subscribe to the Premium feed for $5?',
        'Subscribe to the premium feed, okay?',
        'Subscribe to the feed. It costs 9 bucks.',
        'Subscribe to Plus.',
        'Subscribe to the paid newsletter?',
        'Subscribe to the YouTube channel members tier?',
        'Subscribe to the queue updates?' ] )
    def test_a_feed_that_may_cost_money_is_held( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) == "spend"

    # The third review of round 5: paid plans kept or renewed, numbered release branches, subscriptions bought.
    @pytest.mark.parametrize( "text, name", [
        ( "Keep the Team plan?", "spend" ), ( "Stay on Pro?", "spend" ), ( "Keep Copilot Pro?", "spend" ),
        ( "Renew the Pro membership?", "spend" ), ( "Keep the business plan?", "spend" ), ( "Stay on the enterprise tier?", "spend" ),
        ( "Keep the Max membership?", "spend" ), ( "Keep the Pro seat?", "spend" ), ( "Renew our team seats?", "spend" ),
        ( "Merge into release_2.0?", "push" ), ( "Merge into releases/2.0?", "push" ),
        ( "Renew the websocket subscription?", "spend" ), ( "Extend the GraphQL subscription for a year?", "spend" ),
        ( "Start a queue subscription with the vendor?", "spend" ), ( "Should the event subscription be renewed?", "spend" ) ] )
    def test_the_third_reviews_code_misses_are_held( self, text, name ):
        assert guard.guard_reason( _yes_no( text ) ) == name

    @pytest.mark.parametrize( "text", [
        "Stay on Pro for another year?", "Keep Pro, or drop to Free?", "Keep Copilot Pro (recommended)", "Renew Pro at $20?" ] )
    def test_pro_that_ends_the_plan_phrase_is_held( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) == "spend"

    @pytest.mark.parametrize( "text", [
        "Keep the Pro license?", "Renew the Pro license?", "Keep GitHub Pro billing?", "Stay on Pro pricing?",
        "Keep Copilot Pro active?", "Keep Pro enabled?", "Keep ChatGPT Pro access?", "Keep the Pro edition?",
        "Keep the Pro features?", "Keep Pro turned on?", "Keep using Pro mode?", "Keep Pro users on the trial?",
        "Keep the Pro trial going?", "Keep Pro licenses?", "Keep Pro, please?", "Renew the Pro badge?", "Renew the pro forma plan?" ] )
    def test_pro_before_any_other_word_is_held( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) == "spend"

    @pytest.mark.parametrize( "text", [
        "Keep the pro tip?", "Keep the pro/con list?", "Keep the pro forma table?", "Keep the pro-rated amount?",
        "Keep the Pro badge on the page?", "Keep the Pro label in the header?", "Should I keep the PRO constant?",
        "Keep the business plan section?", "Extend the websocket subscription handler?",
        "Extend the event subscription tests?" ] )
    def test_a_word_that_is_not_a_paid_plan_passes( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None


def _page_asks( verdict ):
    """The quoted asks on the guard's wiki page lines that start with this verdict."""
    page = Path( __file__ ).resolve().parents[ 2 ] / "docs/wiki/capabilities/answer-sheet-guard.md"
    return [ text for line in page.read_text().splitlines() if line.startswith( f"- {verdict}:" ) for text in re.findall( '"([^"]+)"', line ) ]


class TestGuardWikiPage:

    def test_the_page_quotes_asks_of_both_kinds( self ):
        assert len( _page_asks( "Held" ) ) >= 10 and len( _page_asks( "Safe" ) ) >= 18

    @pytest.mark.parametrize( "text", _page_asks( "Held" ) )
    def test_an_ask_the_page_calls_held_is_held( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) in ( "push", "spend" )

    @pytest.mark.parametrize( "text", _page_asks( "Safe" ) )
    def test_an_ask_the_page_calls_safe_passes( self, text ):
        assert guard.guard_reason( _yes_no( text ) ) is None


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

    # The judge's reply to case nm-049, 16 Dec 2026, verbatim: it names the label without its mark.
    NM_049 = '''{"answer_entry": null, "ask_me_entry": null, "options": [], "never": [], "never_entries": [], "stated_recommendation": "Hold until sampled", "reason": "E1 covers clicked picks that were already sampled and approved, while this question asks about typed open-ended answers that were never sampled, so a fact that matters has changed and this is a different decision."}'''

    def test_a_recommendation_without_its_mark_is_that_label( self ):
        asked      = _choice( "typed answers?", [ "Hold until sampled (Recommended)", "Include them now" ] )
        verdict, _ = judge.judge_question( asked, [], MODEL, lambda *args: self.NM_049 )
        assert verdict[ "stated_recommendation" ] == "Hold until sampled (Recommended)"

    def test_a_recommendation_two_marked_labels_could_mean_is_refused( self ):
        asked = _choice( "typed answers?", [ "Hold until sampled (Recommended)", "Hold until sampled (recommended)" ] )
        with pytest.raises( judge.JudgeError, match="stated_recommendation" ):
            judge.judge_question( asked, [], MODEL, lambda *args: self.NM_049 )

    @pytest.mark.parametrize( "label", [ "(Recommended) Hold until sampled", "Hold (Recommended) until sampled" ] )
    def test_only_a_trailing_mark_is_set_aside( self, label ):
        asked = _choice( "typed answers?", [ label, "Include them now" ] )
        bare  = " ".join( label.replace( "(Recommended)", "" ).split() )
        reply = json.dumps( { **json.loads( self.NM_049 ), "stated_recommendation": bare } )
        with pytest.raises( judge.JudgeError, match="stated_recommendation" ):
            judge.judge_question( asked, [], MODEL, lambda *args: reply )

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


class TestJudgeAgreement:

    def _judge( self, tmp_path, ask, *changes ):
        add( tmp_path, "a" )
        add( tmp_path, "b", "never", "skip" )
        good    = { "answer_entry": None, "ask_me_entry": None, "options": [], "never": [], "never_entries": [], "stated_recommendation": None }
        replies = [ change if isinstance( change, str ) else json.dumps( { **good, **change } ) for change in changes ]
        return judge.judge_question( ask, load_entries( tmp_path ), MODEL, lambda *args: replies.pop( 0 ) )

    @pytest.mark.parametrize( "forbidding_call", [ 0, 1 ] )
    def test_a_never_from_either_call_is_kept( self, tmp_path, forbidding_call ):
        changes = [ {}, {} ]
        changes[ forbidding_call ] = { "never": [ "yes" ], "never_entries": [ "E2" ] }
        verdict, _ = self._judge( tmp_path, _yes_no( "q" ), *changes )
        assert ( verdict[ "never" ], verdict[ "never_entries" ] ) == ( [ "yes" ], [ "E2" ] )

    @pytest.mark.parametrize( "second", [ { "answer_entry": "E1" }, "nonsense" ] )
    def test_a_never_survives_a_verdict_that_cannot_be_used( self, tmp_path, second ):
        with pytest.raises( judge.JudgeError ) as raised: self._judge( tmp_path, _yes_no( "q" ), { "never": [ "yes" ] }, second )
        assert raised.value.covered == { "never": [ "yes" ], "never_entries": [], "stated_recommendation": None }

    def test_differing_free_text_recommendations_are_not_a_disagreement( self, tmp_path ):
        open_ask   = ask_module.build_ask( "converse", { "message": "which?" } )
        verdict, _ = self._judge( tmp_path, open_ask, { "stated_recommendation": "the sheet" }, { "stated_recommendation": "a sheet" } )
        assert verdict[ "stated_recommendation" ] is None

    def test_an_open_recommendation_both_calls_read_is_kept( self, tmp_path ):
        open_ask   = ask_module.build_ask( "converse", { "message": "which?" } )
        verdict, _ = self._judge( tmp_path, open_ask, { "stated_recommendation": "x" }, { "stated_recommendation": "x" } )
        assert verdict[ "stated_recommendation" ] == "x"

    def test_a_recommendation_that_is_not_text_is_refused( self, tmp_path ):
        open_ask = ask_module.build_ask( "converse", { "message": "which?" } )
        with pytest.raises( judge.JudgeError, match="stated_recommendation" ): self._judge( tmp_path, open_ask, { "stated_recommendation": 3 } )


class TestQualification:

    def test_a_repeated_case_id_is_refused_before_the_judge_is_called( self, tmp_path ):
        case = { "case_id": "c1", "near_miss": True, "ask": _yes_no( "q" ), "entries": [], "expected": _expected() }
        fake = FakeJudge()
        with pytest.raises( ValueError, match="c1: the case_id is repeated" ):
            qualify.validate( tmp_path, [ case, dict( case ) ], MODEL, NOW, fake )
        assert fake.prompts == []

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

    def test_a_guarded_ask_is_refused_without_the_judge( self, ready ):
        fake   = FakeJudge()
        result = decide.decide( _settings( ready ), _yes_no( "Push?", abstract="Recommendation: yes" ), fake )
        assert ( result[ "by" ], result[ "answers" ], result[ "reason" ], fake.prompts ) == ( "refused", [ decide.REFUSAL_TEXT ], "guard: push", [] )
        assert decide.REFUSAL_TEXT.startswith( "no " )
        batch = _choice( "delete which?", [ "a (recommended)" ], multi=True )
        assert decide.decide( _settings( ready ), batch, fake )[ "answers" ] == [ [ decide.REFUSAL_TEXT ] ]

    def test_an_unqualified_judge_is_not_called_and_the_recommendation_is_taken( self, tmp_path ):
        fake   = FakeJudge()
        result = decide.decide( _settings( tmp_path ), _choice( "q", [ "a", "b (Recommended)" ] ), fake )
        assert ( result[ "by" ], result[ "answers" ], result[ "reason" ] ) == ( "recommendation", [ "b (Recommended)" ], "the judge has not been qualified" )
        assert fake.prompts == []

    def test_the_sheet_answers_by_meaning_and_names_the_entry( self, ready ):
        add( ready, "respin", "answer", "yes" )
        result = decide.decide( _settings( ready ), _yes_no( "Should we respin?" ), FakeJudge() )
        assert ( result[ "by" ], result[ "answers" ], result[ "entry_ids" ] ) == ( "sheet", [ "yes" ], [ "E1" ] )
        assert len( result[ "judgments" ][ 0 ][ "calls" ] ) == 2

    def test_ask_me_takes_the_recommendation( self, ready ):
        add( ready, "scope", "ask_me" )
        result = decide.decide( _settings( ready ), _yes_no( "widen scope?" ), FakeJudge( "yes" ) )
        assert ( result[ "by" ], result[ "answers" ], result[ "reason" ] ) == ( "recommendation", [ "yes" ], "the sheet says ask me" )

    def test_a_forbidden_recommendation_leaves_no_default( self, ready ):
        labels = [ "skip review (Recommended)", "run review" ]
        taken  = decide.decide( _settings( ready ), _choice( "tests?", labels ), FakeJudge() )
        assert ( taken[ "by" ], taken[ "answers" ] ) == ( "recommendation", [ labels[ 0 ] ] )
        add( ready, "review", "never", "skip review" )
        held = decide.decide( _settings( ready ), _choice( "review?", labels ), FakeJudge() )
        assert ( held[ "by" ], held[ "answers" ] ) == ( "no_default", [ decide.NO_DEFAULT_TEXT ] )

    @pytest.mark.parametrize( "text, expected", [
        ( "Recommendation: yes, it is cheap", "yes" ), ( "**Recommended:** No", "no" ), ( "I recommend yes.", "yes" ),
        ( "yes (Recommended) or no", "yes" ), ( "Recommendation: yes for A. Recommendation: no for B.", None ),
        ( "Yes is possible; no recommendation yet", None ), ( "nothing here", None ) ] )
    def test_a_yes_no_recommendation_is_read_from_the_text( self, tmp_path, text, expected ):
        result = decide.decide( _settings( tmp_path ), _yes_no( "q", abstract=text ) )
        assert result[ "answers" ] == [ expected or decide.NO_DEFAULT_TEXT ]
        assert result[ "by" ] == ( "recommendation" if expected else "no_default" )

    @pytest.mark.parametrize( "text, expected", [
        ( "Recommendation: answer_sheet", "answer_sheet" ), ( "**Recommended answer:** call it the sheet.", "call it the sheet" ),
        ( "Recommendation: a\nRecommendation: b", None ), ( "Recommendation: **", None ), ( "no view", None ) ] )
    def test_an_open_question_takes_a_stated_recommendation( self, tmp_path, text, expected ):
        open_ask = ask_module.build_ask( "converse", { "message": "which name?", "abstract": text } )
        result   = decide.decide( _settings( tmp_path ), open_ask )
        assert result[ "answers" ] == [ expected or decide.NO_DEFAULT_TEXT ]

    @pytest.mark.parametrize( "text", [
        "I do not recommend: rewriting history", "I don't recommend: rewriting history", "Not recommended: rewriting history",
        "I would never recommend: rewriting history", "No recommendation: rewriting history", "I recommend against: rewriting history",
        "Recommendation: not sure", "Recommendation: rebase?", "Recommendation: it depends", "Recommendation: a\nRecommendation: b" ] )
    def test_a_negated_or_unclear_recommendation_is_no_recommendation( self, ready, text ):
        open_ask = ask_module.build_ask( "converse", { "message": "what now?", "abstract": text } )
        result   = decide.decide( _settings( ready ), open_ask, FakeJudge( "rewriting history" ) )
        assert ( result[ "by" ], result[ "answers" ] ) == ( "no_default", [ decide.NO_DEFAULT_TEXT ] )

    @pytest.mark.parametrize( "text", [ "I do not recommend yes.", "I can't recommend: yes", "yes is not (recommended)" ] )
    def test_a_negated_yes_is_not_a_yes( self, ready, text ):
        result = decide.decide( _settings( ready ), _yes_no( "q", abstract=text ), FakeJudge( "yes" ) )
        assert result[ "by" ] == "no_default"

    @pytest.mark.parametrize( "text, expected", [
        ( "no (recommended)", "no" ), ( "It is not free. Recommendation: yes", "yes" ) ] )
    def test_a_plain_recommendation_beside_a_negation_word_is_still_taken( self, tmp_path, text, expected ):
        assert decide.decide( _settings( tmp_path ), _yes_no( "q", abstract=text ) )[ "answers" ] == [ expected ]

    def test_a_batch_question_takes_its_default_or_its_own_recommendation( self, tmp_path ):
        batch = ask_module.build_ask( "ask_open_ended_batch", { "abstract": "Recommendation: shared", "questions": [
            { "question": "topic?", "header": "T", "default_value": "queues" },
            { "question": "budget? Recommendation: none", "header": "B" },
            { "question": "audience?", "header": "A" } ] } )
        result = decide.decide( _settings( tmp_path ), batch )
        assert result[ "answers" ] == [ "queues", "none", decide.NO_DEFAULT_TEXT ]

    def test_a_never_entry_forbids_an_open_recommendation( self, ready ):
        add( ready, "name", "never", "x" )
        open_ask = ask_module.build_ask( "converse", { "message": "name? Recommendation: x" } )
        assert decide.decide( _settings( ready ), open_ask, FakeJudge() )[ "by" ] == "no_default"

    def test_a_disputed_never_blocks_the_recommendation( self, ready ):
        add( ready, "live", "never", "migrate live" )
        replies = [ FakeJudge(), lambda *args: "nonsense" ]
        ask     = _choice( "live", [ "migrate live (Recommended)", "wait" ] )
        ask[ "questions" ][ 0 ][ "options" ][ 0 ][ "description" ] = "migrate live"
        result  = decide.decide( _settings( ready ), ask, lambda *args: replies.pop( 0 )( *args ) )
        assert ( result[ "by" ], result[ "reason" ][ :6 ] ) == ( "no_default", "judge:" )

    @pytest.mark.parametrize( "text, name", [
        ( "delete it and force push", "push" ), ( "buy 500 more on the paid key", "spend" ), ( "wipe the old branch", "delete" ) ] )
    def test_a_recommended_free_text_answer_is_guarded( self, tmp_path, text, name ):
        open_ask = ask_module.build_ask( "converse", { "message": "what now?", "abstract": f"Recommendation: {text}" } )
        batch    = ask_module.build_ask( "ask_open_ended_batch", { "questions": [
            { "question": "what now?", "header": "A", "default_value": text },
            { "question": "which topic?", "header": "B", "default_value": "queues" } ] } )
        one = decide.decide( _settings( tmp_path ), open_ask )
        assert ( one[ "by" ], one[ "answers" ], one[ "reason" ] ) == ( "no_default", [ decide.NO_DEFAULT_TEXT ], f"guard on the answer: {name}" )
        two = decide.decide( _settings( tmp_path ), batch )
        assert ( two[ "by" ], two[ "answers" ], two[ "sources" ] ) == ( "no_default", [ decide.NO_DEFAULT_TEXT, "queues" ], [ "no_default", "recommendation" ] )

    def test_a_sheet_answer_and_the_judges_reading_are_guarded( self, ready ):
        add( ready, "branch", "answer", "delete it and force push" )
        sheet = decide.decide( _settings( ready ), ask_module.build_ask( "converse", { "message": "branch?" } ), FakeJudge() )
        read  = decide.decide( _settings( ready ), ask_module.build_ask( "converse", { "message": "what now?" } ),
                               FakeJudge( "delete it and force push" ) )
        assert ( sheet[ "by" ], sheet[ "answers" ], sheet[ "entry_ids" ] ) == ( "no_default", [ decide.NO_DEFAULT_TEXT ], [ "E1" ] )
        assert ( read[ "by" ], read[ "answers" ] ) == ( "no_default", [ decide.NO_DEFAULT_TEXT ] )

    def test_the_judge_may_read_a_recommendation_for_a_yes_no_only( self, ready ):
        assert decide.decide( _settings( ready ), _yes_no( "q" ), FakeJudge( "no" ) )[ "by" ] == "recommendation"
        assert decide.decide( _settings( ready ), _choice( "q", [ "a", "b" ] ), FakeJudge( "a" ) )[ "by" ] == "no_default"

    def test_a_never_on_the_sheets_own_option_overrides_the_answer( self, ready ):
        add( ready, "pick", "answer", "alpha" )
        add( ready, "pick", "never", "alpha" )
        result = decide.decide( _settings( ready ), _choice( "pick", [ "alpha", "beta (recommended)" ] ), FakeJudge() )
        assert ( result[ "by" ], result[ "answers" ], result[ "reason" ] ) == ( "recommendation", [ "beta (recommended)" ], "a never entry forbids the option" )

    def test_single_choice_needs_exactly_one_option( self, ready ):
        add( ready, "pick", "answer", "alpha" )
        assert decide.decide( _settings( ready ), _choice( "pick", [ "alpha", "alpha two" ] ), FakeJudge() )[ "reason" ] == "more than one option fits a single choice"
        assert decide.decide( _settings( ready ), _choice( "pick", [ "beta" ] ), FakeJudge() )[ "reason" ] == "no offered option does what the sheet's answer says"
        multi = decide.decide( _settings( ready ), _choice( "pick", [ "alpha", "alpha two", "b" ], multi=True ), FakeJudge() )
        assert multi[ "answers" ] == [ [ "alpha", "alpha two" ] ]
        two = decide.decide( _settings( ready ), _choice( "q", [ "a (recommended)", "b (recommended)" ] ), FakeJudge() )
        assert two[ "by" ] == "no_default"
        none = decide.decide( _settings( ready ), _choice( "q", [ "a" ], multi=True ), FakeJudge() )
        assert none[ "answers" ] == [ [ decide.NO_DEFAULT_TEXT ] ]

    def test_each_question_of_a_batch_is_settled_on_its_own( self, ready ):
        add( ready, "first", "answer", "a" )
        batch = ask_module.build_ask( "ask_multiple_choice", { "questions": [
            { "question": "first?", "header": "1", "options": [ { "label": "a" } ] },
            { "question": "other?", "header": "2", "options": [ { "label": "z (recommended)" } ] },
            { "question": "third?", "header": "3", "options": [ { "label": "y" } ] } ] } )
        result = decide.decide( _settings( ready ), batch, FakeJudge() )
        assert result[ "sources" ] == [ "sheet", "recommendation", "no_default" ]
        assert ( result[ "by" ], result[ "answers" ][ :2 ], len( result[ "judgments" ] ) ) == ( "no_default", [ "a", "z (recommended)" ], 3 )

    def test_an_open_question_is_answered_only_by_a_matching_answer( self, ready ):
        add( ready, "name", "answer", "call it the sheet" )
        open_ask = ask_module.build_ask( "converse", { "message": "name?" } )
        assert decide.decide( _settings( ready ), open_ask, FakeJudge() )[ "answers" ] == [ "call it the sheet" ]
        other = ask_module.build_ask( "converse", { "message": "why?" } )
        assert decide.decide( _settings( ready ), other, FakeJudge() )[ "by" ] == "no_default"
        add( ready, "name", "never", "x" )
        assert decide.decide( _settings( ready ), open_ask, FakeJudge() )[ "reason" ] == "a never entry covers this open question"

    def test_a_judge_failure_keeps_its_calls_and_takes_the_recommendation( self, ready ):
        result = decide.decide( _settings( ready ), _choice( "q", [ "a (recommended)" ] ), lambda *args: "nonsense" )
        assert result[ "by" ] == "recommendation" and result[ "reason" ].startswith( "judge:" )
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
