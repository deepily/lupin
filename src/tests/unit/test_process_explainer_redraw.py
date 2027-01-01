"""
The preview viewer's doors and the job a Redraw queues.

Redraw saves the boxes and queues a new preview; Accept records a person's acceptance.
"""

import functools
import json
import os
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import checks
from cosa.agents.process_explainer import edits
from cosa.agents.process_explainer import job as mod
from cosa.agents.process_explainer import run_folder as runs
from cosa.rest import agentic_job_factory as factory
from cosa.rest import user_service
from cosa.rest.routers.v2_ask import get_ask_flow
from cosa.rest.job_state import JobState
from cosa.rest.routers import explainers, pages
from cosa.utils.file_hash import file_sha256
from tests.unit.test_process_explainer_checks import REPO, Looker, StandIn, rulings, said, scene_data
from cosa.agents.process_explainer.timing import times_for
from tests.unit.test_process_explainer_job import cards  # noqa: F401 -- cards is a fixture
from tests.unit.test_process_explainer_run_folder import ADMIN, BAD_IDS, RUN_ID, client, site, snapshot  # noqa: F401 -- site is a fixture

LINES = [ "The phone asks the server to wait.", "The server keeps the reminder." ]


class Flow:
    """A stand-in ask flow that records what it was given and answers as told."""

    def __init__( self, answer=None ):
        self.answer = answer if answer is not None else { "status": "waiting", "job_id": "px-queued", "queue_position": 1 }
        self.given  = []

    def submit( self, **request ):
        self.given.append( request )
        return self.answer


@pytest.fixture
def door( site, monkeypatch ):
    """The site, a client whose ask flow is a stand-in, and an admin the factory can find."""
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    site.flow   = Flow()
    site.client = client()
    site.client.app.dependency_overrides[ get_ask_flow ] = lambda: site.flow
    return site


def boxes( first=None, second=( "A restart loses nothing.", ) ):
    return [ { "name": "a-tap", "boxes": list( LINES if first is None else first ) }, { "name": "a-restart", "boxes": list( second ) } ]


def redraw( site, scenes=None, sha=None, run_id=RUN_ID ):
    body = { "scenes_sha256": sha or file_sha256( site.run / runs.SCENES_NAME ), "scenes": scenes or boxes() }
    return site.client.post( "/api/explainers/redraw", params={ "id": run_id }, json=body )


def copy_of( site ): return json.loads( ( site.run / runs.SCENES_NAME ).read_text() )


def run_of( site ): return json.loads( ( site.run / runs.RUN_NAME ).read_text() )


# ---- the boxes turned into lines

def test_an_unchanged_box_keeps_its_line_exactly_and_the_data_is_not_changed( site ):
    data = scene_data()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ] = "The phone  asks the server to wait."
    before = json.dumps( data )
    result = edits.apply_edits( data, boxes( first=[ "The phone asks the server  to wait. ", LINES[ 1 ] ] ), site.repos )
    assert result == data and result is not data and json.dumps( data ) == before
    assert result[ "scenes" ][ 0 ][ "lines" ][ 0 ] == { "text": "The phone  asks the server to wait.", "on": [ "phone", "server" ] }


def test_two_sentences_in_a_box_become_two_lines_with_its_on_list( site ):
    result = edits.apply_edits( scene_data(), boxes( first=[ "The phone asks. The server waits.", LINES[ 1 ] ] ), site.repos )
    assert result[ "scenes" ][ 0 ][ "lines" ] == [ { "text": "The phone asks.", "on": [ "phone", "server" ] },
                                                   { "text": "The server waits.", "on": [ "phone", "server" ] },
                                                   { "text": LINES[ 1 ] } ]


def test_an_emptied_box_removes_its_line( site ):
    result = edits.apply_edits( scene_data(), boxes( first=[ "  ", LINES[ 1 ] ] ), site.repos )
    assert result[ "scenes" ][ 0 ][ "lines" ] == [ { "text": LINES[ 1 ] } ]


