"""
The preview viewer's Submit: the scenes' order, words, settings and notes, saved at once.

Edits queue a new preview. A chart note leaves the run for the skill's session; a sentence to add to the document goes to it beside the preview.
"""

import json

import pytest

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import checks, edits, typed
from cosa.agents.process_explainer import notes
from cosa.agents.process_explainer import run_folder as runs
from cosa.rest import user_service
from cosa.rest.routers import explainers
from cosa.utils.file_hash import file_sha256
from tests.unit.test_process_explainer_checks import scene_data
from tests.unit.test_process_explainer_redraw import LINES, Flow, copy_of, door, run_of  # noqa: F401 -- door is a fixture
from tests.unit.test_process_explainer_run_folder import ADMIN, RUN_ID, client, site, snapshot  # noqa: F401 -- site is a fixture
from tests.unit.test_process_explainer_scenes import repo, repos, small  # noqa: F401 -- repo and repos are fixtures

PERSON = ADMIN[ "email" ]


@pytest.fixture( autouse=True )
def told( monkeypatch ):
    """Every message the route would send the pickup seat; no case reaches a live seat."""
    sent = []
    monkeypatch.setattr( explainers, "tell_the_seat", lambda run_id, notes_sent, additions: sent.append( ( run_id, notes_sent, additions ) ) or True )
    return sent


def tab( name="a-tap", boxes=None, **over ):
    """One scene's tab as the page sends it, unchanged unless told."""
    held = { "a-tap": LINES, "a-restart": [ "A restart loses nothing." ] }
    return { "name": name, "boxes": list( held.get( name, [ "One sentence." ] ) if boxes is None else boxes ),
             "pause": None, "key_point": "", "key_point_page": False, "note": "", **over }


def both(): return [ tab( "a-tap" ), tab( "a-restart" ) ]


def submit( site, scenes=None, sha=None, **more ):
    body = { "scenes_sha256": sha or file_sha256( site.run / runs.SCENES_NAME ), "scenes": both() if scenes is None else scenes, **more }
    return site.client.post( "/api/explainers/submit", params={ "id": RUN_ID }, json=body )


def applied( data, shown, dropped=(), repos=None ): return edits.apply_submission( data, shown, list( dropped ), PERSON, repos, "Mr. Radio" )


# ---- the tabs turned into a scene file

def test_unchanged_tabs_leave_the_data_as_it_was( site ):
    assert applied( scene_data(), both(), repos=site.repos ) == scene_data()


def test_only_a_sentence_that_differs_is_marked_as_the_persons( site ):
    changed = applied( scene_data(), [ tab( boxes=[ LINES[ 0 ] + " It rings.", "The server holds it." ] ), tab( "a-restart" ) ], repos=site.repos )
    assert changed[ "scenes" ][ 0 ][ "lines" ] == [
        { "text": LINES[ 0 ], "on": [ "phone", "server" ] },
        { "text": "It rings.", "on": [ "phone", "server" ], "written_by": PERSON },
        { "text": "The server holds it.", "written_by": PERSON },
    ]


def test_the_scenes_take_the_new_order_and_the_dropped_ones_go( site ):
    turned = applied( scene_data(), both()[ ::-1 ], repos=site.repos )
    assert [ scene[ "name" ] for scene in turned[ "scenes" ] ] == [ "a-restart", "a-tap" ]
    left = applied( scene_data(), [ tab( "a-restart" ) ], [ "a-tap" ], repos=site.repos )
    assert [ scene[ "name" ] for scene in left[ "scenes" ] ] == [ "a-restart" ]


