"""
E2E: the fleet map overlay in both web clients.

Each test runs once per client, against the real served page, script and login. The two
overlay routes are stubbed, so the seats are known. That makes this a test of the two
clients only: the join, the refresh and the websocket push are not exercised here.

Venue: the scheduled :8000 E2E UI suite. The multiplexer bundle must be built in the
served tree with npm run build.
"""

import copy
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from .conftest import BASE_URL
from .sender_set import clean_sender_set  # noqa: F401 -- autouse: every test here starts from an empty sender set

PAINT_MS = 15_000

CLIENTS = {
    "legacy"      : "/app/notifications?classic=1",
    "multiplexer" : "/app/multiplexer",
}

MANAGER_ID = "aaaaaaaa-1111-4111-8111-111111111111"
WAITING_ID = "bbbbbbbb-2222-4222-8222-222222222222"
SILENT_ID  = "cccccccc-3333-4333-8333-333333333333"
ROW_ID     = "dddddddd-4444-4444-8444-444444444444"
ANSWER     = f"/app/tasks/approve?row={ROW_ID}"

# A seat writes this text itself, so a client must show it and never run it.
HOSTILE = "<img src=x onerror=\"window.__fleetMapRan = 1\"> done"


def _topic( ask, **changes ):
    """One open question in the server's shape."""
    topic = { "text": ask, "ask": ask, "title": None, "expired": False, "row": None, "approvable": False,
              "answer_link": None, "source": "hold" }
    topic.update( changes )
    return topic


def _seat( session_id, persona, **changes ):
    seat = {
        "session_id": session_id, "persona": persona, "icon": "🌿", "project": "lupin", "manager_session_id": MANAGER_ID,
        "liveness": "live", "spawned_at": "2026-11-29T21:00:00+00:00", "spawned_text": "spawned 2 h ago",
        "work_state": "working", "headline": f"{persona} headline.", "report_age": "22 min old", "no_report_text": None,
        "refresh_state": "idle", "refresh_text": "", "waiting_on_user": False, "flags": [], "now": None,
        "just_finished": [], "up_next": [], "blocked_on": [], "depends_on": [], "questions": [],
        "changes_since_report": [], "timeline": [],
    }
    seat.update( changes )
    return seat


SEATS = [
    _seat( MANAGER_ID, "cheech", manager_session_id=None, spawned_at=None, spawned_text="spawn time unknown", headline="Merging two sections." ),
    _seat(
        WAITING_ID, "tiberius", work_state="waiting_on_user", waiting_on_user=True, headline=HOSTILE,
        flags     = [ { "code": "blocked_on_finished_work", "text": "says blocked on 1.2, but 1.2 is done" } ],
        now       = { "summary": "Tests for section one", "row": ROW_ID, "age": "40 min", "estimate_text": "about 40 min left, medium confidence" },
        questions = [ _topic( "Waiting on you: approve “the schema”", title="the schema", row=ROW_ID, approvable=True, answer_link=ANSWER, source="notification" ),
                      _topic( "Waiting on you: answer this question: ship it?", source="notification" ) ],
        timeline  = [ { "label": "Draft", "minutes": 35, "text": "35 min", "kind": "done" },
                      { "label": "Tests", "minutes": 22, "text": "22 min so far", "kind": "current" },
                      { "label": "estimate", "minutes": 40, "text": "about 40 min left", "kind": "estimate" } ],
    ),
    _seat( SILENT_ID, "pocholo", work_state=None, headline=None, report_age=None, no_report_text="no report: needs a restart" ),
]

SNAPSHOT = {
    "snapshot_age": "4 min ago", "as_of": "2026-11-29T23:35:00+00:00",
    "refresh": { "in_progress": False, "asked": 0, "answered": 0, "cooldown_remaining_s": 0 },
    "seats": SEATS,
}