def test_emptying_a_scenes_last_sentence_is_refused_beside_each_emptied_box( site ):
    with pytest.raises( edits.EditsRefused ) as refused:
        edits.apply_edits( scene_data(), boxes( first=[ "", " " ] ), site.repos )
    assert refused.value.refusals == [ { "scene": "a-tap", "box": 1, "message": edits.EMPTY_SCENE }, { "scene": "a-tap", "box": 2, "message": edits.EMPTY_SCENE } ]
    assert str( refused.value ) == f"{edits.EMPTY_SCENE}\n{edits.EMPTY_SCENE}"


def test_a_sentence_over_140_characters_is_refused_beside_its_box( site ):
    long = "The server " + "waits " * 25 + "and then rings."
    with pytest.raises( edits.EditsRefused ) as refused:
        edits.apply_edits( scene_data(), boxes( second=[ long ] ), site.repos )
    assert refused.value.refusals == [ { "scene": "a-restart", "box": 1, "message": f"This sentence is {len( long )} characters long, and the most is 140." } ]


def test_a_box_of_two_sentences_names_the_one_that_breaks_a_rule( site ):
    with pytest.raises( edits.EditsRefused ) as refused:
        edits.apply_edits( scene_data(), boxes( first=[ LINES[ 0 ], "Fine. Then [at 3] it rings." ] ), site.repos )
    assert refused.value.refusals == [ { "scene": "a-tap", "box": 2, "message": "Sentence 2 in this box holds a mark such as [at ...], which would be read aloud." } ]


@pytest.mark.parametrize( "sent", [ boxes()[ :1 ], [ { "name": "a-restart", "boxes": [ "x" ] }, { "name": "a-tap", "boxes": LINES } ], boxes( first=LINES[ :1 ] ) ],
                          ids=[ "a scene missing", "the scenes out of order", "a box missing" ] )
def test_boxes_that_do_not_match_the_lines_shown_are_refused( sent ):
    with pytest.raises( ValueError, match=f"^{edits.NOT_AS_SHOWN}$" ):
        edits.apply_edits( scene_data(), sent, None )


def test_a_sentence_changed_with_no_person_named_loses_the_old_writers_mark( site ):
    data = scene_data()
    for line in data[ "scenes" ][ 0 ][ "lines" ]: line[ "written_by" ] = "rick@deepily.ai"
    result = edits.apply_edits( data, boxes( first=[ "The phone asks again.", LINES[ 1 ] ] ), site.repos )
    changed, kept = result[ "scenes" ][ 0 ][ "lines" ]
    assert "written_by" not in changed
    assert kept[ "written_by" ] == "rick@deepily.ai"


def test_a_fault_of_the_whole_file_is_refused_with_no_box( site ):
    data = scene_data()
    data[ "scenes" ][ 1 ][ "name" ] = "a-tap"   # check_scenes refuses a repeated name; no line rule looks at it
    sent = [ { "name": "a-tap", "boxes": [ "The phone asks.", LINES[ 1 ] ] }, { "name": "a-tap", "boxes": [ "A restart loses nothing." ] } ]
    with pytest.raises( edits.EditsRefused ) as refused:
        edits.apply_edits( data, sent, site.repos )
    assert refused.value.refusals == [ { "scene": None, "box": None, "message": "scene 2 repeats the name 'a-tap'" } ]
    assert isinstance( refused.value.__cause__, edits.ScriptError )


# ---- who holds a folder

def test_claim_holder_names_the_live_claim_and_nobody_otherwise( tmp_path ):
    assert folders.claim_holder( tmp_path ) is None
    folders.claim_narration( tmp_path, "dn-1234" )
    assert folders.claim_holder( tmp_path ) == "dn-1234"
    ( tmp_path / folders.MARKER_NAME ).write_text( "" )
    assert folders.claim_holder( tmp_path ) == ""


def test_claim_holder_reads_no_marker_that_is_not_a_plain_file( tmp_path ):
    ( tmp_path / folders.MARKER_NAME ).mkdir()
    assert folders.claim_holder( tmp_path ) == ""
    ( tmp_path / folders.MARKER_NAME ).rmdir()
    ( tmp_path / folders.MARKER_NAME ).write_text( "px-9" )
    ( tmp_path / folders.MARKER_NAME ).chmod( 0 )
    assert folders.claim_holder( tmp_path ) == ""            # live, but it cannot be read
    ( tmp_path / folders.MARKER_NAME ).unlink()
    ( tmp_path / "elsewhere" ).write_text( "px-9" )
    ( tmp_path / folders.MARKER_NAME ).symlink_to( tmp_path / "elsewhere" )
    assert folders.claim_holder( tmp_path ) is None         # a link is never a live claim


