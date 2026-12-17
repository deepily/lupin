"""Unit tests for trying a demo's scenes out, with the model and the browser faked."""

import asyncio
import json
import subprocess
import sys

import pytest

from cosa.agents.demo_builder import explore as mod
from cosa.agents.demo_builder.config import DemoBuilderConfig
from cosa.agents.demo_narration.video_folder import CARDS, NARRATION
from cosa.rest import jwt_service
from lupin_mcp.demo_video import demo_replay
from lupin_mcp.demo_video.cards import read_cards
from lupin_mcp.demo_video.compose import find_anchor_times, split_anchored

CARD_SECONDS = ( 4.0, 4.0 )
FRAME        = { "title": "Logging out", "opening": "Here is how to log out.", "closing_title": "That is all", "closing": "Now you can log out." }


def _scenes( *names, length=120, notes="" ):
    return {
        "demo_id": "demo-1", "brief": "Show logout", "summary": "The logout button.", "audience": "operators", "length_seconds": length, "notes": notes,
        "scenes": [ { "number": number, "name": name, "shows": f"shows {name}", "kind": "facet" } for number, name in enumerate( names, start=1 ) ],
    }


def _steps( *says, selector="#menu" ):
    """A scene reply: a goto, then one click for each further line."""
    steps = [ { "name": "open", "action": "goto", "url": "/app/home", "say": says[ 0 ] } ]
    steps += [ { "name": f"press {n}", "action": "click", "selector": selector, "say": say } for n, say in enumerate( says[ 1: ], start=1 ) ]
    return { "steps": steps }


class Model:
    """Gives the next reply to each call, and keeps what it was asked."""

    def __init__( self, *replies ): self.replies, self.asked, self.prompts = list( replies ), [ ], [ ]

    async def call_with_json_output( self, system_prompt, user_message ):
        self.prompts.append( system_prompt )
        self.asked.append( user_message )
        reply = self.replies.pop( 0 )
        if isinstance( reply, Exception ): raise reply
        return reply


class Browser:
    """Replays a script on paper: five seconds a step, unless a step was told to fail."""

    def __init__( self, folder, step_seconds=5 ): self.folder, self.step_seconds, self.scripts, self.fails, self.unchanged = folder, step_seconds, [ ], [ ], { }

    async def __call__( self, script ):
        self.scripts.append( script )
        folder = self.folder / f"run-{len( self.scripts )}"
        folder.mkdir()
        report = { "status": "recorded", "denied": [ ] }
        for number, step in enumerate( script[ "steps" ], start=1 ):
            trouble = next( ( extra for check, extra in self.fails if check( script, step ) ), None )
            if trouble is not None:
                report = { "denied": [ ], **trouble( step[ "name" ] ) }
                break
            ( folder / demo_replay.still_name( number ) ).write_text( self.unchanged.get( step[ "name" ], step[ "name" ] ) )
        actions = [ { "step": step[ "name" ], "t": n * self.step_seconds, "target": "#menu" } for n, step in enumerate( script[ "steps" ] ) ]
        return { "report": report, "timeline": { "actions": actions, "last_action_seconds": len( actions ) * self.step_seconds }, "outline": { "controls": [ "a menu" ] }, "folder": folder }


def broke( name ): return { "status": "failed", "failed_step": name, "error": "TimeoutError: nothing there" }
def denied( name ): return { "status": "denied", "denied": [ { "step": name, "reason": "may delete" } ] }


@pytest.fixture
def browser( tmp_path ): return Browser( tmp_path )


def _explore( model, browser, scene_list, cards=CARD_SECONDS, cancelled=lambda: False, **over ):
    return asyncio.run( mod.explore_demo( model, browser, scene_list, DemoBuilderConfig( model="m", **over ), cards, cancelled ) )


# ---- the loop over scenes -------------------------------------------------------------------------------------

