"""
Edge branches of the notify endpoint in cosa.rest.routers.notifications.

The two mode files cover the main paths. This file covers the refusals and the debug dumps.
It also covers the idempotency cache's eviction and overflow, and the listener fallback's quieter branches.
Last come the retry that re-evaluates an offline verdict and the ask stream's error exits.

Fixture: `tests.helpers.notifications_endpoint_harness`.
"""

import json
import time
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest

import cosa.rest.routers.notifications as notif
from cosa.agents.prediction_engine.prediction_result import PredictionResult
from tests.helpers.notifications_endpoint_harness import (
    a_uuid, assert_no_accidental_500, make_harness_fixture )

harness = make_harness_fixture()


_EMAIL = "someone@example.com"
_UID   = a_uuid( "edge-target" )
_DBID  = a_uuid( "edge-row" )
_NID   = a_uuid( "edge-ask" )


@pytest.fixture
def wired( harness, monkeypatch ):
    """
    Stub the user lookup, the sync database workers, the persona read and the engine.

    The engine is off by default; a test that needs a forecast replaces it.
    """
    import cosa.rest.user_service as user_service
    import cosa.agents.prediction_engine as pe

    state = {
        "user"          : { "id": _UID, "uid": "UID-VALUE" },
        "persist_calls" : [],
        "state_calls"   : [],
        "state_raises"  : None,
        "ask_persists"  : [],
    }

    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: state[ "user" ] )

    def _persist( *args ):
        """Record a fire-and-forget persist and hand back the fixed row id."""
        state[ "persist_calls" ].append( args )
        return _DBID

    def _update_state( nid, new_state ):
        """Record a state update, or raise the programmed error."""
        if state[ "state_raises" ] is not None:
            raise state[ "state_raises" ]
        state[ "state_calls" ].append( ( nid, new_state ) )

    def _persist_ask( *args ):
        """Record an ask persist and hand back the fixed ask id."""
        state[ "ask_persists" ].append( args )
        return _NID

    monkeypatch.setattr( notif, "_persist_notification_sync", _persist )
    monkeypatch.setattr( notif, "_update_notification_state_sync", _update_state )
    monkeypatch.setattr( notif, "_persist_response_required_sync", _persist_ask )
    monkeypatch.setattr( notif, "_mark_notification_expired_sync", lambda nid: None )
    monkeypatch.setattr( notif, "_voice_persona_for_sender_id",
                         lambda sid: { "name": "PERSONA-VALUE", "icon": "ICON-VALUE" } )
    monkeypatch.setattr( notif, "pending_responses", {} )
    monkeypatch.setattr( "cosa.agents.prediction_engine.context_hint.run_and_publish", AsyncMock() )

    class _Engine:
        """A switched-off prediction engine."""
        enabled             = False
        hint_voting_enabled = False
        retrieval_metric    = "dot"

        def record_forecast( self, *a, **k ):
            """Accept and drop a forecast row."""
            return True

    state[ "engine" ] = _Engine()
    monkeypatch.setattr( pe, "get_prediction_engine", lambda: state[ "engine" ] )

    harness.ws.returns( "is_user_connected",             True )
    harness.ws.returns( "get_user_connection_count",     2 )
    harness.ws.returns( "emit_to_user_or_listener_sync", { "listener_delivered": False } )
    harness.queue.returns( "push_notification", _Item() )
    return state


class _Item:
    """What push_notification hands back; the ask path reads two fields off it."""
    response_default = "DEFAULT-VALUE"

    def to_dict( self ):
        """Return the minimal frame dict the ask path prints."""
        return { "id": _NID }


def _offline( harness ):
    """Make the target user read as having no live socket."""
    harness.ws.returns( "is_user_connected",         False )
    harness.ws.returns( "get_user_connection_count", 0 )


def _url( **params ):
    """Build a notify url with a message and target, overridden by params."""
    base = { "message": "MESSAGE-VALUE", "target_user": _EMAIL }
    base.update( params )
    return "/api/notify?" + urlencode( base )


def _ask_url( **params ):
    """Build a yes or no ask url with a one second budget."""
    base = { "response_requested": "true", "response_type": "yes_no",
             "timeout_seconds": 1, "response_default": "D" }
    base.update( params )
    return _url( **base )


def _frames( response ):
    """Parse an event-stream body into its decoded data payloads, in order."""
    return [ json.loads( line[ len( "data: " ) : ] )
             for line in response.text.splitlines()
             if line.startswith( "data: " ) ]


def _fill_cache( key, response_dict, age_seconds=0 ):
    """Put one entry into the fire-and-forget idempotency cache."""
    notif._idempotency_cache[ key ] = ( response_dict, time.time() - age_seconds, None )


