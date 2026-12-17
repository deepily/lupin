"""Unit tests for the script card and for recording the approved script."""

import asyncio
import json

import pytest

from cosa.agents.demo_builder import cosa_interface
from cosa.agents.demo_builder import explore
from cosa.agents.demo_builder import script_card as mod
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.utils import agent_notification_dispatcher as dispatcher_mod
from lupin_cli.notifications.notification_models import NotificationResponse, ResponseType
from lupin_mcp.demo_video.compose import split_anchored

LINES   = [ { "at": "title", "scene": "Opening card", "say": "Here it is." }, { "at": "1.2 press", "scene": "Scene 1, Menu", "say": "" } ]
SUMMARY = { "target_seconds": 60, "estimated_seconds": 39.4, "lines": LINES,
            "scenes": [ { "number": 1, "name": "Menu", "seconds": 20.2, "steps": [ "1.1 open", "1.2 press" ], "stills": [ "stills/scene-1-1.png", "stills/scene-1-2.png" ] } ],
            "dropped": [ { "number": 2, "name": "Footer", "reason": "it ran long" } ], "refused": [ { "scene": "Footer", "step": "2.1 press", "reason": "may delete" } ] }


@pytest.fixture
def demo( tmp_path, monkeypatch ):
    root = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    directory = root / "v1/demo-1"
    directory.mkdir( parents=True )
    ( directory / explore.SCRIPT_NAME ).write_text( json.dumps( { "title": "Logging out", "venue": "7999", "steps": [ ] } ) )
    return directory


def test_the_card_has_a_box_per_line_and_one_for_the_yes( demo ):
    questions, abstract = mod.build_script_card( demo, SUMMARY, LINES )
    assert [ ( q[ "header" ], q[ "default_value" ] ) for q in questions ] == [ ( "title", "Here it is." ), ( "1.2 press", "-" ), ( "Record", "yes" ) ]
    assert questions[ 1 ][ "question" ] == 'Scene 1, Menu: the words at "1.2 press"'
    assert abstract.split( "\n\n" ) == [
        "About 39 seconds long, for a target of 1 minute. Edit any line; a lone dash makes it silent. Recording buys no speech.",
        "- Scene 1, Menu: about 20 seconds. [picture 1](/app/docs?path=lupin/io/demo-videos/v1/demo-1/stills/scene-1-1.png), "
        "[picture 2](/app/docs?path=lupin/io/demo-videos/v1/demo-1/stills/scene-1-2.png)",
        "- Left out: Footer. Why: it ran long.", "- Refused step in Footer: 2.1 press. Why: may delete." ]


def test_a_problem_with_the_last_answer_comes_first( demo ):
    assert mod.build_script_card( demo, SUMMARY, LINES, "Please say yes or no." )[ 1 ].startswith( "**Please say yes or no.**\n\nAbout" )


@pytest.mark.parametrize( "said,record", [ ( "yes", True ), ( " Yes. ", True ), ( "no", False ), ( "No!", False ), ( "neither", None ), ( "yesterday", None ), ( "", None ) ] )
def test_only_a_plain_yes_records( said, record ):
    got, lines, problem = mod.read_script_answers( { "title": "Hello.", "1.2 press": "-", "Record": said }, LINES, 5000 )
    assert got is record and [ line[ "say" ] for line in lines ] == [ "Hello.", "" ] and bool( problem ) == ( record is None )
    assert [ line[ "say" ] for line in LINES ] == [ "Here it is.", "" ]


@pytest.mark.parametrize( "said, record, problem", [
    ( "yes [comment: cut scene two first]", None, 'You wrote "cut scene two first". This card can only change words. Say yes alone to record it as it is, or no to stop.' ),
    ( "no [comment: wrong feature]", False, "You wrote: wrong feature" ) ] )
def test_a_comment_beside_the_answer_is_never_lost( said, record, problem ):
    got, _, why = mod.read_script_answers( { "title": "Hello.", "1.2 press": "-", "Record": said }, LINES, 5000 )
    assert ( got, why ) == ( record, problem )


def test_the_limit_is_the_length_of_the_file_narrate_would_read():
    answers = { "title": "Hello.", "1.2 press": "-", "Record": "yes" }
    length  = len( "[at title] Hello.\n" )
    assert mod.read_script_answers( answers, LINES, length )[ 0 ] is True
    record, _, problem = mod.read_script_answers( answers, LINES, length - 1 )
    assert record is None and f"{length} characters" in problem


@pytest.mark.parametrize( "answers,missing", [ ( { }, "title, 1.2 press, Record" ), ( { "title": "a", "1.2 press": "b" }, "Record" ) ] )
def test_answers_that_do_not_hold_every_box_are_refused( answers, missing ):
    with pytest.raises( RuntimeError, match=f"missing: {missing}$" ): mod.read_script_answers( answers, LINES, 5000 )


def test_the_saved_talk_track_is_one_the_narration_step_reads( demo ):
    _, lines, _ = mod.read_script_answers( { "title": "One. Two [at x].", "1.2 press": "Three.", "Record": "yes" }, LINES, 5000 )
    mod.save_lines( demo, lines )
    assert split_anchored( ( demo / "narration.txt" ).read_text() ) == ( [ "One.", "Two at x .", "Three." ], [ "title", None, "1.2 press" ] )


