"""
A message the user sends to a session is still in its history after a reload.

`/api/notify` stores the send the other way round from the rest of the card. Its sender is the user,
its recipient is the session's account and its job_id is the card's suffix.
These tests run the real repository queries and history routes over an in-memory SQLite copy.
"""

import asyncio
import os
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import JSON, Column, MetaData, String, Table, create_engine
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Session
from sqlalchemy.schema import CheckConstraint, ForeignKeyConstraint

_src_path = os.path.join( os.environ.get( "LUPIN_ROOT", os.getcwd() ), "src" )
if _src_path not in sys.path:
    sys.path.insert( 0, _src_path )

from cosa.rest import user_service
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.postgres_models import Notification
from cosa.rest.routers import notifications as router_module

USER_EMAIL = "rick@example.com"
SEAT_EMAIL = "claude.code@lupin.deepily.ai"
SEAT       = f"{SEAT_EMAIL}#abc12345"
USER_ID    = uuid.UUID( "11111111-1111-1111-1111-111111111111" )
SEAT_ID    = uuid.UUID( "22222222-2222-2222-2222-222222222222" )
ACCOUNTS   = { USER_EMAIL : USER_ID, SEAT_EMAIL : SEAT_ID }
NOW        = datetime( 2026, 11, 30, 18, 0, tzinfo=timezone.utc )


def _engine():
    """An in-memory copy of `notifications` without the Postgres-only parts."""
    engine = create_engine( "sqlite://" )
    table  = Notification.__table__.to_metadata( MetaData() )

    for constraint in list( table.constraints ):
        if isinstance( constraint, ( CheckConstraint, ForeignKeyConstraint ) ): table.constraints.discard( constraint )
    for column in table.columns:
        column.foreign_keys = set()
        if isinstance( column.type, JSONB ): column.type = JSON()
        # A UUID column gets numeric affinity in SQLite, which turns an all-digit id into a float.
        if isinstance( column.type, UUID ):  column.type = String( 36 )
        column.server_default = None

    table.create( engine )
    # Only the two `users` columns the sender list joins on.
    users = Table( "users", MetaData(), Column( "id", String( 36 ), primary_key=True ), Column( "email", String( 255 ) ) )
    users.create( engine )
    with engine.begin() as connection:
        connection.execute( users.insert(), [ { "id" : account.hex, "email" : email } for email, account in ACCOUNTS.items() ] )
    return engine


def _row( message, *, minutes, sender=SEAT, recipient=USER_ID, job_id=None, kind="task", state="delivered", hidden=False ):
    return Notification(
        id=uuid.uuid4(), sender_id=sender, recipient_id=recipient, message=message, type=kind, priority="medium",
        job_id=job_id, state=state, is_hidden=hidden, response_requested=False, direction="ai_to_human",
        created_at=NOW + timedelta( minutes=minutes )
    )


def _sent( message, *, minutes, **over ):
    """A row as `/api/notify` stores the user's send."""
    fields = dict( sender=USER_EMAIL, recipient=SEAT_ID, job_id="abc12345", kind="user_initiated_message" )
    fields.update( over )
    return _row( message, minutes=minutes, **fields )


@pytest.fixture
def engine():
    engine = _engine()
    with Session( engine ) as session:
        session.add_all( [
            _row( "from the seat",           minutes=0 ),
            _sent( "my first send",          minutes=-5 ),
            _sent( "sent after the seat",    minutes=5 ),
            _sent( "to another session",     minutes=1, job_id="ffff0000" ),
            _sent( "to another project",     minutes=1, recipient=uuid.uuid4() ),
            _sent( "from another user",      minutes=1, sender="else@example.com" ),
            _sent( "older than the window",  minutes=-60 * 24 * 30 )
        ] )
        session.commit()
    return engine


def _by_date( session, **over ):
    args = dict( sender_id=SEAT, recipient_id=USER_ID, anchor=NOW, window_hours=48, timezone_name="UTC",
                 operator_email=USER_EMAIL, session_recipient_id=SEAT_ID )
    args.update( over )
    groups = NotificationRepository( session ).get_sender_conversations_by_date( **args )
    return [ n.message for rows in groups.values() for n in rows ]


def _all_messages( session, *, visible=False ):
    rows = session.query( Notification ).all()
    return sorted( n.message for n in rows if not ( visible and n.is_hidden ) )