@pytest.mark.parametrize( "shown, dropped", [
    ( [ tab() ], [] ),
    ( [ tab(), tab( "a-restart" ) ], [ "a-tap" ] ),
    ( [ tab(), tab() ], [] ),
    ( [ tab(), tab( "a-restart" ) ], [ "nowhere" ] ),
    ( [ tab( boxes=LINES[ :1 ] ), tab( "a-restart" ) ], [] ),
], ids=[ "a scene in neither list", "a scene in both", "a scene twice", "an unknown name", "a box missing" ] )
def test_a_submit_that_does_not_match_what_was_shown_is_refused( shown, dropped ):
    with pytest.raises( ValueError, match=f"^{edits.NOT_AS_SHOWN}$" ):
        applied( scene_data(), shown, dropped )


def test_the_settings_are_written_and_the_key_point_is_marked( site ):
    first = tab( pause=2.5, key_point=" Keep this. ", key_point_page=True )
    held  = applied( scene_data(), [ first, tab( "a-restart" ) ], repos=site.repos )
    scene = held[ "scenes" ][ 0 ]
    assert { key: scene[ key ] for key in ( "pause", "key_point", "key_point_by", "key_point_page" ) } == {
        "pause": 2.5, "key_point": "Keep this.", "key_point_by": PERSON, "key_point_page": True }
    held[ "scenes" ][ 0 ][ "key_point_by" ] = "someone before"
    again = edits.apply_submission( held, [ first, tab( "a-restart" ) ], [], PERSON, site.repos, "Mr. Radio" )
    assert again == held                                                     # settings left as they were keep their mark
    cleared = edits.apply_submission( held, [ tab(), tab( "a-restart" ) ], [], PERSON, site.repos, "Mr. Radio" )[ "scenes" ][ 0 ]
    assert "pause" not in cleared and "key_point" not in cleared and "key_point_by" not in cleared and cleared[ "key_point_page" ] is False


def motions( data ): return [ ( scene[ "name" ], scene[ "motion" ] ) for scene in data[ "scenes" ] ]


def turned( repos, names, dropped=() ):
    """The two-state file of three scenes, submitted in the order named."""
    return applied( small(), [ tab( name ) for name in names ], dropped, repos=repos )


def test_a_drag_in_a_two_state_file_switches_build_and_morph_to_fit( repos ):
    assert motions( small() ) == [ ( "first", "build" ), ( "second", "trace" ), ( "third", "morph" ) ]
    assert motions( turned( repos, [ "third", "first", "second" ] ) ) == [ ( "third", "build" ), ( "first", "morph" ), ( "second", "trace" ) ]
    assert motions( turned( repos, [ "first", "third", "second" ] ) ) == [ ( "first", "build" ), ( "third", "morph" ), ( "second", "trace" ) ]
    assert motions( turned( repos, [ "second", "third" ], [ "first" ] ) ) == [ ( "second", "trace" ), ( "third", "morph" ) ]


def test_a_morph_left_beside_its_own_state_becomes_a_build( repos ):
    data = small()
    data[ "scenes" ].append( { **data[ "scenes" ][ 2 ], "name": "fourth", "motion": "build" } )
    names = [ "first", "second", "fourth", "third" ]
    assert motions( applied( data, [ tab( name ) for name in names ], repos=repos ) ) == [
        ( "first", "build" ), ( "second", "trace" ), ( "fourth", "morph" ), ( "third", "build" ) ]


def test_a_scene_that_cannot_be_fixed_is_refused_by_its_name( repos ):
    data = small()
    data[ "elements" ][ "late" ][ "after" ][ "splits_from" ] = "a"
    data[ "elements" ][ "a" ] = { "after": data[ "elements" ][ "a" ][ "after" ], "before": data[ "elements" ][ "a" ][ "before" ] }
    data[ "elements" ][ "gone" ] = { "after": { "column": 3, "row": 2, "label": "Only after", "kind": "cell" } }
    data[ "elements" ][ "late" ][ "after" ][ "splits_from" ] = "gone"
    data[ "scenes" ][ 2 ][ "shows" ] = [ "a", "b" ]
    data[ "scenes" ].append( { **data[ "scenes" ][ 2 ], "name": "fourth", "motion": "build", "shows": [ "a", "b", "late", "gone" ] } )
    names = [ "first", "second", "fourth", "third" ]
    with pytest.raises( edits.EditsRefused ) as refused:
        applied( data, [ tab( name ) for name in names ], repos=repos )
    assert [ ( entry[ "scene" ], entry[ "box" ] ) for entry in refused.value.refusals ] == [ ( "fourth", None ) ]


