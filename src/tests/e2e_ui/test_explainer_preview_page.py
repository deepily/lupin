#!/usr/bin/env python3
"""
E2E test of the process explainer's preview viewer, /app/explainers/preview?id=<run id>.

The page is the real server's and its bundle is the real one. Every door it calls is answered by the test: the view,
Redraw, Accept and the video file. So no run folder is written, no job is queued, and no judge or speech is bought.
What is checked is what Rick sees and what the page sends.

Venue: :8000, scheduled. It lives in half A, so the suite is `e2e_a`. Select it with `-k explainer_preview`.
"""

import json
import os
import re

import pytest
import requests
from playwright.sync_api import expect

from .conftest import BASE_URL

RUN        = "demo-20200101T000000Z-e2e1"
SHA        = "a" * 64
TIMEOUT_MS = 20_000
PAGE_URL   = f"{BASE_URL}/app/explainers/preview?id={RUN}"
VIDEO      = "/api/docs/file?path=lupin/io/demo-videos/e2e/preview.mp4"


def _login( page ):
    """Put a real login's tokens in the page's storage, as the other e2e pages do."""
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


def _line( number, text, start, **over ):
    return { "number": number, "text": text, "on": [], "result": "pass", "fault": None, "reason": "ok", "acceptance": None, "accepted": False,
             "rests_on": f"r{number}", "start": start, "end": start + 2, **over }


def _view( **over ):
    return {
        "run_id": RUN, "title": "How a snooze works", "stage": "ready", "stopped_because": None, "busy": False, "claim_lost": None,
        "checks": { "result": "refused", "cause": None, "detail": None, "quotes": [] }, "target_seconds": 20, "seconds": 12, "video": VIDEO,
        "scenes_sha256": SHA,
        "scenes": [
            { "name": "a-tap", "quote": "q", "lines": [
                _line( 1, "The phone asks the server to wait.", 4 ),
                _line( 2, "The server keeps the reminder.", 6, result="refused", fault="adds", reason="The page says nothing of keeping." ) ] },
            { "name": "a-restart", "quote": "q", "lines": [ _line( 1, "A restart loses nothing.", 8 ) ] },
        ],
        **over,
    }


class Server:
    """Answers the page's doors in place of the server, and keeps what the page sent."""

    def __init__( self, page ):
        self.views    = [ _view() ]
        self.redraws  = []          # what each Redraw sent
        self.accepts  = []
        self.answers  = []          # ( status, body ) for each Redraw, in turn
        page.route( re.compile( r".*/api/explainers/preview\?.*" ), self.view )
        page.route( re.compile( r".*/api/explainers/redraw\?.*" ), self.redraw )
        page.route( re.compile( r".*/api/explainers/accept\?.*" ), self.accept )
        page.route( re.compile( r".*/api/docs/file\?.*" ), lambda route: route.fulfill( status=200, content_type="video/mp4", body=b"\x00" * 64 ) )

    def view( self, route ):
        body = self.views.pop( 0 ) if len( self.views ) > 1 else self.views[ 0 ]
        route.fulfill( status=200, content_type="application/json", body=json.dumps( body ) )

    def redraw( self, route ):
        self.redraws.append( route.request.post_data_json )
        status, body = self.answers.pop( 0 )
        route.fulfill( status=status, content_type="application/json", body=json.dumps( body ) )

    def accept( self, route ):
        self.accepts.append( route.request.post_data_json )
        given = { "by": "rick@example.com", "at": "2026-12-17T22:00:00+00:00", "rests_on": "r2", "fault": "adds" }
        accepted = _view()
        accepted[ "scenes" ][ 0 ][ "lines" ][ 1 ].update( acceptance=given, accepted=True )
        self.views = [ accepted ]
        route.fulfill( status=200, content_type="application/json", body=json.dumps( { "scene": "a-tap", "line": 2, "acceptance": given } ) )


@pytest.fixture
def server( page ):
    _login( page )
    found = Server( page )
    page.goto( PAGE_URL, wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "explainer-title" ) ).to_have_text( "How a snooze works", timeout=TIMEOUT_MS )
    return found


def _line_row( page, key ):
    return page.locator( f"[data-testid='explainer-line'][data-key='{key}']" )


def _box( page, key ):
    return _line_row( page, key ).get_by_test_id( "explainer-box" )


