"""
E2E UI: an answered multiplexer ask shows its reply on the sender card at once.

Real wire path, nothing injected. The ask is a response-required POST /api/notify to the
logged-in user. The answer goes through the server, which broadcasts it back.

Venue: :8000, scheduled, through /api/v2/submit. It registers a user and persists
notifications. It serves the built bundle, so build the multiplexer before the run.
"""

from __future__ import annotations

import requests
from playwright.sync_api import expect

from .conftest import BASE_URL
from .test_multiplexer_ask_survives_audio_reconnect import _open_multiplexer, _wait_ask_rendered
from .test_multiplexer_expired_ask_stays_on_the_sender_card import _raise_short_ask, _sender_bubble


BUBBLE_WAIT_MS = 15000


def _expect_prompt_and_reply( page, nid, reply_text ):
    """Ensures: the card holds the prompt and the reply, and the reply is not expired."""
    reply = _sender_bubble( page, f"{ nid }-response" )
    expect( reply ).to_contain_text( reply_text, timeout=BUBBLE_WAIT_MS )
    expect( _sender_bubble( page, nid ) ).to_contain_text( "[E2E-EXPIRY]" )
    expect( page.locator( f'.sender-message.expired-response[data-id-hash="{ nid }-response"]' ) ).to_have_count( 0 )


class TestMultiplexerAnsweredAskShowsOnTheSenderCard:

    def test_an_answer_sent_from_the_card_shows_without_a_reload( self, logged_in_page, test_user_credentials ):
        page = logged_in_page
        _open_multiplexer( page )
        resp, nid = _raise_short_ask( page, test_user_credentials[ "email" ], "open_ended" )
        try:
            _wait_ask_rendered( page, nid )
            widget = page.locator( f'[data-testid="multiplexer-action-required"][data-id-hash="{ nid }"]' )
            widget.locator( '[data-draft="response"]' ).fill( "bluebird" )
            widget.locator( ".action-required-btn-submit" ).click()
            _expect_prompt_and_reply( page, nid, "bluebird" )
            page.reload()
            _expect_prompt_and_reply( page, nid, "bluebird" )
        finally:
            resp.close()

    def test_an_answer_given_elsewhere_shows_without_a_reload( self, logged_in_page, test_user_credentials ):
        page = logged_in_page
        _open_multiplexer( page )
        resp, nid = _raise_short_ask( page, test_user_credentials[ "email" ], "yes_no" )
        try:
            _wait_ask_rendered( page, nid )
            token  = page.evaluate( "() => localStorage.getItem( 'lupin_access_token' )" )
            posted = requests.post( f"{BASE_URL}/api/notify/response", json={ "notification_id": nid, "response_value": "yes" }, headers={ "Authorization": f"Bearer { token }" }, timeout=30 )
            assert posted.status_code == 200, f"the server refused the answer: { posted.status_code } { posted.text[ :300 ] }"
            _expect_prompt_and_reply( page, nid, "yes" )
        finally:
            resp.close()
