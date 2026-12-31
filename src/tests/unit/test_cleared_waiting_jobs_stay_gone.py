"""
A waiting job that is cleared or deleted does not come back after a restart.

/api/reset-queues emptied the todo queue and left every saved row pending, so the next start queued the
job again. A cleared narration then bought speech. Each case here goes through a real router endpoint,
the real todo queue and a real job table, then runs startup recovery.
"""
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import cosa.rest.auth as auth
from cosa.rest import job_persistence
from cosa.rest.fifo_queue import FifoQueue
from cosa.rest.job_state import JobState
from cosa.rest import todo_fifo_queue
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


def _on_the_next( monkeypatch, owner, name, action ):
    """
    Run action on another thread just before the next call of owner.name, then make the call.

    The thread gets half a second, so it finishes there unless a lock holds it back.
    """
    real, threads, results = getattr( owner, name ), [ ], [ ]

    def wrapper( *args, **kwargs ):
        if not threads:
            threads.append( threading.Thread( target=lambda: results.append( action() ) ) )
            threads[ 0 ].start()
            threads[ 0 ].join( 0.5 )
        return real( *args, **kwargs )

    monkeypatch.setattr( owner, name, wrapper )

    def finish():
        threads[ 0 ].join( 5 )
        assert results, "the other thread did not finish"
        return results[ 0 ]

    return finish


def _status( job ):
    return job_persistence.get_job_by_id_hash( job.id_hash )[ "status" ]


@pytest.mark.parametrize( "door", [ "reset all queues", "admin clears todo" ] )
def test_a_job_that_starts_during_the_clear_is_not_cancelled( door, job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ door ]
    todo = _lane( TodoFifoQueue )
    job  = _waiting_job( "demo_narration" )
    todo.push( job )
    started = _on_the_next( monkeypatch, todo, "clear", todo.pop_next_eligible )

    response = getattr( _app( identity, todo ), verb )( path )

    assert response.status_code == 200, response.text
    ran = started()
    expected = JobState.CANCELLED if ran is None else JobState.PENDING
    assert ( ran, _status( job ) ) == ( None, expected.value )


@pytest.mark.parametrize( "door", [ "reset all queues", "admin clears todo" ] )
def test_a_job_added_during_the_clear_stays_queued_and_saved( door, job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ door ]
    todo  = _lane( TodoFifoQueue )
    first = _waiting_job( "demo_narration" )
    later = _waiting_job( "deep_research" )
    todo.push( first )
    added = _on_the_next( monkeypatch, todo, "clear", lambda: todo.push( later ) or "added" )

    response = getattr( _app( identity, todo ), verb )( path )

    assert response.status_code == 200, response.text
    assert added() == "added"
    assert [ job.id_hash for job in todo.get_all_jobs() ] == [ later.id_hash ]
    assert ( _status( first ), _status( later ) ) == ( JobState.CANCELLED.value, JobState.PENDING.value )


def test_a_reset_during_a_push_cancels_the_row_that_push_saves( job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ "reset all queues" ]
    todo   = _lane( TodoFifoQueue )
    job    = _waiting_job( "demo_narration" )
    client = _app( identity, todo )
    reset  = _on_the_next( monkeypatch, todo_fifo_queue, "emit_job_state_transition", lambda: getattr( client, verb )( path ) )

    todo.push( job )

    assert reset().status_code == 200
    assert todo.is_empty()
    assert _status( job ) == JobState.CANCELLED.value


@pytest.mark.parametrize( "door", sorted( DOORS ) )
def test_a_failed_cancel_write_is_reported_and_names_the_job( door, job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ door ]
    todo = _lane( TodoFifoQueue )
    job  = _waiting_job( "demo_narration" )
    todo.push( job )

    def _broken(): raise RuntimeError( "database is away" )

    with monkeypatch.context() as broken:
        broken.setattr( job_persistence, "get_db", _broken )
        response = getattr( _app( identity, todo ), verb )( path.format( job_id=job.id_hash ) )

    assert response.status_code == 500, response.text
    assert job.id_hash in response.json()[ "detail" ]
    assert "reset" not in response.json()[ "detail" ].lower()
    assert [ waiting.id_hash for waiting in todo.get_all_jobs() ] == [ job.id_hash ]
    assert _status( job ) == JobState.PENDING.value

    again = getattr( _app( identity, todo ), verb )( path.format( job_id=job.id_hash ) )

    assert again.status_code == 200, again.text
    assert todo.is_empty()
    assert _status( job ) == JobState.CANCELLED.value