def test_explainer_preview_lights_the_shown_sentence_and_plays_from_a_click( page, server ):
    expect( page.get_by_test_id( "explainer-video" ) ).to_be_visible()
    page.evaluate( """() => {
        const video = document.querySelector( "[data-testid='explainer-video']" );
        Object.defineProperty( video, "currentTime", { value: 6.5, writable: true, configurable: true } );
        video.play = () => Promise.resolve();
        video.dispatchEvent( new Event( "timeupdate" ) );
    }""" )
    expect( _line_row( page, "a-tap/2" ) ).to_have_class( re.compile( r"\bis-shown\b" ) )
    expect( page.locator( "[data-testid='explainer-line'].is-shown" ) ).to_have_count( 1 )
    _line_row( page, "a-restart/1" ).get_by_test_id( "explainer-play" ).click()
    assert page.evaluate( "() => document.querySelector( \"[data-testid='explainer-video']\" ).currentTime" ) == 8


def test_explainer_preview_redraw_sends_the_boxes_and_follows_the_new_run( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    server.views   = [ _view( stage="queued", busy=True, seconds=None, video=None ), _view() ]
    _box( page, "a-tap/2" ).fill( "The server keeps it. It waits." )
    page.get_by_test_id( "explainer-redraw" ).click()
    expect( page.get_by_test_id( "explainer-stage" ) ).to_have_text( "Your words are saved. The new preview is waiting for its turn." )
    assert server.redraws == [ { "scenes_sha256": SHA, "scenes": [
        { "name": "a-tap", "boxes": [ "The phone asks the server to wait.", "The server keeps it. It waits." ] },
        { "name": "a-restart", "boxes": [ "A restart loses nothing." ] } ] } ]
    expect( page.get_by_test_id( "explainer-redraw" ) ).to_be_disabled()
    expect( page.get_by_test_id( "explainer-stage" ) ).to_have_text( "The preview is ready.", timeout=TIMEOUT_MS )   # the next look, 3 s later


def test_explainer_preview_shows_each_refusal_beside_its_box( page, server ):
    too_long = "This sentence is 150 characters long, and the most is 140."
    server.answers = [ ( 422, { "detail": { "code": "words_refused", "message": "Some words could not be saved. The reason is beside each box; nothing was changed.",
                                            "refusals": [ { "scene": "a-tap", "box": 1, "message": too_long },
                                                          { "scene": "a-restart", "box": 1, "message": "A scene needs at least one sentence." } ] } } ) ]
    _box( page, "a-tap/1" ).fill( "x" * 150 )
    _box( page, "a-restart/1" ).fill( "" )
    page.get_by_test_id( "explainer-redraw" ).click()
    expect( _line_row( page, "a-tap/1" ).get_by_test_id( "explainer-box-refusal" ) ).to_have_text( too_long )
    expect( _line_row( page, "a-restart/1" ).get_by_test_id( "explainer-box-refusal" ) ).to_have_text( "A scene needs at least one sentence." )
    expect( _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-box-refusal" ) ).to_be_hidden()
    expect( _box( page, "a-tap/1" ) ).to_have_value( "x" * 150 )      # the edit stays in its box


def test_explainer_preview_names_the_job_that_holds_the_run( page, server ):
    busy = "Job dn-1234 is working on this run now, so nothing was changed. Wait until it finishes, then press Redraw again."
    server.answers = [ ( 409, { "detail": { "code": "busy", "message": busy, "holder": "dn-1234" } } ) ]
    _box( page, "a-tap/1" ).fill( "The phone asks." )
    page.get_by_test_id( "explainer-redraw" ).click()
    expect( page.get_by_test_id( "explainer-message" ) ).to_have_text( busy )


def test_explainer_preview_warns_before_leaving_unsaved_words( page, server ):
    seen = []
    page.on( "dialog", lambda dialog: ( seen.append( dialog.type ), dialog.dismiss() ) )
    _box( page, "a-tap/1" ).fill( "The phone asks." )
    page.close( run_before_unload=True )
    page.wait_for_timeout( 500 )
    assert seen == [ "beforeunload" ]


def test_explainer_preview_accept_sends_what_the_page_shows( page, server ):
    verdict = _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-verdict" )
    expect( verdict ).to_have_text( "The judge refused this sentence: it says something the explainer does not say. The page says nothing of keeping." )
    _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-accept" ).click()
    expect( verdict ).to_contain_text( "Accepted by rick@example.com at " )
    assert server.accepts == [ { "scene": "a-tap", "line": 2, "rests_on": "r2", "fault": "adds", "reason": "The page says nothing of keeping." } ]
    expect( page.get_by_test_id( "explainer-accept" ) ).to_have_count( 0 )
