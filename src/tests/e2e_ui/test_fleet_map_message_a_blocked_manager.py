"""
E2E: messaging a manager blocked on the operator from the fleet map, in both clients.

The send is not stubbed. The test holds a real listener socket, named as a seat's own listener is,
and reads what the real server pushes to it. Only the map read is stubbed, so the seats are known.
The stubbed-send cases (prefill, width, failure text) are in test_fleet_map_overlay_in_both_clients.py.

Venue: the scheduled :8000 E2E UI suite.
"""

import copy
import json
import time
import uuid

import pytest
import requests
from sqlalchemy import text
from websockets.sync.client import connect

from .conftest import BASE_URL
from .test_fleet_map_overlay_in_both_clients import (
    MANAGER_ID, PAINT_MS, SNAPSHOT, WAITING_ID, _open, _seat, _topic, client_url,
)
from .test_multiplexer_stt_insert_at_cursor import _FAKE_MEDIA_INIT_JS, STT_ROUTE

PREFILL  = "Want to walk me through your blockers?"
SECOND   = "eeeeeeee-5555-4555-8555-555555555555"
CALM     = "ffffffff-6666-4666-8666-666666666666"
CALM_KID = "99999999-7777-4777-8777-777777777777"
LONE     = "88888888-8888-4888-8888-888888888888"
# A topic with no row, so the pop-up opens with the default words alone.
PAUSED   = _topic( "Waiting on you: paused until you answer" )
SPOKEN   = "the dictated words"
# The account a seat's session sends from; a send to one is stored under it, suffixed with the job id.
SESSION_ACCOUNT = "claude.code@lupin.deepily.ai"
NOT_YET  = "Not sent: the dictation is not in the box yet. Stop the mic, then send."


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


def _two_blocked_managers( first_job, second_job ):
    """Two blocked managers, one blocked worker, one manager who is not blocked and its worker."""
    seats = [
        _seat( MANAGER_ID, "cheech", manager_session_id=None, manager_figure=True, work_state="waiting_on_user", waiting_on_user=True, message_job_id=first_job, questions=[ PAUSED ] ),
        _seat( WAITING_ID, "tiberius", work_state="waiting_on_user", waiting_on_user=True, message_job_id="0badf00d", manager_figure=False, questions=[ PAUSED ] ),
        _seat( SECOND, "maria", manager_session_id=None, manager_figure=True, work_state="blocked_on_task", message_job_id=second_job,
               blocked_on=[ { "kind": "user", "id": "rick", "why": "a ruling" } ],
               questions=[ _topic( "Its report says it is waiting on you: a ruling", source="report_claim" ) ] ),
        _seat( CALM, "rio", manager_session_id=None, manager_figure=True, message_job_id="0ca1ca1c" ),
        _seat( CALM_KID, "sam", manager_session_id=CALM, manager_figure=False, message_job_id="0ca1c1d0" ),
    ]
    body = copy.deepcopy( SNAPSHOT )
    body[ "seats" ] = seats
    return body


def _button( page, session_id ):
    return page.locator( f"[data-testid=fleet-map-message-btn][data-session-id='{session_id}']" )


def _listen( job_id ):
    """
    Open the socket a seat's listener opens.

    Requires:
        - the server at BASE_URL is up on the test database
    Ensures:
        - returns the authenticated socket, registered as cc-listener-{job_id}, under a user that is
          neither the browser's nor the message's target
    """
    account = { "email": f"map-listener-{job_id}@example.com", "password": "TestPassword123!" }
    made    = requests.post( f"{BASE_URL}/auth/register", json=account, timeout=10 )
    assert made.status_code in ( 200, 201 ), f"register answered {made.status_code}: {made.text[ :200 ]}"
    login   = requests.post( f"{BASE_URL}/auth/login", json=account, timeout=10 )
    assert login.status_code == 200, f"login answered {login.status_code}: {login.text[ :200 ]}"
    session = f"cc-listener-{job_id}"
    socket  = connect( f"{BASE_URL.replace( 'http', 'ws', 1 )}/ws/queue/{session}", open_timeout=10 )
    socket.send( json.dumps( {
        "type": "auth_request", "token": f"Bearer {login.json()[ 'tokens' ][ 'access_token' ]}",
        "session_id": session, "subscribed_events": [ "notification_queue_update" ],
    } ) )
    reply = json.loads( socket.recv( timeout=10 ) )
    assert reply.get( "type" ) == "auth_success", f"the listener was not let in: {reply}"
    return socket


def _messages( socket, seconds ):
    """Returns the user messages the socket receives within `seconds`."""
    found, deadline = [], time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            frame = json.loads( socket.recv( timeout=max( 0.1, deadline - time.monotonic() ) ) )
        except TimeoutError:
            break
        note = frame.get( "notification" ) or ( frame.get( "data" ) or {} ).get( "notification" )
        if note and note.get( "type" ) == "user_initiated_message":
            found.append( note )
    return found


