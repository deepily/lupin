"""
The tutor is skipped for a send from the relay and still runs for a seat.

The send runs through `execute_dm_send` with a recording tutor.
"""

import asyncio
from unittest.mock import MagicMock

import pytest

from cosa.rest import dm_address
from cosa.rest.routers import dm


@pytest.mark.parametrize( "sender, tag, tutored", [
    ( "dmrelay0",  None,       [ ]           ),
    ( "seat-1234", None,       [ "ping" ]    ),
    ( "relay-two", "relay-two", [ ]          ),
    ( "dmrelay0",  "relay-two", [ "ping" ]   ),
] )
def test_only_the_configured_relay_tag_skips_the_tutor( monkeypatch, sender, tag, tutored ):
    calls = [ ]
    monkeypatch.setattr( dm, "_apply_dm_tutor", lambda text: calls.append( text ) or ( "rewritten", None ) )
    monkeypatch.setattr( dm, "get_dm_quality_judgment_enabled", lambda: False )
    monkeypatch.setattr( dm.dm_experiment, "assignment_at", lambda when: None )
    stored = {}
    dm.execute_dm_send(
        authenticated_user_id = "user-1",
        body                  = dm.DmSendRequest( sender_session_id=sender, body="ping", recipient_persona="maria",
                                                  sender_project="lupin" ),
        notification_queue    = MagicMock(),
        resolve_recipient_fn  = lambda **kw: { "http_status": 200, "session_id": "a" * 36, "persona_name": "maria" },
        build_sender_id       = lambda session_id, project: "claude.code@lupin#x",
        persist_fn            = lambda **kw: stored.update( kw ) or "db-1",
        **( {} if tag is None else { "relay_tag": tag } ),
    )
    assert calls == tutored
    assert stored[ "message" ].endswith( "rewritten" if tutored else "ping" )


def test_the_route_hands_the_core_the_configured_tag( monkeypatch ):
    seen = {}
    monkeypatch.setattr( dm, "execute_dm_send", lambda **kw: seen.update( kw ) or { "http_status": 201 } )
    monkeypatch.setattr( dm_address, "read_relay_settings",
                         lambda: { "own_label": "dev", "remote_labels": set(), "relay_tag": "relay-two" } )
    asyncio.run( dm._run_dm_send( MagicMock(), "user-1", MagicMock() ) )
    assert seen[ "relay_tag" ] == "relay-two"