# ---- the saved words and the view

def test_save_words_writes_the_copy_and_marks_the_run_queued( site ):
    runs.update_run( site.run, stage=runs.READY, times=[ 1 ], title_seconds=2.0, seconds=9.0, narrated_times=[ 1 ], narrated_title_seconds=2.0, stopped_because="x", claim_lost={ "job_id": "px-1" } )
    data = scene_data( target_seconds=30 )
    run  = runs.save_words( site.run, data, "px-new" )
    assert copy_of( site ) == data and ( site.run / runs.SCENES_NAME ).read_text().endswith( "}\n" )
    assert { key: run[ key ] for key in ( "job_id", "stage", "stopped_because", "claim_lost", "times", "title_seconds", "seconds" ) } == {
        "job_id": "px-new", "stage": runs.QUEUED, "stopped_because": None, "claim_lost": None, "times": None, "title_seconds": None, "seconds": None }
    assert ( run[ "narrated_times" ], run[ "narrated_title_seconds" ] ) == ( None, None )
    assert run[ "source" ] == f"{REPO}/docs/snooze.scenes.json" and run_of( site ) == run


def test_the_view_gives_the_hash_the_lost_claim_and_whether_an_acceptance_counts( site ):
    agy = StandIn( said( json.dumps( rulings( "ok", "adds", "ok" ) ) ) )
    with pytest.raises( checks.ChecksFailed ):
        checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=agy )
    runs.update_run( site.run, claim_lost={ "job_id": "px-1", "at": "2026-12-17T22:00:00+00:00", "because": "Taken." } )
    body = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert body[ "scenes_sha256" ] == file_sha256( site.run / runs.SCENES_NAME )
    assert body[ "claim_lost" ][ "because" ] == "Taken."
    assert [ line[ "accepted" ] for line in body[ "scenes" ][ 0 ][ "lines" ] ] == [ False, False ]
    second = body[ "scenes" ][ 0 ][ "lines" ][ 1 ]
    checks.accept_line( site.run / runs.SCENES_NAME, site.repos, site.run, "a-tap", 2, rests_on=second[ "rests_on" ], fault="adds", reason="reason 2", person="rick" )
    body = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert body[ "scenes" ][ 0 ][ "lines" ][ 1 ][ "accepted" ] is True


# ---- the Redraw door

def test_redraw_refuses_anyone_but_an_admin_before_reading_a_file( door, monkeypatch ):
    monkeypatch.setattr( runs, "find_run_folder", lambda *args: pytest.fail( "a file was read" ) )
    answer = client( admin=False ).post( "/api/explainers/redraw", params={ "id": RUN_ID }, json={ "scenes_sha256": "a" * 64, "scenes": boxes() } )
    assert answer.status_code == 403


@pytest.mark.parametrize( "make", [ make for make in BAD_IDS.values() ], ids=BAD_IDS.keys() )
def test_redraw_gives_every_bad_id_the_same_refusal_and_changes_no_file( door, make ):
    run_id = make( door )
    if not isinstance( run_id, str ): pytest.skip( "a query string id is always a string" )
    before = snapshot( door.root_of_videos )
    answer = redraw( door, sha="a" * 64, run_id=run_id )
    assert ( answer.status_code, answer.json() ) == ( 404, { "detail": { "code": "not_found", "message": runs.NOT_A_RUN } } )
    assert snapshot( door.root_of_videos ) == before and door.flow.given == []


@pytest.mark.parametrize( "holder, named", [ ( "dn-1234", "Job dn-1234" ), ( "px-5678", "Job px-5678" ), ( "", "Another job" ) ],
                          ids=[ "a narration", "another redraw", "a marker naming nobody" ] )
