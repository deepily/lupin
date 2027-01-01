"""The narrate run: the doors, the checks under the claim, the renewal and the card."""

import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cosa.agents.podcast_generator.tts_client import PodcastTTSClient
from lupin_mcp.demo_video.compose import voice_sentences
from cosa.agents.demo_narration import cosa_interface
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from cosa.agents.process_explainer import checks
from cosa.agents.process_explainer import narrate
from cosa.agents.process_explainer import run_folder as runs
from cosa.agents.process_explainer import voices
from cosa.agents.process_explainer.job import ClaimLost
from cosa.rest import agentic_job_factory as factory
from cosa.rest import user_service
from cosa.rest.auth_middleware import require_admin
from cosa.rest.routers import demo_videos
from cosa.rest.routers.v2_ask import get_ask_flow
from lupin_mcp.demo_video.demo_script import ScriptError
from tests.unit.test_process_explainer_checks import REPO, StandIn
from tests.unit.test_process_explainer_redraw import Flow, door  # noqa: F401 -- door is a fixture
from tests.unit.test_process_explainer_run_folder import ADMIN, BAD_IDS, RUN_ID, client, site, snapshot  # noqa: F401 -- site is a fixture

COMMAND   = "agent router go to demo narration"
SENTENCES = [ "The phone asks the server to wait.", "The server keeps the reminder.", "A restart loses nothing." ]


class Paid:
    """A stand-in paid client that counts what it is asked to buy and can act while buying."""

    def __init__( self ):
        self.bought = []
        self.during = None

    def describe_request( self, segment, language ):
        return { "text": segment.text, "voice": "stand-in" }

    async def generate_segment_audio( self, segment, index, language="en" ):
        self.bought.append( segment.text )
        if self.during is not None: self.during( len( self.bought ) )
        return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=b"\x01\x00" * 8, success=True,
                                 final_seen=True, character_count=len( segment.text ) )


# The narrated video's own times: one scene, two lines, then one scene, one line, as the site's scene file has them.
SPOKEN = [ { "start": 0.0, "end": 3.5, "lines": [ { "start": 0.0, "end": 1.5 }, { "start": 1.5, "end": 3.5 } ] },
           { "start": 3.5, "end": 5.0, "lines": [ { "start": 3.5, "end": 5.0 } ] } ]


class Joined:
    """A make_video stand-in that voices through the real voice and notes the claim's age."""

    def __init__( self, site ):
        self.site   = site
        self.ages   = []
        self.after  = None
        self.asked  = 0

    def __call__( self, scenes, voice, output, on_voiced, on_progress, should_stop, on_joining=None ):
        self.asked += 1
        sentences = [ " ".join( line[ "text" ].split() ) for scene in scenes[ "scenes" ] for line in scene[ "lines" ] ]
        for index, text in enumerate( sentences ):
            if should_stop(): return None
            asyncio.run( voice.generate_segment_audio( SimpleNamespace( text=text, speaker="S", role="host" ), index ) )
            on_voiced( index + 1, len( sentences ) )
            self.ages.append( time.time() - ( self.site.run / folders.MARKER_NAME ).stat().st_mtime )
            if self.after is not None: self.after( index + 1 )
        on_progress( 1, 2, 3, 4 )
        on_progress( 2, 2, 4, 4 )
        output.write_bytes( b"mp4" )
        if should_stop(): return None
        return { "times": SPOKEN, "title_seconds": 4.0, "unconfirmed": sorted( voice.unconfirmed ), "frames": 4, "drawn": 4 }


@pytest.fixture
def narration( door, tmp_path, monkeypatch ):
    """The site with its checks passed, a stand-in paid client and drawing, and the cards."""
    door.paid   = Paid()
    door.joined = Joined( door )
    door.cards  = []
    async def record( message, **kwargs ): door.cards.append( ( message, kwargs ) )
    monkeypatch.setattr( cosa_interface, "notify_progress", record )
    monkeypatch.setattr( narrate, "PodcastTTSClient", lambda: door.paid )
    monkeypatch.setattr( narrate, "SavedVoice", lambda client: voices.SavedVoice( client, tmp_path / "clips" ) )
    monkeypatch.setattr( narrate, "make_video", door.joined )
    checks.check_explainer( door.run / runs.SCENES_NAME, door.repos, door.run, config=door.config, agy_bin=str( door.agy ), runner=StandIn() )
    name_the_narrator( door, narrator_now( door ) )   # as the preview job leaves a run
    return door


def build():
    return factory.create_agentic_job( COMMAND, { "folder": f"v1/{RUN_ID}", "explainer": RUN_ID }, "u1", "rick@example.com", "s1" )


def run_of( site ): return json.loads( ( site.run / runs.RUN_NAME ).read_text() )


