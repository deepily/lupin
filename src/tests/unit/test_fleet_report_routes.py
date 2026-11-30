"""
Publish and read of seat reports through the real router and migration on SQLite.

The fleet state is the one thing faked: the arbiter's own handler is replaced, so the router's
parsing of its composite runs as written.
"""

import asyncio
import contextlib
import importlib.util
import inspect as python_inspect
import os
import time

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.postgres_models import SeatReport
from cosa.rest.routers import fleet_reports as door


_MIGRATION = os.path.join( os.path.dirname( __file__ ), "..", "..", "migrations", "versions", "a1f5c7d9e2b4_add_seat_reports.py" )

STABLE  = "11111111-aaaa-bbbb-cccc-000000000001"
CURRENT = "22222222-aaaa-bbbb-cccc-000000000002"


def _migration():
    spec   = importlib.util.spec_from_file_location( "seat_reports_migration", _MIGRATION )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    return module


def _run( engine, direction ):
    module = _migration()
    with engine.begin() as connection:
        with Operations.context( MigrationContext.configure( connection ) ):
            getattr( module, direction )()


@pytest.fixture
def world( monkeypatch ):
    engine = create_engine( "sqlite://", connect_args={ "check_same_thread": False }, poolclass=StaticPool )
    _run( engine, "upgrade" )
    sessions = sessionmaker( bind=engine )

    @contextlib.contextmanager
    def get_db():
        with sessions() as session:
            yield session
            session.commit()

    state = { "composite": { "fleet_arbiter": { "sessions": [ ] } } }

    async def fake_fleet_state( authenticated_user_id ):
        return state[ "composite" ]

    monkeypatch.setattr( door, "get_db", get_db )
    monkeypatch.setattr( door.arbiter_router, "get_fleet_state", fake_fleet_state )
    app = FastAPI()
    app.include_router( door.router )
    app.dependency_overrides[ require_api_key_or_jwt ] = lambda: "user"
    return { "engine": engine, "client": TestClient( app ), "state": state, "app": app, "sessions": sessions }


def _listed( world, *rows ):
    world[ "state" ][ "composite" ] = { "fleet_arbiter": { "sessions": [ { "session_id": s, "persona": p } for s, p in rows ] } }


def _body( persona="john", stable=STABLE, session_id=STABLE, headline="Writing tests." ):
    return { "session_id": session_id, "stable_session_id": stable, "persona": persona, "project": "lupin",
             "report": { "headline": headline, "work_state": "working" } }


def _publish( world, **kwargs ):
    return world[ "client" ].post( "/api/fleet/reports", json=_body( **kwargs ) )


def _read( world, **params ):
    return world[ "client" ].get( "/api/fleet/reports", params=params ).json()


def test_a_publish_reads_back_unchanged_and_verified( world ):
    _listed( world, ( STABLE, "John" ) )
    stored = _publish( world ).json()
    assert stored[ "identity_verified" ] is True
    assert stored[ "report" ][ "headline" ] == "Writing tests."
    assert stored[ "as_of" ].endswith( "+00:00" ) and "status" not in stored
    assert _read( world ) == { "count": 1, "reports": [ stored ] }


def test_a_second_publish_replaces_the_first_even_after_a_clear( world ):
    _publish( world )
    _publish( world, session_id=CURRENT, headline="Cleared and back." )
    got = _read( world )
    assert got[ "count" ] == 1
    assert got[ "reports" ][ 0 ][ "session_id" ] == CURRENT
    assert got[ "reports" ][ 0 ][ "report" ][ "headline" ] == "Cleared and back."


def test_the_filter_matches_either_id_and_nothing_else( world ):
    _publish( world, session_id=CURRENT )
    _publish( world, stable="3" * 36, session_id="3" * 36, persona="chloe" )
    assert [ r[ "persona" ] for r in _read( world )[ "reports" ] ] == [ "chloe", "john" ]
    for wanted in ( STABLE, CURRENT ):
        assert [ r[ "persona" ] for r in _read( world, session_id=wanted )[ "reports" ] ] == [ "john" ]
    assert _read( world, session_id="nobody" ) == { "count": 0, "reports": [ ] }


def test_another_personas_session_is_refused_and_nothing_is_stored( world ):
    _listed( world, ( STABLE, "arnold" ) )
    answer = _publish( world )
    assert answer.status_code == 409
    assert answer.json()[ "detail" ][ "reason" ] == "persona_mismatch"
    assert _read( world )[ "count" ] == 0


def test_a_refused_publish_leaves_the_earlier_report( world ):
    _publish( world, headline="Mine." )
    _listed( world, ( STABLE, "john" ) )
    assert _publish( world, persona="arnold", headline="Not mine." ).status_code == 409
    assert _read( world )[ "reports" ][ 0 ][ "report" ][ "headline" ] == "Mine."


