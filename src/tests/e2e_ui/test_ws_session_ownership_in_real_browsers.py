"""
E2E UI — a live WebSocket session belongs to the account that opened it.

What the fix changed (merge 57b70498c): a queue or audio socket on an id live under another
account is refused with close code 4005. The owner keeps its socket.
The owner's own reconnect on the same id still replaces its old socket. GET
/api/websocket-sessions shows a plain user only their own sessions. Unit and in-process tests
covered each of these with fake sockets; these four drive real browsers on the test server.

  1. Two accounts, two browser contexts: B opens a queue socket on A's live id with B's own
     token and is closed with 4005 and no auth_success. A's socket stays open, no second queue
     socket appears in A's page, and A still receives its own notification.
  2. Sign out and sign in as another user in one browser: the page's queue socket signs in as
     the second user and receives that user's notification, not the first user's.
  3. Two plain users each read the session list from their own page: each sees only sessions
     with their own user id, their own queue and audio ids among them, and none of the other's.
  4. Speech right after a reconnect: both sockets are closed from the page with a
     non-permanent code, and once they are back a spoken notification is raised at once. The
     server accepts the speech request for the page's new audio id and a frame of that
     utterance arrives on the new audio socket.

Accounts: the suite has one plain test account (e2e_test@example.com, logged_in_page) and one
admin. The second plain account here is registered through the register form, the way
test_session.py registers its own; clean_test_db removes it before the next test.

No speech is paid for: test 4 routes the page's speech request to /api/get-speech-elevenlabs
with debug_simulate_error set. The server runs the same session check and sends its frames
over the same audio socket. It answers with a simulated quota error instead of calling
ElevenLabs. The reliable door (/api/get-speech) is refused with 403 on the test server. So a
request to it is sent to the same instant door.

Venue: :8000 (scheduled monopolize-mode via /api/v2/submit). It registers users and persists
notifications, so it is not :7999-eligible.

    src/scripts/submit-test-suite.py --test-types e2e_a \
        --pytest-args "-k test_ws_session_ownership_in_real_browsers"
"""

from __future__ import annotations

import json
import time
import uuid
from urllib.parse import unquote, urlparse

import pytest
import requests

from .conftest import (
    BASE_URL,
    fill_login_form,
    fill_register_form,
    get_user_id_from_page,
    wait_for_login_redirect,
)


E2E_SENDER          = "claude.code@lupin.deepily.ai#e2ewsowner"
SECOND_USER         = { "email": "e2e_ws_second@example.com", "password": "TestPassword123!" }
LEGACY_FRACTION_KEY = "notifications_tts_preview_fraction_runtime"
SESSION_IN_USE      = 4005

# How long an absence assertion waits after its positive control has arrived.
ABSENCE_SETTLE_MS = 2000

# Wraps window.WebSocket before boot, so the test sees every socket the page opens, the user
# id each one signed in as, and every text frame each one received. A second copy of this script
# in the same document does nothing, so a test may open the multiplexer more than once.
TRACK_SOCKETS = """
(() => {
  if ( window.__e2eSockets ) return;
  const Native  = window.WebSocket;
  const tracked = [];
  function TrackedWebSocket( url, protocols ) {
    const ws  = protocols === undefined ? new Native( url ) : new Native( url, protocols );
    const rec = { url: String( url ), ws, authed: false, userId: null, frames: [], closeCode: null };
    ws.addEventListener( "message", ( e ) => {
      if ( typeof e.data !== "string" ) return;
      rec.frames.push( e.data );
      if ( e.data.includes( '"auth_success"' ) ) {
        rec.authed = true;
        try { rec.userId = JSON.parse( e.data ).user_id || null; } catch ( err ) {}
      }
    } );
    ws.addEventListener( "close", ( e ) => { rec.closeCode = e.code; } );
    tracked.push( rec );
    return ws;
  }
  TrackedWebSocket.prototype = Native.prototype;
  Object.assign( TrackedWebSocket, { CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 } );
  window.WebSocket    = TrackedWebSocket;
  window.__e2eSockets = tracked;
})();
"""

