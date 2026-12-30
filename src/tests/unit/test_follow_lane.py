"""
A job that only follows outside work: its lane, its detach and its return at startup.

The queue, its threads, the persistence code and the restore are the real ones. The job table is a real
one in SQLite, and the outside work is a flag in the test. Venue: :7999 (unit).
"""
import threading
import time
from unittest.mock import MagicMock

import pytest

from cosa.agents.agentic_job_base import AgenticJobBase, JobDetached
from cosa.rest import job_persistence
from cosa.rest.job_state import JobState
from cosa.rest.queue_util import emit_job_state_transition
from tests.unit.test_agentic_pool import MockAgenticJob, _make_running_queue
from tests.unit.test_demo_jobs_survive_a_restart import job_table  # noqa: F401  (a fixture)

USER    = "user-1"
COMMAND = "agent router go to a followed run"


class FollowerJob( AgenticJobBase ):
    """Follows a run until it ends, or until it is told to detach."""

    JOB_TYPE   = "host_run_follower"
    JOB_PREFIX = "rh"

    def __init__( self, ended=None, deaf=False ):
        super().__init__( user_id=USER, user_email="a@example.com", session_id="session-1" )
        self.ended           = ended or threading.Event()
        self.deaf            = deaf
        self.following       = threading.Event()
        self.routing_command = COMMAND
        self.original_args   = { "run_id" : "pair1-a" }

    @property
    def last_question_asked( self ): return "Follow run pair1-a"

    def do_all( self ): return self._run_execute( "FollowerJob", "pair1-a", "Run failed" )

    async def _execute( self ):
        self.following.set()
        while not self.ended.wait( 0.01 ):
            if self._detach_requested and not self.deaf: raise JobDetached( "server is stopping" )
        return "the run ended"


def wait_for( check ):
    """Wait up to five seconds for a condition; fail the test when it never holds."""
    deadline = time.monotonic() + 5
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep( 0.01 )


@pytest.fixture
def rq( job_table ):  # noqa: F811  (its rows are written, so they need the test's own table)
    queue, jobs = _make_running_queue( max_workers=1 ), []

    def start( job ):
        jobs.append( job )
        queue.push( job )
        queue._submit_agentic_job( job )
        return job

    queue.start = start
    yield queue
    for job in jobs:
        if isinstance( job, FollowerJob ): job.ended.set()
    queue._ghost_job_sweeper_stop_event.set()
    for pool in ( queue._agentic_pool, queue._monopolize_pool, queue._follow_pool ): pool.shutdown( wait=True )


def follow( rq, **given ):
    """Start a follower and wait until it is following."""
    job = rq.start( FollowerJob( **given ) )
    assert job.following.wait( 5 )
    return job


def test_a_follower_leaves_the_only_shared_worker_free( rq ):
    job   = follow( rq )
    other = rq.start( MockAgenticJob() )
    wait_for( lambda: other.id_hash in rq.jobs_done_queue.queue_dict )
    assert job.id_hash in rq.queue_dict


def test_the_pool_status_counts_the_shared_pool_and_names_the_follower( rq ):
    assert rq.get_pool_status()[ "follow_id" ] is None
    job    = follow( rq )
    status = rq.get_pool_status()
    assert ( status[ "follow_id" ], status[ "inflight_agentic_jobs" ], status[ "pending_in_pool" ] ) == ( job.id_hash, 0, 0 )
    assert rq.size() == 1    # what /api/busy reports as run_queue_size


def test_a_monopolize_job_does_not_wait_for_a_follower_but_does_wait_for_other_work( rq ):
    release = threading.Event()
    follow( rq )
    sweep = MockAgenticJob()
    assert rq.await_monopolize_pool_drain( sweep, timeout_seconds=0 ) == []
    other = rq.start( MockAgenticJob( do_all_fn=lambda j: release.wait( 5 ) ) )
    assert [ one[ "id_hash" ] for one in rq.await_monopolize_pool_drain( sweep, timeout_seconds=0 ) ] == [ other.id_hash ]
    release.set()