def test_redraw_is_refused_while_another_job_holds_the_run_and_names_it( door, holder, named ):
    folders.claim_narration( door.run, "dn-1234" )
    ( door.run / folders.MARKER_NAME ).write_text( holder )
    before = snapshot( door.root_of_videos )
    answer = redraw( door, scenes=boxes( first=[ "Changed words.", LINES[ 1 ] ] ) )
    assert answer.status_code == 409
    assert answer.json()[ "detail" ] == { "code": "busy", "holder": holder,
                                          "message": f"{named} is working on this run now, so nothing was changed. Wait until it finishes, then press Redraw again." }
    assert snapshot( door.root_of_videos ) == before and door.flow.given == []


def test_redraw_refuses_words_read_from_an_older_copy( door ):
    before = snapshot( door.root_of_videos )
    answer = redraw( door, sha="b" * 64 )
    assert ( answer.status_code, answer.json()[ "detail" ] ) == ( 409, { "code": "changed", "message": edits.NOT_AS_SHOWN } )
    answer = redraw( door, scenes=boxes()[ :1 ] )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "changed" )
    assert snapshot( door.root_of_videos ) == before


def test_redraw_shows_refused_words_beside_their_boxes_and_changes_no_file( door ):
    before = snapshot( door.root_of_videos )
    answer = redraw( door, scenes=boxes( first=[ "", "" ] ) )
    assert answer.status_code == 422
    assert answer.json()[ "detail" ] == { "code": "words_refused", "message": "Some words could not be saved. The reason is beside each box; nothing was changed.",
                                          "refusals": [ { "scene": "a-tap", "box": 1, "message": edits.EMPTY_SCENE }, { "scene": "a-tap", "box": 2, "message": edits.EMPTY_SCENE } ] }
    assert snapshot( door.root_of_videos ) == before


def test_redraw_says_why_the_job_could_not_be_built( door, monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: None )
    before = snapshot( door.root_of_videos )
    answer = redraw( door )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 403, "refused" )
    assert answer.json()[ "detail" ][ "message" ].startswith( "a process explainer preview leads to bought speech" )
    assert snapshot( door.root_of_videos ) == before


def test_redraw_saves_the_words_takes_the_run_and_queues_a_preview( door ):
    answer = redraw( door, scenes=boxes( first=[ "The phone asks. The server waits.", LINES[ 1 ] ] ) )
    assert ( answer.status_code, answer.json() ) == ( 200, { "job_id": "px-queued", "status": "waiting", "queue_position": 1 } )
    [ given ] = door.flow.given
    job       = given[ "job" ]
    assert ( job.redraw, job.claim, job.original_args ) == ( RUN_ID, job.id_hash, { "redraw": RUN_ID, "claim": job.id_hash } )
    assert ( given[ "speak" ], given[ "session_id" ], given[ "user_email" ] ) == ( False, f"process-explainer-{RUN_ID}", "rick@example.com" )
    assert folders.claim_holder( door.run ) == job.claim
    assert [ line[ "text" ] for line in copy_of( door )[ "scenes" ][ 0 ][ "lines" ] ] == [ "The phone asks.", "The server waits.", LINES[ 1 ] ]
    assert ( run_of( door )[ "stage" ], run_of( door )[ "job_id" ] ) == ( runs.QUEUED, job.claim )
    second = redraw( door )
    assert ( second.status_code, second.json()[ "detail" ][ "holder" ] ) == ( 409, job.claim )


def test_redraw_that_loses_the_race_for_the_claim_writes_nothing( door, monkeypatch ):
    monkeypatch.setattr( folders, "claim_narration", lambda directory, owner, wait_seconds=0: False )
    before = snapshot( door.root_of_videos )
    answer = redraw( door )
    assert ( answer.status_code, answer.json()[ "detail" ][ "holder" ] ) == ( 409, "" )
    assert snapshot( door.root_of_videos ) == before and door.flow.given == []


def test_a_redraw_for_a_run_whose_copy_is_unreadable_is_refused_at_the_door( door ):
    ( door.run / runs.SCENES_NAME ).write_text( "{ not json" )
    assert redraw( door, sha="a" * 64 ).status_code == 404