@pytest.mark.parametrize( "composite", [
    { "status": "unreachable", "fleet_arbiter": None },
    { "fleet_arbiter": { "status": "awaiting", "sessions": [ ] } },
    { "fleet_arbiter": { "sessions": [ { "session_id": "someone-else", "persona": "john" } ] } },
    { "fleet_arbiter": { "sessions": [ { "session_id": STABLE, "persona": None } ] } },
] )
def test_what_the_fleet_state_cannot_confirm_is_stored_unverified( world, composite ):
    world[ "state" ][ "composite" ] = composite
    answer = _publish( world )
    assert answer.status_code == 200 and answer.json()[ "identity_verified" ] is False
    assert _read( world )[ "count" ] == 1


def test_a_read_checks_the_identity_again( world ):
    _publish( world )
    _listed( world, ( STABLE, "john" ) )
    assert _read( world )[ "reports" ][ 0 ][ "identity_verified" ] is True
    _listed( world, ( STABLE, "arnold" ) )
    assert _read( world )[ "reports" ][ 0 ][ "identity_verified" ] is False


def test_a_verified_report_stays_verified_once_the_seat_leaves_the_fleet( world ):
    _listed( world, ( STABLE, "john" ) )
    _publish( world )
    _listed( world )
    assert _read( world )[ "reports" ][ 0 ][ "identity_verified" ] is True


def test_the_persona_compare_ignores_accents_case_and_punctuation( world ):
    _listed( world, ( STABLE, "Mr. Radio" ) )
    assert _publish( world, persona="mr radio" ).json()[ "identity_verified" ] is True


def test_a_bad_form_is_422_and_stores_nothing( world ):
    body = _body()
    body[ "report" ][ "work_state" ] = "busy"
    assert world[ "client" ].post( "/api/fleet/reports", json=body ).status_code == 422
    assert _read( world )[ "count" ] == 0


def test_both_routes_refuse_a_caller_with_no_credentials( world ):
    world[ "app" ].dependency_overrides.clear()
    assert world[ "client" ].get( "/api/fleet/reports" ).status_code == 401
    assert _publish( world ).status_code == 401


def test_the_report_survives_a_new_database_session( world ):
    _publish( world )
    with world[ "sessions" ]() as session:
        assert session.get( SeatReport, STABLE ).report[ "headline" ] == "Writing tests."


def test_the_migration_matches_the_model_and_is_safe_to_repeat( world ):
    engine = world[ "engine" ]
    _run( engine, "upgrade" )
    made   = { c[ "name" ]: c for c in inspect( engine ).get_columns( "seat_reports" ) }
    wanted = { c.name: c for c in SeatReport.__table__.columns }
    assert set( made ) == set( wanted )
    for name, column in wanted.items():
        assert made[ name ][ "nullable" ] == column.nullable, name
    assert inspect( engine ).get_pk_constraint( "seat_reports" )[ "constrained_columns" ] == [ "stable_session_id" ]
    assert [ i[ "column_names" ] for i in inspect( engine ).get_indexes( "seat_reports" ) ] == [ [ "session_id" ] ]
    _run( engine, "downgrade" )
    _run( engine, "downgrade" )
    assert not inspect( engine ).has_table( "seat_reports" )


def test_a_slow_arbiter_does_not_stall_the_event_loop( monkeypatch ):
    async def hung( authenticated_user_id ):
        time.sleep( 0.5 )                      # the real handler blocks like this inside a coroutine
        return { "fleet_arbiter": None }

    monkeypatch.setattr( door.arbiter_router, "get_fleet_state", hung )

    async def longest_gap():
        gaps, last = [ ], time.monotonic()
        pull = asyncio.create_task( door.get_fleet_sessions( authenticated_user_id="u" ) )
        while not pull.done():
            await asyncio.sleep( 0.01 )
            gaps.append( time.monotonic() - last )
            last = time.monotonic()
        assert pull.result() == { }
        return max( gaps )

    assert asyncio.run( longest_gap() ) < 0.25


def test_both_handlers_are_run_in_a_worker_thread():
    # A coroutine handler would run its database work on the event loop.
    assert not python_inspect.iscoroutinefunction( door.publish_report )
    assert not python_inspect.iscoroutinefunction( door.read_reports )


def test_the_assembled_app_serves_both_routes():
    from lupin_app.main import app
    served = { ( route.path, method ) for route in app.routes for method in getattr( route, "methods", None ) or ( ) }
    assert { ( "/api/fleet/reports", "GET" ), ( "/api/fleet/reports", "POST" ) } <= served
