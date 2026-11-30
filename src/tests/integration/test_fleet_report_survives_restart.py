"""
Integration: a published fleet report survives a server restart unchanged.

A seat publishes through the MCP tool and the function behind it, and reads the report back.
The server is private to this module and uses a throwaway database migrated to head.
So no shared server is bounced, and the new table's migration is exercised too.
Most cases mount the router alone; one serves the real app from lupin_app.main.
"""

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bcrypt
import pytest
import requests
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

import tests.helpers.template_database as td
from cosa.rest.db.auto_migrate import build_alembic_config
from cosa.rest.postgres_models import ApiKey, User
from lupin_mcp import cosa_voice_mcp as mcp_module
from lupin_mcp.fleet_report_tools import publish_fleet_report_impl

_SERVER_PATH = os.path.join( os.path.dirname( __file__ ), "_fleet_report_own_server.py" )
_API_KEY     = "ck_live_" + ( "f" * 64 )


class _FakeArbiter:
    """The fleet state the router checks identity against; `seats` maps session id to persona."""

    def __init__( self ):
        self.seats   = {}
        self.asked   = threading.Event()
        self.release = threading.Event()
        self.release.set()                      # clear it to make the next answer wait
        fake         = self

        class Handler( BaseHTTPRequestHandler ):
            def do_GET( self ):
                fake.asked.set()
                fake.release.wait( 30 )
                rows = [ { "session_id": sid, "persona": persona, "project": "lupin", "state": "working",
                           "holding_on": "none", "stuck": False, "liveness": { "verdict": "LIVE" }, "role": "worker",
                           "manager": None, "spawned_at": None, "hold_awaiting": None }
                         for sid, persona in fake.seats.items() ]
                body = json.dumps( { "fleet_arbiter": { "sessions": rows } } ).encode()
                self.send_response( 200 )
                self.send_header( "Content-Type", "application/json" )
                self.end_headers()
                self.wfile.write( body )

            def log_message( self, *args ):
                pass

        self.http = ThreadingHTTPServer( ( "127.0.0.1", 0 ), Handler )
        self.url  = f"http://127.0.0.1:{self.http.server_address[ 1 ]}/state"
        threading.Thread( target=self.http.serve_forever, daemon=True ).start()

    def close( self ):
        self.http.shutdown()
        self.http.server_close()


class _OwnServer:
    """The private server process; `restart` is a real kill and a new process."""

    def __init__( self, env, log_path ):
        with socket.socket() as s:
            s.bind( ( "127.0.0.1", 0 ) )
            port = s.getsockname()[ 1 ]
        self.env      = dict( env, PORT=str( port ) )
        self.base     = f"http://127.0.0.1:{port}"
        self.log_path = log_path
        self.proc     = None

    def start( self ):
        with open( self.log_path, "a" ) as log:
            self.proc = subprocess.Popen( [ sys.executable, _SERVER_PATH ], env=self.env, stdout=log, stderr=subprocess.STDOUT )
        deadline = time.time() + 45
        while time.time() < deadline:
            if self.proc.poll() is not None: break
            try:
                requests.get( f"{self.base}/api/fleet/reports", headers={ "X-API-Key": "bad" }, timeout=2 )
                return                                                  # any answer: the tests judge the status
            except requests.exceptions.ConnectionError:
                pass
            time.sleep( 0.25 )
        self.stop()
        with open( self.log_path ) as log:
            raise RuntimeError( f"private server did not come up:\n{log.read()[ -3000: ]}" )

    def stop( self ):
        if self.proc is None or self.proc.poll() is not None: return
        self.proc.terminate()
        try:
            self.proc.wait( timeout=10 )
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait( timeout=5 )

    def restart( self ):
        old_pid = self.proc.pid
        self.stop()
        assert self.proc.poll() is not None, "the old server is still running, so nothing was restarted"
        self.start()
        assert self.proc.pid != old_pid

    def publish( self, body ):
        """Publish through the MCP tool's own function, with the identity passed in."""
        stored = publish_fleet_report_impl(
            self.base, _API_KEY, body[ "session_id" ], body[ "stable_session_id" ], body[ "persona" ], body[ "project" ],
            **body[ "report" ]
        )
        assert stored.get( "status" ) != "error", stored
        return stored

    def post( self, body ):
        """Post the raw body, for the cases that assert on the status code."""
        return requests.post( f"{self.base}/api/fleet/reports", json=body, headers={ "X-API-Key": _API_KEY }, timeout=10 )

    def read( self, session_id=None ):
        params = { "session_id": session_id } if session_id else None
        r      = requests.get( f"{self.base}/api/fleet/reports", params=params, headers={ "X-API-Key": _API_KEY }, timeout=10 )
        assert r.status_code == 200, f"{r.status_code}: {r.text[ :300 ]}"
        return r.json()


