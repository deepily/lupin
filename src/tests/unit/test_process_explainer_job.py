"""The explainer's preview run: copy, claim, checks, drawing, and how each end leaves it."""

import asyncio
import functools
import hashlib
import json
import os
import subprocess
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import cosa.rest.routers.queues as queues_mod
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.podcast_generator.tts_client import PodcastTTSClient
from cosa.agents.process_explainer import checks, cosa_interface
from cosa.agents.process_explainer import job as mod
from cosa.agents.process_explainer import run_folder as runs
from cosa.agents.process_explainer import video
from cosa.agents.process_explainer.timing import times_for
from cosa.rest.job_state import JobState
from lupin_mcp.demo_video import compose
from lupin_mcp.demo_video.compose import ComposeError
from lupin_mcp.demo_video.demo_replay import demo_folder, make_demo_id
from tests.unit.test_process_explainer_checks import PNG, UNAVAILABLE, REPO, Looker, Site, StandIn, rulings, said, scene_data

SOURCE = f"{REPO}/docs/snooze.scenes.json"
ADMIN  = { "uid": "u1", "email": "rick@example.com", "roles": [ "admin" ] }


@pytest.fixture
def site( tmp_path, monkeypatch ):
    """A served repo with a scene file, a demo video root in tmp_path, and no speech service."""
    found = Site( tmp_path )
    root  = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    monkeypatch.setattr( mod, "checked_release", lambda release: "v1" )
    monkeypatch.setattr( mod, "make_demo_folder", lambda release: _made( demo_folder( tmp_path, release, make_demo_id() ) ) )
    monkeypatch.setattr( runs, "served_repos", lambda: found.repos )
    def touched( *args, **kwargs ): raise AssertionError( "the paid client was touched" )
    for name in ( "__init__", "describe_request", "generate_segment_audio" ): monkeypatch.setattr( PodcastTTSClient, name, touched )
    found.videos = root
    found.drawn  = []
    def draw_stills( data, folder ):
        found.drawn.append( Path( folder ) )
        paths = [ Path( folder ) / f"scene-{number}.png" for number, _ in enumerate( data[ "scenes" ], start=1 ) ]
        for number, path in enumerate( paths, start=1 ): path.write_bytes( PNG + bytes( [ number ] ) )
        return paths
    monkeypatch.setattr( mod, "draw_stills", draw_stills )
    return found


def _made( directory ):
    directory.mkdir( parents=True )
    return directory


@pytest.fixture
def cards( monkeypatch ):
    """Every progress card the job sends, with the identity it was sent under."""
    sent = []
    async def record( message, **kwargs ): sent.append( ( message, kwargs, cosa_interface.TARGET_USER ) )
    monkeypatch.setattr( cosa_interface, "notify_progress", record )
    return sent


def passing_judge( site ):
    """The real check, with an agy stand-in that passes every line."""
    return functools.partial( checks.check_explainer, config=site.config, agy_bin=str( site.agy ), runner=Looker( json.dumps( rulings( "ok", "ok", "ok" ) ) ), sleep=site.waits.append )


def fake_video( calls, before_end=None ):
    """A make_video stand-in that reports once through each callback and writes a small preview."""
    def make( scenes, voice, output, on_voiced, on_progress, should_stop, on_joining=None ):
        calls.append( type( voice ).__name__ )
        on_voiced( 1, 3 )
        on_progress( 2, 2, 50, 75 )
        if before_end is not None: before_end( output.parent )
        if should_stop(): return None
        output.write_bytes( b"mp4" )
        return { "times": times_for( scenes, [ 1.0, 2.0, 1.5 ] ), "unconfirmed": [], "frames": 113, "drawn": 9 }
    return make


def make_job( site, **over ):
    values = dict( scene_path=str( site.scene ), source=SOURCE, user_id="u1", user_email="rick@example.com", session_id="s1",
                   check_fn=passing_judge( site ), video_fn=fake_video( [] ) )
    values.update( over )
    return mod.ProcessExplainerJob( **values )