def test_every_scene_is_tried_then_all_are_replayed_together( browser ):
    model = Model( FRAME, _steps( "First.", "Open it." ), _steps( "Second.", "" ) )
    found, result = _explore( model, browser, _scenes( "Menu", "Logout" ) )
    assert [ [ step[ "name" ] for step in script[ "steps" ] ] for script in browser.scripts ] == [
        [ "1.1 open", "1.2 press 1" ], [ "2.1 open", "2.2 press 1" ], [ "1.1 open", "1.2 press 1", "2.1 open", "2.2 press 1" ] ]
    assert browser.scripts[ -1 ][ "title" ] == "Logging out" and browser.scripts[ -1 ][ "venue" ] == "7999"
    assert [ take.says for take in found.takes ] == [ { "1.1 open": "First.", "1.2 press 1": "Open it." }, { "2.1 open": "Second." } ]
    assert found.seconds == 4 + 4 + 20 and ( found.dropped, found.refused ) == ( [ ], [ ] ) and result[ "folder" ].name == "run-3"
    assert "All scenes: Menu; Logout" in model.asked[ 1 ] and "This scene: Menu. It shows: shows Menu" in model.asked[ 1 ]
    assert "Steps that worked" not in model.asked[ 1 ] and '"1.2 press 1"' in model.asked[ 2 ] and "He also wrote" not in model.asked[ 1 ]
    assert "for operators" in model.prompts[ 1 ]


def test_a_failed_try_goes_back_with_the_error_the_steps_and_the_page( browser ):
    browser.fails = [ ( lambda script, step: step.get( "selector" ) == "#wrong", broke ) ]
    model = Model( FRAME, _steps( "One.", "Two.", selector="#wrong" ), _steps( "One.", "Two." ) )
    found, _ = _explore( model, browser, _scenes( "Menu", notes="be brief" ) )
    assert len( found.takes ) == 1 and "He also wrote: be brief" in model.asked[ 1 ] and "last try" not in model.asked[ 1 ]
    assert "Your last try did not work: 1.2 press 1: TimeoutError: nothing there" in model.asked[ 2 ]
    assert '"#wrong"' in model.asked[ 2 ] and 'What the page showed when it stopped: {"controls": ["a menu"]}' in model.asked[ 2 ]


@pytest.mark.parametrize( "reply, said", [
    ( { }, "needs a list of steps" ), ( [ ], "needs a list of steps" ), ( { "steps": [ 1, 2 ] }, "needs a list of steps" ), ( { "steps": _steps( "x" )[ "steps" ] }, "2 to 12 steps, not 1" ),
    ( _steps( *[ "" ] * 13 ), "2 to 12 steps, not 13" ), ( { "steps": _steps( "", "" )[ "steps" ][ ::-1 ] }, "first step must be a goto" ),
    ( { "steps": [ _steps( "" )[ "steps" ][ 0 ], { "name": "x", "action": "hover", "selector": "#a" } ] }, "step 2" ),
    ( { "steps": [ _steps( "" )[ "steps" ][ 0 ], { "name": "x", "action": "click" } ] }, "selector" ), ( ValueError( "no JSON object" ), "no JSON object" ),
] )
def test_a_reply_that_cannot_be_used_costs_a_try_and_no_replay( browser, reply, said ):
    model = Model( FRAME, reply, _steps( "One.", "" ) )
    found, _ = _explore( model, browser, _scenes( "Menu" ) )
    assert len( found.takes ) == 1 and len( browser.scripts ) == 2 and said in model.asked[ 2 ] and "The steps you tried" not in model.asked[ 2 ]


def test_a_step_the_deny_list_refuses_never_reaches_the_browser_and_is_recorded( browser ):
    model = Model( FRAME, _steps( "One.", "", selector="#delete-row" ), _steps( "One.", "" ) )
    found, _ = _explore( model, browser, _scenes( "Menu" ) )
    ( refused, ) = found.refused
    assert ( refused[ "scene" ], refused[ "step" ] ) == ( "Menu", "1.2 press 1" ) and "delete" in refused[ "reason" ]
    assert all( step.get( "selector" ) != "#delete-row" for script in browser.scripts for step in script[ "steps" ] )
    assert refused[ "reason" ] in model.asked[ 2 ] and "What the page showed" not in model.asked[ 2 ]


def test_a_step_refused_in_the_browser_is_recorded_too( browser ):
    browser.fails = [ ( lambda script, step: step.get( "selector" ) == "#icon", denied ) ]
    found, _ = _explore( Model( FRAME, _steps( "One.", "", selector="#icon" ), _steps( "One.", "" ) ), browser, _scenes( "Menu" ) )
    assert found.refused == [ { "scene": "Menu", "step": "1.2 press 1", "reason": "may delete" } ]