# Opens a raw queue socket on a given id with the page's own token and reports how it ended.
OPEN_FOREIGN_QUEUE_SOCKET = """
async ( sessionId ) => new Promise( ( resolve ) => {
  const token  = localStorage.getItem( "lupin_access_token" );
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const ws     = new WebSocket( `${ scheme }//${ location.host }/ws/queue/${ encodeURIComponent( sessionId ) }` );
  const frames = [];
  const timer  = setTimeout( () => resolve( { code: null, reason: null, frames, readyState: ws.readyState } ), 10000 );
  ws.onopen    = () => ws.send( JSON.stringify( {
    type: "auth_request", token, session_id: sessionId, subscribed_events: [ "*" ]
  } ) );
  ws.onmessage = ( e ) => frames.push( String( e.data ) );
  ws.onclose   = ( e ) => { clearTimeout( timer ); resolve( { code: e.code, reason: e.reason, frames, readyState: 3 } ); };
} )
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _register_and_sign_in( page, email, password ):
    """
    Register an account through the register form and sign in with it through the login form.

    Requires:
        - page is a Playwright page with nobody signed in
        - the test database holds no user for email

    Ensures:
        - returns with the access token in localStorage and the page past the auth pages
    """
    page.goto( f"{BASE_URL}/app/auth/register" )
    fill_register_form( page, email, password )
    page.wait_for_url( "**/login**", timeout=10000 )

    page.goto( f"{BASE_URL}/app/auth/login" )
    fill_login_form( page, email, password )
    wait_for_login_redirect( page )
    page.wait_for_function( 'localStorage.getItem( "lupin_access_token" ) !== null', timeout=5000 )


def _set_fraction_before_boot( page, fraction ):
    """
    Write the speech slider key into every document of this context before its scripts run.

    Ensures:
        - each later document of page's context starts with the slider at fraction
    """
    page.context.add_init_script(
        f"try {{ window.localStorage.setItem( '{ LEGACY_FRACTION_KEY }', '{ fraction }' ); }} catch ( e ) {{}}"
    )


def _open_multiplexer( page ):
    """
    Open the multiplexer with every socket tracked, and wait for both sockets to sign in.

    Requires:
        - page is signed in

    Ensures:
        - window.__e2eSockets lists every socket the page opened
        - at least one queue and one audio socket are open and have received auth_success
    """
    page.context.add_init_script( TRACK_SOCKETS )
    page.goto( f"{BASE_URL}/app/multiplexer" )
    page.wait_for_function(
        "() => window.__multiplexerTestHook && window.__multiplexerTestHook.stores",
        timeout=15000,
    )
    for kind in ( "queue", "audio" ):
        _wait_authed_sockets( page, kind, 1 )


def _wait_authed_sockets( page, kind, count ):
    """
    Wait until at least count sockets on /ws/<kind>/ are open and signed in.

    Ensures:
        - returns once the count is reached; raises the Playwright timeout error otherwise
    """
    page.wait_for_function(
        """( [ kind, count ] ) => ( window.__e2eSockets || [] ).filter( r =>
              r.url.includes( `/ws/${ kind }/` ) && r.authed && r.ws.readyState === 1
           ).length >= count""",
        arg=[ kind, count ],
        timeout=20000,
    )


def _sockets( page, kind ):
    """
    Describe every tracked socket on /ws/<kind>/, oldest first.

    Ensures:
        - each entry carries its decoded session id, ready state, signed-in user id,
          close code and the text frames it received
    """
    records = page.evaluate(
        """( kind ) => ( window.__e2eSockets || [] )
              .filter( r => r.url.includes( `/ws/${ kind }/` ) )
              .map( r => ( { url: r.url, readyState: r.ws.readyState, userId: r.userId,
                             closeCode: r.closeCode, frames: r.frames.slice() } ) )""",
        kind,
    )
    for record in records:
        record[ "session_id" ] = unquote( urlparse( record[ "url" ] ).path.rsplit( "/", 1 )[ -1 ] )
    return records


def _live_socket( page, kind ):
    """
    Return the newest open, signed-in socket on /ws/<kind>/.

    Ensures:
        - fails the test when the page has no such socket
    """
    live = [ s for s in _sockets( page, kind ) if s[ "readyState" ] == 1 and s[ "userId" ] is not None ]
    assert live, f"no open signed-in { kind } socket in the page: { _sockets( page, kind ) }"
    return live[ -1 ]


def _raise_notification( page, email, marker ):
    """
    POST a fire-and-forget high-priority notification to email, with the page's own token.

    Ensures:
        - returns the JSON body of the 200 answer; fails the test on any other status
    """
    token = page.evaluate( "() => localStorage.getItem( 'lupin_access_token' )" )
    resp  = requests.post(
        f"{BASE_URL}/api/notify",
        params  = {
            "message"       : f"[E2E-WS-OWNER] { marker } this notification is for { email }",
            "type"          : "custom",
            "priority"      : "high",
            "target_user"   : email,
            "sender_id"     : E2E_SENDER,
            "suppress_ding" : "true",
        },
        headers = { "Authorization": f"Bearer { token }" },
        timeout = 20,
    )
    assert resp.status_code == 200, f"notify POST failed: { resp.status_code } { resp.text[ :300 ] }"
    return resp.json()


def _wait_frame_with( page, kind, session_id, text, timeout=15000 ):
    """
    Wait until a socket on /ws/<kind>/<session_id> has received a text frame containing text.

    Ensures:
        - returns once such a frame exists; raises the Playwright timeout error otherwise
    """
    page.wait_for_function(
        """( [ kind, sid, text ] ) => ( window.__e2eSockets || [] ).some( r =>
              r.url.includes( `/ws/${ kind }/` )
              && decodeURIComponent( r.url.split( "/" ).pop() ) === sid
              && r.frames.some( f => f.includes( text ) ) )""",
        arg=[ kind, session_id, text ],
        timeout=timeout,
    )


def _any_frame_with( page, text ):
    """
    Say whether any tracked socket of the page has received a text frame containing text.
    """
    return page.evaluate(
        "( text ) => ( window.__e2eSockets || [] ).some( r => r.frames.some( f => f.includes( text ) ) )",
        text,
    )


def _session_list( page ):
    """
    Read GET /api/websocket-sessions from inside the page, with the page's own token.

    Ensures:
        - returns the JSON body; fails the test on any status but 200
    """
    answer = page.evaluate(
        """async () => {
            const r = await fetch( "/api/websocket-sessions", {
                headers: { "Authorization": `Bearer ${ localStorage.getItem( "lupin_access_token" ) }` }
            } );
            return { status: r.status, body: await r.json() };
        }"""
    )
    assert answer[ "status" ] == 200, f"session list answered { answer }"
    return answer[ "body" ]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def second_user_page( logged_in_page, browser, browser_context_args ):
    """
    A second plain account, signed in in its own browser context.

    Requires:
        - logged_in_page has run, so clean_test_db has emptied the users this registers

    Ensures:
        - yields ( page, credentials ) for a page in a context separate from logged_in_page
        - the context is closed afterwards
    """
    context = browser.new_context( **browser_context_args )
    page    = context.new_page()
    try:
        _register_and_sign_in( page, SECOND_USER[ "email" ], SECOND_USER[ "password" ] )
        yield page, SECOND_USER
    finally:
        context.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestWsSessionOwnershipInRealBrowsers:

    def test_another_account_is_refused_on_a_live_queue_id( self, logged_in_page, test_user_credentials, second_user_page ):
        """
        B's queue socket on A's live id closes with 4005; A keeps its socket and events.

        Ensures:
            - B's socket closes with 4005 and never receives auth_success
            - A's queue socket is still the same open socket, and A's page opened no second one
            - a notification to A is queued to a live connection and arrives on that socket
            - B's page receives nothing of A's notification
        """
        page_a          = logged_in_page
        page_b, _       = second_user_page
        _open_multiplexer( page_a )
        queue_a         = _live_socket( page_a, "queue" )
        queue_sockets_a = len( _sockets( page_a, "queue" ) )
        _open_multiplexer( page_b )

        refusal = page_b.evaluate( OPEN_FOREIGN_QUEUE_SOCKET, queue_a[ "session_id" ] )

        assert refusal[ "code" ] == SESSION_IN_USE, f"B on A's live id was not refused with 4005: { refusal }"
        assert not any( "auth_success" in f for f in refusal[ "frames" ] ), f"B was told it signed in: { refusal }"

        page_a.wait_for_timeout( ABSENCE_SETTLE_MS )
        still = _sockets( page_a, "queue" )
        assert len( still ) == queue_sockets_a, f"A's page opened another queue socket after B's attempt: { still }"
        assert still[ -1 ][ "readyState" ] == 1, f"A's queue socket did not stay open: { still[ -1 ] }"
        assert still[ -1 ][ "session_id" ] == queue_a[ "session_id" ]

        marker = uuid.uuid4().hex[ :8 ]
        body   = _raise_notification( page_a, test_user_credentials[ "email" ], marker )
        assert body.get( "status" ) == "queued", f"A's notification found no live connection: { body }"
        _wait_frame_with( page_a, "queue", queue_a[ "session_id" ], marker )
        page_b.wait_for_timeout( ABSENCE_SETTLE_MS )
        assert not _any_frame_with( page_b, marker ), "B's page received A's notification"

    def test_sign_out_and_in_as_another_user_reconnects_as_that_user( self, logged_in_page, test_user_credentials ):
        """
        In one browser, signing out and in as another user moves the page's socket to that user.

        Ensures:
            - before sign-out the queue socket signed in as the first user
            - after sign-in the page's live queue socket signed in as the second user
            - the second user's notification arrives on it; the first user's, sent before it, does not
        """
        page    = logged_in_page
        first   = test_user_credentials
        _open_multiplexer( page )
        first_uid = get_user_id_from_page( page )
        assert _live_socket( page, "queue" )[ "userId" ] == first_uid

        page.goto( f"{BASE_URL}/app/auth/profile" )
        page.get_by_test_id( "profile-logout-btn" ).click()
        page.wait_for_url( "**/login**", timeout=5000 )
        _register_and_sign_in( page, SECOND_USER[ "email" ], SECOND_USER[ "password" ] )
        _open_multiplexer( page )
        second_uid = get_user_id_from_page( page )
        assert second_uid != first_uid

        queue = _live_socket( page, "queue" )
        assert queue[ "userId" ] == second_uid, f"after the switch the queue socket signed in as { queue[ 'userId' ] }, not { second_uid }"

        first_marker  = uuid.uuid4().hex[ :8 ]
        second_marker = uuid.uuid4().hex[ :8 ]
        _raise_notification( page, first[ "email" ], first_marker )
        body = _raise_notification( page, SECOND_USER[ "email" ], second_marker )
        assert body.get( "status" ) == "queued", f"the second user's notification found no live connection: { body }"
        _wait_frame_with( page, "queue", queue[ "session_id" ], second_marker )
        page.wait_for_timeout( ABSENCE_SETTLE_MS )
        assert not _any_frame_with( page, first_marker ), "the page received the first user's notification after the switch"

    def test_a_plain_user_lists_only_their_own_sessions( self, logged_in_page, second_user_page ):
        """
        Each of two plain users sees only their own sessions in GET /api/websocket-sessions.

        Ensures:
            - each list is non-empty, every session carries the reader's own user id
            - each list holds the reader's live queue and audio ids and neither of the other's
            - the counts describe the filtered list, one user
        """
        page_a    = logged_in_page
        page_b, _ = second_user_page
        _open_multiplexer( page_a )
        _open_multiplexer( page_b )
        ids = {
            "a" : { _live_socket( page_a, "queue" )[ "session_id" ], _live_socket( page_a, "audio" )[ "session_id" ] },
            "b" : { _live_socket( page_b, "queue" )[ "session_id" ], _live_socket( page_b, "audio" )[ "session_id" ] },
        }
        uids = { "a": get_user_id_from_page( page_a ), "b": get_user_id_from_page( page_b ) }
        assert uids[ "a" ] != uids[ "b" ]

        for me, other, page in ( ( "a", "b", page_a ), ( "b", "a", page_b ) ):
            listing  = _session_list( page )
            sessions = listing[ "sessions" ]
            listed   = { s[ "session_id" ] for s in sessions }
            assert sessions, f"user { me } sees no sessions at all: { listing }"
            assert { s[ "user_id" ] for s in sessions } == { uids[ me ] }, f"user { me } sees another account's session: { sessions }"
            assert ids[ me ] <= listed, f"user { me }'s own live ids { ids[ me ] } are missing from { listed }"
            assert not ( ids[ other ] & listed ), f"user { me } sees user { other }'s ids: { ids[ other ] & listed }"
            assert listing[ "total_sessions" ] == len( sessions ) and listing[ "unique_users" ] == 1, listing

    def test_speech_reaches_the_page_right_after_it_reconnects( self, logged_in_page, test_user_credentials ):
        """
        Speech raised right after both sockets reconnect reaches the new audio socket.

        Ensures:
            - both sockets reconnect and sign in as the same user
            - the speech request names the page's live audio id, and the server answers 200, status success
            - a frame carrying that request's utterance id arrives on that audio socket
        """
        page   = logged_in_page
        speech = []

        def answer_speech( route, request ):
            body     = dict( request.post_data_json or {} )
            body[ "debug_simulate_error" ] = True
            response = route.fetch( url=f"{ BASE_URL }/api/get-speech-elevenlabs", post_data=json.dumps( body ) )
            try:
                answer = response.json()
            except ValueError:
                answer = response.text()
            speech.append( { "body": body, "status": response.status, "answer": answer } )
            route.fulfill( response=response )

        _set_fraction_before_boot( page, "1" )
        page.route( "**/api/get-speech*", answer_speech )
        _open_multiplexer( page )
        uid = get_user_id_from_page( page )

        closed = page.evaluate(
            """() => {
                const open = ( window.__e2eSockets || [] ).filter( r =>
                    ( r.url.includes( "/ws/queue/" ) || r.url.includes( "/ws/audio/" ) ) && r.ws.readyState === 1 );
                open.forEach( r => r.ws.close( 3001, "e2e: force a reconnect" ) );
                return open.length;
            }"""
        )
        assert closed >= 2, f"expected an open queue and audio socket to close, closed { closed }"
        _wait_authed_sockets( page, "queue", 1 )
        _wait_authed_sockets( page, "audio", 1 )

        queue = _live_socket( page, "queue" )
        audio = _live_socket( page, "audio" )
        assert len( _sockets( page, "audio" ) ) >= 2, "the audio socket was not reopened"
        assert queue[ "userId" ] == uid and audio[ "userId" ] == uid, ( queue, audio )

        marker = uuid.uuid4().hex[ :8 ]
        body   = _raise_notification( page, test_user_credentials[ "email" ], marker )
        assert body.get( "status" ) == "queued", f"the notification found no live connection: { body }"

        deadline = time.monotonic() + 15
        ours     = []
        while time.monotonic() < deadline and not ours:
            ours = [ s for s in speech if marker in ( s[ "body" ].get( "text" ) or "" ) ]
            if not ours: page.wait_for_timeout( 250 )
        assert len( ours ) == 1, f"expected one speech request for the notification, got { speech }"
        request = ours[ 0 ]
        assert request[ "body" ][ "session_id" ] == audio[ "session_id" ], f"speech named { request[ 'body' ][ 'session_id' ] }, the live audio id is { audio[ 'session_id' ] }"
        assert request[ "status" ] == 200, f"the server refused speech for the reconnected audio id: { request }"
        assert request[ "answer" ].get( "status" ) == "success", request

        utterance_id = request[ "body" ][ "utterance_id" ]
        _wait_frame_with( page, "audio", audio[ "session_id" ], json.dumps( utterance_id ) )