def the_folder( site ):
    found = list( site.videos.glob( "v1/*" ) )
    assert len( found ) == 1
    return found[ 0 ]


def run_of( directory ): return json.loads( ( directory / runs.RUN_NAME ).read_text() )


def free( directory ):
    """Whether another run could claim the folder now; the claim taken to find out is given back."""
    won = folders.claim_narration( directory, "px-other" )
    if won: folders.release_narration( directory, "px-other" )
    return won


def test_the_job_identifies_itself( site ):
    job = make_job( site )
    assert ( job.JOB_TYPE, job.id_hash.startswith( "px-" ), job.cost_summary ) == ( "process_explainer", True, None )
    assert job.last_question_asked == f"[Process explainer preview] {SOURCE}"
    assert make_job( site, dry_run=True ).last_question_asked == f"[Process explainer dry run] {SOURCE}"
    assert make_job( site, check_fn=None, video_fn=None ).check_fn is checks.check_explainer


def test_a_run_copies_checks_draws_and_links_the_viewer( site, cards ):
    calls = []
    job   = make_job( site, video_fn=fake_video( calls ), answers="demo-20261217T000000Z-abcd" )
    said_ = job.do_all()
    directory = the_folder( site )
    run_id    = directory.name
    assert said_ == "The preview of How a snooze works is ready. It runs 4 seconds, in 2 scenes."
    assert job.state == JobState.COMPLETED and calls == [ "PacingVoice" ]
    assert ( directory / runs.SCENES_NAME ).read_bytes() == site.scene.read_bytes()
    run = run_of( directory )
    assert ( run[ "stage" ], run[ "source" ], run[ "job_id" ], run[ "dry_run" ], run[ "answers" ], run[ "seconds" ], run[ "title_seconds" ] ) == (
        runs.READY, SOURCE, job.id_hash, False, "demo-20261217T000000Z-abcd", 4.5, 0.0 )
    assert run[ "narrator" ] == mod.narrator_of( json.loads( site.scene.read_bytes() ) )
    assert run[ "source_sha256" ] == hashlib.sha256( site.scene.read_bytes() ).hexdigest()
    names = sorted( path.name for path in directory.iterdir() )
    assert names == sorted( [ ".narrating.lock", "checks.json", "explainer.scenes.json", "preview.mp4", "run.json", "scene-1.mmd", "scene-1.svg",
                              "scene-2.mmd", "scene-2.svg", "stills", "title.txt" ] )
    assert "video.webm" not in names and free( directory )
    assert ( directory / "scene-1.svg" ).read_text().startswith( "<svg" ) and "flowchart" in ( directory / "scene-2.mmd" ).read_text()
    assert job.artifacts[ "abstract" ].startswith( f"[Open the preview](/app/explainers/preview?id={run_id})" )
    assert job.artifacts[ "video_path" ] == f"demo-videos/v1/{run_id}/preview.mp4"
    assert [ ( message, kwargs[ "priority" ], kwargs[ "job_id" ], user ) for message, kwargs, user in cards ] == [
        ( "Checking the quotes and the narration of the explainer.", "low", job.id_hash, "rick@example.com" ),
        ( "The checks passed. Drawing the preview.", "low", job.id_hash, "rick@example.com" ) ]


def test_the_judge_is_given_a_still_of_each_scene_and_the_run_keeps_what_it_saw( site, cards ):
    agy = Looker( json.dumps( rulings( "ok", "ok", "ok" ) ) )
    job = make_job( site, check_fn=functools.partial( checks.check_explainer, config=site.config, agy_bin=str( site.agy ), runner=agy, sleep=site.waits.append ) )
    job.do_all()
    directory = the_folder( site )
    kept      = [ directory / mod.STILLS_NAME / "scene-1.png", directory / mod.STILLS_NAME / "scene-2.png" ]
    assert site.drawn == [ directory / mod.STILLS_NAME ]
    assert agy.held == { "picture-1.png": PNG + bytes( [ 1 ] ), "picture-2.png": PNG + bytes( [ 2 ] ) }
    assert [ path.read_bytes() for path in kept ] == list( agy.held.values() )
    assert json.loads( ( directory / "checks.json" ).read_text() )[ "judged" ][ "stills" ] == checks.hash_stills( [ str( path ) for path in kept ] )


