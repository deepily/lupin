"""
Demo jobs survive a restart: saved, restored, and a cut-off narration frees its folder.

The job table is a real one in an in-memory SQLite database. The queue push, the persistence gate,
startup recovery and restore are the real code. Also a census: a job class whose type is not saved
must be a named exception with a reason.
"""
import ast
import asyncio
import subprocess
import threading
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

import cosa.research.preference_replay.scratch_db  # noqa: F401  registers the SQLite rendering of JSONB
import cosa.utils.util as du
from cosa.agents.demo_narration import video_folder as folders
from cosa.rest import job_persistence
from cosa.rest.agentic_job_factory import create_agentic_job
from cosa.rest.fifo_queue import FifoQueue
from cosa.rest.job_state import JobState
from cosa.rest.postgres_models import JobHistory, ServerLifecycle
from cosa.rest.queue_util import emit_job_state_transition
from cosa.rest.todo_fifo_queue import TodoFifoQueue

USER  = "user-1"
EMAIL = "rick@example.com"

# Job types that are not written to job_history, each with the reason.
NOT_SAVED = {
    "agentic"                : "the base class; no job of this type is ever queued",
    "mock"                   : "the test harness's stand-in job; saved only where the key that keeps mock jobs is true",
    "heartbeat_poker"        : "nothing in the server builds one",
    "heartbeat_arbiter"      : "the server queues a fresh one at each boot, so a restored one would be a second arbiter",
    "principle_extractor"    : "the answer door queues it with no routing_command, so restore cannot rebuild it; whether to save it is not decided",
    "principle_review_sweep" : "queued behind the extractor with no routing_command, so restore cannot rebuild it; whether to save it is not decided",
}


def job_types_in_source():
    """Every JOB_TYPE set on a module-level class in tracked src/cosa files, tests left out."""
    root  = du.get_project_root()
    files = subprocess.run( [ "git", "ls-files", "--", "src/cosa" ], cwd=root, capture_output=True, text=True, check=True ).stdout.split()
    types = { }
    for name in files:
        if not name.endswith( ".py" ) or "/tests/" in name: continue
        with open( f"{root}/{name}", encoding="utf-8" ) as handle:
            tree = ast.parse( handle.read() )
        for node in tree.body:
            if not isinstance( node, ast.ClassDef ): continue
            for line in node.body:
                if not isinstance( line, ast.Assign ) or not isinstance( line.value, ast.Constant ): continue
                if any( isinstance( target, ast.Name ) and target.id == "JOB_TYPE" for target in line.targets ):
                    types[ line.value.value ] = name
    return types


def test_every_job_type_is_saved_or_is_a_named_exception():
    types = job_types_in_source()
    assert { "demo_builder", "demo_narration", "deep_research" } <= set( types ), "the census found too little to mean anything"

    unaccounted = { kind: where for kind, where in types.items() if kind not in job_persistence.AGENTIC_JOB_TYPES and kind not in NOT_SAVED }

    assert unaccounted == { }, "add each to AGENTIC_JOB_TYPES, or to NOT_SAVED with a reason"


def test_every_named_exception_is_a_real_unsaved_job_type_with_a_reason():
    types = job_types_in_source()

    assert set( NOT_SAVED ) <= set( types )
    assert set( NOT_SAVED ) & job_persistence.AGENTIC_JOB_TYPES == set()
    assert all( reason.strip() for reason in NOT_SAVED.values() )


@pytest.fixture
def job_table( tmp_path ):
    """A real job_history table with one connection per session, for the persistence module."""
    engine = create_engine( f"sqlite:///{tmp_path}/jobs.db", poolclass=NullPool )
    JobHistory.__table__.create( engine )
    ServerLifecycle.__table__.create( engine )

    @contextmanager
    def get_db():
        with Session( engine ) as session:
            yield session
            session.commit()

    with patch.object( job_persistence, "get_db", get_db ), \
         patch.object( job_persistence, "_is_persistence_enabled", return_value=True ):
        yield get_db


@pytest.fixture
def demo_folder( tmp_path ):
    """A recorded demo video folder, with every door that reads folders pointed at it."""
    root      = ( tmp_path / "io" / "demo-videos" ).resolve()
    directory = root / "v1" / "abcd1234"
    directory.mkdir( parents=True )
    ( directory / folders.VIDEO_NAME ).write_bytes( b"video" )
    ( directory / folders.NARRATION ).write_text( "Hello.\n", encoding="utf-8" )
    with patch.object( folders, "demo_root", lambda project_root=None: root ):
        yield directory


