"""Chart notes: saving, answering, the waiting file, the notes door and the view."""

import json
import os
import time

import pytest

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import checks
from cosa.agents.process_explainer import notes
from cosa.agents.process_explainer import run_folder as runs
from tests.unit.test_process_explainer_checks import REPO, StandIn
from tests.unit.test_process_explainer_run_folder import BAD_IDS, RUN_ID, client, site, snapshot  # noqa: F401 -- site is a fixture

SCENES = [ "a-tap", "a-restart" ]


def send( site, texts=None, run_id=RUN_ID, as_admin=True ):
    body = { "notes": [ { "scene": name, "text": text } for name, text in ( texts or { "a-tap": "The arrow points the wrong way." } ).items() ] }
    return ( client( admin=as_admin ) ).post( "/api/explainers/notes", params={ "id": run_id }, json=body )


def view( site ):
    return client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()


# ---- saving

def test_save_notes_keeps_one_trimmed_text_per_scene( site ):
    saved = notes.save_notes( site.run, SCENES, { "a-tap": "  wrong arrow \n" } )
    assert ( saved[ "notes" ], saved[ "answered_by" ] ) == ( { "a-tap": "wrong arrow", "a-restart": "" }, None )
    assert notes.read_notes( site.run ) == saved and saved[ "sent_at" ].endswith( "+00:00" )


def test_a_scene_the_run_lacks_and_all_empty_notes_are_refused_and_write_nothing( site ):
    with pytest.raises( notes.NotesRefused, match="no scene called nope" ):
        notes.save_notes( site.run, SCENES, { "nope": "x" } )
    with pytest.raises( notes.NotesRefused, match="every note is empty" ):
        notes.save_notes( site.run, SCENES, { "a-tap": "  " } )
    assert notes.read_notes( site.run ) is None


def test_unanswered_notes_may_be_replaced_but_answered_ones_may_not( site ):
    notes.save_notes( site.run, SCENES, { "a-tap": "one" } )
    assert notes.save_notes( site.run, SCENES, { "a-restart": "two" } )[ "notes" ] == { "a-tap": "", "a-restart": "two" }
    assert notes.mark_answered( site.run, "demo-new" ) is True
    before = ( site.run / notes.NOTES_NAME ).read_bytes()
    with pytest.raises( notes.NotesRefused, match="already answered" ):
        notes.save_notes( site.run, SCENES, { "a-tap": "three" } )
    assert ( site.run / notes.NOTES_NAME ).read_bytes() == before


def test_mark_answered_writes_only_into_unanswered_notes( site ):
    assert notes.mark_answered( site.run, "demo-new" ) is False and not ( site.run / notes.NOTES_NAME ).exists()
    notes.save_notes( site.run, SCENES, { "a-tap": "one" } )
    assert notes.mark_answered( site.run, "demo-new" ) is True
    assert notes.mark_answered( site.run, "demo-other" ) is False
    assert notes.read_notes( site.run )[ "answered_by" ] == "demo-new"
    assert notes.is_unanswered( notes.read_notes( site.run ) ) is False
    assert notes.is_unanswered( None ) is False
    assert notes.is_unanswered( { "answered_by": None } ) is True


# ---- the waiting file

def test_the_waiting_file_is_fresh_for_a_minute_and_reading_it_changes_nothing( site ):
    assert notes.claude_is_working( site.run ) is False
    notes.touch_waiting( site.run )
    path = site.run / notes.WAITING_NAME
    assert notes.claude_is_working( site.run ) is True
    os.utime( path, ( time.time() - 59, time.time() - 59 ) )
    assert notes.claude_is_working( site.run ) is True
    os.utime( path, ( time.time() - 61, time.time() - 61 ) )
    mtime = path.stat().st_mtime_ns
    assert notes.claude_is_working( site.run ) is False and path.stat().st_mtime_ns == mtime
    assert notes.claude_is_working( site.run, now=path.stat().st_mtime + 10 ) is True


def test_waiting_refreshes_the_file_at_every_look_returns_the_notes_and_removes_the_file( site ):
    looks = []
    def sleep( seconds ):
        looks.append( ( ( site.run / notes.WAITING_NAME ).exists(), seconds ) )
        if len( looks ) == 2: notes.save_notes( site.run, SCENES, { "a-tap": "late" } )
    held = notes.wait_for_notes( site.run, timeout_s=100, interval_s=7, sleep=sleep, clock=lambda: 0 )
    assert held[ "notes" ][ "a-tap" ] == "late" and looks == [ ( True, 7 ), ( True, 7 ) ]
    assert not ( site.run / notes.WAITING_NAME ).exists()


def test_waiting_ignores_answered_notes_and_gives_up_at_the_timeout( site ):
    notes.save_notes( site.run, SCENES, { "a-tap": "old" } )
    notes.mark_answered( site.run, "demo-new" )
    ticks = iter( [ 0, 1, 2, 3 ] )
    assert notes.wait_for_notes( site.run, timeout_s=2, interval_s=1, sleep=lambda s: None, clock=lambda: next( ticks ) ) is None
    assert not ( site.run / notes.WAITING_NAME ).exists()


