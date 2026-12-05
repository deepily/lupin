"""
GET /api/dm/list inbox view pages oldest first with `order=asc`.

The inbox is newest first and capped at 200, so a caller catching up after an absence could only ever reach the
newest page. `order=asc` with the cursor ( `since`, `after_id` ) pages forward. These tests run the real repository
query and `execute_dm_list` over an in-memory SQLite copy of `notifications`. Several messages share one
created_at across each page edge.
"""

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import JSON, MetaData, Uuid, create_engine
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Session
from sqlalchemy.schema import CheckConstraint, ForeignKeyConstraint

_src_path = os.path.join( os.environ.get( "LUPIN_ROOT", os.getcwd() ), "src" )
if _src_path not in sys.path:
    sys.path.insert( 0, _src_path )

from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.postgres_models import Notification
from cosa.rest.routers.dm import DM_LIST_ORDERS, execute_dm_list

ACCOUNT   = uuid.UUID( "11111111-1111-1111-1111-111111111111" )
ME        = "d43421a6"
OTHER     = "ffff0000"
NOW       = datetime( 2026, 12, 4, 21, 0, tzinfo=timezone.utc )
TOTAL     = 450
TIE_WIDTH = 7     # rows per created_at: 200 = 28 * 7 + 4, so a tie group straddles each page edge
PAGE      = 200


def _engine():
    """An in-memory copy of `notifications` without the Postgres-only parts."""
    engine = create_engine( "sqlite://" )
    table  = Notification.__table__.to_metadata( MetaData() )
    for constraint in list( table.constraints ):
        if isinstance( constraint, ( CheckConstraint, ForeignKeyConstraint ) ): table.constraints.discard( constraint )
    for column in table.columns:
        column.foreign_keys = set()
        if isinstance( column.type, JSONB ): column.type = JSON()
        # The generic Uuid binds a uuid.UUID on SQLite and stores 32 hex chars (text affinity, ordered like the bytes).
        if isinstance( column.type, UUID ):  column.type = Uuid( as_uuid=True )
        column.server_default = None
    table.create( engine )
    return engine