def test_a_scene_no_try_can_show_is_left_out_with_the_last_reason( browser ):
    browser.fails = [ ( lambda script, step: step.get( "selector" ) == "#wrong", broke ) ]
    model = Model( FRAME, _steps( "", "", selector="#wrong" ), _steps( "", "", selector="#wrong" ), _steps( "One.", "" ) )
    found, _ = _explore( model, browser, _scenes( "Menu", "Logout" ), max_scene_tries=2 )
    assert [ take.scene[ "name" ] for take in found.takes ] == [ "Logout" ]
    assert found.dropped == [ { "number": 1, "name": "Menu", "reason": "no steps worked after 2 tries; the last problem was 1.2 press 1: TimeoutError: nothing there" } ]


def test_nothing_to_show_is_an_error_naming_every_scene( browser ):
    with pytest.raises( mod.ExploreError, match="no scene could be shown: Menu: no steps worked after 1 tries" ):
        _explore( Model( FRAME, { } ), browser, _scenes( "Menu" ), max_scene_tries=1 )


# ---- the length target ----------------------------------------------------------------------------------------

def test_the_first_scene_past_the_target_ends_the_list( browser ):
    model = Model( FRAME, _steps( "", "" ), _steps( "", "", "" ) )
    found, _ = _explore( model, browser, _scenes( "Menu", "Logout", "Theme", length=30 ) )
    assert [ take.scene[ "name" ] for take in found.takes ] == [ "Menu" ] and found.seconds == 18 and model.replies == [ ]
    assert [ ( entry[ "name" ], entry[ "reason" ] ) for entry in found.dropped ] == [
        ( "Logout", "it runs about 15 seconds and 12 were left of the 30 second target" ), ( "Theme", "not tried: the 30 second target was already filled by better scenes" ) ]


def test_a_scene_that_just_fits_is_kept( browser ):
    found, _ = _explore( Model( FRAME, _steps( "", "" ), _steps( "", "" ) ), browser, _scenes( "Menu", "Logout", length=28 ) )
    assert len( found.takes ) == 2 and found.seconds == 28 and found.dropped == [ ]


def test_the_best_scene_is_kept_even_when_it_alone_is_too_long( browser ):
    found, _ = _explore( Model( FRAME, _steps( "", "" ) ), browser, _scenes( "Menu", length=5 ) )
    assert len( found.takes ) == 1 and found.seconds == 18


def test_long_words_make_a_scene_longer_than_its_clicks():
    timeline = { "actions": [ { "step": "a", "t": 1 }, { "step": "a", "t": 2 }, { "step": "b", "t": 5 } ], "last_action_seconds": 6 }
    assert mod.narrated_seconds( timeline, { } ) == 6
    assert mod.narrated_seconds( timeline, { "a": "word " * 25 } ) == 1 + 10
    assert mod.narrated_seconds( timeline, { "a": "word " * 25, "b": "word" } ) == pytest.approx( 1 + 10 + 1, abs=0.05 )


def test_a_voice_runs_on_over_silent_steps():
    steps    = [ { "step": name, "t": t } for name, t in ( ( "a", 0 ), ( "b", 2 ), ( "c", 4 ), ( "d", 6 ) ) ]
    timeline = { "actions": steps, "last_action_seconds": 8 }
    assert mod.narrated_seconds( timeline, { "a": "word " * 10 } ) == 8
    assert mod.narrated_seconds( timeline, { "a": "word " * 20, "c": "word " * 5 } ) == pytest.approx( 8 + 4, abs=0.05 )


def test_a_joined_replay_that_runs_long_drops_its_last_scene( browser ):
    async def slow( script ):
        result = await browser( script )
        if len( script[ "steps" ] ) == 4: result[ "timeline" ][ "last_action_seconds" ] += 100
        return result
    found, result = _explore( Model( FRAME, _steps( "", "" ), _steps( "", "" ) ), slow, _scenes( "Menu", "Logout", length=60 ) )
    assert [ take.scene[ "name" ] for take in found.takes ] == [ "Menu" ] and found.seconds == 18 and result[ "folder" ].name == "run-4"
    assert found.dropped == [ { "number": 2, "name": "Logout", "reason": "all scenes together run about 128 seconds, over the 60 second target" } ]