def _refreshing():
    body = copy.deepcopy( SNAPSHOT )
    body[ "refresh" ] = { "in_progress": True, "asked": 2, "answered": 0, "cooldown_remaining_s": 180 }
    for seat in body[ "seats" ][ 1: ]:
        seat[ "refresh_state" ], seat[ "refresh_text" ] = "asking", "asking…"
    return body


@pytest.fixture( params=list( CLIENTS ) )
def client_url( request ):
    return CLIENTS[ request.param ]


def _fulfill( status, body ):
    return lambda route: route.fulfill( status=status, content_type="application/json", body=json.dumps( body ) )


def _open( page, client_url, status=200, body=None ):
    """Stub both routes, open the page, click the globe. Returns the list of route calls seen."""
    calls = []
    body  = SNAPSHOT if body is None else body

    def _map( route ):
        calls.append( route.request.method + " map" )
        _fulfill( status, body )( route )

    def _refresh( route ):
        calls.append( route.request.method + " refresh" )
        _fulfill( 200, _refreshing() )( route )

    page.route( "**/api/fleet/map", _map )
    page.route( "**/api/fleet/refresh", _refresh )
    page.goto( f"{BASE_URL}{client_url}" )
    _click_until_the_map_opens( page )
    return calls


def _click_until_the_map_opens( page ):
    """
    Click the globe until the overlay appears.

    The globe is on screen before its click is wired, and an early click is
    lost. Every case but the early-click one clicks again, so that it can test what it names.
    """
    globe    = page.get_by_test_id( "fleet-map-globe-btn" )
    overlay  = page.get_by_test_id( "fleet-map-overlay" )
    deadline = time.monotonic() + PAINT_MS / 1000
    globe.wait_for( state="visible", timeout=PAINT_MS )
    while overlay.count() == 0:
        assert time.monotonic() < deadline, "the globe was clicked for the whole paint time and no map opened"
        globe.click( timeout=PAINT_MS )
        page.wait_for_timeout( 200 )
    overlay.wait_for( state="visible", timeout=PAINT_MS )


def _card( page, session_id ):
    return page.locator( f"[data-testid=fleet-map-card][data-session-id='{session_id}']" )


def test_the_globe_opens_the_last_snapshot_without_asking_anybody( logged_in_page, client_url ):
    page  = logged_in_page
    calls = _open( page, client_url )
    _card( page, SILENT_ID ).wait_for( state="visible", timeout=PAINT_MS )
    assert page.get_by_test_id( "fleet-map-card" ).count() == 3
    assert "4 min ago" in page.get_by_test_id( "fleet-map-snapshot-age" ).inner_text()
    assert page.get_by_test_id( "fleet-map-waiting-count" ).get_attribute( "data-count" ) == "1"
    waiting = _card( page, WAITING_ID )
    assert waiting.get_attribute( "data-waiting-on-user" ) == "true"
    assert waiting.get_attribute( "data-work-state" ) == "waiting_on_user"
    assert _card( page, MANAGER_ID ).get_attribute( "data-waiting-on-user" ) == "false"
    assert "Merging two sections." in _card( page, MANAGER_ID ).get_by_test_id( "fleet-map-card-headline" ).inner_text()
    assert "no report: needs a restart" in _card( page, SILENT_ID ).inner_text()
    flag = waiting.get_by_test_id( "fleet-map-card-flag" )
    assert flag.get_attribute( "data-flag-code" ) == "blocked_on_finished_work"
    assert "1.2 is done" in flag.inner_text()
    assert calls == [ "GET map" ], "opening the overlay must read once and refresh nothing"