def test_submit_records_what_was_typed_under_the_login( door ):
    changed = [ tab( "a-tap", boxes=[ "The phone asks for more time.", LINES[ 1 ] ], key_point="Wait" ), tab( "a-restart" ) ]
    assert submit( door, scenes=changed ).status_code == 200
    assert typed.read_typed() == { ( "The phone asks for more time.", PERSON ), ( "Wait", PERSON ) }


def test_a_key_point_left_alone_is_not_marked_for_its_edge_spaces( site ):
    data = scene_data()
    data[ "scenes" ][ 0 ][ "key_point" ] = " Wait "
    shown = [ tab( "a-tap", key_point=" Wait " ), tab( "a-restart" ) ]
    assert applied( data, shown, repos=site.repos ) == data


def test_a_submit_that_loses_the_claim_records_nothing( door, monkeypatch ):
    monkeypatch.setattr( folders, "claim_narration", lambda *args, **kwargs: False )
    changed = [ tab( "a-tap", boxes=[ "The phone asks for more time.", LINES[ 1 ] ] ), tab( "a-restart" ) ]
    assert submit( door, scenes=changed ).status_code == 409
    assert typed.read_typed() == set()


def test_the_view_names_a_writer_only_when_the_record_holds_the_words( door ):
    copy = copy_of( door )
    copy[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "written_by" ] = PERSON
    ( door.run / runs.SCENES_NAME ).write_text( json.dumps( copy ), encoding="utf-8" )
    def writer(): return door.client.get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "written_by" ]
    assert writer() is None
    typed.record_typed( [ ( LINES[ 0 ], PERSON ) ] )
    assert writer() == PERSON


def test_emptying_a_scenes_last_sentence_points_at_dropping_it( site ):
    with pytest.raises( edits.EditsRefused ) as refused:
        applied( scene_data(), [ tab(), tab( "a-restart", boxes=[ " " ] ) ], repos=site.repos )
    assert refused.value.refusals == [ { "scene": "a-restart", "box": 1, "message": edits.EMPTY_SUBMIT } ]


# ---- the door

def test_submit_refuses_anyone_but_an_admin_before_reading_a_file( door, monkeypatch ):
    monkeypatch.setattr( runs, "find_run_folder", lambda *args: pytest.fail( "a file was read" ) )
    body   = { "scenes_sha256": "a" * 64, "scenes": both() }
    answer = client( admin=False ).post( "/api/explainers/submit", params={ "id": RUN_ID }, json=body )
    assert answer.status_code == 403


def test_edits_alone_are_saved_and_queue_a_new_preview( door ):
    ( door.run / "scene-1.svg" ).write_text( "old" )
    ( door.run / "scene-1.mmd" ).write_text( "old" )
    answer = submit( door, [ tab( "a-restart" ), tab( pause=3 ) ] )
    assert answer.json() == { "job_id": "px-queued", "status": "waiting", "queue_position": 1 }
    assert [ scene[ "name" ] for scene in copy_of( door )[ "scenes" ] ] == [ "a-restart", "a-tap" ] and copy_of( door )[ "scenes" ][ 1 ][ "pause" ] == 3
    assert run_of( door )[ "stage" ] == runs.QUEUED and len( door.flow.given ) == 1
    assert not ( door.run / "scene-1.svg" ).exists() and not ( door.run / "scene-1.mmd" ).exists()


