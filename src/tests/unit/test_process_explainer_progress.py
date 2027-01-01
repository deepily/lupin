"""
The live step of an explainer run: what run.json carries, and what the view makes of it.

The jobs and doors are driven with the same stand-ins their own test files use.
"""

import datetime
import functools
import json

import pytest

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import narrate, progress
from cosa.agents.process_explainer import run_folder as runs
from cosa.rest.routers import explainers
from tests.unit.test_process_explainer_checks import scene_data
from tests.unit.test_process_explainer_job import cards, fake_video, make_job, run_of, the_folder  # noqa: F401 -- cards is a fixture
from tests.unit.test_process_explainer_job import site as job_site  # noqa: F401 -- the preview job's own site
from tests.unit.test_process_explainer_narrate import build, narration, post  # noqa: F401 -- narration is a fixture
from tests.unit.test_process_explainer_redraw import door  # noqa: F401 -- door is a fixture
from tests.unit.test_process_explainer_run_folder import RUN_ID, client, site  # noqa: F401 -- site is a fixture
from tests.unit.test_process_explainer_scenes import repo, repos, small  # noqa: F401 -- repo and repos are fixtures

NOW = datetime.datetime( 2027, 1, 1, 12, 0, 0, tzinfo=datetime.timezone.utc )


def ago( seconds ): return ( NOW - datetime.timedelta( seconds=seconds ) ).isoformat( timespec="seconds" )


def waiting( kind ): return progress.describe_step( kind, progress.WAITING, progress.WAITING_WORDS )


def view( site ): return client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()


# ---- the record

def test_queued_work_starts_the_clock_and_waits():
    fields = progress.queue_work( progress.NARRATION )
    assert fields[ "progress" ] == { "job": "narration", "step": "waiting", "words": "Waiting in the queue.", "n": None, "of": None, "early": False }
    assert datetime.datetime.fromisoformat( fields[ "work_started_at" ] ).tzinfo is not None


def test_only_new_or_rewritten_sentences_count_as_changed():
    before, after = scene_data(), scene_data()
    assert progress.count_changed_sentences( before, after ) == 0
    after[ "scenes" ][ 0 ][ "lines" ].reverse()
    after[ "scenes" ][ 1 ][ "lines" ][ 0 ][ "speaker" ] = "Maria"
    assert progress.count_changed_sentences( before, after ) == 0
    after[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ] = "A new one."
    after[ "scenes" ][ 1 ][ "lines" ].append( { "text": after[ "scenes" ][ 1 ][ "lines" ][ 0 ][ "text" ] } )
    assert progress.count_changed_sentences( before, after ) == 2


def test_a_record_made_before_these_fields_has_nothing_to_follow():
    assert progress.read_work( { "stage": "ready" }, False ) == { "working": False, "progress": None, "elapsed_seconds": None, "work_started": False }
    assert progress.read_work( { "stage": "ready" }, True ) == { "working": True, "progress": None, "elapsed_seconds": None, "work_started": False }


def test_a_held_run_gives_its_step_and_the_time_since_the_press():
    run = { "work_started_at": ago( 125 ), "progress": waiting( progress.PREVIEW ) }
    assert progress.read_work( run, True, NOW ) == { "working": True, "progress": run[ "progress" ], "elapsed_seconds": 125, "work_started": True }
    assert progress.read_work( run, False, NOW ) == { "working": False, "progress": None, "elapsed_seconds": None, "work_started": True }


@pytest.mark.parametrize( "kind, seconds, working", [ ( "narration", 5, True ), ( "relisten", 5, True ), ( "narration", progress.QUEUE_WAIT_SECONDS, False ) ] )
def test_a_narration_waits_unheld_until_the_queue_wait_runs_out( kind, seconds, working ):
    assert progress.read_work( { "work_started_at": ago( seconds ), "progress": waiting( kind ) }, False, NOW )[ "working" ] is working


def test_the_time_now_is_used_when_none_is_given():
    assert progress.read_work( { "work_started_at": progress.stamp_now() }, True )[ "elapsed_seconds" ] < 60


# ---- the preview job