class TestTheRefusals:

    @pytest.mark.parametrize( "field, value, fragment", [
        ( "type",      "bogus-type",     "Invalid notification type: bogus-type" ),
        ( "priority",  "bogus-priority", "Invalid priority: bogus-priority" ),
        ( "direction", "sideways",       "Invalid direction: sideways" ),
    ] )
    def test_an_unknown_enum_value_is_a_400_that_names_it( self, harness, wired, field, value, fragment ):
        r = harness.client.post( _url( **{ field: value } ) )
        assert r.status_code == 400
        assert r.json()[ "detail" ].startswith( fragment )
        assert wired[ "persist_calls" ] == []

    def test_the_type_refusal_lists_the_valid_types( self, harness, wired ):
        detail = harness.client.post( _url( type="bogus-type" ) ).json()[ "detail" ]
        assert "session_reaped" in detail and "custom" in detail

    def test_a_blank_message_is_a_400( self, harness, wired ):
        r = harness.client.post( _url( message="   " ) )
        assert r.status_code == 400
        assert r.json()[ "detail" ] == "Please provide a message to send"
        assert harness.queue.calls == []

    def test_malformed_response_options_is_a_400_naming_the_field( self, harness, wired ):
        r = harness.client.post( _url( response_options="{not json" ) )
        assert r.status_code == 400
        assert r.json()[ "detail" ].startswith( "Invalid JSON in response_options:" )

    def test_a_malformed_hint_override_is_a_400_naming_the_field( self, harness, wired ):
        r = harness.client.post( _url( prediction_hint_override="[unclosed" ) )
        assert r.status_code == 400
        assert r.json()[ "detail" ].startswith( "Invalid JSON in prediction_hint_override:" )

    def test_a_throttled_sender_gets_a_429_with_a_retry_after_header( self, harness, wired, monkeypatch ):
        import cosa.rest.notify_rate_limiter as limiter
        seen = []

        def _deny( source ):
            """Refuse every sender and record who asked."""
            seen.append( source )
            return False, 4.2

        monkeypatch.setattr( limiter, "check_notify_allowed", _deny )
        r = harness.client.post( _url( sender_id="SENDER-VALUE" ) )
        assert r.status_code == 429
        assert r.json()[ "detail" ] == "notify rate limit exceeded"
        assert r.headers[ "Retry-After" ] == "5"
        assert seen == [ "SENDER-VALUE" ]
        assert wired[ "persist_calls" ] == []

    def test_an_unexpected_error_is_a_500_that_carries_its_text( self, harness, wired, monkeypatch ):
        import cosa.rest.user_service as user_service

        def _boom( email ):
            """Fail the user lookup with an unexpected error."""
            raise RuntimeError( "lookup exploded" )

        monkeypatch.setattr( user_service, "get_user_by_email", _boom )
        r = harness.client.post( _url() )
        assert_no_accidental_500( r )
        assert r.status_code == 500
        assert r.json()[ "detail" ] == "Notification failed: lookup exploded"


class TestTheDiagnosticDumps:

    def test_debug_and_verbose_dump_each_users_sessions( self, harness, wired, monkeypatch, capsys ):
        import lupin_app.main as main_module
        monkeypatch.setattr( main_module, "app_debug",   True, raising=False )
        monkeypatch.setattr( main_module, "app_verbose", True, raising=False )
        harness.ws.user_sessions      = { "USER-A": [ "sess-1", "sess-2" ] }
        harness.ws.active_connections = { "sess-1": object() }

        r = harness.client.post( _url() )
        out = capsys.readouterr().out
        assert r.json()[ "status" ] == "queued"
        assert "DIAG target_system_id" in out
        assert "user='USER-A' sessions=['sess-1', 'sess-2'] active=['sess-1']" in out

    def test_without_verbose_the_debug_dump_stays_quiet( self, harness, wired, monkeypatch, capsys ):
        import lupin_app.main as main_module
        monkeypatch.setattr( main_module, "app_debug", True, raising=False )
        harness.ws.user_sessions = { "USER-A": [ "sess-1" ] }
        harness.client.post( _url() )
        assert "DIAG target_system_id" not in capsys.readouterr().out

    def test_an_offline_user_dumps_every_known_session( self, harness, wired, capsys ):
        _offline( harness )
        harness.ws.user_sessions      = { "USER-B": [ "sess-9" ] }
        harness.ws.active_connections = {}
        harness.ws.user_to_email      = { "USER-B": "b@example.com" }

        r = harness.client.post( _url() )
        out = capsys.readouterr().out
        assert r.json()[ "status" ] == "user_not_available"
        assert "OFFLINE DIAG   user='USER-B' sessions=['sess-9'] active=[]" in out
        assert "'USER-B': 'b@example.com'" in out