@pytest.fixture
def admin():
    """The submitter passes the builders' admin and operator checks."""
    with patch( "cosa.rest.agentic_job_factory._require_admin_person" ), \
         patch( "cosa.rest.task_promotion_gate.answer_posted_by_the_operator", return_value=True ):
        yield


COMMANDS = {
    "demo_narration" : ( "agent router go to demo narration", { "folder": "v1/abcd1234" } ),
    "demo_builder"   : ( "agent router go to demo builder", { "brief": "Show the queue page." } ),
}


def queue_job( kind ):
    """Build one demo job through the factory and push it through the real todo queue."""
    command, args = COMMANDS[ kind ]
    job   = create_agentic_job( command=command, args_dict=args, user_id=USER, user_email=EMAIL, session_id="session-1" )
    queue = TodoFifoQueue.__new__( TodoFifoQueue )
    FifoQueue.__init__( queue )
    queue.condition, queue.websocket_mgr, queue.debug = threading.Condition(), None, False
    queue.push( job )
    return job


def restart():
    """What the lifespan does with saved jobs at boot; returns the jobs handed back to the queue."""
    back = [ ]

    class Flow:
        def submit( self, job, **kwargs ): back.append( job )

    job_persistence.mark_interrupted_jobs()
    job_persistence.restore_pending_jobs( job_persistence.get_restorable_jobs(), create_agentic_job, Flow() )
    return back


def status_of( id_hash ):
    return job_persistence.get_job_by_id_hash( id_hash )[ "status" ]


def start( job ):
    emit_job_state_transition( None, job.id_hash, JobState.QUEUED, JobState.RUNNING, USER, { "agent_type": job.job_type } )


@pytest.mark.parametrize( "kind", sorted( COMMANDS ) )
def test_a_waiting_demo_job_is_there_after_a_restart( kind, job_table, demo_folder, admin ):
    job = queue_job( kind )

    back = restart()

    assert [ ( one.id_hash, one.job_type ) for one in back ] == [ ( job.id_hash, kind ) ]
    assert status_of( job.id_hash ) == JobState.PENDING.value


@pytest.mark.parametrize( "kind", sorted( COMMANDS ) )
def test_a_running_demo_job_is_reported_stopped_and_not_started_again( kind, job_table, demo_folder, admin ):
    job = queue_job( kind )
    start( job )

    back = restart()

    assert back == [ ]
    assert status_of( job.id_hash ) == JobState.INTERRUPTED.value


def test_a_cut_off_narration_frees_its_folder_at_once( job_table, demo_folder, admin ):
    job = queue_job( "demo_narration" )
    start( job )
    assert folders.claim_narration( demo_folder, job.id_hash )   # what the running job holds when the server dies

    restart()

    assert not folders.is_narrating( demo_folder )
    assert folders.claim_narration( demo_folder, "dn-next-click" )


def test_a_restart_leaves_a_claim_that_another_job_holds( job_table, demo_folder, admin ):
    job = queue_job( "demo_narration" )
    start( job )
    assert folders.claim_narration( demo_folder, "dn-on-the-other-server" )

    restart()

    assert folders.claim_holder( demo_folder ) == "dn-on-the-other-server"


def test_a_folder_with_no_claim_is_not_written_to( job_table, demo_folder, admin ):
    job = queue_job( "demo_narration" )
    start( job )
    before = sorted( path.name for path in demo_folder.iterdir() )

    restart()

    assert sorted( path.name for path in demo_folder.iterdir() ) == before


def test_one_unreadable_folder_does_not_stop_the_others_being_freed( job_table, demo_folder, admin, capsys ):
    gone = demo_folder.parent / "dead0000"
    gone.mkdir()
    for name in ( folders.VIDEO_NAME, folders.NARRATION ): ( gone / name ).write_text( "x", encoding="utf-8" )
    with patch.dict( COMMANDS, { "demo_narration": ( COMMANDS[ "demo_narration" ][ 0 ], { "folder": "v1/dead0000" } ) } ):
        first = queue_job( "demo_narration" )
    second = queue_job( "demo_narration" )
    start( first )
    start( second )
    for path in gone.iterdir(): path.unlink()
    gone.rmdir()
    assert folders.claim_narration( demo_folder, second.id_hash )

    restart()

    assert not folders.is_narrating( demo_folder )
    assert first.id_hash in capsys.readouterr().out


def test_a_failed_lookup_of_cut_off_narrations_does_not_break_startup( job_table, capsys ):
    with patch.object( job_persistence, "_release_cut_off_narration", side_effect=AssertionError( "no rows" ) ), \
         patch.object( job_persistence, "select", side_effect=RuntimeError( "db down" ) ):
        job_persistence.release_interrupted_narrations()

    assert "db down" in capsys.readouterr().out
