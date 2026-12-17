#!/usr/bin/env python3
"""
E2E test of the demo video gallery page.

Two demo video folders are written under io/demo-videos on the server's disk, one narrated and one
silent, with different recording times. The page must list them newest first with their release,
name, sound state and links, and the landing page must reach it. The shared nav bar must render on the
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
from .test_demo_video_narrate_page import _login
from .test_visual_regression import park_mouse_for_capture

RELEASE    = "e2e-gallery-page"
ROW        = "e2ede111-0000-4000-8000-000000000001"
TITLE      = "Gallery shows what each video is"
TIMEOUT_MS = 20_000


@pytest.fixture( scope="function" )
def recordings():
    release = os.path.join( cu.get_project_root(), "io", "demo-videos", RELEASE )
    shutil.rmtree( release, ignore_errors=True )
    for name, files, when in ( ( "older000", ( "video.webm", ), 1_000_000 ), ( ROW[ :8 ], ( "video.webm", "narrated.mp4" ), 2_000_000 ) ):
        folder = os.path.join( release, name )
        os.makedirs( folder )
        for file in files:
            path = os.path.join( folder, file )
            with open( path, "w", encoding="utf-8" ) as handle:
                handle.write( "e2e" )
            os.utime( path, ( when, when ) )
    with open( os.path.join( release, ROW[ :8 ], "timeline.json" ), "w", encoding="utf-8" ) as handle:
        json.dump( { "row_id" : ROW }, handle )
    with open( os.path.join( release, ROW[ :8 ], "title.txt" ), "w", encoding="utf-8" ) as handle:
        handle.write( TITLE + "\n" )
    os.utime( os.path.join( release, ROW[ :8 ], "narrated.mp4" ) )
    yield release
    shutil.rmtree( release, ignore_errors=True )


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


def test_demo_video_gallery_lists_the_videos_newest_first( page, recordings ):
    _sign_in_with_roles( page, [ "admin" ] )
    page.goto( f"{BASE_URL}/app", wait_until="networkidle", timeout=TIMEOUT_MS )
    page.get_by_test_id( "landing-card-demo-videos" ).click()
    rows = page.locator( f"[data-testid='gallery-row'][data-release='{RELEASE}']" )

    expect( rows ).to_have_count( 2, timeout=TIMEOUT_MS )
    newer, older = rows.nth( 0 ), rows.nth( 1 )
    expect( newer.locator( "td" ).first ).to_have_text( TITLE )
    expect( older.locator( "td" ).first ).to_have_text( "older000" )
    expect( newer.locator( "td" ).nth( 3 ) ).to_have_text( ROW[ :8 ] )
    expect( newer.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Narrated" )
    expect( newer.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "title", "Narrated" )
    expect( newer.get_by_test_id( "gallery-narrate" ) ).to_have_attribute( "href", f"/app/tasks/narrate?row={ROW}" )
    expect( newer.get_by_test_id( "gallery-narrate" ) ).to_have_attribute( "aria-label", f"Open the Narrate page: {TITLE}" )
    expect( newer.locator( "td" ).nth( 5 ).locator( "a" ) ).to_have_text( [ "Narrated", "Silent" ] )
    expect( older.locator( "td" ).nth( 3 ) ).to_have_text( "older000" )
    expect( newer.locator( "td" ).nth( 3 ).locator( "a" ) ).to_have_attribute( "href", f"/app/tasks/view?row={ROW}" )
    expect( older.locator( "td" ).nth( 3 ).locator( "a" ) ).to_have_count( 0 )
    expect( older.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Silent" )
    expect( older.get_by_test_id( "gallery-narrate" ) ).to_have_count( 0 )
    expect( older.locator( "td" ).nth( 5 ).locator( "a" ) ).to_have_text( "Silent" )
    expect( older.locator( "td" ).nth( 5 ).locator( "a" ) ).to_have_attribute( "href", re.compile( rf"/app/docs\?path=lupin/io/demo-videos/{RELEASE}/older000/video\.webm$" ) )


def test_demo_video_gallery_hides_narrate_from_a_non_admin( page, recordings ):
    _sign_in_with_roles( page, [ "user" ] )
    page.goto( f"{BASE_URL}/app/demo-videos", wait_until="networkidle", timeout=TIMEOUT_MS )
    rows = page.locator( f"[data-testid='gallery-row'][data-release='{RELEASE}']" )

    expect( rows ).to_have_count( 2, timeout=TIMEOUT_MS )
    expect( rows.first.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Narrated" )
    expect( page.get_by_test_id( "gallery-narrate" ) ).to_have_count( 0 )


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
          "narrate_link": None, "row_link": None, "narrated_link": None, "video_link": "[Silent](/app/docs?path=lupin/older.webm)" },
    ]
    _sign_in_with_roles( page, [ "admin" ] )
    page.route( "**/api/demo-videos", lambda route: route.fulfill( status=200, content_type="application/json", body=json.dumps( { "videos": videos } ) ) )
    page.route( "**/api/config/client", lambda route: route.fulfill( status=200, content_type="application/json", body=json.dumps( { "app_timezone": "America/New_York" } ) ) )
    page.goto( f"{BASE_URL}/app/demo-videos", wait_until="networkidle", timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "gallery-row" ) ).to_have_count( 3, timeout=TIMEOUT_MS )
    expect( page.get_by_test_id( "gallery-row" ).first.locator( "td" ).nth( 1 ) ).to_have_text( "1/2/2026, 7:00:00 AM" )
    expect( page.get_by_test_id( "gallery-narrate" ) ).to_have_count( 1 )     # none on the entry being narrated or the one with no row
    narrating = page.get_by_test_id( "gallery-row" ).nth( 1 )
    expect( narrating.get_by_test_id( "gallery-sound" ) ).to_have_attribute( "aria-label", "Being narrated" )
    expect( narrating.get_by_test_id( "gallery-narrate" ) ).to_have_count( 0 )

    park_mouse_for_capture( page )
    page.evaluate( "() => document.fonts.ready" )
    assert_snapshot( page, name="demo-videos.png" )
