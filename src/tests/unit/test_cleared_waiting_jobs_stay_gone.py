"""
A waiting job that is cleared or deleted does not come back after a restart.

/api/reset-queues emptied the todo queue and left every saved row pending, so the next start queued the
job again. A cleared narration then bought speech. Each case here goes through a real router endpoint,
the real todo queue and a real job table, then runs startup recovery.
"""
import threading
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import cosa.rest.auth as auth
from cosa.rest import job_persistence
from cosa.rest.fifo_queue import FifoQueue
from cosa.rest.job_state import JobState
from cosa.rest.routers import queues
from cosa.rest.todo_fifo_queue import TodoFifoQueue
from tests.unit.test_demo_jobs_survive_a_restart import job_table   # noqa: F401  a real job_history table

OWNER = { "uid": "user-1",  "email": "u@x.test", "roles": [ "user" ] }
ADMIN = { "uid": "admin-1", "email": "a@x.test", "roles": [ "admin", "user" ] }

DOORS = {
    "reset all queues"   : ( ADMIN, "post",   "/api/reset-queues" ),
    "admin clears todo"  : ( ADMIN, "delete", "/api/queue/todo/all" ),
    "user clears todo"   : ( OWNER, "delete", "/api/queue/todo/all" ),
    "delete one job"     : ( OWNER, "delete", "/api/queue/todo/{job_id}" ),
    "cancel one job"     : ( OWNER, "post",   "/api/jobs/{job_id}/cancel" ),
}


class _Tracker:
    """Every job in these tests belongs to the one owner."""
    def __init__( self, queue ): self.queue = queue
    def get_jobs_for_user( self, user_id ): return list( self.queue.queue_dict )


class _EmptyQueue( FifoQueue ):
    """A real, empty queue for the lanes a door also touches."""


def _lane( cls ):
    queue = cls.__new__( cls )
    FifoQueue.__init__( queue )
    queue.condition, queue.websocket_mgr, queue.debug = threading.Condition(), None, False
    queue.user_job_tracker = _Tracker( queue )
    return queue


def _waiting_job( job_type ):
    """What the todo queue saves for one waiting job of this type."""
    return SimpleNamespace(
        id_hash = f"{job_type}-1", job_type = job_type, user_id = OWNER[ "uid" ], user_email = OWNER[ "email" ],
        session_id = "s-1", routing_command = "agent router go to " + job_type.replace( "_", " " ),
        last_question_asked = "queued work", created_date = "2026-12-30T12:00:00", scheduled_at = None,
        monopolize = False, state = JobState.QUEUED, original_args = { "folder": "v1/abcd1234" },
        push_counter = 1, run_date = "", answer = "", answer_conversational = "", started_at = "", completed_at = "",
        question = "queued work", error = "", brake_terminal_claimed = False, formatter_ran_to_completion = lambda: False,
        do_all = lambda: "", code_ran_to_completion = lambda: False, is_cache_hit = False,
    )


def _app( identity, todo ):
    app   = FastAPI()
    app.include_router( queues.router )
    other = _lane( _EmptyQueue )
    for dep in ( queues.get_running_queue, queues.get_done_queue, queues.get_dead_queue, queues.get_notification_queue ):
        app.dependency_overrides[ dep ] = lambda: other
    app.dependency_overrides[ queues.get_todo_queue ] = lambda: todo

    async def _who(): return identity
    app.dependency_overrides[ auth.get_current_user ] = _who
    app.dependency_overrides[ queues.require_admin ]  = _who
    return TestClient( app )


def test_the_saved_job_types_are_not_an_empty_list():
    assert { "demo_narration", "deep_research", "test_suite" } <= job_persistence.AGENTIC_JOB_TYPES


@pytest.mark.parametrize( "job_type", sorted( job_persistence.AGENTIC_JOB_TYPES ) )
@pytest.mark.parametrize( "door", sorted( DOORS ) )
def test_a_removed_waiting_job_is_not_restored( door, job_type, job_table ):   # noqa: F811
    identity, verb, path = DOORS[ door ]
    todo = _lane( TodoFifoQueue )
    job  = _waiting_job( job_type )
    todo.push( job )
    assert [ row[ "id_hash" ] for row in job_persistence.get_restorable_jobs() ] == [ job.id_hash ]

    response = getattr( _app( identity, todo ), verb )( path.format( job_id=job.id_hash ) )

    assert response.status_code == 200, response.text
    assert todo.is_empty()
    job_persistence.mark_interrupted_jobs()
    assert job_persistence.get_restorable_jobs() == [ ]
    assert job_persistence.get_job_by_id_hash( job.id_hash )[ "status" ] == JobState.CANCELLED.value