def test_redraw_gives_the_run_back_when_the_words_cannot_be_written( door, monkeypatch ):
    def broken( *args ): raise OSError( "disk full" )
    monkeypatch.setattr( runs, "save_words", broken )
    with pytest.raises( OSError, match="disk full" ):
        redraw( door )
    assert folders.claim_holder( door.run ) is None and door.flow.given == []


@pytest.mark.parametrize( "answer", [ { "status": "failed", "error": "full" }, { "status": "waiting" } ], ids=[ "refused", "no job id" ] )
def test_redraw_that_the_queue_does_not_take_says_so_and_gives_the_run_back( door, answer ):
    door.flow.answer = answer
    reply = redraw( door, scenes=boxes( first=[ "The phone asks.", LINES[ 1 ] ] ) )
    assert ( reply.status_code, reply.json()[ "detail" ] ) == ( 502, { "code": "queue_failed",
                                                                      "message": "Your words were saved, but the redraw could not be queued. Press Redraw again." } )
    assert ( run_of( door )[ "stage" ], run_of( door )[ "stopped_because" ] ) == ( runs.FAILED, "the redraw could not be queued" )
    assert copy_of( door )[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ] == "The phone asks."
    assert folders.claim_holder( door.run ) is None


# ---- the Accept door

def judged( site ):
    """Check the run's copy with line 2 refused, and return how the view shows that line."""
    agy = StandIn( said( json.dumps( rulings( "ok", "adds", "ok" ) ) ) )
    with pytest.raises( checks.ChecksFailed ):
        checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=agy )
    return client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "scenes" ][ 0 ][ "lines" ][ 1 ]


def accept( site, **over ):
    return client().post( "/api/explainers/accept", params={ "id": RUN_ID }, json={ "scene": "a-tap", "line": 2, **over } )


def test_accept_records_the_logins_acceptance_of_what_was_shown( site ):
    shown  = judged( site )
    answer = accept( site, rests_on=shown[ "rests_on" ], fault=shown[ "fault" ], reason=shown[ "reason" ] )
    assert answer.status_code == 200
    body = answer.json()
    assert ( body[ "scene" ], body[ "line" ], body[ "acceptance" ][ "by" ], body[ "acceptance" ][ "fault" ] ) == ( "a-tap", 2, "rick@example.com", "adds" )


def test_accept_refuses_a_line_not_as_it_was_shown_and_writes_nothing( site ):
    shown  = judged( site )
    before = snapshot( site.root_of_videos )
    answer = accept( site, rests_on=shown[ "rests_on" ], fault="misleads", reason=shown[ "reason" ] )
    assert ( answer.status_code, answer.json()[ "detail" ] ) == ( 409, { "code": "not_accepted", "message": "Line 2 of scene 'a-tap' is not as it was shown, so show it again." } )
    assert snapshot( site.root_of_videos ) == before


def test_a_false_quote_can_never_be_accepted( site ):
    data = json.loads( ( site.run / runs.SCENES_NAME ).read_text() )
    data[ "scenes" ][ 1 ][ "quote" ] = "words the explainer never says at all"
    ( site.run / runs.SCENES_NAME ).write_text( json.dumps( data ) )
    with pytest.raises( checks.ChecksFailed ):
        checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=StandIn() )
    answer = accept( site, rests_on="r", fault=None, reason=None )
    assert ( answer.status_code, answer.json()[ "detail" ][ "message" ] ) == ( 409, "A quote is false or too short, and a person cannot accept that." )


def test_accept_refuses_a_non_admin_and_a_bad_id( site ):
    assert client( admin=False ).post( "/api/explainers/accept", params={ "id": RUN_ID }, json={ "scene": "a-tap", "line": 2, "rests_on": "r" } ).status_code == 403
    answer = client().post( "/api/explainers/accept", params={ "id": "demo-20261217T170000Z-9999" }, json={ "scene": "a-tap", "line": 2, "rests_on": "r" } )
    assert answer.json() == { "detail": { "code": "not_found", "message": runs.NOT_A_RUN } }


# ---- the job a Redraw queues