def test_a_key_point_the_file_refuses_is_shown_with_its_scene_and_nothing_changes( door ):
    before = snapshot( door.root_of_videos )
    answer = submit( door, [ tab( key_point="x" * 61 ), tab( "a-restart" ) ] )
    assert answer.status_code == 422 and snapshot( door.root_of_videos ) == before
    assert answer.json()[ "detail" ][ "refusals" ] == [ { "scene": "a-tap", "box": None,
        "message": "scene 'a-tap': 'key_point' must be one line of text, not blank, of at most 60 characters" } ]


def test_an_unchanged_submit_over_a_current_preview_is_refused( door ):
    runs.update_run( door.run, stage=runs.READY, times=[ 1 ] )
    before = snapshot( door.root_of_videos )
    answer = submit( door )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "nothing_to_send" )
    assert snapshot( door.root_of_videos ) == before and door.flow.given == []


def test_an_unchanged_submit_draws_again_when_the_run_has_no_preview_of_its_words( door ):
    assert submit( door ).json()[ "job_id" ] == "px-queued"


def test_a_note_saves_the_edits_and_waits_for_the_session( door, told ):
    runs.update_run( door.run, stage=runs.READY, times=[ 1 ] )
    answer = submit( door, [ tab( note=" Move the arrow. " ), tab( "a-restart", boxes=[ "Nothing is lost." ] ) ],
                     add_to_document=[ { "scene": "a-restart", "box": 1 } ] )
    assert answer.json() == { "job_id": None, "status": "notes_sent", "queue_position": None, "told_claude": True } and door.flow.given == []
    assert told == [ ( RUN_ID, True, 1 ) ]
    held = notes.read_notes( door.run )
    assert held[ "notes" ] == { "a-tap": "Move the arrow.", "a-restart": "" }
    assert held[ "add_to_document" ] == [ { "scene": "a-restart", "text": "Nothing is lost." } ]
    assert copy_of( door )[ "scenes" ][ 1 ][ "lines" ] == [ { "text": "Nothing is lost.", "written_by": PERSON } ]
    assert ( run_of( door )[ "stage" ], run_of( door )[ "job_id" ], run_of( door )[ "times" ] ) == ( runs.READY, "px-1", None )
    assert folders.claim_holder( door.run ) is None
    body = door.client.get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert body[ "notes" ][ "add_to_document" ] == held[ "add_to_document" ]
    again = submit( door )
    assert ( again.status_code, again.json()[ "detail" ][ "code" ] ) == ( 409, "notes_sent" )


def test_a_note_with_no_edit_leaves_the_preview_as_it_is( door ):
    runs.update_run( door.run, stage=runs.READY, times=[ 1 ] )
    before = ( door.run / runs.SCENES_NAME ).read_bytes()
    assert submit( door, [ tab( note="Wrong arrow." ), tab( "a-restart" ) ] ).json()[ "status" ] == "notes_sent"
    assert ( door.run / runs.SCENES_NAME ).read_bytes() == before and run_of( door )[ "times" ] == [ 1 ]
    assert "add_to_document" not in notes.read_notes( door.run )


TICK = [ { "scene": "a-tap", "box": 1 } ]


def held_additions( site ): return json.loads( ( site.run / notes.ADDITIONS_NAME ).read_text() )[ "add_to_document" ]


def test_a_ticked_sentence_starts_the_preview_and_goes_to_claude_beside_it( door, told ):
    runs.update_run( door.run, stage=runs.READY, times=[ 1 ] )
    answer = submit( door, add_to_document=TICK )
    assert ( answer.status_code, answer.json()[ "job_id" ], answer.json()[ "told_claude" ] ) == ( 200, "px-queued", True )
    assert held_additions( door ) == [ { "scene": "a-tap", "text": LINES[ 0 ] } ] and told == [ ( RUN_ID, False, 1 ) ]
    assert notes.read_notes( door.run ) is None
    assert door.client.get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "notes" ] is None


def test_a_ticked_sentence_is_handed_over_when_the_queue_does_not_take_the_job( door, told ):
    door.flow.answer = { "status": "failed", "error": "full" }
    assert submit( door, add_to_document=TICK ).json()[ "detail" ][ "code" ] == "queue_failed"
    assert held_additions( door ) == [ { "scene": "a-tap", "text": LINES[ 0 ] } ] and told == [ ( RUN_ID, False, 1 ) ]