def narrate_it( site ):
    return client().post( "/api/explainers/narrate", params={ "id": RUN_ID } )


# ---- the doors

def test_the_door_refuses_a_non_admin_before_reading_a_file( narration, monkeypatch ):
    monkeypatch.setattr( runs, "find_run_folder", lambda *args: pytest.fail( "a file was read" ) )
    assert client( admin=False ).post( "/api/explainers/narrate", params={ "id": RUN_ID } ).status_code == 403


@pytest.mark.parametrize( "make", [ make for make in BAD_IDS.values() ], ids=BAD_IDS.keys() )
def test_the_door_gives_every_bad_id_the_same_refusal_and_buys_nothing( narration, make ):
    run_id = make( narration )
    if not isinstance( run_id, str ): pytest.skip( "a query string id is always a string" )
    before = snapshot( narration.root_of_videos )
    answer = client().post( "/api/explainers/narrate", params={ "id": run_id } )
    assert ( answer.status_code, answer.json() ) == ( 404, { "detail": { "code": "not_found", "message": runs.NOT_A_RUN } } )
    assert snapshot( narration.root_of_videos ) == before and narration.flow.given == [] and narration.paid.bought == []


def test_the_door_queues_the_demo_narration_job_for_the_runs_folder( narration ):
    narration.client = client()
    narration.client.app.dependency_overrides[ get_ask_flow ] = lambda: narration.flow
    answer = narration.client.post( "/api/explainers/narrate", params={ "id": RUN_ID } )
    assert ( answer.status_code, answer.json()[ "job_id" ] ) == ( 200, "px-queued" )
    job = narration.flow.given[ 0 ][ "job" ]
    assert ( job.JOB_TYPE, job.folder, job.needs, job.routing_command ) == ( "demo_narration", f"v1/{RUN_ID}", ( runs.SCENES_NAME, ), COMMAND )
    assert narration.paid.bought == []


def post( narration, flow=None ):
    narration.client = client()
    narration.client.app.dependency_overrides[ get_ask_flow ] = lambda: flow or narration.flow
    return narration.client.post( "/api/explainers/narrate", params={ "id": RUN_ID } )


def changed_words( site ):
    data = json.loads( ( site.run / runs.SCENES_NAME ).read_text() )
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ] = "The phone asks again."
    ( site.run / runs.SCENES_NAME ).write_text( json.dumps( data ) )


def changed_explainer( site ):
    site.page.write_text( site.page.read_text() + "\nA new paragraph.\n" )


@pytest.mark.parametrize( "change", [ changed_words, changed_explainer ], ids=[ "the words", "the explainer" ] )
def test_the_door_refuses_what_changed_since_the_check_and_buys_nothing( narration, change ):
    change( narration )
    answer = post( narration )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "not_narratable" )
    assert narration.flow.given == [] and narration.paid.bought == []


def test_the_door_refuses_a_run_whose_notes_were_sent_and_a_dry_run( narration ):
    runs.update_run( narration.run, dry_run=True )
    assert post( narration ).json()[ "detail" ][ "message" ].startswith( "This run was a dry run" )
    runs.update_run( narration.run, dry_run=False )
    ( narration.run / "notes.json" ).write_text( json.dumps( { "sent_at": "x", "notes": { "a-tap": "no" }, "answered_by": None } ) )
    assert post( narration ).json()[ "detail" ][ "message" ].startswith( "Notes were sent" )
    assert narration.flow.given == []


def test_the_door_names_the_job_that_holds_the_run( narration ):
    folders.claim_narration( narration.run, "px-5678" )
    answer = post( narration )
    assert ( answer.status_code, answer.json()[ "detail" ][ "holder" ] ) == ( 409, "px-5678" )
    assert answer.json()[ "detail" ][ "message" ].endswith( "then press Narrate again." )
    assert narration.flow.given == []


def test_the_door_refuses_a_video_that_is_already_narrated( narration ):
    ( narration.run / folders.NARRATED_NAME ).write_bytes( b"mp4" )
    answer = post( narration )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "already_narrated" )


def test_the_door_says_when_the_job_cannot_be_built_for_this_login( narration, monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: { "roles": [ "user" ] } )
    answer = post( narration )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 403, "refused" ) and narration.flow.given == []


@pytest.mark.parametrize( "answer", [ { "status": "failed", "error": "full" }, { "status": "waiting" } ], ids=[ "refused", "no job id" ] )
def test_the_door_says_when_the_queue_does_not_take_the_job( narration, answer ):
    refused = post( narration, flow=Flow( answer ) )
    assert ( refused.status_code, refused.json()[ "detail" ][ "code" ] ) == ( 502, "queue_failed" )