def test_the_waiting_emoji_sits_on_each_waiting_topic_and_on_no_headline( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url )
    waiting = _card( page, WAITING_ID )
    topics  = waiting.get_by_test_id( "fleet-map-topic" )
    topics.first.wait_for( state="visible", timeout=PAINT_MS )
    assert topics.count() == 2
    for i, asked in enumerate( ( "approve “the schema”", "answer this question: ship it?" ) ):
        line = topics.nth( i ).inner_text()
        assert line.startswith( "🙋" ) and asked in line, line
    assert topics.first.locator( f"a[href='{ANSWER}']" ).is_visible()
    for session_id in ( MANAGER_ID, WAITING_ID, SILENT_ID ):
        outside = _card( page, session_id ).evaluate( """card => { const copy = card.cloneNode( true );
            copy.querySelectorAll( '.fleet-map-topics' ).forEach( n => n.remove() ); return copy.textContent; }""" )
        assert "🙋" not in outside, f"the emoji is outside the topics of {session_id}: {outside!r}"
    assert _card( page, MANAGER_ID ).get_by_test_id( "fleet-map-topic" ).count() == 0
    # The topics take their own row under the header, so the headline is not squeezed beside them.
    headline = waiting.get_by_test_id( "fleet-map-card-headline" ).bounding_box()
    assert topics.first.bounding_box()[ "y" ] >= headline[ "y" ] + headline[ "height" ] - 1


