#!/usr/bin/env python3
"""
E2E test of the demo video gallery page.

Two demo video folders are written under io/demo-videos on the server's disk, one narrated and one
silent, with different recording times. The page must list them newest first with their release,
name, sound state and links, and the landing page must reach it. Other releases on the host's disk
are ignored by selecting this test's release.

The folders are removed by fixture teardown and again before they are written.

Venue: :8000, scheduled. It writes under io/demo-videos. It lives in half B, so the suite is `e2e_b`.
Select it with `-k demo_video_gallery`.
"""

import os
import re
import shutil

import pytest
from playwright.sync_api import expect

import cosa.utils.util as cu

from .conftest import BASE_URL
from .test_demo_video_narrate_page import _login

RELEASE    = "e2e-gallery-page"
TIMEOUT_MS = 20_000


@pytest.fixture( scope="function" )
def recordings():
    release = os.path.join( cu.get_project_root(), "io", "demo-videos", RELEASE )
    shutil.rmtree( release, ignore_errors=True )
    for name, files, when in ( ( "older000", ( "video.webm", ), 1_000_000 ), ( "newer000", ( "video.webm", "narrated.mp4" ), 2_000_000 ) ):
        folder = os.path.join( release, name )
        os.makedirs( folder )
        for file in files:
            path = os.path.join( folder, file )
            with open( path, "w", encoding="utf-8" ) as handle:
                handle.write( "e2e" )
            os.utime( path, ( when, when ) )
    yield release
    shutil.rmtree( release, ignore_errors=True )


def test_demo_video_gallery_lists_the_videos_newest_first( page, recordings ):
    _login( page )
    page.goto( f"{BASE_URL}/app", wait_until="networkidle", timeout=TIMEOUT_MS )
    page.get_by_test_id( "landing-card-demo-videos" ).click()
    rows = page.locator( f"[data-testid='gallery-row'][data-release='{RELEASE}']" )

    expect( rows ).to_have_count( 2, timeout=TIMEOUT_MS )
    expect( rows.nth( 0 ).locator( "td" ).nth( 2 ) ).to_have_text( "newer000" )
    expect( rows.nth( 0 ).locator( "td" ).nth( 3 ) ).to_have_text( "Narrated" )
    expect( rows.nth( 0 ).locator( "a" ) ).to_have_count( 2 )
    expect( rows.nth( 1 ).locator( "td" ).nth( 2 ) ).to_have_text( "older000" )
    expect( rows.nth( 1 ).locator( "td" ).nth( 3 ) ).to_have_text( "Silent" )
    expect( rows.nth( 1 ).locator( "a" ) ).to_have_attribute( "href", re.compile( rf"/app/docs\?path=lupin/io/demo-videos/{RELEASE}/older000/video\.webm$" ) )