def test_a_clear_removes_the_jobs_it_cancelled_and_keeps_the_one_it_could_not( job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ "admin clears todo" ]
    todo = _lane( TodoFifoQueue )
    jobs = [ _waiting_job( name ) for name in ( "demo_narration", "deep_research", "test_suite" ) ]
    for job in jobs: todo.push( job )
    real = queues.persist_job_cancelled
    monkeypatch.setattr( queues, "persist_job_cancelled", lambda job_id: job_id != jobs[ 1 ].id_hash and real( job_id ) )

    response = getattr( _app( identity, todo ), verb )( path )

    assert response.status_code == 500, response.text
    assert [ waiting.id_hash for waiting in todo.get_all_jobs() ] == [ jobs[ 1 ].id_hash ]
    assert todo.get_by_id_hash( jobs[ 1 ].id_hash ) is jobs[ 1 ]
    assert [ _status( job ) for job in jobs ] == [ "cancelled", "pending", "cancelled" ]


@pytest.mark.parametrize( "door", sorted( DOORS ) )
def test_no_queue_lock_is_held_and_no_job_starts_during_a_cancel_write( door, job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ door ]
    todo = _lane( TodoFifoQueue )
    job  = _waiting_job( "demo_narration" )
    todo.push( job )

    def _elsewhere():
        with todo.condition:
            return todo.pop_next_eligible()

    started, finished_during_write = _on_the_next( monkeypatch, queues, "persist_job_cancelled", _elsewhere ), [ ]
    wrapped = queues.persist_job_cancelled

    def _write( job_id ):
        written = wrapped( job_id )
        finished_during_write.append( started() )
        return written

    monkeypatch.setattr( queues, "persist_job_cancelled", _write )

    response = getattr( _app( identity, todo ), verb )( path.format( job_id=job.id_hash ) )

    assert response.status_code == 200, response.text
    assert finished_during_write == [ None ]


def test_a_job_that_could_not_be_cancelled_keeps_its_place( job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ "delete one job" ]
    todo = _lane( TodoFifoQueue )
    jobs = [ _waiting_job( name ) for name in ( "demo_narration", "deep_research", "test_suite" ) ]
    for job in jobs: todo.push( job )
    monkeypatch.setattr( queues, "persist_job_cancelled", lambda job_id: False )

    response = getattr( _app( identity, todo ), verb )( path.format( job_id=jobs[ 1 ].id_hash ) )

    assert response.status_code == 500, response.text
    assert [ waiting.id_hash for waiting in todo.get_all_jobs() ] == [ job.id_hash for job in jobs ]


@pytest.mark.parametrize( "dialect, expected", [ ( "postgresql", [ "SET LOCAL statement_timeout = 2000" ] ), ( "sqlite", [ ] ) ] )
def test_the_row_written_under_the_queue_lock_has_a_statement_timeout( dialect, expected, monkeypatch ):
    events  = [ ]
    session = SimpleNamespace(
        get_bind = lambda: SimpleNamespace( dialect=SimpleNamespace( name=dialect ) ),
        execute  = lambda statement: events.append( str( statement ) ),
        get      = lambda model, key: events.append( "read" ),
        add      = lambda row: events.append( "add" ),
    )

    @contextmanager
    def _get_db(): yield session

    monkeypatch.setattr( job_persistence, "get_db", _get_db )
    monkeypatch.setattr( job_persistence, "_is_persistence_enabled", lambda: True )

    job_persistence.persist_job_created_from_metadata( "dn-1", "user-1", { "agent_type": "demo_narration" } )

    assert events == expected + [ "read", "add" ]


@pytest.mark.parametrize( "door", [ "reset all queues", "admin clears todo" ] )
def test_a_restart_while_jobs_are_out_of_the_queue_restores_all_of_them_in_order( door, job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ door ]
    todo = _lane( TodoFifoQueue )
    jobs = [ _waiting_job( name ) for name in ( "demo_narration", "deep_research", "test_suite" ) ]
    for job in jobs: todo.push( job )
    at_a_restart = [ ]

    def _write( job_id ):
        if not at_a_restart: at_a_restart.append( [ row[ "id_hash" ] for row in job_persistence.get_restorable_jobs() ] )
        return False

    monkeypatch.setattr( queues, "persist_job_cancelled", _write )

    getattr( _app( identity, todo ), verb )( path )

    ids = [ job.id_hash for job in jobs ]
    assert at_a_restart == [ ids ]
    assert [ waiting.id_hash for waiting in todo.get_all_jobs() ] == ids
    assert [ row[ "id_hash" ] for row in job_persistence.get_restorable_jobs() ] == ids


def _queued( todo ): return [ job.id_hash for job in todo.get_all_jobs() ]


