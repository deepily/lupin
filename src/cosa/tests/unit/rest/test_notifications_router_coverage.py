"""
Supplemental coverage tests for cosa.rest.routers.notifications.

Companion to test_notifications_router.py (left untouched). Closes the coverage
gap on: the voice-persona helper + import fallbacks, time/date display helpers,
resolve_sender_id, the full notify_user matrix (validation, idempotency,
persist, listener fallback, offline/online response-required SSE), the
submit_notification_response endpoint, and the entire sender/conversation/
history/gist endpoint family.

Boundary-isolated: get_db / NotificationRepository / get_user_by_email /
ConfigurationManager / prediction engine / Gister / user_job_tracker /
websocket_manager are all mocked. Zero GPU/DB/net/LLM. Run BOTH files together:

    PYTHONPATH=src:src/cosa/tests/unit/infrastructure src/cosa/.venv/bin/python \
      -m pytest src/cosa/tests/unit/rest/test_notifications_router.py \
                src/cosa/tests/unit/rest/test_notifications_router_coverage.py \
      --cov=cosa.rest.routers.notifications --cov-branch --cov-report=term-missing \
      -p no:cacheprovider -q
"""

import sys
import os
import time
import uuid
import threading
import asyncio
import importlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, MagicMock, AsyncMock, patch

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from cosa.config.app_timezone import InvalidAppTimezoneError
import cosa.rest.routers.notifications as N
from cosa.rest.routers.notifications import (
    _voice_persona_for_sender_id, get_formatted_time_display, get_formatted_date_display,
    resolve_sender_id, notify_user, submit_notification_response,
    get_next_notification, mark_notification_played, delete_notification,
    bulk_delete_notifications, get_senders_with_activity, get_sender_conversation,
    delete_sender_conversation, get_sender_conversation_by_date, soft_delete_by_date,
    get_sender_date_summaries, get_visible_senders, get_active_conversation,
    get_project_sessions, generate_session_gist, get_undelivered_notifications,
)
import pytest
from tests.helpers.fake_database import fake_database


@pytest.fixture( autouse=True )
def database( monkeypatch, request ):
    """Ensures: no test here opens a database, and the writes the code makes are recorded."""
    for store in fake_database( monkeypatch ):
        store.fake( "cosa.rest.db.repositories.prediction_log_repository.PredictionLogRepository.log_prediction" )
        store.fake( "cosa.rest.db.repositories.prediction_log_repository.PredictionLogRepository.always_yes_counts" )
        store.fake( "cosa.rest.db.repositories.prediction_log_repository.PredictionLogRepository.get_by_notification_id" )
        store.fake( "cosa.agents.prediction_engine.principles_forecast._has_row", result=True )
        store.fake( "cosa.rest.db.repositories.arm_forecast_repository.displayed_arm_hook", result=None )
        store.fake( "cosa.agents.prediction_engine.prediction_engine.PredictionEngine._generate_embedding", result=None )
        if request.instance is not None: request.instance.database = store
        yield store


UID_STR  = "12345678-1234-5678-1234-567812345678"
UID_UUID = uuid.UUID( UID_STR )


def _patch_fastapi_main( mock_main ):
    """G1 dual-key patch of lupin_app.main (see test_notifications_router.py)."""
    pkg = Mock()
    pkg.main = mock_main
    return patch.dict( sys.modules, { "lupin_app": pkg, "lupin_app.main": mock_main } )


def _ctx_db( mock_db ):
    """get_db replacement whose context-manager yields mock_db."""
    gd = MagicMock()
    gd.return_value.__enter__.return_value = mock_db
    return gd


def _seed_idempotency_cache( n ):
    """Fill the module idempotency cache past its cap so the trim/popitem path runs."""
    N._idempotency_cache.clear()
    now = time.time()
    for i in range( n ):
        N._idempotency_cache[ f"seed-{i}" ] = ( { "status": "seed" }, now, None )


def _wait_for_stub( result=None, exc=None ):
    """
    Drop-in for asyncio.wait_for in SSE tests. Closes the inbound coroutine
    (response_event.wait()) so it isn't left un-awaited (no ResourceWarning),
    then returns `result` or raises `exc` to drive the generator's branch.
    """
    async def _f( coro, *a, **k ):
        coro.close()
        if exc is not None:
            raise exc
        return result
    return _f


def _ws_manager( is_connected=True, connection_count=1, listener_delivered=True ):
    ws = Mock()
    ws.is_user_connected            = Mock( return_value=is_connected )
    ws.get_user_connection_count    = Mock( return_value=connection_count )
    ws.user_sessions                = {}
    ws.active_connections           = {}
    ws.user_to_email                = {}
    ws.emit_to_user_or_listener_sync = Mock( return_value={ "listener_delivered": listener_delivered } )
    ws.emit_to_user_sync            = Mock()
    return ws


# ===========================================================================
# Module-level helper functions
# ===========================================================================
class TestVoicePersonaHelper( unittest.TestCase ):
    """Coverage for _voice_persona_for_sender_id and its import fallbacks."""

    def test_bridge_none_returns_none( self ):
        with patch.object( N, "_bridge_get_voice_persona", None ):
            self.assertIsNone( _voice_persona_for_sender_id( "x#abc" ) )

    def test_no_hash_returns_none( self ):
        with patch.object( N, "_bridge_get_voice_persona", Mock() ):
            self.assertIsNone( _voice_persona_for_sender_id( "no-hash-here" ) )

    def test_empty_suffix_returns_none( self ):
        with patch.object( N, "_bridge_get_voice_persona", Mock() ):
            self.assertIsNone( _voice_persona_for_sender_id( "claude.code@x#   " ) )

    def test_bridge_raises_returns_none( self ):
        with patch.object( N, "_bridge_get_voice_persona", Mock( side_effect=Exception( "boom" ) ) ):
            self.assertIsNone( _voice_persona_for_sender_id( "x#abcd1234" ) )

    def test_persona_without_display_name_stamped( self ):
        bridge = Mock( return_value={ "name": "tiberius" } )
        with patch.object( N, "_bridge_get_voice_persona", bridge ), \
             patch.object( N, "_display_name_for", Mock( return_value="Tiberius" ) ):
            out = _voice_persona_for_sender_id( "x#abcd1234" )
        self.assertEqual( out[ "display_name" ], "Tiberius" )

    def test_persona_with_display_name_passthrough( self ):
        bridge = Mock( return_value={ "name": "rio", "display_name": "Rio" } )
        with patch.object( N, "_bridge_get_voice_persona", bridge ):
            out = _voice_persona_for_sender_id( "x#abcd1234" )
        self.assertEqual( out[ "display_name" ], "Rio" )

    def test_import_fallbacks_set_globals_none( self ):
        """
        Force both optional imports to fail so the `except ImportError:` fallback arms
        (_bridge_get_voice_persona / _display_name_for -> None) execute.

        🔴 THIS RUNS ON A PRIVATE COPY OF THE MODULE, NEVER `importlib.reload( N )` (row 876d183e).
        A reload re-executes the module body, so `N.get_notification_queue` becomes a NEW
        function object while every module that did `from .notifications import
        get_notification_queue` (dm.py) keeps the OLD one. FastAPI's `dependency_overrides` is
        keyed by function identity, so any later test overriding the fresh name silently missed
        dm's Depends() and got the real dependency (None): test_dm_experiment_integration failed
        whenever dm was imported BEFORE this reload in the same process, and only then.
        The copy is executed from the same file (coverage still counts it) and never enters
        sys.modules, so the shared module and every reference to it stay untouched.
        """
        import importlib.util
        blockers = {
            "lupin_cli.claude_code.hooks.lib.session_bridge": None,
            "cosa.rest.voice_persona_helpers": None,
        }
        identities_before = { name: obj for name, obj in vars( N ).items() if callable( obj ) }
        self.assertIn( "get_notification_queue", identities_before )     # the object dm.py holds

        spec  = importlib.util.spec_from_file_location( N.__name__, N.__file__ )
        probe = importlib.util.module_from_spec( spec )
        with patch.dict( sys.modules, blockers ):
            spec.loader.exec_module( probe )
        self.assertIsNone( probe._bridge_get_voice_persona )
        self.assertIsNone( probe._display_name_for )

        # The shared module is exactly as it was: same module object, same function objects.
        self.assertIs( sys.modules[ N.__name__ ], N )
        for name, obj in identities_before.items():
            self.assertIs( vars( N )[ name ], obj, f"{name} was rebound — a reload-style leak" )
        self.assertIsNotNone( N._bridge_get_voice_persona )              # real imports still in place


class TestTimeDateDisplay( unittest.TestCase ):
    """Coverage for get_formatted_time_display / get_formatted_date_display."""

    def _main( self, tz_name ):
        cfg = Mock(); cfg.get.return_value = tz_name; cfg.get_required.return_value = tz_name
        m = Mock(); m.config_mgr = cfg
        return m

    def test_time_display_success( self ):
        with _patch_fastapi_main( self._main( "America/New_York" ) ):
            out = get_formatted_time_display()
        self.assertRegex( out, r"^\d{2}:\d{2}" )

    def test_time_display_with_a_bogus_zone_raises( self ):
        with _patch_fastapi_main( self._main( "Bogus/Zone" ) ), self.assertRaises( InvalidAppTimezoneError ):
            get_formatted_time_display()

    def test_date_display_success( self ):
        with _patch_fastapi_main( self._main( "America/New_York" ) ):
            out = get_formatted_date_display()
        self.assertRegex( out, r"^\d{4}-\d{2}-\d{2}$" )

    def test_date_display_with_a_bogus_zone_raises( self ):
        with _patch_fastapi_main( self._main( "Bogus/Zone" ) ), self.assertRaises( InvalidAppTimezoneError ):
            get_formatted_date_display()

    def test_local_now_text_uses_fmt_in_the_configured_zone_and_raises_outside_it( self ):
        from cosa.rest.routers.notifications import _local_now_text
        with _patch_fastapi_main( self._main( "UTC" ) ):
            self.assertRegex( _local_now_text( "%H:%M %Z" ), r"^\d{2}:\d{2} UTC$" )
        with _patch_fastapi_main( self._main( "Bogus/Zone" ) ), self.assertRaises( InvalidAppTimezoneError ):
            _local_now_text( "%H:%M %Z" )

    def test_time_display_in_zone_carries_the_zone_abbreviation( self ):
        with _patch_fastapi_main( self._main( "UTC" ) ):
            self.assertRegex( get_formatted_time_display(), r"^\d{2}:\d{2} UTC$" )


