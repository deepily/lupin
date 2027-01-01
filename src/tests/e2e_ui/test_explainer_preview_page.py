#!/usr/bin/env python3
"""
E2E test of the process explainer's preview viewer, /app/explainers/preview?id=<run id>.

The page is the real server's and its bundle is the real one. The first group of tests answers every door the page
calls: the view, Submit, Accept and the video file. So what is checked is what Rick sees and what the page sends.

The second group uses the real doors on a real run folder. The folder is made from the committed cascaded-review
scene file, under io/demo-videos/e2e-explainer-viewer/, and teardown removes it. Its explainer is in
planning-is-prompting, which the test server serves. The run is a dry run. So the job a Submit queues has a stand-in
judge pass every line, and draws nothing: no AGY call and no speech. Each test removes the job it queued. These tests
sign in as the e2e admin, because the explainer doors answer only an admin.

One run is not a dry run: its drawing names a function, and its checks are passed by the stand-in judge. Narrate on it
writes the pins into the run's scene copy and queues the narration, which teardown removes before the queue is free.

The second Submit is refused because the first Submit's job holds the run. The job holds it while it waits in the
queue. It waits for the whole test, because this suite holds the test server's queue in monopolize mode.

Venue: :8000, scheduled. It writes under io/demo-videos and queues jobs. It lives in half A, so the suite is `e2e_a`.
Select it with `-k explainer_preview`.
"""

import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest
import requests
from playwright.sync_api import expect

import cosa.utils.util as cu
from cosa.agents.process_explainer import architecture_check, checks, run_folder as runs
from cosa.agents.process_explainer.job import _stand_in_judge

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


SETTINGS = { "pause": None, "key_point": "", "key_point_page": False }   # a scene whose file says none


def _line( number, text, start, **over ):
    return { "number": number, "text": text, "speaker": "Mr. Radio", "written_by": None, "on": [], "result": "pass", "fault": None, "reason": "ok", "acceptance": None, "accepted": False,
             "rests_on": f"r{number}", "start": start, "end": start + 2, "narrated_start": None, "narrated_end": None, **over }


def _view( **over ):
    return {
        "run_id": RUN, "notes": None, "may_narrate": True, "why_not": None, "narrated": False, "narrated_video": None, "title": "How a snooze works", "stage": "ready", "stopped_because": None, "busy": False, "claim_lost": None,
        "checks": { "result": "refused", "cause": None, "detail": None, "quotes": [] }, "target_seconds": 20, "seconds": 12, "video": VIDEO,
        "scenes_sha256": SHA, "speakers": [ "Maria", "Mr. Radio" ], "default_pause": 1.0, "key_point_limit": 60,
        "scenes": [
            { "name": "a-tap", "quote": "q", **SETTINGS, "lines": [
                _line( 1, "The phone asks the server to wait.", 4 ),
                _line( 2, "The server keeps the reminder.", 6, result="refused", fault="adds", reason="The page says nothing of keeping." ) ] },
            { "name": "a-restart", "quote": "q", **SETTINGS, "lines": [ _line( 1, "A restart loses nothing.", 8 ) ] },
        ],
        **over,
    }


class Server:
    """Answers the page's doors in place of the server, and keeps what the page sent."""

    def __init__( self, page ):
        self.views    = [ _view() ]
        self.submits  = []          # what each Submit sent
        self.accepts  = []
        self.narrates = []          # one entry for each Narrate request that left the page; the route answers it, so no server run starts
        self.answers  = []          # ( status, body ) for each Submit, in turn
        page.route( re.compile( r".*/api/explainers/preview\?.*" ), self.view )
        page.route( re.compile( r".*/api/explainers/submit\?.*" ), self.submit )
        page.route( re.compile( r".*/api/explainers/accept\?.*" ), self.accept )
        page.route( re.compile( r".*/api/explainers/narrate\?.*" ), self.narrate )
        page.route( re.compile( r".*/api/docs/file\?.*" ), lambda route: route.fulfill( status=200, content_type="video/mp4", body=b"\x00" * 64 ) )

    def view( self, route ):
        body = self.views.pop( 0 ) if len( self.views ) > 1 else self.views[ 0 ]
        route.fulfill( status=200, content_type="application/json", body=json.dumps( body ) )

    def submit( self, route ):
        self.submits.append( route.request.post_data_json )
        status, body = self.answers.pop( 0 )
        route.fulfill( status=status, content_type="application/json", body=json.dumps( body ) )

    def narrate( self, route ):
        self.narrates.append( route.request.url )
        route.fulfill( status=200, content_type="application/json", body=json.dumps( { "job_id": "dn-e2e", "status": "waiting", "queue_position": 1 } ) )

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


def _tab( page, scene ):
    return page.locator( f"[data-testid='explainer-tab'][data-scene='{scene}']" )


def _box( page, key ):
    """The box of one sentence, with its scene's tab chosen, since one scene shows at a time."""
    _tab( page, key.partition( "/" )[ 0 ] ).click()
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
    _tab( page, "a-restart" ).click()
    _line_row( page, "a-restart/1" ).get_by_test_id( "explainer-play" ).click()
    assert page.evaluate( "() => document.querySelector( \"[data-testid='explainer-video']\" ).currentTime" ) == 8


