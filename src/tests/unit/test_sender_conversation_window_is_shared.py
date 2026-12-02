"""
`get_sender_conversation` and `get_sender_conversations_by_date` read one window.

Both load a sender's rows from [anchor - window_hours, anchor].
They share one anchor resolver and one window query.
These tests pin that the two methods return the same rows for the same window,
over the in-memory SQLite copy that `test_sent_messages_survive_a_reload` builds.
"""

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from cosa.rest.db.repositories.notification_repository import NotificationRepository
from tests.unit.test_sent_messages_survive_a_reload import NOW, SEAT, SEAT_ID, USER_EMAIL, USER_ID, _engine, _row, _sent


@pytest.fixture
def session():
    engine = _engine()
    with Session( engine ) as session:
        session.add_all( [
            _row( "oldest",         minutes=-120 ),
            _row( "in window",      minutes=-30 ),
            _row( "hidden",         minutes=-20, hidden=True ),
            _row( "newest",         minutes=0 ),
            _row( "an ack",          minutes=-10, kind=NotificationRepository.BROADCAST_ACK_TYPE ),
            _row( "other sender",   minutes=-5, sender="else@example.com" ),
            _sent( "send before",   minutes=-3 ),
            _sent( "send after",    minutes=30 )
        ] )
        session.commit()
        yield session


def _flat( groups ):
    return [ n.message for day in sorted( groups ) for n in groups[ day ] ]


class TestBothMethodsReadOneWindow:

    def test_the_same_rows_come_back_for_one_window( self, session ):
        repo   = NotificationRepository( session )
        single = repo.get_sender_conversation( SEAT, USER_ID, anchor=NOW, window_hours=1 )
        dated  = repo.get_sender_conversations_by_date( SEAT, USER_ID, anchor=NOW, window_hours=1, include_hidden=True, timezone_name="UTC" )
        assert [ n.message for n in single ] == [ "in window", "hidden", "newest" ]
        assert _flat( dated ) == [ n.message for n in single ]

    def test_a_default_anchor_is_the_senders_last_activity_in_both( self, session ):
        repo   = NotificationRepository( session )
        single = repo.get_sender_conversation( SEAT, USER_ID, window_hours=1 )
        dated  = repo.get_sender_conversations_by_date( SEAT, USER_ID, window_hours=1, include_hidden=True, timezone_name="UTC" )
        assert [ n.message for n in single ] == [ "in window", "hidden", "newest" ]
        assert _flat( dated ) == [ n.message for n in single ]

    def test_the_hidden_row_is_dropped_by_default_only_in_the_dated_load( self, session ):
        repo = NotificationRepository( session )
        assert "hidden" in [ n.message for n in repo.get_sender_conversation( SEAT, USER_ID, anchor=NOW, window_hours=1 ) ]
        assert "hidden" not in _flat( repo.get_sender_conversations_by_date( SEAT, USER_ID, anchor=NOW, window_hours=1, timezone_name="UTC" ) )

    def test_a_sender_with_no_rows_gets_an_empty_answer_from_both( self, session ):
        repo = NotificationRepository( session )
        assert repo.get_sender_conversation( "nobody", USER_ID ) == []
        assert repo.get_sender_conversations_by_date( "nobody", USER_ID, timezone_name="UTC" ) == {}

    def test_the_operators_last_send_moves_the_default_anchor_and_has_no_upper_bound( self, session ):
        repo  = NotificationRepository( session )
        dated = repo.get_sender_conversations_by_date(
            SEAT, USER_ID, window_hours=1, timezone_name="UTC", operator_email=USER_EMAIL, session_recipient_id=SEAT_ID )
        assert _flat( dated ) == [ "in window", "send before", "newest", "send after" ]

    def test_the_operators_sends_are_unbounded_above_an_explicit_anchor( self, session ):
        repo  = NotificationRepository( session )
        dated = repo.get_sender_conversations_by_date(
            SEAT, USER_ID, anchor=NOW - timedelta( minutes=25 ), window_hours=1, timezone_name="UTC",
            operator_email=USER_EMAIL, session_recipient_id=SEAT_ID )
        assert _flat( dated ) == [ "in window", "send before", "send after" ]