def test_only_managers_blocked_on_the_operator_get_a_button( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url, body=_two_blocked_managers( "aaaa1111", "bbbb2222" ) )
    _button( page, MANAGER_ID ).wait_for( state="visible", timeout=PAINT_MS )
    offered = page.get_by_test_id( "fleet-map-message-btn" )
    assert sorted( offered.nth( i ).get_attribute( "data-session-id" ) for i in range( offered.count() ) ) == sorted( [ MANAGER_ID, SECOND ] )


def test_a_lone_blocked_worker_with_no_manager_stamp_gets_no_button( logged_in_page, client_url ):
    page = logged_in_page
    body = _two_blocked_managers( "aaaa1111", "bbbb2222" )
    # No manager_figure key, and no manager listed over it. The stamped managers beside it are the control.
    body[ "seats" ].append( _seat( LONE, "pocholo", manager_session_id=None, work_state="waiting_on_user", waiting_on_user=True,
                                   message_job_id="010e010e", questions=[ PAUSED ] ) )
    _open( page, client_url, body=body )
    _button( page, MANAGER_ID ).wait_for( state="visible", timeout=PAINT_MS )
    assert page.locator( f"[data-testid=fleet-map-card][data-session-id='{LONE}']" ).count() == 1
    assert _button( page, LONE ).count() == 0


def test_send_reaches_the_chosen_managers_listener_and_no_other( logged_in_page, client_url, job ):
    page   = logged_in_page
    first  = uuid.uuid4().hex[ :8 ]
    second = job
    with _listen( first ) as first_socket, _listen( second ) as second_socket:
        _open( page, client_url, body=_two_blocked_managers( first, second ) )
        _button( page, SECOND ).click( timeout=PAINT_MS )
        popup = page.get_by_test_id( "fleet-map-message-popup" )
        popup.wait_for( state="visible", timeout=PAINT_MS )
        on_top = popup.evaluate( """n => { const r = n.getBoundingClientRect();
            return n.contains( document.elementFromPoint( r.x + r.width / 2, r.y + r.height / 2 ) ); }""" )
        assert on_top, "something is drawn over the pop-up"
        assert page.get_by_test_id( "fleet-map-message-text" ).input_value() == PREFILL
        page.get_by_test_id( "fleet-map-message-send-btn" ).click( timeout=PAINT_MS )
        popup.wait_for( state="detached", timeout=PAINT_MS )
        assert page.get_by_test_id( "fleet-map-notice" ).inner_text() == "Sent to maria."
        arrived = _messages( second_socket, 8 )
        assert [ n[ "message" ] for n in arrived ] == [ PREFILL ], f"the chosen manager received {arrived}"
        assert arrived[ 0 ][ "job_id" ] == second
        assert arrived[ 0 ][ "direction" ] == "human_to_ai"
        assert "@" in arrived[ 0 ][ "sender_id" ]
        assert _messages( first_socket, 2 ) == [], "the other blocked manager got the message too"