def four_lines( scenes, voice, output, on_voiced, on_progress, should_stop, on_joining=None ):
    """A make_video stand-in for the four lines a Redraw of two sentences in one box leaves."""
    output.write_bytes( b"mp4" )
    return { "times": times_for( scenes, [ 1.0, 1.0, 2.0, 1.5 ] ), "unconfirmed": [], "frames": 10, "drawn": 4 }


def queued( door, **over ):
    """Press Redraw, and return the job it queued with stand-in checks and drawing."""
    assert redraw( door, scenes=boxes( first=[ "The phone asks. The server waits.", LINES[ 1 ] ] ) ).status_code == 200
    job = door.flow.given[ 0 ][ "job" ]
    job.check_fn = over.get( "check_fn", functools.partial( checks.check_explainer, config=door.config, agy_bin=str( door.agy ),
                                                            runner=Looker( json.dumps( rulings( "ok", "ok", "ok", "ok" ) ) ) ) )
    job.video_fn = over.get( "video_fn", four_lines )
    return job


def test_the_factory_builds_a_redraw_from_the_run_and_keeps_its_claim( door ):
    runs.update_run( door.run, dry_run=False, answers="demo-20261217T000000Z-abcd" )
    job = factory.create_agentic_job( explainers.COMMAND, { "redraw": RUN_ID }, "u1", "rick@example.com", "s1" )
    assert ( job.scene_path, job.source, job.answers, job.dry_run, job.claim, job.owner ) == (
        str( door.run / runs.SCENES_NAME ), f"{REPO}/docs/snooze.scenes.json", "demo-20261217T000000Z-abcd", False, job.id_hash, job.id_hash )
    assert job.last_question_asked == f"[Process explainer redraw] {REPO}/docs/snooze.scenes.json"
    again = factory.create_agentic_job( explainers.COMMAND, job.original_args, "u1", "rick@example.com", "s1" )
    assert ( again.claim, again.owner, again.original_args[ "claim" ] ) == ( job.claim, job.claim, job.claim )
    with pytest.raises( factory.SubmitRefused, match=runs.NOT_A_RUN ):
        factory.create_agentic_job( explainers.COMMAND, { "redraw": "demo-20261217T170000Z-9999" }, "u1", "rick@example.com", "s1" )


def test_a_queued_redraw_checks_and_draws_the_saved_words_and_gives_the_run_back( door, cards ):
    job = queued( door )
    job.id_hash = f"{job.id_hash}::u1"         # as the queue scopes it at push
    said_ = job.do_all()
    assert said_.startswith( "The preview of How a snooze works is ready." ) and job.state == JobState.COMPLETED
    run = run_of( door )
    assert ( run[ "stage" ], run[ "job_id" ] ) == ( runs.READY, job.id_hash )
    view = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert [ ( line[ "text" ], line[ "start" ] is not None ) for scene in view[ "scenes" ] for line in scene[ "lines" ] ] == [
        ( "The phone asks.", True ), ( "The server waits.", True ), ( LINES[ 1 ], True ), ( "A restart loses nothing.", True ) ]
    assert ( door.run / "preview.mp4" ).read_bytes() == b"mp4" and folders.claim_holder( door.run ) is None


def test_a_redraw_whose_claim_was_taken_draws_nothing_and_notes_it( door, cards ):
    job = queued( door )
    ( door.run / folders.MARKER_NAME ).write_text( "dn-1234" )
    with pytest.raises( mod.ClaimLost, match="is not held for this redraw any more" ):
        job.do_all()
    run = run_of( door )
    assert ( run[ "stage" ], run[ "claim_lost" ][ "job_id" ] ) == ( runs.QUEUED, job.claim )
    assert folders.claim_holder( door.run ) == "dn-1234" and not ( door.run / "checks.json" ).exists()


def test_a_redraw_for_a_run_that_is_gone_says_so( door, cards ):
    job = queued( door )
    ( door.run / runs.RUN_NAME ).unlink()
    with pytest.raises( ValueError, match=f"^Run {RUN_ID} cannot be redrawn" ):
        job.do_all()
    assert job.artifacts[ "abstract" ].startswith( f"Run {RUN_ID} cannot be redrawn" )


