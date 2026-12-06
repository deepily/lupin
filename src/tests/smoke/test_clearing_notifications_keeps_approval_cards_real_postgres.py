"""
Clearing a conversation, or all notifications, hides an approval card and keeps its row.

An un-park card and an approved-job card are read back by id after they are answered. The task store reads
the un-park card when a manager cites it, and the start door reads the approved-job card. Both refuse with
"No card with that id exists" when the row is gone. On 5 Dec 2026 a cleared conversation deleted six
un-park cards, two of them answered yes, and every un-park they allowed was refused.
Only a real Postgres can say the JSON key test treats a card with no payload as an ordinary row.

Venue: `:7999`. It creates and drops its own throwaway database, and writes nothing that outlives it.
It needs no monopoly, runs in seconds, and skips when Postgres is unreachable.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import tests.helpers.template_database as td
from cosa.rest.approved_jobs import APPROVED_CARD_KIND
from cosa.rest.db.auto_migrate import build_alembic_config
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.postgres_models import Notification, User
from cosa.rest.task_promotion_gate import UNPARK_ASK_KIND

_THROWAWAY_DB = f"clearing_keeps_cards_{os.getpid()}"
NOW           = datetime.now( timezone.utc ).replace( microsecond=0 )
ASKER         = "claude.code@lupin.deepily.ai#37b0ca27"


@pytest.fixture( scope="module" )
def sessions():
    """
    A throwaway database at alembic head; yields a sessionmaker, then drops the database.

    Ensures:
        - skips the module when Postgres is unreachable
    """
    server_url = make_url( td.clone_server_url() )
    server     = server_url.render_as_string( hide_password=False )
    try:
        td.drop_database( server, _THROWAWAY_DB )
        td.create_from_template( server, _THROWAWAY_DB )
    except OperationalError as error:
        pytest.skip( f"Postgres unreachable, skipping the card-keeping check: {error}" )
    url = server_url.set( database=_THROWAWAY_DB ).render_as_string( hide_password=False )
    try:
        command.upgrade( build_alembic_config( database_url=url ), "head" )
    except BaseException:
        td.drop_database( server, _THROWAWAY_DB )
        raise
    engine = create_engine( url )
    try:
        yield sessionmaker( bind=engine )
    finally:
        engine.dispose()
        maintenance = create_engine( server_url, isolation_level="AUTOCOMMIT" )
        with maintenance.connect() as connection:
            connection.execute( text( td.terminate_sessions_sql( td.uses_template() ) ), { "n": _THROWAWAY_DB } )
            connection.execute( text( f'DROP DATABASE IF EXISTS "{_THROWAWAY_DB}"' ) )
        maintenance.dispose()


def _operator( session ):
    """Add one person and return their id and email."""
    email = f"op-{uuid.uuid4().hex[ :8 ]}@example.com"
    user  = User( id=uuid.uuid4(), email=email, password_hash="x", email_verified=True,
                  is_active=True, is_protected=False, roles=[ "user" ], created_at=NOW )
    session.add( user )
    return user.id, email


def _row( session, recipient, label, payload=None ):
    """Add one notification from ASKER to the recipient and return its id."""
    row = Notification( id=uuid.uuid4(), sender_id=ASKER, recipient_id=recipient, message=label, type="custom",
                        priority="high", response_requested=payload is not None, state="responded",
                        created_at=NOW - timedelta( seconds=60 ), payload=payload )
    session.add( row )
    return row.id


def _plant( sessions ):
    """
    Plant an operator's un-park card, approved-job card, plain row and other-kind row.

    Ensures:
        - returns the operator's id and email, and the row ids by name
    """
    with sessions() as session:
        operator, email = _operator( session )
        session.flush()
        rows = {
            "unpark"   : _row( session, operator, "un-park?", { "kind": UNPARK_ASK_KIND, "task_id": str( uuid.uuid4() ), "move": "parked->queued" } ),
            "approved" : _row( session, operator, "start?", { "kind": APPROVED_CARD_KIND, "job_kind": "podcast" } ),
            "plain"    : _row( session, operator, "progress" ),
            "other"    : _row( session, operator, "ack", { "kind": "broadcast_ack" } ),
        }
        session.commit()
    return operator, email, rows


def _state( sessions, rows ):
    """Name each planted row as kept-and-hidden, kept-and-shown or gone."""
    with sessions() as session:
        repo = NotificationRepository( session )
        out  = {}
        for name, row_id in rows.items():
            row = repo.get_by_id( row_id )
            out[ name ] = "gone" if row is None else ( "hidden" if row.is_hidden else "shown" )
    return out


def test_clearing_a_conversation_hides_the_approval_cards_and_deletes_the_rest( sessions ):
    operator, _, rows = _plant( sessions )
    with sessions() as session:
        removed = NotificationRepository( session ).delete_by_sender( ASKER, operator )
        session.commit()
    assert _state( sessions, rows ) == { "unpark": "hidden", "approved": "hidden", "plain": "gone", "other": "gone" }
    assert removed == 4, "the count is every row taken out of the conversation, hidden or deleted"


def test_clearing_all_notifications_hides_the_approval_cards_and_deletes_the_rest( sessions ):
    operator, email, rows = _plant( sessions )
    with sessions() as session:
        removed = NotificationRepository( session ).bulk_delete_by_user( email, operator )
        session.commit()
    assert _state( sessions, rows ) == { "unpark": "hidden", "approved": "hidden", "plain": "gone", "other": "gone" }
    assert removed == 4


def test_a_live_card_hidden_by_a_clear_no_longer_blocks_a_new_ask( sessions ):
    with sessions() as session:
        operator, _ = _operator( session )
        session.flush()
        task_id = uuid.uuid4()
        card    = Notification( id=uuid.uuid4(), sender_id=ASKER, recipient_id=operator, message="un-park?", type="custom",
                                priority="high", response_requested=True, state="delivered",
                                created_at=NOW - timedelta( seconds=60 ), expires_at=NOW + timedelta( seconds=540 ),
                                payload={ "kind": UNPARK_ASK_KIND, "task_id": str( task_id ), "move": "parked->queued" } )
        session.add( card )
        session.commit()
        card_id = card.id
    parked_since = NOW - timedelta( hours=1 )
    with sessions() as session:
        before = NotificationRepository( session ).find_live_unpark_card( task_id, parked_since, NOW )
        assert before is not None and before.id == card_id, "the live card blocks a second ask before the clear"
        NotificationRepository( session ).delete_by_sender( ASKER, operator )
        session.commit()
    with sessions() as session:
        repo = NotificationRepository( session )
        assert repo.find_live_unpark_card( task_id, parked_since, NOW ) is None, "a card the operator cannot see does not block a new ask"
        assert repo.get_by_id( card_id ) is not None, "its id still resolves"
