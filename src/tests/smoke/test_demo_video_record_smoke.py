"""
Smoke: a real browser run yields the video and action timeline, and the composer trims it.

Runs pytest-playwright in a child process on a page built in memory.
It needs Chromium and ffmpeg but no Lupin server, and it calls no paid service.
"""

import json
import os
import shutil
import subprocess
import sys

import pytest

from cosa.agents.test_suite import demo_recording as demo
from lupin_mcp.demo_video import compose

ROW = "4aa1c6a2-674f-4a1f-9939-f17f7f894920"

CHILD_TEST = """
import pytest
from playwright.sync_api import expect
from lupin_mcp.demo_video.timeline import record_demo_timeline

@pytest.fixture( autouse=True )
def demo_action_timeline( request ):
    yield from record_demo_timeline( request )

def test_the_button_says_done( page ):
    page.set_content( "<input id='name'><button onclick='this.textContent=\\"done\\"'>go</button>" )
    page.locator( "#name" ).fill( "secret-value" )
    page.wait_for_timeout( 600 )
    page.click( "button" )
    page.locator( "button" ).click()
    expect( page.locator( "button" ) ).to_have_text( "done" )
    page.wait_for_timeout( 600 )
"""


class Config:
    def get( self, key, default=None, return_type="string" ):
        return { demo.STORE_URL_KEY: "http://unused", demo.ENABLED_KEY: True, demo.RELEASE_KEY: "smoke", demo.TAIL_KEY: 1.5, demo.PAUSE_KEY: 1.0 }[ key ]


def test_a_real_recording_is_kept_with_its_timeline( tmp_path, monkeypatch ):
    if shutil.which( "ffmpeg" ) is None: pytest.skip( "ffmpeg is not installed" )
    monkeypatch.setattr( demo, "read_row", lambda url, row_id, root: ( { "priority": "P1", "title": "[LUPIN] The button says done" }, None ) )
    env_vars     = { demo.ROW_ENV: ROW }
    plan, reason = demo.plan_recording( env_vars, Config(), "ts-smoke", str( tmp_path ) )
    assert reason is None

    ( tmp_path / "test_child.py" ).write_text( CHILD_TEST, encoding="utf-8" )
    ( tmp_path / "pytest.ini" ).write_text( "[pytest]\n", encoding="utf-8" )
    run = subprocess.run(
        [ sys.executable, "-m", "pytest", "test_child.py", "-q", "-p", "no:cacheprovider" ] + demo.suite_args( plan, "e2e" ),
        cwd=str( tmp_path ), env={ **os.environ, **demo.suite_env( plan, "e2e" ) }, capture_output=True, text=True, timeout=120 )
    assert run.returncode == 0, run.stdout + run.stderr

    kept, message = demo.collect_recording( plan, run.returncode, "ts-smoke", "2026-12-16T00:00:00" )
    assert kept, message
    folder = tmp_path / "io/demo-videos/smoke/4aa1c6a2"
    data   = json.loads( ( folder / "timeline.json" ).read_text() )
    assert [ a[ "action" ] for a in data[ "actions" ] ] == [
        "Locator.fill", "Page.wait_for_timeout", "Page.click", "Locator.click", "LocatorAssertions.to_have_text", "Page.wait_for_timeout" ]
    assert data[ "actions" ][ 0 ][ "target" ] == "#name"
    typed, waited, clicked = data[ "actions" ][ :3 ]
    assert clicked[ "t" ] - waited[ "end" ] >= 1.0   # the hold before a click, which is not noted as an action
    assert "secret-value" not in ( folder / "timeline.json" ).read_text()
    assert data[ "last_action_seconds" ] >= 1.2
    assert ( folder / "video.webm" ).stat().st_size > 0
    assert json.loads( ( folder / "cards.json" ).read_text() ) == { "title": { "heading": "The button says done", "lines": [ "P1" ] } }
    assert compose.read_trim_seconds( folder / "timeline.json" ) == pytest.approx( data[ "last_action_seconds" ] + 1.5 )
    # The video clock and the timeline clock start apart: 3.24 s of video was measured against 3.31 s of actions.
    assert compose.read_video_seconds( folder / "video.webm" ) >= data[ "last_action_seconds" ] - 0.25