def test_a_follower_that_asks_to_monopolize_does_not_hold_the_intake( rq ):
    job = FollowerJob()
    job.monopolize = True
    rq.start( job )
    assert job.following.wait( 5 ) and rq._monopolize_active is None and rq.get_pool_status()[ "follow_id" ] == job.id_hash


def test_a_second_follower_fails_at_once_and_names_the_first( rq ):
    first  = follow( rq )
    second = rq.start( FollowerJob() )
    assert second.id_hash in rq.jobs_dead_queue.queue_dict and first.id_hash in second.error
    assert not second.following.is_set() and first.id_hash in rq.queue_dict


def test_the_lane_is_free_again_after_a_follower_ends( rq ):
    first = follow( rq )
    first.ended.set()
    wait_for( lambda: first.id_hash in rq.jobs_done_queue.queue_dict )
    assert rq.get_pool_status()[ "follow_id" ] is None
    follow( rq )


def test_shutdown_detaches_a_follower_and_files_it_nowhere( rq, capsys ):
    job = FollowerJob()
    save( job, JobState.RUNNING )
    rq.start( job )
    assert job.following.wait( 5 )
    started = time.monotonic()
    rq.shutdown_pool( wait=True, timeout=5 )
    assert time.monotonic() - started < 4 and not job.ended.is_set()
    assert job.id_hash in rq.queue_dict and job.state == JobState.RUNNING and job.error is None
    assert rq.jobs_dead_queue.is_empty() and rq.jobs_done_queue.is_empty()
    assert f"{job.id_hash} detached" in capsys.readouterr().out
    assert [ ( one.id_hash, one.reattached ) for one in boot() ] == [ ( job.id_hash, True ) ]


def test_shutdown_files_a_follower_that_does_not_detach_nowhere_either( rq, capsys ):
    job = follow( rq, deaf=True )
    rq.shutdown_pool( wait=True, timeout=0.1 )
    assert job.id_hash in rq.queue_dict and rq.jobs_dead_queue.is_empty()
    assert "did not detach in time" in capsys.readouterr().out


def test_shutdown_still_files_other_work_that_does_not_end_as_dead( rq ):
    release = threading.Event()
    follow( rq )
    other = rq.start( MockAgenticJob( do_all_fn=lambda j: release.wait( 5 ) ) )
    rq.shutdown_pool( wait=True, timeout=0.1 )
    release.set()
    assert other.id_hash in rq.jobs_dead_queue.queue_dict


def test_a_follower_that_detaches_with_no_shutdown_is_a_failure( rq ):
    job = follow( rq )
    job.detach()
    wait_for( lambda: job.id_hash in rq.jobs_dead_queue.queue_dict )


# ---- the row, across a restart ----

def save( job, state, scheduled_at=None ):
    """Write a job's row as the queues do, up to waiting or running."""
    metadata = { "agent_type" : job.job_type, "routing_command" : job.routing_command, "original_args" : job.original_args,
                 "user_email" : job.user_email, "session_id" : job.session_id, "scheduled_at" : scheduled_at }
    emit_job_state_transition( None, job.id_hash, JobState.PENDING, JobState.QUEUED, USER, metadata )
    if state == JobState.RUNNING: emit_job_state_transition( None, job.id_hash, JobState.QUEUED, JobState.RUNNING, USER, metadata )


def boot():
    """What the server does with saved jobs at startup; returns the jobs handed to the queue."""
    back, flow = [], MagicMock()
    flow.submit.side_effect = lambda job, **given: back.append( job )

    def build( command, args_dict, **given ):
        assert ( command, args_dict ) == ( COMMAND, { "run_id" : "pair1-a" } )
        return FollowerJob()

    job_persistence.mark_interrupted_jobs()
    job_persistence.restore_pending_jobs( job_persistence.get_restorable_jobs(), build, flow )
    return back


