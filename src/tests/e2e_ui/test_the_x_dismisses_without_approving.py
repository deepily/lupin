"""
E2E UI: the ✕ on a default-"yes" card gives no answer, now or after the card's timeout.

A real blocking ask is raised and its stream is held open, as an asker holds it. The ✕ is clicked in the
real page. The asker's stream and the stored row are then read, and read again once the timeout has passed.
The podcast door's own default-yes rule, which approves a run, is asked about the stored row too.

Requires:
    - the multiplexer bundle was rebuilt after the merge

Venue: :8000, half A (src/tests/e2e_ui/partition/half-a.txt), suite `e2e_a`.
"""

import json
import time
import uuid
from datetime import datetime, timezone

import pytest
import requests

from .conftest import BASE_URL

SENDER_ID = "claude.code@lupin.deepily.ai#e2edism1"
TIMEOUT_S = 20


def _raise_ask( page, email, response_type, options=None ):
    """
    POST a real response-required ask whose default is "yes", and hold its stream.

    Ensures:
        - returns ( the stream's frame iterator, the card id, the monotonic time the ask was raised )
    """
    token  = page.evaluate( "() => localStorage.getItem( 'lupin_access_token' )" )
    params = { "message": f"[E2E-DISMISS] approve the run? { uuid.uuid4().hex[ :8 ] }", "type": "custom", "priority": "high", "target_user": email,
               "response_requested": "true", "response_type": response_type, "response_default": "yes", "timeout_seconds": TIMEOUT_S,
               "sender_id": SENDER_ID, "suppress_ding": "true" }
    if options is not None: params[ "response_options" ] = json.dumps( options )
    raised = time.monotonic()
    stream = requests.post( f"{BASE_URL}/api/notify", params=params, headers={ "Authorization": f"Bearer { token }" }, stream=True, timeout=TIMEOUT_S + 20 )
    assert stream.status_code == 200, f"notify POST failed: { stream.status_code } { stream.text[ :300 ] }"
    frames = ( json.loads( line[ len( "data:" ): ] ) for line in stream.iter_lines( decode_unicode=True ) if line and line.startswith( "data:" ) )
    first  = next( frames )
    assert first[ "status" ] == "ack", f"first frame was not the ack: { first }"
    return frames, first[ "notification_id" ], raised


def _stored( card_id ):
    """Read the card's row as the doors that act on it read it."""
    from cosa.rest.db.database import get_db
    from cosa.rest.podcast_proxy import default_yes_due
    from cosa.rest.postgres_models import Notification

    with get_db() as session:
        card = session.get( Notification, uuid.UUID( card_id ) )
        return card.state, card.response_value, card.responded_at, default_yes_due( card, datetime.now( timezone.utc ) )


def _check_dismissed_now_and_after_the_timeout( page, frames, card_id, raised ):
    """The asker hears "dismissed"; the row holds no answer, both at once and past the timeout."""
    assert next( frames ) == { "status": "error", "message": "dismissed" }
    for moment in ( "at once", "after the timeout" ):
        if moment == "after the timeout": page.wait_for_timeout( max( 0, TIMEOUT_S + 8 - ( time.monotonic() - raised ) ) * 1000 )
        state, value, responded_at, podcast_yes = _stored( card_id )
        assert ( state, value[ "source" ], responded_at ) == ( "expired", "dismissed", None ), moment
        assert "value" not in value, f"{moment}: a dismissed card holds no answer, got {value!r}"
        assert podcast_yes is False, f"{moment}: a dismissed card must not stand as a default yes"


def _dismiss( page, button ):
    """Click the ✕ and return the body the page posted."""
    with page.expect_response( lambda r: r.url.endswith( "/api/notify/response" ) and r.request.method == "POST", timeout=10000 ) as sent:
        button.click()
    assert sent.value.ok, f"the server refused the dismissal: { sent.value.status }"
    return sent.value.request.post_data_json


QUESTIONS = { "questions": [ { "header": "Go", "question": "Which?", "multi_select": False,
                               "options": [ { "label": "yes", "description": "go" }, { "label": "no", "description": "stop" } ] } ] }


@pytest.mark.parametrize( "response_type, options", [ ( "yes_no", None ), ( "multiple_choice", QUESTIONS ) ] )
def test_multiplexer_x_on_a_default_yes_card_does_not_approve( logged_in_page, test_user_credentials, response_type, options ):
    logged_in_page.goto( f"{BASE_URL}/app/multiplexer" )
    logged_in_page.wait_for_load_state( "networkidle" )
    frames, card_id, raised = _raise_ask( logged_in_page, test_user_credentials[ "email" ], response_type, options )
    widget = logged_in_page.locator( f"[data-testid='multiplexer-action-required'][data-id-hash='{card_id}']" )
    widget.wait_for( state="visible", timeout=15000 )
    body = _dismiss( logged_in_page, widget.locator( ".action-required-cancel-btn" ) )
    assert body == { "notification_id": card_id, "dismissed": True }
    _check_dismissed_now_and_after_the_timeout( logged_in_page, frames, card_id, raised )


def test_legacy_x_on_a_default_yes_card_does_not_approve( logged_in_page, test_user_credentials ):
    logged_in_page.goto( f"{BASE_URL}/app/notifications?classic=1" )
    logged_in_page.wait_for_load_state( "networkidle" )
    frames, card_id, raised = _raise_ask( logged_in_page, test_user_credentials[ "email" ], "yes_no" )
    button = logged_in_page.locator( f".action-required-cancel-btn[data-notification-id='{card_id}']" )
    button.wait_for( state="visible", timeout=15000 )
    assert _dismiss( logged_in_page, button ) == { "notification_id": card_id, "dismissed": True }
    _check_dismissed_now_and_after_the_timeout( logged_in_page, frames, card_id, raised )


def test_control_a_click_on_yes_still_answers_yes( logged_in_page, test_user_credentials ):
    logged_in_page.goto( f"{BASE_URL}/app/multiplexer" )
    logged_in_page.wait_for_load_state( "networkidle" )
    frames, card_id, _raised = _raise_ask( logged_in_page, test_user_credentials[ "email" ], "yes_no" )
    widget = logged_in_page.locator( f"[data-testid='multiplexer-action-required'][data-id-hash='{card_id}']" )
    widget.wait_for( state="visible", timeout=15000 )
    widget.locator( ".action-required-btn-yes" ).click()
    answered = next( frames )
    assert ( answered[ "status" ], answered[ "response" ], answered[ "default_used" ] ) == ( "responded", "yes", False )
