"""
Integration: the refresh and map routes of the app from lupin_app.main, over fake seats.

Each fake seat is a fleet state row and a session bridge file. An ask is a real direct
message, so the test counts the stored messages. The server is private to this module.
"""

import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

import tests.helpers.template_database as td
from tests.integration.test_fleet_report_survives_restart import (   # noqa: F401  (two are fixtures)
    _API_KEY, _OwnServer, _body, arbiter, throwaway_env,
)

NAMES = ( "fresh", "old_idle", "old_busy", "silent", "never_said", "no_tool" )
OLD   = ( "old_idle", "old_busy", "silent" )


def _write_bridges( bridge_dir, ids, user_id ):
    """
    Write one live bridge per seat; only no_tool lacks the report tool flag.

    Ensures:
        - each file is named for a running process, because a dead one reads as a gone seat
        - returns those processes, for the caller to end
    """
    os.makedirs( bridge_dir, exist_ok=True )
    processes = [ ]
    for name, sid in ids.items():
        processes.append( subprocess.Popen( [ sys.executable, "-c", "import time; time.sleep( 300 )" ] ) )
        bridge = { "session_id": sid, "stable_session_id": sid, "user_id": user_id, "cwd": bridge_dir,
                   "voice_persona": { "name": name, "icon": "🌿" } }
        if name != "no_tool": bridge[ "fleet_report_tool" ] = True
        with open( os.path.join( bridge_dir, f"cc-{processes[ -1 ].pid}.json" ), "w" ) as f:
            json.dump( bridge, f )
    return processes


@pytest.fixture
def fleet( throwaway_env, arbiter, tmp_path ):
    """
    A running app, six seats and the stored reports behind them.

    Ensures:
        - yields ( server, ids by name, asked ), where asked() lists the seat names messaged
        - the reports of the three old seats are an hour old; fresh has just published
    """
    ids    = { name: str( uuid.uuid4() ) for name in NAMES }
    engine = create_engine( make_url( td.clone_server_url() ).set( database=throwaway_env[ "DB_NAME" ] ) )
    with engine.connect() as conn:
        user_id = str( conn.execute( text( "SELECT id FROM users WHERE email = 'seat@fleet-report.local'" ) ).scalar_one() )
    bridge_dir = str( tmp_path / "bridges" )
    seats = _write_bridges( bridge_dir, ids, user_id )
    arbiter.seats.update( { sid: name for name, sid in ids.items() } )
    env = dict( throwaway_env, FAKE_ARBITER_URL=arbiter.url, FLEET_REPORT_REAL_APP="1", FLEET_REPORT_REFRESH="1",
                LUPIN_HOOK_SESSIONS_DIR=bridge_dir, CUDA_VISIBLE_DEVICES="" )
    env.setdefault( "JWT_SECRET_KEY", secrets.token_urlsafe( 32 ) )
    server = _OwnServer( env, str( tmp_path / "refresh.log" ) )
    try:
        server.start()
        for name in ( "fresh", *OLD ):
            published = server.post( _body( ids[ name ], persona=name ) )
            assert published.status_code == 200, f"{published.status_code}: {published.text[ :300 ]}"
        with engine.begin() as conn:
            for name in OLD:
                conn.execute( text( "UPDATE seat_reports SET as_of = :at WHERE stable_session_id = :sid" ),
                              { "at": datetime.now( timezone.utc ) - timedelta( hours=1 ), "sid": ids[ name ] } )

        def asked():
            by_hash = { sid[ :8 ]: name for name, sid in ids.items() }
            with engine.connect() as conn:
                rows = conn.execute( text( "SELECT job_id FROM notifications WHERE direction = 'ai_to_ai' "
                                           "AND sender_persona = 'fleet map' ORDER BY created_at" ) ).fetchall()
            return sorted( by_hash[ row[ 0 ] ] for row in rows )

        yield server, ids, asked
    finally:
        server.stop()
        for process in seats:
            process.kill()
            process.wait( timeout=5 )
        with engine.begin() as conn:
            conn.execute( text( "DELETE FROM notifications" ) )
            conn.execute( text( "DELETE FROM seat_reports" ) )
        engine.dispose()


def _call( server, method, path, ids ):
    r = requests.request( method, f"{server.base}/api/fleet/{path}", headers={ "X-API-Key": _API_KEY }, timeout=30 )
    assert r.status_code == 200, f"{path}: {r.status_code}: {r.text[ :300 ]}"
    body  = r.json()
    by_id = { seat[ "session_id" ]: seat for seat in body[ "seats" ] }
    return body[ "refresh" ], { name: by_id[ sid ] for name, sid in ids.items() }


def _states( seats ):
    return { name: seat[ "refresh_state" ] for name, seat in seats.items() }


def test_refresh_asks_the_due_seats_and_the_map_follows_their_answers( fleet ):
    server, ids, asked = fleet
    _, before = _call( server, "GET", "map", ids )
    assert set( _states( before ).values() ) == { "idle" }
    assert asked() == [], "reading the map must ask nobody"

    block, seats = _call( server, "POST", "refresh", ids )

    assert _states( seats ) == { "fresh": "idle", "old_idle": "asking", "old_busy": "asking",
                                 "silent": "asking", "never_said": "asking", "no_tool": "idle" }
    assert asked() == [ "never_said", "old_busy", "old_idle", "silent" ]
    assert ( block[ "asked" ], block[ "answered" ], block[ "in_progress" ] ) == ( 4, 0, True )
    assert seats[ "no_tool" ][ "no_report_text" ] == "no report: needs a restart"
    assert seats[ "old_idle" ][ "headline" ] == "Writing the restart test.", "the old report is shown at once"

    assert server.post( _body( ids[ "old_idle" ], "Answered the refresh.", persona="old_idle" ) ).status_code == 200
    block, seats = _call( server, "GET", "map", ids )
    assert ( seats[ "old_idle" ][ "refresh_state" ], seats[ "old_idle" ][ "headline" ] ) == ( "answered", "Answered the refresh." )
    assert seats[ "old_busy" ][ "refresh_state" ] == "asking"
    assert block[ "answered" ] == 1

    time.sleep( 6 )
    block, seats = _call( server, "GET", "map", ids )
    assert _states( seats ) == { "fresh": "idle", "old_idle": "answered", "old_busy": "no_reply",
                                 "silent": "no_reply", "never_said": "no_reply", "no_tool": "idle" }
    assert block[ "in_progress" ] is False

    assert server.post( _body( ids[ "old_busy" ], persona="old_busy" ) ).status_code == 200
    _, seats = _call( server, "GET", "map", ids )
    assert seats[ "old_busy" ][ "refresh_state" ] == "answered", "a late answer still counts"


def test_a_second_refresh_inside_the_cooldown_sends_no_message( fleet ):
    server, ids, asked = fleet
    _call( server, "POST", "refresh", ids )
    first = asked()
    assert len( first ) == 4

    block, _ = _call( server, "POST", "refresh", ids )

    assert asked() == first
    assert block[ "cooldown_remaining_s" ] > 0