def test_refresh_asks_once_shows_each_card_asking_and_starts_the_cooldown( logged_in_page, client_url ):
    page  = logged_in_page
    calls = _open( page, client_url )
    button = page.get_by_test_id( "fleet-map-refresh-btn" )
    assert page.get_by_test_id( "fleet-map-stop-btn" ).is_hidden()
    button.click( timeout=PAINT_MS )
    page.locator( f"[data-testid=fleet-map-card][data-session-id='{WAITING_ID}'][data-refresh-state=asking]" ).wait_for( timeout=PAINT_MS )
    assert _card( page, SILENT_ID ).get_attribute( "data-refresh-state" ) == "asking"
    assert _card( page, MANAGER_ID ).get_attribute( "data-refresh-state" ) == "idle"
    assert button.is_disabled(), "the cooldown disables the button"
    page.get_by_test_id( "fleet-map-stop-btn" ).click( timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-stop-btn" ).wait_for( state="hidden", timeout=PAINT_MS )
    assert calls == [ "GET map", "POST refresh" ]


def test_the_clipboard_opens_that_seats_drawer_with_timeline_and_row_link( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url )
    page.locator( f"[data-testid=fleet-map-clipboard-btn][data-session-id='{WAITING_ID}']" ).click( timeout=PAINT_MS )
    drawer = page.get_by_test_id( "fleet-map-drawer" )
    drawer.wait_for( state="visible", timeout=PAINT_MS )
    assert drawer.get_attribute( "data-session-id" ) == WAITING_ID
    text = drawer.inner_text()
    for expected in ( "Tests for section one", "about 40 min left", "Waiting on you: approve “the schema”" ):
        assert expected in text, f"{expected!r} missing from the drawer: {text[ :400 ]!r}"
    kinds = drawer.get_by_test_id( "fleet-map-timeline" ).locator( "[data-kind]" )
    assert [ kinds.nth( i ).get_attribute( "data-kind" ) for i in range( kinds.count() ) ] == [ "done", "current", "estimate" ]
    assert drawer.locator( f"a[href*='/app/tasks/view?row={ROW_ID}']" ).count() >= 1
    page.get_by_test_id( "fleet-map-drawer-close-btn" ).click()
    drawer.wait_for( state="hidden", timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-close-btn" ).click()
    page.get_by_test_id( "fleet-map-overlay" ).wait_for( state="hidden", timeout=PAINT_MS )


def test_a_seats_own_words_are_shown_and_never_run( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url )
    headline = _card( page, WAITING_ID ).get_by_test_id( "fleet-map-card-headline" )
    headline.wait_for( state="visible", timeout=PAINT_MS )
    assert "<img src=x" in headline.inner_text()
    assert page.get_by_test_id( "fleet-map-overlay" ).locator( "img[src=x]" ).count() == 0
    assert page.evaluate( "() => window.__fleetMapRan === undefined" )


def test_a_failed_load_says_so_and_draws_no_cards( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url, status=500, body={ "detail": "boom" } )
    page.get_by_test_id( "fleet-map-error" ).wait_for( state="visible", timeout=PAINT_MS )
    assert page.get_by_test_id( "fleet-map-card" ).count() == 0


def test_one_click_on_the_legacy_globe_after_the_page_loads_opens_the_map( logged_in_page ):
    """Stays red while the legacy globe ignores clicks after the page has loaded."""
    page = logged_in_page
    page.route( "**/api/fleet/map", _fulfill( 200, SNAPSHOT ) )
    page.goto( f"{BASE_URL}{CLIENTS[ 'legacy' ]}" )
    page.get_by_test_id( "fleet-map-globe-btn" ).click( timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-overlay" ).wait_for( state="visible", timeout=5_000 )


# Delays the bundle's manifest inside the page, so the click and a later fix can both still run.
_HOLD_THE_MANIFEST = """
const realFetch = window.fetch.bind( window );
window.fetch = ( input, init ) => String( input && input.url || input ).includes( "dist/multiplexer/manifest.json" )
    ? new Promise( ( resolve ) => setTimeout( resolve, 2000 ) ).then( () => realFetch( input, init ) )
    : realFetch( input, init );
"""


def test_one_click_on_the_multiplexer_globe_before_a_slow_bundle_boots_opens_the_map( logged_in_page ):
    """Stays red while the multiplexer globe is shown before its click is wired."""
    page = logged_in_page
    page.route( "**/api/fleet/map", _fulfill( 200, SNAPSHOT ) )
    page.add_init_script( _HOLD_THE_MANIFEST )
    page.goto( f"{BASE_URL}{CLIENTS[ 'multiplexer' ]}" )
    page.get_by_test_id( "fleet-map-globe-btn" ).click( timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-overlay" ).wait_for( state="visible", timeout=5_000 )


def test_the_globe_shows_when_the_focus_bar_has_no_sender_icons( logged_in_page, client_url ):
    page = logged_in_page          # a fresh user on a cleaned database has no senders
    page.goto( f"{BASE_URL}{client_url}" )
    page.wait_for_load_state( "networkidle" )
    page.locator( "#fleet-map-globe-btn" ).wait_for( state="visible", timeout=PAINT_MS )
    page.wait_for_timeout( 2000 )          # a sender icon can arrive after the network goes quiet
    assert page.locator( "#cc-strip-icons .cc-strip-icon" ).count() == 0, "there are sender icons, so this proves nothing about an empty bar"
    # The legacy bar shows its toggles with no senders; the multiplexer hides its whole bar.
    expected = client_url == CLIENTS[ "legacy" ]
    for button_id in ( "cc-strip-toggle", "cc-hide-inactive-toggle", "cc-keep-place-toggle" ):
        assert page.locator( f"#{button_id}" ).is_visible() is expected, f"#{button_id} visible should be {expected} on an empty bar"


def test_the_answer_link_approves_the_row_from_inside_the_drawer( logged_in_page, client_url ):
    page  = logged_in_page
    posts = []
    page.route( f"**/api/tasks/{ROW_ID}", _fulfill( 200, { "id": ROW_ID, "status": "not_approved", "title": "Approve the schema?" } ) )

    def _transition( route ):
        posts.append( route.request.post_data_json )
        _fulfill( 200, { "item": { "id": ROW_ID, "status": "queued" }, "event": {} } )( route )

    page.route( f"**/api/tasks/{ROW_ID}/transition", _transition )
    _open( page, client_url )
    page.locator( f"[data-testid=fleet-map-clipboard-btn][data-session-id='{WAITING_ID}']" ).click( timeout=PAINT_MS )
    drawer = page.get_by_test_id( "fleet-map-drawer" )
    assert "answer it in its notification card" in drawer.inner_text()
    assert drawer.locator( "a[href^='/app/tasks/approve']" ).count() == 1, "only the approvable question gets a link"
    where = page.url
    drawer.locator( f"a[href='{ANSWER}']" ).click( timeout=PAINT_MS )
    drawer.locator( ".approve-link-approved" ).wait_for( timeout=PAINT_MS )
    assert [ body[ "to_status" ] for body in posts ] == [ "queued" ]
    assert page.url == where, "approving must not leave the page"
    assert page.get_by_test_id( "fleet-map-overlay" ).is_visible()


def test_the_keyboard_closes_the_drawer_then_the_overlay_and_gets_its_place_back( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url )
    clipboard = page.locator( f"[data-testid=fleet-map-clipboard-btn][data-session-id='{WAITING_ID}']" )
    clipboard.press( "Enter", timeout=PAINT_MS )
    drawer = page.get_by_test_id( "fleet-map-drawer" )
    drawer.wait_for( state="visible", timeout=PAINT_MS )
    focused = "() => document.activeElement.getAttribute( 'data-testid' )"
    assert page.evaluate( focused ) == "fleet-map-drawer-close-btn"
    page.keyboard.press( "Escape" )
    drawer.wait_for( state="hidden", timeout=PAINT_MS )
    assert page.get_by_test_id( "fleet-map-overlay" ).is_visible(), "the first Escape closes only the drawer"
    assert page.evaluate( "() => document.activeElement.getAttribute( 'data-session-id' )" ) == WAITING_ID
    page.keyboard.press( "Escape" )
    page.get_by_test_id( "fleet-map-overlay" ).wait_for( state="hidden", timeout=PAINT_MS )
    assert page.evaluate( focused ) == "fleet-map-globe-btn", "focus goes back to what opened the map"


def _refresh_with_no_push( page, client_url, second_read_status, second_read_body ):
    """Open on a controlled clock, press refresh, and send no websocket push. Returns the calls."""
    page.clock.install()
    calls = _open( page, client_url )
    page.get_by_test_id( "fleet-map-refresh-btn" ).click( timeout=PAINT_MS )
    page.locator( f"[data-testid=fleet-map-card][data-session-id='{WAITING_ID}'][data-refresh-state=asking]" ).wait_for( timeout=PAINT_MS )
    page.unroute( "**/api/fleet/map" )

    def _second( route ):
        calls.append( route.request.method + " map" )
        _fulfill( second_read_status, second_read_body )( route )

    page.route( "**/api/fleet/map", _second )
    page.clock.fast_forward( 60_000 )
    assert calls == [ "GET map", "POST refresh" ], "the client must not give up before the reply time"
    page.clock.fast_forward( 36_000 )
    return calls


def test_a_lost_push_is_made_good_by_reading_the_map_again( logged_in_page, client_url ):
    page  = logged_in_page
    truth = copy.deepcopy( SNAPSHOT )
    truth[ "seats" ][ 1 ][ "refresh_state" ], truth[ "seats" ][ 1 ][ "refresh_text" ] = "answered", "3 s ago"
    truth[ "seats" ][ 2 ][ "refresh_state" ], truth[ "seats" ][ 2 ][ "refresh_text" ] = "no_reply", "no reply after 90s"
    calls = _refresh_with_no_push( page, client_url, 200, truth )
    page.locator( f"[data-testid=fleet-map-card][data-session-id='{WAITING_ID}'][data-refresh-state=answered]" ).wait_for( timeout=PAINT_MS )
    assert _card( page, SILENT_ID ).get_attribute( "data-refresh-state" ) == "no_reply"
    assert calls == [ "GET map", "POST refresh", "GET map" ]


def test_a_lost_push_and_a_failed_read_leave_no_card_asking( logged_in_page, client_url ):
    page = logged_in_page
    _refresh_with_no_push( page, client_url, 500, { "detail": "boom" } )
    page.get_by_test_id( "fleet-map-error" ).wait_for( state="visible", timeout=PAINT_MS )
    page.locator( "[data-testid=fleet-map-card][data-refresh-state=asking]" ).wait_for( state="detached", timeout=PAINT_MS )
    assert _card( page, WAITING_ID ).get_attribute( "data-refresh-state" ) == "no_reply"
    assert page.get_by_test_id( "fleet-map-stop-btn" ).is_hidden()


TOPIC_PREFILL = "About “Merge the schema” (row dddddddd): Want to walk me through your blockers?"


def _blocked_manager():
    body = copy.deepcopy( SNAPSHOT )
    body[ "seats" ][ 0 ].update( { "waiting_on_user": True, "message_job_id": "feedc0de", "manager_figure": True,
        "questions": [ _topic( "Waiting on you: act on “Merge the schema”, which is blocked until you do",
                               title="Merge the schema", row=ROW_ID, source="operator_block" ) ] } )
    return body


def _open_the_message( page, client_url, status, answer ):
    """Open the map on a blocked manager and its pop-up, send stubbed. Returns the send URLs."""
    sends = []

    def _notify( route ):
        sends.append( route.request.url )
        _fulfill( status, answer )( route )

    page.route( "**/api/notify?**", _notify )
    _open( page, client_url, body=_blocked_manager() )
    button = page.get_by_test_id( "fleet-map-message-btn" )
    button.wait_for( state="visible", timeout=PAINT_MS )
    assert button.count() == 1, "only the manager's topic gets a message button, not its worker's"
    button.click( timeout=PAINT_MS )
    page.get_by_test_id( "fleet-map-message-popup" ).wait_for( state="visible", timeout=PAINT_MS )
    return sends


def test_the_overlay_is_black_on_white( logged_in_page, client_url ):
    page = logged_in_page
    _open( page, client_url )
    colours = page.locator( ".fleet-map-panel" ).evaluate( "n => [ getComputedStyle( n ).backgroundColor, getComputedStyle( n ).color ]" )
    assert colours == [ "rgb(255, 255, 255)", "rgb(0, 0, 0)" ]


def test_a_blocked_manager_can_be_messaged_from_the_map( logged_in_page, client_url ):
    page  = logged_in_page
    sends = _open_the_message( page, client_url, 200, { "status": "delivered_via_listener", "delivered": True } )
    popup = page.get_by_test_id( "fleet-map-message-popup" )
    text  = page.get_by_test_id( "fleet-map-message-text" )
    assert text.input_value() == TOPIC_PREFILL
    assert page.get_by_test_id( "fleet-map-message-mic-btn" ).is_visible()
    wide  = page.locator( ".fleet-map-panel" ).bounding_box()[ "width" ]
    share = popup.bounding_box()[ "width" ] / wide
    assert 0.2 <= share <= 0.35, f"the pop-up is {share:.0%} of the overlay's width"
    text.fill( "What is stuck?" )
    page.get_by_test_id( "fleet-map-message-send-btn" ).click( timeout=PAINT_MS )
    popup.wait_for( state="detached", timeout=PAINT_MS )
    assert page.get_by_test_id( "fleet-map-notice" ).inner_text() == "Sent to cheech."
    query = parse_qs( urlsplit( sends[ 0 ] ).query )
    assert len( sends ) == 1
    assert query[ "message" ] == [ "What is stuck?" ]
    assert query[ "type" ] == [ "user_initiated_message" ]
    assert query[ "job_id" ] == [ "feedc0de" ]
    assert query[ "target_user" ] == [ "claude.code@lupin.deepily.ai" ]
    assert "@" in query[ "sender_id" ][ 0 ]


# The widths the pop-up was approved at: a quarter of the 1200px panel, or 16rem, plus its padding and border.
@pytest.mark.parametrize( "width, opened", [ ( 1280, 326 ), ( 390, 282 ) ] )
def test_the_pop_up_opens_at_its_approved_width( logged_in_page, client_url, width, opened ):
    page = logged_in_page
    page.set_viewport_size( { "width": width, "height": 900 } )
    _open_the_message( page, client_url, 200, { "delivered": True } )
    popup = page.get_by_test_id( "fleet-map-message-popup" )
    assert popup.bounding_box()[ "width" ] == pytest.approx( opened, abs=1 )
    assert popup.evaluate( "n => parseFloat( n.style.minWidth )" ) == pytest.approx( opened, abs=1 )


def test_a_failed_message_stays_open_and_says_why( logged_in_page, client_url ):
    page = logged_in_page
    _open_the_message( page, client_url, 500, { "detail": "boom" } )
    page.get_by_test_id( "fleet-map-message-send-btn" ).click( timeout=PAINT_MS )
    error = page.get_by_test_id( "fleet-map-message-error" )
    error.wait_for( state="visible", timeout=PAINT_MS )
    assert error.inner_text().startswith( "Not sent:" )
    assert page.get_by_test_id( "fleet-map-message-text" ).input_value() == TOPIC_PREFILL
    page.keyboard.press( "Escape" )
    page.get_by_test_id( "fleet-map-message-popup" ).wait_for( state="detached", timeout=PAINT_MS )
    assert page.get_by_test_id( "fleet-map-overlay" ).is_visible()


# Every visible control whose box overlaps the globe's, by id or tag.
CONTROLS_UNDER_THE_GLOBE = """() => {
    const globe = document.getElementById( 'fleet-map-globe-btn' );
    const g     = globe.getBoundingClientRect();
    const all   = [ ...document.querySelectorAll( 'button, a[href], select, input, textarea, [role=button], [role=switch]' ) ];
    const shown = all.filter( e => e !== globe && e.checkVisibility() && e.getBoundingClientRect().width > 0 );
    return {
        globe_height : g.height,
        controls     : shown.length,
        covered      : shown.filter( e => {
            // Only the part a clipping ancestor leaves on screen can be covered.
            const r = e.getBoundingClientRect();
            const b = { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
            for ( let a = e.parentElement; a && a !== document.body; a = a.parentElement ) {
                if ( getComputedStyle( a ).overflow === 'visible' ) continue;
                const c = a.getBoundingClientRect();
                b.left = Math.max( b.left, c.left ); b.right  = Math.min( b.right, c.right );
                b.top  = Math.max( b.top, c.top );   b.bottom = Math.min( b.bottom, c.bottom );
            }
            if ( b.left >= b.right || b.top >= b.bottom ) return false;
            return b.left < g.right && b.right > g.left && b.top < g.bottom && b.bottom > g.top;
        } ).map( e => e.id || e.tagName ),
    };
}"""


@pytest.mark.parametrize( "width", [ 1280, 390 ] )
def test_the_globe_covers_no_other_control( logged_in_page, client_url, width ):
    """
    The globe overlaps no visible control.

    Ensures:
        - With no sender icons, and Recent Activity open or collapsed, no visible
          control's box overlaps the globe's
    """
    page = logged_in_page
    page.set_viewport_size( { "width": width, "height": 900 } )
    page.goto( f"{BASE_URL}{client_url}", wait_until="networkidle" )
    page.get_by_test_id( "fleet-map-globe-btn" ).wait_for( state="visible", timeout=PAINT_MS )

    def check( state ):
        seen = page.evaluate( CONTROLS_UNDER_THE_GLOBE )
        assert seen[ "globe_height" ] > 0 and seen[ "controls" ] > 0, f"{state}: nothing was measured: {seen}"
        assert seen[ "covered" ] == [], f"{state}: the globe covers {seen[ 'covered' ]}"

    check( "as loaded" )
    if client_url == CLIENTS[ "multiplexer" ]:
        # The overlap only happens while the bar is hidden, and the collapsed panel's
        # header is then the thing directly above it.
        assert page.locator( "#cc-session-strip" ).get_attribute( "hidden" ) is not None, "the focus bar has sender icons"
        page.locator( "#commons-activity-header h5" ).click( timeout=PAINT_MS )
        page.wait_for_selector( "#commons-activity-body.collapsed", state="attached", timeout=PAINT_MS )
        check( "Recent Activity collapsed" )
        page.locator( "#commons-activity-refresh" ).click( timeout=5_000 )

