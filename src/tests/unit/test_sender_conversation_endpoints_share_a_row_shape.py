"""
The two sender-conversation endpoints return one row shape and refuse one bad anchor.

`get_sender_conversation` returns a list and `get_sender_conversation_by_date` returns the same rows
grouped by day. These tests run both over the in-memory SQLite copy that
`test_sent_messages_survive_a_reload` builds, in a zone that is not UTC, with every field set.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from cosa.rest.routers import notifications as router_module
from tests.unit.test_sent_messages_survive_a_reload import NOW, SEAT, USER_EMAIL, _engine, _routes, _row, _sent

FIELDS = [
    "id", "sender_id", "message", "title", "type", "priority", "state", "is_hidden", "abstract", "created_at",
    "delivered_at", "responded_at", "response_requested", "response_type", "response_value", "job_id",
    "progress_group_id", "timestamp", "time_display"
]


@pytest.fixture
def engine():
    engine = _engine()
    full   = _row( "everything set", minutes=-30, state="responded" )
    full.title             = "a title"
    full.abstract          = "an abstract"
    full.delivered_at      = NOW - timedelta( minutes=29 )
    full.responded_at      = NOW - timedelta( minutes=28 )
    full.response_requested = True
    full.response_type     = "yes_no"
    full.response_value    = { "value" : "yes" }
    full.job_id            = "job-1"
    full.progress_group_id = "pg-1"
    with Session( engine ) as session:
        session.add_all( [ full, _row( "bare", minutes=0 ), _row( "hidden", minutes=-10, hidden=True ) ] )
        session.commit()
    return engine


def _lists( engine ):
    with _routes( engine ), patch.object( router_module, "get_app_zone", lambda config_mgr: ZoneInfo( "America/New_York" ) ):
        single = asyncio.run( router_module.get_sender_conversation( SEAT, USER_EMAIL, hours=1, anchor=NOW.isoformat() ) )
        dated  = asyncio.run( router_module.get_sender_conversation_by_date(
            SEAT, USER_EMAIL, hours=1, anchor=NOW.isoformat(), include_hidden=True ) )
    return single, [ row for day in sorted( dated ) for row in dated[ day ] ]


class TestOneRowShape:

    def test_both_endpoints_return_the_same_rows_field_for_field( self, engine ):
        single, dated = _lists( engine )
        assert [ r[ "message" ] for r in single ] == [ "everything set", "hidden", "bare" ]
        assert dated == single

    def test_a_row_has_exactly_the_nineteen_fields_in_order( self, engine ):
        single, _ = _lists( engine )
        assert all( list( row ) == FIELDS for row in single )

    def test_the_times_carry_the_configured_zone_and_the_full_row_is_populated( self, engine ):
        full = _lists( engine )[ 0 ][ 0 ]
        # SQLite hands back naive times, so the wall-clock hour depends on the host; the zone suffix does not.
        assert full[ "created_at" ].endswith( "-05:00" ) and full[ "created_at" ] == full[ "timestamp" ]
        assert full[ "delivered_at" ].endswith( "-05:00" ) and full[ "responded_at" ].endswith( "-05:00" )
        assert full[ "delivered_at" ][ 11:16 ] != full[ "responded_at" ][ 11:16 ]
        assert full[ "time_display" ] == f"{full[ 'created_at' ][ 11:16 ]} EST"
        assert ( full[ "title" ], full[ "abstract" ], full[ "response_value" ], full[ "job_id" ] ) == ( "a title", "an abstract", { "value" : "yes" }, "job-1" )

    def test_an_unset_time_is_null_in_both( self, engine ):
        bare = _lists( engine )[ 0 ][ -1 ]
        assert bare[ "delivered_at" ] is None and bare[ "responded_at" ] is None


class TestOneBadAnchor:

    @pytest.mark.parametrize( "name", [ "get_sender_conversation", "get_sender_conversation_by_date" ] )
    def test_a_bad_anchor_is_a_400_naming_it( self, engine, name ):
        with _routes( engine ), pytest.raises( HTTPException ) as caught:
            asyncio.run( getattr( router_module, name )( SEAT, USER_EMAIL, anchor="not a time", hours=48 ) )
        assert caught.value.status_code == 400 and caught.value.detail == "Invalid anchor timestamp format: not a time"

    @pytest.mark.parametrize( "name", [ "get_sender_conversation", "get_sender_conversation_by_date" ] )
    def test_a_z_suffixed_anchor_parses( self, engine, name ):
        with _routes( engine ):
            rows = asyncio.run( getattr( router_module, name )( SEAT, USER_EMAIL, anchor="2026-11-30T18:00:00Z", hours=48 ) )
        assert len( rows ) >= 1


class TestTheRowTakesTheZone:

    def _notif( self, created_at ):
        """Ensures: returns a stand-in notification with the given creation time."""
        fields = { name : name for name in FIELDS }
        fields.update( id="n-1", created_at=created_at, delivered_at=None, responded_at=None )
        return SimpleNamespace( **fields )

    def test_every_time_is_converted_to_the_zone_it_is_given( self ):
        when = datetime( 2026, 12, 2, 18, 0, tzinfo=timezone.utc )
        row  = router_module._notification_row( self._notif( when ), ZoneInfo( "Asia/Kolkata" ) )
        assert row[ "created_at" ] == "2026-12-02T23:30:00+05:30" == row[ "timestamp" ]
        assert row[ "time_display" ] == "23:30 IST"
        assert row[ "delivered_at" ] is None and row[ "responded_at" ] is None

    def test_an_unset_creation_time_is_null_in_all_three_fields( self ):
        row = router_module._notification_row( self._notif( None ), ZoneInfo( "UTC" ) )
        assert ( row[ "created_at" ], row[ "timestamp" ], row[ "time_display" ] ) == ( None, None, None )
