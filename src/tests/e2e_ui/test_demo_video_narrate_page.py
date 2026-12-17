#!/usr/bin/env python3
"""
E2E test of the Narrate page and the demo video link on the ticket view page.

A recording and its narration are written under io/demo-videos on the server's disk. The page must
link the silent video, send nothing until the button is pressed, and send one request when it is.
A finished narration's done card must link the narrated video, and the link must open a player.
The narrate request is answered by the test, so no speech is bought. The ticket row is answered
by the test too, so no row is seeded. The status door is the real server's.

The folder is removed by fixture teardown and again before it is written.

Venue: :8000, scheduled. It writes under io/demo-videos. It lives in half B, so the suite is `e2e_b`.
Select it with `-k demo_video_narrate`.
"""

import json
import os
import re
import shutil
from urllib.parse import quote

import pytest
import requests
from playwright.sync_api import expect

import cosa.utils.util as cu

from .conftest import BASE_URL

ROW        = "e2ede000-0000-4000-8000-000000000001"
DEMO       = "demo-20200101T000000Z-e2e0"
RELEASE    = "e2e-narrate-page"
TIMEOUT_MS = 20_000


@pytest.fixture( scope="function" )
def recording( request ):
    """A recorded, silent video's folder: the row's, or the one a test names."""
    release = os.path.join( cu.get_project_root(), "io", "demo-videos", RELEASE )
    shutil.rmtree( release, ignore_errors=True )
    folder = os.path.join( release, getattr( request, "param", ROW[ :8 ] ) )
    os.makedirs( folder )
    for name in ( "video.webm", "narration.txt" ):
        with open( os.path.join( folder, name ), "w", encoding="utf-8" ) as handle:
            handle.write( "e2e" )
    yield folder
    shutil.rmtree( release, ignore_errors=True )


def _login( page ):
    email    = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL" )
    password = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" )
    if not email or not password:
        raise ValueError( "Set LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL and LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" )
    resp = requests.post( f"{BASE_URL}/auth/login", json={ "email": email, "password": password }, timeout=10 )
    assert resp.status_code == 200, f"login failed: {resp.status_code} {resp.text}"
    tokens = resp.json()[ "tokens" ]
    page.context.add_init_script(
        f"window.localStorage.setItem('lupin_access_token', {json.dumps( tokens[ 'access_token' ] )});"
        f"window.localStorage.setItem('lupin_refresh_token', {json.dumps( tokens[ 'refresh_token' ] )});"
    )


def _sign_in_with_roles( page, roles ):
    """
    Sign in, then fix the roles the page reads.

    The shared test account is not an admin on every server.

    Requires:
        - page has not loaded a Lupin page yet

    Ensures:
        - every page loaded afterwards reads exactly these roles for the signed-in user
    """
    _login( page )
    user = json.dumps( { "email" : "frozen@example.test", "roles" : roles } )
    page.context.add_init_script( f"window.localStorage.setItem('user_data', {json.dumps( user )});" )


def _answer_narrate( page, posted, video_id=r"[0-9a-f-]{36}" ):
    def handle( route ):
        posted.append( route.request.method )
        route.fulfill( status=200, content_type="application/json", body=json.dumps( { "job_id": "dn-e2e00000" } ) )

    page.route( re.compile( rf".*/api/demo-videos/{video_id}/narrate$" ), handle )