def test_a_scene_that_breaks_after_the_others_is_left_out( browser ):
    browser.fails = [ ( lambda script, step: len( script[ "steps" ] ) == 4 and step[ "name" ] == "2.2 press 1", broke ) ]
    found, _ = _explore( Model( FRAME, _steps( "", "" ), _steps( "", "" ) ), browser, _scenes( "Menu", "Logout" ) )
    assert [ take.scene[ "name" ] for take in found.takes ] == [ "Menu" ]
    assert found.dropped[ 0 ][ "reason" ] == "it worked alone but not after the scenes before it: 2.2 press 1: TimeoutError: nothing there"


@pytest.mark.parametrize( "steps", [ 2, 4 ] )
def test_a_replay_that_fails_outside_any_step_stops_the_job( browser, steps ):
    browser.fails = [ ( lambda script, step: len( script[ "steps" ] ) == steps, lambda name: { "status": "failed", "error": "Error: the browser died" } ) ]
    model = Model( FRAME, _steps( "", "" ), _steps( "", "" ) )
    with pytest.raises( mod.ExploreError, match="the browser died" ): _explore( model, browser, _scenes( "Menu", "Logout" ) )


@pytest.mark.parametrize( "allowed, replays", [ ( 0, 0 ), ( 1, 1 ), ( 2, 2 ) ] )
def test_a_cancel_is_seen_before_each_scene_and_before_the_joined_replay( browser, allowed, replays ):
    asked = [ ]
    def cancelled():
        asked.append( 1 )
        return len( asked ) > allowed
    assert _explore( Model( FRAME, _steps( "", "" ), _steps( "", "" ) ), browser, _scenes( "Menu", "Logout" ), cancelled=cancelled ) is None
    assert len( browser.scripts ) == replays


# ---- the cards and the words ----------------------------------------------------------------------------------

@pytest.mark.parametrize( "reply, cards, frame", [
    ( FRAME, ( 4.0, 4.0 ), FRAME ),
    ( { "title": " A [b]\n c " }, ( 4.0, 4.0 ), { "title": "A b c", "opening": "", "closing_title": "", "closing": "" } ),
    ( FRAME, ( 0.0, 0.0 ), { **FRAME, "opening": "", "closing": "" } ),
    ( { **FRAME, "closing_title": None }, ( 4.0, 4.0 ), { **FRAME, "closing_title": "", "closing": "" } ),
] )
def test_words_over_a_card_that_is_not_shown_are_left_out( reply, cards, frame ):
    assert asyncio.run( mod.write_frame( Model( reply ), _scenes( "Menu" ), cards ) ) == frame


def test_a_demo_with_no_title_is_refused():
    with pytest.raises( ValueError, match="no title" ): asyncio.run( mod.write_frame( Model( { "title": " " } ), _scenes( "Menu" ), CARD_SECONDS ) )


def test_a_closing_card_that_is_not_there_takes_no_time( browser ):
    found, _ = _explore( Model( { "title": "T" }, _steps( "", "" ) ), browser, _scenes( "Menu" ) )
    assert found.seconds == 4 + 10


def test_a_marks_brackets_are_taken_out_of_what_the_model_wrote():
    steps, says = mod.read_scene( { "steps": [ { "name": "go [at x]", "action": "goto", "url": "/a", "selector": None, "say": "Look [at this]\nnow." },
                                               { "name": "n" * 99, "action": "wait_for", "selector": "#a", "say": " -- " } ] }, 3 )
    assert steps == [ { "name": "3.1 go at x", "action": "goto", "url": "/a" }, { "name": "3.2 " + "n" * 60, "action": "wait_for", "selector": "#a" } ]
    assert says == { "3.1 go at x": "Look at this now." }


# ---- the files ------------------------------------------------------------------------------------------------

@pytest.fixture
def build( browser, tmp_path, monkeypatch ):
    """Runs build_script with the fakes; returns the demo's folder and the summary."""
    monkeypatch.setattr( mod, "required_text", lambda key: "7999" )
    monkeypatch.setattr( mod, "required_non_negative_float", lambda key: 4.0 )
    def run( *replies, scenes=( "Menu", "Logout" ), cancelled=lambda: False ):
        directory = tmp_path / "demo-1"
        directory.mkdir()
        return directory, asyncio.run( mod.build_script( Model( *replies ), _scenes( *scenes ), directory, "u1", DemoBuilderConfig( model="m" ), cancelled, replay=browser ) )
    return run


