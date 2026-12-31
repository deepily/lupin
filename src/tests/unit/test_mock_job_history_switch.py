"""
Mock jobs are saved to job history only where the key that keeps them is true.

The history cases run a real MockAgenticJob through the real submit door, todo queue, running queue
and history endpoints, over a real job_history table.
"""
from concurrent.futures import Future
from datetime import timezone
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.types import DateTime, TypeDecorator

from cosa.agents.test_harness.mock_job import MockAgenticJob
from cosa.rest import job_persistence
from cosa.rest.agentic_job_factory import create_agentic_job
from cosa.rest.job_state import JobState
from cosa.rest.postgres_models import JobHistory
from cosa.rest.queue_util import emit_job_state_transition
from cosa.rest.routers import queues, v2_ask
from cosa.rest.todo_fifo_queue import TodoFifoQueue
from cosa.rest.v2.executor import QueuedExecutor
from cosa.rest.v2.flow import AskFlow
from tests.unit.test_agentic_pool import _make_running_queue
from tests.unit.test_cleared_waiting_jobs_stay_gone import _lane
from tests.unit.test_demo_jobs_survive_a_restart import job_table   # noqa: F401  a real job_history table
from tests.unit.test_v2_submit_mock_job_through_path import _Cache, _Expeditor, _Pending, _Receptionist, _Router, _Tracker

USER = { "uid": "user-1", "email": "u@x.test", "roles": [ "user" ] }


class _UtcOnRead( TypeDecorator ):
    """SQLite drops the time zone PostgreSQL keeps, so give it back on the way out."""
    impl, cache_ok = DateTime, True

    def process_result_value( self, value, dialect ): return value if value is None else value.replace( tzinfo=timezone.utc )


class _OwnerTracker( _Tracker ):
    """Every queued job in these tests belongs to the one user."""
    def __init__( self, queue ): self.queue = queue
    def get_jobs_for_user( self, user_id ): return list( self.queue.queue_dict )


def _always( queue ):
    """A dependency that hands out this queue; it takes no parameter, so FastAPI copies nothing."""
    return lambda: queue


@pytest.fixture
def switch():
    """Set the key that keeps mock jobs; off until a test turns it on."""
    with patch.object( job_persistence, "_is_mock_job_kept", return_value=False ) as kept:
        yield kept


@pytest.fixture
def lanes( tmp_path, monkeypatch ):
    """A real todo queue and running queue, and a client on the submit and history endpoints."""
    todo = _lane( TodoFifoQueue )
    todo.user_job_tracker = _OwnerTracker( todo )
    monkeypatch.setattr( JobHistory.__table__.c.started_at, "type", _UtcOnRead() )
    running = _make_running_queue()
    flow = AskFlow( _Cache(), _Router(), _Expeditor(), QueuedExecutor( todo ), _Pending(), crud_enabled=False, similarity_floor=100.0,
                    writeback_enabled=False, notifier=lambda request: None, agentic_factory=create_agentic_job,
                    receptionist_factory=_Receptionist, trace_dir=str( tmp_path ) )
    app = FastAPI()
    app.include_router( v2_ask.router )
    app.include_router( queues.router )
    for dep in ( v2_ask.get_current_user, queues.get_current_user ):
        app.dependency_overrides[ dep ] = lambda: USER
    app.dependency_overrides[ v2_ask.get_ask_flow ] = lambda: flow
    for dep, queue in ( ( queues.get_todo_queue, todo ), ( queues.get_running_queue, running ),
                        ( queues.get_done_queue, running.jobs_done_queue ), ( queues.get_dead_queue, running.jobs_dead_queue ) ):
        app.dependency_overrides[ dep ] = _always( queue )
    with patch.object( MockAgenticJob, "_send_notification" ):
        yield todo, running, TestClient( app )


def _submit( client, fails=False ):
    """Put one short mock job on the queue through the submit door; return its id."""
    args = { "description": "history job", "fixed_iterations": 1, "fixed_sleep": 0.1, "failure_probability": 1.0 if fails else 0.0 }
    body = client.post( "/api/v2/submit", json={ "command": "agent router go to mock job", "args": args, "speak": False } ).json()
    assert body[ "status" ] == "waiting", body
    return body[ "job_id" ]


