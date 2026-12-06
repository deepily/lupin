"""
Integration: the fleet map join over a real throwaway store.

Five seats cover a won't-fix blocker on the store side and on the report side.
They also cover a manager's change, an expired question and a live one.
The store is a database migrated to head and dropped afterwards.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import tests.helpers.template_database as td
from cosa.rest.db.auto_migrate import build_alembic_config
from cosa.rest.postgres_models import Notification, TaskEvent, TaskItem, User

NOW       = datetime( 2026, 11, 29, 23, 30, tzinfo=timezone.utc )
PUBLISHED = NOW - timedelta( minutes=20 )
NAMES     = ( "ann", "bo", "cy", "dee", "eve" )


def _row( session, status="in_progress", owner=None, blocked_by=() ):
    item = TaskItem( id=uuid.uuid4(), item_class="task", title=f"{status} row", project="lupin", owner_persona=owner,
                     created_by="seed", status=status, blocked_by=list( blocked_by ) )
    session.add( item )
    session.flush()
    return str( item.id )


def _event( session, row_id, actor, at ):
    session.add( TaskEvent( item_id=uuid.UUID( row_id ), ts=at, actor=actor, transition="amended", authority="standing" ) )


def _question( session, user_id, stable_id, text, state, expires_at ):
    session.add( Notification(
        id=uuid.uuid4(), sender_id=f"claude.code@lupin.deepily.ai#{stable_id[ :8 ]}", recipient_id=user_id, message=text,
        type="custom", priority="high", response_requested=True, response_type="yes_no", state=state,
        created_at=expires_at - timedelta( minutes=10 ), expires_at=expires_at ) )


def seed( session ):
    """
    Write the store behind the five seats.

    Ensures:
        - returns ( stable ids by name, row ids by label ), committed
    """
    ids     = { name: str( uuid.uuid4() ) for name in NAMES }
    user_id = uuid.uuid4()
    session.add( User( id=user_id, email="rick@fleet-join.local", password_hash="x", email_verified=True,
                       is_active=True, is_protected=False, roles={ "roles": [ "user" ] }, created_at=NOW ) )
    session.flush()

    rows           = { "wont_fix": _row( session, "wont_fix" ), "live": _row( session ) }
    rows[ "ann" ]  = _row( session, "blocked", "ann", [ { "kind": "item", "id": rows[ "wont_fix" ] } ] )
    rows[ "bo" ]   = _row( session, owner="bo" )
    rows[ "cy" ]   = _row( session, "blocked", "cy", [ { "kind": "item", "id": rows[ "live" ] } ] )

    _event( session, rows[ "ann" ], f"ann {ids[ 'ann' ][ :8 ]}", PUBLISHED + timedelta( minutes=5 ) )     # its own, after
    _event( session, rows[ "bo" ],  "maria 1a2b3c4d",            PUBLISHED + timedelta( minutes=5 ) )     # a manager's, after
    _event( session, rows[ "cy" ],  f"cy {ids[ 'cy' ][ :8 ]}",   PUBLISHED - timedelta( minutes=5 ) )     # its own, before

    _question( session, user_id, ids[ "dee" ], "Approve the schema?", "delivered", NOW - timedelta( minutes=1 ) )
    _question( session, user_id, ids[ "eve" ], "Ship it?",            "delivered", NOW + timedelta( minutes=5 ) )
    session.commit()
    return ids, rows


@pytest.fixture( scope="module" )
def store():
    with td.throwaway_database( td.clone_server_url(), f"fleet_join_it_{os.getpid()}" ) as url:
        command.upgrade( build_alembic_config( database_url=url ), "head" )
        engine = create_engine( url )
        try:
            with sessionmaker( bind=engine )() as session:
                ids, rows = seed( session )
                yield session, ids, rows
        finally:
            engine.dispose()


def _fleet_row( session_id, persona ):
    return { "session_id": session_id, "persona": persona, "project": "lupin", "state": "working", "holding_on": "none",
             "stuck": False, "liveness": { "verdict": "LIVE" }, "role": "worker", "manager": None,
             "spawned_at": None, "hold_awaiting": None }


def _report( session_id, persona, work_state, blocked_on=() ):
    return { "session_id": session_id, "stable_session_id": session_id, "persona": persona, "project": "lupin",
             "as_of": PUBLISHED.isoformat(), "identity_verified": True,
             "report": { "headline": f"{persona} headline.", "work_state": work_state, "blocked_on": list( blocked_on ) } }


@pytest.fixture( scope="module" )
def seats( store ):
    from cosa.rest.fleet_map_join import build_fleet_map

    session, ids, rows = store
    reports = [
        _report( ids[ "ann" ], "ann", "blocked_on_task" ),
        _report( ids[ "bo" ],  "bo",  "blocked_on_task", [ { "kind": "item", "id": rows[ "wont_fix" ], "why": "needs it" } ] ),
        _report( ids[ "cy" ],  "cy",  "blocked_on_task", [ { "kind": "item", "id": rows[ "live" ], "why": "needs it" } ] ),
        _report( ids[ "dee" ], "dee", "waiting_on_user" ),
        _report( ids[ "eve" ], "eve", "working" ),
    ]
    body = build_fleet_map(
        session, [ _fleet_row( ids[ name ], name ) for name in NAMES ], reports, NOW,
        bridge_fn=lambda stable_id: { "fleet_report_tool": True, "spawned_by": None, "voice_persona": { "icon": "🌿" } } )
    by_id = { seat[ "session_id" ]: seat for seat in body[ "seats" ] }
    assert sorted( by_id ) == sorted( ids.values() ), "one seat per fleet row, keyed on the stable id"
    return { name: by_id[ ids[ name ] ] for name in NAMES }


def _codes( seat ):
    return sorted( flag[ "code" ] for flag in seat[ "flags" ] )


def test_a_wont_fix_blocker_is_flagged_from_the_store_and_from_the_report( seats ):
    assert "blocked_on_finished_work" in _codes( seats[ "ann" ] ), "store side: a blocked row whose blocker is won't-fix"
    assert _codes( seats[ "bo" ] ) == [ "blocked_on_finished_work" ], "report side: the report names a won't-fix row"
    assert _codes( seats[ "cy" ] ) == [], "a live blocker and an old own change raise nothing"


def test_only_the_seats_own_change_makes_its_report_stale( seats ):
    assert _codes( seats[ "ann" ] ) == [ "blocked_on_finished_work", "report_stale" ]
    assert "report_stale" not in _codes( seats[ "bo" ] )
    assert seats[ "bo" ][ "changes_since_report" ] == [ "changed by maria since this report" ]
    assert seats[ "ann" ][ "changes_since_report" ] == []


def test_an_expired_question_is_listed_but_nobody_is_waiting_on_it( seats ):
    # Rows 0f0c6594 / 368c301f (2ba73e637): a report that claims a wait with nothing open on record
    # gets one `report_claim` line from its headline, which does not count as waiting on the operator.
    dee = seats[ "dee" ]
    assert dee[ "waiting_on_user" ] is False
    assert [ ( q[ "source" ], q[ "text" ], q[ "expired" ] ) for q in dee[ "questions" ] ] == [
        ( "report_claim", "dee headline.", False ),
        ( "notification", "Approve the schema?", True ) ]
    assert _codes( dee ) == [ "waiting_unrecorded" ]


def test_a_live_question_means_waiting_even_when_the_report_does_not_say_so( seats ):
    eve = seats[ "eve" ]
    assert eve[ "waiting_on_user" ] is True
    assert [ ( q[ "text" ], q[ "expired" ] ) for q in eve[ "questions" ] ] == [ ( "Ship it?", False ) ]
    assert _codes( eve ) == [ "waiting_unreported" ]