def test_a_submit_that_loses_the_claim_hands_nothing_over( door, told, monkeypatch ):
    monkeypatch.setattr( folders, "claim_narration", lambda *args, **kwargs: False )
    assert submit( door, add_to_document=TICK ).json()[ "detail" ][ "code" ] == "busy"
    assert told == [] and not ( door.run / notes.ADDITIONS_NAME ).exists()


@pytest.mark.parametrize( "entry", [ { "scene": "nowhere", "box": 1 }, { "scene": "a-tap", "box": 3 }, { "scene": "a-restart", "box": 1 } ],
                          ids=[ "a scene not sent", "a box past the end", "an empty box" ] )
def test_an_addition_that_names_no_sentence_is_refused( door, entry ):
    before = snapshot( door.root_of_videos )
    sent   = [ tab(), tab( "a-restart", boxes=[ "" ] ) ] if entry[ "scene" ] == "a-restart" else both()
    answer = submit( door, sent, add_to_document=[ entry ] )
    assert answer.status_code in ( 409, 422 ) and snapshot( door.root_of_videos ) == before


def test_submit_refuses_a_box_that_is_empty_and_to_be_added( door ):
    sent   = [ tab( boxes=[ "", LINES[ 1 ] ] ), tab( "a-restart" ) ]
    answer = submit( door, sent, add_to_document=[ { "scene": "a-tap", "box": 1 } ] )
    assert ( answer.status_code, answer.json()[ "detail" ] ) == ( 409, { "code": "changed", "message": edits.NOT_AS_SHOWN } )


def test_submit_is_refused_over_an_older_copy_and_a_held_run( door ):
    assert submit( door, sha="a" * 64 ).json()[ "detail" ][ "code" ] == "changed"
    assert submit( door, [ tab() ] ).json()[ "detail" ][ "code" ] == "changed"
    folders.claim_narration( door.run, "dn-1234" )
    answer = submit( door )
    assert ( answer.status_code, answer.json()[ "detail" ][ "holder" ] ) == ( 409, "dn-1234" )
    assert "press Submit again" in answer.json()[ "detail" ][ "message" ]


def test_a_note_that_loses_the_race_for_the_claim_writes_nothing( door, monkeypatch ):
    monkeypatch.setattr( folders, "claim_narration", lambda *args, **kwargs: False )
    before = snapshot( door.root_of_videos )
    assert submit( door, [ tab( note="x" ), tab( "a-restart" ) ] ).json()[ "detail" ][ "code" ] == "busy"
    assert snapshot( door.root_of_videos ) == before


def test_submit_names_its_own_button_when_the_queue_does_not_take_the_job( door ):
    door.flow = Flow( { "status": "failed", "error": "no" } )
    answer = submit( door, [ tab( pause=2 ), tab( "a-restart" ) ] )
    assert answer.status_code == 502 and answer.json()[ "detail" ][ "message" ].endswith( "Press Submit again." )
    assert run_of( door )[ "stage" ] == runs.FAILED and folders.claim_holder( door.run ) is None


def test_the_view_gives_each_scenes_settings_and_who_wrote_what( door ):
    body = door.client.get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( body[ "default_pause" ], body[ "key_point_limit" ] ) == ( 1.0, 60 )
    first = body[ "scenes" ][ 0 ]
    assert ( first[ "pause" ], first[ "key_point" ], first[ "key_point_page" ], first[ "lines" ][ 0 ][ "written_by" ] ) == ( None, "", False, None )
    submit( door, [ tab( boxes=[ "The phone rings.", LINES[ 1 ] ], pause=4, key_point="Rings.", key_point_page=True ), tab( "a-restart" ) ] )
    first = door.client.get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "scenes" ][ 0 ]
    assert ( first[ "pause" ], first[ "key_point" ], first[ "key_point_page" ], first[ "lines" ][ 0 ][ "written_by" ] ) == ( 4, "Rings.", True, PERSON )