@pytest.fixture( scope="module" )
def throwaway_env():
    """
    A migrated throwaway database with one API key, as the environment of the private server.

    Ensures:
        - the database is dropped on the way out
        - an unreachable Postgres is an error, never a skip
    """
    server_url = td.clone_server_url()
    db_name    = f"fleet_report_it_{os.getpid()}"
    with td.throwaway_database( server_url, db_name ) as url:
        command.upgrade( build_alembic_config( database_url=url ), "head" )
        engine = create_engine( url )
        try:
            with sessionmaker( bind=engine )() as session:
                user_id = uuid.uuid4()
                now     = datetime.now( timezone.utc )
                session.add( User( id=user_id, email="seat@fleet-report.local", password_hash="x", email_verified=True,
                                   is_active=True, is_protected=False, roles={ "roles": [ "user" ] }, created_at=now ) )
                session.add( ApiKey( id=uuid.uuid4(), user_id=user_id, description="fleet report restart test", is_active=True,
                                     key_hash=bcrypt.hashpw( _API_KEY.encode(), bcrypt.gensalt() ).decode(), created_at=now ) )
                session.commit()
        finally:
            engine.dispose()
        parts = make_url( url )
        env   = dict( os.environ, DB_NAME=db_name, DB_HOST=parts.host, DB_PORT=str( parts.port ), DB_USER=parts.username )
        if parts.password is not None:
            env[ "DB_PASSWORD" ] = parts.password
        yield env


@pytest.fixture
def arbiter():
    fake = _FakeArbiter()
    yield fake
    fake.close()


@pytest.fixture
def server( throwaway_env, arbiter, tmp_path ):
    srv = _OwnServer( dict( throwaway_env, FAKE_ARBITER_URL=arbiter.url ), str( tmp_path / "server.log" ) )
    srv.start()
    yield srv
    srv.stop()


def _body( session_id, headline="Writing the restart test.", persona="extra 2", stable_session_id=None ):
    """A publish body with every field of the answer form filled in."""
    row = str( uuid.uuid4() )
    return {
        "session_id"        : session_id,
        "stable_session_id" : stable_session_id or session_id,
        "persona"           : persona,
        "project"           : "lupin",
        "report"            : {
            "headline"      : headline,
            "work_state"    : "waiting_on_peer",
            "now"           : { "summary": "Restart test — café ☕", "row": row, "started": "2026-11-29T23:00:00+00:00",
                                "estimate_remaining_min": 40, "confidence": "medium" },
            "just_finished" : [ { "summary": "Harness", "row": None, "finished": "2026-11-29T22:50:00+00:00" } ],
            "up_next"       : [ { "summary": "Ready file", "row": None }, { "summary": "Refresh test", "row": row } ],
            "blocked_on"    : [ { "kind": "persona", "id": "john", "why": "waiting for the tool signature" } ],
            "depends_on"    : [ { "row": row, "why": "needs the route" } ],
        },
    }