def test_demo_video_narrate_page_buys_only_on_the_button( page, recording ):
    posted = []
    _login( page )
    _answer_narrate( page, posted )
    page.goto( f"{BASE_URL}/app/tasks/narrate?row={ROW}", wait_until="networkidle", timeout=TIMEOUT_MS )

    expect( page.get_by_test_id( "narrate-state" ) ).to_have_text( "Not narrated yet.", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-silent" ) ).to_have_attribute( "href", re.compile( r"/app/docs\?path=lupin/io/demo-videos/.*video\.webm$" ) )
    expect( page.get_by_test_id( "narrate-narrated" ) ).to_be_hidden()
    assert posted == []

    page.get_by_test_id( "narrate-button" ).click()
    expect( page.get_by_test_id( "narrate-result" ) ).to_contain_text( "dn-e2e00000", timeout=TIMEOUT_MS )
    assert posted == [ "POST" ]


def test_demo_video_narrate_link_shows_on_the_ticket_view( page, recording ):
    _login( page )
    row = { "title": "E2E narrate row", "priority": "P1", "owner_persona": "e2e", "status": "queued", "body": "body" }
    page.route( f"**/api/tasks/{ROW}", lambda route: route.fulfill( status=200, content_type="application/json", body=json.dumps( row ) ) )
    page.goto( f"{BASE_URL}/app/tasks/view?row={ROW}", wait_until="networkidle", timeout=TIMEOUT_MS )

    link = page.get_by_test_id( "task-view-demo" ).locator( "a" )
    expect( link ).to_have_attribute( "href", f"/app/tasks/narrate?row={ROW}", timeout=TIMEOUT_MS )


def test_demo_video_narrate_done_card_link_opens_the_video( page, recording ):
    """A finished narration's done card links the mp4, and the link opens a video player."""
    folder = f"demo-videos/{RELEASE}/{ROW[ :8 ]}"
    with open( os.path.join( recording, "narrated.mp4" ), "wb" ) as handle:
        handle.write( b"e2e" )
    # The queue's listing is answered here: a real done job would have to buy speech.
    card = {
        "job_id"        : "dn-e2e00001",
        "agent_type"    : "demo_narration",
        "question_text" : "[Narrate demo video] e2e",
        "status"        : "completed",
        "timestamp"     : "2026-12-16T12:00:00-05:00",
        "report_path"   : f"{folder}/narrated.mp4",
        "abstract"      : f"Narrated demo video: [Narrated video](/app/docs?path=lupin/io/{folder}/narrated.mp4)",
    }
    _login( page )
    page.route( "**/api/get-queue/done*", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps( { "done_jobs_metadata": [ card ] } ) ) )
    page.goto( f"{BASE_URL}/app/notifications?classic=1", wait_until="networkidle", timeout=TIMEOUT_MS )
    page.get_by_test_id( "notifications-queue-done" ).locator( ".queue-header" ).click()

    link = page.locator( "#done-jobs-container a.report-link-btn" )
    expect( link ).to_have_attribute( "href", f"/app/docs?path={quote( card[ 'report_path' ], safe='' )}", timeout=TIMEOUT_MS )

    page.goto( f"{BASE_URL}{link.get_attribute( 'href' )}", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.locator( ".doc-viewer-media video" ) ).to_be_attached( timeout=TIMEOUT_MS )


def test_demo_video_narrate_page_shows_its_error_and_keeps_its_card_still( page, recording ):
    _login( page )
    page.goto( f"{BASE_URL}/app/tasks/narrate?row=bad", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-error" ) ).to_be_visible( timeout=TIMEOUT_MS )

    page.goto( f"{BASE_URL}/app/tasks/narrate?row={ROW}", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-error" ) ).to_be_hidden()
    card = page.get_by_test_id( "narrate-row" ).locator( ".admin-card" )
    card.hover()
    expect( card ).to_have_css( "transform", "none" )


@pytest.mark.parametrize( "recording", [ DEMO ], indirect=True )
def test_demo_video_narrate_page_takes_a_feature_demo_from_the_gallery( page, recording ):
    """The gallery tags a demo with no ticket, and its page buys only on the button."""
    posted = []
    _sign_in_with_roles( page, [ "admin" ] )
    _answer_narrate( page, posted, DEMO )
    page.goto( f"{BASE_URL}/app/demo-videos", wait_until="networkidle", timeout=TIMEOUT_MS )
    row = page.locator( f"[data-testid='gallery-row'][data-release='{RELEASE}']" )
    expect( row.get_by_test_id( "gallery-feature-demo" ) ).to_have_text( "Feature demo", timeout=TIMEOUT_MS )
    expect( row.get_by_test_id( "gallery-feature-demo" ) ).to_have_attribute( "title", DEMO )
    expect( row.get_by_test_id( "gallery-narrate" ) ).to_have_attribute( "href", f"/app/tasks/narrate?demo={DEMO}" )

    page.goto( f"{BASE_URL}/app/tasks/narrate?demo={DEMO}", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-state" ) ).to_have_text( "Not narrated yet.", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-silent" ) ).to_have_attribute( "href", re.compile( rf"/{DEMO}/video\.webm$" ) )
    assert posted == []
    page.get_by_test_id( "narrate-button" ).click()
    expect( page.get_by_test_id( "narrate-result" ) ).to_contain_text( "dn-e2e00000", timeout=TIMEOUT_MS )
    assert posted == [ "POST" ]


@pytest.mark.parametrize( "query, words", [ ( "demo=demo-1", "does not name a full ticket id or a demo" ), ( "", "does not name a full ticket id or a demo" ),
                                            ( f"demo={DEMO}", "This demo has no recorded video." ), ( f"row={ROW}", "This ticket has no recorded demo video." ) ] )
def test_demo_video_narrate_page_says_when_there_is_nothing_to_narrate( page, query, words ):
    shutil.rmtree( os.path.join( cu.get_project_root(), "io", "demo-videos", RELEASE ), ignore_errors=True )
    _login( page )
    page.goto( f"{BASE_URL}/app/tasks/narrate?{query}", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-error" ) ).to_contain_text( words, timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "narrate-row" ) ).to_be_hidden()
