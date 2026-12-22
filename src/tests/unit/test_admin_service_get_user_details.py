"""
Unit tests for admin_service.get_user_details, which builds on get_user_by_id.

Requires:
    - get_user_by_id and get_db are replaced, so no database is touched
"""

import uuid
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

import cosa.rest.admin_service as admin_service

USER_ID = str( uuid.uuid4() )
BASE    = { "id" : USER_ID, "email" : "a@b.c", "roles" : [ "user" ], "email_verified" : True,
            "is_active" : True, "created_at" : None, "last_login_at" : None }


@pytest.fixture
def counts( monkeypatch ):
    """Patch get_db so the two count queries return 3 then 5; returns the session mock."""
    session = MagicMock()
    session.query.return_value.filter.return_value.count.side_effect = [ 3, 5 ]

    @contextmanager
    def fake_get_db():
        yield session

    monkeypatch.setattr( admin_service, "get_db", fake_get_db )
    return session


def test_empty_id_returns_none():
    assert admin_service.get_user_details( "" ) is None


def test_adds_both_counts_to_base_dict( monkeypatch, counts ):
    calls = []
    monkeypatch.setattr( admin_service, "get_user_by_id", lambda uid, raise_on_db_error=False : calls.append( ( uid, raise_on_db_error ) ) or dict( BASE ) )
    result = admin_service.get_user_details( USER_ID )
    assert calls == [ ( USER_ID, True ) ]
    assert result == { **BASE, "audit_log_count" : 3, "failed_login_count" : 5 }
    assert list( result )[ -2: ] == [ "audit_log_count", "failed_login_count" ]


def test_unknown_user_returns_none( monkeypatch ):
    monkeypatch.setattr( admin_service, "get_user_by_id", lambda uid, raise_on_db_error=False : None )
    assert admin_service.get_user_details( USER_ID ) is None


def test_malformed_id_prints_and_returns_none( capsys ):
    assert admin_service.get_user_details( "not-a-uuid" ) is None
    assert "Invalid user_id format: not-a-uuid" in capsys.readouterr().out


def test_db_error_prints_and_returns_none( monkeypatch, capsys ):
    def boom( uid, raise_on_db_error=False ):
        raise SQLAlchemyError( "down" )
    monkeypatch.setattr( admin_service, "get_user_by_id", boom )
    assert admin_service.get_user_details( USER_ID ) is None
    assert "Error getting user details: down" in capsys.readouterr().out
