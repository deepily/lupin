"""
Every live-card finder names its card and leaves the meaning of "live" to one helper.

The daily duplicate check of 4 December found find_live_podcast_card repeating
find_live_unpark_card's live conditions: asked a question, created or delivered, not expired, newest first.
They now share NotificationRepository._newest_live_card. These tests fail when a finder writes the live
conditions out again, and when the shared helper drops one.
"""
import inspect
import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock

from sqlalchemy.dialects import postgresql

from cosa.rest.db.repositories.notification_repository import NotificationRepository

NOW        = datetime( 2026, 12, 4, 20, 0, tzinfo=timezone.utc )
PARKED_AT  = datetime( 2026, 12, 4, 19, 0, tzinfo=timezone.utc )
LIVE_WORDS = ( "response_requested", "expires_at", "\"delivered\"", "is_hidden" )


def _finders():
    """Ensures: returns the public find_live_* methods by name."""
    return { name: fn for name, fn in vars( NotificationRepository ).items() if name.startswith( "find_live_" ) and inspect.isfunction( fn ) }


def _compiled( call ):
    """Ensures: returns the conditions of the one filter call, compiled to SQL text."""
    session = MagicMock()
    call( NotificationRepository( session ) )
    assert session.query.return_value.filter.call_count == 1
    filters = session.query.return_value.filter.call_args.args
    return [ str( f.compile( dialect=postgresql.dialect(), compile_kwargs={ "literal_binds": True } ) ) for f in filters ]


def test_the_loop_has_finders_to_check():
    assert sorted( _finders() ) == [ "find_live_podcast_card", "find_live_unpark_card" ]


def test_every_live_card_finder_calls_the_shared_helper_and_restates_no_live_condition():
    for name, fn in _finders().items():
        body = inspect.getsource( fn ).split( '"""' )[ -1 ]
        assert "self._newest_live_card(" in body, name
        for word in LIVE_WORDS: assert word not in body, f"{name} writes {word} itself"


def test_the_unpark_finder_still_filters_on_every_live_condition():
    sql = _compiled( lambda repo: repo.find_live_unpark_card( uuid.UUID( int=7 ), PARKED_AT, NOW ) )
    assert len( sql ) == 7
    assert "'unpark_ask'" in sql[ 0 ] and "00000000-0000-0000-0000-000000000007" in sql[ 1 ]
    assert "response_requested IS true" in sql[ 3 ]
    assert "'created'" in sql[ 4 ] and "'delivered'" in sql[ 4 ]
    assert "expires_at >" in sql[ 5 ] and "2026-12-04 20:00:00" in sql[ 5 ]
    assert "is_hidden IS false" in sql[ 6 ], "a card hidden by a clear is not live"


def test_the_podcast_finder_still_filters_on_every_live_condition():
    sql = _compiled( lambda repo: repo.find_live_podcast_card( "approved_job", "demo/a.md", "abc", NOW, job_kind="podcast" ) )
    assert len( sql ) == 8
    assert "'approved_job'" in sql[ 0 ] and "'podcast'" in sql[ 1 ] and "'demo/a.md'" in sql[ 2 ] and "'abc'" in sql[ 3 ]
    assert "response_requested IS true" in sql[ 4 ] and "'delivered'" in sql[ 5 ] and "expires_at >" in sql[ 6 ] and "is_hidden IS false" in sql[ 7 ]