def test_the_ordinary_narrate_door_refuses_an_explainers_folder( narration ):
    app = FastAPI()
    app.include_router( demo_videos.router )
    app.dependency_overrides[ require_admin ] = lambda: ADMIN
    app.dependency_overrides[ get_ask_flow ] = lambda: narration.flow
    answer = TestClient( app ).post( f"/api/demo-videos/{RUN_ID}/narrate" )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 404, "no_video" ) and narration.flow.given == []


def test_the_factory_refuses_a_folder_that_is_not_the_runs_and_an_ordinary_job_is_unchanged( narration ):
    with pytest.raises( factory.SubmitRefused, match="not the folder of the process explainer run" ):
        factory.create_agentic_job( COMMAND, { "folder": f"v1/{RUN_ID}", "explainer": "demo-20261217T170000Z-9999" }, "u1", "rick@example.com", "s1" )
    ( narration.run / runs.SCENES_NAME ).unlink()
    with pytest.raises( factory.SubmitRefused, match="not the folder of the process explainer run" ):
        build()
    plain = factory.create_agentic_job( COMMAND, { "folder": f"v1/{RUN_ID}" }, "u1", "rick@example.com", "s1" )
    assert ( plain.needs, plain.spoken_fn, plain.note_fn, plain.compose_fn ) == ( folders.NEEDS, None, None, None )


# ---- the run

def test_a_run_buys_each_sentence_once_and_a_second_request_buys_nothing( narration ):
    job = build()
    assert job.do_all() == f"Narrated demo video written for v1/{RUN_ID}."
    assert narration.paid.bought == SENTENCES
    assert ( narration.run / folders.NARRATED_NAME ).read_bytes() == b"mp4" and not ( narration.run / folders.MARKER_NAME ).exists()
    run = run_of( narration )
    assert ( run[ "stage" ], run[ "job_id" ], run[ "stopped_because" ] ) == ( runs.READY, job.id_hash, None )
    again = build().do_all()
    assert again == f"v1/{RUN_ID} is already narrated; no speech was bought."
    assert narration.paid.bought == SENTENCES and narration.joined.asked == 1


def test_the_view_gives_each_line_its_times_in_the_narrated_video_after_the_title_card( narration ):
    before = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert [ line[ "narrated_start" ] for scene in before[ "scenes" ] for line in scene[ "lines" ] ] == [ None, None, None ]
    build().do_all()
    view = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert [ ( line[ "narrated_start" ], line[ "narrated_end" ] ) for scene in view[ "scenes" ] for line in scene[ "lines" ] ] == [ ( 4.0, 5.5 ), ( 5.5, 7.5 ), ( 7.5, 9.0 ) ]


def test_a_second_run_with_the_clips_saved_buys_nothing_even_when_narrated_is_gone( narration ):
    build().do_all()
    ( narration.run / folders.NARRATED_NAME ).unlink()
    build().do_all()
    assert narration.paid.bought == SENTENCES and narration.joined.asked == 2


@pytest.mark.parametrize( "change", [ changed_words, changed_explainer ], ids=[ "the words", "the explainer" ] )
def test_what_changed_between_the_click_and_the_start_buys_nothing( narration, change ):
    job = build()
    change( narration )
    with pytest.raises( ValueError, match="has not passed its checks" ):
        job.do_all()
    assert narration.paid.bought == [] and narration.joined.asked == 0
    assert not ( narration.run / folders.NARRATED_NAME ).exists() and not ( narration.run / folders.MARKER_NAME ).exists()
    assert ( narration.cards[ -1 ][ 0 ], narration.cards[ -1 ][ 1 ][ "priority" ] ) == ( "The demo video narration failed.", "high" )


def test_a_run_whose_notes_were_sent_after_the_click_buys_nothing( narration ):
    job = build()
    ( narration.run / "notes.json" ).write_text( json.dumps( { "sent_at": "x", "notes": { "a-tap": "no" }, "answered_by": None } ) )
    with pytest.raises( ValueError, match="Notes were sent" ):
        job.do_all()
    assert narration.paid.bought == []


def test_a_scene_copy_that_no_longer_passes_buys_nothing( narration ):
    job = build()
    ( narration.run / runs.SCENES_NAME ).write_text( "{ not json" )
    with pytest.raises( ValueError, match="The scene file cannot be used" ):
        job.do_all()
    assert narration.paid.bought == []


def test_a_run_with_no_run_json_buys_nothing( narration ):
    job = build()
    ( narration.run / runs.RUN_NAME ).unlink()
    with pytest.raises( ValueError, match=runs.NOT_A_RUN ):
        job.do_all()
    assert narration.paid.bought == []