def test_the_waiting_command_prints_the_sentences_to_add( tmp_path, capsys ):
    notes.save_notes( tmp_path, [ "a-tap" ], {}, [ { "scene": "a-tap", "text": "Nothing is lost." } ] )
    assert notes.main( [ str( tmp_path ) ] ) == 0
    assert capsys.readouterr().out == "add to the document, a-tap: Nothing is lost.\n"


def test_submit_says_why_the_job_could_not_be_built( door, monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: None )
    before = snapshot( door.root_of_videos )
    answer = submit( door, [ tab( pause=2 ), tab( "a-restart" ) ] )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 403, "refused" ) and snapshot( door.root_of_videos ) == before


# ---- the speaker switches

def speakers_in( data ): return [ [ line.get( "speaker" ) for line in scene[ "lines" ] ] for scene in data[ "scenes" ] ]


def test_a_switched_speaker_is_written_and_marks_nobody_and_a_split_box_keeps_it( site ):
    first = tab( boxes=[ LINES[ 0 ] + " It rings.", LINES[ 1 ] ], speakers=[ "Maria", "Mr. Radio" ] )
    held  = applied( scene_data(), [ first, tab( "a-restart" ) ], repos=site.repos )
    assert speakers_in( held ) == [ [ "Maria", "Maria", None ], [ None ] ]   # the narrator's own line gains nothing
    assert "written_by" not in held[ "scenes" ][ 0 ][ "lines" ][ 0 ]
    back = applied( held, [ tab( boxes=[ LINES[ 0 ], "It rings.", LINES[ 1 ] ], speakers=[ "Mr. Radio" ] * 3 ), tab( "a-restart" ) ], repos=site.repos )
    assert speakers_in( back ) == [ [ "Mr. Radio", "Mr. Radio", None ], [ None ] ]
    assert applied( held, [ tab( boxes=[ LINES[ 0 ], "It rings.", LINES[ 1 ] ] ), tab( "a-restart" ) ], repos=site.repos ) == held


def test_a_speaker_list_that_does_not_fit_the_boxes_is_refused( site ):
    with pytest.raises( ValueError, match=f"^{edits.NOT_AS_SHOWN}$" ):
        applied( scene_data(), [ tab( speakers=[ "Maria" ] ), tab( "a-restart" ) ], repos=site.repos )


def test_a_speaker_that_is_no_voice_is_refused_by_the_scene( site ):
    with pytest.raises( edits.EditsRefused ) as refused:
        applied( scene_data(), [ tab( speakers=[ "Nora", "Mr. Radio" ] ), tab( "a-restart" ) ], repos=site.repos )
    assert [ entry[ "scene" ] for entry in refused.value.refusals ] == [ "a-tap" ]


def test_a_switched_speaker_alone_is_saved_and_queues_a_new_preview( door ):
    runs.update_run( door.run, stage=runs.READY, times=[ 1 ] )
    answer = submit( door, [ tab( speakers=[ "Maria", "Mr. Radio" ] ), tab( "a-restart" ) ] )
    assert answer.json()[ "job_id" ] == "px-queued"
    assert speakers_in( copy_of( door ) ) == [ [ "Maria", None ], [ None ] ]
    assert typed.read_typed() == set()


# ---- sentences added, removed and moved

def words( data ): return [ line[ "text" ] for line in data[ "scenes" ][ 0 ][ "lines" ] ]