def test_a_run_folder_that_already_holds_stills_is_drawn_into_again( site, cards, monkeypatch ):
    def made( release ):
        folder = _made( demo_folder( site.root.parent, release, make_demo_id() ) )
        ( folder / mod.STILLS_NAME ).mkdir()
        return folder
    monkeypatch.setattr( mod, "make_demo_folder", made )
    job = make_job( site )
    assert job.do_all().endswith( "in 2 scenes." ) and job.state == JobState.COMPLETED
    assert site.drawn == [ the_folder( site ) / mod.STILLS_NAME ]


def test_a_dry_run_draws_no_stills_and_gives_the_stand_in_judge_none( site, cards ):
    make_job( site, dry_run=True, check_fn=functools.partial( checks.check_explainer, config=site.config ) ).do_all()
    assert site.drawn == [] and not ( the_folder( site ) / mod.STILLS_NAME ).exists()


def test_a_title_card_counts_in_the_length_and_the_line_times( site, cards, monkeypatch ):
    site.write( scene_data( title_card={ "heading": "Snooze" }, closing_card={ "heading": "End" } ) )
    monkeypatch.setattr( mod, "required_non_negative_float", { mod.TITLE_KEY: 4.0, mod.CLOSING_KEY: 3.0 }.__getitem__ )
    make_job( site ).do_all()
    run = run_of( the_folder( site ) )
    assert ( run[ "title_seconds" ], run[ "seconds" ] ) == ( 4.0, 11.5 )


def test_progress_from_inside_a_step_is_rate_limited_and_says_where_it_is( site, cards, monkeypatch ):
    monkeypatch.setattr( mod, "PROGRESS_SECONDS", 0 )
    make_job( site ).do_all()
    assert [ message for message, _, _ in cards ] == [
        "Checking the quotes and the narration of the explainer.", "Asking the judge about the narration.", "The checks passed. Drawing the preview.",
        "Timing sentence 1 of 3.", "2 of 2 scenes drawn. The joining follows." ]
    assert { kwargs[ "priority" ] for _, kwargs, _ in cards } == { "low" }


def test_a_callback_renews_the_claim( site, cards ):
    ages = []
    def age_then_look( directory ):
        os.utime( directory / folders.MARKER_NAME, ( 1, 1 ) )
        ages.append( folders.is_narrating( directory ) )
    make_job( site, video_fn=fake_video( [], before_end=age_then_look ) ).do_all()
    assert ages == [ False ]                # aged, and then should_stop renewed it before the joining
    assert run_of( the_folder( site ) )[ "stage" ] == runs.READY


def test_a_lost_claim_stops_the_run_and_leaves_the_other_runs_claim( site, cards ):
    def taken( directory ):
        ( directory / folders.MARKER_NAME ).write_text( "px-other" )
    job = make_job( site, video_fn=fake_video( [], before_end=taken ) )
    with pytest.raises( mod.ClaimLost ):
        job.do_all()
    directory = the_folder( site )
    assert job.state == JobState.FAILED
    assert ( directory / folders.MARKER_NAME ).read_text() == "px-other"
    run = run_of( directory )
    assert run[ "stage" ] == runs.DRAWING      # the stage is the holder's to write
    assert ( run[ "claim_lost" ][ "job_id" ], run[ "claim_lost" ][ "because" ] ) == ( job.id_hash, "Another run took over the folder, so this run stopped where it was." )
    assert "failed" in job.artifacts[ "abstract" ]


