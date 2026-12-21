#!/usr/bin/env python3
"""
E2E test of the demo video gallery page.

Four demo video folders are written under io/demo-videos on the server's disk. They are a narrated ticket
video, a silent feature demo, a silent ticket video and a silent video that names neither. Their recording
times differ. The page must list them newest first with their release, name, sound state and links, and the
landing page must reach it. An admin gets a microphone on a silent video that can be narrated. It opens a
pop-up whose Yes sends the one narrate request. The test answers that request, so no speech is bought. The shared nav bar must render on the
gallery and on the Narrate page, and a visual snapshot holds the gallery's look. Other releases on the host's disk
are ignored by selecting this test's release.

The folders are removed by fixture teardown and again before they are written.

Venue: :8000, scheduled. It writes under io/demo-videos. It lives in half B, so the suite is `e2e_b`.
Select it with `-k demo_video_gallery`.
"""

import json
import os
import re
import shutil

import pytest
from playwright.sync_api import expect

import cosa.utils.util as cu

from .conftest import BASE_URL
from .test_demo_video_narrate_page import DEMO, _login, _sign_in_with_roles
from .test_visual_regression import park_mouse_for_capture

RELEASE    = "e2e-gallery-page"
ROW        = "e2ede111-0000-4000-8000-000000000001"
TITLE      = "Gallery shows what each video is"
SILENT_ROW = "e2ede112-0000-4000-8000-000000000001"
REFUSAL    = "The recording has no narration.txt yet, so there is nothing to voice."
TIMEOUT_MS = 20_000


@pytest.fixture( scope="function" )
def recordings():
    release = os.path.join( cu.get_project_root(), "io", "demo-videos", RELEASE )
    shutil.rmtree( release, ignore_errors=True )
    made = ( ( "older000", None, None ), ( SILENT_ROW[ :8 ], SILENT_ROW, "A silent ticket video" ), ( DEMO, None, "A silent feature demo" ), ( ROW[ :8 ], ROW, TITLE ) )
    for age, ( name, row_id, title ) in enumerate( made, start=1 ):
        folder = os.path.join( release, name )
        os.makedirs( folder )
        texts = { "video.webm" : "e2e" }
        if title: texts[ "title.txt" ] = title + "\n"
        if row_id: texts[ "timeline.json" ] = json.dumps( { "row_id" : row_id } )
        for file, text in texts.items():
            with open( os.path.join( folder, file ), "w", encoding="utf-8" ) as handle:
                handle.write( text )
        os.utime( os.path.join( folder, "video.webm" ), ( age * 1_000_000, age * 1_000_000 ) )
    with open( os.path.join( release, ROW[ :8 ], "narrated.mp4" ), "w", encoding="utf-8" ) as handle:
        handle.write( "e2e" )
    yield release
    shutil.rmtree( release, ignore_errors=True )


def _stub_entry( name, title, narrate=None, narrated=False, narrating=False ):
    """One entry of a stubbed list; narrate is the query its narrate link carries."""
    return { "release": "v0.2.6", "name": name, "feature_demo": name.startswith( "demo-" ), "title": title, "narrated": narrated, "narrating": narrating,
             "recorded_at": "2026-01-01T12:00:00Z", "narrate_link": f"[Narrate ▶](/app/tasks/narrate?{narrate})" if narrate else None, "row_link": None,
             "narrated_link": "[Narrated](/app/docs?path=lupin/x.mp4)" if narrated else None, "video_link": "[Silent](/app/docs?path=lupin/x.webm)" }


def _open_stubbed_gallery( page, videos ):
    """Sign in as an admin and open the gallery on a list the test made up."""
    _sign_in_with_roles( page, [ "admin" ] )
    page.route( "**/api/demo-videos", lambda route: route.fulfill( status=200, content_type="application/json", body=json.dumps( { "videos": videos } ) ) )
    page.goto( f"{BASE_URL}/app/demo-videos", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "gallery-row" ) ).to_have_count( len( videos ), timeout=TIMEOUT_MS )


