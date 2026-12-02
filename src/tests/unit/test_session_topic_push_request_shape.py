"""
Unit tests for the request shape of the session-topic push.

`pushSessionTopicNotification` in notifications.js tells a seat's listener its new topic by
posting to /api/notify with the title `action:set_session_topic`. The route reads every
parameter from the query string, so a request that carries them in a JSON body is refused.

The old shape got a 422, because `message` and `target_user` are required query parameters.
The first test drives that shape against the real route. The second sends the query string the
fixed client builds, and asserts the pushed frame keeps the action title and the job id.

Fixture: `tests.helpers.notifications_endpoint_harness`.
"""

import pytest

from tests.helpers.notifications_endpoint_harness import (
    a_uuid, assert_no_accidental_500, make_harness_fixture )

harness = make_harness_fixture()


_LISTENER = "claude.code@lupin.deepily.ai"
_UID      = a_uuid( "topic-target" )


@pytest.fixture
def wired( harness, monkeypatch ):
    """Stub the user lookup, persistence and persona read, as the fire-and-forget file does."""
    import cosa.rest.routers.notifications as notif
    import cosa.rest.user_service as user_service

    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: { "id": _UID, "uid": "UID-VALUE" } )
    monkeypatch.setattr( notif, "_persist_notification_sync", lambda *args: a_uuid( "topic-row" ) )
    monkeypatch.setattr( notif, "_update_notification_state_sync", lambda nid, st: None )
    monkeypatch.setattr( notif, "_voice_persona_for_sender_id", lambda sid: None )

    harness.ws.returns( "is_user_connected",         True )
    harness.ws.returns( "get_user_connection_count", 1 )
    harness.ws.returns( "emit_to_user_or_listener_sync", { "listener_delivered": False } )
    harness.queue.returns( "push_notification", object() )
    return harness


class TestTheSessionTopicPush:

    def test_the_old_json_body_shape_is_refused_with_both_required_parameters_named( self, wired ):
        r = wired.client.post( "/api/notify", json={
            "message"       : "A topic",
            "type"          : "custom",
            "title"         : "action:set_session_topic",
            "job_id"        : "abcd1234",
            "priority"      : "low",
            "suppress_ding" : True,
        } )
        assert r.status_code == 422
        missing = { tuple( e[ "loc" ] ) for e in r.json()[ "detail" ] if e[ "type" ] == "missing" }
        assert ( "query", "message" )     in missing
        assert ( "query", "target_user" ) in missing

    def test_the_query_string_shape_is_accepted_and_keeps_its_action_title( self, wired ):
        from urllib.parse import urlencode
        query = urlencode( {
            "message"       : "A topic",
            "type"          : "custom",
            "title"         : "action:set_session_topic",
            "job_id"        : "abcd1234",
            "priority"      : "low",
            "suppress_ding" : "true",
            "target_user"   : _LISTENER,
        } )
        r = wired.client.post( "/api/notify?" + query )
        assert_no_accidental_500( r )
        assert r.status_code == 200
        pushed = wired.queue.calls_to( "push_notification" )
        assert len( pushed ) == 1
        assert "action:set_session_topic" in repr( pushed[ 0 ] )
        assert "abcd1234"                 in repr( pushed[ 0 ] )
