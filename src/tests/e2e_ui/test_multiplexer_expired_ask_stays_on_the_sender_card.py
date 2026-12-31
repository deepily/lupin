"""
E2E UI: an ask that expires on the multiplexer page stays on its sender card.

Real wire path, nothing injected: the ask is a response-required POST /api/notify to the
logged-in user. It times out, and the page's own stores and renderers draw what is left.

Venue: :8000, scheduled, through /api/v2/submit. It registers a user and persists
notifications. It serves the built bundle, so build the multiplexer before the run.
"""

from __future__ import annotations

import json
import uuid

import requests
from playwright.sync_api import expect

from .conftest import BASE_URL
from .test_multiplexer_ask_survives_audio_reconnect import _open_multiplexer, _wait_ask_rendered


E2E_SENDER      = "claude.code@lupin.deepily.ai#e2eexpiry"
TIMEOUT_SECONDS = 20
EXPIRY_WAIT_MS  = 90000


def _raise_short_ask( page, email, response_type, response_default=None ):
    """
    POST a response-required ask that expires after TIMEOUT_SECONDS.

    Requires:
        - page holds a logged-in user's access token in localStorage
        - response_type is one the notify endpoint accepts

    Ensures:
        - returns the open SSE response and the notification id; the caller closes the response

    Raises:
        - AssertionError when the POST fails or the stream ends before its ack
    """
    token  = page.evaluate( "() => localStorage.getItem( 'lupin_access_token' )" )
    params = {
        "message"            : f"[E2E-EXPIRY] { response_type } { uuid.uuid4().hex[ :8 ] }",
        "type"               : "custom",
        "priority"           : "high",
        "target_user"        : email,
        "response_requested" : "true",
        "response_type"      : response_type,
        "timeout_seconds"    : TIMEOUT_SECONDS,
        "sender_id"          : E2E_SENDER,
        "suppress_ding"      : "true",
    }
    if response_default is not None: params[ "response_default" ] = response_default
    resp = requests.post( f"{BASE_URL}/api/notify", params=params, headers={ "Authorization": f"Bearer { token }" }, stream=True, timeout=60 )
    assert resp.status_code == 200, f"notify POST failed: { resp.status_code } { resp.text[ :300 ] }"
    for line in resp.iter_lines( decode_unicode=True ):
        if line and line.startswith( "data:" ):
            frame = json.loads( line[ len( "data:" ): ].strip() )
            assert frame.get( "status" ) == "ack", f"first SSE frame was not the ack: { frame }"
            return resp, frame[ "notification_id" ]
    raise AssertionError( "SSE stream ended before the ack frame" )


def _sender_bubble( page, id_hash ):
    """Ensures: returns the locator of the sender card message with this id hash."""
    return page.locator( f'.sender-message[data-id-hash="{ id_hash }"]' )


class TestMultiplexerExpiredAskStaysOnTheSenderCard:

    def test_the_prompt_and_the_default_stay_after_expiry( self, logged_in_page, test_user_credentials ):
        page = logged_in_page
        _open_multiplexer( page )
        resp, nid = _raise_short_ask( page, test_user_credentials[ "email" ], "yes_no", response_default="no" )
        try:
            _wait_ask_rendered( page, nid )
            reply = _sender_bubble( page, f"{ nid }-response" )
            expect( reply ).to_contain_text( "[Default: no]", timeout=EXPIRY_WAIT_MS )
            expect( _sender_bubble( page, nid ) ).to_contain_text( "[E2E-EXPIRY]" )
            expect( reply.locator( ".not-delivered-badge" ) ).to_have_count( 0 )
        finally:
            resp.close()

    def test_typed_text_that_was_never_sent_is_submitted_at_expiry( self, logged_in_page, test_user_credentials ):
        page = logged_in_page
        _open_multiplexer( page )
        resp, nid = _raise_short_ask( page, test_user_credentials[ "email" ], "open_ended" )
        try:
            _wait_ask_rendered( page, nid )
            field = page.locator( f'[data-testid="multiplexer-action-required"][data-id-hash="{ nid }"] [data-draft="response"]' )
            with page.expect_response( lambda r: r.url.endswith( "/api/notify/response" ), timeout=EXPIRY_WAIT_MS ) as posted:
                field.fill( "blue" )
            sent = posted.value
            assert sent.request.post_data_json == { "notification_id": nid, "response_value": "blue" }
            assert sent.status == 200, f"the server refused the typed text: { sent.status } { sent.text()[ :300 ] }"
            reply = _sender_bubble( page, f"{ nid }-response" )
            expect( reply ).to_contain_text( "[Default: blue]", timeout=EXPIRY_WAIT_MS )
            expect( reply.locator( ".not-delivered-badge" ) ).to_have_count( 0 )
        finally:
            resp.close()