def test_the_files_are_the_ones_narrate_and_the_recorder_read( build ):
    directory, summary = build( FRAME, _steps( "One.", "Two.", "", "Four." ), _steps( "Five.", "" ) )
    script = json.loads( ( directory / "script.json" ).read_text() )
    assert mod.demo_script.validate_script( script ) is script and mod.demo_script.denied_steps( script ) == [ ]
    text = ( directory / NARRATION ).read_text()
    assert text == ( "[at title] Here is how to log out.\n\n[at 1.1 open] One.\n\n[at 1.2 press 1] Two.\n\n[at 1.4 press 3] Four.\n\n[at 2.1 open] Five.\n\n"
                     "[at closing] Now you can log out.\n" )
    cards = read_cards( directory / CARDS )
    assert cards == { "title": { "heading": "Logging out", "lines": [ "For operators" ] }, "closing": { "heading": "That is all", "lines": [ ] },
                      "chapters": [ { "at": "1.1 open", "caption": "Menu" }, { "at": "2.1 open", "caption": "Logout" } ] }
    assert json.loads( ( directory / "exploration.json" ).read_text() ) == summary
    assert ( summary[ "target_seconds" ], summary[ "estimated_seconds" ] ) == ( 120, 38 )


def test_every_mark_and_chapter_finds_its_own_step( build ):
    directory, _ = build( FRAME, _steps( "One.", "Two." ), _steps( "Five.", "Six." ) )
    actions = [ { "step": step[ "name" ], "t": float( n ), "target": "#menu" } for n, step in enumerate( json.loads( ( directory / "script.json" ).read_text() )[ "steps" ] ) ]
    marks   = [ mark for mark in split_anchored( ( directory / NARRATION ).read_text() )[ 1 ] if mark not in ( "title", "closing" ) ]
    assert find_anchor_times( marks, actions ) == [ 0.0, 1.0, 2.0, 3.0 ]
    assert find_anchor_times( [ chapter[ "at" ] for chapter in read_cards( directory / CARDS )[ "chapters" ] ], actions ) == [ 0.0, 2.0 ]


def test_each_scene_has_two_or_three_stills_from_its_own_steps( build ):
    directory, summary = build( FRAME, _steps( "", "", "", "", "" ), _steps( "", "" ) )
    assert [ scene[ "stills" ] for scene in summary[ "scenes" ] ] == [
        [ "stills/scene-1-1.png", "stills/scene-1-2.png", "stills/scene-1-3.png" ], [ "stills/scene-2-1.png", "stills/scene-2-2.png" ] ]
    shown = [ ( directory / name ).read_text() for scene in summary[ "scenes" ] for name in scene[ "stills" ] ]
    assert shown == [ "1.1 open", "1.3 press 2", "1.5 press 4", "2.1 open", "2.2 press 1" ]


def test_a_step_that_changes_nothing_on_the_page_adds_no_still( build, browser ):
    browser.unchanged = { "1.2 press 1": "1.1 open" }
    directory, summary = build( FRAME, _steps( "", "", "" ), _steps( "", "" ) )
    assert [ len( scene[ "stills" ] ) for scene in summary[ "scenes" ] ] == [ 2, 2 ]
    assert [ ( directory / name ).read_text() for name in summary[ "scenes" ][ 0 ][ "stills" ] ] == [ "1.1 open", "1.3 press 2" ]


def test_a_demo_with_no_words_over_its_cards_has_no_card_marks( build ):
    directory, _ = build( { "title": "T" }, _steps( "One.", "" ), scenes=( "Menu", ) )
    assert ( directory / NARRATION ).read_text() == "[at 1.1 open] One.\n" and read_cards( directory / CARDS )[ "closing" ] is None


def test_a_cancelled_build_writes_nothing( build ):
    directory, summary = build( FRAME, cancelled=lambda: True )
    assert summary is None and list( directory.iterdir() ) == [ ]


