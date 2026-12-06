"""
The map and refresh routes, their send and push wiring, and the fleet state's hold field.

The join is faked here: it is another module with its own tests. The fleet state, the bridges,
the database and the websocket are faked; the routes and the refresher are real.
"""

import contextlib
import datetime
import sys
import types

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from cosa.agents.heartbeat_arbiter.fleet_render import build_snapshot
from cosa.rest.fleet_refresh import FleetRefresher
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.postgres_models import SeatReport
from cosa.rest.routers import dm, notifications
from cosa.rest.routers import fleet_reports as door


NOW = datetime.datetime( 2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc )


def _fake_join( session, sessions, reports, now ):
    stored = { r[ "stable_session_id" ]: r for r in reports }
    return { "snapshot_age": "now", "as_of": now.isoformat(), "refresh": None,
             "seats": [ { "session_id": row[ "session_id" ], "headline": ( stored.get( row[ "session_id" ] ) or { } ).get( "report", { } ).get( "headline" ),
                          "refresh_state": "idle", "refresh_text": "" } for row in sessions ] }


@pytest.fixture
def world( monkeypatch ):
    engine = create_engine( "sqlite://", connect_args={ "check_same_thread": False }, poolclass=StaticPool )
    SeatReport.__table__.create( engine )
    sessions = sessionmaker( bind=engine )

    @contextlib.contextmanager
    def get_db():
        with sessions() as session:
            yield session
            session.commit()

    rows    = [ { "session_id": "seat-aaaa", "persona": "ann", "project": "lupin" },
                { "session_id": "seat-bbbb", "persona": "bo", "project": "lupin" } ]
    bridges = { "seat-aaaa": { "fleet_report_tool": True, "user_id": "account-a" }, "seat-bbbb": { "user_id": "account-b" } }

    async def fake_fleet_state( authenticated_user_id ):
        return { "fleet_arbiter": { "sessions": rows } }

    monkeypatch.setattr( door, "get_db", get_db )
    monkeypatch.setattr( door.arbiter_router, "get_fleet_state", fake_fleet_state )
    monkeypatch.setattr( door, "find_session_by_id", lambda sid, check_pid=True: bridges.get( sid ) )
    timers = [ ]
    monkeypatch.setattr( door, "_expire_later", timers.append )
    sent, pushed = [ ], [ ]
    refresher = FleetRefresher( lambda sid, persona, text: sent.append( sid ) or True, lambda: NOW,
                                pushed.append, stale_seconds=600, cooldown_seconds=180, reply_timeout_seconds=90 )
    app = FastAPI()
    app.include_router( door.router )
    app.dependency_overrides[ require_api_key_or_jwt ] = lambda: "rick"
    app.dependency_overrides[ door.get_refresher ]     = lambda: refresher
    app.dependency_overrides[ door.get_map_builder ]   = lambda: _fake_join
    return { "client": TestClient( app ), "sent": sent, "pushed": pushed, "timers": timers, "refresher": refresher,
             "rows": rows, "bridges": bridges, "app": app }


def _publish( world, sid="seat-aaaa", persona="ann", headline="Here." ):
    return world[ "client" ].post( "/api/fleet/reports", json={
        "session_id": sid, "stable_session_id": sid, "persona": persona, "project": "lupin",
        "report": { "headline": headline, "work_state": "working" } } )


def test_the_map_carries_each_report_and_an_idle_refresh_block( world ):
    _publish( world )
    got = world[ "client" ].get( "/api/fleet/map" ).json()
    assert [ s[ "headline" ] for s in got[ "seats" ] ] == [ "Here.", None ]
    assert got[ "refresh" ] == { "in_progress": False, "asked": 0, "answered": 0, "cooldown_remaining_s": 0 }


def test_refresh_asks_only_the_seat_with_the_tool_and_returns_it_as_asking( world ):
    got = world[ "client" ].post( "/api/fleet/refresh" ).json()
    assert world[ "sent" ] == [ "seat-aaaa" ]
    assert [ s[ "refresh_state" ] for s in got[ "seats" ] ] == [ "asking", "idle" ]
    assert got[ "refresh" ][ "in_progress" ] is True and world[ "timers" ] == [ world[ "refresher" ] ]


