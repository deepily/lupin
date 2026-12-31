"""
Integration tests for the demo video Narrate doors, against the live test server.

Nothing here can buy speech. The one job that reaches the queue has a narration of
blank lines, which the composer refuses before it asks for any audio.

Venue: :8000. Run through ./src/tests/run-integration-tests.sh --bg -v
"""

import shutil
import time
import uuid
from pathlib import Path

import pytest
import requests

import cosa.utils.util as cu
from tests.helpers.suite_lineage import lineage_request
from tests.integration.conftest import BASE_URL, get_auth_header

RELEASE_PREFIX = "itest-"


@pytest.fixture
def recording():
    """A row's folder holding a video and a blank narration; removed afterwards."""
    row     = str( uuid.uuid4() )
    release = Path( cu.get_project_root() ) / "io/demo-videos" / f"{RELEASE_PREFIX}{uuid.uuid4().hex[ :8 ]}"
    folder  = release / row[ :8 ]
    folder.mkdir( parents=True )
    ( folder / "video.webm" ).write_bytes( b"not a video" )
    ( folder / "narration.txt" ).write_text( "\n \n", encoding="utf-8" )
    yield row, folder
    shutil.rmtree( release )


def _status( row, headers ):
    response = requests.get( f"{BASE_URL}/api/demo-videos/{row}", headers=headers )
    assert response.status_code == 200, response.text
    return response.json()


def _narrate( row, headers ):
    # Inside a suite the queue holds every job but the suite's own children, so say whose this is.
    return requests.post( f"{BASE_URL}/api/demo-videos/{row}/narrate", **lineage_request( { }, headers ) )


def test_the_status_door_reads_the_folder_the_server_sees( recording, create_test_user ):
    row, folder = recording
    state = _status( row, get_auth_header( create_test_user[ "access_token" ] ) )
    assert ( state[ "found" ], state[ "has_narration" ], state[ "narrated" ] ) == ( True, True, False )
    assert state[ "folder" ] == f"{folder.parent.name}/{folder.name}"


def test_a_person_who_is_not_an_admin_cannot_narrate( recording, create_test_user ):
    row, folder = recording
    response = _narrate( row, get_auth_header( create_test_user[ "access_token" ] ) )
    assert response.status_code == 403, response.text
    assert not ( folder / ".narrating" ).exists()


def test_a_current_narrated_video_is_not_bought_again( recording, create_test_admin ):
    row, folder = recording
    ( folder / "narrated.mp4" ).write_bytes( b"done" )
    response = _narrate( row, get_auth_header( create_test_admin[ "access_token" ] ) )
    assert response.status_code == 409, response.text
    assert response.json()[ "detail" ][ "code" ] == "already_narrated"


def test_an_admins_click_runs_the_job_and_a_refused_narration_lands_dead( recording, create_test_admin ):
    row, folder = recording
    headers     = get_auth_header( create_test_admin[ "access_token" ] )
    response    = _narrate( row, headers )
    assert response.status_code == 200, response.text
    job_id = response.json()[ "job_id" ]
    assert job_id.startswith( "dn-" )

    deadline, dead = time.time() + 60, [ ]
    while time.time() < deadline and job_id not in dead:
        time.sleep( 1 )
        listing = requests.get( f"{BASE_URL}/api/get-queue/dead", headers=headers )
        assert listing.status_code == 200, listing.text
        dead = [ job[ "job_id" ] for job in listing.json()[ "dead_jobs_metadata" ] ]

    assert job_id in dead, f"{job_id} is not in the dead queue after 60s"
    assert not ( folder / "narrated.mp4" ).exists()
    assert not ( folder / ".narrating" ).exists()


def test_the_narrate_page_is_served():
    response = requests.get( f"{BASE_URL}/app/tasks/narrate" )
    assert response.status_code == 200
    assert "narrate" in response.text.lower()
