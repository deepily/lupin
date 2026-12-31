"""
The follower job: what it asks of the host, how it follows a run, and how it ends.

The host is a script of views, one per read, and time is a clock the fake sleep advances. So a
test says what the host showed, and reads what the job asked and how it ended.
"""

import asyncio
import zoneinfo

import pytest

from cosa.agents.agentic_job_base import JobDetached
from cosa.agents.host_run_follower import cosa_interface
from cosa.agents.host_run_follower import job as module
from cosa.rest.job_state import JobState
from cosa.utils.host_run_files import HostRunFileError

NEW_YORK = zoneinfo.ZoneInfo( "America/New_York" )
ORDER  = { "arm": "nothing", "model_id": "m", "frozen_sha": "abcdef0123" + "0" * 30, "start_reds": "r", "pilot": True, "cap_working_days": None }
TOKENS = { "total": { "input_tokens": 1200, "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4000000, "output_tokens": None, "stale": True } }
STATUS = { "arm_label": "B", "phase": "working", "phase_since": "18:00", "slice": 2, "live_seats": 3, "tests": None, "tokens": None, "written_at": "18:05" }
DONE   = { **STATUS, "phase": "finished" }
END    = { "service_result": "success", "exit_status": "0", "cleanup": "not_needed", "problems": [ ] }


def view( status=None, end=None, alive=True, refusal=None, watcher=True, nothing_left=False ):
    return { "status": status, "end": end, "alive": alive, "refusal": refusal, "nothing_left": nothing_left, "watcher": watcher }


NOTHING = view( alive=False )


class Host:
    """Shows one view per read, repeating the last; records every request."""
    def __init__( self, *views ):
        self.views, self.started, self.stopped, self.reads, self.stop_fails, self.on_read = list( views ), [ ], [ ], 0, 0, None

    def read( self, run_id ):
        self.reads += 1
        if self.on_read: self.on_read( self.reads )
        shown = self.views.pop( 0 ) if len( self.views ) > 1 else self.views[ 0 ]
        if isinstance( shown, Exception ): raise shown
        return shown

    def request_start( self, run_id, order ): self.started.append( ( run_id, order ) )

    def request_stop( self, run_id ):
        if self.stop_fails:
            self.stop_fails -= 1
            raise OSError( "read-only folder" )
        self.stopped.append( run_id )


class Clock:
    def __init__( self ): self.now = 0
    def __call__( self ): return self.now
    async def sleep( self, seconds ): self.now += seconds


@pytest.fixture( autouse=True )
def settings( monkeypatch ):
    values = { module.POLL_KEY: 10, module.CLEANUP_WAIT_KEY: 1200 }
    monkeypatch.setattr( module, "required_positive_int", values.__getitem__ )
    monkeypatch.setattr( module, "get_app_zone", lambda config_mgr: zoneinfo.ZoneInfo( "America/New_York" ) )


@pytest.fixture
def cards( monkeypatch ):
    sent = [ ]
    async def notify( message, **kwargs ):
        sent.append( ( message, kwargs ) )
    monkeypatch.setattr( cosa_interface, "notify_progress", notify )
    return sent


def make( host, reattached=False ):
    clock = Clock()
    job   = module.HostRunFollowerJob( ORDER, "u1", "rick@example.com", "s1", host=host, sleep=clock.sleep, clock=clock )
    job.reattached = reattached
    job.id_hash    = "hr-1a2b3c4d::u1"
    job.clock      = clock
    return job


# ---- starting ----

def test_a_new_job_asks_once_for_a_run_named_after_itself_and_reports_its_end( cards ):
    host = Host( NOTHING, NOTHING, view( STATUS ), view( DONE ), view( DONE, END, alive=False ) )
    job  = make( host )
    assert job.do_all() == "Harness run finished."
    assert host.started == [ ( "hr-1a2b3c4d", ORDER ) ] and host.stopped == [ ]
    assert job.state == JobState.COMPLETED
    assert job.artifacts[ "abstract" ] == "run hr-1a2b3c4d, arm B, last phase finished\nexit: success 0; cleanup: not_needed"


def test_with_no_watcher_a_new_job_fails_and_asks_for_nothing( cards ):
    host = Host( view( alive=None, watcher=False ) )
    job  = make( host )
    with pytest.raises( ValueError, match="no watcher is answering" ):
        job.do_all()
    assert host.started == [ ] and job.state == JobState.FAILED


def test_a_job_cancelled_before_it_asked_ends_cancelled_and_asks_for_nothing( cards ):
    host = Host( NOTHING )
    job  = make( host )
    job.request_cancel()
    assert job.do_all() == "Cancelled before the run was asked for. Nothing was started."
    assert ( host.started, host.stopped, job.state ) == ( [ ], [ ], JobState.CANCELLED )


def test_a_refused_start_fails_with_the_watchers_reason( cards ):
    host = Host( NOTHING, view( alive=False, refusal="a run holds the VM" ) )
    with pytest.raises( ValueError, match="not started: a run holds the VM" ):
        make( host ).do_all()


def test_a_start_refused_because_of_the_cancel_ends_the_job_cancelled( cards ):
    host = Host( NOTHING, view( alive=False, refusal="this run was cancelled" ) )
    job  = make( host )
    host.on_read = lambda count: job.request_cancel() if count == 2 else None
    assert job.do_all() == "Cancelled. No run had started."
    assert job.state == JobState.CANCELLED and host.stopped == [ "hr-1a2b3c4d" ]


def test_a_cancelled_run_with_nothing_left_on_the_host_ends_cancelled( cards ):
    host = Host( view( STATUS ), view( STATUS, alive=False, nothing_left=True ) )
    job  = make( host, reattached=True )
    job.request_cancel()
    assert job.do_all() == "Cancelled. The host has nothing left of the run."
    assert job.state == JobState.CANCELLED


def test_nothing_left_of_a_run_nobody_cancelled_fails_without_waiting( cards ):
    host = Host( view( STATUS ), view( STATUS, alive=False, nothing_left=True ) )
    job  = make( host, reattached=True )
    with pytest.raises( ValueError, match="nothing is left of the run hr-1a2b3c4d" ):
        job.do_all()
    assert job.clock.now < module.GONE_SECONDS


# ---- after a restart ----

def test_a_restored_job_follows_its_run_and_never_asks_for_a_start( cards ):
    host = Host( view( STATUS ), view( STATUS ), view( DONE, END, alive=False ) )
    assert make( host, reattached=True ).do_all() == "Harness run finished."
    assert host.started == [ ]


def test_a_restored_job_whose_run_never_appears_fails_after_the_request_has_expired( cards ):
    host = Host( NOTHING )
    job  = make( host, reattached=True )
    with pytest.raises( ValueError, match="does not ask for it a second time" ):
        job.do_all()
    assert host.started == [ ] and job.clock.now >= module.START_WAIT_SECONDS


def test_a_silent_watcher_is_not_taken_for_a_missing_run( cards ):
    silent = view( alive=None, watcher=False )
    host   = Host( *( [ silent ] * 80 ), view( DONE, END, alive=False ) )
    job    = make( host, reattached=True )
    assert job.do_all() == "Harness run finished." and job.clock.now > module.START_WAIT_SECONDS
    assert cards[ 0 ][ 0 ] == "watcher not answering; waiting for the run to start"


# ---- a unit that is gone ----

def test_a_run_gone_with_no_end_record_is_sent_one_stop_after_a_minute_and_then_cleans_up( cards ):
    gone = view( STATUS, alive=False )
    host = Host( *( [ gone ] * 9 ), view( DONE, { **END, "cleanup": "done" }, alive=False ) )
    assert make( host, reattached=True ).do_all() == "Harness run finished."
    assert host.stopped == [ "hr-1a2b3c4d" ]


def test_a_run_missing_from_one_heartbeat_is_sent_no_stop( cards ):
    host = Host( view( STATUS, alive=False ), view( STATUS ), view( DONE, END, alive=False ) )
    make( host, reattached=True ).do_all()
    assert host.stopped == [ ]


def test_a_gone_run_with_no_cleanup_record_fails_and_names_what_to_check( cards ):
    host = Host( view( STATUS, alive=False ) )
    with pytest.raises( ValueError, match="hold file of hr-1a2b3c4d" ):
        make( host, reattached=True ).do_all()
    assert host.stopped == [ "hr-1a2b3c4d" ]


# ---- cancel ----

def test_cancel_writes_the_stop_at_once_and_the_job_ends_only_with_the_run( cards ):
    host = Host( NOTHING, view( STATUS ), view( STATUS ), view( { **STATUS, "phase": "failed" }, END, alive=False ) )
    job  = make( host )
    def cancel_on_second_read( reads ):
        if reads != 2: return
        job.request_cancel()
        assert host.stopped == [ "hr-1a2b3c4d" ], "the stop is written by the cancel call itself"
    host.on_read = cancel_on_second_read
    assert job.do_all() == "Harness run cancelled and cleaned up."
    assert host.stopped == [ "hr-1a2b3c4d" ] and job.state == JobState.CANCELLED
    assert any( message.startswith( "stopping; " ) for message, _ in cards )


def test_a_cancelled_restored_job_writes_the_stop_even_before_it_runs():
    host = Host( NOTHING )
    make( host, reattached=True ).request_cancel()
    assert host.stopped == [ "hr-1a2b3c4d" ]


def test_a_stop_that_cannot_be_written_is_tried_again( cards, capsys ):
    host = Host( view( STATUS ), view( STATUS ), view( STATUS, END, alive=False ) )
    host.stop_fails = 1
    job = make( host, reattached=True )
    job.request_cancel()
    assert host.stopped == [ ] and "stop request not written" in capsys.readouterr().out
    assert job.do_all() == "Harness run cancelled and cleaned up."
    assert host.stopped == [ "hr-1a2b3c4d" ]


def test_a_cancel_of_a_start_no_watcher_took_up_ends_cancelled( cards ):
    host = Host( NOTHING )
    job  = make( host )
    def cancel_after_asking( reads ):
        if reads == 2: job.request_cancel()
    host.on_read = cancel_after_asking
    assert job.do_all() == "Cancelled. No run had started."
    assert job.state == JobState.CANCELLED and len( host.started ) == 1


def test_a_cancel_whose_cleanup_left_something_fails_loudly( cards ):
    host = Host( view( STATUS, { **END, "cleanup": "failed", "problems": [ "the seats were not stopped" ] }, alive=False ) )
    job  = make( host, reattached=True )
    job.request_cancel()
    with pytest.raises( ValueError, match="cleanup was failed: the seats were not stopped" ):
        job.do_all()
    assert job.state == JobState.FAILED


# ---- shutdown ----

def test_a_shutdown_detaches_and_sends_no_stop( cards ):
    host = Host( view( STATUS ) )
    job  = make( host, reattached=True )
    def detach_on_second_read( reads ):
        if reads == 2: job.detach()
    host.on_read = detach_on_second_read
    with pytest.raises( JobDetached ):
        job.do_all()
    assert host.stopped == [ ] and job.state == JobState.RUNNING and job.clock.now < 20


# ---- ends and errors ----

def test_a_run_that_did_not_finish_fails_with_its_error( cards ):
    host = Host( view( { **STATUS, "phase": "failed", "error": "seat_died" }, END, alive=False ) )
    with pytest.raises( ValueError, match="did not finish: seat_died" ):
        make( host, reattached=True ).do_all()


def test_an_end_record_with_no_status_fails_with_the_units_result( cards ):
    host = Host( view( end={ **END, "service_result": "exit-code" }, alive=False ) )
    with pytest.raises( ValueError, match="did not finish: exit-code" ):
        make( host, reattached=True ).do_all()


def test_one_unreadable_file_does_not_end_the_job( cards, capsys ):
    host = Host( view( STATUS ), HostRunFileError( "hr.json cannot be read" ), view( DONE, END, alive=False ) )
    assert make( host, reattached=True ).do_all() == "Harness run finished."
    assert "cannot be read" in capsys.readouterr().out


# ---- the card ----

def test_the_four_token_figures_are_named_apart_and_marked_stale():
    words = module.token_words( { "tokens": TOKENS } )
    assert words == "seat tokens (stale): input 1,200, cache writes 3, cache reads 4,000,000, output unknown"
    fresh = { "total": { **TOKENS[ "total" ], "stale": False, "output_tokens": 0 } }
    assert module.token_words( { "tokens": fresh } ).startswith( "seat tokens: input" )
    assert module.token_words( None ) == module.token_words( { "tokens": None } ) == module.token_words( { "tokens": { "total": None } } ) == ""


def test_the_progress_line_names_the_phase_figures_and_their_age():
    line = module.progress_words( { **STATUS, "tests": "3 failed", "tokens": TOKENS }, False, True, NEW_YORK )
    assert line.startswith( "arm B, working since 18:00; slice 2, 3 live seats; tests 3 failed; seat tokens (stale)" )
    assert line.endswith( "as of 18:05" )


def test_the_card_line_is_updated_in_place_and_only_when_it_changes( cards ):
    done = { **DONE, "tokens": TOKENS }
    host = Host( view( STATUS ), view( STATUS ), view( STATUS ), view( done, END, alive=False ) )
    job  = make( host, reattached=True )
    job.do_all()
    lines = [ ( message, kwargs ) for message, kwargs in cards ]
    assert len( lines ) == 2
    assert { kwargs[ "progress_group_id" ] for _, kwargs in lines } == { "pg-1a2b3c4d" }
    assert { ( kwargs[ "job_id" ], kwargs[ "priority" ] ) for _, kwargs in lines } == { ( "hr-1a2b3c4d::u1", "low" ) }
    assert "seat tokens" in job.artifacts[ "abstract" ]


RAW    = "2026-12-31T16:20:36.026157+00:00"
SHOWN  = "2026.12.31 at 11:20:36"
TIMED  = { **STATUS, "arm_label": "arm-label-with-9c41e7", "phase_since": RAW, "written_at": "2026-07-01T16:20:36Z" }


def test_the_progress_line_shows_its_times_in_the_app_zone_and_names_the_arm_once():
    line = module.progress_words( TIMED, False, True, NEW_YORK )
    assert line.startswith( f"arm-label-with-9c41e7, working since {SHOWN}; " )
    assert line.endswith( "as of 2026.07.01 at 12:20:36" )


@pytest.mark.parametrize( "raw", [ "not a time", "2026-13-45T99:00:00+00:00", "2026-12-31T16:20:36", None, 1234 ] )
def test_a_time_that_cannot_be_read_is_shown_as_written( raw ):
    line = module.progress_words( { **STATUS, "phase_since": raw, "written_at": raw }, False, True, NEW_YORK )
    assert f"working since {raw}; " in line and line.endswith( f"as of {raw}" )


def test_a_time_too_early_to_convert_is_left_as_written():
    assert module.local_words( "0001-01-01T00:00:00+00:00", NEW_YORK ) == "0001-01-01T00:00:00+00:00"


def test_the_card_and_the_end_summary_of_a_job_show_app_zone_times( cards ):
    done = { **TIMED, "phase": "finished" }
    host = Host( view( TIMED ), view( TIMED ), view( done, END, alive=False ) )
    job  = make( host, reattached=True )
    job.do_all()
    assert f"working since {SHOWN}" in cards[ 0 ][ 0 ]
    assert job.artifacts[ "abstract" ].startswith( "run hr-1a2b3c4d, arm-label-with-9c41e7, last phase finished\n" )
    assert done[ "phase_since" ] == RAW


@pytest.mark.parametrize( "shown_view, words", [
    ( view( alive=False, refusal=f"held since {RAW}" ), "not started: held since" ),
    ( view( { **STATUS, "phase": "failed", "error": f"died at {RAW}" }, END, alive=False ), "did not finish: died at" ),
    ( view( STATUS, { **END, "cleanup": "failed", "problems": [ f"hold since {RAW}" ] }, alive=False ), "its cleanup was failed: hold since" ),
] )
def test_an_error_note_shows_its_time_in_the_app_zone( cards, shown_view, words ):
    job = make( Host( shown_view ), reattached=True )
    with pytest.raises( ValueError, match=f"{words} {SHOWN}" ):
        job.do_all()
    assert SHOWN in job.error and RAW not in job.error


def test_the_zone_is_the_configured_app_timezone_read_once( monkeypatch ):
    asked = [ ]
    monkeypatch.setattr( module, "get_app_zone", lambda config_mgr: asked.append( config_mgr ) or zoneinfo.ZoneInfo( "Asia/Tokyo" ) )
    job = make( Host( NOTHING ) )
    assert ( str( job.zone ), str( job.zone ), len( asked ) ) == ( "Asia/Tokyo", "Asia/Tokyo", 1 )


def test_the_queue_listing_names_the_run_and_its_commit():
    job = make( Host( NOTHING ) )
    assert job.last_question_asked == "[Harness run] hr-1a2b3c4d at abcdef01"
    assert job.cost_summary is None and job.JOB_TYPE == "host_run_follower"


def test_the_default_port_is_the_file_port_and_the_clock_and_sleep_are_real( monkeypatch ):
    from cosa.agents.host_run_follower import host_port
    monkeypatch.setattr( host_port, "required_text", lambda key: "/nowhere" )
    job = module.HostRunFollowerJob( ORDER, "u1", "rick@example.com", "s1" )
    assert isinstance( job.host, host_port.HostRunFiles ) and job.host is job.host
    assert job._sleep is asyncio.sleep