def test_the_waiting_command_prints_the_notes_a_sentence_or_its_usage( site, capsys, monkeypatch ):
    assert notes.main( [] ) == 2 and "usage:" in capsys.readouterr().out
    notes.save_notes( site.run, SCENES, { "a-tap": "wrong arrow" } )
    assert notes.main( [ str( site.run ) ] ) == 0
    assert capsys.readouterr().out == "a-tap: wrong arrow\n"
    monkeypatch.setattr( notes, "wait_for_notes", lambda directory: None )
    assert notes.main( [ str( site.run ) ] ) == 1 and "No notes arrived" in capsys.readouterr().out
    monkeypatch.setattr( "sys.argv", [ "notes" ] )
    assert notes.main() == 2


def test_the_module_runs_as_a_command( site ):
    import subprocess, sys
    done = subprocess.run( [ sys.executable, "-m", "cosa.agents.process_explainer.notes" ], capture_output=True, text=True,
                           env={ **os.environ, "PYTHONPATH": os.path.join( os.environ[ "LUPIN_ROOT" ], "src" ) } )
    assert ( done.returncode, "usage:" in done.stdout ) == ( 2, True )


# ---- the door

def test_the_door_refuses_a_non_admin_before_reading_a_file( site, monkeypatch ):
    monkeypatch.setattr( runs, "find_run_folder", lambda *args: pytest.fail( "a file was read" ) )
    assert send( site, as_admin=False ).status_code == 403


@pytest.mark.parametrize( "make", [ make for make in BAD_IDS.values() ], ids=BAD_IDS.keys() )
def test_the_door_gives_every_bad_id_the_same_refusal_and_changes_no_file( site, make ):
    run_id = make( site )
    if not isinstance( run_id, str ): pytest.skip( "a query string id is always a string" )
    before = snapshot( site.root_of_videos )
    answer = send( site, run_id=run_id )
    assert ( answer.status_code, answer.json() ) == ( 404, { "detail": { "code": "not_found", "message": runs.NOT_A_RUN } } )
    assert snapshot( site.root_of_videos ) == before


def test_the_door_saves_the_notes( site ):
    answer = send( site )
    assert answer.status_code == 200
    assert ( answer.json()[ "notes" ], answer.json()[ "answered_by" ] ) == ( { "a-tap": "The arrow points the wrong way.", "a-restart": "" }, None )
    assert notes.read_notes( site.run ) == answer.json()


@pytest.mark.parametrize( "texts, message", [ ( { "nope": "x" }, "no scene called nope" ), ( { "a-tap": "" }, "every note is empty" ) ] )
def test_the_door_refuses_bad_notes_and_writes_nothing( site, texts, message ):
    before = snapshot( site.root_of_videos )
    answer = send( site, texts )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "notes_refused" ) and message in answer.json()[ "detail" ][ "message" ]
    assert snapshot( site.root_of_videos ) == before


def test_the_door_refuses_notes_that_a_new_run_answered( site ):
    send( site )
    notes.mark_answered( site.run, "demo-new" )
    assert send( site ).status_code == 409


def test_the_door_refuses_a_field_it_does_not_know( site ):
    answer = client().post( "/api/explainers/notes", params={ "id": RUN_ID }, json={ "notes": [ { "scene": "a-tap", "text": "x", "extra": 1 } ] } )
    assert answer.status_code == 422 and notes.read_notes( site.run ) is None


# ---- what the view says

def test_the_view_has_no_notes_until_they_are_sent( site ):
    assert view( site )[ "notes" ] is None


def test_the_view_shows_sent_notes_with_the_waiting_file_fresh_and_old( site ):
    send( site )
    shown = view( site )[ "notes" ]
    assert ( shown[ "texts" ][ "a-tap" ], shown[ "answered_by" ], shown[ "claude_working" ] ) == ( "The arrow points the wrong way.", None, False )
    notes.touch_waiting( site.run )
    assert view( site )[ "notes" ][ "claude_working" ] is True
    old = time.time() - 120
    os.utime( site.run / notes.WAITING_NAME, ( old, old ) )
    assert view( site )[ "notes" ][ "claude_working" ] is False


def test_the_view_links_the_answer_and_stops_saying_claude_is_working( site ):
    send( site )
    notes.touch_waiting( site.run )
    notes.mark_answered( site.run, "demo-20261217T170000Z-beef" )
    shown = view( site )[ "notes" ]
    assert ( shown[ "answered_by" ], shown[ "claude_working" ] ) == ( "demo-20261217T170000Z-beef", False )


def test_narrate_is_not_offered_once_notes_were_sent_even_when_the_checks_passed( site ):
    checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=StandIn() )
    assert view( site )[ "may_narrate" ] is True
    send( site )
    body = view( site )
    assert body[ "may_narrate" ] is False and body[ "why_not" ].startswith( "Notes were sent about this run's charts" )