def test_only_the_dev_server_is_explored( tmp_path, monkeypatch ):
    monkeypatch.setattr( mod, "required_text", lambda key: "8000" )
    with pytest.raises( mod.ExploreError, match="only on 7999; 'demo script default venue' is 8000" ):
        asyncio.run( mod.build_script( Model(), _scenes( "Menu" ), tmp_path, "u1", DemoBuilderConfig( model="m" ), lambda: False ) )


# ---- the replay process ---------------------------------------------------------------------------------------

def _process( wrote, code=0, stderr="", outline=True ):
    """A stand-in for subprocess.run that writes a replay's files and keeps the call."""
    calls = [ ]
    def run( argv, **kwargs ):
        calls.append( ( argv, kwargs ) )
        folder = mod.Path( argv[ -1 ] )
        if wrote:
            folder.mkdir()
            for name in [ "report.json", "timeline.json" ] + [ "outline.json" ] * outline: ( folder / name ).write_text( json.dumps( { "file": name } ) )
        return subprocess.CompletedProcess( argv, code, "", stderr )
    run.calls = calls
    return run


@pytest.mark.parametrize( "outline", [ True, False ] )
def test_the_token_goes_through_the_environment_only( tmp_path, outline ):
    run    = _process( True, outline=outline )
    result = mod.run_replay( { "title": "t", "steps": [ ] }, tmp_path / "look", "tok-123", 9, run=run )
    ( ( argv, kwargs ), ) = run.calls
    assert argv == [ sys.executable, "-m", "lupin_mcp.demo_video.demo_replay", str( tmp_path / "look.json" ), "--venue", "7999", "--explore", str( tmp_path / "look" ) ]
    assert kwargs[ "env" ][ "LUPIN_DEMO_TOKEN" ] == "tok-123" and kwargs[ "env" ][ "PYTHONPATH" ].endswith( "/src" ) and kwargs[ "timeout" ] == 9
    assert all( "tok-123" not in path.read_text() for path in tmp_path.rglob( "*.json" ) )
    assert result == { "report": { "file": "report.json" }, "timeline": { "file": "timeline.json" }, "outline": { "file": "outline.json" } if outline else None, "folder": tmp_path / "look" }


@pytest.mark.parametrize( "stderr, said", [ ( "noise\ndemo replay: no token\n", "could not run: demo replay: no token" ), ( "", "could not run: exit code 1" ) ] )
def test_a_replay_that_wrote_no_report_says_why( tmp_path, stderr, said ):
    with pytest.raises( mod.ExploreError, match=said ): mod.run_replay( { }, tmp_path / "look", "t", 9, run=_process( False, 1, stderr ) )


def test_a_replay_that_hangs_is_an_error( tmp_path ):
    def run( argv, **kwargs ): raise subprocess.TimeoutExpired( argv, 9 )
    with pytest.raises( mod.ExploreError, match="within 9 seconds" ): mod.run_replay( { }, tmp_path / "look", "t", 9, run=run )


def test_the_real_replay_process_starts_and_is_refused_without_a_usable_script( tmp_path ):
    with pytest.raises( mod.ExploreError, match="could not run: steps must be a non-empty list" ): mod.run_replay( { "steps": [ ] }, tmp_path / "look", "t", 60 )


def test_each_replay_signs_in_as_the_owner_with_a_fresh_token_and_folder( tmp_path, monkeypatch ):
    users, ran = { "u1": { "id": "u1", "email": "rick@example.com", "roles": [ "admin" ] } }, [ ]
    monkeypatch.setattr( mod, "get_user_by_id", users.get )
    monkeypatch.setattr( jwt_service, "create_access_token", lambda *who: f"{who}-{len( ran )}" )
    monkeypatch.setattr( mod, "run_replay", lambda *call: ran.append( call ) )
    replay = mod.make_replay( "u1", tmp_path, 9 )
    for script in ( "a", "b" ): asyncio.run( replay( script ) )
    who = ( "u1", "rick@example.com", [ "admin" ] )
    assert ran == [ ( "a", tmp_path / "replay-1", f"{who}-0", 9 ), ( "b", tmp_path / "replay-2", f"{who}-1", 9 ) ]
    with pytest.raises( mod.ExploreError, match="no longer exists" ): asyncio.run( mod.make_replay( "u2", tmp_path, 9 )( "a" ) )
