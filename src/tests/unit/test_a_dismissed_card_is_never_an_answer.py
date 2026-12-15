"""
A card closed with the ✕ gets no answer and no default, whoever reads it.

The ✕ used to send the card's default, which approved a default-"yes" approval card. Now the server
settles the card as dismissed. Each test below drives one reader of a settled card.
"""

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

import cosa.rest.routers.notifications as notif
from cosa.agents.answer_meaning import rules
from cosa.agents.prediction_engine import history_derive
from cosa.rest import podcast_proxy
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.utils.notification_utils import DISMISSED_SOURCE, is_dismissed
from lupin_cli.notifications import notify_user_sync as sync
from tests.helpers.notifications_endpoint_harness import make_harness_fixture

NID       = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
RECIPIENT = uuid.UUID( "00000000-0000-4000-8000-0000000000aa" )
DISMISSED = { "source": "dismissed", "answered_by": { "user_id": str( RECIPIENT ) } }
FRAME     = { "status": "error", "message": "dismissed" }

harness = make_harness_fixture()


def _frame( text ):
    """Decode one server-sent frame."""
    return json.loads( text.removeprefix( "data: " ) )


@pytest.mark.parametrize( "stored, expected", [ ( DISMISSED, True ), ( { "source": "ui", "value": "dismissed" }, False ),
                                                ( { "source": "timeout_default" }, False ), ( None, False ), ( "dismissed", False ) ] )
def test_only_the_dismissed_source_is_a_dismissal( stored, expected ):
    assert is_dismissed( stored ) is expected
    assert DISMISSED_SOURCE == "dismissed"


class _Row:
    """One stored card."""

    def __init__( self, state="delivered", response_value=None, response_default="yes" ):
        self.state, self.response_value, self.response_default = state, response_value, response_default
        self.recipient_id, self.job_id, self.sender_id, self.sender_persona = RECIPIENT, "J", "S#abcd1234", "P"
        self.message = "Q"
        self.response_options, self.expires_at, self.responded_at = None, None, None
        self.payload = None   # the answer door reads the card's kind from it


class _Repo( NotificationRepository ):
    """The real repository's writes over one in-memory row."""

    def __init__( self, row ):
        self.row     = row
        self.session = Mock()
        self.session.query.return_value.filter.side_effect = self._matching

    def _matching( self, _by_id, by_state ):
        """The guarded write: it lands only when the stored state is the expected one."""
        def update( values, **_kwargs ):
            if self.row.state != by_state.right.value: return 0
            self.row.state = values[ "state" ]
            return 1
        return SimpleNamespace( update=update )

    def get_by_id( self, _nid ):
        return self.row


@pytest.fixture
def stored( monkeypatch ):
    """Point the submit worker at one row; return a function that sets the row."""
    holder = {}

    class _Ctx:
        def __enter__( self ): return Mock()
        def __exit__( self, *_ ): return False

    import lupin_app.main as main_module
    monkeypatch.setattr( main_module, "config_mgr", SimpleNamespace( get=lambda *_a, **_k: 300 ), raising=False )
    monkeypatch.setattr( notif, "get_db", lambda: _Ctx() )
    monkeypatch.setattr( notif, "NotificationRepository", lambda _s: _Repo( holder[ "row" ] ) )

    def use( row ):
        holder[ "row" ] = row
        return row
    return use


def _dismiss( dismissed=True ):
    """Run the submit worker for the card's addressee."""
    return notif._submit_response_sync( NID, None if dismissed else "yes", { "user_id": str( RECIPIENT ) }, None, dismissed )


def test_dismissing_settles_the_card_with_no_value_no_default_and_no_answer_time( stored ):
    row = stored( _Row() )
    _dismiss()
    assert row.state == "expired" and row.responded_at is None
    assert row.response_value == DISMISSED
    assert "value" not in row.response_value


@pytest.mark.parametrize( "dismissed", [ True, False ] )
def test_a_dismissed_card_takes_neither_a_second_dismissal_nor_a_later_answer( stored, dismissed ):
    stored( _Row( state="expired", response_value=dict( DISMISSED ) ) )
    with pytest.raises( HTTPException ) as refused: _dismiss( dismissed )
    assert ( refused.value.status_code, refused.value.detail ) == ( 400, "Notification already dismissed" )


def test_a_card_that_already_timed_out_cannot_be_dismissed( stored ):
    row = stored( _Row( state="expired", response_value={ "value": "yes", "source": "timeout_default" } ) )
    with pytest.raises( HTTPException ) as refused: _dismiss()
    assert refused.value.status_code == 400 and "nothing to dismiss" in refused.value.detail
    assert row.response_value[ "source" ] == "timeout_default"


