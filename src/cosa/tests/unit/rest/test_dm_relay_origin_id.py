"""
`relay_origin_id` goes from the request to the stored row and back out of get and list.

The send runs through `execute_dm_send` with the real request models and a recording persist function.
"""

from unittest.mock import MagicMock

import pytest

from cosa.rest.routers import dm


def _send( model, monkeypatch, **fields ):
    """
    Run one send and capture what reached the persist function.

    Ensures:
        - returns the persist function's keyword arguments
    """
    monkeypatch.setattr( dm, "get_dm_quality_judgment_enabled", lambda: False )
    monkeypatch.setattr( dm.dm_experiment, "assignment_at", lambda when: None )
    stored = {}
    body   = model( sender_session_id="dmrelay0", body="ping", recipient_persona="maria", sender_project="lupin",
                    reply_to="m-0", thread_id="th-1", **fields )
    result = dm.execute_dm_send(
        authenticated_user_id = "user-1",
        body                  = body,
        notification_queue    = MagicMock(),
        resolve_recipient_fn  = lambda **kw: { "http_status": 200, "session_id": "a" * 36, "persona_name": "maria" },
        build_sender_id       = lambda session_id, project: "claude.code@lupin#relay",
        persist_fn            = lambda **kw: stored.update( kw ) or "db-1",
    )
    assert result[ "http_status" ] == 201
    return stored


@pytest.mark.parametrize( "model", [ dm.DmSendRequest, dm.DmRespondRequest ] )
def test_the_origin_id_is_stored_with_the_row( model, monkeypatch ):
    assert _send( model, monkeypatch, relay_origin_id="dev-msg-7" )[ "payload" ] == { "relay_origin_id": "dev-msg-7" }


@pytest.mark.parametrize( "model", [ dm.DmSendRequest, dm.DmRespondRequest ] )
def test_a_send_without_one_stores_no_payload( model, monkeypatch ):
    assert "payload" not in _send( model, monkeypatch )


def test_get_and_list_return_what_was_stored():
    row = MagicMock( created_at=None, payload={ "relay_origin_id": "dev-msg-7" } )
    assert dm._serialize_dm( row )[ "relay_origin_id" ] == "dev-msg-7"
    assert "relay_origin_id" not in dm._serialize_dm( MagicMock( created_at=None, payload=None ) )
