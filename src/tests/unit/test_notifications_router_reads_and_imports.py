"""
Read-side edge branches and import fallbacks of cosa.rest.routers.notifications.

Covers the re-attach stream's answered, defaulted and still-waiting rows.
Covers the undelivered inbox letting a deliberate refusal through.
Covers sender lists whose rows carry no activity time, and the conversation read for an unknown user.
Covers the module's three optional imports.

Fixture: `tests.helpers.notifications_endpoint_harness`.
"""

import asyncio
import importlib.util
import json
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

import cosa.rest.routers.notifications as notif
from tests.helpers.notifications_endpoint_harness import a_uuid, make_harness_fixture

harness = make_harness_fixture()


_EMAIL = "someone@example.com"
_UID   = a_uuid( "reads-user" )
_NID   = a_uuid( "reads-ask" )


def _collect( agen ):
    """Drain an async generator of event-stream frames into decoded payloads."""
    async def _drain():
        """Gather every frame the generator yields."""
        return [ frame async for frame in agen ]
    frames = asyncio.run( _drain() )
    return [ json.loads( f[ len( "data: " ) : ] ) for f in frames ]


class TestTheReattachStream:

    def test_a_landed_answer_yields_a_responded_frame_with_who_answered( self, monkeypatch ):
        row = { "responded_at"  : "2020-01-01T00:00:00Z",
                "response_value": { "value": "ANSWER-VALUE", "answered_by": "WHO-VALUE" } }
        monkeypatch.setattr( notif, "_read_notification_state_sync", lambda _n: row )
        frames = _collect( notif._ask_reattach_generator( _NID, 5 ) )
        assert frames == [
            { "status": "ack", "notification_id": _NID },
            { "status": "responded", "response": "ANSWER-VALUE", "default_used": False,
              "answered_by": "WHO-VALUE" },
        ]

    def test_a_manufactured_default_yields_an_expired_frame_marked_as_default( self, monkeypatch ):
        row = { "responded_at": None, "response_value": { "value": "DEFAULT-VALUE" } }
        monkeypatch.setattr( notif, "_read_notification_state_sync", lambda _n: row )
        frames = _collect( notif._ask_reattach_generator( _NID, 5 ) )
        assert frames[ -1 ] == { "status": "expired", "response": "DEFAULT-VALUE",
                                 "default_used": True, "timeout": True }
        assert len( frames ) == 2

    def test_a_row_still_waiting_at_the_deadline_expires_with_no_default( self, monkeypatch ):
        reads = []

        def _read( nid ):
            """Report a row that is neither answered nor defaulted."""
            reads.append( nid )
            return { "responded_at": None, "response_value": None }

        monkeypatch.setattr( notif, "_read_notification_state_sync", _read )
        frames = _collect( notif._ask_reattach_generator( _NID, 0 ) )
        assert frames[ -1 ] == { "status": "expired", "response": None,
                                 "default_used": False, "timeout": True }
        assert reads == [ _NID ]


class TestTheUndeliveredInbox:

    def test_a_deliberate_refusal_passes_through_unwrapped( self, harness, monkeypatch ):
        def _refuse():
            """Refuse the read the way a guard inside the handler would."""
            raise HTTPException( status_code=503, detail="DETAIL-VALUE" )

        monkeypatch.setattr( notif, "_undelivered_max_age_hours", _refuse )
        r = harness.client.get( "/api/notifications/undelivered" )
        assert r.status_code == 503
        assert r.json()[ "detail" ] == "DETAIL-VALUE"


@pytest.fixture
def known_user( monkeypatch ):
    """Make the user lookup find one fixed user, or none when told to."""
    import cosa.rest.user_service as user_service
    state = { "user": { "id": _UID, "uid": "UID-VALUE" } }
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: state[ "user" ] )
    return state


def _activities():
    """Two sender rows, one with an activity time and one without."""
    return [
        { "sender_id": "SENDER-A", "last_activity": datetime( 2020, 3, 4, 5, 6, 7, tzinfo=timezone.utc ) },
        { "sender_id": "SENDER-B", "last_activity": None },
    ]


class TestSenderRowsWithNoActivityTime:

    def test_the_sender_list_leaves_a_missing_time_as_null( self, harness, known_user ):
        harness.repo.returns( "get_sender_last_activities", _activities() )
        r = harness.client.get( f"/api/notifications/senders/{_EMAIL}" )
        assert r.status_code == 200
        assert r.json() == [
            { "sender_id": "SENDER-A", "last_activity": "2020-03-04T05:06:07+00:00" },
            { "sender_id": "SENDER-B", "last_activity": None },
        ]

    def test_the_visible_list_leaves_a_missing_time_as_null( self, harness, known_user, monkeypatch ):
        stamped = []
        monkeypatch.setattr( notif, "_stamp_sender_personas", lambda acts: stamped.append( list( acts ) ) )
        harness.repo.returns( "get_sender_last_activities_visible", _activities() )
        listed = notif._visible_senders_sync( _EMAIL, None, False, False )
        assert [ a[ "last_activity" ] for a in listed ] == [ "2020-03-04T05:06:07+00:00", None ]
        assert stamped == [ listed ]


class TestTheConversationRead:

    def test_an_unknown_user_is_a_404_naming_the_email( self, harness, known_user ):
        known_user[ "user" ] = None
        r = harness.client.get( f"/api/notifications/conversation/SENDER-A/{_EMAIL}" )
        assert r.status_code == 404
        assert r.json()[ "detail" ] == f"User not found: {_EMAIL}"
        assert harness.repo.calls == []


_PROBE_NAME = "cosa.rest.routers._notifications_optional_imports_probe"


def _load_copy():
    """Execute a fresh copy of the router module under a probe name."""
    path = Path( notif.__file__ )
    spec = importlib.util.spec_from_file_location( _PROBE_NAME, path )
    mod  = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( mod )
    return mod


class TestTheOptionalImports:

    def test_the_real_module_has_every_optional_helper( self ):
        assert callable( notif._bridge_get_voice_persona )
        assert callable( notif._build_live_bridge_index )
        assert callable( notif._find_in_bridge_index )
        assert callable( notif._display_name_for )

    def test_missing_helpers_leave_their_names_none_and_the_router_builds( self, monkeypatch ):
        bridge  = "lupin_cli.claude_code.hooks.lib.session_bridge"
        helpers = "cosa.rest.voice_persona_helpers"
        monkeypatch.setitem( sys.modules, bridge,  types.ModuleType( bridge ) )
        monkeypatch.setitem( sys.modules, helpers, types.ModuleType( helpers ) )

        probe = _load_copy()

        assert probe._bridge_get_voice_persona is None
        assert probe._build_live_bridge_index  is None
        assert probe._find_in_bridge_index     is None
        assert probe._display_name_for         is None
        assert probe.router is not None