def _mine( server, stable_session_id ):
    return [ r for r in server.read()[ "reports" ] if r[ "stable_session_id" ] == stable_session_id ]


def test_a_report_reads_back_unchanged_before_and_after_a_restart( server, arbiter ):
    session_id = str( uuid.uuid4() )
    arbiter.seats[ session_id ] = "extra 2"
    assert server.read( session_id ) == { "count": 0, "reports": [] }, "the session already had a report, so the read below would prove nothing"

    body = _body( session_id )
    server.publish( body )

    before = server.read( session_id )
    assert before[ "count" ] == 1, before
    stored = before[ "reports" ][ 0 ]
    for key in ( "session_id", "stable_session_id", "persona", "project", "report" ):
        assert stored[ key ] == body[ key ], key
    assert stored[ "identity_verified" ] is True
    assert datetime.fromisoformat( stored[ "as_of" ].replace( "Z", "+00:00" ) ).tzinfo is not None

    server.restart()

    assert server.read( session_id ) == before


def test_the_latest_report_wins_across_a_clear_and_a_rejected_one_changes_nothing( server ):
    stable, other = str( uuid.uuid4() ), str( uuid.uuid4() )
    assert server.post( _body( other, "Another seat's report." ) ).status_code == 200
    assert server.post( _body( stable, "First report." ) ).status_code == 200
    after_clear = str( uuid.uuid4() )
    assert server.post( _body( after_clear, "Second report.", stable_session_id=stable ) ).status_code == 200

    bad = _body( after_clear, "Third report.", stable_session_id=stable )
    bad[ "report" ][ "work_state" ] = "napping"
    assert server.post( bad ).status_code == 422

    server.restart()

    assert [ ( r[ "session_id" ], r[ "report" ][ "headline" ] ) for r in _mine( server, stable ) ] == [ ( after_clear, "Second report." ) ]
    assert [ r[ "report" ][ "headline" ] for r in _mine( server, other ) ] == [ "Another seat's report." ]


def test_publishing_under_another_seats_name_is_refused_and_stores_nothing( server, arbiter ):
    session_id = str( uuid.uuid4() )
    arbiter.seats[ session_id ] = "john"

    refused = server.post( _body( session_id, persona="extra 2" ) )

    assert refused.status_code == 409, f"{refused.status_code}: {refused.text[ :300 ]}"
    assert refused.json()[ "detail" ][ "reason" ] == "persona_mismatch"
    assert _mine( server, session_id ) == []
    assert server.post( _body( session_id, persona="john" ) ).status_code == 200, "the same body under the right name must pass"


def test_a_seat_the_fleet_does_not_list_is_stored_unverified_and_rechecked_on_read( server, arbiter ):
    session_id = str( uuid.uuid4() )
    assert server.post( _body( session_id ) ).status_code == 200
    assert [ r[ "identity_verified" ] for r in _mine( server, session_id ) ] == [ False ]

    arbiter.seats[ session_id ] = "extra 2"

    assert [ r[ "identity_verified" ] for r in _mine( server, session_id ) ] == [ True ]


def test_an_unreachable_arbiter_still_stores_the_report_unverified( server, arbiter ):
    session_id = str( uuid.uuid4() )
    arbiter.close()

    assert server.post( _body( session_id ) ).status_code == 200
    assert [ r[ "identity_verified" ] for r in _mine( server, session_id ) ] == [ False ]