def test_the_preview_job_records_each_step_it_says_and_clears_it_at_the_end( job_site, cards, monkeypatch ):
    seen, real = [], runs.update_run
    def note( directory, **changes ):
        if changes.get( "progress" ): seen.append( ( changes[ "progress" ][ "step" ], changes[ "progress" ][ "words" ], changes[ "progress" ][ "n" ], changes[ "progress" ][ "of" ] ) )
        return real( directory, **changes )
    monkeypatch.setattr( runs, "update_run", note )
    def make( scenes, voice, output, on_voiced, on_progress, should_stop, on_joining=None ):
        on_voiced( 1, 3 )
        on_progress( 2, 2, 50, 75 )
        on_joining()
        return fake_video( [] )( scenes, voice, output, on_voiced, on_progress, should_stop )
    make_job( job_site, video_fn=make ).do_all()
    assert ( "timing", "Timing sentence 1 of 3.", 1, 3 ) in seen
    assert ( "drawing", "2 of 2 scenes drawn.", 2, 2 ) in seen
    assert ( "joining", "Joining the video.", None, None ) in seen
    assert seen[ 0 ][ 0 ] == "checking"
    run = run_of( the_folder( job_site ) )
    assert ( run[ "progress" ], run[ "work_started_at" ] is not None ) == ( None, True )


def test_a_step_is_not_written_into_a_run_another_job_holds( job_site, cards ):
    job = make_job( job_site )
    job.do_all()
    directory = the_folder( job_site )
    folders.claim_narration( directory, "px-other" )
    job._directory = directory
    job._record( progress.DRAWING, "late", 1, 2 )
    assert run_of( directory )[ "progress" ] is None


# ---- the doors and the narration

def test_the_narrate_click_records_a_wait_the_page_can_follow( narration ):
    post( narration )
    answer = narration.client.post( "/api/explainers/narrate", params={ "id": RUN_ID } )
    assert answer.status_code == 200
    body = view( narration )
    assert ( body[ "working" ], body[ "busy" ], body[ "progress" ][ "step" ], body[ "progress" ][ "job" ] ) == ( True, False, "waiting", "narration" )


def test_a_narrate_click_the_queue_does_not_take_leaves_no_wait( narration ):
    narration.flow.answer = { "status": "failed", "error": "full" }
    post( narration )
    assert narration.client.post( "/api/explainers/narrate", params={ "id": RUN_ID } ).status_code == 502
    assert view( narration )[ "working" ] is False


def test_the_narration_records_each_step_and_clears_it( narration, monkeypatch ):
    seen, real = [], runs.update_run
    def note( directory, **changes ):
        if changes.get( "progress" ): seen.append( ( changes[ "progress" ][ "job" ], changes[ "progress" ][ "step" ], changes[ "progress" ][ "n" ] ) )
        return real( directory, **changes )
    monkeypatch.setattr( runs, "update_run", note )
    joined = narration.joined
    def make( *args, on_joining=None ):
        made = joined( *args )
        on_joining()
        return made
    monkeypatch.setattr( narrate, "make_video", make )
    build().do_all()
    assert ( "narration", "speech", None ) == seen[ 0 ] and ( "narration", "speech", 1 ) in seen
    assert ( "narration", "drawing", 2 ) in seen and ( "narration", "joining", None ) in seen
    assert run_of( narration.run )[ "progress" ] is None


def test_a_job_that_ends_before_voicing_clears_its_wait_and_says_why( site ):
    runs.update_run( site.run, progress=waiting( progress.NARRATION ), stopped_because=None )
    narrate.note_job_ended( site.run, ValueError( "too long" ) )
    assert ( run_of( site.run )[ "progress" ], run_of( site.run )[ "stopped_because" ] ) == ( None, "the narration failed: too long" )
    runs.update_run( site.run, progress=waiting( progress.NARRATION ), stopped_because=None )
    narrate.note_job_ended( site.run, None )
    assert ( run_of( site.run )[ "progress" ], run_of( site.run )[ "stopped_because" ] ) == ( None, None )


