#!/usr/bin/env python3
"""
E2E: a seeded account records a demo on the test server and is then removed with its jobs.

The seed makes one account with a finished job and a notification. The replay signs in as that account.
It opens the job history on the notifications page and deletes the job. A real account's replay is refused that step.
The test then checks the video, the report and the database.

To record a demo of your own through this same test, submit it with two files under the project root:
`--env LUPIN_TEST_DEMO_SCRIPT=<script.json> --env LUPIN_TEST_DEMO_SEED=<seed.json>`. That demo's folder is kept.
Without them the built-in demo runs and its folder is removed.

Venue: :8000, scheduled. It writes to the test database and under io/demo-videos. It lives in half B, so the suite is `e2e_b`.
Select it with `-k demo_seeded_recording`.
"""

import json
import os
import pathlib
import shutil
import uuid

import pytest
from sqlalchemy import text

import cosa.utils.util as cu
from cosa.agents.demo_narration.video_folder import demo_root
from cosa.agents.test_suite.demo_seed import DEMO_DOMAIN, record_seeded
from lupin_mcp.demo_video.demo_replay import make_demo_id

from .conftest import BASE_URL

SCRIPT = {
    "title" : "Delete a finished job",
    "venue" : "8000",
    "steps" : [
        { "name": "open notifications", "action": "goto",     "url": "/app/notifications" },
        { "name": "open the history",   "action": "click",    "selector": "[data-testid='notifications-queue-history-expand-btn']" },
        { "name": "see the job",        "action": "wait_for", "selector": "#history-jobs-container .job-card-header" },
        { "name": "open the job",       "action": "click",    "selector": "#history-jobs-container .job-card-header" },
        { "name": "delete the job",     "action": "click",    "selector": "#history-jobs-container .history-action-btn.delete-btn" },
        { "name": "see it gone",        "action": "wait_for", "selector": "#history-jobs-container .queue-empty-message" },
    ],
}
SEED = {
    "jobs"          : [ { "job_type": "deep_research", "question_text": "Which teas are made in Japan?", "duration_seconds": 42.0 } ],
    "notifications" : [ { "title": "Research finished", "message": "Your report on Japanese teas is ready." } ],
}


def _rows_left( session, email ):
    """Count what the seeded account still has in the test database."""
    users = session.execute( text( "SELECT count(*) FROM users WHERE email = :email" ), { "email": email } ).scalar()
    jobs  = session.execute( text( "SELECT count(*) FROM job_history WHERE user_email = :email" ), { "email": email } ).scalar()
    return users, jobs


def test_demo_seeded_recording_deletes_its_job_and_leaves_no_rows( tmp_path ):
    from cosa.rest.db.database import get_db

    given = [ os.environ.get( name ) for name in ( "LUPIN_TEST_DEMO_SCRIPT", "LUPIN_TEST_DEMO_SEED" ) ]
    if any( given ):
        assert all( given ), "give both LUPIN_TEST_DEMO_SCRIPT and LUPIN_TEST_DEMO_SEED"
        script, seed = [ pathlib.Path( cu.get_project_root() ) / name for name in given ]
    else:
        script, seed = tmp_path / "script.json", tmp_path / "seed.json"
        script.write_text( json.dumps( SCRIPT ), encoding="utf-8" )
        seed.write_text( json.dumps( { "demo_id": f"e2e-{uuid.uuid4().hex[ :8 ]}", **SEED } ), encoding="utf-8" )
    account = json.loads( seed.read_text( encoding="utf-8" ) )[ "demo_id" ]
    demo_id = make_demo_id()   # not the account's name, so a seed file can be recorded again
    try:
        with get_db() as session:
            done = record_seeded( session, script, seed, BASE_URL, demo_id )
            left = _rows_left( session, f"demo-{account}@{DEMO_DOMAIN}" )
        assert left == ( 0, 0 )
        assert done.returncode == 0, done.stderr[ -2000: ]

        folder = pathlib.Path( done.stdout.strip().splitlines()[ -1 ] )
        assert folder.name == demo_id and folder.is_relative_to( demo_root() )
        report   = json.loads( ( folder / "report.json" ).read_text( encoding="utf-8" ) )
        timeline = json.loads( ( folder / "timeline.json" ).read_text( encoding="utf-8" ) )
        assert ( report[ "status" ], report[ "denied" ] ) == ( "recorded", [] ) and ( folder / "video.webm" ).stat().st_size > 0
        if not any( given ):
            deletes = [ write for write in report[ "allowed_writes" ] if write.startswith( "DELETE " ) ]
            assert len( deletes ) == 1 and "/api/job-history/demo-" in deletes[ 0 ], report
            assert [ action[ "step" ] for action in timeline[ "actions" ] ] == [ step[ "name" ] for step in SCRIPT[ "steps" ] ]
    finally:
        if not any( given ):
            for made in demo_root().glob( f"*/{demo_id}" ): shutil.rmtree( made )
