"""
Who may build a follower job, what a restart rebuilds it from, and cancel while it waits.

The builder is the real one behind create_agentic_job, and so is restore_pending_jobs.
Only the account lookup, the flow and the row writes are stand-ins.
"""

import json
from types import SimpleNamespace

import pytest

from cosa.agents.host_run_follower.job import HostRunFollowerJob
from cosa.rest import agentic_job_factory as factory
from cosa.rest import job_persistence, user_service
from cosa.rest.v2 import source_document
from cosa.rest.v2.refusal import SubmitRefused

COMMAND = "agent router go to host run follower"
ORDER   = { "arm": "everything", "model_id": "m", "frozen_sha": "b" * 40, "start_reds": "r", "pilot": True }
FULL    = { **ORDER, "cap_working_days": None }
ADMIN   = "rick@example.com"
PEOPLE  = { ADMIN: { "roles": [ "admin", "user" ] }, "user@example.com": { "roles": [ "user" ] },
            "svc@example.com": { "roles": [ "admin", "service_account" ] } }


@pytest.fixture( autouse=True )
def world( monkeypatch, tmp_path ):
    monkeypatch.setattr( user_service, "get_user_by_email", PEOPLE.get )
    # The builder's project root is the scratch folder; the real containment check still runs, against it.
    real = source_document.resolve_within_root
    monkeypatch.setattr( source_document, "resolve_within_root", lambda root, path: real( str( tmp_path ), path ) )
    ( tmp_path / "order.json" ).write_text( json.dumps( ORDER ) )
    return tmp_path


def build( args, email=ADMIN ):
    return factory.create_agentic_job( COMMAND, args, "u1", email, "s1" )


def test_an_admin_person_builds_the_job_and_its_args_keep_the_order():
    job = build( { "order": "order.json" } )
    assert isinstance( job, HostRunFollowerJob ) and job.order == FULL
    assert job.routing_command == COMMAND and job.original_args == { "order": "order.json", "order_values": FULL }
    assert job.reattached is False


@pytest.mark.parametrize( "email", [ "user@example.com", "svc@example.com", "nobody@example.com" ] )
def test_anyone_but_an_admin_person_is_refused( email ):
    with pytest.raises( SubmitRefused, match="only a signed-in admin's click may start it" ):
        build( { "order": "order.json" }, email=email )


@pytest.mark.parametrize( "args, words", [
    ( { }, "needs order" ),
    ( { "order": "../outside.json" }, "resolves outside its scope" ),
    ( { "order": "none.json" }, "cannot be read" ),
    ( { "order_values": { "arm": "nothing" } }, "missing keys" ),
] )
def test_a_missing_escaping_or_wrong_order_is_refused( args, words ):
    with pytest.raises( SubmitRefused, match=words ):
        build( args )


def test_the_kept_order_rebuilds_the_job_when_its_file_is_gone( world ):
    kept = build( { "order": "order.json" } ).original_args
    ( world / "order.json" ).unlink()
    assert build( kept ).order == FULL


# ---- the restore ----

def _restore( monkeypatch, metadata, email ):
    failed, pushed = [ ], [ ]
    monkeypatch.setattr( job_persistence, "persist_job_failed_from_metadata", lambda job_id, meta: failed.append( job_id ) )
    row  = { "id_hash": "hr-1a2b3c4d::u1", "routing_command": COMMAND, "user_id": "u1", "user_email": email, "session_id": "s1",
             "scheduled_at": None, "job_type": "host_run_follower", "metadata_json": { "original_args": { "order_values": FULL }, **metadata } }
    flow = SimpleNamespace( submit=lambda job, **kwargs: pushed.append( job ) )
    job_persistence.restore_pending_jobs( [ row ], factory.create_agentic_job, flow )
    assert job_persistence.is_building_reattached_job() is False
    return pushed, failed


def test_a_job_that_was_running_is_rebuilt_without_the_admin_check( monkeypatch ):
    pushed, failed = _restore( monkeypatch, { "reattached": True }, "nobody@example.com" )
    assert failed == [ ] and [ ( job.id_hash, job.reattached ) for job in pushed ] == [ ( "hr-1a2b3c4d::u1", True ) ]


def test_a_job_that_was_only_waiting_is_checked_again( monkeypatch ):
    pushed, failed = _restore( monkeypatch, { }, "nobody@example.com" )
    assert pushed == [ ] and failed == [ "hr-1a2b3c4d::u1" ]


def test_the_restore_flag_is_dropped_when_the_builder_raises():
    def broken( **kwargs ):
        assert job_persistence.is_building_reattached_job() is True
        raise RuntimeError( "boom" )
    row = { "id_hash": "x", "routing_command": COMMAND, "user_id": "u", "user_email": ADMIN, "session_id": "s", "scheduled_at": None,
            "metadata_json": { "reattached": True } }
    with pytest.raises( RuntimeError ):
        job_persistence.restore_pending_jobs( [ row ], broken, None )
    assert job_persistence.is_building_reattached_job() is False


# ---- a cancel while the job waits in the todo queue ----

@pytest.mark.parametrize( "reattached, asked", [ ( True, 1 ), ( False, 0 ) ] )
def test_removing_a_waiting_restored_follower_asks_its_run_to_stop( monkeypatch, reattached, asked ):
    from cosa.rest.routers import queues
    job = build( { "order": "order.json" } )
    job.reattached = reattached
    stopped = [ ]
    job._host = SimpleNamespace( request_stop=stopped.append )
    monkeypatch.setattr( queues, "persist_job_cancelled", lambda job_id: True )
    queue = SimpleNamespace( take_all=lambda wanted: [ job, SimpleNamespace( id_hash="plain" ) ], put_back=lambda jobs: None )
    removed, failed = queues._cancel_and_take( queue )
    assert len( removed ) == 2 and failed == [ ] and len( stopped ) == asked