def test_the_words_voiced_are_the_scene_files_even_when_narration_txt_was_edited_by_hand( narration ):
    ( narration.run / folders.NARRATION ).write_text( "Words nobody wrote in the scene file.\n" )
    assert narrate.spoken_text( narration.run ) == "\n\n".join( SENTENCES ) + "\n"
    build().do_all()
    assert narration.paid.bought == SENTENCES


def test_the_spoken_text_of_a_scene_copy_that_does_not_pass_is_refused( narration ):
    ( narration.run / runs.SCENES_NAME ).write_text( "{ not json" )
    with pytest.raises( ValueError, match="The scene file cannot be used" ):
        narrate.spoken_text( narration.run )


def test_the_length_limit_still_applies_to_the_scene_files_words( narration, monkeypatch ):
    from cosa.agents.demo_narration import job as demo_job
    monkeypatch.setattr( demo_job, "required_positive_int", lambda key: 10 )
    with pytest.raises( ValueError, match="the limit is 10, so no speech was bought" ):
        build().do_all()
    assert narration.paid.bought == []


def test_the_claim_is_renewed_after_every_sentence_of_a_slow_stand_in( narration ):
    marker = narration.run / folders.MARKER_NAME
    def age( count ):
        old = time.time() - 600
        os.utime( marker, ( old, old ) )
    narration.paid.during = age
    build().do_all()
    assert len( narration.joined.ages ) == 3 and all( one < 5 for one in narration.joined.ages )


def test_a_run_whose_claim_was_taken_buys_no_further_sentence_and_says_so( narration ):
    marker = narration.run / folders.MARKER_NAME
    def take( count ):
        if count == 2: marker.write_text( "px-other" )
    narration.paid.during = take
    job = build()
    with pytest.raises( ClaimLost, match="Another run took over the folder" ):
        job.do_all()
    assert narration.paid.bought == SENTENCES[ :2 ]
    assert marker.read_text() == "px-other"
    lost = run_of( narration )[ "claim_lost" ]
    assert ( lost[ "job_id" ], lost[ "because" ] ) == ( job.id_hash, narrate.LOST_WORDS )
    assert not ( narration.run / folders.NARRATED_NAME ).exists()


def test_a_claim_taken_while_the_drawing_runs_stops_before_the_joining_is_trusted( narration ):
    marker = narration.run / folders.MARKER_NAME
    narration.joined.after = lambda number: marker.write_text( "px-other" ) if number == 3 else None
    with pytest.raises( ClaimLost ):
        build().do_all()
    assert marker.read_text() == "px-other" and narration.paid.bought == SENTENCES


def test_a_renewal_and_a_release_by_anyone_but_the_owner_and_on_an_empty_marker_change_nothing( tmp_path ):
    marker = tmp_path / folders.MARKER_NAME
    assert folders.claim_narration( tmp_path, "px-1" )
    old = time.time() - 300
    os.utime( marker, ( old, old ) )
    assert folders.renew_narration( tmp_path, "px-2" ) is False and marker.stat().st_mtime == pytest.approx( old, abs=1 )
    folders.release_narration( tmp_path, "px-2" )
    assert marker.read_text() == "px-1"
    marker.write_text( "" )
    assert folders.renew_narration( tmp_path, "px-1" ) is False
    folders.release_narration( tmp_path, "px-1" )
    assert marker.exists()


# ---- the cards

def test_the_job_card_says_where_the_run_is( narration ):
    build().do_all()
    words = [ ( message, kwargs[ "priority" ] ) for message, kwargs in narration.cards ]
    assert words == [ ( "Narrating the demo video.", "low" ), ( "Voiced sentence 1 of 3; 0 came from saved clips.", "low" ),
                      ( "Voiced sentence 2 of 3; 0 came from saved clips.", "low" ), ( "Voiced sentence 3 of 3; 0 came from saved clips.", "low" ),
                      ( "1 of 2 scenes drawn, 75 percent.", "low" ), ( "2 of 2 scenes drawn, 100 percent. The joining follows.", "low" ), ( "The narrated demo video is ready.", "low" ) ]


def test_the_drawing_lines_share_one_progress_group_so_the_card_updates_one_line_in_place( narration ):
    build().do_all()
    groups = [ kwargs.get( "progress_group_id" ) for message, kwargs in narration.cards if "scenes drawn" in message ]
    assert len( groups ) == 2 and groups[ 0 ] is not None and groups[ 0 ] == groups[ 1 ] and groups[ 0 ].startswith( "pg-" )
    others = [ kwargs for message, kwargs in narration.cards if not ( "scenes drawn" in message or message.startswith( "Voiced sentence" ) ) ]
    assert others and all( "progress_group_id" not in kwargs for kwargs in others )