def test_a_claim_taken_during_the_checks_stops_the_run_before_any_drawing( site, cards ):
    calls = []
    def check_then_lose( copy, repos, folder, **kwargs ):
        result = passing_judge( site )( copy, repos, folder, **kwargs )
        ( site.videos.glob( "v1/*" ).__next__() / folders.MARKER_NAME ).write_text( "px-other" )
        return result
    job = make_job( site, check_fn=check_then_lose, video_fn=fake_video( calls ) )
    with pytest.raises( mod.ClaimLost ):
        job.do_all()
    assert calls == [ ] and "claim_lost" in run_of( the_folder( site ) )


def test_the_drawing_callback_renews_the_claim( site, cards ):
    seen = []
    def draw_only( scenes, voice, output, on_voiced, on_progress, should_stop, on_joining=None ):
        os.utime( output.parent / folders.MARKER_NAME, ( 1, 1 ) )
        on_progress( 1, 2, 1, 75 )
        seen.append( folders.is_narrating( output.parent ) )
        return None
    make_job( site, video_fn=draw_only ).do_all()
    assert seen == [ True ]


@pytest.mark.parametrize( "verdicts", [ ( "ok", "adds", "ok" ), None ], ids=[ "the judge refuses a line", "a quote is false" ] )
def test_a_refused_check_stops_before_drawing_and_frees_the_folder( site, cards, verdicts ):
    if verdicts is None:
        data = scene_data()
        data[ "scenes" ][ 1 ][ "quote" ] = "everything is lost on the way"
        site.write( data )
    agy   = Looker( json.dumps( rulings( *( verdicts or ( "ok", "ok", "ok" ) ) ) ) )
    calls = []
    job   = make_job( site, check_fn=functools.partial( checks.check_explainer, config=site.config, agy_bin=str( site.agy ), runner=agy ),
                      video_fn=fake_video( calls ) )
    said_ = job.do_all()
    directory = the_folder( site )
    assert said_ == "The preview of How a snooze works was refused by its checks, so nothing was drawn. The faults are on the card."
    assert job.state == JobState.COMPLETED and calls == []
    run = run_of( directory )
    assert run[ "stage" ] == runs.REFUSED and run[ "stopped_because" ] in job.artifacts[ "abstract" ]
    assert not ( directory / "preview.mp4" ).exists() and free( directory )


def test_a_check_that_could_not_be_made_fails_the_job_and_frees_the_folder( site, cards ):
    calls = []
    job   = make_job( site, check_fn=functools.partial( checks.check_explainer, config=site.config, agy_bin=str( site.agy ), runner=StandIn( UNAVAILABLE ),
                                                        sleep=lambda seconds: None ), video_fn=fake_video( calls ) )
    with pytest.raises( RuntimeError, match="^The judge could not check the narration, so nothing was drawn. could not check: unavailable" ):
        job.do_all()
    directory = the_folder( site )
    assert ( job.state, calls, run_of( directory )[ "stage" ] ) == ( JobState.FAILED, [], runs.FAILED )
    assert job.error.startswith( "The judge could not check" ) and free( directory )


def test_a_failed_drawing_fails_the_job_and_frees_the_folder( site, cards ):
    def broken( *args, **kwargs ): raise ComposeError( "The drawing stopped at 1.00 s: no browser" )
    job = make_job( site, video_fn=broken )
    with pytest.raises( ComposeError ):
        job.do_all()
    directory = the_folder( site )
    run       = run_of( directory )
    assert ( job.state, run[ "stage" ], run[ "stopped_because" ] ) == ( JobState.FAILED, runs.FAILED, "The drawing stopped at 1.00 s: no browser" )
    assert job.artifacts[ "abstract" ].endswith( "The preview run failed: The drawing stopped at 1.00 s: no browser" )
    assert not ( directory / "preview.mp4" ).exists() and free( directory )