def test_explainer_preview_shows_one_scene_at_a_time_beside_the_video( page, server ):
    page.set_viewport_size( { "width": 1366, "height": 768 } )
    first, second = _tab( page, "a-tap" ), _tab( page, "a-restart" )
    expect( first ).to_have_attribute( "aria-selected", "true" )
    expect( _line_row( page, "a-restart/1" ) ).to_be_hidden()
    second.click()
    expect( _line_row( page, "a-restart/1" ) ).to_be_visible()
    expect( _line_row( page, "a-tap/1" ) ).to_be_hidden()
    second.press( "ArrowRight" )
    expect( page.get_by_test_id( "explainer-tab-opening" ) ).to_be_focused()   # it is the first tab, so the last one wraps to it
    page.get_by_test_id( "explainer-tab-opening" ).press( "ArrowRight" )
    expect( first ).to_be_focused()
    expect( first ).to_have_attribute( "aria-selected", "true" )
    expect( page.get_by_test_id( "explainer-video" ) ).to_be_in_viewport()
    expect( _line_row( page, "a-tap/1" ) ).to_be_in_viewport()
    expect( page.get_by_test_id( "explainer-submit" ) ).to_be_in_viewport()
    note = page.locator( "[data-testid='explainer-note'][data-scene='a-tap']" )
    expect( note ).to_be_in_viewport()
    assert note.bounding_box()[ "width" ] > 400, "the note box takes the width of the words side"


def test_explainer_preview_keeps_unsent_words_through_a_reload( page, server ):
    _box( page, "a-restart/1" ).fill( "A restart loses nothing at all." )
    page.on( "dialog", lambda dialog: dialog.accept() )     # the browser's own warning about leaving
    page.reload( wait_until="networkidle" )
    expect( _box( page, "a-restart/1" ) ).to_have_value( "A restart loses nothing at all.", timeout=TIMEOUT_MS )
    expect( _tab( page, "a-restart" ) ).to_have_attribute( "data-unsent", "true" )


NARRATED = "/api/docs/file?path=lupin/io/demo-videos/e2e/narrated.mp4"


def _narrated_view( **over ):
    """A narrated run whose sentences start at other moments than in the preview."""
    view = _view( narrated=True, narrated_video=NARRATED, may_narrate=False, **over )
    lines = [ line for scene in view[ "scenes" ] for line in scene[ "lines" ] ]
    for line, ( start, end ) in zip( lines, [ ( 4, 7 ), ( 7, 9 ), ( 9, 11 ) ] ):
        line.update( narrated_start=start, narrated_end=end )
    return view


def test_explainer_preview_plays_the_narrated_video_and_can_change_to_the_silent_preview( page, server ):
    asked = []
    page.on( "request", lambda request: asked.append( request.url ) if "/api/docs/file?" in request.url else None )
    server.views = [ _narrated_view() ]
    page.reload( wait_until="networkidle" )
    playing = page.get_by_test_id( "explainer-playing" )
    button  = page.get_by_test_id( "explainer-switch" )
    expect( playing ).to_have_text( "Playing the narrated video, with sound.", timeout=TIMEOUT_MS )
    expect( button ).to_have_text( "Play the silent preview" )
    assert asked[ -1 ].endswith( "narrated.mp4" )
    page.evaluate( """() => { document.querySelector( "[data-testid='explainer-video']" ).play = () => Promise.resolve(); }""" )
    play = _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-play" )
    seconds = "() => document.querySelector( \"[data-testid='explainer-video']\" ).currentTime"
    page.evaluate( """() => Object.defineProperty( document.querySelector( "[data-testid='explainer-video']" ), "currentTime", { value: 0, writable: true, configurable: true } )""" )
    play.click()
    assert page.evaluate( seconds ) == 7
    button.click()
    expect( playing ).to_have_text( "Playing the silent preview. It has no sound." )
    expect( button ).to_have_text( "Play the narrated video" )
    page.wait_for_load_state( "networkidle" )
    assert asked[ -1 ].endswith( "preview.mp4" )
    play.click()
    assert page.evaluate( seconds ) == 6


def test_explainer_preview_keeps_the_silent_preview_when_the_narration_is_out_of_date( page, server ):
    server.views = [ _view( narrated=False, narrated_video=NARRATED ) ]
    page.reload( wait_until="networkidle" )
    expect( page.get_by_test_id( "explainer-playing" ) ).to_have_text( "Playing the silent preview. The narrated video is out of date, so it is not played.", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "explainer-switch" ) ).to_be_hidden()