def test_the_voicing_lines_share_one_progress_group_of_their_own( narration ):
    build().do_all()
    voiced  = [ kwargs.get( "progress_group_id" ) for message, kwargs in narration.cards if message.startswith( "Voiced sentence" ) ]
    drawing = { kwargs.get( "progress_group_id" ) for message, kwargs in narration.cards if "scenes drawn" in message }
    assert len( voiced ) == 3 and len( set( voiced ) ) == 1 and str( voiced[ 0 ] ).startswith( "pg-" )
    assert voiced[ 0 ] not in drawing


def test_a_second_narration_draws_into_its_own_progress_group( narration ):
    build().do_all()
    first = { kwargs[ "progress_group_id" ] for message, kwargs in narration.cards if "progress_group_id" in kwargs }
    ( narration.run / folders.NARRATED_NAME ).unlink()
    narration.cards.clear()
    ( narration.run / folders.NARRATION ).write_text( "x" )
    build().do_all()
    second = { kwargs[ "progress_group_id" ] for message, kwargs in narration.cards if "progress_group_id" in kwargs }
    assert len( first ) == len( second ) == 2 and not first & second


def test_clips_already_saved_are_counted_on_the_card( narration ):
    build().do_all()
    ( narration.run / folders.NARRATED_NAME ).unlink()
    narration.cards.clear()
    ( narration.run / folders.NARRATION ).write_text( "x" )   # the run is no longer current, the clips are
    build().do_all()
    assert narration.cards[ 3 ][ 0 ] == "Voiced sentence 3 of 3; 3 came from saved clips."


def test_the_finished_card_names_edited_words_and_the_copy_back_command( narration ):
    runs.update_run( narration.run, edited=True )
    job = build()
    job.do_all()
    command = narrate.COPY_BACK_COMMAND.format( run_id=RUN_ID )
    assert command in job.artifacts[ "abstract" ] and "not in git yet" in job.artifacts[ "abstract" ]
    assert command in narration.cards[ -1 ][ 1 ][ "abstract" ]


def test_the_finished_card_says_nothing_of_words_that_were_not_edited_or_were_copied_back( narration ):
    plain = build()
    plain.do_all()
    assert "git" not in plain.artifacts[ "abstract" ]
    assert narrate.copy_back_note( narration.run ) == ""
    runs.update_run( narration.run, edited=True, copied_back_sha256=narration_sha( narration ) )
    assert narrate.copy_back_note( narration.run ) == ""
    ( narration.run / runs.RUN_NAME ).unlink()
    assert narrate.copy_back_note( narration.run ) == ""


def narration_sha( site ):
    from cosa.utils.file_hash import file_sha256
    return file_sha256( site.run / runs.SCENES_NAME )


# ---- stops and failures

def test_a_cancel_during_the_run_stops_it_before_the_next_sentence_and_gives_the_run_back( narration ):
    job = build()
    narration.joined.after = lambda number: setattr( job, "_cancel_requested", True )
    with pytest.raises( RuntimeError, match="The narration was cancelled" ):
        job.do_all()
    assert narration.paid.bought == SENTENCES[ :1 ]
    run = run_of( narration )
    assert ( run[ "stage" ], "cancelled" in run[ "stopped_because" ] ) == ( runs.READY, True )
    assert not ( narration.run / folders.MARKER_NAME ).exists()


def test_a_failure_gives_the_run_back_with_its_reason( narration ):
    def boom( count ): raise OSError( "disk full" )
    narration.paid.during = boom
    with pytest.raises( Exception, match="disk full" ):
        build().do_all()
    run = run_of( narration )
    assert ( run[ "stage" ], run[ "stopped_because" ] ) == ( runs.READY, "the narration failed: disk full" )


def test_a_claim_taken_when_the_run_asks_whether_to_stop_ends_it_before_anything_more_is_done( narration, monkeypatch ):
    marker = narration.run / folders.MARKER_NAME
    def only_asks( scenes, voice, output, on_voiced, on_progress, should_stop, on_joining=None ):
        marker.write_text( "px-other" )
        return should_stop()
    monkeypatch.setattr( narrate, "make_video", only_asks )
    with pytest.raises( ClaimLost ):
        build().do_all()
    assert ( marker.read_text(), run_of( narration )[ "claim_lost" ] is not None ) == ( "px-other", True )


def test_a_failure_after_the_claim_was_taken_leaves_the_run_to_its_new_holder( narration, monkeypatch ):
    marker = narration.run / folders.MARKER_NAME
    def loses_then_fails( scenes, voice, output, on_voiced, on_progress, should_stop, on_joining=None ):
        marker.write_text( "px-other" )
        raise OSError( "disk full" )
    monkeypatch.setattr( narrate, "make_video", loses_then_fails )
    with pytest.raises( Exception, match="disk full" ):
        build().do_all()
    run = run_of( narration )
    assert ( run[ "stage" ], run[ "stopped_because" ], marker.read_text() ) == ( runs.NARRATING, None, "px-other" )