class TestResolveSenderId( unittest.TestCase ):
    """Coverage for resolve_sender_id precedence."""

    def test_explicit_wins( self ):
        self.assertEqual( resolve_sender_id( "explicit@x", "[LUPIN] hi" ), "explicit@x" )

    def test_extract_from_prefix( self ):
        self.assertEqual( resolve_sender_id( None, "[LUPIN] hi" ), "claude.code@lupin.deepily.ai" )

    def test_default_fallback( self ):
        self.assertEqual( resolve_sender_id( None, "no prefix" ), "claude.code@unknown.deepily.ai" )


# ===========================================================================
# notify_user — the monster endpoint
# ===========================================================================
class TestNotifyUser( unittest.IsolatedAsyncioTestCase ):

    EMAIL = "ricardo.felipe.ruiz@gmail.com"

    async def _call( self, nq, ws, **overrides ):
        kwargs = dict(
            authenticated_user_id    = "svc",
            message                  = "Hello world",
            type                     = "progress",
            direction                = "ai_to_human",
            priority                 = "medium",
            target_user              = self.EMAIL,
            response_requested       = False,
            response_type            = None,
            timeout_seconds          = 120,
            response_default         = None,
            title                    = None,
            sender_id                = None,
            response_options         = None,
            abstract                 = None,
            job_id                   = None,
            queue_name               = None,
            suppress_ding            = False,
            progress_group_id        = None,
            prediction_hint_override = None,
            display_qualifier_widget = False,
            session_name             = None,
            idempotency_key          = None,
            notification_queue       = nq,
            ws_manager               = ws,
        )
        kwargs.update( overrides )
        return await notify_user( **kwargs )

    def _user_main( self, app_debug=False, app_verbose=False ):
        m = Mock(); m.app_debug = app_debug; m.app_verbose = app_verbose
        return m

    # ---- validation ----
    async def test_response_required_missing_type_400( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await self._call( Mock(), _ws_manager(), response_requested=True, response_type=None )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_response_required_invalid_type_400( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await self._call( Mock(), _ws_manager(), response_requested=True, response_type="bogus" )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_multiple_choice_without_options_400( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await self._call( Mock(), _ws_manager(), response_requested=True,
                              response_type="multiple_choice", response_options=None )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_timeout_nonpositive_400( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await self._call( Mock(), _ws_manager(), response_requested=True,
                              response_type="yes_no", timeout_seconds=0 )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_bad_response_options_json_400( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await self._call( Mock(), _ws_manager(), response_options="{not json" )
        self.assertEqual( ctx.exception.status_code, 400 )
        self.assertIn( "response_options", ctx.exception.detail )

    async def test_bad_prediction_hint_json_400( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await self._call( Mock(), _ws_manager(), prediction_hint_override="{bad" )
        self.assertEqual( ctx.exception.status_code, 400 )
        self.assertIn( "prediction_hint_override", ctx.exception.detail )

    async def test_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await self._call( Mock(), _ws_manager() )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_outer_exception_500( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", side_effect=RuntimeError( "kaboom" ) ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await self._call( Mock(), _ws_manager() )
        self.assertEqual( ctx.exception.status_code, 500 )

    async def test_backpressure_over_cap_429( self ):
        """
        Ensures a sender over the per-session notify cap is rejected with HTTP 429.

        Ensures:
            - check_notify_allowed returning ( False, retry ) raises HTTPException 429
            - the Retry-After header is int( retry ) + 1 (lever-E backpressure contract)
        """
        with patch( "cosa.rest.notify_rate_limiter.check_notify_allowed", return_value=( False, 4.2 ) ), \
             patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await self._call( Mock(), _ws_manager() )
        self.assertEqual( ctx.exception.status_code, 429 )
        self.assertEqual( ctx.exception.headers[ "Retry-After" ], "5" )

    # ---- fire-and-forget connected ----
    async def test_connected_queued_with_diag_and_persist_and_idempotency( self ):
        nq = Mock(); nq.push_notification.return_value = Mock()
        ws = _ws_manager( is_connected=True, connection_count=2 )
        # Populate session maps so the app_debug+verbose diag loop body executes,
        # and seed the idempotency cache past _IDEMPOTENCY_MAX so the queued-path
        # trim (popitem) runs.
        ws.user_sessions      = { UID_STR: [ "s1", "cc-listener-x" ] }
        ws.active_connections = { "s1": Mock(), "cc-listener-x": Mock() }
        _seed_idempotency_cache( 1100 )
        mock_db = Mock()
        repo = Mock(); repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main( app_debug=True, app_verbose=True ) ), \
             patch( "builtins.print" ):
            out = await self._call( nq, ws, idempotency_key="key-1" )
        self.assertEqual( out[ "status" ], "queued" )
        repo.update_state.assert_called_once()        # is_connected → delivered
        self.assertIn( "key-1", N._idempotency_cache )
        self.assertLessEqual( len( N._idempotency_cache ), N._IDEMPOTENCY_MAX )

    async def test_idempotency_hit_returns_cached_and_evicts_expired( self ):
        # Seed an expired entry (evicted) + a fresh entry for our key (hit).
        N._idempotency_cache.clear()
        N._idempotency_cache[ "stale" ] = ( { "status": "old" }, time.time() - 999, None )
        cached = { "status": "from-cache" }
        N._idempotency_cache[ "key-hit" ] = ( cached, time.time(), None )
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( Mock(), ws, idempotency_key="key-hit" )
        self.assertEqual( out[ "status" ], "from-cache" )
        self.assertNotIn( "stale", N._idempotency_cache )   # evicted

    async def test_offline_verdict_is_reevaluated_on_retry_under_same_key( self ):
        """
        A cached `user_not_available` must NOT be replayed to a retry.

        notify_user_async retries a non-progress notification specifically to catch
        the 5-10s WebSocket auth window (calculate_retry_intervals). Caching the
        offline verdict froze that window shut: measured on :7999 2026-09-01
        14:54:37-42, four POSTs under one idempotency key where attempt 1 checked
        connectivity and attempts 2-4 logged "Idempotency hit" and re-checked
        nothing.

        Requires:
            - attempt 1 runs with the user OFFLINE and caches its verdict
            - attempt 2 reuses the same idempotency_key with the user CONNECTED

        Ensures:
            - attempt 1 returns user_not_available
            - attempt 2 returns queued — connectivity is re-read, not replayed
        """
        N._idempotency_cache.clear()
        mock_db = Mock(); repo = Mock()
        repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            offline = await self._call(
                Mock(), _ws_manager( is_connected=False, connection_count=0, listener_delivered=False ),
                idempotency_key="retry-key" )
            self.assertEqual( offline[ "status" ], "user_not_available" )

            nq = Mock(); nq.push_notification.return_value = Mock()
            online = await self._call(
                nq, _ws_manager( is_connected=True, connection_count=1 ),
                idempotency_key="retry-key" )

        self.assertEqual( online[ "status" ], "queued" )

    async def test_reevaluated_retry_reuses_the_first_row_and_mints_no_second( self ):
        """
        The re-evaluation must not become a second forensic row.

        Guards the obvious over-correction — dropping the cache write for
        user_not_available outright — which would re-persist on every retry
        (4 rows per ask at the measured retry count) and hand the live frame a
        fresh uuid4, breaking the multiplexer's cold-load dedupe by id.

        Requires:
            - two calls under one idempotency_key, offline then connected

        Ensures:
            - create_notification is called exactly ONCE across both attempts
            - the delivered frame carries the FIRST attempt's DB id
        """
        N._idempotency_cache.clear()
        first_id = uuid.uuid4()
        mock_db  = Mock(); repo = Mock()
        repo.create_notification.return_value = Mock( id=first_id )
        nq = Mock(); nq.push_notification.return_value = Mock()
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            await self._call(
                Mock(), _ws_manager( is_connected=False, connection_count=0, listener_delivered=False ),
                idempotency_key="reuse-key" )
            await self._call(
                nq, _ws_manager( is_connected=True, connection_count=1 ),
                idempotency_key="reuse-key" )

        self.assertEqual( repo.create_notification.call_count, 1 )
        self.assertEqual( nq.push_notification.call_args.kwargs[ "id" ], str( first_id ) )

    async def test_reevaluated_retry_stamps_the_original_row_delivered( self ):
        """
        A retry that DELIVERS must stamp the row the offline attempt minted.

        `_persist_notification_sync` applies the 'delivered' state itself when
        is_connected — but only when it runs, and a re-evaluated retry forces
        persist off to avoid a duplicate forensic row. Without this, attempt 1's
        row stays marked undelivered forever while attempt 2 actually delivered.
        Raised by Mr Radio in review.

        Requires:
            - attempt 1 offline (mints the row, no stamp), attempt 2 connected

        Ensures:
            - _update_notification_state_sync is called with the FIRST row's id
              and the state "delivered"
        """
        N._idempotency_cache.clear()
        first_id = uuid.uuid4()
        mock_db  = Mock(); repo = Mock()
        repo.create_notification.return_value = Mock( id=first_id )
        nq = Mock(); nq.push_notification.return_value = Mock()
        stamp = Mock()
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "_update_notification_state_sync", stamp ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            await self._call(
                Mock(), _ws_manager( is_connected=False, connection_count=0, listener_delivered=False ),
                idempotency_key="stamp-key" )
            self.assertFalse( stamp.called )   # offline attempt stamps nothing
            await self._call(
                nq, _ws_manager( is_connected=True, connection_count=1 ),
                idempotency_key="stamp-key" )

        stamp.assert_called_once_with( str( first_id ), "delivered" )

    async def test_a_failing_delivered_stamp_on_a_retry_is_reported_and_the_retry_still_succeeds( self ):
        N._idempotency_cache.clear()
        first_id = uuid.uuid4()
        mock_db  = Mock(); repo = Mock()
        repo.create_notification.return_value = Mock( id=first_id )
        nq = Mock(); nq.push_notification.return_value = Mock()
        stamp = Mock( side_effect=RuntimeError( "db down" ) )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "_update_notification_state_sync", stamp ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ) as printed:
            await self._call(
                Mock(), _ws_manager( is_connected=False, connection_count=0, listener_delivered=False ),
                idempotency_key="stamp-fail-key" )
            out = await self._call(
                nq, _ws_manager( is_connected=True, connection_count=1 ),
                idempotency_key="stamp-fail-key" )

        self.assertEqual( out[ "status" ], "queued" )
        stamp.assert_called_once_with( str( first_id ), "delivered" )
        said = " ".join( str( c.args[ 0 ] ) for c in printed.call_args_list if c.args )
        self.assertIn( "State update to 'delivered' failed (non-fatal): db down", said )

    async def test_caller_supplied_persist_false_is_not_stamped( self ):
        """
        Guards the over-correction: stamping must key on the REUSED id, not on
        `persist` being false. A caller-supplied persist=false (arbiter
        re-announce, bug e1bbe011) has no row of its own to stamp.

        Ensures:
            - a first-attempt persist=false delivery calls no state stamp
        """
        N._idempotency_cache.clear()
        nq = Mock(); nq.push_notification.return_value = Mock()
        stamp = Mock()
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "_update_notification_state_sync", stamp ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call(
                nq, _ws_manager( is_connected=True, connection_count=1 ),
                idempotency_key="no-stamp-key", persist=False )
        self.assertEqual( out[ "status" ], "queued" )
        self.assertFalse( stamp.called )

    async def test_idempotency_all_expired_evicted_to_empty( self ):
        # Seed ONLY expired entries so the eviction while-loop pops every one and
        # exits on the empty-cache condition (516->523 false arm) before the miss.
        N._idempotency_cache.clear()
        old = time.time() - 999
        for i in range( 3 ):
            N._idempotency_cache[ f"old-{i}" ] = ( { "status": "old" }, old, None )
        nq = Mock(); nq.push_notification.return_value = Mock()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", side_effect=Exception( "skip persist" ) ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, idempotency_key="fresh-key" )
        self.assertEqual( out[ "status" ], "queued" )
        self.assertNotIn( "old-0", N._idempotency_cache )   # all expired entries evicted

    async def test_persist_failure_nonfatal_then_queued( self ):
        nq = Mock(); nq.push_notification.return_value = Mock()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", side_effect=Exception( "db down" ) ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws )
        self.assertEqual( out[ "status" ], "queued" )

    # ---- a message addressed to a seat, or to the agy inbox ----
    async def _send_to( self, job_id, listener_up, user_connected=True, **overrides ):
        """Send one message from a sender of its own, so these tests use up nobody's rate limit."""
        ws = _ws_manager( is_connected=user_connected, connection_count=int( user_connected ) )
        ws.reachable_listener = Mock( side_effect=lambda job: f"cc-listener-{job}" if listener_up else None )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            return await self._call( Mock(), ws, job_id=job_id, **{ "persist": False, "sender_id": f"claude.code@x#{uuid.uuid4().hex[ :8 ]}", **overrides } ), ws

    async def test_a_seat_with_no_listener_is_not_reported_as_delivered_because_a_browser_is_open( self ):
        for address in ( "0a1b2c3d", "agy-00000001" ):
            out, ws = await self._send_to( address, False, type="user_initiated_message" )
            self.assertEqual( ( out[ "status" ], out[ "delivered" ], out[ "delivery_path" ] ), ( "no_listener", False, None ) )
            self.assertIn( address, out[ "message" ] )
            ws.reachable_listener.assert_called_once_with( address )

    async def test_a_type_the_seat_skips_is_reported_whether_or_not_a_browser_is_open( self ):
        for user_connected in ( True, False ):
            out, _ = await self._send_to( "0a1b2c3d", True, user_connected, type="custom" )
            self.assertEqual( ( out[ "status" ], out[ "delivered" ] ), ( "ignored_by_seat", False ) )
            self.assertIn( "user_initiated_message", out[ "message" ] )

    async def test_what_the_listener_acts_on_is_still_reported_as_delivered( self ):
        for address, extra in ( ( "0a1b2c3d", { "type": "user_initiated_message" } ), ( "agy-00000001", { "type": "custom" } ),
                                ( "0a1b2c3d", { "type": "custom", "title": "action:disable_speakerphone" } ) ):
            out, _ = await self._send_to( address, True, **extra )
            self.assertEqual( ( out[ "status" ], out[ "delivered" ] ), ( "queued", True ) )

    async def test_the_saved_row_is_marked_delivered_only_when_the_seat_gets_the_message( self ):
        """The history page reads the saved state, so it must agree with the reply."""
        good = { "type": "user_initiated_message" }
        for user_connected, listener_up, extra, want in (
            ( True, True, good, True ), ( True, False, good, False ), ( True, True, { "type": "custom" }, False ),
            ( False, True, good, True ), ( False, True, { "type": "custom" }, False ) ):
            N._idempotency_cache.clear()
            states = [ "created" ]
            repo   = Mock()
            repo.create_notification.return_value = Mock( id=uuid.uuid4() )
            repo.update_state.side_effect = lambda _id, state: states.append( state )
            with patch.object( N, "get_db", _ctx_db( Mock() ) ), patch.object( N, "NotificationRepository", return_value=repo ):
                out, _ = await self._send_to( "0a1b2c3d", listener_up, user_connected, idempotency_key="seat", persist=True, **extra )
                self.assertEqual( ( out[ "delivered" ], states[ -1 ] == "delivered" ), ( want, want ) )
                if user_connected and not listener_up:
                    await self._send_to( "0a1b2c3d", False, idempotency_key="seat", persist=True, **extra )
                    self.assertEqual( states, [ "created" ] )
                    await self._send_to( "0a1b2c3d", True, idempotency_key="seat", persist=True, **extra )
                    self.assertEqual( states[ -1 ], "delivered" )
            self.assertEqual( repo.create_notification.call_count, 1 )

    async def test_a_message_about_a_job_needs_no_listener( self ):
        for job_id in ( "dr-a1b2c3d4", "0a1b2c3d\n", "x0a1b2c3d", None ):
            out, _ = await self._send_to( job_id, False )
            self.assertEqual( ( out[ "status" ], out[ "delivered" ] ), ( "queued", True ) )

    async def test_a_seats_own_reply_is_delivered_to_the_human_without_a_listener( self ):
        """job_id is then the sender's own card, so nothing is addressed to a seat."""
        for seat, extra in ( ( "0a1b2c3d", { "type": "custom" } ), ( "agy-00000001", { "type": "progress" } ) ):
            N._idempotency_cache.clear()
            states = [ "created" ]
            repo   = Mock()
            repo.create_notification.return_value = Mock( id=uuid.uuid4() )
            repo.update_state.side_effect = lambda _id, state: states.append( state )
            with patch.object( N, "get_db", _ctx_db( Mock() ) ), patch.object( N, "NotificationRepository", return_value=repo ):
                out, _ = await self._send_to( seat, False, sender_id=f"claude.code@x#{seat}", persist=True, **extra )
            self.assertEqual( ( out[ "status" ], out[ "delivered" ], states[ -1 ] ), ( "queued", True, "delivered" ) )

    async def test_only_the_exact_suffix_after_the_hash_marks_a_senders_own_card( self ):
        for sender in ( "claude.code@x", "0a1b2c3d", "claude.code@x#0A1B2C3D", "claude.code@x#10a1b2c3d" ):
            out, _ = await self._send_to( "0a1b2c3d", False, sender_id=sender, type="custom" )
            self.assertEqual( ( out[ "status" ], out[ "delivered" ] ), ( "no_listener", False ), sender )

    async def test_a_seats_own_reply_is_not_handed_back_to_it_when_the_human_is_away( self ):
        for listener_up in ( True, False ):
            out, ws = await self._send_to( "0a1b2c3d", listener_up, False, sender_id="claude.code@x#0a1b2c3d", type="custom" )
            self.assertEqual( ( out[ "status" ], out[ "delivered" ] ), ( "user_not_available", False ) )
            ws.emit_to_user_or_listener_sync.assert_not_called()

    # ---- offline + job_id listener fallback ----
    async def test_offline_listener_delivered_with_state_update( self ):
        ws = _ws_manager( is_connected=False, connection_count=0, listener_delivered=True )
        _seed_idempotency_cache( 1100 )   # exercise listener-path cache trim (popitem)
        mock_db = Mock(); repo = Mock()
        repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( Mock(), ws, job_id="dr-a1b2c3d4", idempotency_key="lk" )
        self.assertEqual( out[ "status" ], "delivered_via_listener" )
        self.assertIn( "lk", N._idempotency_cache )

    async def test_offline_listener_state_update_failure_nonfatal( self ):
        ws = _ws_manager( is_connected=False, connection_count=0, listener_delivered=True )
        # First get_db (persist) ok; second get_db (state update) raises.
        good_db = Mock(); repo = Mock(); repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        gd = MagicMock()
        gd.return_value.__enter__.side_effect = [ good_db, Exception( "state db down" ) ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", gd ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( Mock(), ws, job_id="dr-a1b2c3d4" )
        self.assertEqual( out[ "status" ], "delivered_via_listener" )

    async def test_offline_listener_not_delivered_falls_through( self ):
        ws = _ws_manager( is_connected=False, connection_count=0, listener_delivered=False )
        _seed_idempotency_cache( 1100 )   # exercise user_not_available-path cache trim
        mock_db = Mock(); repo = Mock(); repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( Mock(), ws, job_id="dr-a1b2c3d4", idempotency_key="uk" )
        self.assertEqual( out[ "status" ], "user_not_available" )
        self.assertIn( "uk", N._idempotency_cache )

    async def test_offline_no_job_id_user_not_available( self ):
        ws = _ws_manager( is_connected=False, connection_count=0 )
        # Populate session maps so the (ungated) OFFLINE-diag loop body executes.
        ws.user_sessions      = { UID_STR: [ "s1" ] }
        ws.active_connections = { "s1": Mock() }
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", side_effect=Exception( "skip persist" ) ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( Mock(), ws, job_id=None )
        self.assertEqual( out[ "status" ], "user_not_available" )

    # ---- response-required offline ----
    async def test_response_required_offline_with_default( self ):
        # Bug f433fbae D1 (server half): the offline branch must emit a CONSUMABLE
        # SSE OfflineEvent, not a JSONResponse. Consume the generator and assert the
        # two frames: an ack (carrying notification_id for re-attach) and an offline
        # frame carrying `response`=<default> and default_used=True.
        ws = _ws_manager( is_connected=False, connection_count=0 )
        mock_db = Mock(); repo = Mock(); repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( Mock(), ws, response_requested=True, response_type="yes_no",
                                    response_default="no" )

        self.assertIsInstance( out, StreamingResponse )

        # Drain the SSE body and parse the frames.
        import json as _json
        chunks = [ c async for c in out.body_iterator ]
        frames = [ _json.loads( c.split( "data: ", 1 )[ 1 ].strip() ) for c in chunks if "data: " in c ]

        self.assertEqual( len( frames ), 2 )
        ack, offline = frames
        self.assertEqual( ack[ "status" ], "ack" )
        self.assertIn( "notification_id", ack )                 # re-attach handle present
        self.assertEqual( offline[ "status" ], "offline" )
        # NEGATIVE CONTROL: drop `response` from the emitted frame and OfflineEvent
        # (response: str, required) can't validate → the client falls back to an
        # error, exactly the inert-fd11cd30 behaviour. These two assertions fail if
        # the field is missing or the marker flips.
        self.assertEqual( offline[ "response" ], "no" )         # the default is DELIVERED
        self.assertIs( offline[ "default_used" ], True )        # MARKED as a substitution

    async def test_response_required_offline_no_default_503( self ):
        ws = _ws_manager( is_connected=False, connection_count=0 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await self._call( Mock(), ws, response_requested=True, response_type="yes_no",
                                  response_default=None )
        self.assertEqual( ctx.exception.status_code, 503 )

    # ---- response-required online (prediction + SSE) ----
    def _online_repo( self ):
        repo = Mock()
        repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        return repo

    def _online_item( self ):
        item = Mock(); item.response_default = "x"; item.to_dict.return_value = {}
        return item

    async def test_online_prediction_override_returns_sse( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, response_requested=True, response_type="yes_no",
                                    response_default="no", prediction_hint_override='{"hint": 1}' )
        self.assertIsInstance( out, StreamingResponse )
        self.assertEqual( len( self.database.called( "log_prediction" ) ), 1 )

    async def test_online_prediction_engine_enabled( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        pred = Mock(); pred.metadata = {}; pred.confidence = 0.9; pred.category = "yes"
        pred.to_hint_dict.return_value = { "h": 1 }
        engine = Mock(); engine.enabled = True; engine.confidence_threshold = 0.5
        engine.predict.return_value = pred
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=engine ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        self.assertIsInstance( out, StreamingResponse )
        engine.predict.assert_called_once()

    async def test_predict_runs_off_event_loop_thread( self ):
        # FM-7 regression guard: predict() must run on a WORKER thread (via
        # asyncio.to_thread), never the event-loop thread — otherwise a slow
        # GPU embedding / LanceDB search freezes the loop and /health times out.
        # Reverting to a bare `prediction_engine.predict(...)` call makes predict
        # run on the loop thread → this assertion fails. Deterministic, no sleep.
        loop_thread_id = threading.get_ident()
        captured       = {}
        def _capture_predict( payload ):
            captured[ "thread_id" ] = threading.get_ident()
            pred = Mock(); pred.metadata = {}; pred.confidence = 0.9; pred.category = "yes"
            pred.to_hint_dict.return_value = { "h": 1 }
            return pred
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        engine = Mock(); engine.enabled = True; engine.confidence_threshold = 0.5
        engine.predict.side_effect = _capture_predict
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=engine ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        self.assertIsInstance( out, StreamingResponse )
        engine.predict.assert_called_once()
        self.assertIn( "thread_id", captured )
        self.assertNotEqual( captured[ "thread_id" ], loop_thread_id,
                             "predict() ran on the event-loop thread — FM-7 offload regressed (must use asyncio.to_thread)" )

    async def test_online_prediction_engine_raises_nonfatal( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine", side_effect=Exception( "pred down" ) ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        self.assertIsInstance( out, StreamingResponse )

    async def test_online_prediction_engine_disabled( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        engine = Mock(); engine.enabled = False
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=engine ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        self.assertIsInstance( out, StreamingResponse )
        engine.predict.assert_not_called()   # disabled → 784->807 false arm

    async def test_online_prediction_metadata_none_low_confidence( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        pred = Mock(); pred.metadata = None; pred.confidence = 0.1; pred.category = "no"
        engine = Mock(); engine.enabled = True; engine.confidence_threshold = 0.5
        engine.predict.return_value = pred
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=engine ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        self.assertIsInstance( out, StreamingResponse )   # metadata None + conf<threshold false arms

    # ---- vote-gate stamp (Stage 3 — threshold carried IN the hint payload) ----
    def _vote_engine( self, voting_enabled=True, threshold=0.5 ):
        pred = Mock(); pred.metadata = {}; pred.confidence = 0.9; pred.category = "yes"
        pred.to_hint_dict.return_value = { "predicted_value": "yes" }
        engine = Mock(); engine.enabled = True; engine.confidence_threshold = 0.5
        engine.hint_voting_enabled                = voting_enabled
        engine.hint_vote_min_confidence_threshold = threshold
        engine.predict.return_value = pred
        return engine

    async def test_vote_gate_stamped_when_voting_enabled( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=self._vote_engine() ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        pushed_hint = nq.push_notification.call_args.kwargs[ "prediction_hint" ]
        self.assertEqual( pushed_hint[ "vote_min_confidence_threshold" ], 0.5 )

    async def test_vote_gate_not_stamped_when_voting_disabled( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine",
                    return_value=self._vote_engine( voting_enabled=False ) ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        pushed_hint = nq.push_notification.call_args.kwargs[ "prediction_hint" ]
        self.assertNotIn( "vote_min_confidence_threshold", pushed_hint )

    async def test_vote_gate_respects_override_preset( self ):
        # An override hint that pre-sets the gate keeps its value — the stamp block
        # must not second-guess it (and must not even need the engine).
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine",
                    side_effect=Exception( "engine must not be consulted" ) ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no",
                              prediction_hint_override='{"predicted_value": "yes", "vote_min_confidence_threshold": 0.25}' )
        pushed_hint = nq.push_notification.call_args.kwargs[ "prediction_hint" ]
        self.assertEqual( pushed_hint[ "vote_min_confidence_threshold" ], 0.25 )

    async def test_vote_gate_stamp_error_nonfatal( self ):
        # predict succeeds (first get_prediction_engine call), the stamp's second
        # call blows up → notification still goes out, hint just lacks the gate.
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=self._online_repo() ), \
             patch( "cosa.agents.prediction_engine.get_prediction_engine",
                    side_effect=[ self._vote_engine(), Exception( "gate down" ) ] ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            out = await self._call( nq, ws, response_requested=True, response_type="yes_no", response_default="no" )
        self.assertIsInstance( out, StreamingResponse )
        pushed_hint = nq.push_notification.call_args.kwargs[ "prediction_hint" ]
        self.assertNotIn( "vote_min_confidence_threshold", pushed_hint )

    async def _drain( self, response ):
        chunks = []
        async for c in response.body_iterator:
            chunks.append( c )
        return "".join( chunks )

    async def _make_sse( self, nq, ws ):
        return await self._call( nq, ws, response_requested=True, response_type="yes_no",
                                 response_default="no", prediction_hint_override='{"hint": 1}' )

    async def test_sse_response_received_path( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        fixed_id = uuid.uuid4()
        repo = Mock(); repo.create_notification.return_value = Mock( id=fixed_id )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            resp = await self._make_sse( nq, ws )
            nid = str( fixed_id )
            # Simulate a response arriving before the stream is drained.
            N.pending_responses[ nid ][ "response_data" ] = "yes"
            with patch.object( N.asyncio, "wait_for", _wait_for_stub() ):
                body = await self._drain( resp )
        self.assertIn( "responded", body )
        self.assertNotIn( nid, N.pending_responses )   # finally cleanup
        self.assertEqual( len( self.database.called( "log_prediction" ) ), 1 )

    async def test_sse_timeout_path( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        fixed_id = uuid.uuid4()
        repo = Mock(); repo.create_notification.return_value = Mock( id=fixed_id )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            resp = await self._make_sse( nq, ws )
            with patch.object( N.asyncio, "wait_for", _wait_for_stub( exc=asyncio.TimeoutError() ) ):
                body = await self._drain( resp )
        self.assertIn( "expired", body )
        self.assertEqual( len( self.database.called( "log_prediction" ) ), 1 )

    async def test_sse_timeout_path_ws_emit_failure( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        ws.emit_to_user_or_listener_sync.side_effect = Exception( "ws gone" )
        fixed_id = uuid.uuid4()
        repo = Mock(); repo.create_notification.return_value = Mock( id=fixed_id )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            resp = await self._make_sse( nq, ws )
            with patch.object( N.asyncio, "wait_for", _wait_for_stub( exc=asyncio.TimeoutError() ) ):
                body = await self._drain( resp )
        self.assertIn( "expired", body )
        self.assertEqual( len( self.database.called( "log_prediction" ) ), 1 )

    async def test_sse_finally_entry_already_removed( self ):
        # Delete the pending_responses entry before draining: reading
        # response_data at 849 raises KeyError → generic except → finally's
        # `if notification_id in pending_responses` takes the false (exit) arm.
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        fixed_id = uuid.uuid4()
        repo = Mock(); repo.create_notification.return_value = Mock( id=fixed_id )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            resp = await self._make_sse( nq, ws )
            N.pending_responses.pop( str( fixed_id ), None )
            with patch.object( N.asyncio, "wait_for", _wait_for_stub() ):
                body = await self._drain( resp )
        self.assertIn( "error", body )
        self.assertEqual( len( self.database.called( "log_prediction" ) ), 1 )

    async def test_sse_generic_error_path( self ):
        nq = Mock(); nq.push_notification.return_value = self._online_item()
        ws = _ws_manager( is_connected=True, connection_count=1 )
        fixed_id = uuid.uuid4()
        repo = Mock(); repo.create_notification.return_value = Mock( id=fixed_id )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._user_main() ), patch( "builtins.print" ):
            resp = await self._make_sse( nq, ws )
            with patch.object( N.asyncio, "wait_for", _wait_for_stub( exc=ValueError( "weird" ) ) ):
                body = await self._drain( resp )
        self.assertIn( "error", body )
        self.assertEqual( len( self.database.called( "log_prediction" ) ), 1 )


# ===========================================================================
# submit_notification_response
# ===========================================================================
class TestSubmitResponse( unittest.IsolatedAsyncioTestCase ):

    def _main_cfg( self, grace=300 ):
        cfg = Mock(); cfg.get.return_value = grace
        m = Mock(); m.config_mgr = cfg
        return m

    async def test_missing_notification_id_422( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await submit_notification_response( authenticated_user_id=UID_STR, request_body={ "response_value": "yes" }, ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 422 )

    async def test_missing_response_value_422( self ):
        with self.assertRaises( HTTPException ) as ctx:
            await submit_notification_response( authenticated_user_id=UID_STR, request_body={ "notification_id": UID_STR }, ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 422 )

    async def test_empty_string_response_400( self ):
        with patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "   " },
                    ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_notification_not_found_404( self ):
        repo = Mock(); repo.get_by_id.return_value = None
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "yes" },
                    ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_already_responded_400( self ):
        notif = Mock(); notif.state = "responded"; notif.recipient_id = UID_STR
        repo = Mock(); repo.get_by_id.return_value = notif
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "yes" },
                    ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_expired_beyond_grace_400( self ):
        notif = Mock(); notif.state = "expired"; notif.recipient_id = UID_STR
        notif.expires_at = datetime.now( timezone.utc ) - timedelta( seconds=10000 )
        repo = Mock(); repo.get_by_id.return_value = notif
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._main_cfg( grace=300 ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "yes" },
                    ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_expired_within_grace_accepted( self ):
        notif = Mock(); notif.state = "expired"; notif.recipient_id = UID_STR
        notif.expires_at = datetime.now( timezone.utc ) - timedelta( seconds=5 )
        notif.recipient_id = UID_STR; notif.job_id = None     # a seat's card: its late answer is handed back
        notif.sender_id = None; notif.sender_persona = None
        repo = Mock(); repo.get_by_id.return_value = notif; repo.update_response.return_value = True
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "get_formatted_time_display", return_value="12:00 EST" ), \
             patch.object( N, "get_formatted_date_display", return_value="2026-06-01" ), \
             _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
            out = await submit_notification_response( authenticated_user_id=UID_STR,
                request_body={ "notification_id": UID_STR, "response_value": "yes" },
                ws_manager=_ws_manager() )
        self.assertEqual( out[ "status" ], "success" )

    async def test_expired_job_card_within_grace_refused_400( self ):
        N.pending_responses.pop( UID_STR, None )
        notif = Mock(); notif.state = "expired"; notif.recipient_id = UID_STR; notif.job_id = "dr-a1b2c3d4"
        notif.expires_at = datetime.now( timezone.utc ) - timedelta( seconds=5 ); notif.response_default = "no"
        repo = Mock(); repo.get_by_id.return_value = notif
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "yes" },
                    ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 400 )
        self.assertIn( "already decided by its default (no)", ctx.exception.detail )
        repo.update_response.assert_not_called()

    async def test_update_response_false_500( self ):
        notif = Mock(); notif.state = "delivered"; notif.recipient_id = UID_STR; notif.job_id = None
        notif.sender_id = None; notif.sender_persona = None
        repo = Mock(); repo.get_by_id.return_value = notif; repo.update_response.return_value = False
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "yes" },
                    ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 500 )

    async def test_success_dict_value_with_prediction_and_sse_signal( self ):
        notif = Mock(); notif.state = "delivered"; notif.recipient_id = UID_STR; notif.job_id = "dr-a1b2c3d4"
        notif.sender_id = None; notif.sender_persona = None
        repo = Mock(); repo.get_by_id.return_value = notif; repo.update_response.return_value = True
        # Seed an SSE waiter + prediction result for this notification id.
        N.pending_responses[ UID_STR ] = { "event": asyncio.Event(), "response_data": None }
        pred_res = Mock(); pred_res.response_type = "yes_no"
        N.pending_responses[ UID_STR ][ "prediction_result" ] = pred_res
        engine = Mock(); engine.record_outcome_from_ledger.return_value = False   # no forecast row: the in-memory fallback runs
        ws = _ws_manager()
        try:
            with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
                 patch.object( N, "NotificationRepository", return_value=repo ), \
                 patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=engine ), \
                 patch.object( N, "get_formatted_time_display", return_value="12:00 EST" ), \
                 patch.object( N, "get_formatted_date_display", return_value="2026-06-01" ), \
                 _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
                out = await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": { "value": "blue" } },
                    ws_manager=ws )
            self.assertEqual( out[ "status" ], "success" )
            engine.record_outcome.assert_called_once()
            self.assertTrue( N.pending_responses[ UID_STR ][ "event" ].is_set() )
        finally:
            N.pending_responses.pop( UID_STR, None )

    async def test_record_outcome_runs_off_event_loop_thread( self ):
        # FM-7 regression guard (symmetric to predict): record_outcome() does
        # 3-5 GPU embeddings + a LanceDB write; it must run on a WORKER thread,
        # never the event-loop thread, or the response path freezes /health.
        # Reverting to a bare call makes this assertion fail. Deterministic.
        loop_thread_id = threading.get_ident()
        captured       = {}
        def _capture_record( **kwargs ):
            captured[ "thread_id" ] = threading.get_ident()
        notif = Mock(); notif.state = "delivered"; notif.recipient_id = UID_STR; notif.job_id = None
        notif.sender_id = None; notif.sender_persona = None
        repo = Mock(); repo.get_by_id.return_value = notif; repo.update_response.return_value = True
        N.pending_responses[ UID_STR ] = { "event": asyncio.Event(), "response_data": None,
                                           "prediction_result": Mock( response_type="yes_no" ) }
        engine = Mock(); engine.record_outcome.side_effect = _capture_record
        engine.record_outcome_from_ledger.return_value = False
        try:
            with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
                 patch.object( N, "NotificationRepository", return_value=repo ), \
                 patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=engine ), \
                 patch.object( N, "get_formatted_time_display", return_value="12:00 EST" ), \
                 patch.object( N, "get_formatted_date_display", return_value="2026-06-01" ), \
                 _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
                out = await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "yes" },
                    ws_manager=_ws_manager() )
            self.assertEqual( out[ "status" ], "success" )
            engine.record_outcome.assert_called_once()
            self.assertIn( "thread_id", captured )
            self.assertNotEqual( captured[ "thread_id" ], loop_thread_id,
                                 "record_outcome() ran on the event-loop thread — FM-7 offload regressed" )
        finally:
            N.pending_responses.pop( UID_STR, None )

    async def test_prediction_outcome_recording_error_nonfatal( self ):
        notif = Mock(); notif.state = "delivered"; notif.recipient_id = UID_STR; notif.job_id = None
        notif.sender_id = None; notif.sender_persona = None
        repo = Mock(); repo.get_by_id.return_value = notif; repo.update_response.return_value = True
        N.pending_responses[ UID_STR ] = { "event": asyncio.Event(), "response_data": None,
                                           "prediction_result": Mock( response_type="yes_no" ) }
        engine = Mock(); engine.record_outcome.side_effect = Exception( "record down" )
        engine.record_outcome_from_ledger.return_value = False
        try:
            with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
                 patch.object( N, "NotificationRepository", return_value=repo ), \
                 patch( "cosa.agents.prediction_engine.get_prediction_engine", return_value=engine ), \
                 patch.object( N, "get_formatted_time_display", return_value="12:00 EST" ), \
                 patch.object( N, "get_formatted_date_display", return_value="2026-06-01" ), \
                 _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
                out = await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": UID_STR, "response_value": "yes" }, ws_manager=_ws_manager() )
            self.assertEqual( out[ "status" ], "success" )   # outcome-recording error swallowed
        finally:
            N.pending_responses.pop( UID_STR, None )

    async def test_success_ws_broadcast_failure_nonfatal( self ):
        notif = Mock(); notif.state = "delivered"; notif.recipient_id = UID_STR; notif.job_id = None
        notif.sender_id = None; notif.sender_persona = None
        repo = Mock(); repo.get_by_id.return_value = notif; repo.update_response.return_value = True
        ws = _ws_manager(); ws.emit_to_user_or_listener_sync.side_effect = Exception( "ws down" )
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "get_formatted_time_display", return_value="12:00 EST" ), \
             patch.object( N, "get_formatted_date_display", return_value="2026-06-01" ), \
             _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
            out = await submit_notification_response( authenticated_user_id=UID_STR,
                request_body={ "notification_id": UID_STR, "response_value": "yes" }, ws_manager=ws )
        self.assertEqual( out[ "status" ], "success" )

    async def test_outer_exception_500( self ):
        # A GENUINE server failure inside the try still answers 500.
        #
        # ⚠️ RE-AIMED 2026-09-10 (Rio, row e20e249a). This used to send a malformed id and
        # expect 500, and it was red on the working branch at e4c49fd2: row 96cf5cec made a
        # malformed id a deliberate 422, pinned by
        # test_notify_response_malformed_id_is_a_client_error.py. What this test is FOR is the
        # blanket handler, so it now breaks the one thing a malformed id no longer reaches.
        with patch.object( N, "_submit_response_sync", side_effect=RuntimeError( "db down" ) ), \
             _patch_fastapi_main( self._main_cfg() ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await submit_notification_response( authenticated_user_id=UID_STR,
                    request_body={ "notification_id": "not-a-uuid", "response_value": "yes" },
                    ws_manager=_ws_manager() )
        self.assertEqual( ctx.exception.status_code, 500 )


class TestLateAnswerHandback( unittest.IsolatedAsyncioTestCase ):
    """
    Section C (§4.3): the handback route.

    C-V4  — the one-line live fix: when the ask carried no job_id, the
            notification_responded emit routes on the asking session's #hash8
            (asker_hash8), so it reaches that session's cc-listener. Red-proof:
            delete `or asker_hash8` → the emit routes on None → this goes red.
    setter(a) — answer_delivered_at is RECEIPT-gated: it is stamped ONLY when the
            live SSE waiter is woken (a genuine in-process receipt), and NEVER
            when there is no waiter (a bare emit is a send, not a receipt).
    """

    def _delivered_notif( self, sender_id, job_id=None ):
        notif = Mock(); notif.state = "delivered"; notif.recipient_id = UID_STR
        notif.job_id = job_id; notif.sender_id = sender_id; notif.sender_persona = "tiberius"
        notif.expires_at = datetime.now( timezone.utc ) + timedelta( minutes=5 )     # still open, so a job's card is not refused
        return notif

    async def _submit( self, notif, ws, repo ):
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "get_formatted_time_display", return_value="12:00 EST" ), \
             patch.object( N, "get_formatted_date_display", return_value="2026-06-01" ), \
             _patch_fastapi_main( Mock( config_mgr=Mock( get=Mock( return_value=300 ), get_required=Mock( return_value="America/New_York" ) ) ) ), \
             patch( "builtins.print" ):
            return await submit_notification_response( authenticated_user_id=UID_STR,
                request_body={ "notification_id": UID_STR, "response_value": "yes" }, ws_manager=ws )

    # NOTE: test_cv4_emit_routes_on_asker_hash8_when_no_job_id and
    # test_setter_a_marks_delivered_only_when_sse_waiter_woken were lifted into
    # src/tests/unit/test_late_answer_setter_a_wiring.py — they guard the
    # job_id-or-asker_hash8 emit line + the SSE-waiter setter-(a) call, which land
    # in a later notifications.py commit. They ride WITH that code so a test never
    # sits red against a tree that has not received its subject yet.

    async def test_setter_a_not_marked_without_sse_waiter( self ):
        # NO waiter → a bare emit is a SEND, not a receipt → mark_answer_delivered
        # must NOT fire; the row stays owed for catch-up. (Receipt-gating invariant.)
        N.pending_responses.pop( UID_STR, None )
        notif = self._delivered_notif( sender_id="claude.code@x#abcd1234", job_id="dr-1" )
        repo = Mock(); repo.get_by_id.return_value = notif; repo.update_response.return_value = True
        await self._submit( notif, _ws_manager(), repo )
        repo.mark_answer_delivered.assert_not_called()


# ===========================================================================
# Simple endpoint error paths (exception → 500)
# ===========================================================================
class TestSimpleEndpointErrors( unittest.IsolatedAsyncioTestCase ):

    async def test_get_next_notification_error_500( self ):
        nq = Mock(); nq.get_next_unplayed.side_effect = Exception( "x" )
        with patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_next_notification( user_id="u1", notification_queue=nq )
        self.assertEqual( ctx.exception.status_code, 500 )

    async def test_mark_played_error_500( self ):
        nq = Mock(); nq.mark_played.side_effect = Exception( "x" )
        with patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await mark_notification_played( notification_id="n1", notification_queue=nq )
        self.assertEqual( ctx.exception.status_code, 500 )

    async def test_delete_notification_error_500( self ):
        nq = Mock(); nq.delete_by_id_hash.side_effect = Exception( "x" )
        nq.get_by_id_hash.return_value = Mock( user_id=UID_STR )
        with patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await delete_notification( notification_id="n1", authenticated_user_id=UID_STR, notification_queue=nq )
        self.assertEqual( ctx.exception.status_code, 500 )


# ===========================================================================
# Sender / conversation / history endpoint family
# ===========================================================================
class TestSenderHistoryEndpoints( unittest.IsolatedAsyncioTestCase ):

    EMAIL = "ricardo.felipe.ruiz@gmail.com"

    def _cfg_main( self, tz="America/New_York" ):
        cfg = Mock(); cfg.get.return_value = tz; cfg.get_required.return_value = tz
        m = Mock(); m.config_mgr = cfg
        return m

    def _patch_cfgmgr( self, tz="America/New_York" ):
        cfg = Mock(); cfg.get.return_value = tz; cfg.get_required.return_value = tz
        return patch( "cosa.config.configuration_manager.ConfigurationManager", return_value=cfg )

    # ---- bulk_delete_notifications ----
    async def test_bulk_delete_hours_invalid_400( self ):
        with patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await bulk_delete_notifications( user_email=self.EMAIL, hours=0, exclude_own_jobs=False )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_bulk_delete_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await bulk_delete_notifications( user_email=self.EMAIL, hours=None, exclude_own_jobs=False )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_bulk_delete_success_with_exclude_own_jobs( self ):
        repo = Mock(); repo.bulk_delete_by_user.return_value = 3
        tracker = Mock(); tracker.get_jobs_for_user.return_value = [ "j1" ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR, "uid": "u1" } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch( "cosa.rest.queue_extensions.user_job_tracker", tracker ), patch( "builtins.print" ):
            out = await bulk_delete_notifications( user_email=self.EMAIL, hours=24, exclude_own_jobs=True )
        self.assertEqual( out[ "deleted_count" ], 3 )

    async def test_bulk_delete_uuid_id_arm_and_error_500( self ):
        # id already a UUID (covers the non-str ternary arm) + repo raises → 500
        repo = Mock(); repo.bulk_delete_by_user.side_effect = Exception( "boom" )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_UUID, "uid": "u1" } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await bulk_delete_notifications( user_email=self.EMAIL, hours=None, exclude_own_jobs=False )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- get_senders_with_activity ----
    async def test_senders_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_senders_with_activity( user_email=self.EMAIL, hours=None )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_senders_success_with_hours_filter( self ):
        recent = datetime.now( timezone.utc )
        repo = Mock(); repo.get_sender_last_activities.return_value = [ { "sender_id": "s", "last_activity": recent } ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_senders_with_activity( user_email=self.EMAIL, hours=24 )
        self.assertEqual( len( out ), 1 )
        self.assertIsInstance( out[ 0 ][ "last_activity" ], str )

    async def test_senders_error_500( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_senders_with_activity( user_email=self.EMAIL, hours=None )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- get_sender_conversation ----
    def _notif( self ):
        n = Mock()
        n.id = uuid.uuid4(); n.sender_id = "s"; n.message = "m"; n.title = "t"; n.type = "progress"
        n.priority = "low"; n.state = "delivered"; n.is_hidden = False; n.abstract = ""
        n.created_at = datetime.now( timezone.utc ); n.delivered_at = None; n.responded_at = None
        n.response_requested = False; n.response_type = None; n.response_value = None
        n.job_id = None; n.progress_group_id = None
        return n

    async def test_conversation_user_not_found_404( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_conversation( sender_id="s", user_email=self.EMAIL, hours=24, anchor=None )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_conversation_bad_anchor_400( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_conversation( sender_id="s", user_email=self.EMAIL, hours=24, anchor="bad-stamp" )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_conversation_success_with_anchor( self ):
        repo = Mock(); repo.get_sender_conversation.return_value = [ self._notif() ]
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_sender_conversation( sender_id="s", user_email=self.EMAIL, hours=24,
                                                 anchor="2026-06-01T00:00:00Z" )
        self.assertEqual( len( out ), 1 )

    async def test_conversation_error_500( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_conversation( sender_id="s", user_email=self.EMAIL, hours=24, anchor=None )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- delete_sender_conversation ----
    async def test_delete_conversation_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await delete_sender_conversation( sender_id="s", user_email=self.EMAIL )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_delete_conversation_success( self ):
        repo = Mock(); repo.delete_by_sender.return_value = 2
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            nq  = Mock(); nq.get_user_notifications.return_value = []
            out = await delete_sender_conversation( sender_id="s", user_email=self.EMAIL, notification_queue=nq )
        self.assertEqual( out[ "deleted_count" ], 2 )
        nq.get_user_notifications.assert_called_once_with( UID_STR )

    async def test_delete_conversation_error_500( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await delete_sender_conversation( sender_id="s", user_email=self.EMAIL )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- get_sender_conversation_by_date ----
    async def test_by_date_user_not_found_404( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_conversation_by_date( sender_id="s", user_email=self.EMAIL,
                                                       hours=168, anchor=None, include_hidden=False )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_by_date_bad_anchor_400( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_conversation_by_date( sender_id="s", user_email=self.EMAIL,
                                                       hours=168, anchor="nope", include_hidden=False )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_by_date_success( self ):
        repo = Mock(); repo.get_sender_conversations_by_date.return_value = { "2026-06-01": [ self._notif() ] }
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_sender_conversation_by_date( sender_id="s", user_email=self.EMAIL,
                                                         hours=168, anchor="2026-06-01T00:00:00Z", include_hidden=True )
        self.assertIn( "2026-06-01", out )

    async def test_by_date_error_500( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_conversation_by_date( sender_id="s", user_email=self.EMAIL,
                                                       hours=168, anchor=None, include_hidden=False )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- soft_delete_by_date ----
    async def test_soft_delete_bad_date_400( self ):
        with patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await soft_delete_by_date( sender_id="s", user_email=self.EMAIL, date_string="2026/06/01" )
        self.assertEqual( ctx.exception.status_code, 400 )

    async def test_soft_delete_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await soft_delete_by_date( sender_id="s", user_email=self.EMAIL, date_string="2026-06-01" )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_soft_delete_success( self ):
        repo = Mock(); repo.soft_delete_by_date.return_value = 5
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await soft_delete_by_date( sender_id="s", user_email=self.EMAIL, date_string="2026-06-01" )
        self.assertEqual( out[ "hidden_count" ], 5 )

    async def test_soft_delete_error_500( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await soft_delete_by_date( sender_id="s", user_email=self.EMAIL, date_string="2026-06-01" )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- get_sender_date_summaries ----
    async def test_date_summaries_user_not_found_404( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_date_summaries( sender_id="s", user_email=self.EMAIL, include_hidden=False )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_date_summaries_success( self ):
        repo = Mock(); repo.get_sender_date_summaries.return_value = [ { "date": "2026-06-01", "count": 3 } ]
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_sender_date_summaries( sender_id="s", user_email=self.EMAIL, include_hidden=True )
        self.assertEqual( len( out ), 1 )

    async def test_date_summaries_error_500( self ):
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_sender_date_summaries( sender_id="s", user_email=self.EMAIL, include_hidden=False )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- get_visible_senders ----
    async def test_visible_senders_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_visible_senders( user_email=self.EMAIL, hours=None, include_hidden=False, exclude_own_jobs=False )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_visible_senders_success_with_exclude_and_hours( self ):
        recent = datetime.now( timezone.utc )
        repo = Mock()
        repo.get_sender_last_activities_visible.return_value = [ { "sender_id": "s#abcd1234", "last_activity": recent } ]
        tracker = Mock(); tracker.get_jobs_for_user.return_value = [ "j1" ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR, "uid": "u1" } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch( "cosa.rest.queue_extensions.user_job_tracker", tracker ), \
             patch.object( N, "_voice_persona_for_sender_id", return_value=None ), patch( "builtins.print" ):
            out = await get_visible_senders( user_email=self.EMAIL, hours=24, include_hidden=False, exclude_own_jobs=True )
        self.assertEqual( len( out ), 1 )
        self.assertIsInstance( out[ 0 ][ "last_activity" ], str )

    async def test_visible_senders_error_500( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_visible_senders( user_email=self.EMAIL, hours=None, include_hidden=False, exclude_own_jobs=False )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- get_active_conversation ----
    async def test_active_conversation_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_active_conversation( user_email=self.EMAIL )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_active_conversation_success_uuid_id_arm( self ):
        repo = Mock(); repo.get_active_conversation.return_value = "s#abcd1234"
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_UUID } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_active_conversation( user_email=self.EMAIL )
        self.assertEqual( out[ "active_sender_id" ], "s#abcd1234" )

    async def test_active_conversation_error_500( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_active_conversation( user_email=self.EMAIL )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- get_project_sessions ----
    async def test_project_sessions_user_not_found_404( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", return_value=None ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_project_sessions( project="lupin", user_email=self.EMAIL )
        self.assertEqual( ctx.exception.status_code, 404 )

    async def test_project_sessions_success( self ):
        recent = datetime.now( timezone.utc )
        repo = Mock(); repo.get_sessions_for_project.return_value = [ { "session_id": "x", "last_activity": recent } ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_project_sessions( project="Lupin", user_email=self.EMAIL )
        self.assertEqual( len( out ), 1 )
        self.assertIsInstance( out[ 0 ][ "last_activity" ], str )

    async def test_project_sessions_error_500( self ):
        with patch( "cosa.rest.user_service.get_user_by_email", side_effect=Exception( "x" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_project_sessions( project="lupin", user_email=self.EMAIL )
        self.assertEqual( ctx.exception.status_code, 500 )

    # ---- branch-arm fills: hours=None / null last_activity / anchor=None / null created_at ----
    async def test_senders_no_hours_with_null_activity( self ):
        repo = Mock()
        repo.get_sender_last_activities.return_value = [
            { "sender_id": "s1", "last_activity": None },                      # falsy → if-false arm
            { "sender_id": "s2", "last_activity": datetime.now( timezone.utc ) },
        ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_senders_with_activity( user_email=self.EMAIL, hours=None )   # hours None → 1497->1505
        self.assertEqual( len( out ), 2 )
        self.assertIsNone( out[ 0 ][ "last_activity" ] )

    async def test_conversation_no_anchor_null_created( self ):
        n = self._notif(); n.created_at = None        # format_time_display(None) → 1604
        repo = Mock(); repo.get_sender_conversation.return_value = [ n ]
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_sender_conversation( sender_id="s", user_email=self.EMAIL, hours=24, anchor=None )
        self.assertIsNone( out[ 0 ][ "time_display" ] )

    async def test_by_date_no_anchor_null_created( self ):
        n = self._notif(); n.created_at = None
        repo = Mock(); repo.get_sender_conversations_by_date.return_value = { "2026-06-01": [ n ] }
        with self._patch_cfgmgr(), \
             patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_sender_conversation_by_date( sender_id="s", user_email=self.EMAIL,
                                                         hours=168, anchor=None, include_hidden=False )
        self.assertIsNone( out[ "2026-06-01" ][ 0 ][ "time_display" ] )

    async def test_visible_senders_no_exclude_no_hours_null_activity( self ):
        repo = Mock()
        repo.get_sender_last_activities_visible.return_value = [ { "sender_id": "s", "last_activity": None } ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR, "uid": "u1" } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "_voice_persona_for_sender_id", return_value=None ), patch( "builtins.print" ):
            out = await get_visible_senders( user_email=self.EMAIL, hours=None,
                                             include_hidden=False, exclude_own_jobs=False )
        self.assertIsNone( out[ 0 ][ "last_activity" ] )

    async def test_project_sessions_null_activity( self ):
        repo = Mock(); repo.get_sessions_for_project.return_value = [ { "session_id": "x", "last_activity": None } ]
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), patch( "builtins.print" ):
            out = await get_project_sessions( project="lupin", user_email=self.EMAIL )
        self.assertIsNone( out[ 0 ][ "last_activity" ] )


# ===========================================================================
# generate_session_gist
# ===========================================================================
class TestGenerateGist( unittest.IsolatedAsyncioTestCase ):

    async def test_empty_inputs_returns_empty_session( self ):
        out = await generate_session_gist( request_body={ "messages": [], "abstracts": [] } )
        self.assertEqual( out[ "gist" ], "Empty session" )

    async def test_whitespace_only_returns_empty_session( self ):
        out = await generate_session_gist( request_body={ "messages": [ "   " ], "abstracts": [] } )
        self.assertEqual( out[ "gist" ], "Empty session" )

    async def test_success( self ):
        gister = Mock(); gister.get_gist.return_value = "Three Word Gist"
        with patch( "cosa.memory.gister.Gister", return_value=gister ), patch( "builtins.print" ):
            out = await generate_session_gist( request_body={ "messages": [ "fix the bug" ], "abstracts": [ "abc" ] } )
        self.assertEqual( out[ "gist" ], "Three Word Gist" )

    async def test_error_500( self ):
        with patch( "cosa.memory.gister.Gister", side_effect=Exception( "llm down" ) ), patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await generate_session_gist( request_body={ "messages": [ "x" ], "abstracts": [] } )
        self.assertEqual( ctx.exception.status_code, 500 )


# ===========================================================================
# get_undelivered_notifications — HTTPException passthrough (lever-D inbox)
# ===========================================================================
class TestGetUndeliveredNotifications( unittest.IsolatedAsyncioTestCase ):
    """Coverage for the get_undelivered_notifications HTTPException re-raise arm."""

    async def test_http_exception_is_reraised_not_wrapped( self ):
        """
        Ensures an HTTPException raised inside the query block is re-raised verbatim.

        The handler's `except HTTPException: raise` arm must propagate the original
        status code (here 503) rather than masking it as a generic 500 via the
        broad `except Exception` arm below it.
        """
        with patch.object( N, "_undelivered_max_age_hours",
                           side_effect=HTTPException( status_code=503, detail="db unavailable" ) ), \
             patch( "builtins.print" ):
            with self.assertRaises( HTTPException ) as ctx:
                await get_undelivered_notifications( authenticated_user_id=UID_STR )
        self.assertEqual( ctx.exception.status_code, 503 )       # re-raised verbatim, NOT wrapped to 500


class TestPersonaStamping( unittest.IsolatedAsyncioTestCase ):
    """
    Section B (§4.2): sender_persona/sender_icon are stamped on response-required
    ask rows so persona-keyed retrieval (ruling 6) can find late answers.

    B-V1  — the persona VALUE survives the persist path (asserted on the stored
            string, i.e. the same string a DM from that session stores — never a
            dict key named "name"), for BOTH resolved states (online/offline).
    B-V3  — the endpoint stamps on the OFFLINE branch too (audit-completeness;
            red if reverted to online-only or the hoisted lookup is removed).
    B-V4  — a persona-less ask stamps NULL sender_persona AND emits the audible
            WARNING naming the sender_id (K-B3 documented fate).
    """

    EMAIL = "ricardo.felipe.ruiz@gmail.com"

    # ---- B-V1: persona value survives _persist_response_required_sync ----
    def _run_persist( self, state ):
        mock_db = Mock(); repo = Mock()
        repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch( "builtins.print" ):
            N._persist_response_required_sync(
                "claude.code@x#abcd1234", UID_STR, "hi", "custom", "medium", "T",
                None, "yes_no", "no", None, 120, None, None, state,
                "tiberius", "👑"
            )
        return repo

    def test_bv1_online_persist_stamps_persona_value( self ):
        kwargs = self._run_persist( "delivered" ).create_notification.call_args.kwargs
        self.assertEqual( kwargs[ "sender_persona" ], "tiberius" )   # the STORED VALUE, not a key
        self.assertEqual( kwargs[ "sender_icon" ], "👑" )

    def test_bv1_offline_persist_stamps_persona_value( self ):
        kwargs = self._run_persist( "expired" ).create_notification.call_args.kwargs
        self.assertEqual( kwargs[ "sender_persona" ], "tiberius" )
        self.assertEqual( kwargs[ "sender_icon" ], "👑" )

    # ---- endpoint helper: offline response-required ask ----
    async def _call_offline_ask( self, persona_payload, printer=None ):
        ws = _ws_manager( is_connected=False, connection_count=0 )
        mock_db = Mock(); repo = Mock()
        repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        printer = printer or Mock()
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( mock_db ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "_voice_persona_for_sender_id", return_value=persona_payload ), \
             _patch_fastapi_main( Mock( app_debug=False, app_verbose=False ) ), \
             patch( "builtins.print", printer ):
            await notify_user(
                authenticated_user_id="svc", message="Hello world", type="progress",
                direction="ai_to_human", priority="medium", target_user=self.EMAIL,
                response_requested=True, response_type="yes_no", timeout_seconds=120,
                response_default="no", title=None, sender_id=None, response_options=None,
                abstract=None, job_id=None, queue_name=None, suppress_ding=False,
                progress_group_id=None, prediction_hint_override=None,
                display_qualifier_widget=False, session_name=None, idempotency_key=None,
                notification_queue=Mock(), ws_manager=ws,
            )
        return repo

    async def test_bv3_endpoint_offline_branch_stamps_persona( self ):
        kwargs = ( await self._call_offline_ask( { "name": "tiberius", "icon": "👑" } ) ).create_notification.call_args.kwargs
        self.assertEqual( kwargs[ "sender_persona" ], "tiberius" )
        self.assertEqual( kwargs[ "sender_icon" ], "👑" )

    async def test_bv4_persona_less_stamps_null_and_warns( self ):
        printer = Mock()
        repo = await self._call_offline_ask( None, printer=printer )
        self.assertIsNone( repo.create_notification.call_args.kwargs[ "sender_persona" ] )
        warned = [ c for c in printer.call_args_list
                   if c.args and "NO voice persona" in str( c.args[ 0 ] ) ]
        self.assertTrue( warned, "expected the persona-less WARNING to be printed" )
        self.assertIn( "claude.code@unknown.deepily.ai", str( warned[ 0 ].args[ 0 ] ) )


# ===========================================================================
# Ask-idempotency + re-attach (bug f433fbae D2)
# ===========================================================================
def _parse_frames( chunks ):
    """Parse a drained SSE body (list of 'data: {...}\\n\\n' strings) to dicts."""
    import json as _json
    return [ _json.loads( c.split( "data: ", 1 )[ 1 ].strip() ) for c in chunks if "data: " in c ]


class TestAskIdempotencyHelpers( unittest.TestCase ):
    """_record_ask_idempotency / _lookup_ask_idempotency and the value extractor."""

    def setUp( self ):
        N._ask_idempotency_index.clear()

    def test_record_then_lookup_hit( self ):
        N._record_ask_idempotency( "k", "nid-1" )
        self.assertEqual( N._lookup_ask_idempotency( "k" ), "nid-1" )

    def test_falsy_key_record_is_noop_and_lookup_none( self ):
        N._record_ask_idempotency( None, "nid" )        # no-op
        N._record_ask_idempotency( "", "nid" )          # no-op
        self.assertEqual( len( N._ask_idempotency_index ), 0 )
        self.assertIsNone( N._lookup_ask_idempotency( None ) )
        self.assertIsNone( N._lookup_ask_idempotency( "" ) )

    def test_lookup_miss_returns_none( self ):
        self.assertIsNone( N._lookup_ask_idempotency( "absent" ) )

    def test_ttl_eviction_drops_stale_keeps_fresh( self ):
        # Oldest-first order: a stale front entry is evicted; the fresh one survives.
        N._ask_idempotency_index[ "old" ]   = ( "nid-old",   time.time() - ( N._IDEMPOTENCY_TTL + 999 ) )
        N._ask_idempotency_index[ "fresh" ] = ( "nid-fresh", time.time() )
        self.assertIsNone( N._lookup_ask_idempotency( "old" ) )        # evicted
        self.assertEqual( N._lookup_ask_idempotency( "fresh" ), "nid-fresh" )

    def test_max_size_trim( self ):
        for i in range( N._IDEMPOTENCY_MAX + 5 ):
            N._record_ask_idempotency( f"k{i}", f"n{i}" )
        self.assertLessEqual( len( N._ask_idempotency_index ), N._IDEMPOTENCY_MAX )

    def test_extract_response_value_all_shapes( self ):
        import json as _json
        self.assertIsNone( N._extract_response_value( None ) )
        self.assertEqual( N._extract_response_value( { "value": "yes" } ), "yes" )
        self.assertEqual( N._extract_response_value( "yes" ), "yes" )
        self.assertEqual( N._extract_response_value( { "value": { "a": 1 } } ), _json.dumps( { "a": 1 } ) )
        self.assertEqual( N._extract_response_value( 42 ), _json.dumps( 42 ) )


class TestReadNotificationStateSync( unittest.TestCase ):
    """_read_notification_state_sync mirrors get_notification_response's fetch."""

    def test_present_row_projected( self ):
        row = Mock( state="delivered", response_value={ "value": "yes" }, responded_at=None )
        repo = Mock(); repo.get_by_id.return_value = row
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ):
            out = N._read_notification_state_sync( UID_STR )
        self.assertEqual( out, { "state": "delivered", "response_value": { "value": "yes" }, "responded_at": None } )

    def test_missing_row_returns_none( self ):
        repo = Mock(); repo.get_by_id.return_value = None
        with patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ):
            self.assertIsNone( N._read_notification_state_sync( UID_STR ) )


class TestAskReattachGenerator( unittest.IsolatedAsyncioTestCase ):
    """_ask_reattach_generator: ack + a terminal frame keyed on the original id."""

    async def _drain( self, agen ):
        return _parse_frames( [ c async for c in agen ] )

    async def test_responded_answer_streams_responded_frame( self ):
        row = { "responded_at": datetime( 2026, 1, 1, tzinfo=timezone.utc ),
                "response_value": { "value": "yes" }, "state": "responded" }
        with patch.object( N, "_read_notification_state_sync", Mock( return_value=row ) ):
            frames = await self._drain( N._ask_reattach_generator( "orig-nid", 5 ) )
        self.assertEqual( frames[ 0 ][ "status" ], "ack" )
        self.assertEqual( frames[ 0 ][ "notification_id" ], "orig-nid" )   # re-attach to ORIGINAL
        # `answered_by` is None: this row was stored without the door's stamp (row e20e249a).
        self.assertEqual( frames[ 1 ], { "status": "responded", "response": "yes", "default_used": False, "answered_by": None } )

    async def test_manufactured_default_streams_expired_default( self ):
        row = { "responded_at": None, "response_value": "no", "state": "expired" }
        with patch.object( N, "_read_notification_state_sync", Mock( return_value=row ) ):
            frames = await self._drain( N._ask_reattach_generator( "orig-nid", 5 ) )
        self.assertEqual( frames[ 1 ],
                          { "status": "expired", "response": "no", "default_used": True, "timeout": True } )

    async def test_no_answer_by_deadline_streams_expired_no_default( self ):
        row = { "responded_at": None, "response_value": None, "state": "delivered" }
        with patch.object( N, "_read_notification_state_sync", Mock( return_value=row ) ):
            frames = await self._drain( N._ask_reattach_generator( "orig-nid", 0 ) )   # deadline now
        self.assertEqual( frames[ 1 ],
                          { "status": "expired", "response": None, "default_used": False, "timeout": True } )

    async def test_row_gone_then_deadline( self ):
        with patch.object( N, "_read_notification_state_sync", Mock( return_value=None ) ):
            frames = await self._drain( N._ask_reattach_generator( "orig-nid", 0 ) )
        self.assertEqual( frames[ 1 ][ "status" ], "expired" )   # row missing → no answer

    async def test_polls_again_after_sleep_then_lands( self ):
        # First poll: no answer, deadline far → the sleep line runs → second poll lands.
        rows = [ { "responded_at": None, "response_value": None, "state": "delivered" },
                 { "responded_at": datetime( 2026, 1, 1, tzinfo=timezone.utc ),
                   "response_value": "yes", "state": "responded" } ]
        with patch.object( N, "_read_notification_state_sync", Mock( side_effect=rows ) ), \
             patch.object( N.asyncio, "sleep", AsyncMock() ) as slept:
            frames = await self._drain( N._ask_reattach_generator( "orig-nid", 100 ) )
        slept.assert_awaited()                                   # the poll-again path ran
        self.assertEqual( frames[ 1 ][ "response" ], "yes" )


class TestResponseRequiredIdempotencyHoist( unittest.IsolatedAsyncioTestCase ):
    """The hoisted dedup: a repeat key re-attaches instead of minting a 2nd card."""

    EMAIL = "test@example.com"

    def setUp( self ):
        N._ask_idempotency_index.clear()

    async def _call_nu( self, nq, ws, **overrides ):
        kwargs = dict(
            authenticated_user_id="svc", message="Hello world", type="progress",
            direction="ai_to_human", priority="medium", target_user=self.EMAIL,
            response_requested=True, response_type="yes_no", timeout_seconds=5,
            response_default="no", title=None, sender_id=None, response_options=None,
            abstract=None, job_id=None, queue_name=None, suppress_ding=False,
            progress_group_id=None, prediction_hint_override=None,
            display_qualifier_widget=False, session_name=None, idempotency_key=None,
            notification_queue=nq, ws_manager=ws,
        )
        kwargs.update( overrides )
        return await notify_user( **kwargs )

    async def test_duplicate_key_reattaches_without_new_card( self ):
        # Seed the index so the hoisted check fires. A create must NOT happen.
        N._ask_idempotency_index[ "dup" ] = ( "orig-nid", time.time() )
        ws   = _ws_manager( is_connected=True, connection_count=1 )
        nq   = Mock()
        repo = Mock()
        row  = { "responded_at": datetime( 2026, 1, 1, tzinfo=timezone.utc ),
                 "response_value": "yes", "state": "responded" }
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             patch.object( N, "_read_notification_state_sync", Mock( return_value=row ) ), \
             _patch_fastapi_main( Mock( app_debug=False, app_verbose=False ) ), patch( "builtins.print" ):
            out = await self._call_nu( nq, ws, idempotency_key="dup" )
            self.assertIsInstance( out, StreamingResponse )
            frames = _parse_frames( [ c async for c in out.body_iterator ] )

        self.assertEqual( frames[ 0 ][ "notification_id" ], "orig-nid" )   # re-attached to ORIGINAL
        repo.create_notification.assert_not_called()                        # NO second card
        nq.push_notification.assert_not_called()

    async def test_online_ask_records_the_key( self ):
        # A first (miss) online ask records key→id so a later retry can re-attach.
        ws   = _ws_manager( is_connected=True, connection_count=1 )
        item = Mock(); item.response_default = "no"; item.to_dict.return_value = {}
        nq   = Mock(); nq.push_notification.return_value = item
        repo = Mock(); repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( Mock( app_debug=False, app_verbose=False ) ), patch( "builtins.print" ):
            out = await self._call_nu( nq, ws, idempotency_key="new-online" )
        self.assertIsInstance( out, StreamingResponse )
        self.assertIsNotNone( N._lookup_ask_idempotency( "new-online" ) )   # recorded
        self.assertEqual( len( self.database.called( "log_prediction" ) ), 1 )

    async def test_offline_ask_records_the_key( self ):
        ws   = _ws_manager( is_connected=False, connection_count=0 )
        repo = Mock(); repo.create_notification.return_value = Mock( id=uuid.uuid4() )
        with patch( "cosa.rest.user_service.get_user_by_email", return_value={ "id": UID_STR } ), \
             patch.object( N, "get_db", _ctx_db( Mock() ) ), \
             patch.object( N, "NotificationRepository", return_value=repo ), \
             _patch_fastapi_main( Mock( app_debug=False, app_verbose=False ) ), patch( "builtins.print" ):
            out = await self._call_nu( Mock(), ws, idempotency_key="new-offline" )
        self.assertIsInstance( out, StreamingResponse )
        self.assertIsNotNone( N._lookup_ask_idempotency( "new-offline" ) )   # recorded


def isolated_unit_test():
    """
    Run the supplemental notifications-router coverage suite in isolation.

    Ensures:
        - All external collaborators mocked (zero DB/net/LLM/GPU)
        - Deterministic, fast execution

    Returns:
        Tuple[bool, float, str]: (success, duration, message)
    """
    import cosa.utils.util as du

    start_time = time.time()
    du.print_banner( "Notifications Router — Supplemental Coverage Tests", prepend_nl=True )

    loader = unittest.TestLoader()
    suite  = unittest.TestSuite()
    for cls in (
        TestVoicePersonaHelper, TestTimeDateDisplay, TestResolveSenderId,
        TestNotifyUser, TestSubmitResponse, TestSimpleEndpointErrors,
        TestSenderHistoryEndpoints, TestGenerateGist,
        TestAskIdempotencyHelpers, TestReadNotificationStateSync,
        TestAskReattachGenerator, TestResponseRequiredIdempotencyHoist,
    ):
        suite.addTests( loader.loadTestsFromTestCase( cls ) )

    runner = unittest.TextTestRunner( verbosity=2, stream=sys.stdout )
    result = runner.run( suite )
    duration = time.time() - start_time

    success = result.wasSuccessful()
    msg = ( f"All {result.testsRun} tests passed in {duration:.3f}s" if success
            else f"{len( result.failures )} failures, {len( result.errors )} errors of {result.testsRun}" )
    du.print_banner( ( "✅ " if success else "❌ " ) + msg, prepend_nl=True )
    return success, duration, msg


if __name__ == "__main__":
    ok, dur, message = isolated_unit_test()
    print( f"\n{'✅ PASS' if ok else '❌ FAIL'} notifications coverage suite in {dur:.3f}s: {message}" )