# ---- recording ------------------------------------------------------------------------------------------------

def _replay( report, seen ):
    """A replay that leaves a recording in the job's own scratch folder, beside a still."""
    def make( user_id, scratch, timeout ):
        from pathlib import Path
        async def replay( script ):
            folder = Path( scratch ) / "replay-1"
            folder.mkdir()
            for name in ( "video.webm", "still-1.png" ): ( folder / name ).write_text( name )
            seen.append( ( user_id, timeout, script[ "title" ], folder ) )
            return { "report": report, "folder": folder, "timeline": { "demo_id": "replay-1", "tail_seconds": 0.5 } }
        return replay
    return make


def test_a_recording_puts_the_video_timeline_and_title_in_the_folder( demo, monkeypatch ):
    seen = [ ]
    monkeypatch.setattr( explore, "make_replay", _replay( { "status": "recorded" }, seen ) )
    asyncio.run( mod.record_demo( demo, "u1", 30, lambda: False ) )
    assert sorted( path.name for path in demo.iterdir() ) == [ "script.json", "timeline.json", "title.txt", "video.webm" ]
    assert ( demo / "video.webm" ).read_text() == "video.webm" and ( demo / "title.txt" ).read_text() == "Logging out\n"
    assert json.loads( ( demo / "timeline.json" ).read_text() ) == { "demo_id": "demo-1", "tail_seconds": 0.5 }
    ( ( user_id, timeout, title, folder ), ) = seen
    assert ( user_id, timeout, title, folder.exists() ) == ( "u1", 30, "Logging out", False )


def test_the_video_lands_last_and_in_one_move( demo, tmp_path, monkeypatch ):
    moved, replace = [ ], mod.os.replace
    def watch( source, target ):
        if mod.Path( target ).name == "video.webm": moved.append( ( sorted( path.name for path in demo.iterdir() ), mod.Path( source ).read_text() ) )
        replace( source, target )
    monkeypatch.setattr( mod.os, "replace", watch )
    assert asyncio.run( mod.record_demo( demo, "u1", 30, lambda: False, _replay( { "status": "recorded" }, [ ] )( "u1", tmp_path, 30 ) ) ) is True
    assert moved == [ ( [ ".video.webm.partial", "script.json", "timeline.json", "title.txt" ], "video.webm" ) ]


def test_a_cancel_during_the_replay_writes_nothing( demo, tmp_path ):
    assert asyncio.run( mod.record_demo( demo, "u1", 30, lambda: True, _replay( { "status": "recorded" }, [ ] )( "u1", tmp_path, 30 ) ) ) is False
    assert [ path.name for path in demo.iterdir() ] == [ "script.json" ]


def test_a_title_that_cannot_be_written_leaves_no_video( demo, tmp_path, monkeypatch ):
    def refuse( directory, title ): raise OSError( "disk full" )
    monkeypatch.setattr( folders, "write_title", refuse )
    with pytest.raises( OSError, match="disk full" ): asyncio.run( mod.record_demo( demo, "u1", 30, lambda: False, _replay( { "status": "recorded" }, [ ] )( "u1", tmp_path, 30 ) ) )
    assert not ( demo / "video.webm" ).exists()


@pytest.mark.parametrize( "report,why", [
    ( { "status": "failed", "denied": [ ], "failed_step": "1.2 press", "error": "nothing there" }, "stopped at 1.2 press: nothing there" ),
    ( { "status": "failed", "denied": [ ], "error": "no browser" }, "stopped at the start: no browser" ) ] )
def test_a_recording_that_stops_leaves_no_video( demo, tmp_path, report, why ):
    replay = _replay( report, [ ] )( "u1", tmp_path, 30 )
    with pytest.raises( explore.ExploreError, match=why ): asyncio.run( mod.record_demo( demo, "u1", 30, lambda: False, replay ) )
    assert [ path.name for path in demo.iterdir() ] == [ "script.json" ]


# ---- the card on its way out ----------------------------------------------------------------------------------

def test_the_card_goes_out_as_text_boxes_only_a_person_may_answer( demo, monkeypatch ):
    sent = [ ]
    def send( request, **kwargs ):
        sent.append( request )
        return NotificationResponse( status="responded", exit_code=0, response_value=json.dumps( { "answers": { "title": "Hi." } } ), default_used=False )
    monkeypatch.setattr( dispatcher_mod, "_notify_user_sync", send )
    monkeypatch.setattr( cosa_interface, "TARGET_USER", "rick@example.com" )
    questions, abstract = mod.build_script_card( demo, SUMMARY, LINES )
    assert asyncio.run( cosa_interface.edit_texts( questions, "Ready.", timeout=9, abstract=abstract ) ) == { "answers": { "title": "Hi." } }
    ( request, ) = sent
    assert request.response_type == ResponseType.OPEN_ENDED_BATCH and request.human_only and request.message == "Ready."
    assert ( request.target_user, request.timeout_seconds, request.abstract, request.sender_id ) == ( "rick@example.com", 9, abstract, cosa_interface.SENDER_ID )
    assert request.response_options[ "questions" ] == [ { "question": q[ "question" ], "header": q[ "header" ], "input_type": "text", "default_value": q[ "default_value" ] } for q in questions ]