def test_a_moved_sentence_keeps_its_line_and_a_new_one_is_the_persons_with_nothing_lit( site ):
    sent = tab( boxes=[ LINES[ 1 ], "Why wait?", LINES[ 0 ] ], sources=[ 2, None, 1 ], speakers=[ "Mr. Radio", "Maria", "Mr. Radio" ] )
    held = applied( scene_data(), [ sent, tab( "a-restart" ) ], repos=site.repos )[ "scenes" ][ 0 ][ "lines" ]
    assert held == [ { "text": LINES[ 1 ] }, { "text": "Why wait?", "written_by": PERSON, "speaker": "Maria" }, { "text": LINES[ 0 ], "on": [ "phone", "server" ] } ]


def test_a_line_no_source_names_goes_as_does_an_emptied_one_and_an_emptied_new_box_adds_nothing( site ):
    left = applied( scene_data(), [ tab( boxes=[ LINES[ 1 ], " " ], sources=[ 2, None ] ), tab( "a-restart" ) ], repos=site.repos )
    assert words( left ) == [ LINES[ 1 ] ]
    emptied = applied( scene_data(), [ tab( boxes=[ "", LINES[ 1 ] ], sources=[ 1, 2 ] ), tab( "a-restart" ) ], repos=site.repos )
    assert words( emptied ) == [ LINES[ 1 ] ]


def test_the_checks_of_a_sentence_follow_it_when_it_moves( site ):
    before = checks.read_checked_files( site.scene, site.repos )[ 3 ]
    held   = applied( json.loads( site.scene.read_text() ), [ tab( boxes=[ LINES[ 1 ], LINES[ 0 ] ], sources=[ 2, 1 ] ), tab( "a-restart" ) ], repos=site.repos )
    site.scene.write_text( json.dumps( held ) )
    after  = checks.read_checked_files( site.scene, site.repos )[ 3 ]
    assert [ line[ "rests_on" ] for line in after[ :2 ] ] == [ before[ 1 ][ "rests_on" ], before[ 0 ][ "rests_on" ] ]


@pytest.mark.parametrize( "over", [
    { "sources": [ 1 ] },
    { "sources": [ 1, 1 ] },
    { "sources": [ 1, 3 ] },
    { "sources": [ 0, 1 ] },
    { "sources": [ 1, None ], "speakers": [ "Maria" ] },
], ids=[ "one short", "a line twice", "past the end", "below one", "speakers short" ] )
def test_sources_that_do_not_fit_are_refused_as_changed( site, over ):
    with pytest.raises( ValueError, match=f"^{edits.NOT_AS_SHOWN}$" ):
        applied( scene_data(), [ tab( **over ), tab( "a-restart" ) ], repos=site.repos )


@pytest.mark.parametrize( "boxes, sources, named", [ ( [], [], [ None ] ), ( [ "" ], [ None ], [ 1 ] ) ], ids=[ "no box", "one empty new box" ] )
def test_a_scene_left_with_no_sentence_is_refused( site, boxes, sources, named ):
    with pytest.raises( edits.EditsRefused ) as refused:
        applied( scene_data(), [ tab( boxes=boxes, sources=sources ), tab( "a-restart" ) ], repos=site.repos )
    assert [ ( entry[ "scene" ], entry[ "box" ], entry[ "message" ] ) for entry in refused.value.refusals ] == [ ( "a-tap", number, edits.EMPTY_SUBMIT ) for number in named ]


def test_submit_takes_an_added_sentence_and_queues_a_preview( door ):
    answer = submit( door, [ tab( boxes=[ *LINES, "It rings." ], sources=[ 1, 2, None ] ), tab( "a-restart" ) ] )
    assert answer.json()[ "job_id" ] == "px-queued"
    assert words( copy_of( door ) ) == [ *LINES, "It rings." ] and typed.read_typed() == { ( "It rings.", PERSON ) }


def test_a_preview_whose_checks_never_ended_says_so_and_an_unchanged_submit_runs_them_again( door ):
    runs.update_run( door.run, stage=runs.READY, checks_pending=True )
    view = door.client.get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( view[ "checks_pending" ], view[ "checks_unfinished" ] ) == ( False, True )
    runs.update_run( door.run, times=[ 1 ] )
    assert submit( door ).status_code == 200