@pytest.mark.parametrize( "content", [ "not json", json.dumps( scene_data( grid=7 ) ) ] )
def test_a_scene_file_that_cannot_be_used_is_refused_before_any_folder( site, cards, content ):
    site.scene.write_text( content )
    job = make_job( site )
    with pytest.raises( ValueError, match="^The scene file cannot be used" ):
        job.do_all()
    assert not site.videos.exists() and cards == []
    assert job.artifacts[ "abstract" ].startswith( f"The scene file {SOURCE} cannot be used" )


def test_a_cancel_before_the_start_makes_nothing( site, cards ):
    job = make_job( site )
    job.request_cancel()
    assert job.do_all() == "The explainer preview was cancelled before anything was made."
    assert not site.videos.exists()


def test_a_cancel_during_the_checks_stops_at_the_wait_before_a_second_try( site, cards ):
    job = make_job( site )
    agy = StandIn( UNAVAILABLE, said( json.dumps( rulings( "ok", "ok", "ok" ) ) ) )
    job.check_fn = functools.partial( passing_judge( site ), runner=_cancel_then( job, agy ), sleep=lambda seconds: None )
    assert job.do_all().startswith( "The explainer preview was cancelled during the checks." )
    directory = the_folder( site )
    assert ( run_of( directory )[ "stage" ], ( directory / "checks.json" ).exists(), free( directory ) ) == ( runs.CANCELLED, False, True )
    assert len( agy.prompts ) == 1


def _cancel_then( job, agy ):
    """An agy stand-in that asks the job to cancel when it is asked its version."""
    def run( argv, **options ):
        job.request_cancel()
        return agy( argv, **options )
    return run


def test_a_cancel_after_the_checks_draws_nothing( site, cards ):
    calls = []
    job   = make_job( site, video_fn=fake_video( calls ) )
    def check_then_cancel( *args, **kwargs ):
        result = passing_judge( site )( *args, **kwargs )
        job.request_cancel()
        return result
    job.check_fn = check_then_cancel
    assert job.do_all().startswith( "The explainer preview was cancelled after the checks." )
    assert ( calls, run_of( the_folder( site ) )[ "stage" ] ) == ( [], runs.CANCELLED )


def test_a_cancel_during_the_drawing_keeps_no_preview( site, cards ):
    job = make_job( site )
    job.video_fn = fake_video( [], before_end=lambda directory: job.request_cancel() )
    assert job.do_all().startswith( "The explainer preview was cancelled during the drawing." )
    directory = the_folder( site )
    assert ( run_of( directory )[ "stage" ], ( directory / "preview.mp4" ).exists(), free( directory ) ) == ( runs.CANCELLED, False, True )


def test_a_new_folder_claimed_by_another_run_is_left_alone( site, cards, monkeypatch ):
    monkeypatch.setattr( folders, "claim_narration", lambda directory, owner: False )
    with pytest.raises( mod.ClaimLost, match="was claimed by another run" ):
        make_job( site ).do_all()


def test_a_dry_run_walks_the_path_with_a_stand_in_judge_and_draws_nothing( site, cards ):
    calls = []
    job   = make_job( site, dry_run=True, check_fn=functools.partial( checks.check_explainer, config=site.config ), video_fn=fake_video( calls ) )
    said_ = job.do_all()
    directory = the_folder( site )
    run       = run_of( directory )
    assert said_ == "The dry run of How a snooze works walked the whole path. Nothing was drawn."
    assert ( calls, run[ "stage" ], run[ "dry_run" ] ) == ( [], runs.DRY_RUN, True )
    assert not ( directory / "checks.json" ).exists() and not ( directory / "preview.mp4" ).exists()
    assert "Dry run" in job.artifacts[ "abstract" ] and "can never be narrated" in job.artifacts[ "abstract" ]
    assert runs.narration_refusal( directory, run, site.repos ).startswith( "This run was a dry run" )


def test_a_dry_run_still_refuses_a_false_quote( site, cards ):
    data = scene_data()
    data[ "scenes" ][ 0 ][ "quote" ] = "the phone never asks"
    site.write( data )
    job = make_job( site, dry_run=True, check_fn=functools.partial( checks.check_explainer, config=site.config ) )
    assert "refused by its checks" in job.do_all()


