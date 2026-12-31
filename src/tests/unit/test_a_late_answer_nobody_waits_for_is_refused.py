"""
A late answer to a job's card is refused once nobody waits for it.

A job's blocking ask takes its default at the timeout and moves on. The handback of late answers is for seats,
whose cards carry no job_id. Accepting a job's late answer told Rick a Cancel counted on a finished podcast.
A seat's card keeps the late answer. So does any card whose stream still waits.
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

import cosa.rest.routers.notifications as notif
from tests.unit.test_notifications_router_submit_response import _BY, _NID, _Row, wire  # noqa: F401 (fixture)


def _job_row( state="expired", ago=60, default="Approve" ):
    row = _Row( state=state, expires_at=datetime.now( timezone.utc ) - timedelta( seconds=ago ) )
    row.response_default = default
    return row


@pytest.mark.parametrize( "state", [ "expired", "delivered" ] )
def test_a_job_card_past_its_expiry_with_no_waiter_refuses_the_answer_and_stores_nothing( wire, state ):
    repo = wire( _job_row( state=state ) )
    with pytest.raises( HTTPException ) as exc:
        notif._submit_response_sync( _NID, "Cancel", _BY )
    assert exc.value.status_code == 400
    assert "already decided by its default (Approve)" in exc.value.detail
    assert repo.updates == []


def test_the_refusal_says_so_when_the_card_had_no_default( wire ):
    wire( _job_row( default=None ) )
    with pytest.raises( HTTPException ) as exc:
        notif._submit_response_sync( _NID, "Cancel", _BY )
    assert "already decided by its default (no default)" in exc.value.detail


def test_a_job_card_a_stream_still_waits_on_takes_the_answer( wire, monkeypatch ):
    monkeypatch.setitem( notif.pending_responses, _NID, { } )
    repo = wire( _job_row( state="delivered" ) )
    notif._submit_response_sync( _NID, "Cancel", _BY )
    assert len( repo.updates ) == 1


def test_a_job_card_still_inside_its_window_takes_the_answer( wire ):
    repo = wire( _job_row( state="delivered", ago=-60 ) )
    notif._submit_response_sync( _NID, "Cancel", _BY )
    assert len( repo.updates ) == 1


def test_a_delivered_job_card_with_no_expiry_takes_the_answer( wire ):
    row = _job_row( state="delivered" )
    row.expires_at = None
    repo = wire( row )
    notif._submit_response_sync( _NID, "Cancel", _BY )
    assert len( repo.updates ) == 1


@pytest.mark.parametrize( "state", [ "expired", "delivered" ] )
def test_a_seat_card_has_no_job_id_and_is_still_handed_back( wire, state ):
    row        = _job_row( state=state )
    row.job_id = None
    repo       = wire( row )
    out        = notif._submit_response_sync( _NID, "Cancel", _BY )
    assert len( repo.updates ) == 1
    assert out[ "job_id" ] is None and out[ "sender_persona" ] == "PERSONA-VALUE"


def test_a_dismissal_is_not_an_answer_so_the_rule_leaves_it_alone( wire ):
    class _Settled:
        response_value = None

    repo = wire( _job_row( state="delivered" ) )
    seen = [ ]
    repo.mark_expired = lambda nid, apply_default=True, expected_state=None: seen.append( expected_state ) or _Settled()
    notif._submit_response_sync( _NID, None, _BY, dismissed=True )
    assert seen == [ "delivered" ]