# ---- a notes.json that is missing a key reads the same everywhere

@pytest.mark.parametrize( "held, texts", [ ( { }, { } ), ( { "sent_at": "x" }, { } ), ( { "notes": "bad" }, { } ), ( { "notes": [ 1 ] }, { } ),
                                           ( { "notes": { "a-tap": 7, "a-restart": "ok" } }, { "a-tap": "", "a-restart": "ok" } ),
                                           ( { "answered_by": "demo-new" }, { } ) ], ids=[ "empty", "no notes key", "text for notes", "list for notes", "a note that is no text", "answered only" ] )
def test_a_notes_file_with_a_missing_key_reads_the_same_in_the_view_and_in_the_narration_rule( site, held, texts ):
    ( site.run / notes.NOTES_NAME ).write_text( json.dumps( held ) )
    checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=StandIn() )
    answer = client().get( "/api/explainers/preview", params={ "id": RUN_ID } )
    assert answer.status_code == 200
    shown = answer.json()
    assert ( shown[ "notes" ][ "texts" ], shown[ "notes" ][ "sent_at" ], shown[ "notes" ][ "answered_by" ] ) == ( texts, held.get( "sent_at" ), held.get( "answered_by" ) )
    assert ( shown[ "may_narrate" ], shown[ "why_not" ].startswith( "Notes were sent" ) ) == ( False, True )
    assert runs.narration_refusal( site.run, json.loads( ( site.run / runs.RUN_NAME ).read_text() ), site.repos ).startswith( "Notes were sent" )


@pytest.mark.parametrize( "text", [ "[]", "{ not json", "7" ] )
def test_a_notes_file_that_is_no_object_counts_as_no_notes_in_both_places( site, text ):
    ( site.run / notes.NOTES_NAME ).write_text( text )
    checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=StandIn() )
    assert notes.read_notes( site.run ) is None
    shown = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( shown[ "notes" ], shown[ "may_narrate" ] ) == ( None, True )


def test_the_run_that_answers_notes_may_be_narrated_and_the_old_run_may_not( site ):
    checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=StandIn() )
    send( site )
    newer = site.root_of_videos / "v1" / "demo-20261217T180000Z-beef"
    newer.mkdir()
    runs.start_run( newer, "px-2", f"{REPO}/docs/snooze.scenes.json", site.scene.read_bytes(), RUN_ID, False )
    checks.check_explainer( newer / runs.SCENES_NAME, site.repos, newer, config=site.config, agy_bin=str( site.agy ), runner=StandIn() )
    notes.mark_answered( site.run, newer.name )
    old = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    new = client().get( "/api/explainers/preview", params={ "id": newer.name } ).json()
    assert ( old[ "may_narrate" ], old[ "notes" ][ "answered_by" ] ) == ( False, newer.name )
    assert ( new[ "may_narrate" ], new[ "answers" ], new[ "notes" ] ) == ( True, RUN_ID, None )


def test_additions_accumulate_once_each_and_a_broken_file_starts_afresh( tmp_path ):
    one, two = { "scene": "a", "text": "One." }, { "scene": "b", "text": "Two." }
    assert notes.save_additions( tmp_path, [ one ] )[ "add_to_document" ] == [ one ]
    assert notes.save_additions( tmp_path, [ one, two ] )[ "add_to_document" ] == [ one, two ]
    ( tmp_path / notes.ADDITIONS_NAME ).write_text( '{ "add_to_document": "nonsense" }' )
    assert notes.save_additions( tmp_path, [ two ] )[ "add_to_document" ] == [ two ]


def test_only_a_file_of_document_sentences_alone_holds_nothing_up( tmp_path ):
    assert notes.read_chart_notes( tmp_path ) is None
    notes.save_notes( tmp_path, [ "a" ], {}, [ { "scene": "a", "text": "One." } ] )
    assert notes.read_chart_notes( tmp_path ) is None and notes.read_notes( tmp_path ) is not None
    notes.save_notes( tmp_path, [ "a" ], { "a": "Move it." }, [ { "scene": "a", "text": "One." } ] )
    assert notes.read_chart_notes( tmp_path )[ "notes" ] == { "a": "Move it." }
    ( tmp_path / notes.NOTES_NAME ).write_text( "{}" )
    assert notes.read_chart_notes( tmp_path ) is not None


def test_an_answered_file_of_additions_is_still_given_so_the_run_links_its_answer( tmp_path ):
    held = { "sent_at": "2027-01-01T00:00:00+00:00", "notes": { "a": "" }, "answered_by": "demo-new", "add_to_document": [ { "scene": "a", "text": "t" } ] }
    ( tmp_path / notes.NOTES_NAME ).write_text( json.dumps( held ), encoding="utf-8" )
    assert notes.read_chart_notes( tmp_path )[ "answered_by" ] == "demo-new"
