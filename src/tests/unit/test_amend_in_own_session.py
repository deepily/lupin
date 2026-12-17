"""
The shared task-row amend that opens its own database session.

The session and the repository are stand-ins. Venue: :7999 (unit).
"""
import contextlib
import uuid
from types import SimpleNamespace

import pytest

from cosa.rest.db import database
from cosa.rest.db.repositories import task_repository as tr

ROW = "9af86131-0c75-4c62-b0c5-40a352ce4aa9"


@pytest.fixture
def row( monkeypatch ):
    """One row behind a stand-in repository; records each amendment."""
    held = SimpleNamespace( item=SimpleNamespace( status="done" ), asked=[], amended=[] )

    class Repo:
        def __init__( self, session ): pass
        def get_by_id_for_update( self, item_id ):
            held.asked.append( item_id )
            return held.item
        def apply_amendment( self, **kwargs ): held.amended.append( kwargs )

    monkeypatch.setattr( database, "get_db", lambda : contextlib.nullcontext( "session" ) )
    monkeypatch.setattr( tr, "TaskRepository", Repo )
    return held


def test_a_closed_row_is_amended_when_the_caller_names_no_status_to_skip( row ):
    assert tr.amend_in_own_session( ROW, "a note", "a caller" ) is True
    sent = row.amended[ 0 ]
    assert row.asked == [ uuid.UUID( ROW ) ] and sent[ "item" ] is row.item
    assert ( sent[ "note" ], sent[ "actor" ], sent[ "authority" ], sent[ "reason" ] ) == ( "a note", "a caller", "standing", None )
    assert sent[ "now" ].tzinfo is not None


@pytest.mark.parametrize( "item, skip", [ ( None, () ), ( SimpleNamespace( status="done" ), ( "done", "dropped" ) ) ] )
def test_a_missing_or_skipped_row_is_left_alone( row, item, skip ):
    row.item = item
    assert tr.amend_in_own_session( ROW, "a note", "a caller", skip_statuses=skip ) is False
    assert row.amended == []


def test_a_live_row_is_amended_when_the_caller_names_other_statuses_to_skip( row ):
    row.item = SimpleNamespace( status="in_progress" )
    assert tr.amend_in_own_session( ROW, "a note", "a caller", reason="why", skip_statuses=( "done", "dropped" ) ) is True
    assert len( row.amended ) == 1 and row.amended[ 0 ][ "item" ] is row.item and row.amended[ 0 ][ "reason" ] == "why"