def _run_next( todo, running ):
    """Take the next job as the consumer does, run it, and let the running queue file it."""
    job = todo.pop_next_eligible()
    emit_job_state_transition( None, job.id_hash, JobState.QUEUED, JobState.RUNNING, job.user_id, { "agent_type": job.job_type } )
    running.push( job )
    future = Future()
    future.set_result( job.do_all() )
    running._on_agentic_complete( job, future )


def _history( client ):
    """Return the history endpoint's rows as ( job id, state, description )."""
    return [ ( row[ "job_id" ], row[ "status" ], row[ "question_text" ] ) for row in client.get( "/api/job-history" ).json()[ "jobs" ] ]


@pytest.mark.parametrize( "value", [ True, False ] )
def test_the_key_is_read_from_the_configuration( value ):
    with patch.object( job_persistence, "ConfigurationManager" ) as config:
        config.return_value.get.return_value = value
        assert job_persistence.is_agentic_job_type( "mock" ) is value
    config.return_value.get.assert_called_once_with( "cj flow persistence keep mock jobs", default=False, return_type="boolean" )


def test_an_unreadable_configuration_keeps_no_mock_job():
    with patch.object( job_persistence, "ConfigurationManager", side_effect=ValueError( "no config" ) ):
        assert job_persistence.is_agentic_job_type( "mock" ) is False


def test_the_shipped_settings_leave_the_key_off():
    assert job_persistence.is_agentic_job_type( "mock" ) is False


def test_with_the_key_off_a_mock_job_leaves_no_history( switch, lanes, job_table ):   # noqa: F811
    todo, running, client = lanes
    _submit( client )
    _run_next( todo, running )
    assert _history( client ) == [ ]


@pytest.mark.parametrize( "fails, state", [ ( False, "completed" ), ( True, "failed" ) ] )
def test_with_the_key_on_a_finished_mock_job_is_in_history_with_its_state( fails, state, switch, lanes, job_table ):   # noqa: F811
    switch.return_value = True
    todo, running, client = lanes
    job_id = _submit( client, fails=fails )
    _run_next( todo, running )
    assert client.delete( f"/api/queue/{'dead' if fails else 'done'}/{job_id}" ).status_code == 200
    assert _history( client ) == [ ( job_id, state, "[Mock] history job" ) ]


def test_with_the_key_on_a_job_deleted_from_history_stays_deleted( switch, lanes, job_table ):   # noqa: F811
    switch.return_value = True
    todo, running, client = lanes
    kept    = _submit( client )
    removed = _submit( client )
    _run_next( todo, running )
    _run_next( todo, running )
    for job_id in ( kept, removed ): assert client.delete( f"/api/queue/done/{job_id}" ).status_code == 200
    assert client.delete( f"/api/job-history/{removed}" ).status_code == 200
    assert [ row[ 0 ] for row in _history( client ) ] == [ kept ]


def test_a_waiting_mock_job_is_restored_only_while_the_key_is_on( switch, lanes, job_table ):   # noqa: F811
    switch.return_value = True
    job_id = _submit( lanes[ 2 ] )
    job_persistence.mark_interrupted_jobs()
    rows = job_persistence.get_restorable_jobs()
    assert [ ( row[ "id_hash" ], row[ "metadata_json" ][ "original_args" ][ "description" ] ) for row in rows ] == [ ( job_id, "history job" ) ]
    switch.return_value = False
    assert job_persistence.get_restorable_jobs() == [ ]


@pytest.mark.parametrize( "end", [ "completed", "failed", "removed", "running" ] )
def test_a_mock_job_that_is_no_longer_waiting_is_not_restored( end, switch, lanes, job_table ):   # noqa: F811
    switch.return_value = True
    todo, running, client = lanes
    job_id = _submit( client, fails=end == "failed" )
    if end == "removed":
        assert client.delete( "/api/queue/todo/all" ).json()[ "items_deleted" ] == 1
    elif end == "running":
        emit_job_state_transition( None, job_id, JobState.QUEUED, JobState.RUNNING, USER[ "uid" ], { "agent_type": "mock" } )
    else:
        _run_next( todo, running )
    job_persistence.mark_interrupted_jobs()
    assert job_persistence.get_restorable_jobs() == [ ]