def test_the_stand_in_judge_answers_as_agy_does():
    judge = mod._stand_in_judge( 2 )
    assert judge( [ "agy", "--version" ] ).stdout == "1.6.7\n"
    answer = json.loads( judge( [ "agy", "-p" ] ).stdout.splitlines()[ 1 ] )[ "result" ][ "response" ]
    assert [ line[ "verdict" ] for line in json.loads( answer )[ "lines" ] ] == [ "ok", "ok" ]


def test_a_finished_job_reads_through_the_real_done_listing( site, cards ):
    job = make_job( site )
    job.answer_conversational = job.do_all()
    done = MagicMock()
    done.get_jobs_for_user.return_value = [ job ]
    with patch.object( queues_mod, "_count_interactions_for_jobs", return_value={ } ):
        listing = asyncio.run( queues_mod.get_queue( queue_name="done", current_user=ADMIN, user_filter="u1", todo_queue=MagicMock(),
                                                     running_queue=MagicMock(), done_queue=done, dead_queue=MagicMock() ) )
    card = listing[ "done_jobs_metadata" ][ 0 ]
    assert card[ "abstract" ] == job.artifacts[ "abstract" ] and card[ "agent_type" ] == "process_explainer" and card[ "cost_summary" ] is None


# ---- one run through the real composer, with a recorder that paints one colour

@pytest.fixture
def quick_recorder( monkeypatch, tmp_path ):
    """Join for real in tmp_path, with a recorder that paints one colour for the whole time."""
    def record( scenes, times, output_path, on_progress, should_stop, opening=None, pieces=None, workers=1 ):
        on_progress( 1, len( times ), 1, 1 )
        if should_stop(): return None
        subprocess.run( [ "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=red:size=64x36:rate={compose.FRAME_RATE}:duration={times[ -1 ][ 'end' ]}",
                          str( output_path ) ], check=True )
        return { "frames": 1, "drawn": 1 }
    monkeypatch.setattr( video, "record_video", record )
    monkeypatch.setattr( compose, "OUTPUT_DIRS", ( str( tmp_path ), ) )
    monkeypatch.setattr( video, "required_non_negative_float", { video.TITLE_KEY: 0.0, video.CLOSING_KEY: 0.0 }.__getitem__ )


def test_a_whole_run_makes_a_real_preview_with_the_silent_voice( site, cards, quick_recorder ):
    job = make_job( site, video_fn=None )
    assert "is ready" in job.do_all()
    directory = the_folder( site )
    assert ( directory / "preview.mp4" ).stat().st_size > 0 and not ( directory / "video.webm" ).exists()
    assert ( directory / "narration.txt" ).read_text().startswith( "The phone asks the server to wait." )
    assert run_of( directory )[ "times" ][ -1 ][ "end" ] > 0


# ---- the architecture check

def test_the_job_asks_the_architecture_check_after_the_judge_and_a_refusal_stops_the_run( site, cards, monkeypatch ):
    asked = []
    def refuse( scene_path, repos, folder, config=None ):
        asked.append( ( scene_path.name, folder ) )
        failure        = checks.ChecksFailed( "the code 'x:y.z' is not in the index" )
        failure.checks = { "result": checks.REFUSED }
        raise failure
    monkeypatch.setattr( mod.architecture_check, "check_architecture", refuse )
    calls = []
    job   = make_job( site, video_fn=fake_video( calls ) )
    assert "refused by its checks" in job.do_all()
    directory = the_folder( site )
    assert asked == [ ( runs.SCENES_NAME, str( directory ) ) ] and calls == []
    assert run_of( directory )[ "stage" ] == runs.REFUSED and "is not in the index" in run_of( directory )[ "stopped_because" ]