class TestTheIdempotencyCache:

    def test_an_expired_entry_is_evicted_before_the_lookup( self, harness, wired ):
        _fill_cache( "STALE-KEY", { "status": "queued", "delivered": True }, age_seconds=3600 )
        r = harness.client.post( _url( idempotency_key="FRESH-KEY" ) )
        assert r.json()[ "status" ] == "queued"
        assert "STALE-KEY" not in notif._idempotency_cache
        assert "FRESH-KEY" in notif._idempotency_cache

    def test_an_expired_entry_under_the_same_key_is_not_replayed( self, harness, wired ):
        """An old cached answer for this very key must not short-circuit a new send."""
        _fill_cache( "SAME-KEY", { "status": "CACHED-VALUE", "delivered": True }, age_seconds=3600 )
        r = harness.client.post( _url( idempotency_key="SAME-KEY" ) )
        assert r.json()[ "status" ] == "queued"
        assert len( wired[ "persist_calls" ] ) == 1

    def test_the_queued_path_drops_the_oldest_entry_past_the_cap( self, harness, wired, monkeypatch ):
        monkeypatch.setattr( notif, "_IDEMPOTENCY_MAX", 1 )
        _fill_cache( "OLDER-KEY", { "status": "queued", "delivered": True } )
        harness.client.post( _url( idempotency_key="NEWER-KEY" ) )
        assert list( notif._idempotency_cache.keys() ) == [ "NEWER-KEY" ]

    def test_the_offline_path_drops_the_oldest_entry_past_the_cap( self, harness, wired, monkeypatch ):
        monkeypatch.setattr( notif, "_IDEMPOTENCY_MAX", 1 )
        _offline( harness )
        _fill_cache( "OLDER-KEY", { "status": "queued", "delivered": True } )
        r = harness.client.post( _url( idempotency_key="NEWER-KEY" ) )
        assert r.json()[ "status" ] == "user_not_available"
        assert list( notif._idempotency_cache.keys() ) == [ "NEWER-KEY" ]


class TestTheListenerFallbackEdges:

    def _listener_delivers( self, harness ):
        """Make the target offline while a listener for its job takes the frame."""
        _offline( harness )
        harness.ws.returns( "emit_to_user_or_listener_sync", { "listener_delivered": True } )

    def test_a_failed_state_update_still_reports_the_listener_delivery( self, harness, wired ):
        self._listener_delivers( harness )
        wired[ "state_raises" ] = RuntimeError( "db down" )
        body = harness.client.post( _url( job_id="JOB-VALUE" ) ).json()
        assert body[ "status" ]           == "delivered_via_listener"
        assert body[ "listener_session" ] == "cc-listener-JOB-VALUE"
        assert body[ "notification_id" ]  == _DBID

    def test_with_no_row_there_is_no_state_update_to_make( self, harness, wired ):
        self._listener_delivers( harness )
        body = harness.client.post( _url( job_id="JOB-VALUE", persist="false" ) ).json()
        assert body[ "status" ]          == "delivered_via_listener"
        assert body[ "notification_id" ] is None
        assert wired[ "state_calls" ]    == []

    def test_a_listener_delivery_is_cached_and_replayed_by_key( self, harness, wired, monkeypatch ):
        monkeypatch.setattr( notif, "_IDEMPOTENCY_MAX", 1 )
        self._listener_delivers( harness )
        _fill_cache( "OLDER-KEY", { "status": "queued", "delivered": True } )
        first  = harness.client.post( _url( job_id="JOB-VALUE", idempotency_key="L-KEY" ) ).json()
        second = harness.client.post( _url( job_id="JOB-VALUE", idempotency_key="L-KEY" ) ).json()
        assert list( notif._idempotency_cache.keys() ) == [ "L-KEY" ]
        assert second == first
        assert len( harness.ws.calls_to( "emit_to_user_or_listener_sync" ) ) == 1


class TestTheReEvaluatedOfflineRetry:

    def _first_attempt_offline_then_online( self, harness, key ):
        """Post once while offline, then bring the user online and post again."""
        _offline( harness )
        first = harness.client.post( _url( idempotency_key=key ) ).json()
        harness.ws.returns( "is_user_connected",         True )
        harness.ws.returns( "get_user_connection_count", 1 )
        second = harness.client.post( _url( idempotency_key=key ) ).json()
        return first, second

    def test_the_retry_delivers_and_reuses_the_first_row( self, harness, wired ):
        first, second = self._first_attempt_offline_then_online( harness, "RETRY-KEY" )
        assert first[ "status" ]  == "user_not_available"
        assert second[ "status" ] == "queued"
        assert len( wired[ "persist_calls" ] ) == 1
        assert harness.queue.call_to( "push_notification" ).kwargs[ "id" ] == _DBID
        assert wired[ "state_calls" ] == [ ( _DBID, "delivered" ) ]

    def test_a_failed_delivered_stamp_does_not_fail_the_retry( self, harness, wired ):
        wired[ "state_raises" ] = RuntimeError( "db down" )
        _, second = self._first_attempt_offline_then_online( harness, "RETRY-KEY-2" )
        assert second[ "status" ]          == "queued"
        assert second[ "notification_id" ] == _DBID