class TestTheHistoryLoad:

    def test_the_users_sends_are_in_the_cards_history_in_time_order_each_once( self, engine ):
        with Session( engine ) as session:
            assert _by_date( session ) == [ "my first send", "from the seat", "sent after the seat" ]

    def test_without_the_session_account_only_the_seats_rows_come_back( self, engine ):
        with Session( engine ) as session:
            assert _by_date( session, session_recipient_id=None ) == [ "from the seat" ]
            assert _by_date( session, operator_email=None )       == [ "from the seat" ]

    def test_a_card_with_no_suffix_takes_no_sends( self, engine ):
        with Session( engine ) as session:
            session.add( _row( "plain card", minutes=0, sender=SEAT_EMAIL ) )
            session.flush()
            assert _by_date( session, sender_id=SEAT_EMAIL ) == [ "plain card" ]

    def test_a_hidden_send_stays_hidden_unless_asked_for( self, engine ):
        with Session( engine ) as session:
            session.add( _sent( "hidden send", minutes=2, hidden=True ) )
            session.flush()
            assert "hidden send" not in _by_date( session )
            assert "hidden send" in _by_date( session, include_hidden=True )


class TestRemovingAConversation:

    def test_deleting_the_card_deletes_the_sends_to_it_and_nothing_else( self, engine ):
        with Session( engine ) as session:
            count = NotificationRepository( session ).delete_by_sender( SEAT, USER_ID, operator_email=USER_EMAIL, session_recipient_id=SEAT_ID )
            assert count == 4
            assert _all_messages( session ) == [ "from another user", "to another project", "to another session" ]

    def test_hiding_a_day_hides_that_days_sends_too( self, engine ):
        with Session( engine ) as session:
            count = NotificationRepository( session ).soft_delete_by_date(
                SEAT, USER_ID, "2026-11-30", timezone_name="UTC", operator_email=USER_EMAIL, session_recipient_id=SEAT_ID )
            assert count == 3
            assert "sent after the seat" not in _all_messages( session, visible=True )
            assert "older than the window" in _all_messages( session, visible=True )

    def test_a_bulk_delete_takes_the_users_own_sends( self, engine ):
        with Session( engine ) as session:
            NotificationRepository( session ).bulk_delete_by_user( USER_EMAIL, USER_ID )
            assert _all_messages( session ) == [ "from another user" ]

    def test_the_not_mine_bulk_delete_leaves_the_sends( self, engine ):
        with Session( engine ) as session:
            session.add( _row( "someone elses job", minutes=0, job_id="job-9" ) )
            session.flush()
            NotificationRepository( session ).bulk_delete_by_user( USER_EMAIL, USER_ID, exclude_job_ids=[ "job-1" ] )
            left = _all_messages( session )
            assert "someone elses job" not in left
            assert "my first send" in left


@contextmanager
def _routes( engine ):
    """The history routes over the SQLite copy, with the two accounts resolvable by email."""
    @contextmanager
    def get_db():
        with Session( engine ) as session:
            yield session
            session.commit()

    def lookup( email ):
        return { "id" : str( ACCOUNTS[ email ] ) } if email in ACCOUNTS else None

    with patch.object( router_module, "get_db", get_db ), patch.object( user_service, "get_user_by_email", lookup ), \
         patch( "cosa.config.configuration_manager.ConfigurationManager" ), \
         patch.object( router_module, "get_app_timezone", lambda config_mgr: "UTC" ), \
         patch.object( router_module, "get_app_zone", lambda config_mgr: ZoneInfo( "UTC" ) ):
        yield


def _load( sender_id=SEAT ):
    groups = asyncio.run( router_module.get_sender_conversation_by_date(
        sender_id, USER_EMAIL, hours=48, anchor=NOW.isoformat(), include_hidden=False ) )
    return [ row for rows in groups.values() for row in rows ]