def test_the_job_returns_the_architecture_record_when_there_is_one( site, monkeypatch ):
    monkeypatch.setattr( mod.architecture_check, "check_architecture", lambda *args, **kwargs: { "result": "pass", "architecture": {} } )
    job = make_job( site, check_fn=lambda *args, **kwargs: { "result": "pass" } )
    job._directory = site.scene.parent
    assert job._check( site.scene, site.repos ) == { "result": "pass", "architecture": {} }


def test_a_dry_run_makes_no_architecture_check( site, monkeypatch ):
    def never( *args, **kwargs ): raise AssertionError( "a dry run leaves no checks.json for the architecture check" )
    monkeypatch.setattr( mod.architecture_check, "check_architecture", never )
    job = make_job( site, dry_run=True, check_fn=lambda *args, **kwargs: { "result": "pass" } )
    job._directory = site.scene.parent
    assert job._check( site.scene, site.repos ) == { "result": "pass" }


# ---------------------------------------------------------------- drawing while the judge works

@pytest.fixture
def early( monkeypatch ):
    """Only typed words changed, so the job draws early."""
    monkeypatch.setattr( checks, "may_draw_first", lambda *_: True )


def held_judge( site, drawn, agy=None ):
    """The real check, started only once the preview is drawn."""
    check = passing_judge( site ) if agy is None else functools.partial( checks.check_explainer, config=site.config, agy_bin=str( site.agy ), runner=agy, sleep=lambda seconds: None )
    def run( *args, **kwargs ):
        assert drawn.wait( 20 ), "the preview was not drawn while the check waited"
        return check( *args, **kwargs )
    return run


def test_typed_words_are_drawn_while_the_judge_works( site, cards, early ):
    drawn, seen = threading.Event(), []
    def look( directory ):
        seen.append( run_of( directory )[ "checks_pending" ] )
        drawn.set()
    job = make_job( site, check_fn=held_judge( site, drawn ), video_fn=fake_video( [], look ) )
    assert job.do_all().startswith( "The preview of How a snooze works is ready." )
    run = run_of( the_folder( site ) )
    assert seen == [ True ] and ( run[ "stage" ], run[ "checks_pending" ] ) == ( runs.READY, False )
    told = [ message for message, _, _ in cards ]
    assert "Only typed words changed, so the preview is drawn while the checks run." in told and "The preview can be watched. The checks are still running." in told


def test_a_refusal_after_the_drawing_says_the_preview_cannot_be_narrated( site, cards, early ):
    drawn = threading.Event()
    agy   = Looker( json.dumps( rulings( "ok", "adds", "ok" ) ) )
    job   = make_job( site, check_fn=held_judge( site, drawn, agy ), video_fn=fake_video( [], lambda _: drawn.set() ) )
    assert job.do_all() == "The preview of How a snooze works was refused by its checks, so the preview already drawn cannot be narrated. The faults are on the card."
    directory = the_folder( site )
    run       = run_of( directory )
    assert ( run[ "stage" ], run[ "checks_pending" ] ) == ( runs.REFUSED, False ) and ( directory / "preview.mp4" ).exists() and free( directory )


def test_a_cancelled_drawing_waits_for_the_check_before_giving_the_folder_back( site, cards, early ):
    drawn, done = threading.Event(), []
    check = held_judge( site, drawn )
    def run( *args, **kwargs ):
        try: return check( *args, **kwargs )
        finally: done.append( True )
    job = make_job( site, check_fn=run )
    def cancel( directory ):
        job._cancel_requested = True
        drawn.set()
    job.video_fn = fake_video( [], cancel )
    assert job.do_all().startswith( "The explainer preview was cancelled during the drawing." )
    assert done == [ True ] and run_of( the_folder( site ) )[ "checks_pending" ] is False and free( the_folder( site ) )


def test_a_dry_run_never_draws_early( site, cards, early ):
    calls = []
    job   = make_job( site, dry_run=True, check_fn=functools.partial( checks.check_explainer, config=site.config ), video_fn=fake_video( calls ) )
    assert job.do_all().startswith( "The dry run of" ) and calls == []