def test_a_redraw_whose_copy_broke_says_why_and_gives_the_run_back( door, cards, monkeypatch ):
    job = queued( door )
    def broke( *args ): raise mod.ScriptError( "the copy changed under the job" )   # after the run was found, before it was read
    monkeypatch.setattr( mod, "load_scenes", broke )
    with pytest.raises( ValueError, match="^The scene file cannot be used" ):
        job.do_all()
    assert run_of( door )[ "stage" ] == runs.FAILED and run_of( door )[ "stopped_because" ].startswith( "the scene file cannot be used" )
    assert folders.claim_holder( door.run ) is None


def test_a_redraw_cancelled_before_its_checks_gives_the_run_back( door, cards ):
    job = queued( door )
    job._cancel_requested = True
    assert job.do_all() == "The explainer preview was cancelled before anything was made."
    assert ( run_of( door )[ "stage" ], folders.claim_holder( door.run ) ) == ( runs.CANCELLED, None )


# ---- the page

def test_the_page_is_served( site ):
    app = FastAPI()
    app.include_router( pages.router )
    answer = TestClient( app ).get( "/app/explainers/preview", params={ "id": RUN_ID } )
    assert answer.status_code == 200
    assert 'src="/static/dist/explainer-preview/explainer-preview.js"' in answer.text and 'data-testid="explainer-submit"' in answer.text


# ---- the review's findings

def test_redraw_refuses_a_field_it_does_not_know_and_changes_no_file( door ):
    before = snapshot( door.root_of_videos )
    body   = { "scenes_sha256": file_sha256( door.run / runs.SCENES_NAME ), "scenes": boxes(), "claim": "px-smuggled" }
    answer = door.client.post( "/api/explainers/redraw", params={ "id": RUN_ID }, json=body )
    assert answer.status_code == 422 and answer.json()[ "detail" ][ 0 ][ "type" ] == "extra_forbidden"
    assert snapshot( door.root_of_videos ) == before and door.flow.given == []


def test_a_queued_run_whose_claim_went_stale_reads_as_interrupted( site ):
    runs.save_words( site.run, copy_of( site ), "px-queued" )
    folders.claim_narration( site.run, "px-queued" )
    os.utime( site.run / folders.MARKER_NAME, ( 1, 1 ) )
    body = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( body[ "stage" ], body[ "busy" ] ) == ( runs.INTERRUPTED, False )


def test_an_acceptance_that_is_kept_but_does_not_count_shows_as_not_accepted( site ):
    shown = judged( site )
    checks.accept_line( site.run / runs.SCENES_NAME, site.repos, site.run, "a-tap", 2, rests_on=shown[ "rests_on" ], fault="adds", reason=shown[ "reason" ], person="rick" )
    saved = json.loads( ( site.run / "checks.json" ).read_text() )
    second = next( line for line in saved[ "lines" ] if ( line[ "scene" ], line[ "line" ] ) == ( "a-tap", 2 ) )
    second[ "fault" ] = "misleads"           # the judge now gives another fault, so the acceptance waits
    ( site.run / "checks.json" ).write_text( json.dumps( saved ) )
    line = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "scenes" ][ 0 ][ "lines" ][ 1 ]
    assert ( line[ "acceptance" ][ "by" ], line[ "accepted" ] ) == ( "rick", False )


def test_a_redraws_claim_stays_live_while_its_job_waits_in_the_queue( door ):
    assert redraw( door ).status_code == 200
    job    = door.flow.given[ 0 ][ "job" ]
    waited = time.time() + folders.MARKER_STALE_SECONDS + 60
    assert folders.is_narrating( door.run, now=waited ), "a claim taken for a queued job outlives the ordinary stale age"
    assert not folders.is_narrating( door.run, now=time.time() + explainers.QUEUE_WAIT_SECONDS + folders.MARKER_STALE_SECONDS + 1 )
    assert folders.renew_narration( door.run, job.claim )      # once the job runs, it renews to the ordinary age
    assert not folders.is_narrating( door.run, now=waited )


def test_a_claim_with_no_wait_is_an_ordinary_claim( tmp_path ):
    assert folders.claim_narration( tmp_path, "dn-1" )
    assert not folders.is_narrating( tmp_path, now=time.time() + folders.MARKER_STALE_SECONDS + 1 )
