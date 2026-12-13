"""
The DM send and respond routes say whether the recipient's listener is connected.

The routes, execute_dm_send, the address resolver and WebSocketManager.is_connected are all real.
Only the persona lookup, the database write, the tutor and the grader are stood in for.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cosa.rest import dm_address
from cosa.rest.dm_address import DEFAULT_RELAY_TAG
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers import commons, dm
from cosa.rest.routers.notifications import get_notification_queue
from cosa.rest.websocket_manager import WebSocketManager

USER     = "11111111-2222-3333-4444-555555555555"
SEAT     = "aaaaaaaa-1111-2222-3333-444444444444"
LISTENER = "cc-listener-aaaaaaaa"
SETTINGS = { "own_label": "dev", "remote_labels": { "test-vm" }, "relay_tag": DEFAULT_RELAY_TAG }

SEND    = { "sender_session_id": "sid-a", "sender_project": "lupin", "body": "hello", "recipient_persona": "maria" }
RESPOND = { **SEND, "reply_to": "m-1", "thread_id": "t-1" }
ROUTES  = [ ( "/api/dm/send", SEND ), ( "/api/dm/respond", RESPOND ) ]


@pytest.fixture
def manager():
    return WebSocketManager()


@pytest.fixture
def queue( manager ):
    return SimpleNamespace( websocket_mgr=manager, push_notification=lambda **kw: None )


@pytest.fixture
def client( queue, monkeypatch ):
    """The real DM router, with the persona lookup, write, tutor and grader replaced."""
    monkeypatch.setattr( dm_address, "read_relay_settings", lambda: SETTINGS )
    monkeypatch.setattr( commons, "_resolve_dm_recipient",
                         lambda **kw: { "http_status": 200, "session_id": SEAT, "persona_name": "maria" } )
    monkeypatch.setattr( dm, "_persist_dm_send_sync", lambda **kw: "db-1" )
    monkeypatch.setattr( dm, "_apply_dm_tutor", lambda text: ( text, None ) )
    monkeypatch.setattr( dm, "_defer_grade_and_persist", lambda **kw: None )
    monkeypatch.setattr( dm.dm_experiment, "assignment_at", lambda arrival: None )
    app = FastAPI()
    app.include_router( dm.router )
    app.dependency_overrides[ require_api_key_or_jwt ] = lambda: USER
    app.dependency_overrides[ get_notification_queue ] = lambda: queue
    return TestClient( app )


@pytest.mark.parametrize( "path, payload", ROUTES )
class TestListenerConnected:

    def test_a_recipient_with_no_listener_is_reported( self, client, path, payload ):
        resp = client.post( path, json=payload )
        assert resp.status_code == 201
        assert resp.json()[ "listener_connected" ] is False
        assert resp.json()[ "dispatched" ] is True

    def test_a_recipient_with_a_listener_is_reported( self, client, manager, path, payload ):
        manager.active_connections[ LISTENER ] = object()
        assert client.post( path, json=payload ).json()[ "listener_connected" ] is True

    def test_another_seats_listener_does_not_count( self, client, manager, path, payload ):
        manager.active_connections[ "cc-listener-bbbbbbbb" ] = object()
        assert client.post( path, json=payload ).json()[ "listener_connected" ] is False

    def test_a_relayed_send_is_not_flagged( self, client, path, payload ):
        body = client.post( path, json={ **payload, "recipient_persona": "maria@test-vm" } ).json()
        assert body[ "relayed" ] == "pending"
        assert "listener_connected" not in body

    def test_a_queue_with_no_websocket_manager_says_nothing( self, client, queue, path, payload ):
        queue.websocket_mgr = None
        resp = client.post( path, json=payload )
        assert resp.status_code == 201
        assert "listener_connected" not in resp.json()