def _dm( i, *, job_id=ME ):
    return Notification(
        id=uuid.uuid4(), sender_id="claude.code@lupin.deepily.ai#abc12345", recipient_id=ACCOUNT,
        message=f"dm {i}", type="task", priority="medium", job_id=job_id, state="delivered", is_hidden=False,
        response_requested=False, direction="ai_to_ai", thread_id=f"th-{i}",
        created_at=NOW + timedelta( seconds=i // TIE_WIDTH )
    )


@pytest.fixture
def repo():
    engine = _engine()
    with Session( engine ) as session:
        session.add_all( [ _dm( i ) for i in range( TOTAL ) ] )
        session.add_all( [ _dm( 1000 + i, job_id=OTHER ) for i in range( 30 ) ] )
        session.commit()
        yield NotificationRepository( session )


def _list( repo, **kw ):
    params = dict( thread_id=None, since=None, limit=PAGE, authenticated_user_id=str( ACCOUNT ),
                   thread_fn=repo.get_dm_thread, inbox_fn=repo.get_dm_inbox, session_id=ME, scope="session" )
    params.update( kw )
    out = execute_dm_list( **params )
    assert out[ "http_status" ] == 200, out
    return out


def _key( message ):
    return ( datetime.fromisoformat( message[ "created_at" ] ), uuid.UUID( message[ "message_id" ] ) )


def test_the_fixture_puts_a_tie_group_across_each_page_edge( repo ):
    since = ( NOW - timedelta( seconds=1 ) ).isoformat()
    first = _list( repo, order="asc", since=since )[ "messages" ]
    last  = first[ -1 ]
    after = _list( repo, order="asc", since=last[ "created_at" ], after_id=last[ "message_id" ] )[ "messages" ]
    assert after[ 0 ][ "created_at" ] == last[ "created_at" ]      # the next page opens inside the same tie group


def test_paging_ascending_with_the_cursor_reads_200_200_50_and_every_message( repo ):
    since, after_id = ( NOW - timedelta( seconds=1 ) ).isoformat(), None
    counts, seen    = [], []
    for _ in range( 5 ):
        out = _list( repo, order="asc", since=since, after_id=after_id )
        assert out[ "order" ] == "asc"
        counts.append( out[ "count" ] )
        seen.extend( out[ "messages" ] )
        if out[ "count" ] < PAGE: break
        since, after_id = out[ "messages" ][ -1 ][ "created_at" ], out[ "messages" ][ -1 ][ "message_id" ]

    assert counts == [ 200, 200, 50 ]
    bodies = [ m[ "body" ] for m in seen ]
    assert set( bodies ) == { f"dm {i}" for i in range( TOTAL ) }
    assert len( bodies ) == TOTAL                                    # the cursor repeats nothing
    keys = [ _key( m ) for m in seen ]
    assert keys == sorted( keys )                                    # ascending by ( created_at, id )
    assert all( m[ "recipient_session_hash8" ] == ME for m in seen )


def test_since_alone_loses_the_tie_rows_at_the_edge( repo ):
    # Control: proves the 450 above depends on after_id. With a strict `since` only, the rows that share
    # the boundary created_at but fell past the first page are never returned.
    since, seen = ( NOW - timedelta( seconds=1 ) ).isoformat(), []
    for _ in range( 5 ):
        out = _list( repo, order="asc", since=since )
        seen.extend( out[ "messages" ] )
        if out[ "count" ] < PAGE: break
        since = out[ "messages" ][ -1 ][ "created_at" ]
    assert len( { m[ "body" ] for m in seen } ) < TOTAL


def test_the_read_without_order_is_unchanged( repo ):
    default  = _list( repo )
    explicit = _list( repo, order="desc" )
    assert default[ "order" ] == "desc"
    assert default[ "count" ] == PAGE
    assert [ m[ "message_id" ] for m in default[ "messages" ] ] == [ m[ "message_id" ] for m in explicit[ "messages" ] ]
    # SQLite hands back naive datetimes, so compare both sides without the zone.
    stamps = [ datetime.fromisoformat( m[ "created_at" ] ).replace( tzinfo=None ) for m in default[ "messages" ] ]
    newest = sorted( ( NOW + timedelta( seconds=i // TIE_WIDTH ) for i in range( TOTAL ) ), reverse=True )[ :PAGE ]
    assert stamps == [ s.replace( tzinfo=None ) for s in newest ]    # the newest 200, newest first


def test_ascending_without_since_starts_at_the_oldest( repo ):
    out = _list( repo, order="asc", limit=3 )
    assert out[ "count" ] == 3
    assert { m[ "body" ] for m in out[ "messages" ] } <= { f"dm {i}" for i in range( TIE_WIDTH ) }   # the oldest tie group


# ── refusals and the echo (no database needed) ──────────────────────────────

def _mock_list( **kw ):
    params = dict( thread_id=None, since=None, limit=50, authenticated_user_id=str( ACCOUNT ),
                   thread_fn=MagicMock( return_value=[] ), inbox_fn=MagicMock( return_value=[] ) )
    params.update( kw )
    return execute_dm_list( **params ), params


def test_orders_are_exactly_desc_and_asc():
    assert DM_LIST_ORDERS == ( "desc", "asc" )


@pytest.mark.parametrize( "order", [ "ASC", "ascending", "", None, "newest" ] )
def test_an_unknown_order_is_refused_not_read_as_desc( order ):
    out, params = _mock_list( order=order )
    assert out[ "http_status" ] == 400
    assert "invalid 'order'" in out[ "detail" ]
    params[ "inbox_fn" ].assert_not_called()


@pytest.mark.parametrize( "kw", [
    dict( order="desc", since=NOW.isoformat() ),
    dict( order="asc" ),
    dict( order="asc", since=NOW.isoformat(), thread_id="th-1" ),
] )
def test_after_id_that_cannot_apply_is_refused( kw ):
    out, params = _mock_list( after_id=str( uuid.uuid4() ), **kw )
    assert out[ "http_status" ] == 400
    assert "ascending inbox cursor" in out[ "detail" ]
    params[ "inbox_fn" ].assert_not_called()
    params[ "thread_fn" ].assert_not_called()


def test_a_malformed_after_id_is_refused():
    out, _ = _mock_list( order="asc", since=NOW.isoformat(), after_id="not-a-uuid" )
    assert out[ "http_status" ] == 400
    assert "invalid 'after_id'" in out[ "detail" ]


def test_the_inbox_receives_order_and_the_parsed_cursor():
    mid     = uuid.uuid4()
    _, p    = _mock_list( order="asc", since=NOW.isoformat(), after_id=str( mid ) )
    kwargs  = p[ "inbox_fn" ].call_args.kwargs
    assert kwargs[ "order" ] == "asc"
    assert kwargs[ "after_id" ] == mid


def test_the_thread_view_echoes_asc_whatever_was_asked():
    out, p = _mock_list( thread_id="th-1", order="desc" )
    assert out[ "order" ] == "asc"
    p[ "thread_fn" ].assert_called_once()