@pytest.mark.parametrize( "scheduled_at", [ None, "2020-01-01T00:00:00+00:00" ] )
def test_a_running_follower_comes_back_under_its_own_id_and_knows_it( job_table, scheduled_at ):  # noqa: F811
    job = FollowerJob()
    save( job, JobState.RUNNING, scheduled_at )
    for _ in range( 2 ):    # a second restart before the job got its turn loses nothing
        back = boot()
        assert [ ( one.id_hash, one.reattached, one.scheduled_at ) for one in back ] == [ ( job.id_hash, True, None ) ]


@pytest.mark.parametrize( "scheduled_at", [ None, "2020-01-01T00:00:00+00:00" ] )
def test_the_job_of_a_live_run_gets_the_lane_before_a_follower_that_was_waiting( rq, monkeypatch, scheduled_at ):
    monkeypatch.setattr( job_persistence, "_is_within_downtime", lambda *given: True )    # so the past time is a catch-up and comes back
    waiting, running = FollowerJob(), FollowerJob()
    save( waiting, JobState.QUEUED, scheduled_at )    # saved first, so it is read first
    save( running, JobState.RUNNING )
    assert [ row[ "id_hash" ] for row in job_persistence.get_restorable_jobs() ] == [ waiting.id_hash ]

    for job in boot(): rq.jobs_todo_queue.push( job )
    assert rq.jobs_todo_queue.size() == 2
    first, second = ( rq.start( rq.jobs_todo_queue.pop_next_eligible() ) for _ in range( 2 ) )

    assert ( first.id_hash, first.reattached ) == ( running.id_hash, True ) and rq.get_pool_status()[ "follow_id" ] == running.id_hash
    assert second.id_hash == waiting.id_hash and list( rq.jobs_dead_queue.queue_dict ) == [ waiting.id_hash ]


def test_an_old_pause_does_not_hold_back_the_job_of_a_live_run( job_table ):  # noqa: F811
    job = FollowerJob()
    save( job, JobState.RUNNING )
    with job_persistence.get_db() as session:
        row = session.get( job_persistence.JobHistory, job.id_hash )
        row.metadata_json = { **row.metadata_json, "paused" : True }
    assert [ one.state for one in boot() ] == [ JobState.PENDING ]


def test_a_follower_that_never_ran_comes_back_as_a_first_attempt( job_table ):  # noqa: F811
    job = FollowerJob()
    save( job, JobState.QUEUED )
    assert [ ( one.id_hash, one.reattached ) for one in boot() ] == [ ( job.id_hash, False ) ]


def test_a_running_job_of_any_other_type_is_still_interrupted( job_table ):  # noqa: F811
    job = MockAgenticJob()
    job.original_args = {}
    emit = { "agent_type" : "deep_research", "routing_command" : "x" }
    emit_job_state_transition( None, job.id_hash, JobState.PENDING, JobState.QUEUED, USER, emit )
    emit_job_state_transition( None, job.id_hash, JobState.QUEUED, JobState.RUNNING, USER, emit )
    assert boot() == []
    assert job_persistence.get_job_by_id_hash( job.id_hash )[ "status" ] == JobState.INTERRUPTED.value


def test_a_failed_lookup_leaves_the_row_running_for_the_next_startup( job_table, monkeypatch, capsys ):  # noqa: F811
    job = FollowerJob()
    save( job, JobState.RUNNING )
    with monkeypatch.context() as patched:
        patched.setattr( job_persistence, "select", MagicMock( side_effect=RuntimeError( "db down" ) ) )
        assert job_persistence.reattach_running_jobs() == 0
    assert "db down" in capsys.readouterr().out
    assert [ one.id_hash for one in boot() ] == [ job.id_hash ]


def test_every_type_that_can_be_followed_is_saved_too():
    assert job_persistence.REATTACHABLE_JOB_TYPES and job_persistence.REATTACHABLE_JOB_TYPES <= job_persistence.AGENTIC_JOB_TYPES
    assert not any( job_persistence.is_reattachable_job_type( one ) for one in ( None, "", "test_suite" ) )
