"""
E2E: a sent message is in the session's history exactly once after a page reload.

Both clients, both send boxes. The sender card's box sends to a session that already has a card. The
fleet map pop-up sends to a seat with no card, so the card comes from the send alone. The send and the
history reads are not stubbed. A real listener socket takes the message. Only the map read is stubbed.

Venue: the scheduled :8000 E2E UI suite.
"""

import uuid

import pytest
import requests
from sqlalchemy import text

from .conftest import BASE_URL
from .test_fleet_map_message_a_blocked_manager import _button, _listen, _messages, _two_blocked_managers
from .test_fleet_map_overlay_in_both_clients import CLIENTS, MANAGER_ID, PAINT_MS, _open

SESSION_ACCOUNT = "claude.code@lupin.deepily.ai"
# Time given to a second copy to arrive after the first one is on the page.
SETTLE_MS       = 3000


@pytest.fixture
def job():
    """
    A fresh 8-character session key, whose rows are removed afterwards.

    Requires:
        - the test process engine points at lupin_db_test

    Ensures:
        - no notification row with this job_id or sender suffix is left behind
        - a stored send is filed under the session's protected account, which the per-test cleanup
          keeps, so without this it would become a card in later tests
    """
    key = uuid.uuid4().hex[ :8 ]
    yield key

    from cosa.rest.db import database as db_module

    assert "lupin_db_test" in str( db_module.engine.url ), f"SAFETY: not the test database: {db_module.engine.url}"
    with db_module.engine.begin() as conn:
        conn.execute(
            text( "DELETE FROM notifications WHERE job_id = :key OR sender_id = :card" ),
            { "key": key, "card": f"{SESSION_ACCOUNT}#{key}" },
        )


def _give_the_session_a_card( page, card_id, email ):
    """Store one message from the session to the user, so the page has a card to send from."""
    token = page.evaluate( "() => window.localStorage.getItem( 'lupin_access_token' )" )
    reply = requests.post(
        f"{BASE_URL}/api/notify",
        params  = { "message": "ready for orders", "type": "task", "priority": "low", "target_user": email, "sender_id": card_id },
        headers = { "Authorization": f"Bearer {token}" },
        timeout = 10,
    )
    assert reply.status_code == 200, f"seeding the card answered {reply.status_code}: {reply.text[ :200 ]}"


def _entries( page, card_id, words ):
    """The history entries on the session's card that hold `words`."""
    return page.locator( f".sender-card[data-sender-id='{card_id}'] .sender-card-dates .sender-message" ).filter( has_text=words )


def _assert_there_exactly_once( page, card_id, words ):
    """
    Check one entry is on the card.

    Ensures:
        - the card holds one entry with `words`, drawn as sent by the user and as delivered
        - no other card on the page holds it
    """
    entry = _entries( page, card_id, words )
    entry.first.wait_for( state="attached", timeout=PAINT_MS )
    page.wait_for_load_state( "networkidle" )
    page.wait_for_timeout( SETTLE_MS )
    assert entry.count() == 1, f"the card holds {entry.count()} copies"
    assert page.locator( ".sender-message" ).filter( has_text=words ).count() == 1, "a second copy is outside the card"
    assert "outgoing" in entry.get_attribute( "class" ).split()
    assert entry.locator( ".not-delivered-badge" ).count() == 0


def _send_and_check( page, socket, words, press_send ):
    """
    Send and check delivery.

    Press send, and check the server stored the message and the listener got it.

    Ensures:
        - returns the stored row's id from the send's own response
    """
    with page.expect_response( lambda r: "type=user_initiated_message" in r.url, timeout=PAINT_MS ) as sent:
        press_send()
    body = sent.value.json()
    assert body[ "delivery_path" ] == "cc-listener", f"the send answered {body}"
    assert body[ "notification_id" ], f"the send named no stored row: {body}"
    assert [ n[ "message" ] for n in _messages( socket, 8 ) ] == [ words ]
    return body[ "notification_id" ]


def _reload_and_check( page, client, card_id, words, stored_id ):
    """Reload, and check the message is back exactly once, under the stored row's id where drawn."""
    _assert_there_exactly_once( page, card_id, words )
    page.reload()
    _assert_there_exactly_once( page, card_id, words )
    # Only the multiplexer writes the entry's id into the page.
    if client == "multiplexer":
        assert _entries( page, card_id, words ).get_attribute( "data-id-hash" ) == stored_id


@pytest.mark.parametrize( "client", list( CLIENTS ) )
def test_a_send_from_the_sender_card_is_there_once_after_a_reload( logged_in_page, test_user_credentials, job, client ):
    page    = logged_in_page
    card_id = f"{SESSION_ACCOUNT}#{job}"
    words   = f"card send receipt {uuid.uuid4().hex[ :12 ]}"
    _give_the_session_a_card( page, card_id, test_user_credentials[ "email" ] )
    with _listen( job ) as socket:
        page.goto( f"{BASE_URL}{CLIENTS[ client ]}" )
        row = page.locator( f".cc-voice-input[data-sender-id='{card_id}']" )
        row.locator( ".cc-session-msg-input" ).fill( words, timeout=PAINT_MS )
        # The page has to finish its boot load, or the send button may not be wired yet.
        page.wait_for_load_state( "networkidle" )
        stored_id = _send_and_check( page, socket, words, lambda: row.locator( ".cc-session-send" ).click( timeout=PAINT_MS ) )
    _reload_and_check( page, client, card_id, words, stored_id )


@pytest.mark.parametrize( "client", list( CLIENTS ) )
def test_a_pop_up_send_to_a_seat_with_no_card_is_there_once_after_a_reload( logged_in_page, job, client ):
    page    = logged_in_page
    card_id = f"{SESSION_ACCOUNT}#{job}"
    words   = f"pop-up send receipt {uuid.uuid4().hex[ :12 ]}"
    with _listen( job ) as socket:
        _open( page, CLIENTS[ client ], body=_two_blocked_managers( job, uuid.uuid4().hex[ :8 ] ) )
        assert page.locator( f".sender-card[data-sender-id='{card_id}']" ).count() == 0, "the seat already has a card"
        _button( page, MANAGER_ID ).click( timeout=PAINT_MS )
        page.get_by_test_id( "fleet-map-message-text" ).fill( words )
        stored_id = _send_and_check( page, socket, words, lambda: page.get_by_test_id( "fleet-map-message-send-btn" ).click( timeout=PAINT_MS ) )
        page.get_by_test_id( "fleet-map-message-popup" ).wait_for( state="detached", timeout=PAINT_MS )
    _reload_and_check( page, client, card_id, words, stored_id )
