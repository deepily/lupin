"""
An offline ask is answered by its default at once, so its row must say which default.

The persist helper runs here with the real `NotificationRepository.mark_expired` and
`update_state`; only row creation, row lookup and the session are stand-ins.
"""

import types
import uuid
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

import cosa.rest.routers.notifications as notif
from cosa.rest.db.repositories.notification_repository import NotificationRepository


def _persist( monkeypatch, state, response_default ):
    """Run the persist helper over one in-memory row and hand the row back."""
    row = types.SimpleNamespace( id=uuid.uuid4(), state="created", response_value=None, response_default=response_default, delivered_at=None )

    class _Repo( NotificationRepository ):
        """The real repository over a single row."""

        def create_notification( self, **kwargs ):
            """Hand back the one row."""
            return row

        def get_by_id( self, notification_id ):
            """Hand back the one row."""
            return row

    @contextmanager
    def _db():
        """Yield a session nothing reads."""
        yield MagicMock()

    monkeypatch.setattr( notif, "get_db", _db )
    monkeypatch.setattr( notif, "NotificationRepository", _Repo )

    notif._persist_response_required_sync(
        "claude.code@x#abcd1234", str( uuid.uuid4() ), "proceed?", "custom", "medium", "T",
        None, "yes_no", response_default, None, 120, None, None, state
    )
    return row


@pytest.mark.parametrize( "default", [ "no", "yes" ] )
def test_the_offline_row_is_expired_and_stores_its_default( monkeypatch, default ):
    """The stored shape is the one the timeout path writes."""
    row = _persist( monkeypatch, "expired", default )

    assert row.state          == "expired"
    assert row.response_value == { "value": default, "source": "timeout_default" }


def test_the_online_row_stores_no_answer( monkeypatch ):
    """A delivered ask has not been answered yet."""
    row = _persist( monkeypatch, "delivered", "no" )

    assert row.state          == "delivered"
    assert row.response_value is None