def test_explainer_preview_submit_sends_every_scene_and_follows_the_new_run( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    server.views   = [ _view( stage="queued", busy=True, seconds=None, video=None ), _view() ]
    _box( page, "a-tap/2" ).fill( "The server keeps it. It waits." )
    _line_row( page, "a-tap/1" ).get_by_test_id( "explainer-speaker" ).select_option( "Maria" )
    page.get_by_test_id( "explainer-submit" ).click()
    expect( page.get_by_test_id( "explainer-stage" ) ).to_have_text( "Your words are saved. The new preview is waiting for its turn." )
    assert server.submits == [ { "scenes_sha256": SHA, "dropped": [], "add_to_document": [], "scenes": [
        { "name": "a-tap", "boxes": [ "The phone asks the server to wait.", "The server keeps it. It waits." ], "speakers": [ "Maria", "Mr. Radio" ], "note": "", **SETTINGS },
        { "name": "a-restart", "boxes": [ "A restart loses nothing." ], "speakers": [ "Mr. Radio" ], "note": "", **SETTINGS } ] } ]
    expect( page.get_by_test_id( "explainer-submit" ) ).to_be_disabled()
    expect( page.get_by_test_id( "explainer-stage" ) ).to_have_text( "The preview is ready.", timeout=TIMEOUT_MS )   # the next look, 3 s later


def test_explainer_preview_adds_moves_and_removes_a_sentence_and_sends_the_order( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    _tab( page, "a-tap" ).click()
    _line_row( page, "a-tap/1" ).get_by_test_id( "explainer-add" ).click()
    added = page.locator( "[data-testid='explainer-scene'][data-scene='a-tap'] [data-testid='explainer-line'][data-source='']" )
    added.get_by_test_id( "explainer-box" ).fill( "Why does it wait?" )
    added.get_by_test_id( "explainer-speaker" ).select_option( "Maria" )
    added.get_by_test_id( "explainer-up" ).click()
    _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-remove" ).click()
    expect( _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-box" ) ).to_be_hidden()
    expect( _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-undo" ) ).to_be_visible()
    page.get_by_test_id( "explainer-submit" ).click()
    expect( page.get_by_test_id( "explainer-message" ) ).to_be_hidden()
    sent = server.submits[ 0 ][ "scenes" ][ 0 ]
    assert ( sent[ "boxes" ], sent[ "speakers" ], sent[ "sources" ] ) == (
        [ "Why does it wait?", "The phone asks the server to wait." ], [ "Maria", "Mr. Radio" ], [ None, 1 ] )
    assert "sources" not in server.submits[ 0 ][ "scenes" ][ 1 ]


def test_explainer_preview_sends_a_scenes_pause_and_key_point( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    _tab( page, "a-tap" ).click()
    pause = page.locator( "[data-testid='explainer-pause'][data-scene='a-tap']" )
    expect( pause ).to_have_attribute( "placeholder", "1" )
    pause.fill( "2.5" )
    page.locator( "[data-testid='explainer-point'][data-scene='a-tap']" ).fill( "Ask, then wait." )
    page.locator( "[data-testid='explainer-page'][data-scene='a-tap']" ).select_option( "page" )
    expect( page.get_by_test_id( "explainer-submit" ) ).to_be_in_viewport()
    page.get_by_test_id( "explainer-submit" ).click()
    expect( page.get_by_test_id( "explainer-message" ) ).to_be_hidden()
    sent = server.submits[ 0 ][ "scenes" ][ 0 ]
    assert ( sent[ "pause" ], sent[ "key_point" ], sent[ "key_point_page" ] ) == ( 2.5, "Ask, then wait.", True )


def test_explainer_preview_holds_submit_back_for_a_half_typed_pause( page, server ):
    _tab( page, "a-tap" ).click()
    pause = page.locator( "[data-testid='explainer-pause'][data-scene='a-tap']" )
    pause.press_sequentially( "-" )           # the browser gives such a box the value ""
    _tab( page, "a-restart" ).click()
    page.get_by_test_id( "explainer-submit" ).click()
    expect( page.get_by_test_id( "explainer-message" ) ).to_contain_text( "The pause of the scene a-tap is not a number" )
    expect( pause ).to_be_visible()           # its tab is chosen again
    assert server.submits == []


def test_explainer_preview_offers_keep_mine_for_a_doubt_about_a_typed_key_point( page, server ):
    check = { "number": 3, "written_by": "rick@example.com", "result": "refused", "fault": "adds", "reason": "The page does not say it.",
              "acceptance": None, "accepted": False, "rests_on": "k1" }
    view = _view()
    view[ "scenes" ][ 0 ].update( key_point="Ask, then wait.", key_point_check=check )
    server.views = [ view ]
    page.reload( wait_until="networkidle" )
    _tab( page, "a-tap" ).click()
    keep = page.get_by_test_id( "explainer-key-check" ).get_by_test_id( "explainer-accept" )
    expect( keep ).to_have_text( "Keep mine" )
    expect( page.get_by_test_id( "explainer-key-check" ) ).to_contain_text( "The checker doubts your words" )
    keep.click()
    expect( page.get_by_test_id( "explainer-title" ) ).to_be_visible()
    page.wait_for_timeout( 500 )
    assert server.accepts == [ { "scene": "a-tap", "line": 3, "rests_on": "k1", "fault": "adds", "reason": "The page does not say it." } ]


def test_explainer_preview_moves_a_tab_by_dragging_and_drops_a_scene( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    _tab( page, "a-restart" ).drag_to( _tab( page, "a-tap" ) )
    expect( page.get_by_test_id( "explainer-tab" ).first ).to_have_attribute( "data-scene", "a-restart" )
    _tab( page, "a-tap" ).click()
    page.get_by_role( "button", name="Drop this scene" ).click()
    expect( page.locator( "[data-testid='explainer-scene'][data-dropped] [data-testid='explainer-scene-gone']" ) ).to_be_visible()
    page.get_by_test_id( "explainer-submit" ).click()
    page.wait_for_timeout( 500 )
    assert [ one[ "name" ] for one in server.submits[ 0 ][ "scenes" ] ] == [ "a-restart" ]
    assert server.submits[ 0 ][ "dropped" ] == [ "a-tap" ]


def test_explainer_preview_sends_the_opening_tabs_title_and_topic( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    server.views   = [ _view( title_card={ "heading": "Snooze", "lines": [], "topic": None }, greetings=[ { "speaker": "Maria", "text": "Welcome." } ] ) ]
    page.reload( wait_until="networkidle", timeout=TIMEOUT_MS )
    opening = page.get_by_test_id( "explainer-tab-opening" )
    expect( page.locator( "[data-testid='explainer-tabs'] > *" ).first ).to_have_attribute( "data-testid", "explainer-tab-opening" )
    expect( page.get_by_test_id( "explainer-opening" ) ).to_be_hidden()   # the first scene is still the one shown
    opening.click()
    expect( page.get_by_test_id( "explainer-greeting" ) ).to_have_text( "Maria: Welcome." )
    page.get_by_test_id( "explainer-topic" ).fill( "Why two taps." )
    expect( opening ).to_have_attribute( "data-unsent", "true" )
    page.get_by_test_id( "explainer-submit" ).click()
    page.wait_for_timeout( 500 )
    assert server.submits[ 0 ][ "title_card" ] == { "heading": "Snooze", "lines": [], "topic": "Why two taps." }


def test_explainer_preview_moves_a_scene_with_the_arrows( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    _tab( page, "a-restart" ).click()
    page.get_by_role( "button", name="Move this scene earlier" ).click()
    expect( page.get_by_test_id( "explainer-tab" ).first ).to_have_attribute( "data-scene", "a-restart" )
    page.get_by_role( "button", name="Move this scene later" ).click()
    expect( page.get_by_test_id( "explainer-tab" ).first ).to_have_attribute( "data-scene", "a-tap" )
    page.get_by_role( "button", name="Move this scene earlier" ).click()
    page.get_by_test_id( "explainer-submit" ).click()
    expect( page.get_by_test_id( "explainer-message" ) ).to_be_hidden()
    assert [ one[ "name" ] for one in server.submits[ 0 ][ "scenes" ] ] == [ "a-restart", "a-tap" ]


def test_explainer_preview_brings_a_dropped_scene_back_with_undo( page, server ):
    server.answers = [ ( 200, { "job_id": "px-1", "status": "waiting", "queue_position": 1 } ) ]
    _box( page, "a-tap/1" ).fill( "The phone asks." )
    gone = page.locator( "[data-testid='explainer-scene'][data-scene='a-tap'] [data-testid='explainer-scene-gone']" )
    page.get_by_role( "button", name="Drop this scene" ).click()
    expect( gone ).to_be_visible()
    page.get_by_role( "button", name="Put this scene back" ).click()
    expect( gone ).to_be_hidden()
    expect( _box( page, "a-tap/1" ) ).to_have_value( "The phone asks." )
    page.get_by_test_id( "explainer-submit" ).click()
    expect( page.get_by_test_id( "explainer-message" ) ).to_be_hidden()
    assert server.submits[ 0 ][ "dropped" ] == []
    assert [ one[ "name" ] for one in server.submits[ 0 ][ "scenes" ] ] == [ "a-tap", "a-restart" ]


def test_explainer_preview_plays_a_scene_from_the_unsent_changes( page, server ):
    asked   = []
    drawing = { "fps": 25, "end": 60, "font": "<style></style>", "captions": [ { "start": 0, "end": 60, "text": "Hello.", "speaker": "Maria" } ],
                "frames": [ { "at": 0, "svg": '<svg viewBox="0 0 16 9"><rect width="16" height="9"/></svg>' } ] }
    page.route( re.compile( r".*/api/explainers/frames\?.*" ), lambda route: ( asked.append( route.request.post_data_json ), route.fulfill( status=200, content_type="application/json", body=json.dumps( drawing ) ) ) )
    _box( page, "a-restart/1" ).fill( "Nothing is lost." )
    page.get_by_role( "button", name="Play this scene with your unsent changes, without sound" ).click()
    expect( page.get_by_test_id( "explainer-instant-caption" ) ).to_have_text( "Maria: Hello." )
    expect( page.get_by_test_id( "explainer-instant-stage" ).locator( "svg" ) ).to_be_visible()
    expect( page.get_by_test_id( "explainer-video" ) ).to_be_hidden()
    assert asked[ 0 ][ "scene" ] == "a-restart"
    assert asked[ 0 ][ "scenes" ][ 1 ][ "boxes" ] == [ "Nothing is lost." ]
    page.get_by_test_id( "explainer-instant-close" ).click()
    expect( page.get_by_test_id( "explainer-video" ) ).to_be_visible()
    expect( _box( page, "a-restart/1" ) ).to_have_value( "Nothing is lost." )
    assert server.submits == []


def test_explainer_preview_lists_open_doubts_and_ticks_one_for_the_document( page, server ):
    view = _view()
    view[ "scenes" ][ 0 ][ "lines" ][ 0 ].update( written_by="rick@example.com", result="refused", fault="adds", reason="Not there.", acceptance=None, accepted=False )
    server.views   = [ view ]
    server.answers = [ ( 200, { "job_id": None, "status": "notes_sent", "queue_position": None } ) ]
    page.reload( wait_until="networkidle" )
    expect( page.get_by_test_id( "explainer-doubts" ) ).to_contain_text( "Scene 1:" )
    expect( page.get_by_test_id( "explainer-doubt-go" ).first ).to_have_css( "text-decoration-line", "underline" )
    _tab( page, "a-tap" ).click()
    page.get_by_label( "Add to the document" ).check()
    page.get_by_test_id( "explainer-submit" ).click()
    page.wait_for_timeout( 500 )
    assert server.submits[ 0 ][ "add_to_document" ] == [ { "scene": "a-tap", "box": 1 } ]


def test_explainer_preview_keep_all_accepts_each_doubt_and_leaves_a_stop( page, server ):
    typed = { "written_by": "rick@example.com", "result": "refused", "fault": "adds", "reason": "Not there." }
    view  = _view()
    view[ "scenes" ][ 0 ][ "lines" ][ 0 ].update( typed )
    view[ "scenes" ][ 1 ][ "lines" ][ 0 ].update( typed )
    accepted = []

    def accept( route ):
        # The view drops each doubt as its acceptance arrives, as the server's does.
        body = route.request.post_data_json
        accepted.append( ( body[ "scene" ], body[ "line" ] ) )
        next( one for one in view[ "scenes" ] if one[ "name" ] == body[ "scene" ] )[ "lines" ][ 0 ][ "accepted" ] = True
        server.views = [ view ]
        route.fulfill( status=200, content_type="application/json", body="{}" )

    page.route( re.compile( r".*/api/explainers/accept\?.*" ), accept )
    server.views = [ view ]
    page.reload( wait_until="networkidle" )
    rows = page.locator( "[data-testid='explainer-doubt']" )
    expect( rows ).to_have_count( 3 )                       # two doubts and the line Claude wrote, which stops the run
    page.get_by_test_id( "explainer-keep-all" ).click()
    expect( rows ).to_have_count( 1 )
    expect( rows ).to_contain_text( "Stops the run" )
    expect( page.get_by_test_id( "explainer-keep-all" ) ).to_have_count( 0 )
    assert accepted == [ ( "a-tap", 1 ), ( "a-restart", 1 ) ]


def test_explainer_preview_shows_each_refusal_beside_its_box( page, server ):
    too_long = "This sentence is 150 characters long, and the most is 140."
    server.answers = [ ( 422, { "detail": { "code": "words_refused", "message": "Some words could not be saved. The reason is beside each box; nothing was changed.",
                                            "refusals": [ { "scene": "a-tap", "box": 1, "message": too_long },
                                                          { "scene": "a-restart", "box": 1, "message": "A scene needs at least one sentence." } ] } } ) ]
    _box( page, "a-tap/1" ).fill( "x" * 150 )
    _box( page, "a-restart/1" ).fill( "" )
    page.get_by_test_id( "explainer-submit" ).click()
    expect( _line_row( page, "a-tap/1" ).get_by_test_id( "explainer-box-refusal" ) ).to_have_text( too_long )
    expect( _line_row( page, "a-tap/1" ).get_by_test_id( "explainer-box-refusal" ) ).to_be_visible()
    expect( _line_row( page, "a-restart/1" ).get_by_test_id( "explainer-box-refusal" ) ).to_have_text( "A scene needs at least one sentence." )
    expect( _line_row( page, "a-tap/2" ).get_by_test_id( "explainer-box-refusal" ) ).to_be_hidden()
    _tab( page, "a-restart" ).click()
    expect( _line_row( page, "a-restart/1" ).get_by_test_id( "explainer-box-refusal" ) ).to_be_visible()
    _tab( page, "a-tap" ).click()
    expect( _box( page, "a-tap/1" ) ).to_have_value( "x" * 150 )      # the edit stays in its box


def test_explainer_preview_names_the_job_that_holds_the_run( page, server ):
    busy = "Job dn-1234 is working on this run now, so nothing was changed. Wait until it finishes, then press Submit again."
    server.answers = [ ( 409, { "detail": { "code": "busy", "message": busy, "holder": "dn-1234" } } ) ]
    _box( page, "a-tap/1" ).fill( "The phone asks." )
    page.get_by_test_id( "explainer-submit" ).click()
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


def test_explainer_preview_narrate_asks_once_no_sends_nothing_and_yes_sends_one_request( page, server ):
    narrate = page.get_by_test_id( "explainer-narrate-start" )
    expect( narrate ).to_be_enabled()
    narrate.click()
    expect( page.get_by_test_id( "explainer-narrate-ask" ) ).to_contain_text( "buys speech and cannot be undone" )
    page.get_by_test_id( "explainer-narrate-no" ).click()
    expect( narrate ).to_be_visible()
    assert server.narrates == []
    narrate.click()
    server.views = [ _view( working=True, progress={ "job": "narration", "step": "waiting", "words": "Waiting in the queue.", "n": None, "of": None, "early": False } ) ]
    page.get_by_test_id( "explainer-narrate-yes" ).click()
    expect( page.get_by_test_id( "explainer-progress-head" ) ).to_have_text( "Waiting in the queue.", timeout=TIMEOUT_MS )
    assert len( server.narrates ) == 1 and server.narrates[ 0 ].endswith( f"/api/explainers/narrate?id={RUN}" )
    expect( narrate ).to_have_count( 0 )


def test_explainer_preview_hears_a_new_pause_without_buying_speech( page, server ):
    sent = []
    page.route( re.compile( r".*/api/explainers/relisten\?.*" ), lambda route: ( sent.append( route.request.post_data_json ),
                route.fulfill( status=200, content_type="application/json", body=json.dumps( { "job_id": "dn-e2e", "status": "waiting", "queue_position": 1 } ) ) ) )
    server.views = [ _view( narrated=True, may_narrate=False, can_relisten=True ) ]
    page.reload( wait_until="networkidle" )
    hear = page.get_by_test_id( "explainer-relisten" )
    expect( hear ).to_be_hidden()
    _tab( page, "a-tap" ).click()
    page.locator( "[data-testid='explainer-pause'][data-scene='a-tap']" ).fill( "3" )
    expect( hear ).to_be_visible()
    _box( page, "a-tap/1" ).fill( "The phone asks." )
    expect( hear ).to_be_hidden()                       # words would need new speech
    _box( page, "a-tap/1" ).fill( "The phone asks the server to wait." )
    server.views = [ _view( narrated=True, may_narrate=False, stage="relistening", busy=True ) ]
    hear.click()
    expect( page.get_by_test_id( "explainer-progress" ) ).to_have_attribute( "data-state", "working", timeout=TIMEOUT_MS )
    assert sent == [ { "scenes_sha256": SHA, "pauses": { "a-tap": 3 } } ]
    assert server.submits == [] and server.narrates == []


def test_explainer_preview_narrate_is_off_while_the_boxes_differ_from_the_checked_words( page, server ):
    _box( page, "a-tap/1" ).fill( "Something else." )
    expect( page.get_by_test_id( "explainer-narrate-start" ) ).to_be_disabled()


def _notes_of( server, **over ):
    return _view( notes={ "sent_at": "2026-12-21T15:00:00+00:00", "texts": { "a-tap": "The arrow points the wrong way.", "a-restart": "" },
                          "answered_by": None, "claude_working": False, **over } )


def test_explainer_preview_notes_are_sent_with_the_edits_and_the_run_turns_read_only( page, server ):
    server.answers = [ ( 200, { "job_id": None, "status": "notes_sent", "queue_position": None } ) ]
    server.views   = [ _notes_of( server ) ]
    _box( page, "a-tap/1" ).fill( "The phone asks." )
    page.locator( "[data-testid='explainer-note'][data-scene='a-tap']" ).fill( "The arrow points the wrong way." )
    page.get_by_test_id( "explainer-submit" ).click()
    expect( page.get_by_test_id( "explainer-notes-state" ) ).to_contain_text( "The new preview follows when Claude has worked on them.", timeout=TIMEOUT_MS )
    sent = server.submits[ 0 ][ "scenes" ][ 0 ]
    assert ( sent[ "boxes" ][ 0 ], sent[ "note" ] ) == ( "The phone asks.", "The arrow points the wrong way." )
    expect( page.locator( "[data-testid='explainer-note'][data-scene='a-tap']" ) ).not_to_be_editable()
    expect( _box( page, "a-tap/1" ) ).not_to_be_editable()
    expect( page.get_by_test_id( "explainer-submit" ) ).to_be_disabled()
    expect( page.get_by_test_id( "explainer-narrate" ) ).to_be_hidden()


def test_explainer_preview_says_whether_claude_is_working_on_the_notes( page, server ):
    server.views = [ _notes_of( server, claude_working=True ) ]
    page.reload( wait_until="networkidle" )
    expect( page.get_by_test_id( "explainer-notes-state" ) ).to_have_text( "Your notes are sent. Claude is working on your notes.", timeout=TIMEOUT_MS )
    server.views = [ _notes_of( server, claude_working=False ) ]
    expect( page.get_by_test_id( "explainer-notes-state" ) ).to_contain_text( "The new preview follows when Claude has worked on them.", timeout=TIMEOUT_MS )


def test_explainer_preview_links_the_new_preview_that_answers_the_notes( page, server ):
    server.views = [ _notes_of( server, answered_by="demo-20261221T180000Z-beef" ) ]
    page.reload( wait_until="networkidle" )
    link = page.get_by_test_id( "explainer-notes-answer" )
    expect( link ).to_have_attribute( "href", "/app/explainers/preview?id=demo-20261221T180000Z-beef", timeout=TIMEOUT_MS )


def _working( step, words, n, of, **over ):
    return _view( stage="drawing", busy=True, working=True, work_started=True, elapsed_seconds=125, seconds=None, video=None,
                  progress={ "job": "preview", "step": step, "words": words, "n": n, "of": of, "early": False }, **over )


def test_explainer_preview_shows_the_live_step_beside_the_video_and_follows_it_to_the_end( page, server ):
    server.views = [ _working( "drawing", "8 of 14 scenes drawn.", 8, 14 ) ]
    page.reload( wait_until="networkidle" )
    panel = page.get_by_test_id( "explainer-progress" )
    expect( page.get_by_test_id( "explainer-progress-head" ) ).to_have_text( "8 of 14 scenes drawn.", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "explainer-progress-bar" ) ).to_have_js_property( "value", 8 )
    expect( page.get_by_test_id( "explainer-progress-time" ) ).to_have_text( "Elapsed 2 min 5 s." )
    expect( page.get_by_test_id( "explainer-progress-left" ) ).to_have_text( "Still to come: joining the video." )
    assert panel.bounding_box()[ "x" ] < page.get_by_test_id( "explainer-tabs" ).bounding_box()[ "x" ]
    server.views = [ _view( work_started=True, changed_sentences=12, seconds=215 ) ]
    expect( panel ).to_have_attribute( "data-state", "ready", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "explainer-progress-head" ) ).to_have_text( "Your new preview is ready." )
    expect( page.get_by_test_id( "explainer-progress-line" ) ).to_have_text( [ "It runs 3 min 35 s.", "12 of your sentences changed.", "The checker has 1 doubt." ] )
    page.get_by_test_id( "explainer-progress-go" ).click()
    expect( page.get_by_test_id( "explainer-doubts" ).locator( "button" ).first ).to_be_focused()


def test_explainer_preview_says_a_failure_with_its_cause( page, server ):
    server.views = [ _view( stage="failed", stopped_because="the drawing broke", work_started=True ) ]
    page.reload( wait_until="networkidle" )
    expect( page.get_by_test_id( "explainer-progress" ) ).to_have_attribute( "data-state", "failed", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "explainer-progress-head" ) ).to_have_text( "This run failed: the drawing broke." )


def test_explainer_preview_says_before_the_press_that_a_ticked_line_goes_to_claude_beside_the_preview( page, server ):
    doubted = _view()
    doubted[ "scenes" ][ 0 ][ "lines" ][ 1 ][ "written_by" ] = "rick@example.com"
    server.views = [ doubted ]
    page.reload( wait_until="networkidle" )
    expect( page.get_by_test_id( "explainer-submit-note" ) ).to_be_hidden()
    _tab( page, "a-tap" ).click()
    page.get_by_test_id( "explainer-add-doc" ).check()
    expect( page.get_by_test_id( "explainer-submit-note" ) ).to_contain_text( "The new preview starts now." )
    expect( page.get_by_test_id( "explainer-add-said" ) ).to_be_visible()


# ---- the real doors, on a real run folder

REAL_RELEASE = "e2e-explainer-viewer"
REAL_RUN     = "demo-20200101T000000Z-e2e2"
REAL_URL     = f"{BASE_URL}/app/explainers/preview?id={REAL_RUN}"
REAL_SOURCE  = "lupin/src/tests/unit/fixtures/process_explainer/cascaded-review.scenes.json"
REAL_CODE    = "planning-is-prompting:workflow.scripts.memento_io.PointerCollision"


class RealRun:
    """A dry run's folder on the test server's disk, and the jobs its tests queued."""

    def __init__( self ):
        root         = Path( cu.get_project_root() )
        self.release = root / "io" / "demo-videos" / REAL_RELEASE
        self.folder  = self.release / REAL_RUN
        self.queued  = []
        shutil.rmtree( self.release, ignore_errors=True )
        self.folder.mkdir( parents=True )
        content = ( root / REAL_SOURCE.partition( "/" )[ 2 ] ).read_bytes()
        runs.start_run( self.folder, "px-e2e-seed", REAL_SOURCE, content, None, True )
        runs.update_run( self.folder, stage=runs.DRY_RUN )

    def lines( self, scene ):
        """The lines of one scene in the run's scene copy, as the server saved them."""
        data = json.loads( ( self.folder / runs.SCENES_NAME ).read_text( encoding="utf-8" ) )
        return next( one for one in data[ "scenes" ] if one[ "name" ] == scene )[ "lines" ]

    def files( self ):
        """Every file of the folder but the lock, by name, with its bytes."""
        return { path.name: path.read_bytes() for path in self.folder.iterdir() if path.is_file() and not path.name.endswith( ".lock" ) }


@pytest.fixture
def real_run( admin_page ):
    run = RealRun()
    yield run
    token = admin_page.evaluate( "() => localStorage.getItem( 'lupin_access_token' )" )
    for job_id in run.queued:
        requests.delete( f"{BASE_URL}/api/queue/todo/{job_id}", headers={ "Authorization": f"Bearer {token}" }, timeout=10 )
    shutil.rmtree( run.release, ignore_errors=True )


def _open_real( page ):
    page.goto( REAL_URL, wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "explainer-title" ) ).to_have_text( "How a cascaded plan review works", timeout=TIMEOUT_MS )


def _submit_from_the_page( page, run ):
    """Press Submit, wait for the real door's answer, and keep any job it queued for teardown."""
    with page.expect_response( re.compile( r".*/api/explainers/submit\\?.*" ), timeout=TIMEOUT_MS ) as answer:
        page.get_by_test_id( "explainer-submit" ).click()
    body = answer.value.json()
    if answer.value.status == 200 and body[ "job_id" ]: run.queued.append( body[ "job_id" ] )
    return answer.value.status, body


def test_explainer_preview_real_two_sentences_in_a_box_become_two_lines_and_a_second_submit_names_the_busy_job( admin_page, real_run ):
    page  = admin_page
    other = page.context.new_page()           # opened before the first Submit, so its own Submit button is still on
    for each in ( page, other ): _open_real( each )
    before_lines = real_run.lines( "a-small-plan" )
    _box( page, "a-small-plan/3" ).fill( "Each section stands alone. Each one can be judged by itself." )
    status, body = _submit_from_the_page( page, real_run )
    assert status == 200, body
    after_lines = real_run.lines( "a-small-plan" )
    assert [ line[ "text" ] for line in after_lines[ 2:4 ] ] == [ "Each section stands alone.", "Each one can be judged by itself." ]
    assert after_lines[ :2 ] == before_lines[ :2 ] and after_lines[ 4: ] == before_lines[ 3: ], "the other lines and their 'on' lists are kept"
    expect( page.locator( "[data-testid='explainer-scene'][data-scene='a-small-plan'] [data-testid='explainer-line']" ) ).to_have_count( 7, timeout=TIMEOUT_MS )

    before = real_run.files()
    _box( other, "one-at-a-time/3" ).fill( "Every finding reaches the human." )
    status, refused = _submit_from_the_page( other, real_run )
    holder = refused[ "detail" ][ "holder" ]
    assert ( status, refused[ "detail" ][ "code" ] ) == ( 409, "busy" ) and holder and body[ "job_id" ].startswith( holder )
    expect( other.get_by_test_id( "explainer-message" ) ).to_contain_text( f"Job {holder} is working on this run now" )
    assert real_run.files() == before, "a refused Submit changes no file"


def test_explainer_preview_real_an_emptied_box_removes_its_line( admin_page, real_run ):
    page = admin_page
    _open_real( page )
    before_lines = real_run.lines( "a-small-plan" )
    _box( page, "a-small-plan/3" ).fill( "" )
    status, body = _submit_from_the_page( page, real_run )
    assert status == 200, body
    assert real_run.lines( "a-small-plan" ) == before_lines[ :2 ] + before_lines[ 3: ]
    expect( page.locator( "[data-testid='explainer-scene'][data-scene='a-small-plan'] [data-testid='explainer-line']" ) ).to_have_count( 5, timeout=TIMEOUT_MS )


def test_explainer_preview_real_notes_are_kept_in_the_folder_and_the_viewer_follows_their_state( admin_page, real_run ):
    page = admin_page
    _open_real( page )
    _tab( page, "a-small-plan" ).click()
    page.locator( "[data-testid='explainer-note'][data-scene='a-small-plan']" ).fill( "The arrow points the wrong way." )
    status, body = _submit_from_the_page( page, real_run )
    assert ( status, body[ "status" ] ) == ( 200, "notes_sent" ), body
    kept = json.loads( ( real_run.folder / "notes.json" ).read_text( encoding="utf-8" ) )
    assert ( kept[ "notes" ][ "a-small-plan" ], kept[ "answered_by" ] ) == ( "The arrow points the wrong way.", None )
    state = page.get_by_test_id( "explainer-notes-state" )
    expect( state ).to_have_text( "Your words and notes are saved. The new preview follows when Claude has worked on them.", timeout=TIMEOUT_MS )
    ( real_run.folder / "waiting" ).touch()                    # a fresh waiting file
    page.reload( wait_until="networkidle" )
    expect( state ).to_have_text( "Your notes are sent. Claude is working on your notes.", timeout=TIMEOUT_MS )
    os.utime( real_run.folder / "waiting", ( 1, 1 ) )          # an old one
    page.reload( wait_until="networkidle" )
    expect( state ).to_have_text( "Your words and notes are saved. The new preview follows when Claude has worked on them.", timeout=TIMEOUT_MS )
    kept[ "answered_by" ] = "demo-20261221T180000Z-beef"
    ( real_run.folder / "notes.json" ).write_text( json.dumps( kept ), encoding="utf-8" )
    page.reload( wait_until="networkidle" )
    expect( page.get_by_test_id( "explainer-notes-answer" ) ).to_have_attribute( "href", "/app/explainers/preview?id=demo-20261221T180000Z-beef", timeout=TIMEOUT_MS )


def _make_narratable_with_code( run ):
    """Turn the seeded folder into a checked run, not a dry one, whose drawing names a function."""
    copy = run.folder / runs.SCENES_NAME
    data = json.loads( copy.read_text( encoding="utf-8" ) )
    data[ "elements" ][ "plan" ][ "one-at-a-time" ][ "source" ] = { "code": REAL_CODE }
    copy.write_text( json.dumps( data, indent=2 ) + "\n", encoding="utf-8" )
    runs.update_run( run.folder, stage=runs.READY, dry_run=False )
    repos = runs.served_repos()
    count = len( checks.read_checked_files( copy, repos )[ 3 ] )
    checks.check_explainer( copy, repos, str( run.folder ), agy_bin=sys.executable, runner=_stand_in_judge( count ), sleep=lambda seconds: None )
    architecture_check.check_architecture( copy, repos, str( run.folder ) )
    return copy


def test_explainer_preview_real_narrate_writes_the_pins_of_the_drawing( admin_page, real_run ):
    page = admin_page
    copy = _make_narratable_with_code( real_run )
    _open_real( page )
    assert "pins" not in json.loads( copy.read_text( encoding="utf-8" ) )
    page.get_by_test_id( "explainer-narrate-start" ).click()
    with page.expect_response( re.compile( r".*/api/explainers/narrate\\?.*" ), timeout=TIMEOUT_MS ) as answer:
        page.get_by_test_id( "explainer-narrate-yes" ).click()
    body = answer.value.json()
    if answer.value.status == 200: real_run.queued.append( body[ "job_id" ] )
    assert answer.value.status == 200, body
    assert list( json.loads( copy.read_text( encoding="utf-8" ) )[ "pins" ] ) == [ REAL_CODE ]
