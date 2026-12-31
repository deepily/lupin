"""
Both notification deletes clear the in-memory queue and the database.

The defect was that each delete cleared one store. Deleting one notification removed it from
the in-memory queue only. Deleting a conversation removed the stored rows only. The list
endpoint reads the queue and the conversation endpoint reads the database. So after either
delete, one of the two listings still showed what the user had deleted.

These tests run the real router over a real NotificationFifoQueue and check two things:
  1. deleting one notification takes it out of the queue, and asks the repository to delete
     the stored row for the caller as recipient. The queue item of another user, or of
     nobody, stays where it is and the answer is 404.
  2. deleting a conversation deletes the stored rows, and takes that sender's items for that
     user out of the queue, leaving other senders and other users alone

The file is eligible for the dev server venue: no server, no network, no persistent state.
The credential validators, the user lookup and the database seam are mocked. The queue is real.
"""

import uuid
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import cosa.rest.routers.notifications as N
from cosa.rest.notification_fifo_queue import NotificationFifoQueue, NotificationItem

OWNER_UID   = "11111111-1111-1111-1111-111111111111"
OWNER_EMAIL = "owner@example.com"
OTHER_UID   = "22222222-2222-2222-2222-222222222222"
SENDER      = "claude.code@lupin.deepily.ai#aaaa1111"
OTHER_SENDER = "claude.code@lupin.deepily.ai#bbbb2222"
JWT_HEADERS = { "Authorization": "Bearer header.payload.signature" }

FIRST_ID  = "aaaaaaaa-0000-0000-0000-000000000001"
SECOND_ID = "aaaaaaaa-0000-0000-0000-000000000002"
THIRD_ID  = "aaaaaaaa-0000-0000-0000-000000000003"
FOURTH_ID = "aaaaaaaa-0000-0000-0000-000000000004"


@pytest.fixture
def door():
    """
    Build the real router over a real queue, with the database seam mocked.

    The login token authenticates as OWNER_UID.

    Ensures:
        - the queue holds four items: two from the first sender to the owner, one from the
          second sender to the owner, and one from the first sender to another user
        - yields Mock( client, queue, repo ); queue.queue_dict is keyed by notification id
    """
    with patch( "cosa.rest.notification_fifo_queue.InputAndOutputTable" ):
        queue = NotificationFifoQueue( websocket_mgr=None, emit_enabled=False )
    queue.push( NotificationItem( "first",  user_id=OWNER_UID, id=FIRST_ID,  sender_id=SENDER ) )
    queue.push( NotificationItem( "second", user_id=OWNER_UID, id=SECOND_ID, sender_id=SENDER ) )
    queue.push( NotificationItem( "third",  user_id=OWNER_UID, id=THIRD_ID,  sender_id=OTHER_SENDER ) )
    queue.push( NotificationItem( "fourth", user_id=OTHER_UID, id=FOURTH_ID, sender_id=SENDER ) )

    repo = Mock()
    repo.delete_one_for_recipient.return_value = 1
    repo.delete_by_sender.return_value         = 2

    get_db = MagicMock()
    get_db.return_value.__enter__.return_value = Mock()

    app = FastAPI()
    app.include_router( N.router )
    app.dependency_overrides[ N.get_notification_queue ] = lambda: queue

    with ExitStack() as stack:
        stack.enter_context( patch.object( N, "get_db", get_db ) )
        stack.enter_context( patch.object( N, "NotificationRepository", Mock( return_value=repo ) ) )
        stack.enter_context( patch( "cosa.rest.user_service.get_user_by_email", Mock( return_value={ "id": OWNER_UID } ) ) )
        stack.enter_context( patch( "cosa.rest.user_service.get_user_by_id", Mock( return_value={ "id": OWNER_UID, "email": OWNER_EMAIL } ) ) )
        stack.enter_context( patch( "cosa.rest.auth.verify_token", new=AsyncMock( return_value={ "uid": OWNER_UID } ) ) )
        stack.enter_context( patch( "builtins.print" ) )
        client = stack.enter_context( TestClient( app, raise_server_exceptions=False ) )
        yield Mock( client=client, queue=queue, repo=repo )


# ---------------------------------------------------------------------------
# 1. Deleting one notification
# ---------------------------------------------------------------------------

def test_deleting_one_notification_clears_the_queue_and_the_database( door ):
    r = door.client.delete( f"/api/notifications/{FIRST_ID}", headers=JWT_HEADERS )

    assert r.status_code == 200, r.text
    assert set( door.queue.queue_dict ) == { SECOND_ID, THIRD_ID, FOURTH_ID }
    door.repo.delete_one_for_recipient.assert_called_once_with( uuid.UUID( FIRST_ID ), uuid.UUID( OWNER_UID ) )


def test_a_notification_held_only_in_the_database_is_still_deleted( door ):
    stored_only = "aaaaaaaa-0000-0000-0000-000000000009"

    r = door.client.delete( f"/api/notifications/{stored_only}", headers=JWT_HEADERS )

    assert r.status_code == 200, r.text
    assert len( door.queue.queue_dict ) == 4
    door.repo.delete_one_for_recipient.assert_called_once_with( uuid.UUID( stored_only ), uuid.UUID( OWNER_UID ) )


def test_a_notification_in_neither_store_is_404( door ):
    door.repo.delete_one_for_recipient.return_value = 0

    r = door.client.delete( "/api/notifications/aaaaaaaa-0000-0000-0000-000000000009", headers=JWT_HEADERS )

    assert r.status_code == 404, r.text
    assert len( door.queue.queue_dict ) == 4


def test_an_id_that_is_not_a_uuid_never_reaches_the_database( door ):
    door.queue.push( NotificationItem( "unstored", user_id=OWNER_UID, id="not-a-uuid", sender_id=SENDER ) )

    r = door.client.delete( "/api/notifications/not-a-uuid", headers=JWT_HEADERS )

    assert r.status_code == 200, r.text
    assert "not-a-uuid" not in door.queue.queue_dict
    door.repo.delete_one_for_recipient.assert_not_called()


def test_a_stranger_cannot_delete_another_users_queue_item( door ):
    door.repo.delete_one_for_recipient.return_value = 0

    r = door.client.delete( f"/api/notifications/{FOURTH_ID}", headers=JWT_HEADERS )

    assert r.status_code == 404, r.text
    assert set( door.queue.queue_dict ) == { FIRST_ID, SECOND_ID, THIRD_ID, FOURTH_ID }


def test_a_queue_item_addressed_to_nobody_is_not_deleted( door ):
    door.queue.push( NotificationItem( "broadcast", user_id=None, id="broadcast-item", sender_id=SENDER ) )

    r = door.client.delete( "/api/notifications/broadcast-item", headers=JWT_HEADERS )

    assert r.status_code == 404, r.text
    assert "broadcast-item" in door.queue.queue_dict


# ---------------------------------------------------------------------------
# 2. Deleting a conversation
# ---------------------------------------------------------------------------

def test_deleting_a_conversation_clears_the_database_and_the_queue( door ):
    r = door.client.delete( f"/api/notifications/conversation/{SENDER.replace( '#', '%23' )}/{OWNER_EMAIL}", headers=JWT_HEADERS )

    assert r.status_code == 200, r.text
    assert r.json()[ "deleted_count" ] == 2
    door.repo.delete_by_sender.assert_called_once()
    assert door.repo.delete_by_sender.call_args.kwargs[ "sender_id" ] == SENDER
    # The other sender's item and the other user's item stay; both of this sender's items for this user go.
    assert set( door.queue.queue_dict ) == { THIRD_ID, FOURTH_ID }