def test_a_failed_job_goes_back_to_its_place_when_jobs_ahead_of_it_left( job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ "admin clears todo" ]
    todo = _lane( TodoFifoQueue )
    jobs = [ _waiting_job( name ) for name in ( "demo_narration", "deep_research", "test_suite", "podcast" ) ]
    for job in jobs: todo.push( job )
    late = _waiting_job( "claude_code" )
    real = queues.persist_job_cancelled

    def _write( job_id ):
        if job_id == jobs[ 0 ].id_hash: todo.push( late )
        return job_id not in ( jobs[ 1 ].id_hash, jobs[ 3 ].id_hash ) and real( job_id )

    monkeypatch.setattr( queues, "persist_job_cancelled", _write )

    response = getattr( _app( identity, todo ), verb )( path )

    assert response.status_code == 500, response.text
    assert _queued( todo ) == [ jobs[ 1 ].id_hash, jobs[ 3 ].id_hash, late.id_hash ]


def test_a_failed_job_goes_back_behind_the_jobs_still_ahead_of_it( job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ "delete one job" ]
    todo = _lane( TodoFifoQueue )
    jobs = [ _waiting_job( name ) for name in ( "demo_narration", "deep_research", "test_suite" ) ]
    for job in jobs: todo.push( job )

    def _write( job_id ):
        todo.delete_by_id_hash( jobs[ 0 ].id_hash )
        return False

    monkeypatch.setattr( queues, "persist_job_cancelled", _write )

    getattr( _app( identity, todo ), verb )( path.format( job_id=jobs[ 1 ].id_hash ) )

    assert _queued( todo ) == [ jobs[ 1 ].id_hash, jobs[ 2 ].id_hash ]


def test_a_reset_during_a_failing_cancel_waits_and_leaves_no_job_behind( job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ "delete one job" ]
    todo = _lane( TodoFifoQueue )
    job  = _waiting_job( "demo_narration" )
    todo.push( job )
    client, real, calls = _app( ADMIN, todo ), queues.persist_job_cancelled, [ ]

    def _write( job_id ):
        calls.append( job_id )
        return False if len( calls ) == 1 else real( job_id )

    monkeypatch.setattr( queues, "persist_job_cancelled", _write )
    reset = _on_the_next( monkeypatch, queues, "persist_job_cancelled", lambda: client.post( "/api/reset-queues" ) )

    first  = getattr( _app( identity, todo ), verb )( path.format( job_id=job.id_hash ) )
    second = reset()

    assert first.status_code == 500, first.text
    assert second.status_code == 200, second.text
    assert todo.is_empty()
    assert _status( job ) == JobState.CANCELLED.value


def test_a_job_whose_row_was_not_saved_stays_queued_and_says_so( job_table, monkeypatch, capsys ):   # noqa: F811
    todo = _lane( TodoFifoQueue )
    job  = _waiting_job( "demo_narration" )
    def _timed_out(): raise RuntimeError( "canceling statement due to statement timeout" )
    monkeypatch.setattr( job_persistence, "get_db", _timed_out )

    todo.push( job )

    assert _queued( todo ) == [ job.id_hash ]
    assert f"[ERROR] {job.id_hash} is queued and will run, but its row was not saved, so a restart would lose it" in capsys.readouterr().out


@pytest.mark.parametrize( "door", sorted( DOORS ) )
def test_other_requests_are_answered_during_a_cancel_write( door, job_table, monkeypatch ):   # noqa: F811
    identity, verb, path = DOORS[ door ]
    todo = _lane( TodoFifoQueue )
    job  = _waiting_job( "demo_narration" )
    todo.push( job )
    client, answered = _app( identity, todo ), [ ]
    real = queues.persist_job_cancelled

    async def _ping(): return { }
    client.app.add_api_route( "/ping", _ping )

    def _write( job_id ):
        other = threading.Thread( target=lambda: client.get( "/ping" ) )
        other.start()
        other.join( 2 )
        answered.append( not other.is_alive() )
        return real( job_id )

    monkeypatch.setattr( queues, "persist_job_cancelled", _write )

    with client:
        response = getattr( client, verb )( path.format( job_id=job.id_hash ) )

    assert response.status_code == 200, response.text
    assert answered == [ True ]


@pytest.mark.parametrize( "dialect, expected", [ ( "postgresql", [ "SET LOCAL statement_timeout = 2000" ] ), ( "sqlite", [ ] ) ] )
def test_the_cancel_write_has_a_statement_timeout( dialect, expected, monkeypatch ):
    events  = [ ]
    session = SimpleNamespace(
        get_bind = lambda: SimpleNamespace( dialect=SimpleNamespace( name=dialect ) ),
        execute  = lambda statement: events.append( str( statement ) ),
        get      = lambda model, key: events.append( "read" ),
    )

    @contextmanager
    def _get_db(): yield session

    monkeypatch.setattr( job_persistence, "get_db", _get_db )
    monkeypatch.setattr( job_persistence, "_is_persistence_enabled", lambda: True )

    assert job_persistence.persist_job_cancelled( "dn-1" ) is True
    assert events == expected + [ "read" ]