def _stub_narrate( page, refusal=None ):
    """Answer every narrate request, queued or refused, and return the list of ids asked for."""
    asked = []

    def handle( route ):
        asked.append( ( route.request.method, route.request.url.split( "/" )[ -2 ] ) )
        body = { "detail": { "code": "refused", "message": refusal } } if refusal else { "job_id": "dn-e2e00000", "status": "waiting", "queue_position": 1 }
        route.fulfill( status=409 if refusal else 200, content_type="application/json", body=json.dumps( body ) )

    page.route( "**/api/demo-videos/*/narrate", handle )
    return asked


def _open_popup( page ):
    """Open the gallery on one silent ticket video and click its microphone."""
    _open_stubbed_gallery( page, [ _stub_entry( SILENT_ROW[ :8 ], "Bold <b>title</b>", f"row={SILENT_ROW}" ) ] )
    page.get_by_test_id( "gallery-narrate" ).click()
    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_visible()


def test_demo_video_gallery_lists_the_videos_newest_first( page, recordings ):
    _sign_in_with_roles( page, [ "admin" ] )
    page.goto( f"{BASE_URL}/app", wait_until="networkidle", timeout=TIMEOUT_MS )
    page.get_by_test_id( "landing-card-demo-videos" ).click()
    rows = page.locator( f"[data-testid='gallery-row'][data-release='{RELEASE}']" )

    expect( rows ).to_have_count( 4, timeout=TIMEOUT_MS )
    newer, demo, older = rows.nth( 0 ), rows.nth( 1 ), rows.nth( 3 )
    expect( newer.locator( "td" ).first ).to_have_text( TITLE )
    expect( older.locator( "td" ).first ).to_have_text( "older000" )
    expect( newer.locator( "td" ).nth( 3 ) ).to_have_text( ROW[ :8 ] )
    expect( newer.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Narrated" )
    expect( newer.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "title", "Narrated" )
    expect( demo.get_by_test_id( "gallery-feature-demo" ) ).to_have_text( "Feature demo" )
    expect( demo.get_by_test_id( "gallery-feature-demo" ) ).to_have_attribute( "title", DEMO )
    expect( newer.locator( "td" ).nth( 5 ).locator( "a" ) ).to_have_text( [ "Narrated", "Silent" ] )
    expect( older.locator( "td" ).nth( 3 ) ).to_have_text( "older000" )
    expect( newer.locator( "td" ).nth( 3 ).locator( "a" ) ).to_have_attribute( "href", f"/app/tasks/view?row={ROW}" )
    expect( older.locator( "td" ).nth( 3 ).locator( "a" ) ).to_have_count( 0 )
    expect( older.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Silent" )
    expect( older.locator( "td" ).nth( 5 ).locator( "a" ) ).to_have_text( "Silent" )
    expect( older.locator( "td" ).nth( 5 ).locator( "a" ) ).to_have_attribute( "href", re.compile( rf"/app/docs\?path=lupin/io/demo-videos/{RELEASE}/older000/video\.webm$" ) )


def test_demo_video_gallery_hides_narrate_from_a_non_admin( page, recordings ):
    _sign_in_with_roles( page, [ "user" ] )
    page.goto( f"{BASE_URL}/app/demo-videos", wait_until="networkidle", timeout=TIMEOUT_MS )
    rows = page.locator( f"[data-testid='gallery-row'][data-release='{RELEASE}']" )

    expect( rows ).to_have_count( 4, timeout=TIMEOUT_MS )
    expect( rows.first.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Narrated" )
    expect( page.get_by_test_id( "gallery-narrate" ) ).to_have_count( 0 )


def test_demo_video_gallery_offers_the_microphone_only_on_a_silent_video_it_can_narrate( page ):
    _open_stubbed_gallery( page, [
        _stub_entry( ROW[ :8 ], "Narrated", f"row={ROW}", narrated=True ),
        _stub_entry( "e2ede113", "Being narrated", f"row={ROW}", narrating=True ),
        _stub_entry( SILENT_ROW[ :8 ], "Silent ticket video", f"row={SILENT_ROW}" ),
        _stub_entry( DEMO, "Silent feature demo", f"demo={DEMO}" ),
        _stub_entry( "older000", "Silent, with no ticket and no demo id" ),
    ] )
    rows = page.get_by_test_id( "gallery-row" )
    assert [ rows.nth( n ).get_by_test_id( "gallery-narrate" ).count() for n in range( 5 ) ] == [ 0, 0, 1, 1, 0 ]
    expect( rows.nth( 2 ).get_by_test_id( "gallery-narrate" ) ).to_have_attribute( "aria-label", "Create a narrated version: Silent ticket video" )


@pytest.mark.parametrize( "name, video_id, title", ( ( SILENT_ROW[ :8 ], SILENT_ROW, "A silent ticket video" ), ( DEMO, DEMO, "A silent feature demo" ) ), ids=( "ticket", "feature-demo" ) )
def test_demo_video_gallery_yes_sends_one_request_for_the_video_the_popup_names( page, recordings, name, video_id, title ):
    asked = _stub_narrate( page )
    _sign_in_with_roles( page, [ "admin" ] )
    page.goto( f"{BASE_URL}/app/demo-videos", wait_until="networkidle", timeout=TIMEOUT_MS )
    row = page.locator( f"[data-testid='gallery-row'][data-release='{RELEASE}']" ).filter( has=page.get_by_test_id( "gallery-title" ).get_by_text( title, exact=True ) )
    row.get_by_test_id( "gallery-narrate" ).click( timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-question" ) ).to_have_text( f"Create a narrated version of “{title}”?" )
    assert asked == []

    page.get_by_test_id( "narrate-yes" ).click()
    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_hidden( timeout=TIMEOUT_MS )
    expect( row.get_by_test_id( "gallery-sound" ) ).to_have_text( "⏳" )
    expect( row.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Being narrated" )
    expect( row.get_by_test_id( "gallery-narrate" ) ).to_have_count( 0 )
    assert asked == [ ( "POST", video_id ) ]
    assert page.url.endswith( "/app/demo-videos" )


@pytest.mark.parametrize( "close", ( "no", "escape", "outside" ) )
def test_demo_video_gallery_closing_the_popup_without_yes_sends_nothing( page, close ):
    asked = _stub_narrate( page )
    _open_popup( page )
    expect( page.get_by_test_id( "narrate-question" ) ).to_contain_text( "Bold <b>title</b>" )      # the title is text, never markup
    expect( page.get_by_test_id( "narrate-no" ) ).to_be_focused()
    if close == "no": page.get_by_test_id( "narrate-no" ).click()
    elif close == "escape": page.keyboard.press( "Escape" )
    else: page.mouse.click( 10, 400 )

    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_hidden()
    expect( page.get_by_test_id( "gallery-narrate" ) ).to_be_focused()
    expect( page.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Silent" )
    assert asked == []


@pytest.mark.parametrize( "press", ( "double-click", "enter-held" ) )
def test_demo_video_gallery_yes_pressed_twice_sends_one_request( page, press ):
    """The answer is held back until every press has landed, so the pop-up stays open."""
    held = []
    page.route( "**/api/demo-videos/*/narrate", lambda route: held.append( route ) )
    _open_popup( page )
    expect( page.get_by_test_id( "narrate-yes" ) ).to_be_enabled()
    with page.expect_request( "**/api/demo-videos/*/narrate" ):
        if press == "double-click":
            page.get_by_test_id( "narrate-yes" ).dblclick( delay=60 )
        else:
            page.get_by_test_id( "narrate-yes" ).focus()
            for _ in range( 6 ):
                page.keyboard.down( "Enter" )       # every one after the first is a key repeat
            page.keyboard.up( "Enter" )

    held[ 0 ].fulfill( status=200, content_type="application/json", body=json.dumps( { "job_id": "dn-e2e00000" } ) )
    expect( page.get_by_test_id( "gallery-sound" ) ).to_have_text( "⏳", timeout=TIMEOUT_MS )
    assert len( held ) == 1


@pytest.mark.parametrize( "press", ( "double-click", "enter-held" ) )
def test_demo_video_gallery_microphone_pressed_twice_only_opens_the_popup( page, press ):
    asked = _stub_narrate( page )
    _open_stubbed_gallery( page, [ _stub_entry( SILENT_ROW[ :8 ], "Silent", f"row={SILENT_ROW}" ) ] )
    if press == "double-click":
        page.get_by_test_id( "gallery-narrate" ).dblclick( delay=60 )
    else:
        page.get_by_test_id( "gallery-narrate" ).focus()
        for _ in range( 6 ):
            page.keyboard.down( "Enter" )
        page.keyboard.up( "Enter" )

    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_visible()
    assert asked == []


@pytest.mark.browser_context_args( viewport={ "width": 390, "height": 844 }, has_touch=True, is_mobile=True )
@pytest.mark.parametrize( "gap_ms", ( 60, 400 ) )
def test_demo_video_gallery_double_tap_on_a_microphone_under_yes_sends_nothing( page, gap_ms ):
    """
    On a phone Yes can open under the finger; one tap half a second later still counts.

    The page's clock is paused and moved by hand, so a slow machine cannot stretch the gap past the half second.
    The browser counts taps by real time, so the test waits that out as well.
    """
    asked = _stub_narrate( page )
    page.clock.install()
    _open_stubbed_gallery( page, [ _stub_entry( f"e2ede{n}", "Cards keep their place", f"row=e2ede{n}-0000-4000-8000-000000000001" ) for n in range( 200, 230 ) ] )
    mic, yes = page.get_by_test_id( "gallery-narrate" ).nth( 14 ), page.get_by_test_id( "narrate-yes" )
    page.clock.pause_at( page.evaluate( "Date.now() + 1000" ) )
    mic.tap()
    spot = yes.bounding_box()
    page.get_by_test_id( "narrate-no" ).tap()
    mic.evaluate( "( el, y ) => { const box = el.getBoundingClientRect(); window.scrollBy( 0, box.y + box.height / 2 - y ); }", spot[ "y" ] + spot[ "height" ] / 2 )
    box  = mic.bounding_box()
    x, y = box[ "x" ] + box[ "width" ] / 2, box[ "y" ] + box[ "height" ] / 2
    assert spot[ "x" ] < x < spot[ "x" ] + spot[ "width" ] and spot[ "y" ] < y < spot[ "y" ] + spot[ "height" ], "the microphone must lie where Yes opens"
    page.wait_for_timeout( 700 )                    # so the taps below are not counted with the ones above
    page.clock.run_for( 450 )                       # the cancelled opening's half second ends during the gap below

    page.touchscreen.tap( x, y )
    page.wait_for_timeout( gap_ms )
    page.clock.run_for( gap_ms )
    page.touchscreen.tap( x, y )
    page.wait_for_timeout( 300 )                    # time for a wrongly sent request to arrive
    assert asked == [], "the double tap bought speech"
    expect( yes ).to_be_disabled()
    page.clock.run_for( 500 - gap_ms )
    expect( yes ).to_be_enabled()
    yes.dispatch_event( "click", { "detail": 2 } )  # a slow double click's second click, after Yes has come on
    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_visible()
    assert asked == []

    page.wait_for_timeout( 700 )                    # a new tap, not a third of the same burst
    page.touchscreen.tap( x, y )
    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_hidden( timeout=TIMEOUT_MS )
    assert asked == [ ( "POST", "e2ede214-0000-4000-8000-000000000001" ) ]


def test_demo_video_gallery_yes_after_a_cancel_narrates_the_second_video_asked_about( page ):
    asked = _stub_narrate( page )
    _open_stubbed_gallery( page, [ _stub_entry( ROW[ :8 ], "First", f"row={ROW}" ), _stub_entry( SILENT_ROW[ :8 ], "Second", f"row={SILENT_ROW}" ) ] )
    first, second = page.get_by_test_id( "gallery-row" ).nth( 0 ), page.get_by_test_id( "gallery-row" ).nth( 1 )
    first.get_by_test_id( "gallery-narrate" ).click()
    page.get_by_test_id( "narrate-no" ).click()
    second.get_by_test_id( "gallery-narrate" ).click()
    expect( page.get_by_test_id( "narrate-question" ) ).to_contain_text( "Second" )
    page.get_by_test_id( "narrate-yes" ).click()

    expect( second.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Being narrated", timeout=TIMEOUT_MS )
    expect( first.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Silent" )
    assert asked == [ ( "POST", SILENT_ROW ) ]


def test_demo_video_gallery_popup_shows_why_the_server_refused_until_no_closes_it( page ):
    _stub_narrate( page, REFUSAL )
    _open_popup( page )
    expect( page.get_by_test_id( "narrate-refusal" ) ).to_be_hidden()
    page.get_by_test_id( "narrate-yes" ).click()

    expect( page.get_by_test_id( "narrate-refusal" ) ).to_have_text( REFUSAL, timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-yes" ) ).to_be_disabled()        # one opening sends one request at most
    page.get_by_test_id( "narrate-no" ).click()
    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_hidden()
    expect( page.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Silent" )
    page.get_by_test_id( "gallery-narrate" ).click()
    expect( page.get_by_test_id( "narrate-yes" ) ).to_be_enabled()
    expect( page.get_by_test_id( "narrate-refusal" ) ).to_be_hidden()      # the last reason does not greet the next question


def test_demo_video_gallery_popup_says_when_the_server_cannot_be_reached( page ):
    page.route( "**/api/demo-videos/*/narrate", lambda route: route.abort() )
    _open_popup( page )
    page.get_by_test_id( "narrate-yes" ).click()
    expect( page.get_by_test_id( "narrate-refusal" ) ).to_contain_text( "The server could not be reached.", timeout=TIMEOUT_MS )


def test_demo_video_gallery_popup_stays_until_a_sent_request_is_answered( page ):
    held = []
    page.route( "**/api/demo-videos/*/narrate", lambda route: held.append( route ) )
    _open_popup( page )
    page.get_by_test_id( "narrate-yes" ).click()
    expect( page.get_by_test_id( "narrate-yes" ) ).to_be_disabled()
    expect( page.get_by_test_id( "narrate-no" ) ).to_be_disabled()
    page.keyboard.press( "Escape" )
    page.mouse.click( 10, 400 )
    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_visible()

    held[ 0 ].fulfill( status=200, content_type="application/json", body=json.dumps( { "job_id": "dn-e2e00000" } ) )
    expect( page.get_by_test_id( "narrate-dialog" ) ).to_be_hidden( timeout=TIMEOUT_MS )
    assert len( held ) == 1


def test_demo_video_gallery_tags_an_explainer_links_its_viewer_and_offers_no_microphone( page ):
    entry = _stub_entry( "demo-20261221T150000Z-aaaa", "How a snooze works", narrated=True )
    entry.update( { "explainer": True, "out_of_date": False, "viewer_link": "[Viewer](/app/explainers/preview?id=demo-20261221T150000Z-aaaa)" } )
    stale = _stub_entry( "demo-20261221T150000Z-bbbb", "Edited since", narrated=False )
    stale.update( { "explainer": True, "out_of_date": True, "viewer_link": "[Viewer](/app/explainers/preview?id=demo-20261221T150000Z-bbbb)", "narrated_link": None } )
    _open_stubbed_gallery( page, [ entry, stale ] )
    expect( page.get_by_test_id( "gallery-explainer" ) ).to_have_count( 2 )
    expect( page.get_by_test_id( "gallery-narrate" ) ).to_have_count( 0 )
    expect( page.get_by_role( "link", name="Viewer" ).first ).to_have_attribute( "href", "/app/explainers/preview?id=demo-20261221T150000Z-aaaa" )
    expect( page.get_by_test_id( "gallery-sound" ).nth( 1 ) ).to_have_attribute( "title", re.compile( "out of date" ) )


@pytest.mark.parametrize( "path", ( "/app/demo-videos", f"/app/tasks/narrate?row={ROW}" ), ids=( "gallery", "narrate" ) )
def test_demo_video_gallery_pages_carry_the_shared_nav( page, path ):
    _login( page )
    page.goto( f"{BASE_URL}{path}", wait_until="networkidle", timeout=TIMEOUT_MS )

    expect( page.locator( "#lupin-nav" ) ).to_be_visible( timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "nav-home-link" ) ).to_be_visible()
    link = page.get_by_test_id( "nav-demo-videos-link" )
    expect( link ).to_have_attribute( "href", "/app/demo-videos" )
    expect( link ).to_have_class( re.compile( "lupin-nav-active" ) if path == "/app/demo-videos" else "lupin-nav-link" )


def test_demo_video_gallery_looks_like_the_other_pages( page, assert_snapshot ):
    """The videos and the signed-in user are fixed here, so no capture depends on this disk."""
    videos = [
        { "release": "v0.2.6", "name": ROW[ :8 ], "title": "Gallery shows what each video is", "narrated": True, "narrating": False, "recorded_at": "2026-01-02T12:00:00Z",
          "narrate_link": f"[Narrate ▶](/app/tasks/narrate?row={ROW})", "row_link": f"[{ROW[ :8 ]}](/app/tasks/view?row={ROW})",
          "narrated_link": "[Narrated](/app/docs?path=lupin/newer.mp4)", "video_link": "[Silent](/app/docs?path=lupin/newer.webm)" },
        { "release": "v0.2.6", "name": "middle00", "title": "A video being narrated now", "narrated": False, "narrating": True, "recorded_at": "2026-01-01T18:00:00Z",
          "narrate_link": f"[Narrate ▶](/app/tasks/narrate?row={ROW})", "row_link": None, "narrated_link": None, "video_link": "[Silent](/app/docs?path=lupin/middle.webm)" },
        { "release": "v0.2.6", "name": "older000", "title": "older000", "narrated": False, "narrating": False, "recorded_at": "2026-01-01T12:00:00Z",
          "narrate_link": f"[Narrate ▶](/app/tasks/narrate?row={SILENT_ROW})", "row_link": None, "narrated_link": None, "video_link": "[Silent](/app/docs?path=lupin/older.webm)" },
    ]
    _sign_in_with_roles( page, [ "admin" ] )
    page.route( "**/api/demo-videos", lambda route: route.fulfill( status=200, content_type="application/json", body=json.dumps( { "videos": videos } ) ) )
    page.route( "**/api/config/client", lambda route: route.fulfill( status=200, content_type="application/json", body=json.dumps( { "app_timezone": "America/New_York" } ) ) )
    page.goto( f"{BASE_URL}/app/demo-videos", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "gallery-row" ) ).to_have_count( 3, timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "gallery-row" ).first.locator( "td" ).nth( 1 ) ).to_have_text( "1/2/2026, 7:00:00 AM" )
    expect( page.get_by_test_id( "gallery-narrate" ) ).to_have_count( 1 )     # on the silent entry only
    narrating = page.get_by_test_id( "gallery-row" ).nth( 1 )
    expect( narrating.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Being narrated" )

    park_mouse_for_capture( page )
    page.evaluate( "() => document.fonts.ready" )
    assert_snapshot( page, name="demo-videos.png" )