def test_the_registered_tool_publishes_under_its_bridges_identity_and_survives_a_restart( server, arbiter, monkeypatch ):
    stable, current = str( uuid.uuid4() ), str( uuid.uuid4() )
    arbiter.seats[ stable ] = "extra 2"
    meta = { "session_id": current, "stable_session_id": stable, "voice_persona": { "name": "extra 2" } }
    monkeypatch.setattr( mcp_module, "_get_cc_metadata", lambda: meta )
    monkeypatch.setattr( mcp_module, "_refuse_borrowed_identity", lambda verb: None )
    monkeypatch.setattr( mcp_module, "_get_server_url", lambda: server.base )
    monkeypatch.setattr( mcp_module, "_mcp_outbound_api_key", lambda: _API_KEY )
    report = _body( current )[ "report" ]

    tool   = getattr( mcp_module.publish_fleet_report, "fn", mcp_module.publish_fleet_report )
    result = tool( **report )
    if asyncio.iscoroutine( result ): result = asyncio.run( result )
    assert result.get( "status" ) != "error", result

    server.restart()

    stored = _mine( server, stable )
    assert [ ( r[ "session_id" ], r[ "persona" ], r[ "project" ], r[ "identity_verified" ] ) for r in stored ] == [ ( current, "extra 2", mcp_module.CANONICAL_PROJECT, True ) ]
    assert stored[ 0 ][ "report" ] == report


def test_the_real_app_serves_the_routes_and_keeps_a_report_across_a_restart( throwaway_env, arbiter, tmp_path ):
    session_id = str( uuid.uuid4() )
    arbiter.seats[ session_id ] = "extra 2"
    env = dict( throwaway_env, FAKE_ARBITER_URL=arbiter.url, FLEET_REPORT_REAL_APP="1", CUDA_VISIBLE_DEVICES="" )
    # The app refuses to import without a signing secret. A random one: nothing here signs or reads a token.
    env.setdefault( "JWT_SECRET_KEY", secrets.token_urlsafe( 32 ) )
    srv = _OwnServer( env, str( tmp_path / "real-app.log" ) )
    srv.start()
    try:
        body      = _body( session_id )
        published = srv.post( body )
        assert published.status_code == 200, f"{published.status_code}: {published.text[ :300 ]}"
        srv.restart()
        assert [ ( r[ "report" ], r[ "identity_verified" ] ) for r in _mine( srv, session_id ) ] == [ ( body[ "report" ], True ) ]
        assert requests.get( f"{srv.base}/health", timeout=10 ).status_code == 200, "this is not the app from lupin_app.main"
    finally:
        srv.stop()


@pytest.mark.parametrize( "slow", [ "store", "arbiter" ] )
def test_a_publish_stuck_on_a_slow_call_does_not_hold_up_other_requests( slow, throwaway_env, arbiter, tmp_path ):
    session_id = str( uuid.uuid4() )
    env        = dict( throwaway_env, FAKE_ARBITER_URL=arbiter.url, FLEET_REPORT_REAL_APP="1", CUDA_VISIBLE_DEVICES="" )
    env.setdefault( "JWT_SECRET_KEY", secrets.token_urlsafe( 32 ) )
    if slow == "store": env[ "FLEET_REPORT_HOLD_DIR" ] = str( tmp_path )
    srv = _OwnServer( env, str( tmp_path / "held.log" ) )
    srv.start()
    answers   = []
    publisher = threading.Thread( target=lambda: answers.append( srv.post( _body( session_id ) ).status_code ), daemon=True )
    try:
        if slow == "arbiter": arbiter.release.clear()
        publisher.start()
        if slow == "store":
            deadline = time.time() + 10
            while not ( tmp_path / "entered" ).exists() and time.time() < deadline: time.sleep( 0.05 )
            assert ( tmp_path / "entered" ).exists(), "the publish never reached the store, so nothing was held"
        else:
            assert arbiter.asked.wait( 10 ), "the publish never asked the arbiter, so nothing was held"

        assert requests.get( f"{srv.base}/health", timeout=8 ).status_code == 200
        if slow == "store": assert srv.read( session_id ) == { "count": 0, "reports": [] }
        assert publisher.is_alive() and answers == [], "the publish had already finished, so it held nothing up"

        ( tmp_path / "release" ).touch()
        arbiter.release.set()
        publisher.join( 15 )
        assert answers == [ 200 ]
    finally:
        ( tmp_path / "release" ).touch()
        arbiter.release.set()
        srv.stop()
