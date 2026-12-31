"""
The approved-job card door reads what the real answer writers store, not a shape by hand.

`test_approved_jobs_doors.py` writes each stored answer by hand. This file builds every stored
answer with the producer that writes it in the running server, and hands the card to
`approved_card_state`:

- a person's answer: `_answered_by` and `_stored_response_dict` from the notifications router
- a timed-out default: `NotificationRepository.mark_expired`, over a session that returns the card
- a dismissal: the `{ source: DISMISSED_SOURCE, answered_by }` value the dismiss branch stores

A writer may rename a method word, move `answered_by`, or change the timeout source. The state word
then changes here, even while the hand-written fixtures stay green.
"""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from cosa.rest.approved_jobs import approved_card_state
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.postgres_models import Notification
from cosa.rest.routers.notifications import _answered_by, _stored_response_dict
from cosa.utils.notification_utils import DISMISSED_SOURCE

NOW       = datetime( 2026, 12, 2, 20, 0, tzinfo=timezone.utc )
RECIPIENT = uuid.UUID( "cccccccc-cccc-4ccc-8ccc-cccccccccccc" )
OTHER     = uuid.UUID( "dddddddd-dddd-4ddd-8ddd-dddddddddddd" )
EMAIL     = "person@example.com"


def _card( response_default="yes" ):
    """
    A delivered approved-job card for the test recipient, still inside its 60 seconds.

    Requires:
        - response_default is the card's default word, or None

    Ensures:
        - returns an unanswered Notification that expires one minute after the fixed test clock
    """
    return Notification( id=uuid.uuid4(), recipient_id=RECIPIENT, state="delivered", responded_at=None, created_at=NOW - timedelta( seconds=10 ),
                         response_value=None, response_default=response_default, timeout_seconds=60, payload={ "job_kind": "podcast" },
                         expires_at=NOW + timedelta( seconds=60 ) )


def _answered( card, word, user_id, account_email, x_api_key ):
    """
    Store a person's answer on the card the way the answer door stores it.

    Requires:
        - user_id is what require_api_key_or_jwt returned, as a string; x_api_key is the raw header or None

    Ensures:
        - the card is responded, and response_value is the real writer's output
    """
    card.response_value = _stored_response_dict( word, answered_by=_answered_by( user_id, account_email, x_api_key ) )
    card.state, card.responded_at = "responded", NOW + timedelta( seconds=5 )
    return card


@pytest.mark.parametrize( "user_id, account_email, x_api_key, word, expected", [
    ( str( RECIPIENT ), EMAIL, None,      "yes",     ( "waiting",  None ) ),
    ( str( OTHER ),     EMAIL, None,      "yes",     ( "refused",  "not_recipient" ) ),
    ( str( RECIPIENT ), None,  "key-123", "yes",     ( "refused",  "api_key_yes" ) ),
    ( str( RECIPIENT ), EMAIL, "key-123", "yes",     ( "refused",  "api_key_yes" ) ),
    ( str( RECIPIENT ), EMAIL, None,      "no",      ( "declined", None ) ),
    ( str( RECIPIENT ), EMAIL, None,      "neither", ( "declined", None ) ),
], ids=[ "recipient-login-yes", "other-login-yes", "api-key-yes", "both-headers-yes", "no", "neither" ] )
def test_a_person_answer_from_the_real_writer_reads_its_state_word( user_id, account_email, x_api_key, word, expected ):
    card = _answered( _card(), word, user_id, account_email, x_api_key )
    assert approved_card_state( card, NOW + timedelta( seconds=10 ) ) == expected


def _timed_out( card ):
    """
    Expire the card through the real repository writer, as the expiry sweep does.

    Requires:
        - card is a Notification still delivered

    Ensures:
        - returns the card mark_expired wrote, its default stamped as a timeout_default when it has one
    """
    repo = NotificationRepository( MagicMock() )
    repo.get_by_id = lambda notification_id: card if notification_id == card.id else None
    written = repo.mark_expired( card.id )
    assert written is card and card.state == "expired"
    return card


def test_a_timed_out_default_of_yes_waits_for_the_server_to_start_it():
    card = _timed_out( _card( "yes" ) )
    assert card.response_value == { "value": "yes", "source": "timeout_default" }
    person = { "id": str( RECIPIENT ), "email": EMAIL, "roles": [ "user" ], "is_active": True }
    assert approved_card_state( card, NOW + timedelta( seconds=61 ), max_age=900, lookup=lambda user_id: person ) == ( "waiting", None )


@pytest.mark.parametrize( "default", [ "no", None ] )
def test_a_timed_out_card_with_no_default_of_yes_reads_expired( default ):
    card = _timed_out( _card( default ) )
    assert approved_card_state( card, NOW + timedelta( seconds=61 ) ) == ( "expired", None )


def test_a_dismissed_card_reads_expired_even_with_a_default_of_yes():
    card = _card( "yes" )
    card.state          = "expired"
    card.response_value = { "source": DISMISSED_SOURCE, "answered_by": _answered_by( str( RECIPIENT ), EMAIL, None ) }
    assert approved_card_state( card, NOW + timedelta( seconds=61 ) ) == ( "expired", None )