# ---- what the view says

def test_the_view_says_whether_the_run_is_narrated_and_links_the_video( narration ):
    first = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( first[ "narrated" ], first[ "narrated_video" ] ) == ( False, None )
    build().do_all()
    later = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( later[ "narrated" ], later[ "narrated_video" ], later[ "stage" ] ) == (
        True, f"/api/docs/file?path=lupin/io/demo-videos/v1/{RUN_ID}/narrated.mp4&v={( narration.run / folders.NARRATED_NAME ).stat().st_mtime_ns}", runs.READY )


def test_a_narrating_run_with_no_live_claim_reads_as_interrupted( narration ):
    runs.update_run( narration.run, stage=runs.NARRATING )
    body = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( body[ "stage" ], body[ "busy" ] ) == ( runs.INTERRUPTED, False )
    folders.claim_narration( narration.run, "px-1" )
    assert client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "stage" ] == runs.NARRATING


def test_save_words_remembers_that_the_words_were_edited_and_keeps_saying_so( narration ):
    data = json.loads( ( narration.run / runs.SCENES_NAME ).read_text() )
    assert runs.save_words( narration.run, data, "px-3" )[ "edited" ] is False
    changed = json.loads( json.dumps( data ) )
    changed[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ] = "The phone asks again."
    assert runs.save_words( narration.run, changed, "px-4" )[ "edited" ] is True
    assert runs.save_words( narration.run, changed, "px-5" )[ "edited" ] is True
    run = run_of( narration )
    assert runs.words_not_copied_back( narration.run, run ) is True
    assert runs.words_not_copied_back( narration.run, { **run, "copied_back_sha256": narration_sha( narration ) } ) is False
    assert runs.words_not_copied_back( narration.run, { **run, "edited": False } ) is False


def test_the_counting_voice_counts_saved_and_bought_sentences_and_not_failures():
    class Wrapped:
        unconfirmed = { 2 }
        def __init__( self, *counts ): self.counts = list( counts )
        async def generate_segment_audio( self, segment, index, language="en" ):
            count = self.counts.pop( 0 )
            return TTSSegmentResult( segment_index=index, speaker="S", role="host", success=count is not None, character_count=count or 0 )
    counting = narrate._CountingVoice( Wrapped( 0, 12, None ) )
    for index in range( 3 ): asyncio.run( counting.generate_segment_audio( SimpleNamespace( text="x" ), index ) )
    assert ( counting.saved, counting.bought, counting.unconfirmed ) == ( 1, 1, { 2 } )


def test_a_scene_copy_that_stops_passing_inside_the_function_buys_nothing( narration ):
    ( narration.run / runs.SCENES_NAME ).write_text( "{ not json" )
    with pytest.raises( ValueError, match="The scene file cannot be used" ):
        narrate.make_compose( SimpleNamespace( id_hash="px-1" ), narration.run )( None, None, None )
    assert narration.paid.bought == []


# ---- the narrator the preview was timed for

def name_the_narrator( site, name ):
    """Write run.json's narrator as the preview job does; None takes the field out."""
    run = run_of( site )
    run.pop( "narrator", None )
    if name is not None: run[ "narrator" ] = name
    ( site.run / runs.RUN_NAME ).write_text( json.dumps( run ) )


def ask_to_narrate( site ):
    """Call the narrate door with the site's stand-in flow behind it."""
    asking = client()
    asking.app.dependency_overrides[ get_ask_flow ] = lambda: site.flow
    return asking.post( "/api/explainers/narrate", params={ "id": RUN_ID } )


def view_of( site ):
    return client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()


def narrator_now( site ):
    return voices.narrator_of( json.loads( ( site.run / runs.SCENES_NAME ).read_text() ) )


def test_a_preview_timed_for_another_voice_is_refused_at_the_door_and_buys_nothing( narration ):
    name_the_narrator( narration, "Somebody Else" )
    now    = narrator_now( narration )
    answer = ask_to_narrate( narration )
    said   = f"The preview was timed for Somebody Else, and narrating now would use {now}. Start a new preview run and narrate that one."
    assert answer.status_code == 409 and answer.json()[ "detail" ][ "message" ] == said
    assert ( view_of( narration )[ "may_narrate" ], view_of( narration )[ "why_not" ] ) == ( False, said )
    assert narration.paid.bought == [] and narration.flow.given == []


@pytest.mark.parametrize( "spell", [ str, str.upper ] )
def test_a_preview_timed_for_this_voice_may_be_narrated( narration, spell ):
    name_the_narrator( narration, spell( narrator_now( narration ) ) )
    view = view_of( narration )
    assert ( view[ "may_narrate" ], view[ "why_not" ], view[ "narrator_note" ] ) == ( True, None, None )