class TestTheAskForecastEdges:

    def _enable( self, wired, result, voting=False ):
        """Switch the stub engine on, returning the given result from predict."""
        class _OnEngine:
            """A switched-on engine with a fixed forecast."""
            enabled                            = True
            confidence_threshold               = 0.5
            retrieval_metric                   = "dot"
            hint_voting_enabled                = voting
            hint_vote_min_confidence_threshold = 0.77
            three_way_enabled                  = False

            def predict( self, nd ):
                """Return the fixed forecast."""
                return result

            def always_yes_rate( self, recipient_id ):
                """Report no always-yes history."""
                return None

            def record_forecast( self, *a, **k ):
                """Accept and drop a forecast row."""
                return True

        wired[ "engine" ] = _OnEngine()

    def _ready( self, metadata ):
        """Build a confident yes forecast with the given metadata."""
        return PredictionResult( response_type="yes_no", category="permission", strategy="STRATEGY-VALUE",
                                 predicted_value="yes", confidence=0.95, metadata=metadata )

    def test_a_forecast_without_metadata_is_left_without_it( self, harness, wired ):
        result = self._ready( None )
        self._enable( wired, result )
        r = harness.client.post( _ask_url() )
        assert _frames( r )[ 0 ][ "status" ] == "ack"
        assert result.metadata is None
        assert harness.queue.call_to( "push_notification" ).kwargs[ "prediction_hint" ][ "state" ] == "ready"

    def test_a_forecast_with_metadata_gets_the_original_message( self, harness, wired ):
        """The other side of the metadata fork, so a skip-always handler fails here."""
        result = self._ready( {} )
        self._enable( wired, result )
        harness.client.post( _ask_url( message="  ASK-VALUE  " ) )
        assert result.metadata[ "original_message" ] == "ASK-VALUE"

    def test_voting_on_stamps_the_vote_floor_on_a_ready_hint( self, harness, wired ):
        self._enable( wired, self._ready( {} ), voting=True )
        harness.client.post( _ask_url() )
        hint = harness.queue.call_to( "push_notification" ).kwargs[ "prediction_hint" ]
        assert hint[ "vote_min_confidence_threshold" ] == 0.77

    def test_a_failing_vote_gate_costs_the_floor_not_the_ask( self, harness, wired, monkeypatch, capsys ):
        import cosa.agents.prediction_engine as pe
        self._enable( wired, self._ready( {} ) )
        calls = { "n": 0 }

        def _engine_then_boom():
            """Hand back the engine for the forecast, then fail the vote-gate lookup."""
            calls[ "n" ] += 1
            if calls[ "n" ] == 1:
                return wired[ "engine" ]
            raise RuntimeError( "engine gone" )

        monkeypatch.setattr( pe, "get_prediction_engine", _engine_then_boom )
        r = harness.client.post( _ask_url() )
        hint = harness.queue.call_to( "push_notification" ).kwargs[ "prediction_hint" ]
        assert "vote_min_confidence_threshold" not in hint
        assert _frames( r )[ 0 ][ "status" ] == "ack"
        assert "Vote-gate stamp error (non-fatal): engine gone" in capsys.readouterr().out


class TestTheAskStreamErrorExit:

    def test_a_vanished_waiter_ends_the_stream_with_an_error_frame( self, harness, wired, monkeypatch ):
        """
        The waiter entry is never stored, so reading it after the wake raises.

        The stream must end on an error frame, give no default, and leave nothing behind.
        """
        class _Forgetful( dict ):
            """A waiter table that wakes the waiter and then forgets it."""

            def __setitem__( self, key, entry ):
                """Wake the waiter without storing it."""
                entry[ "event" ].set()

        waiters = _Forgetful()
        monkeypatch.setattr( notif, "pending_responses", waiters )
        frames = _frames( harness.client.post( _ask_url() ) )
        assert frames[ 0 ][ "status" ] == "ack"
        assert frames[ -1 ][ "status" ] == "error"
        assert _NID in frames[ -1 ][ "message" ]
        assert not any( frame.get( "default_used" ) for frame in frames )
        assert dict( waiters ) == {}