def test_an_expiry_after_the_dismissal_applies_no_default():
    row = _Row( state="expired", response_value=dict( DISMISSED ) )
    _Repo( row ).mark_expired( uuid.UUID( NID ) )
    assert row.response_value == DISMISSED


def test_a_dismissal_that_loses_the_race_leaves_the_answer( stored, monkeypatch ):
    row  = stored( _Row() )
    real = _Repo.mark_expired

    def answered_first( self, *args, **kwargs ):
        self.row.state, self.row.response_value = "responded", { "source": "ui", "value": "no" }
        return real( self, *args, **kwargs )

    monkeypatch.setattr( _Repo, "mark_expired", answered_first )
    with pytest.raises( HTTPException ) as refused: _dismiss()
    assert ( refused.value.status_code, refused.value.detail ) == ( 400, "Notification is no longer pending, so there is nothing to dismiss" )
    assert ( row.state, row.response_value ) == ( "responded", { "source": "ui", "value": "no" } )


def test_a_card_still_in_created_can_be_dismissed( stored ):
    row = stored( _Row( state="created" ) )
    _dismiss()
    assert ( row.state, row.response_value ) == ( "expired", DISMISSED )


@pytest.mark.parametrize( "moved_to, value, status, detail", [
    ( "expired",   DISMISSED,                           400, "Notification already dismissed" ),
    ( "responded", { "source": "ui", "value": "no" },   400, "Notification already responded to" ),
    ( "expired",   { "source": "timeout_default" },     200, None ),
] )
def test_an_answer_that_loses_the_race_rereads_the_card_once( stored, monkeypatch, moved_to, value, status, detail ):
    row, calls = stored( _Row() ), []
    row.job_id = None                  # a seat's card: only those still take an answer after expiry (row 097dd6b7)
    real       = _Repo.update_response

    def moved_first( self, *args, **kwargs ):
        if not calls: self.row.state, self.row.response_value = moved_to, dict( value )
        calls.append( kwargs[ "expected_state" ] )
        return real( self, *args, **kwargs )

    monkeypatch.setattr( _Repo, "update_response", moved_first )
    if status == 200:
        _dismiss( dismissed=False )
        assert ( calls, row.state, row.response_value[ "value" ] ) == ( [ "delivered", "expired" ], "responded", "yes" )
        return
    with pytest.raises( HTTPException ) as refused: _dismiss( dismissed=False )
    assert ( refused.value.status_code, refused.value.detail ) == ( status, detail )
    assert ( calls, row.state, row.response_value ) == ( [ "delivered" ], moved_to, value )


def test_a_card_that_moves_twice_under_an_answer_is_a_400( stored, monkeypatch ):
    row    = stored( _Row( state="created" ) )
    states = iter( [ "delivered", "queued" ] )

    def keeps_moving( self, *args, **kwargs ):
        self.row.state = next( states )

    monkeypatch.setattr( _Repo, "update_response", keeps_moving )
    with pytest.raises( HTTPException ) as refused: _dismiss( dismissed=False )
    assert ( refused.value.status_code, refused.value.detail ) == ( 400, "Notification changed while it was being answered" )
    assert row.state == "queued"


def test_an_answer_the_repository_cannot_write_is_a_500( stored, monkeypatch ):
    stored( _Row() )
    monkeypatch.setattr( _Repo, "update_response", lambda self, *a, **k: None )
    with pytest.raises( HTTPException ) as refused: _dismiss( dismissed=False )
    assert refused.value.status_code == 500


@pytest.fixture
def door( harness, monkeypatch ):
    """The real route over a stubbed worker; every answer-side hook records itself."""
    seen = { "worker": [], "hooks": [] }

    def worker( nid, value, answered_by=None, input_route=None, dismissed=False ):
        seen[ "worker" ].append( ( value, dismissed ) )
        return { "recipient_id": "R", "job_id": "J", "sender_id": "S#abcd1234", "sender_persona": "P", "response_options": None }

    monkeypatch.setattr( notif, "_submit_response_sync", worker )
    for name in ( "_enqueue_extractor_sync", "_record_review_ruling_sync", "_mark_answer_delivered_sync" ):
        monkeypatch.setattr( notif, name, lambda *a, _name=name: seen[ "hooks" ].append( _name ) )
    monkeypatch.setattr( notif, "pending_responses", {} )
    seen[ "harness" ] = harness
    return seen


def _post( door, **body ):
    return door[ "harness" ].client.post( "/api/notify/response", json={ "notification_id": NID, **body } )