def test_a_narrator_that_cannot_be_worked_out_now_is_refused_in_words( narration, monkeypatch ):
    name_the_narrator( narration, "Mr. Radio" )
    def broken( scenes ): raise ValueError( "no such voice" )
    monkeypatch.setattr( runs, "narrator_of", broken )
    view = view_of( narration )
    assert view[ "may_narrate" ] is False and view[ "why_not" ].endswith( "cannot be worked out: no such voice" )


def test_an_old_run_with_no_narrator_is_narrated_and_the_page_and_card_say_so( narration ):
    name_the_narrator( narration, None )
    ( narration.run / runs.PREVIEW_NAME ).write_bytes( b"mp4" )
    view = view_of( narration )
    assert ( view[ "may_narrate" ], view[ "narrator_note" ] ) == ( True, runs.NARRATOR_NOT_RECORDED )
    assert ask_to_narrate( narration ).status_code == 200
    narration.flow.given[ 0 ][ "job" ].do_all()
    assert runs.NARRATOR_NOT_RECORDED in [ message for message, _ in narration.cards ]
    assert view_of( narration )[ "narrator_note" ] is None


# ---- the click approves the drawing

def test_narrate_pins_the_drawing_under_a_claim_before_it_queues( narration, monkeypatch ):
    held = []
    monkeypatch.setattr( runs, "pin_approved", lambda directory, repos: held.append( ( folders.claim_holder( directory ) is not None, len( narration.flow.given ) ) ) )
    assert post( narration ).status_code == 200
    assert held == [ ( True, 0 ) ]
    assert folders.claim_holder( narration.run ) is None


@pytest.mark.parametrize( "failure", [ ValueError( "the drawing cannot be pinned until it passes" ), ScriptError( "there is no usable checks.json" ) ] )
def test_narrate_queues_nothing_when_the_drawing_cannot_be_pinned( narration, monkeypatch, failure ):
    def refuse( directory, repos ): raise failure
    monkeypatch.setattr( runs, "pin_approved", refuse )
    answer = post( narration )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "not_pinned" )
    assert str( failure ) in answer.json()[ "detail" ][ "message" ]
    assert narration.flow.given == [] and folders.claim_holder( narration.run ) is None


def test_narrate_that_loses_the_race_for_the_claim_pins_and_queues_nothing( narration, monkeypatch ):
    monkeypatch.setattr( folders, "claim_narration", lambda directory, owner, wait_seconds=0: False )
    answer = post( narration )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "busy" )
    assert narration.flow.given == []


# ---- a change of pause on a narrated run (relisten)

def relisten( site, pauses, sha=None, flow=None ):
    asking = client()
    asking.app.dependency_overrides[ get_ask_flow ] = lambda: flow or site.flow
    return asking.post( "/api/explainers/relisten", params={ "id": RUN_ID }, json={ "scenes_sha256": sha or narration_sha( site ), "pauses": pauses } )


def first_scene( site ): return json.loads( ( site.run / runs.SCENES_NAME ).read_text() )[ "scenes" ][ 0 ]


@pytest.fixture
def narrated( narration ):
    """The site narrated once, so every sentence's speech is saved."""
    build().do_all()
    narration.paid.bought.clear()
    return narration


def test_the_view_offers_a_relisten_only_for_a_narrated_run_with_every_clip_saved( narration, tmp_path ):
    assert view_of( narration )[ "can_relisten" ] is False
    build().do_all()
    assert view_of( narration )[ "can_relisten" ] is True
    next( ( tmp_path / "clips" ).glob( "*.pcm" ) ).unlink()
    assert view_of( narration )[ "can_relisten" ] is False


def test_a_relisten_saves_the_pause_and_its_job_buys_nothing( narrated ):
    name   = first_scene( narrated )[ "name" ]
    answer = relisten( narrated, { name: 4.5 } )
    assert ( answer.status_code, answer.json()[ "job_id" ] ) == ( 200, "px-queued" ), answer.text
    assert first_scene( narrated )[ "pause" ] == 4.5
    seen = view_of( narrated )
    assert ( seen[ "narrated" ], seen[ "stage" ], seen[ "scenes" ][ 0 ][ "pause" ], seen[ "can_relisten" ] ) == ( False, runs.READY, 4.5, True )
    job = narrated.flow.given[ -1 ][ "job" ]
    assert job.original_args[ "saved_only" ] is True
    job.do_all()
    assert ( narrated.paid.bought, view_of( narrated )[ "narrated" ], run_of( narrated )[ "stage" ] ) == ( [], True, runs.READY )


