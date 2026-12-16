#!/usr/bin/env python3
"""
E2E test of the Narrate page and the demo video link on the ticket view page.

A recording and its narration are written under io/demo-videos on the server's disk. The page must
link the silent video, send nothing until the button is pressed, and send one request when it is.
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

import pytest
import requests
from playwright.sync_api import expect

import cosa.utils.util as cu

from .conftest import BASE_URL

ROW        = "e2ede000-0000-4000-8000-000000000001"
RELEASE    = "e2e-narrate-page"
TIMEOUT_MS = 20_000


@pytest.fixture( scope="function" )
def recording():
    release = os.path.join( cu.get_project_root(), "io", "demo-videos", RELEASE )
    shutil.rmtree( release, ignore_errors=True )
    folder = os.path.join( release, ROW[ :8 ] )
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


def _answer_narrate( page, posted ):
    def handle( route ):
        posted.append( route.request.method )
        route.fulfill( status=200, content_type="application/json", body=json.dumps( { "job_id": "dn-e2e00000" } ) )

    page.route( re.compile( r".*/api/demo-videos/[0-9a-f-]{36}/narrate$" ), handle )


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