def test_refresh_does_not_ask_a_seat_with_a_fresh_report_and_sets_no_timer( world, monkeypatch ):
    monkeypatch.setattr( door, "datetime", types.SimpleNamespace( now=lambda zone: NOW ) )
    _publish( world )
    got = world[ "client" ].post( "/api/fleet/refresh" ).json()
    assert world[ "sent" ] == [ ] and world[ "timers" ] == [ ] and got[ "refresh" ][ "asked" ] == 0


def test_a_publish_during_a_refresh_marks_the_seat_answered_after_the_row_is_stored( world ):
    world[ "client" ].post( "/api/fleet/refresh" )
    seen = [ ]
    world[ "refresher" ]._emit_fn = lambda sid: seen.append( world[ "client" ].get( "/api/fleet/reports" ).json()[ "count" ] )
    _publish( world )
    assert seen == [ 1 ]
    assert world[ "refresher" ].state_of( "seat-aaaa" )[ 0 ] == "answered"


def test_a_second_refresh_inside_the_cooldown_is_200_and_sends_nothing( world ):
    world[ "client" ].post( "/api/fleet/refresh" )
    again = world[ "client" ].post( "/api/fleet/refresh" )
    assert again.status_code == 200 and again.json()[ "refresh" ][ "cooldown_remaining_s" ] == 180
    assert world[ "sent" ] == [ "seat-aaaa" ]


@pytest.mark.parametrize( "method, path", [ ( "get", "/api/fleet/map" ), ( "post", "/api/fleet/refresh" ) ] )
def test_both_map_routes_expire_first_and_refuse_a_caller_with_no_credentials( world, monkeypatch, method, path ):
    expired = [ ]
    monkeypatch.setattr( world[ "refresher" ], "expire", lambda: expired.append( 1 ) )
    assert getattr( world[ "client" ], method )( path ).status_code == 200 and expired == [ 1 ]
    del world[ "app" ].dependency_overrides[ require_api_key_or_jwt ]
    assert getattr( world[ "client" ], method )( path ).status_code == 401


def test_an_unreachable_arbiter_gives_a_map_with_no_seats( world, monkeypatch ):
    async def down( authenticated_user_id ):
        return { "status": "unreachable", "fleet_arbiter": None }

    monkeypatch.setattr( door.arbiter_router, "get_fleet_state", down )
    assert world[ "client" ].get( "/api/fleet/map" ).json()[ "seats" ] == [ ]


@pytest.fixture
def wire( monkeypatch ):
    calls = [ ]

    async def fake_run( body, user_id, queue ):
        calls.append( ( body, user_id, queue ) )

    monkeypatch.setattr( dm, "_run_dm_send", fake_run )
    monkeypatch.setattr( notifications, "get_notification_queue", lambda: "queue" )
    monkeypatch.setattr( door, "find_session_by_id", lambda sid, check_pid=True: { "seat": { "user_id": "account" }, "bare": { } }.get( sid ) )
    return calls


def test_the_ask_is_a_direct_message_sent_under_the_seats_own_account( wire ):
    assert door._send_ask( "seat", "ann", "report please" ) is True
    body, account, queue = wire[ 0 ]
    assert ( account, queue, body.recipient_session_id, body.body ) == ( "account", "queue", "seat", "report please" )
    assert ( body.sender_session_id, body.sender_persona, body.sender_project ) == ( "fleet-map", "fleet map", "lupin" )


@pytest.mark.parametrize( "sid", [ "bare", "gone" ] )
def test_a_seat_with_no_bridge_or_account_is_not_sent_to( wire, sid ):
    assert door._send_ask( sid, "ann", "t" ) is False and wire == [ ]


def test_a_refused_message_reports_failure( wire, monkeypatch ):
    async def refuse( body, user_id, queue ):
        raise HTTPException( status_code=422, detail="gone" )

    monkeypatch.setattr( dm, "_run_dm_send", refuse )
    assert door._send_ask( "seat", "ann", "t" ) is False