def test_a_relisten_can_give_a_scene_back_its_default_pause( narrated ):
    name = first_scene( narrated )[ "name" ]
    assert relisten( narrated, { name: 3 } ).status_code == 200
    narrated.flow.given[ -1 ][ "job" ].do_all()
    assert relisten( narrated, { name: None } ).status_code == 200
    assert "pause" not in first_scene( narrated )


def test_the_relisten_job_reads_relistening_while_it_works_and_cannot_buy( narrated, tmp_path ):
    assert relisten( narrated, { first_scene( narrated )[ "name" ]: 2 } ).status_code == 200
    job    = narrated.flow.given[ -1 ][ "job" ]
    stages = []
    narrated.joined.after = lambda count: stages.append( run_of( narrated )[ "stage" ] )
    for clip in ( tmp_path / "clips" ).glob( "*.pcm" ): clip.unlink()   # swept between the click and the start
    job.do_all()
    assert ( narrated.paid.bought, stages[ 0 ] ) == ( [], runs.RELISTENING )


@pytest.mark.parametrize( "pauses, status, code", [
    ( { "no such scene": 1 }, 409, "changed" ),
    ( {}, 409, "nothing_to_send" ),
    ( "BAD", 422, "words_refused" ),
], ids=[ "an unknown scene", "nothing changed", "a pause too long" ] )
def test_a_relisten_refuses_and_changes_nothing( narrated, pauses, status, code ):
    if pauses == "BAD": pauses = { first_scene( narrated )[ "name" ]: 11 }
    before = snapshot( narrated.run )
    answer = relisten( narrated, pauses )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( status, code ), answer.text
    assert snapshot( narrated.run ) == before and narrated.flow.given == []


def test_a_relisten_refuses_a_stale_page_a_held_run_and_a_run_never_narrated( narration ):
    name = first_scene( narration )[ "name" ]
    assert relisten( narration, { name: 2 } ).json()[ "detail" ][ "code" ] == "not_narratable"
    build().do_all()
    assert relisten( narration, { name: 2 }, sha="0" * 64 ).json()[ "detail" ][ "code" ] == "changed"
    folders.claim_narration( narration.run, "px-1" )
    assert relisten( narration, { name: 2 } ).json()[ "detail" ][ "code" ] == "busy"


def test_a_relisten_refuses_a_run_that_may_no_longer_be_narrated( narrated ):
    runs.update_run( narrated.run, dry_run=True )
    assert relisten( narrated, { first_scene( narrated )[ "name" ]: 2 } ).json()[ "detail" ][ "code" ] == "not_narratable"


def test_a_relisten_that_would_buy_is_refused_before_anything_is_saved( narrated, tmp_path ):
    next( ( tmp_path / "clips" ).glob( "*.pcm" ) ).unlink()
    before = snapshot( narrated.run )
    answer = relisten( narrated, { first_scene( narrated )[ "name" ]: 2 } )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 409, "would_buy" )
    assert snapshot( narrated.run ) == before and narrated.paid.bought == []


def test_a_relisten_says_when_the_job_cannot_be_built_or_the_claim_is_lost( narrated, monkeypatch ):
    name = first_scene( narrated )[ "name" ]
    monkeypatch.setattr( folders, "claim_narration", lambda *args, **kwargs: False )
    assert relisten( narrated, { name: 2 } ).json()[ "detail" ][ "code" ] == "busy"
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: { "roles": [ "user" ] } )
    assert relisten( narrated, { name: 2 } ).status_code == 403


def test_a_relisten_the_queue_does_not_take_says_so_and_keeps_the_pause( narrated ):
    answer = relisten( narrated, { first_scene( narrated )[ "name" ]: 2 }, flow=Flow( { "status": "failed", "error": "full" } ) )
    assert ( answer.status_code, answer.json()[ "detail" ][ "code" ] ) == ( 502, "queue_failed" )
    assert ( first_scene( narrated )[ "pause" ], run_of( narrated )[ "stage" ] ) == ( 2, runs.FAILED )


def test_unsaved_speech_names_each_clip_as_compose_does( tmp_path ):
    # The real client names a clip from its text and voice, and asks no key for that; only the buying is stood in.
    client_ = PodcastTTSClient()
    async def bought( segment, index, language="en" ):
        return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=b"\x01\x00", success=True, final_seen=True )
    client_.generate_segment_audio = bought
    scenes = { "speaker": "Maria", "scenes": [ { "lines": [ { "text": "One two." }, { "text": "Three four.", "speaker": "Mr. Radio" } ] } ] }
    held   = voices.SavedVoice( client_, tmp_path )
    assert narrate.unsaved_speech( scenes, held ) == 2
    asyncio.run( voice_sentences( [ "One two.", "Three four." ], [ "Maria", "Mr. Radio" ], held ) )
    assert narrate.unsaved_speech( scenes, held ) == 0