def test_the_end_of_a_job_writes_nothing_over_a_held_run_a_later_step_or_no_record( site, tmp_path ):
    narrate.note_job_ended( tmp_path, None )
    later = progress.describe_step( progress.NARRATION, progress.SPEECH, "Making the speech." )
    for held in ( later, None ):
        runs.update_run( site.run, progress=held )
        narrate.note_job_ended( site.run, ValueError( "x" ) )
        assert run_of( site.run )[ "progress" ] == held
    runs.update_run( site.run, progress=waiting( progress.NARRATION ) )
    folders.claim_narration( site.run, "dn-1" )
    narrate.note_job_ended( site.run, None )
    assert run_of( site.run )[ "progress" ][ "step" ] == "waiting"


def test_the_narration_job_tells_how_it_ended( narration, monkeypatch ):
    ended = []
    job   = build()
    job.ended_fn = ended.append
    job.do_all()
    assert ended == [ None ]
    ( narration.run / folders.NARRATED_NAME ).unlink()
    def boom( *args, **kwargs ): raise OSError( "disk full" )
    monkeypatch.setattr( narrate, "make_video", boom )
    job = build()
    job.ended_fn = ended.append
    with pytest.raises( Exception, match="disk full" ):
        job.do_all()
    assert "disk full" in str( ended[ 1 ] )


def test_the_factory_gives_an_explainer_narration_the_end_note( narration ):
    assert isinstance( build().ended_fn, functools.partial ) and build().ended_fn.func is narrate.note_job_ended


def test_a_submit_counts_the_changed_sentences_and_starts_the_clock( site ):
    data = scene_data()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ] = "Something else."
    runs.save_words( site.run, data, "px-2" )
    run = run_of( site.run )
    assert ( run[ "changed_sentences" ], run[ "progress" ][ "step" ], run[ "work_started_at" ] is not None ) == ( 1, "waiting", True )
    ( site.run / runs.SCENES_NAME ).unlink()
    runs.save_words( site.run, data, "px-2" )
    assert run_of( site.run )[ "changed_sentences" ] == 0


# ---- the message to the pickup seat

class Config:
    def __init__( self, wanted ): self.wanted = wanted
    def get( self, key, default=None ): return self.wanted if key == explainers.PICKUP_KEY else default


def seats( monkeypatch, wanted="mr radio", live=( "Mr. Radio", ), send=None ):
    sent = []
    async def record( body, account, queue ): sent.append( ( body.recipient_session_id, account, body.body ) )
    monkeypatch.setattr( explainers, "ConfigurationManager", lambda **kwargs: Config( wanted ) )
    monkeypatch.setattr( explainers, "find_active_voice_persona_sessions", lambda: [ ( None, f"s{index}", { "name": name } ) for index, name in enumerate( live ) ] )
    monkeypatch.setattr( explainers, "find_session_by_id", lambda session_id, check_pid: { "user_id": "seat-account" } )
    from cosa.rest.routers import dm, notifications
    monkeypatch.setattr( dm, "_run_dm_send", send or record )
    monkeypatch.setattr( notifications, "get_notification_queue", lambda: "queue" )
    return sent


def test_the_seat_is_told_the_run_and_what_was_left( monkeypatch ):
    sent = seats( monkeypatch, live=( "Maya", "Mr. Radio" ) )
    assert explainers.tell_the_seat( RUN_ID, True, 2 ) is True
    ( session, account, text ), = sent
    assert ( session, account ) == ( "s1", "seat-account" )
    assert RUN_ID in text and "notes about its charts" in text and "2 sentences" in text
    assert explainers.tell_the_seat( RUN_ID, False, 1 ) is True and "notes about" not in sent[ 1 ][ 2 ]


def test_no_configured_or_live_seat_and_a_failed_send_never_raise( monkeypatch, capsys ):
    assert seats( monkeypatch, wanted="" ) == [] and explainers.tell_the_seat( RUN_ID, True, 0 ) is False
    seats( monkeypatch, live=() )
    assert explainers.tell_the_seat( RUN_ID, True, 0 ) is False
    async def refuse( *args ): raise RuntimeError( "refused" )
    seats( monkeypatch, send=refuse )
    assert explainers.tell_the_seat( RUN_ID, True, 0 ) is False
    out = capsys.readouterr().out
    assert "no live session of mr radio" in out and "refused" in out