def test_with_nobody_listening_a_stored_message_closes_the_pop_up_like_a_delivered_one( logged_in_page, client_url, job ):
    # Row 25755c00 (36fd93245): the server keeps a message nobody received and answers with its row id,
    # so the shared reply rule counts it as sent, as the other two senders do. Only a reply with no row id fails.
    page = logged_in_page
    _open( page, client_url, body=_two_blocked_managers( job, uuid.uuid4().hex[ :8 ] ) )
    _button( page, MANAGER_ID ).click( timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-message-text" ).fill( "Which ruling do you need?" )
    replies = []
    page.on( "response", lambda r: replies.append( r ) if "/api/notify" in r.url else None )
    page.get_by_test_id( "fleet-map-message-send-btn" ).click( timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-message-popup" ).wait_for( state="detached", timeout=PAINT_MS )
    assert page.get_by_test_id( "fleet-map-notice" ).inner_text() == "Sent to cheech."
    assert page.get_by_test_id( "fleet-map-message-error" ).count() == 0
    body = replies[ -1 ].json()
    assert ( body[ "delivered" ], isinstance( body[ "notification_id" ], str ) ) == ( False, True ), f"the path taken was not stored-but-undelivered: {body}"


def test_send_during_dictation_waits_and_then_carries_the_dictated_text( logged_in_page, client_url, job ):
    page   = logged_in_page
    held   = []
    posted = []
    # The transcription is held until the test answers it, so "transcribing" lasts as long as needed.
    page.route( STT_ROUTE, lambda route: held.append( route ) )
    page.on( "request", lambda r: posted.append( r.url ) if "type=user_initiated_message" in r.url else None )
    with _listen( job ) as socket:
        _open( page, client_url, body=_two_blocked_managers( job, uuid.uuid4().hex[ :8 ] ) )
        page.evaluate( _FAKE_MEDIA_INIT_JS )
        _button( page, MANAGER_ID ).click( timeout=PAINT_MS )
        popup = page.get_by_test_id( "fleet-map-message-popup" )
        text  = page.get_by_test_id( "fleet-map-message-text" )
        mic   = page.get_by_test_id( "fleet-map-message-mic-btn" )
        send  = page.get_by_test_id( "fleet-map-message-send-btn" )
        error = page.get_by_test_id( "fleet-map-message-error" )
        for state in ( "recording", "processing" ):
            mic.click( timeout=PAINT_MS )   # first click starts the take, second stops it
            page.wait_for_selector( f"[data-testid=fleet-map-message-mic-btn].{state}", timeout=PAINT_MS )
            send.click( timeout=PAINT_MS )
            page.wait_for_timeout( 500 )
            assert posted == [], f"a message went out while the mic was {state}"
            assert error.inner_text() == NOT_YET
            assert popup.count() == 1
        deadline = time.monotonic() + PAINT_MS / 1000
        while not held:
            assert time.monotonic() < deadline, "the take was never sent to be transcribed"
            page.wait_for_timeout( 100 )
        held[ 0 ].fulfill( status=200, content_type="application/json", body=json.dumps( { "transcription": SPOKEN } ) )
        page.wait_for_selector( "[data-testid=fleet-map-message-mic-btn]:not(.processing)", timeout=PAINT_MS )
        dictated = text.input_value()
        assert SPOKEN in dictated, f"the box holds {dictated!r}"
        send.click( timeout=PAINT_MS )
        popup.wait_for( state="detached", timeout=PAINT_MS )
        assert [ n[ "message" ] for n in _messages( socket, 8 ) ] == [ dictated.strip() ]
        assert len( posted ) == 1


# Contrast of every piece of lettering in the panel against what is painted behind it. Colours go
# through a canvas, so any CSS colour syntax and any transparency composite as the page does.
_LOW_CONTRAST = """panel => {
    const ink = document.createElement( 'canvas' ).getContext( '2d', { willReadFrequently : true } );
    const paint = c => { ink.fillStyle = c; ink.fillRect( 0, 0, 1, 1 ); };
    const light = () => {
        const [ r, g, b ] = [ ...ink.getImageData( 0, 0, 1, 1 ).data ].slice( 0, 3 )
            .map( v => v / 255 ).map( v => v <= 0.04045 ? v / 12.92 : ( ( v + 0.055 ) / 1.055 ) ** 2.4 );
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    let seen = 0;
    const low = [];
    for ( const n of [ panel, ...panel.querySelectorAll( '*' ) ] ) {
        const words = [ ...n.childNodes ].filter( c => c.nodeType === 3 ).map( c => c.textContent ).join( '' ).trim();
        if ( !/[A-Za-z0-9]/.test( words ) || !n.getClientRects().length || n.closest( ':disabled' ) ) continue;
        const chain = [];
        for ( let a = n; a; a = a.parentElement ) { chain.push( a ); if ( a === panel ) break; }
        paint( '#fff' );
        chain.reverse().forEach( a => paint( getComputedStyle( a ).backgroundColor ) );
        const behind = light();
        paint( getComputedStyle( n ).color );
        const front = light();
        const ratio = ( Math.max( front, behind ) + 0.05 ) / ( Math.min( front, behind ) + 0.05 );
        seen += 1;
        if ( ratio < 4.5 || behind < 0.6 ) low.push( `${ n.className || n.tagName } "${ words.slice( 0, 30 ) }" contrast ${ ratio.toFixed( 2 ) } on lightness ${ behind.toFixed( 2 ) }` );
    }
    return { seen, low };
}"""


def test_cards_drawer_and_pop_up_are_dark_lettering_on_a_light_ground( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url )
    panel = page.locator( ".fleet-map-panel" )
    page.locator( f"[data-testid=fleet-map-clipboard-btn][data-session-id='{WAITING_ID}']" ).click( timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-drawer" ).wait_for( state="visible", timeout=PAINT_MS )
    result = panel.evaluate( _LOW_CONTRAST )
    assert result[ "seen" ] >= 10, f"only {result[ 'seen' ]} pieces of lettering were measured"
    assert result[ "low" ] == [], "\n".join( result[ "low" ] )

    page.get_by_test_id( "fleet-map-drawer-close-btn" ).click()
    page.unroute( "**/api/fleet/map" )
    page.get_by_test_id( "fleet-map-close-btn" ).click()
    _open( page, client_url, body=_two_blocked_managers( "aaaa1111", "bbbb2222" ) )
    _button( page, MANAGER_ID ).click( timeout=PAINT_MS )
    popup = page.get_by_test_id( "fleet-map-message-popup" )
    popup.wait_for( state="visible", timeout=PAINT_MS )
    result = page.locator( ".fleet-map-panel" ).evaluate( _LOW_CONTRAST )
    assert result[ "seen" ] >= 10
    assert result[ "low" ] == [], "\n".join( result[ "low" ] )
