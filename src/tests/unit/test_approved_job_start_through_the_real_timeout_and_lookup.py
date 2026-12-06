"""
The start function, driven through the real timeout writer and the real recipient lookup.

`test_approved_job_start.py` expires a card by letting its clock pass. It hands the judge a user dict
written by hand. This file expires the card with `NotificationRepository.mark_expired`, as the sweep
does. It leaves the lookup at its default, so `user_service.get_user_by_id` maps a real `User` row.
Only the user table is replaced, by a repository that returns the row. The lookup may rename `roles`.
Then a service account could start a job on silence, and these tests turn red.
"""

import uuid
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import MagicMock

from cosa.rest import user_service
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.postgres_models import User
from tests.unit.test_approved_job_start import MADE_AT, RECIPIENT, _card, _spent, world  # noqa: F401  (world is a fixture)

LATER = MADE_AT + timedelta( seconds=61 )


def _expire( card ):
    """
    Expire the card through the real repository writer, as the expiry sweep does.

    Ensures:
        - the card is expired and its default of yes is stamped as a timeout_default answer
    """
    repo           = NotificationRepository( MagicMock() )
    repo.get_by_id = lambda notification_id: card if notification_id == card.id else None
    assert repo.mark_expired( card.id ) is card
    assert card.response_value == { "value": "yes", "source": "timeout_default" }
    return card


def _users( monkeypatch, roles, is_active=True ):
    """
    Serve one real User row with the given roles to `get_user_by_id`, and nothing else.

    Ensures:
        - the lookup reads the recipient's row; any other id reads as no user
    """
    row = User( id=RECIPIENT, email="account@example.com", password_hash="x", roles=roles, email_verified=True, is_active=is_active )

    class _Repo:
        def __init__( self, session ): pass
        def get_by_id( self, user_id ): return row if user_id == RECIPIENT else None

    @contextmanager
    def no_db(): yield None
    monkeypatch.setattr( user_service, "UserRepository", _Repo )
    monkeypatch.setattr( user_service, "get_db", no_db )


def _start( world, card ):
    """Start the card with the default lookup, so the real `get_user_by_id` runs."""
    from cosa.rest import approved_jobs as aj
    return aj.start_approved_card( card.id, now=LATER, flow_getter=lambda: world[ "flow" ] )


def test_a_swept_card_to_a_service_account_starts_nothing_and_writes_nothing( world, monkeypatch ):
    _users( monkeypatch, [ "service_account" ] )
    card    = _expire( _card( world ) )
    outcome = _start( world, card )
    assert ( outcome[ "started" ], outcome[ "code" ] ) == ( False, "timeout_needs_person" )
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


def test_a_swept_card_to_a_person_starts_one_job_as_that_account( world, monkeypatch ):
    _users( monkeypatch, [ "user" ] )
    card    = _expire( _card( world ) )
    outcome = _start( world, card )
    assert outcome[ "started" ] is True
    [ call ] = world[ "flow" ].calls
    assert ( call[ "user_id" ], call[ "user_email" ] ) == ( str( RECIPIENT ), "account@example.com" )
    [ row ] = _spent( world )
    assert row.started_by == f"timeout:{RECIPIENT}"


def test_a_swept_card_to_a_deactivated_person_starts_nothing_and_writes_nothing( world, monkeypatch ):
    _users( monkeypatch, [ "user" ], is_active=False )
    card    = _expire( _card( world ) )
    outcome = _start( world, card )
    assert ( outcome[ "started" ], outcome[ "code" ] ) == ( False, "recipient_inactive" )
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


def test_a_swept_card_whose_recipient_has_no_row_starts_nothing_and_writes_nothing( world, monkeypatch ):
    _users( monkeypatch, [ "user" ] )
    card              = _expire( _card( world ) )
    card.recipient_id = uuid.UUID( "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee" )
    outcome           = _start( world, card )
    assert ( outcome[ "started" ], outcome[ "code" ] ) == ( False, "no_recipient" )
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]