class TestTheHistoryRoute:

    def test_a_send_comes_back_on_the_seats_card_marked_as_the_users_own( self, engine ):
        with _routes( engine ):
            rows = { r[ "message" ] : r for r in _load() }
        assert rows[ "my first send" ][ "sender_id" ] == SEAT
        assert rows[ "my first send" ][ "operator_sent" ] is True
        assert rows[ "my first send" ][ "not_delivered" ] is False
        assert "operator_sent" not in rows[ "from the seat" ]

    def test_a_send_nobody_received_comes_back_marked( self, engine ):
        with Session( engine ) as session:
            session.add( _sent( "nobody heard", minutes=3, state="created" ) )
            session.commit()
        with _routes( engine ):
            rows = { r[ "message" ] : r for r in _load() }
        assert rows[ "nobody heard" ][ "not_delivered" ] is True

    def test_a_card_whose_account_is_unknown_still_loads( self, engine ):
        with Session( engine ) as session:
            session.add( _row( "stranger", minutes=0, sender="x@nowhere#1234" ) )
            session.commit()
        with _routes( engine ):
            assert [ r[ "message" ] for r in _load( "x@nowhere#1234" ) ] == [ "stranger" ]

    def test_hiding_a_day_through_the_route_hides_the_sends( self, engine ):
        with _routes( engine ):
            asyncio.run( router_module.soft_delete_by_date( SEAT, USER_EMAIL, "2026-11-30" ) )
            assert _load() == []

    def test_deleting_the_card_through_the_route_deletes_the_sends( self, engine ):
        with _routes( engine ):
            result = asyncio.run( router_module.delete_sender_conversation( SEAT, USER_EMAIL, Mock( **{ "get_user_notifications.return_value": [] } ) ) )
        assert result[ "deleted_count" ] == 4


QUIET = f"{SEAT_EMAIL}#bbbb2222"


def _senders( session, **over ):
    args = dict( operator_email=USER_EMAIL )
    args.update( over )
    return NotificationRepository( session ).get_sender_last_activities_visible( USER_ID, **args )


class TestASessionThatNeverSentARow:
    """A send to a session with no row of its own still gets a card, and the card holds the send."""

    @pytest.fixture
    def quiet( self ):
        engine = _engine()
        with Session( engine ) as session:
            session.add_all( [ _row( "from the seat", minutes=0 ), _sent( "to the quiet seat", minutes=9, job_id="bbbb2222" ) ] )
            session.commit()
        return engine

    def test_it_is_listed_newest_first_with_nothing_new( self, quiet ):
        with Session( quiet ) as session:
            listed = _senders( session )
        assert [ ( e[ "sender_id" ], e[ "count" ], e[ "new_count" ] ) for e in listed ] == [ ( QUIET, 1, 0 ), ( SEAT, 1, 0 ) ]

    def test_its_history_holds_the_send_with_and_without_an_anchor( self, quiet ):
        with Session( quiet ) as session:
            assert _by_date( session, sender_id=QUIET ) == [ "to the quiet seat" ]
            assert _by_date( session, sender_id=QUIET, anchor=None ) == [ "to the quiet seat" ]

    def test_a_listed_session_gains_the_sends_and_their_time( self, quiet ):
        with Session( quiet ) as session:
            session.add( _sent( "to the seat", minutes=20 ) )
            session.flush()
            first = _senders( session )[ 0 ]
        assert ( first[ "sender_id" ], first[ "count" ], first[ "new_count" ] ) == ( SEAT, 2, 0 )
        assert first[ "last_activity" ].minute == 20

    def test_a_hidden_send_lists_nothing_unless_asked_for( self, quiet ):
        with Session( quiet ) as session:
            session.query( Notification ).filter( Notification.job_id == "bbbb2222" ).update( { "is_hidden" : True } )
            assert [ e[ "sender_id" ] for e in _senders( session ) ] == [ SEAT ]
            assert QUIET in [ e[ "sender_id" ] for e in _senders( session, include_hidden=True ) ]

    def test_a_reaped_session_is_not_brought_back( self, quiet ):
        with Session( quiet ) as session:
            session.add( _row( "reaped", minutes=10, sender=QUIET, kind="session_reaped" ) )
            session.flush()
            assert [ e[ "sender_id" ] for e in _senders( session ) ] == [ SEAT ]

    def test_the_not_mine_filter_and_a_call_with_no_user_leave_sends_out( self, quiet ):
        with Session( quiet ) as session:
            assert _senders( session, exclude_job_ids=[] ) == []
            assert [ e[ "sender_id" ] for e in _senders( session, operator_email=None ) ] == [ SEAT ]

    def test_the_route_lists_the_card( self, quiet ):
        with _routes( quiet ):
            listed = router_module._visible_senders_sync( USER_EMAIL, None, False, False )
        assert QUIET in [ e[ "sender_id" ] for e in listed ]