def test_a_push_sends_the_one_card_and_the_refresh_block( world, monkeypatch ):
    emitted = [ ]
    monkeypatch.setattr( notifications, "get_websocket_manager",
                         lambda: types.SimpleNamespace( emit=lambda name, data: emitted.append( ( name, data ) ) ) )
    monkeypatch.setattr( door, "get_map_builder", lambda: _fake_join )
    monkeypatch.setattr( door, "get_refresher", lambda: world[ "refresher" ] )
    door._emit_card( "seat-bbbb" )
    door._emit_card( "nobody" )
    assert [ ( name, data[ "seat" ][ "session_id" ], data[ "refresh" ][ "asked" ] ) for name, data in emitted ] == [ ( "fleet_report_update", "seat-bbbb", 0 ) ]


def test_a_workers_push_carries_the_managers_cards_too( world, monkeypatch ):
    # A worker's wait is listed on its manager, so that card has changed as well.
    emitted = [ ]
    seats   = [ { "session_id": sid, "manager_figure": figure } for sid, figure in
                ( ( "boss", True ), ( "worker", False ), ( "other-worker", False ), ( "other-boss", True ) ) ]
    monkeypatch.setattr( notifications, "get_websocket_manager",
                         lambda: types.SimpleNamespace( emit=lambda name, data: emitted.append( data[ "seat" ][ "session_id" ] ) ) )
    monkeypatch.setattr( door, "get_map_builder", lambda: None )
    monkeypatch.setattr( door, "get_refresher", lambda: None )
    monkeypatch.setattr( door, "_fleet_session_rows", lambda: [ ] )
    monkeypatch.setattr( door, "_build_map", lambda *a: { "seats": seats, "refresh": { } } )
    door._emit_card( "worker" )
    assert emitted == [ "boss", "worker", "other-boss" ]
    del emitted[ : ]
    door._emit_card( "nobody" )
    assert emitted == [ ]


def test_the_servers_refresher_is_built_once_from_the_config( monkeypatch ):
    from cosa.rest.dependencies import config
    asked = [ ]

    def get( key, default, return_type ):
        asked.append( key )
        return default + 1

    monkeypatch.setattr( config, "get_config_manager", lambda: types.SimpleNamespace( get=get ) )
    monkeypatch.setattr( door, "_refresher", None )
    first = door.get_refresher()
    assert door.get_refresher() is first
    assert ( first.stale_seconds, first.cooldown_seconds, first.reply_timeout_seconds ) == ( 601, 181, 91 )
    assert first._send_fn is door._send_ask and first._emit_fn is door._emit_card
    assert first._clock_fn().tzinfo is not None and len( asked ) == 3


def test_the_timer_expires_the_asks_just_after_the_limit( monkeypatch ):
    made = [ ]

    class FakeTimer:
        def __init__( self, seconds, fn ):
            made.append( ( seconds, fn ) )

        def start( self ):
            made.append( ( "started", self.daemon ) )

    monkeypatch.setattr( door.threading, "Timer", FakeTimer )
    refresher = types.SimpleNamespace( reply_timeout_seconds=90, expire="expire" )
    door._expire_later( refresher )
    assert made == [ ( 91, "expire" ), ( "started", True ) ]


def test_the_default_builder_is_the_join_module( monkeypatch ):
    module = types.ModuleType( "cosa.rest.fleet_map_join" )
    module.build_fleet_map = _fake_join
    monkeypatch.setitem( sys.modules, "cosa.rest.fleet_map_join", module )
    assert door.get_map_builder() is _fake_join


def _rows( **kwargs ):
    view = { "s": { "session_id": "s", "persona": "p", "state": "working" } }
    return build_snapshot( view, { }, NOW, include_offline=True, **kwargs )[ "sessions" ][ 0 ][ "hold_awaiting" ]


@pytest.mark.parametrize( "seam, expected", [
    ( None, None ),
    ( lambda sid: "user:rick", "user:rick" ),
    ( lambda sid: "", None ),
    ( lambda sid: 7, None ),
    ( lambda sid: 1 / 0, None ),
] )
def test_a_row_carries_what_the_hold_seam_says_or_nothing( seam, expected ):
    assert _rows( hold_awaiting_fn=seam ) == expected