def test_the_route_wakes_the_waiter_as_dismissed_and_runs_no_answer_hook( door ):
    waiter = { "event": asyncio.Event(), "response_data": None, "answered_by": None, "dismissed": False }
    notif.pending_responses[ NID ] = waiter
    reply = _post( door, dismissed=True )
    assert reply.status_code == 200 and reply.json()[ "dismissed" ] is True
    assert door[ "worker" ] == [ ( None, True ) ]
    assert waiter[ "dismissed" ] is True and waiter[ "event" ].is_set() and waiter[ "response_data" ] is None
    emitted = door[ "harness" ].ws.calls_to( "emit_to_user_or_listener_sync" )
    assert [ c.kwargs[ "event" ] for c in emitted ] == [ "notification_expired" ]
    data = emitted[ 0 ].kwargs[ "data" ]
    assert ( data[ "dismissed" ], data[ "default_used" ], data[ "timeout" ] ) == ( True, None, False )
    assert door[ "hooks" ] == []


def test_a_dismissal_with_no_waiter_and_a_failed_broadcast_still_succeeds( door ):
    door[ "harness" ].ws.raises( "emit_to_user_or_listener_sync", RuntimeError( "no socket" ) )
    assert _post( door, dismissed=True ).status_code == 200


@pytest.mark.parametrize( "body, detail", [ ( {}, "response_value is required" ), ( { "dismissed": "true" }, "response_value is required" ),
                                            ( { "dismissed": True, "response_value": "yes" }, "carries no response_value" ) ] )
def test_the_route_refuses_a_missing_answer_and_a_dismissal_that_carries_one( door, body, detail ):
    reply = _post( door, **body )
    assert reply.status_code == 422 and detail in reply.json()[ "detail" ]
    assert door[ "worker" ] == []


def _collect( generator ):
    """Read every frame of a stream."""
    async def read():
        return [ _frame( chunk ) async for chunk in generator ]
    return asyncio.run( read() )


@pytest.mark.parametrize( "responded_at", [ None, "2026-11-27T22:00:00+00:00" ] )
def test_a_reattached_ask_hears_dismissed_not_a_default( monkeypatch, responded_at ):
    monkeypatch.setattr( notif, "_read_notification_state_sync", lambda _n: { "state": "expired", "responded_at": responded_at, "response_value": DISMISSED } )
    frames = _collect( notif._ask_reattach_generator( NID, 5 ) )
    assert frames[ 1: ] == [ FRAME ]


def test_a_dismissed_value_reads_as_no_value():
    assert notif._extract_response_value( DISMISSED ) is None


def test_the_asker_reads_a_dismissed_row_as_no_answer_and_no_default():
    row    = { "responded_at": None, "response_value": DISMISSED }
    result = sync._reattach_after_stream_death( NID, 5, "http://x", {}, poll_fn=lambda _n: row )
    assert ( result.status, result.response_value, result.default_used, result.is_timeout, result.exit_code ) == ( "dismissed", None, False, False, 1 )


def test_a_dismissed_card_never_stands_as_a_podcasts_default_yes():
    now  = datetime( 2026, 11, 27, tzinfo=timezone.utc )
    card = SimpleNamespace( response_default="yes", response_value=DISMISSED, responded_at=None, state="expired", expires_at=now - timedelta( hours=1 ) )
    assert podcast_proxy.default_yes_due( card, now ) is False
    card.response_value = None
    assert podcast_proxy.default_yes_due( card, now ) is True, "control: the same expired card with no dismissal does take its default"


@pytest.mark.parametrize( "response_type", [ "yes_no", "open_ended", "multiple_choice", "open_ended_batch" ] )
def test_the_labeller_reads_no_field_from_a_dismissed_card( response_type ):
    card  = SimpleNamespace( response_type=response_type, response_value=DISMISSED, response_options=None, response_default="yes", title="t", message="m", abstract=None )
    draft = rules.draft_of( card )
    assert ( draft[ "unknowns" ], draft[ "fields" ] ) == ( [ "cancellation" ], {} )


def test_history_reads_a_dismissed_card_as_unanswered():
    raw = { "response_value": DISMISSED, "recipient_id": str( RECIPIENT ), "response_type": "yes_no" }
    assert history_derive.attribution_tier( raw ) == "none"
    assert history_derive.derive_answer( raw ) == ( { "kind": "none" }, None )



def test_the_promotion_gate_refuses_a_dismissed_ask_rather_than_applying_its_default():
    """The gate raises on a status it does not count as answered, so nothing is approved."""
    from cosa.rest import task_promotion_gate as gate
    assert "dismissed" not in gate.THE_NOTIFICATION_SYSTEM_ANSWERED
