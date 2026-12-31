"""
Notification management endpoints.

Provides REST API endpoints for managing user notifications including
sending notifications from Claude Code, retrieving user notifications,
and managing notification lifecycle (played/deleted status).
"""

from fastapi import APIRouter, Query, HTTPException, Depends, Body, Header
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional, Annotated, Literal
import zoneinfo
import asyncio
import json
import math
import uuid
import re
from types import SimpleNamespace

# Import dependencies and services
from cosa.config.app_timezone import get_app_timezone, get_app_zone, process_config_mgr
from cosa.config.switch_reader import read_switch
from cosa.utils.notification_utils import DISMISSED_SOURCE, is_dismissed, normalize_input_route, sender_session_suffix
from ..notification_fifo_queue import NotificationFifoQueue, NOTIFICATION_PRIORITIES
from ..websocket_manager import WebSocketManager
from ..middleware.api_key_auth import require_api_key, require_api_key_or_jwt, authenticated_account_email
from ..middleware.path_identity import require_path_identity_owner
from ..db.database import get_db
from ..db.repositories.notification_repository import NotificationRepository
from cosa.agents.prediction_engine.prediction_result import PredictionResult
from cosa.agents.prediction_engine.review_card import is_review_card

# Per-session voice persona lookup (see Phase 7 of voice persona R&D)
# Bridge file is canonical state; lookup is best-effort and fail-soft.
try:
    from lupin_cli.claude_code.hooks.lib.session_bridge import get_voice_persona as _bridge_get_voice_persona
except ImportError:
    _bridge_get_voice_persona = None

# One bridge scan per senders-visible request instead of 2-3 per sender (row 41da77bb).
try:
    from lupin_cli.claude_code.hooks.lib.session_bridge import (
        build_live_bridge_index as _build_live_bridge_index,
        find_in_bridge_index    as _find_in_bridge_index,
    )
except ImportError:
    _build_live_bridge_index = None
    _find_in_bridge_index    = None

try:
    from cosa.rest.voice_persona_helpers import display_name_for as _display_name_for
except ImportError:
    _display_name_for = None

# Manager-lineage badge (Rick 2026-06-08): resolve a worker's spawning-manager persona
# so the senders-visible hydration can stamp it (covers the cold-reload gap where an
# EXISTING worker's badge would otherwise wait for the next live voice_persona_assigned).
try:
    from cosa.rest.routers.voice_persona import _resolve_manager_persona, _manager_badge_for
except ImportError:
    _resolve_manager_persona = None
    _manager_badge_for       = None


def _voice_persona_for_sender_id( resolved_sender_id ):
    """
    Resolve a sender_id to a voice persona dict by reading the session bridge file.

    A sender_id looks like 'claude.code@lupin.deepily.ai#<8-hex>'. The function returns
    None on any failure. Failures are a sender_id with no #suffix, a missing bridge, no
    persona set, or a session_bridge module that cannot be imported.

    The 8-char prefix after '#' is matched against bridge files via find_session_path_by_id.
    That function already understands the prefix-or-full form. So the prefix goes straight
    to get_voice_persona.

    It defensively stamps `display_name` on the returned dict if the bridge file predates
    the lowercase-key rename. Legacy bridges have only `name`. Pool names are stored
    lowercase without punctuation, per the project key convention. `display_name` is the
    proper-noun form for UI rendering.

    """
    if _bridge_get_voice_persona is None or not resolved_sender_id or "#" not in resolved_sender_id:
        return None
    sid_suffix = resolved_sender_id.split( "#", 1 )[ 1 ].strip()
    if not sid_suffix:
        return None
    try:
        persona = _bridge_get_voice_persona( sid_suffix )
    except Exception:
        return None
    if persona and "display_name" not in persona and _display_name_for is not None:
        persona = { **persona, "display_name": _display_name_for( persona.get( "name", "" ) ) }
    return persona


def _manager_persona_for_sender_id( resolved_sender_id ):
    """
    Resolve a sender_id to its spawning manager's persona badge dict, or None.

    The badge dict is `{icon,color,name,initial}`. It feeds the focus-bar manager badge,
    so a force-refreshed page hydrates the badge for existing workers. Otherwise the page
    would wait for the next live voice_persona_assigned event, the cold-reload gap.
    It returns None for root sessions or any failure. It extracts the #-suffix
    (session prefix) the same way `_voice_persona_for_sender_id` does.

    """
    if _resolve_manager_persona is None or not resolved_sender_id or "#" not in resolved_sender_id:
        return None
    sid_suffix = resolved_sender_id.split( "#", 1 )[ 1 ].strip()
    if not sid_suffix:
        return None
    try:
        return _resolve_manager_persona( sid_suffix )
    except Exception:
        return None

router = APIRouter(prefix="/api", tags=["notifications"])

# Strong references to the running context-forecast tasks, so the loop cannot drop one mid-call.
_CONTEXT_FORECAST_TASKS = set()

# Global variables that will be injected via dependencies (temporary)
jobs_notification_queue = None
websocket_manager = None

# Global state for pending responses (Phase 2.1 SSE blocking flow)
# {notification_id: {"event": asyncio.Event(), "response_data": None, "answered_by": None, "dismissed": False}}
pending_responses = {}

# ── Idempotency cache: prevents duplicate notifications from retry loops ──
# Key: idempotency_key (UUID), Value: (response_dict, timestamp)
# TTL: 60s, max entries: 1000
import threading
import time as time_mod
from collections import OrderedDict

_idempotency_cache = OrderedDict()
_idempotency_lock  = threading.Lock()
_IDEMPOTENCY_TTL   = 60   # seconds
_IDEMPOTENCY_MAX   = 1000

# ── Ask-idempotency index (bug f433fbae D2) ──
# The fire-and-forget cache above stores a whole response dict, which works because
# that path returns a plain dict. The response-required (blocking) path returns a
# StreamingResponse, so it cannot cache-and-replay the same way — instead we remember
# which notification_id a given idempotency_key already minted, and a re-POST with
# that key RE-ATTACHES to the original ask instead of creating a second card. Same
# TTL / max-size policy and lock as the fire-and-forget cache.
# Key: idempotency_key (UUID) → Value: (notification_id, timestamp)
_ask_idempotency_index = OrderedDict()


def _record_ask_idempotency( idempotency_key, notification_id ):
    """
    Remember which notification_id a response-required ask minted for this key.

    Requires:
        - notification_id is the id of a freshly-created response-required notification

    Ensures:
        - a falsy idempotency_key is a no-op (nothing to de-dup on)
        - otherwise the key → notification_id mapping is stored, trimmed to
          _IDEMPOTENCY_MAX (oldest evicted first)
    """
    if not idempotency_key:
        return
    with _idempotency_lock:
        _ask_idempotency_index[ idempotency_key ] = ( notification_id, time_mod.time() )
        while len( _ask_idempotency_index ) > _IDEMPOTENCY_MAX:
            _ask_idempotency_index.popitem( last=False )


def _lookup_ask_idempotency( idempotency_key ):
    """
    Return the notification_id previously minted for this key, or None.

    Ensures:
        - a falsy key returns None
        - entries older than _IDEMPOTENCY_TTL are evicted before the lookup, so a
          stale key never re-attaches to a long-gone ask
        - returns the stored notification_id on a live hit, else None
    """
    if not idempotency_key:
        return None
    with _idempotency_lock:
        now = time_mod.time()
        while _ask_idempotency_index:
            oldest_key, ( _, ts ) = next( iter( _ask_idempotency_index.items() ) )
            if now - ts > _IDEMPOTENCY_TTL:
                _ask_idempotency_index.pop( oldest_key )
            else:
                break
        entry = _ask_idempotency_index.get( idempotency_key )
        return entry[ 0 ] if entry else None


def _read_notification_state_sync( notification_id ):
    """
    Read one notification's {state, response_value, responded_at} for the ask re-attach poll.

    It mirrors the fetch in get_notification_response.

    Ensures:
        - returns None when the row is gone
        - otherwise returns the three fields verbatim (responded_at as a datetime|None)

    """
    with get_db() as session:
        repo = NotificationRepository( session )
        n    = repo.get_by_id( uuid.UUID( str( notification_id ) ) )
        if n is None:
            return None
        return {
            "state"          : n.state,
            "response_value" : n.response_value,
            "responded_at"   : n.responded_at,
        }


# The key the server stamps WHO ANSWERED under (row e20e249a): on the stored answer, on the
# in-memory pending entry, and on the `responded` frame the waiting ask receives. One name,
# so the writer and every reader agree on it.
ANSWERED_BY_KEY = "answered_by"

# A job_id that names a listener rather than a job: a seat's 8-hex session hash, or an agy inbox tag.
LISTENER_ADDRESS_RE = re.compile( r"(?:[0-9a-f]{8}|agy-[0-9]{8})\Z" )


def _answered_by( authenticated_user_id, account_email, x_api_key ):
    """
    Say who posted an answer, as the server knows it and never as the caller claims it.

    Requires:
        - authenticated_user_id is what `require_api_key_or_jwt` returned, so the request
          is already authenticated
        - account_email is what `authenticated_account_email` returned — None when there
          is no valid Bearer token
        - x_api_key is the raw X-API-Key header, or None

    Ensures:
        - method is "api_key" when the request carried an X-API-Key header.
          `require_api_key_or_jwt` tries the key first and refuses a bad one, so on an
          authenticated request a present key is what let the caller in
        - otherwise method is "jwt"
        - account_email is kept only for "jwt": a request carrying both headers got in on
          its key, so the token's email is not credited to it
        - never raises

    The answer door takes credentials and stores who posted. Without that, a yes to a
    promotion ask could not be told from anybody else's yes.

    """
    method = "api_key" if x_api_key else "jwt"
    return {
        "user_id"       : authenticated_user_id,
        "account_email" : account_email if method == "jwt" else None,
        "method"        : method,
    }


def _is_addressee( caller_user_id, recipient_id ):
    """
    Say whether the authenticated caller is the user the notification was addressed to.

    Requires:
        - caller_user_id is what `require_api_key_or_jwt` returned (any value is tolerated)
        - recipient_id is the notification row's recipient (UUID or its string)

    Ensures:
        - True only when both parse as UUIDs and are equal
        - False for None, an empty value, or anything that is not a UUID
        - never raises

    """
    try:
        return uuid.UUID( str( caller_user_id ) ) == uuid.UUID( str( recipient_id ) )
    except ( ValueError, AttributeError, TypeError ):
        return False


def _stored_answered_by( stored_response_value ):
    """
    The server-stamped who-answered on a stored answer, or None.

    Requires:
        - stored_response_value is a notification row's response_value (dict, other, or None)

    Ensures:
        - returns the dict's "answered_by" entry when the stored value is a dict carrying one
        - returns None for a non-dict, and for a row stored before the door stamped it

    """
    if not isinstance( stored_response_value, dict ): return None
    return stored_response_value.get( ANSWERED_BY_KEY )


def _stored_response_dict( response_value, answered_by=None, input_route=None ):
    """
    Build what `/api/notify/response` stores as a request's response_value.

    Requires:
        - response_value is a non-empty str, a dict, or another JSON value
        - answered_by is the server's `_answered_by(...)` dict, or None
        - input_route is a checked route (`normalize_input_route`) or None

    Ensures:
        - with answered_by None: a str becomes { "value": response_value, "source": "ui" }
          and anything else is returned unchanged (the same object), with nothing stamped on it before storage
        - with answered_by given: the shapes below, and the caller's dict is never mutated
        - with input_route given: the stored dict also carries it under "input_route", beside "value";
          with None the stored dict is exactly what it was before this key existed

    Every reader takes the answer out with `.get( "value" )` (`_extract_response_value`,
    `notify_user_sync`), so a plain string answer is wrapped under "value". A dict is stored
    as sent. A dict with no "value" key reads back as no answer. The multiplexer once sent
    `{ "response": "yes" }` and hit exactly that.

    When the door passes `answered_by`, it lands in every shape an answer can take, so no
    reader has to know which shape it is holding:

        str   (yes_no, and multiple_choice / batch sent as a JSON string)
              -> { "value": <str>, "source": "ui", "answered_by": {...} }
        dict  -> a copy of the dict with "answered_by" set, replacing any value the caller
                 sent under that key
        other (a JSON number, list or bool)
              -> { "value": <as sent>, "source": "ui", "answered_by": {...} }

    """
    if isinstance( response_value, str ):
        stored = { "value": response_value, "source": "ui" }
    else:
        stored = response_value

    if input_route is not None:
        stored = { **stored, "input_route": input_route } if isinstance( stored, dict ) else { "value": stored, "source": "ui", "input_route": input_route }

    if answered_by is None: return stored

    # OVERWRITE, DON'T JUST APPROVE. A caller-sent "answered_by" inside a dict answer must
    # never reach the row, or the credential check that produced ours is one nothing reads.
    if isinstance( stored, dict ): return { **stored, ANSWERED_BY_KEY: answered_by }
    return { "value": stored, "source": "ui", ANSWERED_BY_KEY: answered_by }


def _extract_response_value( response_value ):
    """
    Pull the scalar answer out of a stored response_value as a string; None gives None.

    The stored value may be dict-wrapped (read from `value`) or bare. A non-string answer is `json.dumps`-ed.
    """
    if response_value is None or is_dismissed( response_value ):
        return None
    val = response_value.get( "value" ) if isinstance( response_value, dict ) else response_value
    return val if isinstance( val, str ) else json.dumps( val )


# What a waiting asker is told when its card is dismissed. It is an error frame because every asker,
# including one started before dismissals existed, applies no default on an error.
DISMISSED_FRAME = f"data: {json.dumps( { 'status': 'error', 'message': DISMISSED_SOURCE } )}\n\n"


async def _ask_reattach_generator( notification_id, timeout_seconds ):
    """
    Re-attach SSE for a duplicate idempotency_key, streaming the original ask's outcome.

    It polls the original ask's DB row, so a re-POST does not mint a second card. It is
    self-contained. It never touches the in-memory pending_responses event, so it is safe
    whether or not the original stream is alive.

    Ensures:
        - first frame is an ack carrying the original notification_id
        - a landed human answer (responded_at set) yields a `responded` frame
        - a manufactured default (response_value set, not responded) yields an
          `expired` frame with default_used=True
        - budget exhausted with neither yields an `expired` frame with no default

    """
    yield f"data: {json.dumps({'status': 'ack', 'notification_id': notification_id})}\n\n"
    deadline      = datetime.now( timezone.utc ) + timedelta( seconds=timeout_seconds )
    poll_interval = 2.0
    while True:
        row = await asyncio.to_thread( _read_notification_state_sync, notification_id )
        if row is not None:
            if is_dismissed( row[ "response_value" ] ):
                yield DISMISSED_FRAME
                return
            if row[ "responded_at" ] is not None:
                val         = _extract_response_value( row[ "response_value" ] )
                answered_by = _stored_answered_by( row[ "response_value" ] )
                yield f"data: {json.dumps({'status': 'responded', 'response': val, 'default_used': False, ANSWERED_BY_KEY: answered_by})}\n\n"
                return
            if row[ "response_value" ] is not None:
                val = _extract_response_value( row[ "response_value" ] )
                yield f"data: {json.dumps({'status': 'expired', 'response': val, 'default_used': True, 'timeout': True})}\n\n"
                return
        if datetime.now( timezone.utc ) >= deadline:
            yield f"data: {json.dumps({'status': 'expired', 'response': None, 'default_used': False, 'timeout': True})}\n\n"
            return
        await asyncio.sleep( min( poll_interval, max( 0.0, ( deadline - datetime.now( timezone.utc ) ).total_seconds() ) ) )


def _sse_headers():
    """Standard text/event-stream headers shared by every SSE StreamingResponse here."""
    return {
        "Cache-Control"               : "no-cache",
        "X-Accel-Buffering"           : "no",
        "Connection"                  : "keep-alive",
        "Content-Type"                : "text/event-stream",
        "Access-Control-Allow-Origin" : "*",
    }


def get_notification_queue():
    """
    Dependency to get notification queue from main module.
    
    Requires:
        - lupin_app.main module is available
        - main_module has jobs_notification_queue attribute
        
    Ensures:
        - Returns the notification queue instance
        - Provides access to notification management
        
    Raises:
        - ImportError if main module not available
        - AttributeError if notification queue not found
    """
    # This will be properly injected later
    import lupin_app.main as main_module
    return main_module.jobs_notification_queue

def get_websocket_manager():
    """
    Dependency to get websocket manager from main module.

    Requires:
        - lupin_app.main module is available
        - main_module has websocket_manager attribute

    Ensures:
        - Returns the websocket manager instance
        - Provides access to WebSocket communication

    Raises:
        - ImportError if main module not available
        - AttributeError if websocket manager not found
    """
    import lupin_app.main as main_module
    return main_module.websocket_manager

def get_local_timestamp():
    """
    Get timezone-aware timestamp using the configured timezone from ConfigurationManager.

    Requires:
        - lupin_app.main module is available
        - config_mgr and app_debug are accessible

    Ensures:
        - Returns ISO format timestamp with timezone information in the configured zone
        - Provides debug output if app_debug is enabled

    Raises:
        - MissingConfigKeyError if `app timezone` is absent or blank
        - InvalidAppTimezoneError if `app timezone` is not an IANA zone name
    """
    import lupin_app.main as main_module
    timezone_name = get_app_timezone( process_config_mgr( main_module.config_mgr ) )

    if main_module.app_debug: print( f"[TIMEZONE] Using configured timezone '{timezone_name}'" )

    return datetime.now( zoneinfo.ZoneInfo( timezone_name ) ).isoformat()


def _local_now_text( fmt ):
    """
    Format the current time in the app timezone.

    Requires:
        - lupin_app.main module is available
        - config_mgr is accessible
        - fmt is a strftime format

    Ensures:
        - Returns datetime.now( configured zone ) formatted with fmt

    Raises:
        - MissingConfigKeyError if `app timezone` is absent or blank
        - InvalidAppTimezoneError if `app timezone` is not an IANA zone name
    """
    import lupin_app.main as main_module

    return datetime.now( zoneinfo.ZoneInfo( get_app_timezone( process_config_mgr( main_module.config_mgr ) ) ) ).strftime( fmt )


def get_formatted_time_display():
    """
    Get a "HH:MM TZ" time string with the timezone abbreviation, e.g. "17:45 EST".

    Requires:
        - lupin_app.main module is available
        - config_mgr is accessible
        - zoneinfo module is available

    Ensures:
        - Returns formatted time string like "17:45 EST"
        - Uses the configured timezone; a missing or invalid zone raises

    """
    return _local_now_text( '%H:%M %Z' )


def get_formatted_date_display():
    """
    Get an ISO date string (YYYY-MM-DD) in the configured timezone.

    The configured timezone keeps the date correct near midnight.

    Requires:
        - lupin_app.main module is available
        - config_mgr is accessible
        - zoneinfo module is available

    Ensures:
        - Returns formatted date string like "2026-01-08"
        - Uses the configured timezone; a missing or invalid zone raises

    """
    return _local_now_text( '%Y-%m-%d' )


def resolve_sender_id( explicit_sender_id: Optional[str], message: str ) -> str:
    """
    Resolve the sender ID by precedence: explicit, then message `[PREFIX]`, then default.

    Requires:
        - explicit_sender_id is None or a valid sender ID string
        - message is a string

    Ensures:
        - Returns explicit_sender_id if provided
        - Otherwise extracts from `[PREFIX]` in message (e.g., `[LUPIN]` -> claude.code@lupin.deepily.ai)
        - Falls back to claude.code@unknown.deepily.ai if no sender can be determined

    Args:
        explicit_sender_id: Explicitly provided sender ID (from --sender-id CLI arg)
        message: Notification message text

    Returns:
        str: Resolved sender ID in claude.code@{project}.deepily.ai format

    """
    # Priority 1: Explicit sender_id
    if explicit_sender_id:
        return explicit_sender_id

    # Priority 2: Extract from [PREFIX] in message
    match = re.match( r'^\[([A-Z]+)\]', message )
    if match:
        project = match.group( 1 ).lower()
        return f"claude.code@{project}.deepily.ai"

    # Priority 3: Default fallback
    return "claude.code@unknown.deepily.ai"


# NOTE: API parameter is 'target_user' for backward compatibility and simplicity.
# Internally, the config system uses 'global_notification_recipient' to support
# future multi-recipient routing. This naming mismatch is intentional.
# API stability takes precedence over naming consistency.
def _session_account_id( card_sender_id ):
    """
    Look up the account a sender card's session receives messages on.

    Requires:
        - card_sender_id is a sender identifier

    Ensures:
        - returns the UUID of the account named before the "#" of an "email#suffix" id
        - returns None when there is no suffix or no such account
    """
    from cosa.rest.user_service import get_user_by_email

    email, hash_mark, _ = card_sender_id.partition( "#" )
    if not hash_mark:
        return None
    user_data = get_user_by_email( email )
    return uuid.UUID( str( user_data[ "id" ] ) ) if user_data else None


def _why_not_received( sender_id, job_id, type, title, listener_connected ):
    """
    Say why the seat or inbox a notification is addressed to will not receive it.

    An open browser makes the target user "connected", so that check alone says nothing about the seat.

    Requires:
        - sender_id is the resolved sender of the notification
        - job_id, type and title are the notification's own values; job_id may be None, title may be ""
        - listener_connected says whether the listener of job_id is connected under its own account

    Ensures:
        - returns None when job_id is not a seat hash or an agy inbox tag, or when the listener will act on it
        - returns None when the text after "#" in sender_id is job_id, matched exactly: the sender named its
          own card, so nothing is addressed to a seat. A sender_id with no "#", or whose suffix differs
          even in case, does not count
        - otherwise returns { status, message, delivered, delivery_path } to lay over the reply, with status
          "no_listener", or "ignored_by_seat" for a type that cc_notification_listener skips
    """
    if not job_id or not LISTENER_ADDRESS_RE.match( job_id ): return None
    if sender_id.endswith( f"#{job_id}" ): return None
    if not listener_connected:
        status, why = "no_listener", f"No listener is connected for {job_id}, so it did not receive this. Send it again later."
    elif job_id.startswith( "agy-" ) or type == "user_initiated_message" or title.startswith( "action:" ):
        return None
    else:
        status, why = "ignored_by_seat", f"Seat {job_id} ignores type '{type}'. Use type user_initiated_message, with direction ai_to_ai for a peer message."
    return { "status": status, "message": why, "delivered": False, "delivery_path": None }


def _persist_notification_sync(
    resolved_sender_id, target_system_id, message, type, priority, title,
    abstract, parsed_response_options, job_id, progress_group_id, is_connected,
    direction="ai_to_human", sender_persona=None, sender_icon=None,
    reply_to=None, thread_id=None
):
    """
    Persist a notify_user notification synchronously, off the event loop.

    It runs through asyncio.to_thread. The blocking DB I/O would otherwise stall every other
    request on the single async event loop under fleet load.

    Ensures:
        - creates the Notification row; marks it 'delivered' when is_connected
        - returns the new notification id (str)

    Raises:
        - propagates DB errors to the caller (handled there as non-fatal)

    """
    with get_db() as session:
        repo = NotificationRepository( session )
        db_notification = repo.create_notification(
            sender_id          = resolved_sender_id,
            recipient_id       = uuid.UUID( target_system_id ),
            message            = message.strip(),
            type               = type,
            priority           = priority,
            title              = title,
            abstract           = abstract,
            response_options   = parsed_response_options,
            job_id             = job_id,
            progress_group_id  = progress_group_id,
            direction          = direction,
            sender_persona     = sender_persona,
            sender_icon        = sender_icon,
            reply_to           = reply_to,
            thread_id          = thread_id
        )
        nid = str( db_notification.id )
        if is_connected:
            repo.update_state( db_notification.id, "delivered" )
        return nid


def _update_notification_state_sync( notification_id, state ):
    """
    Set a notification's state synchronously, off the event loop via asyncio.to_thread.

    Requires:
        - notification_id is a UUID string
        - state is a valid notification state (e.g. 'delivered')

    Ensures:
        - updates the Notification row's state

    Raises:
        - propagates DB errors to the caller (handled there as non-fatal)

    """
    with get_db() as session:
        repo = NotificationRepository( session )
        repo.update_state( uuid.UUID( notification_id ), state )


_shadow_tasks = set()   # holds each running three-way shadow task, so the loop does not drop it


def _capture_fields_enabled() -> bool:
    """
    Say whether an answer's input route is stored beside its value.

    Requires:
        - nothing; an unreadable setting reads as off

    Ensures:
        - returns True only when "notification capture fields enabled" is true in the INI file
        - never raises, so a settings failure cannot stop an answer being stored
    """
    try:
        import lupin_app.main as main_module
        return main_module.config_mgr.get( "notification capture fields enabled", default=False, return_type="boolean" )
    except Exception as config_error:
        print( f"[NOTIFY] ⚠️ Capture fields switch unreadable, treated as off: {config_error}" )
        return False


def _arm_forecast_ledger_enabled() -> bool:
    """
    Say whether the displayed arm's sibling row is written with each ask-time forecast row.

    Requires:
        - nothing; an unreadable setting reads as off

    Ensures:
        - returns True only when "prediction learner arm forecast ledger enabled" is true in the INI file
        - never raises, so a settings failure cannot stop the forecast row being written
    """
    def process_manager( env_var_name ):
        import lupin_app.main as main_module
        return main_module.config_mgr
    return read_switch( process_manager, "prediction learner arm forecast ledger enabled", False,
                        lambda config_error: f"[PREDICTION] ⚠️ Arm forecast ledger switch unreadable, treated as off: {config_error}" )


def _persist_response_required_sync(
    resolved_sender_id, target_system_id, message, type, priority, title,
    abstract, response_type, response_default, parsed_response_options,
    timeout_seconds, job_id, progress_group_id, state,
    sender_persona=None, sender_icon=None
):
    """
    Persist a response-required notification synchronously, off the event loop.

    Requires:
        - target_system_id is a UUID string
        - timeout_seconds is a positive int
        - state is 'delivered' (user online) or 'expired' (offline default)

    Ensures:
        - creates the response-required Notification row with expiration
        - sets the row state to `state`
        - an 'expired' row also stores its default as a "timeout_default" response_value
        - returns the new notification id (str)

    Raises:
        - propagates DB errors to the caller

    This is the blocking-ask hot path. Every ask_yes_no, ask_multiple_choice and converse
    call from every fleet session lands here. An inline `with get_db()` would block the shared
    event loop on session checkout and two round-trips per ask. It runs via asyncio.to_thread.

    """
    with get_db() as session:
        repo = NotificationRepository( session )
        # Calculate expiration time.
        # AWARE — this value goes straight into create_notification and lands in
        # the TIMESTAMPTZ expires_at column (Notification.expires_at in postgres_models.py). Naive here
        # and naive in the sweep used to cancel when both ran under the same
        # session; across sessions an expired row was never swept at all. Fixed
        # together with notification_repository.get_expired_notifications
        # (row 3b4002fe).
        expires_at = datetime.now( timezone.utc ) + timedelta( seconds=timeout_seconds )
        db_notification = repo.create_notification(
            sender_id          = resolved_sender_id,
            recipient_id       = uuid.UUID( target_system_id ),
            title              = title or message.strip()[:50],
            message            = message.strip(),
            type               = type,
            priority           = priority,
            abstract           = abstract,
            response_requested = True,
            response_type      = response_type,
            response_default   = response_default,
            response_options   = parsed_response_options,
            timeout_seconds    = timeout_seconds,
            expires_at         = expires_at,
            job_id             = job_id,
            progress_group_id  = progress_group_id,
            sender_persona     = sender_persona,
            sender_icon        = sender_icon
        )
        # An offline ask is answered by its default at once, so the row records that default.
        # Without it a reload cannot tell this from an ask that expired with no default.
        if state == "expired":
            repo.mark_expired( db_notification.id )
        else:
            repo.update_state( db_notification.id, state )
        return str( db_notification.id )


def _mark_notification_expired_sync( notification_id ):
    """
    Mark a timed-out response-required notification expired, off the event loop.

    Requires:
        - notification_id is a UUID string

    Ensures:
        - marks the Notification row expired
        - returns True when the card had been dismissed meanwhile, so the waiter is given no default; otherwise False

    Raises:
        - propagates DB errors to the caller

    It fires inside the SSE event_generator on ask timeout, through asyncio.to_thread.
    An inline version would block the event loop for a DB write just when a fleet of asks
    expires together.

    """
    with get_db() as session:
        repo = NotificationRepository( session )
        # expected_state is EXPLICIT here, not defaulted (row bf4f65c3, Mr.
        # Radio's ruling): a none-means-any default would leave this live path
        # writing unconditionally while the sweeper alone was guarded.
        #
        # "delivered" is the right value BY CONSTRUCTION as of a88a723e,
        # 2026-09-06 — a CENSUS taken at that sha, not a property of all
        # future code. Two creation paths exist and only one can reach here:
        # the OFFLINE path persists "expired" and returns a StreamingResponse
        # before any pending_responses entry exists, so no waiter and no
        # timeout; the ONLINE path persists "delivered" and is the only path
        # that creates the event this generator can time out on.
        # test_the_timeout_guard_value_matches_every_creation_path.py holds
        # that census, so a third path reddens a named test instead of
        # silently making this comment false.
        if repo.mark_expired( uuid.UUID( notification_id ), expected_state="delivered" ) is not None:
            return False
        # Something else settled the card first. A dismissal is the one case the waiter must hear about.
        row = repo.get_by_id( uuid.UUID( notification_id ) )
        return row is not None and is_dismissed( row.response_value )


def _record_review_ruling_sync( notification_id ):
    """
    Turn the answer to a review card into ruling rows, off the event loop.

    Requires:
        - notification_id is the UUID string of a review card that has just been answered

    Ensures:
        - writes and commits one ruling row per answered principle, through record_card_answer
        - returns that function's report

    Raises:
        - whatever the database raises; the caller treats it as non-fatal, so the answer itself is never lost
    """
    from cosa.agents.principle_learner.review_cards import record_card_answer
    from cosa.rest.db.database import get_db
    from cosa.utils.iso_timestamp import aware_moment
    import cosa.utils.util as cu
    with get_db() as session:
        return record_card_answer( session, notification_id, aware_moment( cu.get_current_datetime_iso() ) )


def _enqueue_extractor_sync( notification_id, submit_result ):
    """
    Queue the silent principle extractor, and the sweep behind it, for one answered ask.

    Requires:
        - submit_result is the dict _submit_response_sync returned, with recipient_id and response_options
        - the lupin_app main module holds the todo queue

    Ensures:
        - returns enqueue_after_answer's report, or reason disabled with nothing touched when the enable key is false
        - the owner's email is read from the user row of the recipient

    Raises:
        - LookupError if the recipient has no user row
        - whatever the queue or the database raises; the caller treats it as non-fatal
    """
    from cosa.agents.principle_learner.enqueue_after_answer import enqueue_after_answer, is_enabled
    if not is_enabled(): return { "queued": False, "reason": "disabled", "job_id": None }
    from cosa.rest.postgres_models import User
    import lupin_app.main as main_module
    recipient = uuid.UUID( str( submit_result[ "recipient_id" ] ) )
    with get_db() as session:
        owner = session.get( User, recipient )
        if owner is None:
            raise LookupError( f"recipient {recipient} has no user row" )
        email = owner.email
    return enqueue_after_answer( main_module.jobs_todo_queue, notification_id, str( recipient ), email, submit_result[ "response_options" ] )


def _submit_response_sync( notification_id, response_value, answered_by=None, input_route=None, dismissed=False, reread=True ):
    """
    Read, validate and update a notification response synchronously, off the event loop.

    Requires:
        - notification_id is a UUID string
        - response_value is a non-empty str or dict
        - answered_by is the server-built dict from `_answered_by`, or None. Its
          "user_id" is the authenticated caller: the login's user, or the user that owns
          the API key. None is treated as "no caller" and refused with 403
        - input_route is a checked route (`normalize_input_route`) or None
        - reread is True for a caller; the worker passes False to its own second pass

    Ensures:
        - validates notification exists, is unanswered, and is within the grace
          period when expired
        - stores nothing and refuses an answer to a job's card (it has a job_id) past expiry with no stream waiting
        - persists the response (wrapping plain strings as {value, source}), with the
          server's `answered_by` stamped into it when one is passed
        - with dismissed True, response_value is ignored: the card is expired with no default, its response_value is
          { source: "dismissed" } plus any answered_by, and responded_at stays empty
        - a card already dismissed takes no later answer, and an expired card takes no dismissal
        - an answer is written only onto the state it read. A card that moved is read once more, so an answered or
          dismissed card refuses it and a timed-out card takes it as a late answer
        - returns a dict with recipient_id, job_id, sender_id, sender_persona, the stored
          response_options (the card's schema, or None) and card_kind (the payload's "kind", or None),
          for the broadcast and the post-answer hooks

    Raises:
        - HTTPException 403 api_key_yes_refused for an API-key yes on an approved_job card; nothing is stored
        - HTTPException 422 if notification_id is not a well-formed UUID, parsed before the DB is opened
        - HTTPException 404 if the notification does not exist
        - HTTPException 403 if the caller is not the notification's addressee
          (`recipient_id`); nothing is written. This runs after the 404 and before the
          state checks, so a stranger learns nothing about the card's state
        - HTTPException 400 if already responded / grace exceeded / a job's card decided by default / the card kept moving
        - HTTPException 500 if the response update fails. A genuine server failure
          must keep saying so, or "stop returning 500" is satisfied by never returning 500.

    It runs through asyncio.to_thread and fires once per ask answer.

    """
    # 🔴 PARSE BEFORE THE DB, AND SAY WHO BROKE. A malformed id used to raise
    # ValueError from `uuid.UUID()` INSIDE the handler body; it crossed
    # asyncio.to_thread into submit_notification_response's blanket
    # `except Exception` and came back as **500 — "Response submission failed:
    # badly formed hexadecimal UUID string"**. 500 tells the caller THE SERVER
    # BROKE. It did not: the client sent a bad id, and a client retrying on 5xx
    # retries a request that can never succeed.
    #
    # ⚠️ 422 IS NOT A NEW CONTRACT — IT IS THIS ENDPOINT'S OWN PRECEDENT. The
    # caller already answers 422 for a MISSING notification_id, and the two
    # neighbouring cases were always correct (well-formed-but-absent -> 404,
    # missing -> 422). Only the malformed one fell through. Measured on live
    # :7999, 2026-09-06 (row 96cf5cec amendment [9]).
    #
    # ⚠️ AND THE OTHER ARM IS THE POINT: this catches ValueError from the PARSE
    # ONLY. Everything downstream — the DB read, the update, the commit — still
    # reaches the blanket handler and still returns 500, because a genuine
    # server failure must still say so. Widening this to wrap the whole block
    # would satisfy "stop returning 500" by never returning 500, which is
    # strictly worse than the defect (María's DONE MEANS #5 on that row).
    try:
        parsed_id = uuid.UUID( notification_id )
    except ( ValueError, AttributeError, TypeError ):
        raise HTTPException(
            status_code = 422,
            detail      = f"notification_id is not a valid UUID: {notification_id!r}"
        )

    with get_db() as session:
        repo = NotificationRepository( session )
        notification = repo.get_by_id( parsed_id )

        if not notification:
            raise HTTPException(
                status_code = 404,
                detail      = f"Notification {notification_id} not found"
            )

        # ADDRESSEE ONLY (row 5a1e018c, Rick's ruling 2026-10-09: "Fix: addressee only").
        # The door used to ask for a credential and record who answered, but let ANY valid
        # login answer ANY card, so a Yes landed on Rick's card from another signed-in
        # login. The caller's user id must be the card's `recipient_id`. The compare is on
        # parsed UUIDs, so case and hyphen spelling cannot split one user into two; a
        # caller id that is not a UUID is not the addressee.
        if not _is_addressee( answered_by[ "user_id" ] if answered_by else None, notification.recipient_id ):
            raise HTTPException(
                status_code = 403,
                detail      = "Only the addressee of a notification may answer it"
            )

        # Check state - must be 'delivered' or within grace period
        if notification.state == "responded":
            raise HTTPException(
                status_code = 400,
                detail      = "Notification already responded to"
            )

        if is_dismissed( notification.response_value ):
            raise HTTPException(
                status_code = 400,
                detail      = "Notification already dismissed"
            )

        if dismissed and notification.state == "expired":
            raise HTTPException(
                status_code = 400,
                detail      = "Notification already expired, so there is nothing to dismiss"
            )

        # Grace period check - read from config (supports pause button feature)
        import lupin_app.main as main_module
        config_mgr = main_module.config_mgr
        grace_period_seconds = config_mgr.get( "notification grace period seconds", default=300, return_type="int" )

        if notification.state == "expired":
            # Check if within grace period
            expires_at = notification.expires_at
            now        = datetime.now( timezone.utc )

            if expires_at and (now - expires_at).total_seconds() > grace_period_seconds:
                raise HTTPException(
                    status_code = 400,
                    detail      = f"Notification expired more than {grace_period_seconds}s ago (grace period exceeded)"
                )

        # A job's ask took its default at the timeout and moved on, and nothing hands it a later answer: the handback
        # is for seats, whose cards carry no job_id. So once no stream waits, accepting one would tell the human it counted.
        if (
            not dismissed
            and notification.job_id is not None
            and notification_id not in pending_responses
            and ( notification.state == "expired" or ( notification.expires_at is not None and notification.expires_at <= datetime.now( timezone.utc ) ) )
        ):
            raise HTTPException(
                status_code = 400,
                detail      = f"Notification expired and was already decided by its default ({notification.response_default or 'no default'}); nothing is waiting for a late answer"
            )

        if notification.state == "expired":
            print(f"[NOTIFY] Accepting late response within grace period ({grace_period_seconds}s)")

        # Capture recipient_id and job_id before session closes (for WebSocket broadcast).
        # job_id is needed for the cross-user CC-listener fallback in the
        # notification_responded broadcast below (Phase C migration 2026-04-27).
        # sender_id + sender_persona are captured for the late-answer handback
        # (§4.3): the asking session's #hash8 is the durable/listener routing key,
        # and sender_persona keys the catch-up pull.
        recipient_id        = str( notification.recipient_id )
        notification_job_id = notification.job_id
        sender_id           = notification.sender_id
        sender_persona      = notification.sender_persona
        question            = notification.message
        response_options    = notification.response_options
        card_kind           = notification.payload.get( "kind" ) if isinstance( notification.payload, dict ) else None

        if not dismissed:
            from cosa.rest.approved_jobs import answer_door_refusal
            refusal = answer_door_refusal( card_kind, response_value, answered_by )
            if refusal is not None:
                raise HTTPException( status_code=403, detail=refusal )

        if dismissed:
            # Settled here, not by the client staying silent: a pending card would time out and take its default.
            # Guarded on the state read above: an answer committed since then keeps the card.
            updated = repo.mark_expired( parsed_id, apply_default=False, expected_state=notification.state )
            if not updated:
                raise HTTPException(
                    status_code = 400,
                    detail      = "Notification is no longer pending, so there is nothing to dismiss"
                )
            updated.response_value = { "source": DISMISSED_SOURCE, ANSWERED_BY_KEY: answered_by }
        else:
            # The dict goes to the database as it is; a plain string is wrapped under "value"
            response_dict = _stored_response_dict( response_value, answered_by, input_route )
            seen_state = notification.state
            updated    = repo.update_response( parsed_id, response_dict, expected_state=seen_state )

        if updated:
            # A dict, not the old 2-tuple (§4.3 step 1) — carries the asking session's
            # sender_id + sender_persona for the handback routing/catch-up keys.
            return {
                "recipient_id"     : recipient_id,
                "job_id"           : notification_job_id,
                "sender_id"        : sender_id,
                "sender_persona"   : sender_persona,
                "response_options" : response_options,
                "card_kind"        : card_kind,
                "question"         : question,
            }

        # The held object is stale; only a refresh shows whether another writer moved the card.
        if not dismissed: session.refresh( notification )
        if dismissed or notification.state == seen_state:
            raise HTTPException(
                status_code = 500,
                detail      = "Failed to update notification response in database"
            )
        if not reread:
            raise HTTPException(
                status_code = 400,
                detail      = "Notification changed while it was being answered"
            )

    return _submit_response_sync( notification_id, response_value, answered_by, input_route, reread=False )


def _mark_answer_delivered_sync( notification_id ):
    """
    Stamp answer_delivered_at on a notification, off the event loop via asyncio.to_thread.

    This is the router's arm of the three receipt-gated setters. Setter (a) calls it when the
    live SSE waiter is woken, because the asking coroutine consumed the value. Setters (b)
    and (c) share the same repo write through the answers-owed ack endpoint.

    Requires:
        - notification_id is a UUID string

    Ensures:
        - answer_delivered_at is set (idempotent); the row is never deleted

    Raises:
        - propagates DB errors to the caller (handled there as non-fatal)

    """
    with get_db() as session:
        repo = NotificationRepository( session )
        repo.mark_answer_delivered( uuid.UUID( notification_id ) )


@router.post(
    "/notify",
    summary     = "Send notification",
    description = "Dispatch notification to a user via WebSocket. Supports fire-and-forget or SSE blocking mode for response-required notifications."
)
async def notify_user(
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)],
    message: str = Query(..., description="Notification message text"),
    type: str = Query("custom", description="Notification type (task, progress, alert, custom, info)"),
    direction: str = Query("ai_to_human", description="Communication direction (provenance axis, orthogonal to type): human_to_ai | ai_to_ai | ai_to_human. Defaults to ai_to_human (AI speaking to the user)."),
    priority: str = Query("medium", description="Priority level (low, medium, high, urgent)"),
    target_user: str = Query(..., description="Target user email address (required - configure in CLI config or pass explicitly)"),
    response_requested: bool = Query(False, description="Whether notification requires user response (Phase 2.1)"),
    response_type: Optional[str] = Query(None, description="Response type: yes_no or open_ended (Phase 2.1)"),
    timeout_seconds: int = Query(120, description="Timeout in seconds for response-required notifications"),
    response_default: Optional[str] = Query(None, description="Default response value for timeout/offline (Phase 2.1)"),
    human_only: bool = Query(False, description="Reserve this ask for a HUMAN (or its offline default) only — the auto-answer proxy must NOT answer it. Rides the WS event so the NotificationProxy Responder skips it (row 804afce6)."),
    title: Optional[str] = Query(None, description="Terse technical title for voice-first UX (Phase 2.1)"),
    sender_id: Optional[str] = Query(None, description="Sender ID (e.g., claude.code@lupin.deepily.ai). Auto-extracted from [PREFIX] in message if not provided."),
    response_options: Optional[str] = Query(None, description="JSON string of options for multiple_choice type. Structure: {questions: [{question, header, multi_select, options: [{label, description}]}]}"),
    abstract: Optional[str] = Query(None, description="Supplementary context for the notification (plan details, URLs, markdown). Displayed alongside message in action-required cards."),
    job_id: Optional[str] = Query(None, description="Agentic job ID for routing to job cards (e.g., dr-a1b2c3d4, mock-12345678)"),
    queue_name: Optional[str] = Query(None, description="Queue where job is running (run/todo/done). Used for provisional job card registration when notifications arrive before job is fetched."),
    suppress_ding: bool = Query(False, description="Suppress notification sound (ding) while still speaking message via TTS. Used for conversational TTS from queue operations."),
    progress_group_id: Optional[str] = Query(None, description="Progress group ID for in-place DOM updates. Notifications sharing this ID update a single element instead of appending new ones."),
    prediction_hint_override: Optional[str] = Query(None, description="JSON override for prediction_hint (testing/debug). Bypasses PredictionEngine."),
    display_qualifier_widget: bool = Query(False, description="Render yes/no qualifier comment widget expanded by default with softer instructional text."),
    session_name: Optional[str] = Query(None, description="Human-readable session name for UI header display. Updates sender-session-name span in notification history card."),
    idempotency_key: Optional[str] = Query(None, description="UUID idempotency key to prevent duplicate notifications on retry. Same key = same notification, skip push/persist."),
    persist: bool = Query(True, description="Whether to persist a forensic DB row (default True — byte-identical prior behavior). Set False for delivery-only re-attempts (e.g. arbiter re-announce-on-return) so repeated retries of an already-persisted advisory never mint duplicate rows (bug e1bbe011). Live WebSocket delivery + the offline/online outcome are unaffected; only the DB insert is skipped."),
    notification_queue: NotificationFifoQueue = Depends(get_notification_queue),
    ws_manager: WebSocketManager = Depends(get_websocket_manager)
):
    """
    Claude Code notification endpoint for user communication.

    Supports both fire-and-forget notifications and response-required
    notifications with SSE blocking.

    Requires:
        - Valid API key (X-API-Key) or Bearer JWT (validated by require_api_key_or_jwt)
        - message is non-empty after stripping whitespace
        - type is one of: task, progress, alert, custom, info
        - priority is one of: low, medium, high, urgent
        - target_user is a valid email address
        - If response_requested=True: response_type must be "yes_no" or "open_ended"

    Ensures:
        - Validates all input parameters against allowed values
        - Converts target email to system ID for routing
        - Fire-and-forget: Queues notification and returns immediately
        - Response-required: Creates database record with expiration, pushes to WebSocket
          for UI rendering, returns SSE stream that blocks until response or timeout
        - Offline detection: Returns default immediately if user not connected
        - Logs all notification attempts and results

    Raises:
        - HTTPException with 401 for invalid/missing API key (via middleware)
        - HTTPException with 400 for invalid parameters
        - HTTPException with 503 for offline user without default
        - HTTPException with 500 for delivery failures

    Args:
        authenticated_user_id: Service account user ID (from API key validation)
        message, type, priority, target_user: The notification text, type, priority and target email
        response_requested: Whether the notification requires a response
        response_type, timeout_seconds, response_default: Response type, timeout, and the
            default used on timeout or when the user is offline
        title: Terse technical title for voice-first UX

    Returns:
        dict (fire-and-forget, response_requested=False) or StreamingResponse (SSE, response-required)

    """
    # Auth validation handled by require_api_key_or_jwt middleware (API key or Bearer JWT)
    # authenticated_user_id contains the validated user ID

    # Validate notification type
    # Custom state-update types ("voice_persona_assigned", "voice_persona_released",
    # "speakerphone_changed") are server-internal events routed through this
    # subsystem rather than as ad-hoc top-level WS events. See:
    # src/rnd/v0.1.7/2026.04.29-ws-event-cleanup-to-custom-notification-types/01-design.md
    valid_types = [
        "task", "progress", "alert", "custom", "info", "user_initiated_message", "session_topic",
        "voice_persona_assigned", "voice_persona_released", "speakerphone_changed",
        "commons_broadcast_ack", "commons_answer_received", "commons_activity",
        "commons_question_received",
        # Worker-reap state-update (2026-06-05): emitted by session_spawner.dismiss_sessions
        # on harvest. envelope sender_id = the reaped worker's sender_id → SenderStore drops
        # its badge + the broadcast card refreshes. Consumer wiring owned by Sam.
        "session_reaped"
    ]
    if type not in valid_types:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid notification type: {type}. Valid types: {', '.join(valid_types)}"
        )

    # Validate priority
    valid_priorities = ["low", "medium", "high", "urgent"]
    if priority not in valid_priorities:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid priority: {priority}. Valid priorities: {', '.join(valid_priorities)}"
        )

    # Validate direction (provenance axis, orthogonal to type)
    valid_directions = ["human_to_ai", "ai_to_ai", "ai_to_human"]
    if direction not in valid_directions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid direction: {direction}. Valid directions: {', '.join(valid_directions)}"
        )

    # Validate message
    if not message or not message.strip():
        raise HTTPException(status_code=400, detail="Please provide a message to send")

    # Phase 2.1: Validate response-required parameters
    if response_requested:
        if not response_type:
            raise HTTPException(
                status_code=400,
                detail="response_type is required when response_requested=True (yes_no or open_ended)"
            )

        valid_response_types = ["yes_no", "open_ended", "multiple_choice", "open_ended_batch"]
        if response_type not in valid_response_types:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid response_type: {response_type}. Valid types: {', '.join(valid_response_types)}"
            )

        # Validate multiple_choice requires response_options
        if response_type == "multiple_choice" and not response_options:
            raise HTTPException(
                status_code=400,
                detail="response_options is required when response_type=multiple_choice"
            )

        if timeout_seconds <= 0:
            raise HTTPException(
                status_code=400,
                detail="timeout_seconds must be positive"
            )

    # Parse response_options JSON string if provided
    parsed_response_options = None
    if response_options:
        try:
            parsed_response_options = json.loads( response_options )
        except json.JSONDecodeError as e:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid JSON in response_options: {str(e)}"
            )

    # Parse prediction_hint_override JSON string if provided (testing/debug bypass)
    parsed_prediction_hint_override = None
    if prediction_hint_override:
        try:
            parsed_prediction_hint_override = json.loads( prediction_hint_override )
        except json.JSONDecodeError as e:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid JSON in prediction_hint_override: {str( e )}"
            )

    # Normalize Optional[str] → str at the API boundary (FastAPI delivers None for absent query params)
    title    = title or ""
    abstract = abstract or ""

    # Resolve sender_id using precedence: explicit > extracted from [PREFIX] > default
    resolved_sender_id = resolve_sender_id( sender_id, message )

    # Lever E (messaging plane): per-session backpressure. Over the cap → 429 +
    # Retry-After; the caller's durable outbox honors it (queue + retry, never lost),
    # so a throttled runaway worker is slowed without dropping the message.
    from cosa.rest.notify_rate_limiter import check_notify_allowed
    _bp_allowed, _bp_retry = check_notify_allowed( resolved_sender_id )
    if not _bp_allowed:
        raise HTTPException(
            status_code = 429,
            detail      = "notify rate limit exceeded",
            headers     = { "Retry-After": str( int( _bp_retry ) + 1 ) },
        )

    # Log notification (existing logging system)
    mode = "response-required" if response_requested else "fire-and-forget"
    print(f"[NOTIFY] Claude Code notification ({mode}): {type}/{priority} - {message}")
    print(f"[NOTIFY] Sender ID resolved: {resolved_sender_id}")

    try:
        # Look up user in JWT auth database to get their UUID user_id.
        # Lever B (surgical pass 2): get_user_by_email is a blocking SQLAlchemy
        # lookup that ran on EVERY notify — run it OFF the event loop so a slow
        # DB under fleet load can't starve the shared :7999 loop (FM-7).
        from cosa.rest.user_service import get_user_by_email

        user_data = await asyncio.to_thread( get_user_by_email, target_user )
        if not user_data:
            print(f"[NOTIFY] ❌ User not found in auth database: {target_user}")
            raise HTTPException(
                status_code=404,
                detail=f"User not found: {target_user}"
            )

        target_system_id = user_data["id"]
        print( f"[NOTIFY] Resolved user {target_user} → UUID {target_system_id}" )

        # ── Diagnostic: WebSocket state dump for offline debugging ──
        import lupin_app.main as main_module
        if main_module.app_debug and main_module.app_verbose:
            ws_user_keys   = list( ws_manager.user_sessions.keys() )
            ws_active_keys = list( ws_manager.active_connections.keys() )
            print( f"[NOTIFY] 🔍 DIAG target_system_id   = {target_system_id!r}" )
            print( f"[NOTIFY] 🔍 DIAG user_sessions keys  = {ws_user_keys}" )
            print( f"[NOTIFY] 🔍 DIAG active_connections  = {len( ws_active_keys )} sessions: {ws_active_keys[ :5 ]}" )
            for uid, sessions in ws_manager.user_sessions.items():
                active = [ s for s in sessions if s in ws_manager.active_connections ]
                print( f"[NOTIFY] 🔍 DIAG   user={uid!r} sessions={sessions} active={active}" )
        # ── End diagnostic ──

        # Check if user is connected
        is_connected     = ws_manager.is_user_connected( target_system_id )
        connection_count = ws_manager.get_user_connection_count( target_system_id )
        print( f"[NOTIFY] WebSocket connection check: is_connected={is_connected}, count={connection_count}" )

        # Always-on diagnostic when user appears offline (ungated — critical for debugging 503s)
        if not is_connected:
            ws_user_keys   = list( ws_manager.user_sessions.keys() )
            ws_active_keys = list( ws_manager.active_connections.keys() )
            print( f"[NOTIFY] ⚠️ OFFLINE DIAG target_system_id   = {target_system_id!r}" )
            print( f"[NOTIFY] ⚠️ OFFLINE DIAG user_sessions keys  = {ws_user_keys}" )
            print( f"[NOTIFY] ⚠️ OFFLINE DIAG active_connections  = {len( ws_active_keys )} sessions: {ws_active_keys[ :5 ]}" )
            for uid, sessions in ws_manager.user_sessions.items():
                active = [ s for s in sessions if s in ws_manager.active_connections ]
                print( f"[NOTIFY] ⚠️ OFFLINE DIAG   user={uid!r} sessions={sessions} active={active}" )
            print( f"[NOTIFY] ⚠️ OFFLINE DIAG user_to_email = {dict( ws_manager.user_to_email )}" )

        if connection_count > 0:
            user_session_ids  = ws_manager.user_sessions.get( target_system_id, [] )
            active_sessions   = [ s for s in user_session_ids if s in ws_manager.active_connections ]
            browser_sessions  = [ s for s in active_sessions if not s.startswith( "cc-listener-" ) ]
            print( f"[NOTIFY]   Browser sessions  : {len( browser_sessions )} {browser_sessions}" )

            # Cross-user listener discovery: CC listeners authenticate as a service
            # account, so they appear under a different user_id than the target user.
            all_listener_sessions = [
                s for s in ws_manager.active_connections
                if s.startswith( "cc-listener-" )
            ]
            print( f"[NOTIFY]   All CC listeners  : {len( all_listener_sessions )} {all_listener_sessions}" )

        # =================================================================================
        # FIRE-AND-FORGET MODE (Phase 1 - existing behavior)
        # =================================================================================
        if not response_requested:

            # The DB id minted by a PRIOR attempt under this same idempotency key,
            # carried forward so a re-evaluated retry reuses the forensic row instead
            # of minting a second one. None on a first attempt.
            replay_db_notification_id = None

            # ── Idempotency check: skip duplicate push/persist on retries ──
            if idempotency_key:
                with _idempotency_lock:
                    # Evict expired entries
                    now = time_mod.time()
                    while _idempotency_cache:
                        oldest_key, oldest_entry = next( iter( _idempotency_cache.items() ) )
                        if now - oldest_entry[ 1 ] > _IDEMPOTENCY_TTL:
                            _idempotency_cache.pop( oldest_key )
                        else:
                            break

                    if idempotency_key in _idempotency_cache:
                        cached_response, _, cached_db_id = _idempotency_cache[ idempotency_key ]
                        # A `user_not_available` verdict is TRANSIENT, not an outcome.
                        # notify_user_async retries a non-progress notification precisely
                        # to catch the 5-10s WebSocket auth window (see its
                        # calculate_retry_intervals docstring), and replaying a cached
                        # offline verdict made every one of those retries structurally
                        # unable to succeed: measured 2026-09-01 14:54:37-42 on :7999,
                        # four POSTs under key 9653a9f5 where attempt 1 checked
                        # connectivity and attempts 2-4 logged "Idempotency hit" without
                        # re-checking anything. Re-evaluate instead, with `persist` forced
                        # off so the re-attempt cannot mint a second forensic row, and
                        # reuse the first attempt's DB id so a later live frame still
                        # carries the persisted row's UUID for mux dedupe.
                        if cached_response.get( "delivered" ) is False:
                            print( f"[NOTIFY] Idempotency hit: {idempotency_key} — cached verdict is non-terminal (user offline), re-evaluating delivery" )
                            replay_db_notification_id = cached_db_id
                            persist                   = False
                        else:
                            print( f"[NOTIFY] Idempotency hit: {idempotency_key} — returning cached response" )
                            return cached_response

            # 1. Persist to PostgreSQL (preserves notification history).
            #    Lever B (messaging plane): run the blocking DB I/O OFF the event loop
            #    via asyncio.to_thread so a slow DB under fleet load can't stall the
            #    notify path (and every other request sharing the loop) — the FM-7 fix.
            #    persist=False (bug e1bbe011) skips ONLY the DB insert — a delivery-only
            #    re-attempt (arbiter re-announce-on-return) must NOT mint a duplicate
            #    forensic row on every 300s retry. db_notification_id then holds either
            #    None (a caller-supplied persist=false) or the id a prior attempt under
            #    this idempotency key already minted; all downstream logic tolerates None
            #    (push_notification falls back to a generated uuid4; the offline/online
            #    responses are id-agnostic).
            db_notification_id = replay_db_notification_id
            # Decided before the row is stored, so the saved state and the reply agree about the seat.
            missed = _why_not_received( resolved_sender_id, job_id, type, title, ws_manager.reachable_listener( job_id ) is not None )
            if persist:
                try:
                    db_notification_id = await asyncio.to_thread(
                        _persist_notification_sync,
                        resolved_sender_id, target_system_id, message, type, priority,
                        title, abstract, parsed_response_options, job_id, progress_group_id, is_connected and missed is None,
                        direction
                    )
                    print( f"[NOTIFY] ✓ Persisted notification {db_notification_id} to PostgreSQL" )

                except Exception as db_error:
                    # Log but don't fail - FIFO queue is the primary delivery mechanism
                    print( f"[NOTIFY] ⚠️ Failed to persist to PostgreSQL (non-fatal): {db_error}" )
            else:
                print( f"[NOTIFY] persist=false — skipping DB row (delivery-only re-attempt, flood-guard)" )

            # 2. If user is offline, attempt cross-user CC-listener fallback
            #    BEFORE giving up. Delegates to the canonical helper
            #    `WebSocketManager.emit_to_user_or_listener_sync` which
            #    encapsulates the dispatch matrix (user-or-listener-or-both)
            #    consistently across all 6 dispatch sites. See
            #    `~/.claude/plans/dazzling-napping-frost.md` (2026-04-27).
            #
            #    Why this matters: CC notification listeners
            #    (`cc-listener-{job_id}` sessions) authenticate as a SHARED
            #    service-account user_id (`claude.code@lupin.deepily.ai`),
            #    which is different from the email-resolved
            #    `target_system_id`. So when a user sends a message from the
            #    UI panel targeting another CC session like
            #    `claude.code@lookml.deepily.ai`,
            #    `is_user_connected(target_system_id)` returns False even
            #    though a `cc-listener-{job_id}` session is right there in
            #    `active_connections`. Bug filed 2026-04-27 by USER
            #    (session b2ce9133).
            #
            #    user_id=None is intentional here: we already know the primary
            #    target is offline (is_connected=False above), so re-checking
            #    inside the helper is redundant. The helper just tries the
            #    listener path.
            # A sender's own card is not a way to the human, so its listener is left out.
            if not is_connected and job_id and not resolved_sender_id.endswith( f"#{job_id}" ):
                # Lever B (surgical pass 2): the persona lookup reads bridge files
                # (directory scan + JSON load) — blocking file I/O off the loop.
                listener_voice_persona = await asyncio.to_thread(
                    _voice_persona_for_sender_id, resolved_sender_id
                )
                dispatch_result = ws_manager.emit_to_user_or_listener_sync(
                    user_id = None,
                    job_id  = job_id,
                    event   = "notification_queue_update",
                    data    = {
                        "notification": {
                            "id"                : db_notification_id,
                            "id_hash"           : db_notification_id,
                            "type"              : type,
                            "notification_type" : type,
                            "message"           : message.strip(),
                            "priority"          : priority,
                            "job_id"            : job_id,
                            "sender_id"         : resolved_sender_id,
                            "title"             : title,
                            "abstract"          : abstract,
                            "timestamp"         : datetime.now( timezone.utc ).isoformat(),
                            "voice_persona"     : listener_voice_persona,
                            "direction"         : direction,
                        },
                    },
                )
                if dispatch_result[ "listener_delivered" ]:
                    # Best-effort state update — non-fatal if it fails. Lever B
                    # (surgical pass 2): blocking DB write off the event loop.
                    if db_notification_id and missed is None:
                        try:
                            await asyncio.to_thread(
                                _update_notification_state_sync, db_notification_id, "delivered"
                            )
                        except Exception as state_err:
                            print( f"[NOTIFY] ⚠️ State update to 'delivered' failed (non-fatal): {state_err}" )

                    listener_sid = f"cc-listener-{job_id}"
                    print( f"[NOTIFY] ✓ Delivered via cc-listener {listener_sid} (cross-user fallback)" )
                    response_dict = {
                        "status"             : "delivered_via_listener",
                        "message"            : f"Notification delivered to CC listener for job {job_id}",
                        "target_user"        : target_user,
                        "target_system_id"   : target_system_id,
                        "connection_count"   : 1,
                        "delivered"          : True,
                        "delivery_path"      : "cc-listener",
                        "notification_id"    : db_notification_id,
                        "listener_session"   : listener_sid,
                    }
                    response_dict.update( missed or {} )  # ignored_by_seat
                    # Cache for idempotency
                    if idempotency_key:
                        with _idempotency_lock:
                            _idempotency_cache[ idempotency_key ] = ( response_dict, time_mod.time(), db_notification_id )
                            while len( _idempotency_cache ) > _IDEMPOTENCY_MAX:
                                _idempotency_cache.popitem( last=False )
                    return response_dict
                # else: helper either had no listener to deliver to OR the
                # emit failed (logged inside the helper). Fall through to
                # user_not_available — DB row remains for forensic recovery.

            # If we reach here, the user is offline AND no usable cc-listener
            # fallback existed. Return user_not_available — DB row remains for
            # forensic recovery.
            if not is_connected:
                print( f"[NOTIFY] User {target_user} ({target_system_id}) is not connected - notification not delivered" )
                response_dict = {
                    "status"             : "user_not_available",
                    "message"            : f"User {target_user} is not connected to queue UI",
                    "target_user"        : target_user,
                    "target_system_id"   : target_system_id,
                    "connection_count"   : 0,
                    # Row fcc74307, Rick's ruling 2026-08-25: "Keep the design,
                    # make the reply honest." A 200 here means ACCEPTED, never
                    # delivered — and the DB row written above is a FORENSIC
                    # record, not a mailbox: GET /notifications/{user_id} reads
                    # only the in-memory queue and nothing rehydrates it, so
                    # this notification is durably stored and permanently
                    # unreachable through the endpoint that serves them. That is
                    # the documented design and it stays; the defect was that a
                    # caller had no cheap way to tell. This field is that way.
                    "delivered"          : False,
                    "delivery_path"      : None,
                    # The row above is stored all the same. A sender that shows its own message needs
                    # the id, so that entry and the one a reload loads are the same entry.
                    "notification_id"    : db_notification_id,
                }
                # Cache for idempotency (retries will get the same response without re-persisting)
                if idempotency_key:
                    with _idempotency_lock:
                        _idempotency_cache[ idempotency_key ] = ( response_dict, time_mod.time(), db_notification_id )
                        while len( _idempotency_cache ) > _IDEMPOTENCY_MAX:
                            _idempotency_cache.popitem( last=False )
                return response_dict

            # 3. User is connected — push to FIFO queue for live WebSocket delivery.
            #    Lever B (surgical pass 2): persona lookup reads bridge files
            #    (blocking file I/O) — off the event loop.
            voice_persona_payload = await asyncio.to_thread( _voice_persona_for_sender_id, resolved_sender_id )
            notification_item = notification_queue.push_notification(
                message                 = message.strip(),
                type                    = type,
                priority                = priority,
                source                  = "claude_code",
                user_id                 = target_system_id,
                # Use database ID for consistency (mirrors the response-required
                # path below + the offline cc-listener frame above): the live
                # WS frame's id/id_hash must equal the persisted row's UUID so
                # the multiplexer's cold-load hydration can dedupe live
                # re-arrivals against hydrated history by id. None (persist
                # failed — non-fatal by design) falls back to a generated uuid4
                # inside NotificationItem, preserving prior behavior.
                id                      = db_notification_id,
                title                   = title,
                sender_id               = resolved_sender_id,
                abstract                = abstract,
                suppress_ding           = suppress_ding,
                job_id                  = job_id,
                queue_name              = queue_name,
                progress_group_id       = progress_group_id,
                display_qualifier_widget = display_qualifier_widget,
                session_name             = session_name,
                voice_persona            = voice_persona_payload,
                direction                = direction
            )

            print( f"[NOTIFY] ✓ Notification queued for {target_user} ({target_system_id}) - {connection_count} connection(s)" )
            print( f"[DIAG-JR] job_id={job_id!r} sender_id={resolved_sender_id!r} msg={message.strip()[:60]!r}" )

            # A RE-EVALUATED RETRY SKIPPED THE PERSIST, SO IT ALSO SKIPPED THE STAMP.
            # _persist_notification_sync marks the row 'delivered' itself when
            # is_connected — but only when it runs. On a retry that re-evaluates a
            # cached offline verdict we force persist off (no duplicate forensic row),
            # so the row minted by the FIRST, offline attempt would stay marked
            # undelivered forever even though THIS attempt delivered it. Raised by
            # Mr Radio 🦉 in review before merge.
            # Gated on the reused id, NOT on `persist`: a caller-supplied persist=false
            # (arbiter re-announce, bug e1bbe011) carries no id and is untouched here.
            if replay_db_notification_id is not None and missed is None:
                try:
                    await asyncio.to_thread(
                        _update_notification_state_sync, replay_db_notification_id, "delivered"
                    )
                except Exception as state_err:
                    print( f"[NOTIFY] ⚠️ State update to 'delivered' failed (non-fatal): {state_err}" )
            response_dict = {
                "status"             : "queued",
                "message"            : f"Notification queued for delivery to {target_user}",
                "target_user"        : target_user,
                "target_system_id"   : target_system_id,
                "connection_count"   : connection_count,
                # True because the user IS connected and this reached the live
                # delivery queue — not a claim the socket has already carried it.
                # `delivered` answers "will this be readable", which is the
                # question a caller actually has; the offline path returns False.
                "delivered"          : True,
                "delivery_path"      : "queue",
                "notification_id"    : db_notification_id,
            }
            response_dict.update( missed or {} )
            # Cache for idempotency
            if idempotency_key:
                with _idempotency_lock:
                    _idempotency_cache[ idempotency_key ] = ( response_dict, time_mod.time(), db_notification_id )
                    while len( _idempotency_cache ) > _IDEMPOTENCY_MAX:
                        _idempotency_cache.popitem( last=False )
            return response_dict

        # =================================================================================
        # RESPONSE-REQUIRED MODE (Phase 2.1 - new SSE blocking behavior)
        # =================================================================================

        # Resolve the session's voice persona ONCE, above the offline branch (§4.2),
        # so BOTH persist paths (offline/expired and online/delivered) can stamp
        # sender_persona — the audit trail is complete regardless of how the ask
        # resolved, and persona-keyed retrieval (ruling 6) needs the key present.
        # The online WS push below REUSES this payload instead of re-reading the
        # bridge file (one fewer bridge read per ask on the hot path).
        # Lever B: bridge-file read is blocking I/O — off the event loop.
        voice_persona_payload = await asyncio.to_thread( _voice_persona_for_sender_id, resolved_sender_id )
        sender_persona = voice_persona_payload.get( "name" ) if voice_persona_payload else None
        sender_icon    = voice_persona_payload.get( "icon" ) if voice_persona_payload else None
        # A persona-less ask (allocation failed) stamps NULL sender_persona, so its
        # answer is unretrievable by persona and will never receive a late answer
        # (§4.4 runbook gap — accepted, near-universal allocation). Make it AUDIBLE
        # rather than silent: a lost late-answer shows in the log, not by Rick
        # noticing an answer never arrived.
        if sender_persona is None:
            print( f"[NOTIFY] ⚠️ response-required ask has NO voice persona (sender_id={resolved_sender_id!r}) — its late answer will be unretrievable by persona (§4.4 accepted gap)" )

        # ── Idempotency for the response-required path (bug f433fbae D2) ──
        # Hoisted above the offline/online split so a re-POST with the same
        # idempotency_key re-attaches to the ORIGINAL ask instead of minting a second
        # card. The fire-and-forget branch already dedups; this is its blocking-path
        # counterpart. The blocking verbs now always stamp a key
        # (cosa_voice_mcp._with_idempotency_key), so notify_user_sync's retry_on_timeout
        # re-POST — and any durable resend — lands here and re-attaches, not duplicates.
        existing_nid = _lookup_ask_idempotency( idempotency_key )
        if existing_nid is not None:
            print( f"[NOTIFY] Idempotency hit (ask): {idempotency_key} → re-attaching to {existing_nid}" )
            return StreamingResponse(
                _ask_reattach_generator( existing_nid, timeout_seconds ),
                media_type = "text/event-stream",
                headers    = _sse_headers()
            )

        # Task 5: Offline Detection — deliver the default immediately, but as an SSE
        # frame the streaming client can actually CONSUME (bug f433fbae D1).
        #
        # The prior return here was a plain JSONResponse: not SSE-framed AND missing
        # the `response` field OfflineEvent requires. notify_user_sync streams the
        # POST and only parses `data: `-prefixed lines, so it could not read that
        # JSON at all — it fell through to a re-attach with no ack id and returned an
        # error dict. Net: the offline default was NEVER delivered (the client
        # plumbing in commit fd11cd30 was inert without this half). Emitting a real
        # SSE OfflineEvent maps the client to exit_code=0 / default_used=True, so the
        # caller stamps `answered: False`: the default is DELIVERED and MARKED as a
        # substitution, never forged into something a human answered.
        if not is_connected:
            if response_default:
                print(f"[NOTIFY] User offline - streaming default immediately: {response_default}")

                # Create notification in PostgreSQL with state='expired'.
                # Lever B (surgical pass 2): blocking DB persist off the event loop.
                notification_id = await asyncio.to_thread(
                    _persist_response_required_sync,
                    resolved_sender_id, target_system_id, message, type, priority,
                    title, abstract, response_type, response_default,
                    parsed_response_options, timeout_seconds, job_id,
                    progress_group_id, "expired",
                    sender_persona, sender_icon
                )

                # Record the key→id mapping so a retry re-attaches here too.
                _record_ask_idempotency( idempotency_key, notification_id )

                async def offline_event_generator():
                    # ack first — hands the client this ask's notification_id so a
                    # mid-stream death can re-attach (§4.5 E-a), same as the online path.
                    yield f"data: {json.dumps({'status': 'ack', 'notification_id': notification_id})}\n\n"
                    # OfflineEvent: `response` carries the default; default_used=True is
                    # the provenance the caller stamps as `answered: False` — the marker
                    # that keeps a substitution from reading as a human decision.
                    yield f"data: {json.dumps({'status': 'offline', 'response': response_default, 'default_used': True})}\n\n"

                return StreamingResponse(
                    offline_event_generator(),
                    media_type = "text/event-stream",
                    headers    = _sse_headers()
                )
            else:
                raise HTTPException(
                    status_code = 503,
                    detail      = "User is offline and no default response provided"
                )

        # User is online - create notification in PostgreSQL (marked delivered).
        # Lever B (surgical pass 2): this is the blocking-ask hot path — every
        # fleet ask_* lands here; blocking DB persist off the event loop.
        notification_id = await asyncio.to_thread(
            _persist_response_required_sync,
            resolved_sender_id, target_system_id, message, type, priority,
            title, abstract, response_type, response_default,
            parsed_response_options, timeout_seconds, job_id,
            progress_group_id, "delivered",
            sender_persona, sender_icon
        )

        # D2 (bug f433fbae): remember this key→id so a same-key re-POST re-attaches
        # to this ask instead of minting a second card.
        _record_ask_idempotency( idempotency_key, notification_id )

        print(f"[NOTIFY] Created response-required notification: {notification_id}")

        # Task 3: Create in-memory event for SSE blocking
        response_event = asyncio.Event()
        pending_responses[notification_id] = {
            "event"         : response_event,
            "response_data" : None,
            "answered_by"   : None,
            "dismissed"     : False
        }

        # DEBUG: Log the response_default value before pushing to queue
        print(f"[DEBUG] Creating notification with response_default: '{response_default}'")
        print(f"[DEBUG] Response type: {response_type}, Timeout: {timeout_seconds}s")

        # ---- Prediction Engine Hook: Generate prediction BEFORE WebSocket push ----
        # Override takes priority (testing/debug), then PredictionEngine, then None (cold start)
        prediction_hint   = None
        forecast_result   = None    # what predict() returned, when it ran
        forecast_failure  = None    # the exception class name, when predict() or its hook raised
        forecast_engine   = None    # the engine that writes the forecast row
        forecast_always_yes = None  # the always-yes label shown on a yes/no card
        review_card = is_review_card( parsed_response_options )    # the learner's own question: no forecast, no row
        if review_card:
            print( f"[PREDICTION] Review card {notification_id}: no forecast, no ledger row" )
        elif parsed_prediction_hint_override is not None:
            prediction_hint = parsed_prediction_hint_override
            print( f"[PREDICTION] Using override hint for {notification_id}: {prediction_hint}" )
        else:
            try:
                from cosa.agents.prediction_engine import get_prediction_engine
                prediction_engine = get_prediction_engine()
                forecast_engine   = prediction_engine
                if prediction_engine.enabled:
                    # FM-7 event-loop offload: predict() runs GPU embedding +
                    # LanceDB search synchronously; run it OFF the event loop via
                    # asyncio.to_thread so a slow embedding/search can't stall the
                    # notify path (and /health) — same idiom as the DB persist above.
                    prediction_result = await asyncio.to_thread( prediction_engine.predict, {
                        "message"          : message.strip(),
                        "response_type"    : response_type,
                        "sender_id"        : resolved_sender_id,
                        "recipient_id"     : str( target_system_id ),
                        "response_options" : parsed_response_options,
                    } )
                    forecast_result = prediction_result
                    # Store prediction result for later outcome recording
                    pending_responses[ notification_id ][ "prediction_result" ] = prediction_result
                    # Store original message in metadata for LanceDB storage
                    if prediction_result.metadata is not None:
                        prediction_result.metadata[ "original_message" ] = message.strip()
                    # The card always gets a payload; its state says whether a value is in it.
                    if response_type == "yes_no":
                        forecast_always_yes = await asyncio.to_thread( prediction_engine.always_yes_rate, str( target_system_id ) )
                    prediction_hint = prediction_result.to_hint_dict(
                        prediction_engine.confidence_threshold, prediction_engine.retrieval_metric, forecast_always_yes )
                    print( f"[PREDICTION] Generated prediction for {notification_id}: "
                           f"type={response_type}, category={prediction_result.category}, "
                           f"conf={prediction_result.confidence:.3f}, state={prediction_hint[ 'state' ]}" )
            except Exception as pred_error:
                forecast_failure = pred_error.__class__.__name__
                print( f"[PREDICTION] ⚠️ Prediction hook error (non-fatal): {pred_error}" )

        # No result to build a payload from: the engine is off or the hook failed. The card still gets one.
        if prediction_hint is None:
            from cosa.agents.prediction_engine.config import STRATEGY_COLD_START, STRATEGY_ERROR, DEFAULT_RETRIEVAL_METRIC
            stand_in = PredictionResult(
                response_type = response_type,
                category      = "unknown",
                strategy      = STRATEGY_ERROR if forecast_failure is not None else STRATEGY_COLD_START,
                metadata      = { "reason": "review_card" if review_card else "prediction_error" if forecast_failure is not None else "engine_disabled" }
            )
            prediction_hint = stand_in.to_hint_dict(
                0.0, forecast_engine.retrieval_metric if forecast_engine is not None else DEFAULT_RETRIEVAL_METRIC )

        # ---- Forecast ledger: one row per ask, written before the hint is sent ----
        # Every path writes: a forecast, a cold start, a disabled engine, a predictor error and a
        # test override. Only the ones with a result carry a predicted value. A review card writes none.
        if not review_card:
            try:
                if forecast_engine is None:
                    from cosa.agents.prediction_engine import get_prediction_engine
                    forecast_engine = get_prediction_engine()
                from cosa.agents.prediction_engine.config import (
                    STRATEGY_COLD_START, STRATEGY_ERROR, STRATEGY_TEST_OVERRIDE, FORECAST_SOURCE_FOUNDATION, FORECAST_SOURCE_TEST_OVERRIDE )
                forecast_kwargs = {
                    "display_decision" : prediction_hint[ "state" ] if parsed_prediction_hint_override is None else "ready",
                    "owner_email"      : target_user,
                    "always_yes_rate"  : forecast_always_yes,
                }
                if parsed_prediction_hint_override is not None:
                    # An injected hint names no state of its own, so the card it draws is stored as ready, explicitly.
                    forecast_kwargs.update( forecast_source=FORECAST_SOURCE_TEST_OVERRIDE, strategy=STRATEGY_TEST_OVERRIDE,
                                            abstention_reason="test_override" )
                elif forecast_result is not None:
                    forecast_kwargs.update( prediction_result=forecast_result )
                elif forecast_failure is not None:
                    forecast_kwargs.update( strategy=STRATEGY_ERROR, abstention_reason=f"predictor_error: {forecast_failure}" )
                else:
                    forecast_kwargs.update( strategy=STRATEGY_COLD_START, abstention_reason="engine_disabled" )
                if _arm_forecast_ledger_enabled():
                    from cosa.rest.db.repositories.arm_forecast_repository import displayed_arm_for, displayed_arm_hook
                    ledger_source = forecast_kwargs.get( "forecast_source", FORECAST_SOURCE_FOUNDATION )
                    try: forecast_kwargs[ "pre_commit_hook" ] = displayed_arm_hook( displayed_arm_for( ledger_source ) )
                    except KeyError: print( f"[PREDICTION] ⚠️ No arm registered for forecast source {ledger_source!r}; the forecast row is written without its sibling" )
                await asyncio.to_thread(
                    forecast_engine.record_forecast, notification_id,
                    {
                        "message"       : message.strip(),
                        "response_type" : response_type,
                        "sender_id"     : resolved_sender_id,
                    },
                    **forecast_kwargs
                )
            except Exception as ledger_error:
                print( f"[PREDICTION] ⚠️ Forecast ledger error (non-fatal): {ledger_error}" )

        # ---- Three-way challenger, in shadow: its stance is stored beside the forecast and never shown ----
        # A task on this loop that starts after the ledger row is written, so it adds no time to the card.
        try:
            if not review_card and parsed_prediction_hint_override is None and response_type == "yes_no" and forecast_engine is not None and forecast_engine.three_way_enabled:
                shadow_task = asyncio.create_task( asyncio.to_thread( forecast_engine.record_three_way_shadow, notification_id, {
                    "message"       : message.strip(),
                    "response_type" : response_type,
                    "sender_id"     : resolved_sender_id,
                    "recipient_id"  : str( target_system_id ),
                    "title"         : title,
                } ) )
                _shadow_tasks.add( shadow_task )
                shadow_task.add_done_callback( _shadow_tasks.discard )
        except Exception as shadow_error:
            print( f"[PREDICTION] ⚠️ Three-way shadow error (non-fatal): {shadow_error}" )

        # Stage 3 (Krishna's drift-fix): the client gates its 👍🏼/👎🏼 vote controls on the
        # INI vote gate — carry it IN the hint payload so notifications.js cannot drift
        # from the server config. Voting disabled → gate not stamped → no controls offered.
        # An override hint may pre-set the key (to e2e-test both sides of the gate).
        if prediction_hint.get( "state", "ready" ) == "ready" and "vote_min_confidence_threshold" not in prediction_hint:
            try:
                from cosa.agents.prediction_engine import get_prediction_engine
                vote_engine = get_prediction_engine()
                if vote_engine.hint_voting_enabled:
                    prediction_hint[ "vote_min_confidence_threshold" ] = vote_engine.hint_vote_min_confidence_threshold
            except Exception as gate_error:
                print( f"[PREDICTION] ⚠️ Vote-gate stamp error (non-fatal): {gate_error}" )

        # Auto-submit gate (row bd0ce120, Option C→D): carry the floor + enabled flag
        # IN the hint payload — SAME drift-proofing as the vote gate above — so the
        # client cannot diverge from server config. The client uses these to decide
        # whether a high-confidence prediction may prefill the batch (Option D) and
        # auto-submit after a grace window (Option C). Stamped only on a ready hint.
        if prediction_hint.get( "state", "ready" ) == "ready" and "auto_submit_min_confidence_threshold" not in prediction_hint:
            try:
                import lupin_app.main as main_module
                cfg = main_module.config_mgr
                prediction_hint[ "auto_submit_enabled" ] = cfg.get(
                    "expeditor prediction auto submit enabled", default=False, return_type="boolean"
                )
                prediction_hint[ "auto_submit_min_confidence_threshold" ] = cfg.get(
                    "expeditor prediction auto submit confidence floor", default=0.9, return_type="float"
                )
                prediction_hint[ "auto_submit_grace_window_seconds" ] = cfg.get(
                    "expeditor prediction auto submit grace window seconds", default=5, return_type="int"
                )
            except Exception as auto_error:
                print( f"[PREDICTION] ⚠️ Auto-submit gate stamp error (non-fatal): {auto_error}" )
        # ---- End Prediction Engine Hook ----

        # ---- Context forecast: the Haiku baseline starts now, behind its own switch ----
        # A task on this loop, not a FastAPI BackgroundTask: those run after the response ends, and this response
        # stays open until the answer. The job stores its row and, with display on, sends prediction_hint_updated.
        try:
            from cosa.agents.prediction_engine import context_baseline, context_hint
            if context_hint.should_forecast( response_type, review_card, parsed_prediction_hint_override is not None ) and context_baseline.context_forecast_enabled():
                if context_baseline.context_display_enabled():
                    prediction_hint[ context_hint.PAYLOAD_KEY ] = { "state": context_hint.STATE_FORECASTING }
                emit_hint_update = lambda event, data: ws_manager.emit_to_user_or_listener_sync( user_id=target_system_id, job_id=job_id, event=event, data=data )
                forecast_task    = asyncio.create_task( context_hint.run_and_publish( notification_id, emit_hint_update, prediction_hint[ "retrieval_metric" ] ) )
                _CONTEXT_FORECAST_TASKS.add( forecast_task )
                forecast_task.add_done_callback( _CONTEXT_FORECAST_TASKS.discard )
        except Exception as context_error:
            print( f"[CONTEXT-FORECAST] ⚠️ Could not start the baseline job (non-fatal): {context_error}" )
        # ---- End Context forecast ----

        # ---- Principles forecast: the learner's second call per ask, behind its own switch ----
        # Same card rules and the same task set as the baseline job above. Its row goes to the sibling table and is never shown.
        try:
            from cosa.agents.prediction_engine import context_hint, principles_forecast
            if context_hint.should_forecast( response_type, review_card, parsed_prediction_hint_override is not None ) and principles_forecast.principles_forecast_enabled():
                from cosa.agents.principle_learner import principles_call
                principles_task = asyncio.create_task( principles_call.run_quietly( notification_id ) )
                _CONTEXT_FORECAST_TASKS.add( principles_task )
                principles_task.add_done_callback( _CONTEXT_FORECAST_TASKS.discard )
        except Exception as principles_error:
            print( f"[PRINCIPLES] ⚠️ Could not start the principles call (non-fatal): {principles_error}" )
        # ---- End Principles forecast ----

        # ---- Opus twins: each Haiku forecast again on Opus, never shown, each behind its own switch ----
        # Same card rules and task set. Each twin has its own switch, gate and arm, so one can run without the other or its Haiku twin.
        try:
            from cosa.agents.prediction_engine import context_hint, opus_twins, principles_forecast
            if context_hint.should_forecast( response_type, review_card, parsed_prediction_hint_override is not None ):
                baseline_twin_on   = principles_forecast.switch_enabled( opus_twins.BASELINE_SWITCH_KEY )
                principles_twin_on = principles_forecast.switch_enabled( opus_twins.PRINCIPLES_SWITCH_KEY )
                if baseline_twin_on or principles_twin_on:
                    from cosa.agents.principle_learner import opus_call, principles_call
                    for on, twin_run in ( ( baseline_twin_on, opus_call.run_baseline_twin ), ( principles_twin_on, opus_call.run_principles_twin ) ):
                        if not on: continue
                        twin_task = asyncio.create_task( principles_call.run_quietly( notification_id, run=twin_run ) )
                        _CONTEXT_FORECAST_TASKS.add( twin_task )
                        twin_task.add_done_callback( _CONTEXT_FORECAST_TASKS.discard )
        except Exception as twin_error:
            print( f"[PRINCIPLES] ⚠️ Could not start the Opus twins (non-fatal): {twin_error}" )
        # ---- End Opus twins ----

        # Push notification to WebSocket for UI rendering (Phase 2.2 with full fields).
        # voice_persona_payload was resolved ONCE above the offline branch (§4.2) —
        # reuse it here instead of re-reading the bridge file.
        notification_item = notification_queue.push_notification(
            message                  = message.strip(),
            type                     = type,
            priority                 = priority,
            source                   = "claude_code",
            user_id                  = target_system_id,
            id                       = notification_id,  # Use database ID for consistency
            title                    = title or message.strip()[:50],
            response_requested       = True,
            response_type            = response_type,
            response_default         = response_default,
            response_options         = parsed_response_options,  # Multiple-choice options
            timeout_seconds          = timeout_seconds,
            human_only               = human_only,  # Proxy-exemption: auto-answer must skip this ask
            sender_id                = resolved_sender_id,  # Sender-aware notification system
            abstract                 = abstract,  # Supplementary context for action-required cards
            suppress_ding            = suppress_ding,  # Skip notification sound (conversational TTS)
            job_id                   = job_id,  # Agentic job ID for routing to job cards
            queue_name               = queue_name,  # Queue for provisional job card registration
            progress_group_id        = progress_group_id,  # In-place DOM update grouping
            prediction_hint          = prediction_hint,  # Prediction hint (override or engine-generated)
            display_qualifier_widget = display_qualifier_widget,  # Expanded comment widget
            voice_persona            = voice_persona_payload,  # Per-session voice (None → server default)
            direction                = direction  # Provenance axis (human_to_ai|ai_to_ai|ai_to_human)
        )

        # DEBUG: Log the notification_item after creation
        print(f"[DEBUG] Notification item created: {notification_item}")
        print(f"[DEBUG] Notification item.response_default: '{notification_item.response_default}'")
        print(f"[DEBUG] Notification item to_dict(): {notification_item.to_dict()}")

        print(f"[NOTIFY] Pushed notification {notification_id} via WebSocket, starting SSE stream...")

        # Task 3 & 4: SSE event generator with timeout handling
        async def event_generator():
            try:
                # §4.5 E-a: opening ack frame — hands the asking client this ask's
                # notification_id BEFORE we block on the answer, so that if the SSE
                # stream later dies the client can re-attach by polling
                # GET /notifications/response/{id}. Purely additive: consume_sse_stream
                # `continue`s on an unrecognized status, so a client that ignores it is
                # unaffected.
                yield f"data: {json.dumps({'status': 'ack', 'notification_id': notification_id})}\n\n"

                # Wait for response with timeout
                await asyncio.wait_for(
                    response_event.wait(),
                    timeout = timeout_seconds
                )

                if pending_responses[notification_id]["dismissed"]:
                    yield DISMISSED_FRAME
                    return

                # Response received!
                response    = pending_responses[notification_id]["response_data"]
                answered_by = pending_responses[notification_id][ANSWERED_BY_KEY]
                print(f"[NOTIFY] ✓ Response received for {notification_id}: {response}")

                # WHO ANSWERED RIDES ITS OWN KEY, NOT `response` (row e20e249a). The client's
                # RespondedEvent types `response` as a string, so tucking it in there would
                # break every string answer; a sibling key is additive for a client that
                # ignores it.
                yield f"data: {json.dumps({'status': 'responded', 'response': response, 'default_used': False, ANSWERED_BY_KEY: answered_by})}\n\n"

                # SETTER (a), RELOCATED - option B, row 97ff4426. Execution reaching HERE
                # is the TRANSPORT receipt and NOTHING STRONGER: the consumer asked for
                # the next item, which means it took the frame above INTO THE TRANSPORT.
                # It does NOT establish that bytes reached the asking seat's process.
                #
                # ⚠️ RETRACTION, 2026-09-05, row 3509b729. This line shipped in 40b3fc59
                # reading "Execution reaching HERE is the receipt", full stop. That is the
                # same overclaim the retraction elsewhere in this file withdraws, and it
                # SURVIVED that pass: I was given four candidate sites, correctly declined
                # two of them, and never looked at this one - it was on nobody's list.
                # A retraction that reaches most of its copies is the exact shape this repo
                # warns about, because THE SURVIVING COPY IS THE ONE A READER FINDS.
                #
                # A client that broke early never gets here -
                # GeneratorExit is raised AT the yield - so its answer stays owed and the
                # catch-up re-hands it, which is the whole point of the field.
                # Deliberately NOT in `finally`: that runs on the walked-away path too and
                # would mark an answer delivered that nobody ever received.
                await asyncio.to_thread( _mark_answer_delivered_sync, notification_id )
                print(f"[NOTIFY] ✓ Response received + marked answer delivered for {notification_id}")

            except asyncio.TimeoutError:
                # Task 4: Timeout - use default value
                print(f"[NOTIFY] ⏱️ Timeout for notification {notification_id}, using default: {response_default}")

                # Mark as expired in PostgreSQL. Lever B (surgical pass 2):
                # blocking DB write off the event loop — a fleet of asks expiring
                # together used to serialize the loop on these writes.
                # A dismissal that landed as the wait ran out is still a dismissal: no default goes to the asker.
                if await asyncio.to_thread( _mark_notification_expired_sync, notification_id ) is True:
                    yield DISMISSED_FRAME
                    return

                # Task 7: Broadcast notification_expired WebSocket event.
                # Phase C migration (2026-04-27): use the canonical dispatch
                # helper so CC listeners on the same job_id also receive the
                # expiry event (they couldn't before — emit_to_user only
                # reached the email-resolved user_id, missing the listener
                # that was registered under a shared service-account user_id).
                try:
                    ws_manager.emit_to_user_or_listener_sync(
                        user_id = target_system_id,
                        job_id  = job_id,
                        event   = "notification_expired",
                        data    = {
                            "notification_id"  : notification_id,
                            "default_used"     : response_default,
                            "timeout"          : True,
                            "timestamp"        : datetime.now( timezone.utc ).isoformat()
                        }
                    )
                    print(f"[NOTIFY] ✓ Broadcast notification_expired event for {notification_id}")
                except Exception as ws_error:
                    print(f"[NOTIFY] ⚠️ Failed to broadcast notification_expired event: {ws_error}")

                default_response = {
                    "status"       : "expired",
                    "response"     : response_default,
                    "default_used" : True,
                    "timeout"      : True
                }

                yield f"data: {json.dumps(default_response)}\n\n"

            except Exception as e:
                # Unexpected error
                print(f"[NOTIFY] ❌ SSE stream error for {notification_id}: {e}")

                yield f"data: {json.dumps({'status': 'error', 'message': str(e)})}\n\n"

            finally:
                # Cleanup
                if notification_id in pending_responses:
                    del pending_responses[notification_id]
                    print(f"[NOTIFY] Cleaned up pending_responses for {notification_id}")

        # Return SSE streaming response
        return StreamingResponse(
            event_generator(),
            media_type = "text/event-stream",
            headers    = {
                "Cache-Control"                : "no-cache",
                "X-Accel-Buffering"            : "no",
                "Connection"                   : "keep-alive",
                "Content-Type"                 : "text/event-stream",
                "Access-Control-Allow-Origin"  : "*"
            }
        )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[NOTIFY] ❌ Notification error: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Notification failed: {str(e)}")

@router.post(
    "/notify/response",
    summary     = "Submit notification response",
    description = "Submit user response to a response-required notification. Signals the waiting SSE stream and persists to PostgreSQL."
)
async def submit_notification_response(
    # 🔴 THE DOOR NOW ASKS FOR A CREDENTIAL (row e20e249a). It used to declare only the
    # websocket manager, so an anonymous caller holding an ask's id could answer it.
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
    request_body: Dict[str, Any] = Body(..., description="Request body with notification_id and response_value"),
    ws_manager: WebSocketManager = Depends(get_websocket_manager),
    # ATTRIBUTION, NOT AUTHORIZATION: the login email off a validated token (None for an API
    # key), and the raw key header that tells the two apart. See `_answered_by`.
    account_email: Annotated[ str | None, Depends( authenticated_account_email ) ] = None,
    x_api_key: Annotated[ str | None, Header() ] = None,
):
    """
    Submit the user's response to a response-required notification.

    The client UI calls this when the user responds, by clicking Yes/No or submitting
    text input. It updates the database, signals the waiting SSE stream, and broadcasts
    WebSocket events.

    Requires:
        - notification_id is a valid UUID of an existing notification
        - response_value is a dict with response data
        - Notification exists in database with state='delivered'
        - the caller authenticated with X-API-Key or a Bearer JWT

    Ensures:
        - Updates database with response_value and state='responded'
        - stamps the server's `answered_by` { user_id, account_email, method } into the
          stored answer, the in-memory pending entry, and the `responded` frame
        - Signals waiting SSE stream via asyncio.Event
        - Broadcasts notification_responded WebSocket event
        - request_body.dismissed true dismisses instead: no answer, an error frame, a notification_expired broadcast
        - Accepts responses within the grace period after expiration. The window is
          the `notification grace period seconds` INI key, not a fixed 30s. The key is
          named rather than its value repeated, so re-tuning the window cannot make this
          sentence wrong
        - Returns success confirmation

    Raises:
        - HTTPException with 401 if the caller sent no credential or a bad one
        - HTTPException with 404 if notification not found
        - HTTPException with 403 for a caller not the addressee, or api_key_yes_refused for an approved_job key yes
        - HTTPException with 400 if notification already responded/expired (outside grace period)
        - HTTPException with 500 for update failures

    Args:
        notification_id: UUID of the notification
        response_value: Response data dict (structure depends on response_type)

    Returns:
        dict: Success status and response details

    """
    try:
        # Extract fields from request body
        notification_id = request_body.get( "notification_id" )
        response_value  = request_body.get( "response_value" )
        dismissed       = request_body.get( "dismissed" ) is True

        if not notification_id:
            raise HTTPException(
                status_code = 422,
                detail      = "notification_id is required in request body"
            )

        if response_value is None and not dismissed:
            raise HTTPException(
                status_code = 422,
                detail      = "response_value is required in request body"
            )

        if dismissed and response_value is not None:
            raise HTTPException(
                status_code = 422,
                detail      = "a dismissal carries no response_value"
            )

        # Phase 2.4: Validate and sanitize response_value for open-ended responses
        if isinstance( response_value, str ):
            # The answer is stored exactly as typed. Escaping happens where it is shown: every browser
            # render path runs it through DOMPurify or escapeHtml, and no server code builds HTML from it.
            # Empty check (after stripping whitespace)
            if len( response_value.strip() ) == 0:
                raise HTTPException(
                    status_code = 400,
                    detail      = "Response cannot be empty"
                )

        print(f"[NOTIFY] Response submission for {notification_id}: {response_value}")

        # Get notification from PostgreSQL + persist the response. Lever B
        # (surgical pass 2): blocking DB read/validate/update off the event loop.
        answered_by         = _answered_by( authenticated_user_id, account_email, x_api_key )
        input_route         = normalize_input_route( request_body.get( "input_route" ) ) if _capture_fields_enabled() else None
        submit_result       = await asyncio.to_thread(
            _submit_response_sync, notification_id, response_value, answered_by, input_route, dismissed
        )
        recipient_id        = submit_result[ "recipient_id" ]
        notification_job_id = submit_result[ "job_id" ]

        if dismissed:
            # No answer: no outcome, no extractor, no labeller. Wake the asker and clear the card everywhere.
            if notification_id in pending_responses:
                pending_responses[notification_id]["dismissed"] = True
                pending_responses[notification_id]["event"].set()
            try:
                ws_manager.emit_to_user_or_listener_sync(
                    user_id = recipient_id,
                    job_id  = notification_job_id,
                    event   = "notification_expired",
                    data    = { "notification_id": notification_id, "default_used": None, "timeout": False, "dismissed": True,
                                "timestamp": datetime.now( timezone.utc ).isoformat() }
                )
            except Exception as e:
                print( f"[NOTIFY] ⚠️ Failed to broadcast the dismissal: {e}" )
            return { "status": "success", "message": f"Notification {notification_id} dismissed", "notification_id": notification_id,
                     "dismissed": True, "answered_by": answered_by }
        asker_sender_id     = submit_result[ "sender_id" ]
        # The asking session's #hash8 — the listener/durable routing key when the
        # answer must travel by session rather than by job (§4.3 step 2). None when
        # the sender_id carries no #suffix (a root session).
        asker_hash8 = asker_sender_id.split( "#", 1 )[ 1 ].strip() if asker_sender_id and "#" in asker_sender_id else None

        print(f"[NOTIFY] ✓ Updated database with response for {notification_id}")

        # ---- Prediction Engine Hook 2: Record outcome on response ----
        # The forecast row written at ask time is the source, so a restart between ask and answer
        # loses nothing. The in-memory result is read only for an ask that predates the ledger.
        # A review card has no forecast row, so there is no outcome to record.
        try:
            if is_review_card( submit_result[ "response_options" ] ):
                print( f"[PREDICTION] Review card {notification_id}: no outcome to record" )
                ruling_report = await asyncio.to_thread( _record_review_ruling_sync, notification_id )
                print( f"[PREDICTION] Review card {notification_id}: {ruling_report[ 'rulings_written' ]} ruling(s) recorded, rejected: {ruling_report[ 'rejected' ]}" )
            else:
                from cosa.agents.prediction_engine import get_prediction_engine
                from cosa.agents.utils.agent_notification_dispatcher import answer_source_of
                prediction_engine = get_prediction_engine()
                # Row 1b3202de (F7): the label is the promotion gate's operator test, the same one the proxy reads; a posted answer is never a default
                answer_source     = answer_source_of( SimpleNamespace( default_used=False, answered_by=answered_by ) )

                # FM-7 event-loop offload: record_outcome() does 3-5 GPU
                # embeddings + a LanceDB write; run it away from the event loop so the
                # response path (and /health) can't stall under embedding latency.
                from_ledger = await asyncio.to_thread(
                    prediction_engine.record_outcome_from_ledger, notification_id, response_value, answered_by, submit_result[ "response_options" ], answer_source
                )
                if not from_ledger and notification_id in pending_responses and "prediction_result" in pending_responses[notification_id]:
                    prediction_result = pending_responses[notification_id]["prediction_result"]
                    await asyncio.to_thread(
                        prediction_engine.record_outcome,
                        notification_id   = notification_id,
                        prediction_result = prediction_result,
                        actual_value      = response_value,
                        response_type     = prediction_result.response_type,
                        answered_by       = answered_by,
                        response_options  = submit_result[ "response_options" ],
                        answer_source     = answer_source
                    )
                if from_ledger or notification_id in pending_responses: print( f"[PREDICTION] ✓ Recorded outcome for {notification_id}" )
        except Exception as pred_error:
            print( f"[PREDICTION] ⚠️ Outcome recording error (non-fatal): {pred_error}" )
        # ---- End Prediction Engine Hook 2 ----

        # ---- Context forecast: a card answered with no baseline row gets its terminal state ----
        try:
            from cosa.agents.prediction_engine import context_hint
            if await asyncio.to_thread( context_hint.settle_unfinished, get_db, notification_id ):
                print( f"[CONTEXT-FORECAST] {notification_id}: answered with no baseline row, stored a terminal forecast row (the reason is in its abstention_reason)" )
        except Exception as settle_error:
            print( f"[CONTEXT-FORECAST] ⚠️ Settle error (non-fatal): {settle_error}" )

        # ---- Principle learner: queue the silent extractor, then the sweep, for this answer ----
        try:
            queued = await asyncio.to_thread( _enqueue_extractor_sync, notification_id, submit_result )
            print( f"[PRINCIPLE-LEARNER] {notification_id}: {queued[ 'reason' ]}" )
        except Exception as enqueue_error:
            print( f"[PRINCIPLE-LEARNER] ⚠️ Extractor enqueue error (non-fatal): {enqueue_error}" )

        # ---- Meaning labeller: label this answer on its own thread, silent while its switch is off ----
        try:
            from cosa.agents.answer_meaning.on_store import record_after_answer
            if ( await asyncio.to_thread( record_after_answer, notification_id, get_db ) )[ "queued" ]:
                print( f"[MEANING] {notification_id}: queued" )
        except Exception as meaning_error:
            print( f"[MEANING] ⚠️ Labelling enqueue error (non-fatal): {meaning_error}" )

        # ---- Approved-job door: a yes on an approved_job card starts its job on its own thread ----
        try:
            from cosa.rest.approved_jobs import start_after_answer
            started = start_after_answer( notification_id, submit_result.get( "card_kind" ) )
            if started[ "queued" ]: print( f"[APPROVED-JOBS] {notification_id}: start queued" )
        except Exception as start_error:
            print( f"[APPROVED-JOBS] ⚠️ Start hook error for card {notification_id} (non-fatal): {start_error}" )

        # Task 2: Signal waiting SSE stream (if it exists)
        live_waiter = notification_id in pending_responses
        if live_waiter:
            pending_responses[notification_id]["response_data"] = response_value
            pending_responses[notification_id][ANSWERED_BY_KEY] = answered_by   # before the wake, so the frame carries it
            pending_responses[notification_id]["event"].set()  # Wake up SSE stream!
            # 🔴 SETTER (a) MOVED TO THE GENERATOR — option B, row 97ff4426, Mr. Radio's
            # ruling 2026-09-05. This branch used to stamp `answer_delivered_at` right
            # here, justified as "the asking coroutine WILL consume the value — a
            # genuine receipt." WILL IS FUTURE TENSE: setting an event is a PREDICTION
            # that the stream will resume, not evidence that it did.
            #
            # WHAT THE FIELD MEANS, from its ONE reader — the owed predicate
            # (`responded_at IS NOT NULL AND answer_delivered_at IS NULL`), whose whole
            # job is deciding whether catch-up hands the answer back: it means THE
            # ANSWER REACHED THE TRANSPORT, STOP HANDING IT BACK. Not "this ask is
            # finished", and NOT "the asking seat has it".
            #
            # ⚠️ RETRACTION, 2026-09-05, Mr. Radio's correction. This comment shipped in
            # 40b3fc59 reading "it means THE ASKING SEAT HAS IT, STOP HANDING IT BACK",
            # and that OVERCLAIMS BY ONE LAYER. What post-yield execution proves is that
            # the SERVER-SIDE consumer of this generator asked for the next item — the
            # frame left the generator into the transport. It says NOTHING about bytes
            # reaching the remote seat's process; a death between here and there still
            # loses the answer, and this field will already read as delivered.
            # ⇒ So the mark is a WEAKER receipt than 40b3fc59 claimed: strong enough to
            # stop catch-up re-handing an answer the transport accepted, never proof of
            # delivery. It is still strictly better than stamping on the wake, which is
            # what the relocation was for.
            #
            # Rio measured the fact that decides the location: post-yield code runs when
            # the consumer DRAINS the stream, and does NOT run when it breaks early
            # (GeneratorExit is raised at the yield). So a stamp after the yield fires
            # exactly when the frame was taken, and a client that walked away leaves the
            # answer OWED — which is what the hand-back is for.
            #
            # NOT the generator's `finally`: that runs on all three paths - drained,
            # timed out, and walked away - so it would stamp the one case that still
            # needs re-delivery. See the stamp beside the `responded` yield below.
            print(f"[NOTIFY] Signaled SSE stream for {notification_id} (mark deferred to the stream)")
        else:
            # No live SSE waiter here — the answer stays owed (answer_delivered_at
            # NULL) unless the listener frame below is confirmed. The row being owed
            # is what §4.4's catch-up re-delivers; the mark is NEVER set on a send.
            #
            # 🔴 OPTION D (row 97ff4426, Mr. Radio's ruling 2026-09-05): this line used
            # to read "No SSE stream waiting for <id> (may have already completed)" at
            # INFO. THAT PARENTHESIS REASSURED THE READER AT THE EXACT MOMENT A HUMAN'S
            # ANSWER LANDED WITH NOBODY WAITING FOR IT. Two different defects arrive
            # here and both were silent: an ask whose window closed before the human
            # clicked (measured: notification 6f59eb0a, answered 119s after expiry),
            # and an asking client that went away while its ask was still live. The
            # human has spent attention either way and the asking seat does not have
            # the answer. Make it AUDIBLE at the point of loss — recovery is a
            # separate question and is NOT what this line is for.
            print(
                f"[NOTIFY] ⚠️ ANSWER LANDED WITH NO ONE WAITING for {notification_id} "
                f"(asking session {asker_hash8 or 'unknown'}) — a human answered and the "
                f"asking client was not there to receive it; row left owed for catch-up"
            )

        # Task 7: Broadcast WebSocket event (notification_responded).
        # Phase C migration (2026-04-27): use the canonical dispatch helper
        # so CC listeners on the same job_id also receive the response event
        # (they couldn't before — emit_to_user only reached the email-resolved
        # recipient_id, missing the listener registered under a shared
        # service-account user_id).
        try:
            # The asking session's #hash8 routes the event to its listener socket when the ask
            # carried no job_id. The listener also reads job_id from the frame itself, so an
            # answer nobody waits for must carry it. A waiting ask has its own stream, so its
            # frame carries none and the listener stays quiet.
            late = { } if live_waiter else {
                "job_id"       : notification_job_id or asker_hash8,
                "question"     : submit_result.get( "question" ),
                "responded_at" : datetime.now( timezone.utc ).isoformat(),
            }
            ws_manager.emit_to_user_or_listener_sync(
                user_id = recipient_id,
                job_id  = notification_job_id or asker_hash8,
                event   = "notification_responded",
                data    = {
                    "notification_id"  : notification_id,
                    "response_value"   : response_value,
                    "timestamp"        : datetime.now( timezone.utc ).isoformat(),
                    "time_display"     : get_formatted_time_display(),
                    "date_display"     : get_formatted_date_display(),
                    **late
                }
            )
            print(f"[NOTIFY] ✓ Broadcast notification_responded event for {notification_id}")
        except Exception as e:
            print(f"[NOTIFY] ⚠️ Failed to broadcast WebSocket event: {e}")

        return {
            "status"           : "success",
            "message"          : f"Response recorded for notification {notification_id}",
            "notification_id"  : notification_id,
            "response_value"   : response_value,
            "answered_by"      : answered_by,
            "timestamp"        : datetime.now( timezone.utc ).isoformat(),
            "time_display"     : get_formatted_time_display(),
            "date_display"     : get_formatted_date_display()
        }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[NOTIFY] ❌ Response submission error: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Response submission failed: {str(e)}")

def _project_undelivered_notification( n ) -> dict:
    """Project a Notification ORM row to a JSON-safe dict for the undelivered inbox (lever D)."""
    return {
        "id"         : str( n.id ),
        "sender_id"  : n.sender_id,
        "title"      : n.title,
        "message"    : n.message,
        "abstract"   : n.abstract,
        "type"       : n.type,
        "priority"   : n.priority,
        "state"      : n.state,
        "job_id"     : n.job_id,
        "payload"    : n.payload,
        "created_at" : n.created_at.isoformat() if n.created_at else None,
    }


# NOTE: this static route MUST be registered BEFORE "/notifications/{user_id}" so
# FastAPI does not capture "undelivered" as a {user_id} path parameter.
def _undelivered_max_age_hours() -> int:
    """
    Resolve the undelivered-drain age cap, in hours, from config.

    The durable-outbox drain must not replay stale rows on reconnect. The cap bounds how far
    back the pull-able inbox reaches. It is runtime-tunable through the INI key.

    Ensures:
        - returns the configured int cap (default 24 hours)

    """
    import lupin_app.main as main_module
    return main_module.config_mgr.get( "notification undelivered max age hours", default=24, return_type="int" )

@router.get(
    "/notifications/undelivered",
    summary     = "Get undelivered (missed) notifications",
    description = "Pull-able AFK inbox (messaging-coordination plane, lever D): the authenticated user's notifications that never reached them (state created/queued) — what they missed while offline."
)
async def get_undelivered_notifications(
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)],
    limit: int = Query(100, description="Maximum undelivered notifications to return")
):
    """
    Pull the authenticated user's undelivered (missed-while-offline) notifications.

    Requires:
        - a valid API key or Bearer JWT (authenticated_user_id is the recipient's system UUID)

    Ensures:
        - returns notifications in state 'created'/'queued' (never delivered), oldest-first
        - shape: { status, undelivered_count, notifications, timestamp }

    Raises:
        - HTTPException 400 if authenticated_user_id is not a valid UUID
        - HTTPException 500 on query failure
    """
    try:
        recipient_uuid = uuid.UUID( authenticated_user_id )
    except ( ValueError, AttributeError, TypeError ):
        raise HTTPException( status_code=400, detail="authenticated user id is not a valid UUID" )

    try:
        max_age_hours = _undelivered_max_age_hours()

        def _fetch_undelivered_sync():
            # Lever B (surgical pass 2): blocking DB read off the event loop —
            # this pull-inbox fires per session-return across the whole fleet.
            with get_db() as session:
                repo  = NotificationRepository( session )
                items = repo.get_undelivered_for_recipient( recipient_uuid, limit=limit, max_age_hours=max_age_hours )
                return [ _project_undelivered_notification( n ) for n in items ]

        notifications = await asyncio.to_thread( _fetch_undelivered_sync )
        return {
            "status"            : "success",
            "undelivered_count" : len( notifications ),
            "notifications"     : notifications,
            "timestamp"         : get_local_timestamp()
        }
    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting undelivered for {authenticated_user_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to get undelivered notifications: {str( e )}" )


def _project_awaiting_response( n, now ) -> Optional[dict]:
    """
    Project a waiting response card to a live push's shape, or None when it has run out.

    Requires:
        - n is a Notification row with response_requested true
        - now is a timezone-aware datetime

    Ensures:
        - returns None for a row whose expires_at is not after now
        - timeout_seconds is the whole seconds left to the row's expiry, rounded up, so a page restarts its countdown where the server's clock stands
        - a row with no expires_at keeps its own timeout_seconds
        - suppress_ding is true, since a card the user was never told about must not ring on page load
        - the caller adds voice_persona, which needs the session bridge
    """
    if n.expires_at is not None:
        left = ( n.expires_at - now ).total_seconds()
        if left <= 0: return None
        timeout_seconds = math.ceil( left )
    else:
        timeout_seconds = n.timeout_seconds
    return {
        "id"                 : str( n.id ),
        "sender_id"          : n.sender_id,
        "sender_persona"     : n.sender_persona,
        "sender_icon"        : n.sender_icon,
        "title"              : n.title,
        "message"            : n.message,
        "abstract"           : n.abstract,
        "type"               : n.type,
        "priority"           : n.priority,
        "job_id"             : n.job_id,
        "payload"            : n.payload,
        "state"              : n.state,
        "response_requested" : True,
        "response_type"      : n.response_type,
        "response_default"   : n.response_default,
        "response_options"   : n.response_options,
        "timeout_seconds"    : timeout_seconds,
        "suppress_ding"      : True,
        "created_at"         : n.created_at.isoformat() if n.created_at else None,
    }


@router.get(
    "/notifications/awaiting-response",
    summary     = "Get the response cards still waiting for an answer",
    description = "The authenticated user's response-required notifications that are neither answered nor expired, oldest first, in the shape a live push carries. A page that opens after a card was filed draws its Yes/No from this."
)
async def get_awaiting_response_notifications(
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)]
):
    """
    Pull the authenticated user's response cards that still wait for an answer.

    Requires:
        - a valid API key or Bearer JWT (authenticated_user_id is the recipient's system UUID)

    Ensures:
        - returns rows the repository calls pending, minus soft-hidden rows and rows past their expiry
        - shape: { status, awaiting_count, notifications, timestamp }
        - a pure read: nothing is marked delivered or answered

    Raises:
        - HTTPException 400 if authenticated_user_id is not a valid UUID
        - HTTPException 500 on query failure
    """
    try:
        recipient_uuid = uuid.UUID( authenticated_user_id )
    except ( ValueError, AttributeError, TypeError ):
        raise HTTPException( status_code=400, detail="authenticated user id is not a valid UUID" )

    try:
        def _fetch_awaiting_sync():
            with get_db() as session:
                repo = NotificationRepository( session )
                now  = datetime.now( timezone.utc )
                awaiting = []
                for n in repo.get_pending_for_recipient( recipient_uuid ):
                    row = None if n.is_hidden else _project_awaiting_response( n, now )
                    if row is None: continue
                    # A live push carries the sender's persona under this key; the cards read it for their badge.
                    row[ "voice_persona" ] = _voice_persona_for_sender_id( n.sender_id )
                    awaiting.append( row )
                return awaiting

        notifications = await asyncio.to_thread( _fetch_awaiting_sync )
        return {
            "status"         : "success",
            "awaiting_count" : len( notifications ),
            "notifications"  : notifications,
            "timestamp"      : get_local_timestamp()
        }
    except Exception as e:
        print( f"[NOTIFY] Error getting awaiting-response for {authenticated_user_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to get awaiting-response notifications: {str( e )}" )


def _project_owed_answer( n, requesting_session_hash8=None ):
    """
    Project an owed-answer Notification row to the replayed-answer envelope.

    Requires:
        - n is an owed Notification row (responded, not yet handed back)

    Ensures:
        - `question` is the original ask text; `response_value` is the human's answer
        - `from_earlier_session` is True iff the asking session differs from the
          requesting one (delivered, but flagged as an earlier session's)

    Every replayed answer carries its original question text and its responded_at. A bare
    answer with no question attached is worse than nothing, because the model would bind it
    to whatever it is doing now.

    """
    asker_hash8 = n.sender_id.split( "#", 1 )[ 1 ].strip() if n.sender_id and "#" in n.sender_id else None
    from_earlier_session = bool( requesting_session_hash8 and asker_hash8 and asker_hash8 != requesting_session_hash8 )
    return {
        "id"                   : str( n.id ),
        "sender_id"            : n.sender_id,
        "sender_persona"       : n.sender_persona,
        "session_hash8"        : asker_hash8,
        "question"             : n.message,
        "title"                : n.title,
        "abstract"             : n.abstract,
        "response_value"       : n.response_value,
        "responded_at"         : n.responded_at.isoformat() if n.responded_at else None,
        "created_at"           : n.created_at.isoformat() if n.created_at else None,
        "job_id"               : n.job_id,
        "from_earlier_session" : from_earlier_session,
    }


@router.get(
    "/notifications/answers-owed",
    summary     = "Get answers owed to a persona (late-answer handback pull inbox)",
    description = "Persona-keyed pull inbox (§4.4): answered asks not yet handed back to the session that asked. Retrieval matches sender_persona ALONE (ruling 6); session_hash8 sets the earlier-session flag but NEVER filters. Serving does NOT mark delivered — that is the companion /ack (ack-on-consume)."
)
async def get_answers_owed(
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)],
    persona: str = Query(..., description="The persona whose owed answers to pull (retrieval key — ruling 6, matched alone)."),
    session_hash8: Optional[str] = Query(None, description="Requesting session's 8-char hash. Sets the earlier-session flag on each envelope; NEVER filters (ruling 6)."),
    since: Optional[str] = Query(None, description="ISO responded_at cursor — only answers responded AFTER it. Cursor advances on responded_at, not created_at."),
    limit: int = Query(100, description="Maximum owed answers to return.")
):
    """
    Pull the answers owed to `persona`, meaning answered asks not yet handed back.

    Requires:
        - a valid API key or Bearer JWT (X-API-Key lane resolves the human owner —
          the row's recipient_id; not the listener's ambient service-account id.
          A negative-control test proves this on real credentials)
        - persona is a non-empty retrieval key

    Ensures:
        - returns owed envelopes (question + answer + responded_at + flag), oldest
          answer first (ordered/cursored on responded_at)
        - serving does not set answer_delivered_at — only /ack does (ack-on-consume)

    Raises:
        - HTTPException 500 on query failure

    The endpoint is authenticated, not authorized. This is a ruled design choice. It checks that the caller holds a
    valid credential. It does not check that the credential belongs to `persona`. Any valid key
    can pull any persona's owed answers.

    This is one property read two ways. `persona` is matched alone, so a returning session can
    pull what accumulated in its absence. The caller's own identity is never a parameter of the
    query. That makes the service-account lane failure unexpressible and not merely unused. It
    is also why the endpoint cannot tell one caller's request from another's.

    The trust boundary: every credential here belongs to a session in this fleet. If that stops
    being true, because of an outside integration, a shared key or a key that outlives its seat,
    this becomes a real hole. Closing it means binding keys to personas, which they are not today.

    """
    try:
        max_age_hours = _undelivered_max_age_hours()
        since_dt = None
        if since:
            try:
                since_dt = datetime.fromisoformat( since )
            except ValueError:
                raise HTTPException( status_code=400, detail="`since` must be an ISO-8601 timestamp" )

        def _fetch_owed_sync():
            # Lever B: blocking DB read off the event loop — fires per session-return.
            with get_db() as session:
                repo  = NotificationRepository( session )
                items = repo.get_answers_owed_for_persona(
                    persona, limit=limit, max_age_hours=max_age_hours, since=since_dt
                )
                return [ _project_owed_answer( n, requesting_session_hash8=session_hash8 ) for n in items ]

        answers = await asyncio.to_thread( _fetch_owed_sync )
        return {
            "status"      : "success",
            "owed_count"  : len( answers ),
            "answers"     : answers,
            "timestamp"   : get_local_timestamp()
        }
    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting answers-owed for persona {persona!r}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to get answers owed: {str( e )}" )


@router.post(
    "/notifications/answers-owed/ack",
    summary     = "Ack a handed-back answer (mark delivered)",
    description = "Setter (b)/(c) of the §4.3 receipt-gated contract: stamp answer_delivered_at for a notification the client has CONSUMED. Ack on consume, never on serve — a dropped serve response must leave the answer owed. The row is never deleted (ruling 2)."
)
async def ack_answer_owed(
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)],
    request_body: Dict[str, Any] = Body(..., description="Request body with notification_id")
):
    """
    Ack an owed answer as consumed, the pull and re-attach receipt.

    Requires:
        - a valid API key or Bearer JWT
        - request_body.notification_id is a valid UUID string

    Ensures:
        - answer_delivered_at is stamped so catch-up will not re-surface the row
        - the row is not deleted

    Raises:
        - HTTPException 422 if notification_id is missing
        - HTTPException 404 if the notification does not exist
        - HTTPException 500 on update failure

    """
    notification_id = request_body.get( "notification_id" )
    if not notification_id:
        raise HTTPException( status_code=422, detail="notification_id is required in request body" )
    try:
        def _ack_sync():
            with get_db() as session:
                repo   = NotificationRepository( session )
                marked = repo.mark_answer_delivered( uuid.UUID( notification_id ) )
                return marked is not None

        found = await asyncio.to_thread( _ack_sync )
        if not found:
            raise HTTPException( status_code=404, detail=f"Notification {notification_id} not found" )
        return {
            "status"          : "success",
            "notification_id" : notification_id,
            "timestamp"       : get_local_timestamp()
        }
    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error acking answer {notification_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to ack answer: {str( e )}" )


@router.get(
    "/notifications/response/{notification_id}",
    summary     = "Read one notification's response state (re-attach poll target)",
    description = "PURE READ (§4.5 E-b) of {state, response_value, responded_at} for one notification. The MCP re-attach poll reads this after its SSE stream dies to learn whether the human answered. **No ack** — serving does NOT set answer_delivered_at; the ack is the explicit companion POST /answers-owed/ack. Registered BEFORE /notifications/{user_id} so the static path is not captured as a {user_id}."
)
async def get_notification_response(
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)],
    notification_id: str
):
    """
    Read one notification's response state, the re-attach poll target.

    Requires:
        - a valid API key or Bearer JWT
        - notification_id is a UUID string

    Ensures:
        - returns { state, response_value, responded_at } (responded_at ISO or None)
        - pure read: never sets answer_delivered_at (serving is not a receipt); the
          caller decides landed-ness on `responded_at IS NOT NULL` and acks separately
        - 404 when the notification does not exist

    Raises:
        - HTTPException 404 if the notification does not exist
        - HTTPException 500 on read failure

    """
    try:
        def _fetch_response_sync():
            with get_db() as session:
                repo = NotificationRepository( session )
                n    = repo.get_by_id( uuid.UUID( notification_id ) )
                if n is None:
                    return None
                return {
                    "state"          : n.state,
                    "response_value" : n.response_value,
                    "responded_at"   : n.responded_at.isoformat() if n.responded_at else None,
                }

        result = await asyncio.to_thread( _fetch_response_sync )
        if result is None:
            raise HTTPException( status_code=404, detail=f"Notification {notification_id} not found" )
        return {
            "status"          : "success",
            "notification_id" : notification_id,
            **result,
            "timestamp"       : get_local_timestamp()
        }
    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error reading response for {notification_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to read notification response: {str( e )}" )


@router.post(
    "/notifications/undelivered/dismiss",
    summary     = "Dismiss (reset) undelivered notifications",
    description = "Reset the 'N missed while away' badge: soft-dismiss (is_hidden=True) the authenticated user's undelivered notifications (state created/queued). State is preserved (audit trail); the badge and pull-able inbox both drop to zero."
)
async def dismiss_undelivered_notifications(
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)]
):
    """
    Soft-dismiss the authenticated user's undelivered (missed-while-offline) notifications.

    Backs the reset button beside the "N missed while away" indicator. It sets is_hidden=True
    on every row the badge counts, mirroring the count query's 24h age cap, so the badge zeroes.
    Notification state is untouched, so the audit trail survives. Flipping is_hidden back reverses it.

    Requires:
        - a valid API key or Bearer JWT (authenticated_user_id is the recipient's system UUID)

    Ensures:
        - soft-dismisses rows in state 'created'/'queued' within the configured age cap
        - shape: { status, dismissed_count, undelivered_count, timestamp }
        - undelivered_count is the post-dismiss count (0 on success)

    Raises:
        - HTTPException 400 if authenticated_user_id is not a valid UUID
        - HTTPException 500 on update failure

    """
    try:
        recipient_uuid = uuid.UUID( authenticated_user_id )
    except ( ValueError, AttributeError, TypeError ):
        raise HTTPException( status_code=400, detail="authenticated user id is not a valid UUID" )

    try:
        max_age_hours = _undelivered_max_age_hours()

        def _dismiss_undelivered_sync():
            # Lever B (surgical pass 2): blocking DB update off the event loop.
            with get_db() as session:
                repo            = NotificationRepository( session )
                dismissed_count = repo.dismiss_undelivered_for_recipient( recipient_uuid, max_age_hours=max_age_hours )
                remaining       = repo.count_undelivered_for_recipient( recipient_uuid, max_age_hours=max_age_hours )
                return ( dismissed_count, remaining )

        dismissed_count, remaining = await asyncio.to_thread( _dismiss_undelivered_sync )
        print( f"[NOTIFY] Dismissed {dismissed_count} undelivered notification(s) for {authenticated_user_id}" )
        return {
            "status"            : "success",
            "dismissed_count"   : dismissed_count,
            "undelivered_count" : remaining,
            "timestamp"         : get_local_timestamp()
        }
    except Exception as e:
        print( f"[NOTIFY] Error dismissing undelivered for {authenticated_user_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to dismiss undelivered notifications: {str( e )}" )


class PredictionVoteRequest( BaseModel ):
    """
    Body for POST /api/notify/prediction-vote/{notification_id}.

    The client supplies the hint context it is voting on. `question` and `response_type`
    are optional. The endpoint resolves them from the persisted notification when the client
    omits them, because notification.message is persisted. The prediction hint's
    predicted_value is not persisted, so the client must supply predicted_value.

    """
    vote            : Literal[ "up", "down" ]
    predicted_value : Any = None
    question        : Optional[ str ] = None
    category        : Optional[ str ] = None
    response_type   : Optional[ str ] = None


@router.post(
    "/notify/prediction-vote/{notification_id}",
    summary     = "Vote on a prediction hint (thumbs up/down → training signal)",
    description = "Record the user's 👍/👎 on a prediction hint. up→approved (reinforce in future CBR retrieval), down→rejected (negative vote — steer away). Writes one human-confirmed organic case into the prediction CBR store; idempotent per notification (re-vote flips state in place)."
)
async def vote_on_prediction_hint(
    notification_id: str,
    body: PredictionVoteRequest,
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)]
):
    """
    Record a thumbs up/down vote on a prediction hint as human-confirmed training signal.

    Requires:
        - a valid API key or Bearer JWT
        - body.vote in {"up","down"}, body.question non-empty (Pydantic-validated → 422)

    Ensures:
        - writes/updates exactly one organic CBR case (approved on up / rejected on down)
        - idempotent: a re-vote on the same notification flips the case state in place
        - shape: { status, notification_id, vote, ratification_state, updated, timestamp }

    Raises:
        - HTTPException 422 if record_hint_vote rejects the vote value
        - HTTPException 500 on record failure
    """
    # Resolve question + response_type authoritatively from the persisted notification when
    # the client omits them (notification.message is persisted; predicted_value is not).
    question      = ( body.question or "" ).strip()
    response_type = body.response_type
    try:
        notif_uuid = uuid.UUID( notification_id )
        with get_db() as session:
            notif = NotificationRepository( session ).get_by_id( notif_uuid )
            if notif is not None:
                if not question:      question      = ( notif.message or "" ).strip()
                if not response_type: response_type = notif.response_type
    except ( ValueError, AttributeError, TypeError ):
        pass  # non-UUID id or lookup failure → fall back to whatever the client supplied

    if not question:
        raise HTTPException( status_code=422, detail="could not resolve a question for this notification (none supplied and notification not found)" )
    if body.predicted_value is None:
        raise HTTPException( status_code=422, detail="predicted_value is required to record a prediction vote" )

    try:
        from cosa.agents.prediction_engine import get_prediction_engine
        engine = get_prediction_engine()
        # FM-7 event-loop offload: record_hint_vote() may generate an embedding
        # + write to LanceDB; run it OFF the event loop so the vote path (and
        # /health) can't stall under embedding/store latency.
        result = await asyncio.to_thread(
            engine.record_hint_vote,
            notification_id = notification_id,
            question        = question,
            predicted_value = body.predicted_value,
            category        = body.category,
            response_type   = response_type,
            vote            = body.vote,
        )
        print( f"[NOTIFY] Prediction-hint vote '{body.vote}' for {notification_id} -> {result.get( 'ratification_state' )}" )
        return {
            "status"             : "success",
            "notification_id"    : notification_id,
            "vote"               : body.vote,
            "ratification_state" : result.get( "ratification_state" ),
            "updated"            : result.get( "updated", False ),
            "timestamp"          : get_local_timestamp()
        }
    except ValueError as e:
        raise HTTPException( status_code=422, detail=str( e ) )
    except Exception as e:
        print( f"[NOTIFY] Prediction-hint vote error for {notification_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to record prediction vote: {str( e )}" )


class PredictionSeenRequest( BaseModel ):
    """
    Body for POST /api/notify/prediction-seen/{notification_id}.

    Each flag reports one client event. The server stamps the time, never the client.

    draft_at_reveal is optional. It holds the answer controls' state when the fold opened, shaped like a
    stored answer ( { "value": ... } ). Absent, the call behaves as it did before.

    """

    rendered        : bool = False
    fold_opened     : bool = False
    draft_at_reveal : Optional[dict] = None

    @field_validator( "draft_at_reveal" )
    @classmethod
    def _draft_has_a_value_and_is_small( cls, draft ):
        """
        Refuse a draft that is not shaped like a stored answer.

        Requires:
            - draft is None or a JSON object

        Ensures:
            - returns draft unchanged when it is None, or holds a "value" key and is at most 4096 characters as JSON
            - otherwise raises ValueError, which the route answers as 422

        Raises:
            - ValueError if the object has no "value" key or is over 4096 characters as JSON
        """
        if draft is None: return draft
        if "value" not in draft: raise ValueError( "draft_at_reveal needs a \"value\" key" )
        if len( json.dumps( draft ) ) > 4096: raise ValueError( "draft_at_reveal is over 4096 characters" )
        return draft


@router.post(
    "/notify/prediction-seen/{notification_id}",
    summary     = "Record that a prediction hint was rendered and/or its fold opened",
    description = "Stores the first rendered time, the first fold-open time and the optional draft answer at reveal on the notification's forecast row. A later call never overwrites a stored value; a value never reported stays null."
)
async def record_prediction_seen(
    notification_id: str,
    body: PredictionSeenRequest,
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)]
):
    """
    Record the first rendered and first fold-open times of a prediction hint.

    Requires:
        - a valid API key or Bearer JWT
        - notification_id is a UUID

    Ensures:
        - stores each reported time, and the draft answer if sent, once, on the first call that reports it
        - shape: { status, notification_id, rendered_recorded, fold_opened_recorded, draft_recorded, timestamp }

    Raises:
        - HTTPException 422 if notification_id is not a UUID
        - HTTPException 404 if no forecast row exists for the notification
        - HTTPException 500 on record failure
    """
    try:
        uuid.UUID( notification_id )
    except ValueError:
        raise HTTPException( status_code=422, detail=f"notification_id is not a UUID: {notification_id}" )

    from ..db.repositories.prediction_log_repository import PredictionLogRepository
    try:
        with get_db() as session:
            recorded = PredictionLogRepository( session ).record_seen(
                notification_id, rendered=body.rendered, fold_opened=body.fold_opened,
                draft_at_reveal=body.draft_at_reveal )
    except Exception as e:
        print( f"[NOTIFY] Prediction-seen error for {notification_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to record prediction seen: {str( e )}" )

    if recorded is None:
        raise HTTPException( status_code=404, detail=f"no forecast row for notification {notification_id}" )

    return {
        "status"               : "success",
        "notification_id"      : notification_id,
        "rendered_recorded"    : recorded[ "rendered_recorded" ],
        "fold_opened_recorded" : recorded[ "fold_opened_recorded" ],
        "draft_recorded"       : recorded[ "draft_recorded" ],
        "timestamp"            : get_local_timestamp()
    }


@router.get(
    "/notify/prediction-hint/{notification_id}",
    summary     = "Read the card's current context forecast payload",
    description = "The late-forecast fetch: a fold opened after the prediction_hint_updated event reads the card's current payload here. States are forecasting, ready, unavailable and forecast_timed_out. With the display switch off the payload is null."
)
async def get_prediction_hint(
    notification_id: str,
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)]
):
    """
    Read the card's context forecast payload.

    Requires:
        - a valid API key or Bearer JWT
        - notification_id is a UUID

    Ensures:
        - returns { status, notification_id, context_forecast, timestamp }
        - context_forecast is context_hint.payload_for's answer for the card, or None while the display switch is off
        - a card with no baseline row reads forecasting, and forecast_timed_out once 30 seconds have passed since the ask

    Raises:
        - HTTPException 422 if notification_id is not a UUID
        - HTTPException 404 if the notification does not exist
        - HTTPException 500 on read failure
    """
    try:
        uuid.UUID( notification_id )
    except ValueError:
        raise HTTPException( status_code=422, detail=f"notification_id is not a UUID: {notification_id}" )

    from cosa.agents.prediction_engine import context_baseline, context_hint, get_prediction_engine
    if not context_baseline.context_display_enabled():
        return { "status": "success", "notification_id": notification_id, context_hint.PAYLOAD_KEY: None, "timestamp": get_local_timestamp() }
    try:
        payload = await asyncio.to_thread( context_hint.read_payload, get_db, notification_id, datetime.now( timezone.utc ),
                                           get_prediction_engine().retrieval_metric )
    except Exception as e:
        print( f"[NOTIFY] Prediction-hint error for {notification_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to read prediction hint: {str( e )}" )
    if payload is None:
        raise HTTPException( status_code=404, detail=f"Notification {notification_id} not found" )
    return { "status": "success", "notification_id": notification_id, context_hint.PAYLOAD_KEY: payload, "timestamp": get_local_timestamp() }


def _project_broadcast_ack( n ) -> dict:
    """
    Project one saved `commons_broadcast_ack` row to the per-broadcast read's wire shape.

    The identity fields are lifted out of `payload` and onto the envelope. A consumer
    folding a tally should not have to know that a broadcast_id lives one level down.
    `payload` itself is not echoed, because everything it carries is named here. A second
    copy under a different key is a second thing to keep in step.

    A row whose payload is NULL still projects. Every identity field comes back None instead of
    raising. That row is an old ack or a corrupted write. The honest answer is an ack with no
    attribution, not a 500 on the whole broadcast.

    """
    payload = n.payload or { }
    return {
        "id"            : str( n.id ),
        "broadcast_id"  : payload.get( "broadcast_id" ),
        "session_id"    : payload.get( "session_id" ),
        "persona_name"  : payload.get( "persona_name" ),
        "persona_icon"  : payload.get( "persona_icon" ),
        "persona_color" : payload.get( "persona_color" ),
        "ack_status"    : payload.get( "status" ),
        "body_summary"  : payload.get( "body_summary" ),
        "state"         : n.state,
        "created_at"    : n.created_at.isoformat() if n.created_at else None,
    }


# NOTE: this two-segment route MUST be registered BEFORE "/notifications/{user_id}/next"
# so FastAPI does not capture "broadcast-acks" as a {user_id} path parameter.
@router.get(
    "/notifications/broadcast-acks/{broadcast_id}",
    summary     = "Get the saved acks for one broadcast",
    description = (
        "Rebuild one broadcast's ack tally from the SAVED notification rows — which seats "
        "acked, with what status, and when. One row per acking session, latest ack wins. "
        "Scoped to the authenticated account, which is the broadcast originator. "
        "Reads REGARDLESS of delivery state, so an ack that reached a live socket is still "
        "returned after a reload; this is not the undelivered inbox and does not share its "
        "skip-delivered filter."
    )
)
async def get_broadcast_acks(
    broadcast_id: str,
    authenticated_user_id: Annotated[str, Depends(require_api_key_or_jwt)],
    limit: int = Query(500, description="Maximum ack rows to scan before the latest-per-session fold")
):
    """
    Return the saved acks for `broadcast_id`, scoped to the authenticated caller.

    Requires:
        - a valid API key or Bearer JWT; the caller's system UUID is the scope, and
          there is no user id in the path — a seat cannot read another account's acks

    Ensures:
        - returns one projected ack per acking session, newest first
        - returns 200 with an empty list when nothing acked (an answer, not an absence)
        - never filters on delivery state (the whole reason this endpoint exists)
        - shape: { status, broadcast_id, ack_count, acks, timestamp }

    Raises:
        - HTTPException 400 if authenticated_user_id is not a valid UUID
        - HTTPException 500 on query failure — never a silent empty list, which would
          read to a caller as "nobody acked"

    """
    try:
        recipient_uuid = uuid.UUID( authenticated_user_id )
    except ( ValueError, AttributeError, TypeError ):
        raise HTTPException( status_code=400, detail="authenticated user id is not a valid UUID" )

    try:
        def _fetch_acks_sync():
            # Blocking DB read off the event loop (lever B) — the multiplexer and the
            # legacy panel both hit this on every load and reconnect.
            with get_db() as session:
                repo  = NotificationRepository( session )
                items = repo.get_latest_acks_for_broadcast(
                    recipient_uuid, broadcast_id, limit=limit
                )
                return [ _project_broadcast_ack( n ) for n in items ]

        acks = await asyncio.to_thread( _fetch_acks_sync )
        return {
            "status"       : "success",
            "broadcast_id" : broadcast_id,
            "ack_count"    : len( acks ),
            "acks"         : acks,
            "timestamp"    : get_local_timestamp()
        }
    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error reading acks for broadcast {broadcast_id}: {str( e )}" )
        raise HTTPException( status_code=500, detail=f"Failed to read broadcast acks: {str( e )}" )


@router.get(
    "/notifications/{user_id}",
    summary      = "Get user notifications",
    description  = (
        "Retrieve notifications for a user from the in-memory FIFO queue, with an optional played "
        "filter, priority filter, ordering and count limit. Default order is QUEUE order, where "
        "urgent and high sit at the front; pass sort=oldest for creation order."
    ),
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_user_notifications(
    user_id: str,
    include_played: bool = Query(True, description="Include played notifications"),
    limit: int = Query(50, description="Maximum number of notifications to return"),
    # Annotated, so the Python defaults are real values: a direct call (as the cosa
    # handler tests make) gets None / "queue" rather than an unresolved Query object.
    priorities: Annotated[ Optional[ list[ str ] ], Query(
        description = "Keep only these priorities (urgent, high, medium, low), applied BEFORE the limit. "
                      "Repeat the parameter or comma-separate the values.",
    ) ] = None,
    sort: Annotated[ Literal[ "queue", "oldest" ], Query(
        description = "queue: the queue's order, urgent and high first. oldest: creation time, oldest first.",
    ) ] = "queue",
    notification_queue: NotificationFifoQueue = Depends(get_notification_queue)
):
    """
    Get notifications for a specific user.

    Requires:
        - user_id is a non-empty valid system user ID
        - notification_queue is initialized and accessible
        - include_played is a boolean value
        - limit is a positive integer or None
        - priorities, when given, names only urgent / high / medium / low
        - sort is "queue" or "oldest"

    Ensures:
        - Retrieves the user's notifications, filtered by played state and by
          priorities before the limit is applied — so a page asked for low/medium is
          never filled with urgent/high items it then has to discard
        - Orders them in queue order by default, which puts urgent and high first
          whatever their age; sort=oldest orders by creation time instead
        - Limits results to the specified number if provided
        - Includes metadata about query parameters and results

    Raises:
        - HTTPException 400 for a priority name outside the vocabulary — refused
          rather than silently matching nothing
        - HTTPException 500 for query failures

    Returns:
        dict: User notifications with metadata

    """
    wanted = None
    if priorities is not None:
        wanted  = tuple( p.strip().lower() for value in priorities for p in value.split( "," ) if p.strip() )
        unknown = sorted( set( wanted ) - set( NOTIFICATION_PRIORITIES ) )
        if unknown:
            raise HTTPException(
                status_code = 400,
                detail      = f"Unknown priorities {unknown}; valid: {list( NOTIFICATION_PRIORITIES )}",
            )

    try:
        notifications = notification_queue.get_user_notifications(
            user_id        = user_id,
            include_played = include_played,
            priorities     = wanted,
            oldest_first   = sort == "oldest",
        )

        # Apply limit manually if specified
        if limit and limit < len(notifications):
            notifications = notifications[:limit]

        return {
            "status": "success",
            "user_id": user_id,
            "notification_count": len(notifications),
            "include_played": include_played,
            "limit": limit,
            "priorities": list( wanted ) if wanted is not None else None,
            "sort": sort,
            "notifications": notifications,
            "timestamp": get_local_timestamp()
        }

    except Exception as e:
        print(f"[NOTIFY] Error getting notifications for {user_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to get notifications: {str(e)}")

@router.get(
    "/notifications/{user_id}/next",
    summary      = "Get next notification",
    description  = "Fetch the next unplayed notification for a user without modifying its played state.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_next_notification(
    user_id: str,
    notification_queue: NotificationFifoQueue = Depends(get_notification_queue)
):
    """
    Get the next unplayed notification for a user.
    
    Requires:
        - user_id is a non-empty valid system user ID
        - notification_queue is initialized and accessible
        
    Ensures:
        - Retrieves the next unplayed notification if available
        - Does not modify notification played status
        - Returns appropriate status indicating found/not found
        - Includes timestamp for response tracking
        
    Raises:
        - HTTPException with 500 for query failures
        
    Args:
        user_id: The system user ID (not email)
        
    Returns:
        dict: Next notification or null if none available
    """
    try:
        next_notification = notification_queue.get_next_unplayed(user_id)
        
        if next_notification:
            return {
                "status": "found",
                "user_id": user_id,
                "notification": next_notification,
                "timestamp": get_local_timestamp()
            }
        else:
            return {
                "status": "none_available",
                "user_id": user_id,
                "notification": None,
                "timestamp": get_local_timestamp()
            }
            
    except Exception as e:
        print(f"[NOTIFY] Error getting next notification for {user_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to get next notification: {str(e)}")

@router.post(
    "/notifications/{notification_id}/played",
    summary      = "Mark notification played",
    description  = "Mark a notification as played with timestamp. Persists to the io_tbl database.",
    dependencies = [ Depends( require_api_key_or_jwt ) ]
)
async def mark_notification_played(
    notification_id: str,
    notification_queue: NotificationFifoQueue = Depends(get_notification_queue)
):
    """
    Mark a notification as played.
    
    Requires:
        - notification_id is a non-empty valid notification ID
        - notification_queue is initialized and accessible
        - notification with given ID exists in the queue
        
    Ensures:
        - Updates notification played status with timestamp
        - Persists played status to io_tbl database
        - Returns success confirmation with notification details
        - Raises 404 if notification not found
        
    Raises:
        - HTTPException with 404 if notification not found
        - HTTPException with 500 for update failures
        
    Args:
        notification_id: The unique notification ID
        
    Returns:
        dict: Success status and updated notification info
    """
    try:
        # Lever B (surgical pass 2) — the 2026-06-11 wedge smoking gun: the browser
        # fires this endpoint per TTS playback, and mark_played logs to io_tbl with
        # async_embedding=False — TWO synchronous embedding generations plus a
        # LanceDB write into a fragmenting table, formerly ALL on the event loop
        # (stalls grew with daily fragmentation: the 10:48 → 20:23 worsening).
        # mark_played is safe to run on a worker thread: its WS emit goes
        # through the manager's _sync wrappers, which schedule onto the main
        # loop via asyncio.run_coroutine_threadsafe by design, and the queue's
        # shared structures are guarded by the base FifoQueue RLock.
        success = await asyncio.to_thread( notification_queue.mark_played, notification_id )

        if success:
            return {
                "status": "success",
                "message": f"Notification {notification_id} marked as played",
                "notification_id": notification_id,
                "timestamp": get_local_timestamp()
            }
        else:
            raise HTTPException(status_code=404, detail=f"Notification {notification_id} not found")
            
    except HTTPException:
        raise
    except Exception as e:
        print(f"[NOTIFY] Error marking notification {notification_id} as played: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to mark notification as played: {str(e)}")

@router.delete(
    "/notifications/{notification_id}",
    summary      = "Delete notification",
    description  = "Permanently remove a single notification from the in-memory queue and from the notifications table. Each copy is removed only when the caller is its recipient.",
    dependencies = [ Depends( require_api_key_or_jwt ) ]
)
async def delete_notification(
    notification_id: str,
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
    notification_queue: NotificationFifoQueue = Depends(get_notification_queue)
):
    """
    Delete a notification from the in-memory queue and the database.

    Requires:
        - notification_id is a non-empty notification ID
        - authenticated_user_id is the caller's user id, from the API key or login token
        - notification_queue is initialized and accessible

    Ensures:
        - Removes the notification from the in-memory queue when the queue holds it and it is
          addressed to the caller; an item addressed to another user, or to nobody, is left alone
        - Deletes the stored row when the caller is its recipient; an approval card is hidden instead
        - The database is not asked when notification_id or the caller's id is not a UUID,
          since no stored row can match
        - Returns success when either store held the notification for the caller
        - Raises 404 when neither store held it for the caller, so a stranger learns nothing

    Raises:
        - HTTPException with 404 if notification not found in the queue or the database
        - HTTPException with 500 for deletion failures

    Args:
        notification_id: The unique notification ID

    Returns:
        dict: Success status and deletion info
    """
    try:
        # Owner only, as for the stored row below. The test is the queue's own, the equality
        # get_user_notifications lists by, so what a user can delete is what that user is shown.
        try:
            held = notification_queue.get_by_id_hash( notification_id )
        except KeyError:
            held = None

        in_queue = False
        if held is not None and held.user_id == authenticated_user_id:
            in_queue = notification_queue.delete_by_id_hash( notification_id )

        try:
            stored_id, caller_id = uuid.UUID( notification_id ), uuid.UUID( authenticated_user_id )
        except ( ValueError, AttributeError, TypeError ):
            stored_id = None

        in_database = 0
        if stored_id is not None:
            with get_db() as session:
                in_database = NotificationRepository( session ).delete_one_for_recipient( stored_id, caller_id )

        if in_queue or in_database:
            return {
                "status": "success",
                "message": f"Notification {notification_id} deleted",
                "notification_id": notification_id,
                "timestamp": get_local_timestamp()
            }
        else:
            raise HTTPException(status_code=404, detail=f"Notification {notification_id} not found")

    except HTTPException:
        raise
    except Exception as e:
        print(f"[NOTIFY] Error deleting notification {notification_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to delete notification: {str(e)}")


@router.delete(
    "/notifications/bulk/{user_email}",
    summary      = "Bulk delete notifications",
    description  = "Delete all notifications for a user from PostgreSQL with optional time window filter.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def bulk_delete_notifications(
    user_email: str,
    hours: Optional[int] = Query( None, description="Filter to notifications within N hours (None = all)" ),
    exclude_own_jobs: bool = Query( False, description="Only delete notifications NOT from user's own jobs (admin 'not mine' filter)" )
):
    """
    Bulk delete notifications for a user within the specified time window.

    The "Clear All" button in the Notifications UI uses this endpoint. It deletes all
    notifications matching the current history filter.

    Requires:
        - user_email is a valid registered email address
        - hours is None (delete all) or a positive integer (delete within N hours)

    Ensures:
        - All notifications matching user and time filter are permanently deleted
        - When exclude_own_jobs is True, only deletes notifications not triggered by
          user's own jobs (and not system notifications with NULL job_id)
        - Returns count of deleted notifications

    Raises:
        - HTTPException with 404 if user not found
        - HTTPException with 400 if hours is invalid
        - HTTPException with 500 for deletion failures

    Args:
        user_email: User's email address
        hours: Optional filter - only delete notifications within N hours (None = all)
        exclude_own_jobs: Whether to scope deletion to "not mine" notifications only

    Returns:
        JSON with deleted count and status

    """
    try:
        # Validate hours if provided
        if hours is not None and hours <= 0:
            raise HTTPException(
                status_code = 400,
                detail      = "hours must be a positive integer or null for all notifications"
            )

        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        # Build exclude_job_ids list if "not mine" filter is active
        exclude_job_ids = None
        if exclude_own_jobs:
            from cosa.rest.queue_extensions import user_job_tracker
            user_uid = user_data.get( "uid", "" )
            exclude_job_ids = user_job_tracker.get_jobs_for_user( user_uid )

        with get_db() as session:
            repo = NotificationRepository( session )
            deleted_count = repo.bulk_delete_by_user(
                user_email      = user_email,
                recipient_id    = user_id,
                hours           = hours,
                exclude_job_ids = exclude_job_ids
            )

            filter_desc = f"within {hours} hours" if hours else "all time"
            scope_desc  = " (not-mine only)" if exclude_own_jobs else ""
            print( f"[NOTIFY] Bulk deleted {deleted_count} notifications for {user_email} ({filter_desc}){scope_desc}" )

            return {
                "status"           : "success",
                "user_email"       : user_email,
                "hours_filter"     : hours,
                "exclude_own_jobs" : exclude_own_jobs,
                "deleted_count"    : deleted_count
            }

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error bulk deleting notifications for {user_email}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to bulk delete notifications: {str( e )}"
        )


# =============================================================================
# HISTORY ENDPOINTS (Phase 6 - Sender-Aware Notification System)
# =============================================================================

@router.get(
    "/notifications/senders/{user_email}",
    summary      = "List notification senders",
    description  = "Return all distinct senders who have sent notifications to a user with last activity and count.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_senders_with_activity(
    user_email: str,
    hours: Optional[int] = Query( None, description="Filter to senders active within N hours" )
):
    """
    Get list of senders with recent notification activity for a user.

    Returns sender IDs ordered by most recent activity, with last activity
    timestamp and notification count. Used by frontend for sender card initialization.

    Requires:
        - user_email is a valid registered email address
        - User exists in auth database

    Ensures:
        - Returns list of {sender_id, last_activity, count} sorted by last_activity desc
        - Optional hours filter limits to recent activity
        - Empty list if no notifications found

    Raises:
        - HTTPException with 404 if user not found
        - HTTPException with 500 for query failures

    Args:
        user_email: User's email address
        hours: Optional filter - only include senders active within N hours

    Returns:
        List of sender activity summaries
    """
    try:
        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        with get_db() as session:
            repo = NotificationRepository( session )
            activities = repo.get_sender_last_activities( user_id )

            # Apply hours filter if specified
            if hours is not None:
                cutoff = datetime.now( timezone.utc ) - timedelta( hours=hours )
                activities = [
                    a for a in activities
                    if a["last_activity"] >= cutoff
                ]

            # Convert datetime to ISO string for JSON serialization
            for activity in activities:
                if activity["last_activity"]:
                    activity["last_activity"] = activity["last_activity"].isoformat()

            print( f"[NOTIFY] Returning {len( activities )} senders for {user_email}" )

            return activities

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting senders for {user_email}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to get sender list: {str( e )}"
        )


def _parse_conversation_anchor( anchor: Optional[str] ) -> Optional[datetime]:
    """
    Parse the optional ISO anchor of a conversation window.

    Requires:
        - anchor is an ISO timestamp, with an optional trailing Z, or empty or None

    Ensures:
        - Returns None when anchor is empty or None
        - Otherwise returns the parsed datetime, reading a trailing Z as UTC

    Raises:
        - HTTPException with 400 when the stamp does not parse
    """
    if not anchor:
        return None
    try:
        return datetime.fromisoformat( anchor.replace( 'Z', '+00:00' ) )
    except ValueError:
        raise HTTPException(
            status_code = 400,
            detail      = f"Invalid anchor timestamp format: {anchor}"
        )


def _notification_row( notif, tz ) -> Dict[ str, Any ]:
    """
    Turn one notification into the 19-field dict the conversation endpoints return.

    Requires:
        - notif is a Notification
        - tz is a tzinfo, the configured app zone

    Ensures:
        - Returns the same 19 keys, in the same order, for every notification
        - each time is converted to tz and given as ISO-8601 text, or None when unset
        - created_at and timestamp are the same value; time_display is created_at as "HH:MM TZ" in tz, or None

    Returns:
        The row dict
    """
    def format_ts( dt ):
        return None if dt is None else dt.astimezone( tz ).isoformat()

    return {
        "id"                 : str( notif.id ),
        "sender_id"          : notif.sender_id,
        "message"            : notif.message,
        "title"              : notif.title,
        "type"               : notif.type,
        "priority"           : notif.priority,
        "state"              : notif.state,
        "is_hidden"          : notif.is_hidden,
        "abstract"           : notif.abstract,
        "created_at"         : format_ts( notif.created_at ),
        "delivered_at"       : format_ts( notif.delivered_at ),
        "responded_at"       : format_ts( notif.responded_at ),
        "response_requested" : notif.response_requested,
        "response_type"      : notif.response_type,
        "response_value"     : notif.response_value,
        "job_id"             : notif.job_id,
        "progress_group_id"  : notif.progress_group_id,
        "timestamp"          : format_ts( notif.created_at ),
        "time_display"       : None if notif.created_at is None else notif.created_at.astimezone( tz ).strftime( '%H:%M %Z' )
    }


@router.get(
    "/notifications/conversation/{sender_id}/{user_email}",
    summary      = "Get sender conversation",
    description  = "Retrieve time-windowed conversation thread between a specific sender and recipient.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_sender_conversation(
    sender_id: str,
    user_email: str,
    hours: int = Query( 24, description="Window size in hours (default: 24)" ),
    anchor: Optional[str] = Query( None, description="ISO timestamp to anchor window around" )
):
    """
    Get conversation history between a sender and recipient.

    Returns notifications in chronological order (oldest first) for chat-style display.
    Uses activity-anchored window loading - window is relative to anchor timestamp
    (defaults to sender's last activity).

    Requires:
        - sender_id is a valid sender identifier (e.g., claude.code@lupin.deepily.ai)
        - user_email is a valid registered email address
        - User exists in auth database

    Ensures:
        - Returns notifications within [anchor - hours, anchor]
        - Notifications sorted chronologically (oldest first)
        - Each notification includes full details for UI rendering
        - Empty list if no notifications found

    Raises:
        - HTTPException with 404 if user not found
        - HTTPException with 500 for query failures

    Args:
        sender_id: Sender identifier
        user_email: User's email address
        hours: Window size in hours (default: 24)
        anchor: Optional ISO timestamp to anchor window around

    Returns:
        List of notification objects for the conversation
    """
    from cosa.config.configuration_manager import ConfigurationManager

    try:
        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        anchor_dt = _parse_conversation_anchor( anchor )

        # The configured zone, so every time in the rows is serialized the same way
        tz = get_app_zone( ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) )

        with get_db() as session:
            repo = NotificationRepository( session )
            notifications = repo.get_sender_conversation(
                sender_id    = sender_id,
                recipient_id = user_id,
                anchor       = anchor_dt,
                window_hours = hours
            )

            # Convert to dict for JSON serialization
            result = [ _notification_row( notif, tz ) for notif in notifications ]

            print( f"[NOTIFY] Returning {len( result )} notifications for {sender_id} → {user_email}" )

            return result

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting conversation for {sender_id}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to get conversation: {str( e )}"
        )


@router.delete(
    "/notifications/conversation/{sender_id}/{user_email}",
    summary      = "Delete sender conversation",
    description  = "Permanently delete all notifications from a specific sender to a recipient, from the notifications table and from the in-memory queue.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def delete_sender_conversation(
    sender_id: str,
    user_email: str,
    notification_queue: NotificationFifoQueue = Depends( get_notification_queue )
):
    """
    Delete all notifications in a conversation between sender and recipient.

    It lets users delete an entire conversation, meaning all notifications from a specific
    sender, rather than deleting individual notifications.

    Requires:
        - sender_id is a valid sender identifier (e.g., claude.code@lupin.deepily.ai)
        - user_email is a valid registered email address
        - User exists in auth database

    Ensures:
        - All notifications matching sender_id and recipient deleted from the database
        - That sender's notifications to that user are removed from the in-memory queue too,
          once the database delete has succeeded
        - Returns count of deleted notifications, as the database counted them
        - Returns 404 if user not found (not if conversation empty)

    Raises:
        - HTTPException with 404 if user not found
        - HTTPException with 500 for deletion failures

    Args:
        sender_id: Sender identifier
        user_email: User's email address

    Returns:
        JSON with deleted count

    """
    try:
        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        with get_db() as session:
            repo = NotificationRepository( session )
            deleted_count = repo.delete_by_sender(
                operator_email       = user_email,
                session_recipient_id = _session_account_id( sender_id ),
                sender_id    = sender_id,
                recipient_id = user_id
            )

            print( f"[NOTIFY] Deleted {deleted_count} notifications for {sender_id} → {user_email}" )

        # The list endpoint reads the queue, so the conversation has to leave it as well.
        for item in notification_queue.get_user_notifications( str( user_id ) ):
            if item.sender_id == sender_id: notification_queue.delete_by_id_hash( item.id_hash )

        return {
            "status"        : "success",
            "sender_id"     : sender_id,
            "user_email"    : user_email,
            "deleted_count" : deleted_count
        }

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error deleting conversation for {sender_id}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to delete conversation: {str( e )}"
        )


@router.get(
    "/notifications/conversation-by-date/{sender_id}/{user_email}",
    summary      = "Get conversation by date",
    description  = "Return notifications grouped by date for accordion-style UI rendering.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_sender_conversation_by_date(
    sender_id: str,
    user_email: str,
    hours: int = Query( 168, description="Window size in hours (default: 168 = 7 days)" ),
    anchor: Optional[str] = Query( None, description="ISO timestamp to anchor window around" ),
    include_hidden: bool = Query( False, description="Include hidden/archived notifications" )
):
    """
    Get conversation history grouped by date (ISO format).

    Returns notifications organized by date for accordion-style UI display.
    Each date key contains notifications in chronological order.

    Requires:
        - sender_id is a valid sender identifier (e.g., claude.code@lupin.deepily.ai)
        - user_email is a valid registered email address
        - User exists in auth database

    Ensures:
        - Returns dict of date_string -> list of notifications
        - Date keys are ISO format (YYYY-MM-DD) in user's timezone
        - Notifications within each date sorted chronologically

    Args:
        sender_id: Sender identifier
        user_email: User's email address
        hours: Window size in hours (default: 168 = 7 days)
        anchor: Optional ISO timestamp to anchor window around
        include_hidden: Whether to include hidden/archived notifications

    Returns:
        Dict mapping date strings to notification lists
    """
    from cosa.config.configuration_manager import ConfigurationManager

    try:
        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        anchor_dt = _parse_conversation_anchor( anchor )

        # The configured zone: it groups the rows by day and serializes their times
        tz = get_app_zone( ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) )

        with get_db() as session:
            repo = NotificationRepository( session )
            date_groups = repo.get_sender_conversations_by_date(
                sender_id     = sender_id,
                recipient_id  = user_id,
                anchor        = anchor_dt,
                window_hours  = hours,
                include_hidden = include_hidden,
                timezone_name = tz.key,
                operator_email       = user_email,
                session_recipient_id = _session_account_id( sender_id )
            )

            # Convert to dict for JSON serialization
            result = {}
            for date_key, notifications in date_groups.items():
                result[ date_key ] = []
                for notif in notifications:
                    result[ date_key ].append( _notification_row( notif, tz ) )
                    # A row from anyone but the card's sender is the operator's own message to it. It is
                    # handed back on the card it belongs to, marked so the client draws it as sent.
                    if notif.sender_id != sender_id:
                        result[ date_key ][ -1 ].update( sender_id=sender_id, operator_sent=True, not_delivered=notif.state == "created" )

            total_count = sum( len( v ) for v in result.values() )
            print( f"[NOTIFY] Returning {total_count} notifications in {len( result )} date groups for {sender_id} → {user_email}" )

            return result

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting date-grouped conversation for {sender_id}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to get date-grouped conversation: {str( e )}"
        )


@router.delete(
    "/notifications/date/{sender_id}/{user_email}/{date_string}",
    summary      = "Soft-delete by date",
    description  = "Soft-delete all notifications from a sender on a specific date by setting is_hidden flag.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def soft_delete_by_date( sender_id: str, user_email: str, date_string: str ):
    """
    Soft delete all notifications for a sender on a specific date.

    Sets is_hidden=True for matching notifications instead of permanently deleting.
    This preserves data for analysis while hiding from the UI.

    Requires:
        - sender_id is a valid sender identifier (e.g., claude.code@lupin.deepily.ai)
        - user_email is a valid registered email address
        - date_string is ISO format (YYYY-MM-DD)
        - User exists in auth database

    Ensures:
        - Sets is_hidden=True for all matching notifications
        - Uses configured timezone for date interpretation
        - Returns count of hidden notifications

    Args:
        sender_id: Sender identifier
        user_email: User's email address
        date_string: ISO format date (YYYY-MM-DD)

    Returns:
        JSON with hidden count and status
    """
    from cosa.config.configuration_manager import ConfigurationManager

    try:
        # Validate date format
        try:
            from datetime import date as date_type
            date_type.fromisoformat( date_string )
        except ValueError:
            raise HTTPException(
                status_code = 400,
                detail      = f"Invalid date format: {date_string}. Expected YYYY-MM-DD."
            )

        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        # Get timezone from configuration
        config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        timezone_name = get_app_timezone( config_mgr )

        with get_db() as session:
            repo = NotificationRepository( session )
            hidden_count = repo.soft_delete_by_date(
                operator_email       = user_email,
                session_recipient_id = _session_account_id( sender_id ),
                sender_id     = sender_id,
                recipient_id  = user_id,
                date_string   = date_string,
                timezone_name = timezone_name
            )

            print( f"[NOTIFY] Soft deleted {hidden_count} notifications for {sender_id} on {date_string}" )

            return {
                "status"       : "success",
                "sender_id"    : sender_id,
                "user_email"   : user_email,
                "date"         : date_string,
                "hidden_count" : hidden_count
            }

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error soft deleting notifications for {sender_id} on {date_string}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to soft delete notifications: {str( e )}"
        )


@router.get(
    "/notifications/sender-dates/{sender_id}/{user_email}",
    summary      = "Get sender date summaries",
    description  = "Return lightweight date headers with counts for building accordion UI.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_sender_date_summaries(
    sender_id: str,
    user_email: str,
    include_hidden: bool = Query( False, description="Include hidden/archived notifications" )
):
    """
    Get date-grouped summaries for a sender with counts.

    Returns a list of dates with notification counts, useful for
    building the date accordion headers without loading full notifications.

    Requires:
        - sender_id is a valid sender identifier (e.g., claude.code@lupin.deepily.ai)
        - user_email is a valid registered email address
        - User exists in auth database

    Ensures:
        - Returns list of date summaries ordered by date descending
        - Each summary includes date, count, and new_count

    Args:
        sender_id: Sender identifier
        user_email: User's email address
        include_hidden: Whether to include hidden notifications in counts

    Returns:
        List of date summary objects
    """
    from cosa.config.configuration_manager import ConfigurationManager

    try:
        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        # Get timezone from configuration
        config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        timezone_name = get_app_timezone( config_mgr )

        with get_db() as session:
            repo = NotificationRepository( session )
            summaries = repo.get_sender_date_summaries(
                sender_id      = sender_id,
                recipient_id   = user_id,
                include_hidden = include_hidden,
                timezone_name  = timezone_name
            )

            print( f"[NOTIFY] Returning {len( summaries )} date summaries for {sender_id} → {user_email}" )

            return summaries

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting date summaries for {sender_id}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to get date summaries: {str( e )}"
        )


@router.get(
    "/notifications/senders-visible/{user_email}",
    summary      = "List visible senders",
    description  = "Enhanced sender list respecting is_hidden flag with unread counts for notification badges.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_visible_senders(
    user_email: str,
    hours: Optional[int] = Query( None, description="Filter to senders with activity within N hours" ),
    include_hidden: bool = Query( False, description="Include hidden notifications in counts" ),
    exclude_own_jobs: bool = Query( False, description="Exclude notifications from user's own jobs (admin 'not mine' filter)" )
):
    """
    Get the list of senders with visible notifications for a user.

    It extends get_senders. It respects the is_hidden flag and includes new_count for
    unread notification badges.

    Requires:
        - user_email is a valid registered email address
        - User exists in auth database

    Ensures:
        - Returns list of sender activity summaries
        - Excludes senders with all notifications hidden (unless include_hidden)
        - When exclude_own_jobs is True, excludes notifications triggered by user's own jobs
          and system notifications (NULL job_id) — only shows "others'" notifications
        - Ordered by last_activity descending (most recent first)
        - Includes new_count for unread badges
        - the event loop stays free while the body runs

    Args:
        user_email: User's email address
        hours: Optional filter for recent activity window
        include_hidden: Whether to include hidden notifications
        exclude_own_jobs: Whether to exclude user's own job notifications (admin filter)

    Returns:
        List of sender activity summaries with counts

    The body runs off the event loop. Every step blocks, both the database query and the
    bridge-file reads, and this server runs one uvicorn worker (main.py `workers=1`). Run inline
    in an `async def`, a long unwindowed call would hold the only event loop. `/health` would
    wait behind it, and every notify, DM and task create in the fleet would stall. The function
    stays `async def` and hands the body to the thread pool. That frees the loop and keeps every
    existing `await get_visible_senders( ... )` caller working unchanged.

    """
    return await run_in_threadpool( _visible_senders_sync, user_email, hours, include_hidden, exclude_own_jobs )


def _stamp_sender_personas( activities ):
    """
    Stamp voice_persona and manager_persona on every activity from one bridge scan.

    Requires:
        - activities is a list of dicts, each with an optional "sender_id"

    Ensures:
        - sets activity["voice_persona"] and activity["manager_persona"] on every item
        - scans the sessions directory at most once, and not at all for an empty list
        - both fields are None when the session_bridge helpers could not be imported
        - manager_persona is None when the voice_persona router could not be imported
        - never raises for a sender whose bridge is missing or malformed

    It does not call `_voice_persona_for_sender_id` or `_manager_persona_for_sender_id` per
    sender. Each of those scans the whole sessions directory, two or three times per sender.
    With thousands of senders and thousands of bridge entries, that cost most of a 50 s call.
    This builds the index once and resolves every sender against it. It uses the same match rule
    (`session_bridge.find_in_bridge_index`) and the same badge shape
    (`voice_persona._manager_badge_for`), so the records are the ones the per-sender helpers produce.

    """
    index_ready = _build_live_bridge_index is not None and _find_in_bridge_index is not None
    index       = _build_live_bridge_index() if ( activities and index_ready ) else []

    for activity in activities:
        sid_suffix = sender_session_suffix( activity.get( "sender_id" ) )
        entry      = _find_in_bridge_index( index, sid_suffix ) if ( sid_suffix and index_ready ) else None
        activity["voice_persona"]   = _voice_persona_from_bridge( entry )
        activity["manager_persona"] = _manager_persona_from_bridge( index, entry )


def _voice_persona_from_bridge( entry ):
    """
    The voice_persona in an indexed bridge, as `_voice_persona_for_sender_id` returns it.

    Ensures:
        - returns None for no entry, or a voice_persona that is missing, empty or not a dict
        - stamps `display_name` when the bridge predates it and the helper is importable
    """
    if entry is None:
        return None
    persona = entry[ 1 ].get( "voice_persona" )
    if not isinstance( persona, dict ) or not persona:
        return None
    if "display_name" not in persona and _display_name_for is not None:
        persona = { **persona, "display_name": _display_name_for( persona.get( "name", "" ) ) }
    return persona


def _manager_persona_from_bridge( index, entry ):
    """
    The manager badge for an indexed bridge, as `_manager_persona_for_sender_id` returns it.

    Ensures:
        - returns None for no entry, a root session (no `spawned_by`), a manager with no
          resolvable persona, or when the badge helper could not be imported
        - resolves the manager against the same index (prefix-tolerant, as get_voice_persona is)
        - never raises

    """
    if entry is None or _manager_badge_for is None:
        return None
    try:
        manager_session_id = entry[ 1 ].get( "spawned_by" )
        if not manager_session_id:
            return None
        manager_entry = _find_in_bridge_index( index, manager_session_id )
        if manager_entry is None:
            return None
        return _manager_badge_for( manager_entry[ 1 ].get( "voice_persona" ) )
    except Exception:
        return None


def _visible_senders_sync( user_email, hours, include_hidden, exclude_own_jobs ):
    """
    The blocking body of `get_visible_senders`, run in the thread pool.

    Requires / Ensures: as `get_visible_senders`.

    Raises:
        - HTTPException 404 when the user is not found
        - HTTPException 500 for any other failure
    """
    try:
        # Look up user to get UUID
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data["id"] ) if isinstance( user_data["id"], str ) else user_data["id"]

        # Build exclude_job_ids list if "not mine" filter is active
        exclude_job_ids = None
        if exclude_own_jobs:
            from cosa.rest.queue_extensions import user_job_tracker
            user_uid = user_data.get( "uid", "" )
            exclude_job_ids = user_job_tracker.get_jobs_for_user( user_uid )

        with get_db() as session:
            repo = NotificationRepository( session )
            activities = repo.get_sender_last_activities_visible(
                recipient_id   = user_id,
                include_hidden = include_hidden,
                exclude_job_ids = exclude_job_ids,
                operator_email  = user_email
            )

            # Apply hours filter if specified
            if hours is not None:
                cutoff = datetime.now( timezone.utc ) - timedelta( hours=hours )
                activities = [
                    a for a in activities
                    if a["last_activity"] >= cutoff
                ]

            # Convert datetime to ISO string for JSON serialization, and stamp
            # the per-session voice persona on each sender so the UI can render
            # the persona badge on first paint after a force-refresh — without
            # this, senderPersonaMap is empty until the first live notification
            # arrives, and the card renders without a badge.
            # See: src/rnd/v0.1.7/2026.04.29-ws-event-cleanup-to-custom-notification-types/01-design.md §10 (Layer B)
            for activity in activities:
                if activity["last_activity"]:
                    activity["last_activity"] = activity["last_activity"].isoformat()
            _stamp_sender_personas( activities )

            filter_label = " (excluding own jobs)" if exclude_own_jobs else ""
            print( f"[NOTIFY] Returning {len( activities )} visible senders for {user_email}{filter_label}" )

            return activities

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting visible senders for {user_email}: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to get visible sender list: {str( e )}"
        )


@router.get(
    "/notifications/active-conversation/{user_email}",
    summary      = "Get active conversation",
    description  = "Return the sender_id of the most recent notification for voice response routing.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_active_conversation(
    user_email: str
):
    """
    Get the currently active conversation (most recent sender) for a user.

    Used for voice response routing - responses go to the most recent sender.
    Supports new session-aware sender_id format: claude.code@project.deepily.ai#session_id

    Requires:
        - user_email is a valid registered email address
        - User exists in auth database

    Ensures:
        - Returns the sender_id of the most recent notification
        - Returns null if no notifications exist

    Args:
        user_email: User's email address

    Returns:
        JSON with active_sender_id and user_email
    """
    try:
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data[ "id" ] ) if isinstance( user_data[ "id" ], str ) else user_data[ "id" ]

        with get_db() as session:
            repo = NotificationRepository( session )
            active_sender = repo.get_active_conversation( user_id )

            print( f"[NOTIFY] Active conversation for {user_email}: {active_sender}" )

            return {
                "active_sender_id" : active_sender,
                "user_email"       : user_email
            }

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting active conversation: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to get active conversation: {str( e )}"
        )


@router.get(
    "/notifications/project-sessions/{project}/{user_email}",
    summary      = "List project sessions",
    description  = "Return all Claude Code sessions for a project with activity counts and active status.",
    dependencies = [ Depends( require_api_key_or_jwt ), Depends( require_path_identity_owner ) ]
)
async def get_project_sessions(
    project: str,
    user_email: str
):
    """
    Get all sessions for a project with activity details.

    Returns session-level breakdown for a project, showing which session
    is currently active (most recent across all projects).
    Supports parsing session_id from sender_id format: claude.code@project.deepily.ai#session_id

    Requires:
        - project is a valid project name (e.g., "lupin")
        - user_email is a valid registered email address

    Ensures:
        - Returns list of session summaries with is_active indicator
        - Sessions ordered by last_activity descending
        - is_active is true for globally most recent sender

    Args:
        project: Project name (e.g., "lupin")
        user_email: User's email address

    Returns:
        List of session summaries: [{ session_id, sender_id, last_activity, count, is_active }]
    """
    try:
        from cosa.rest.user_service import get_user_by_email

        user_data = get_user_by_email( user_email )
        if not user_data:
            raise HTTPException(
                status_code = 404,
                detail      = f"User not found: {user_email}"
            )

        user_id = uuid.UUID( user_data[ "id" ] ) if isinstance( user_data[ "id" ], str ) else user_data[ "id" ]

        with get_db() as session:
            repo = NotificationRepository( session )
            sessions = repo.get_sessions_for_project( user_id, project.lower() )

            # Convert datetime to ISO string for JSON serialization
            for sess in sessions:
                if sess[ "last_activity" ]:
                    sess[ "last_activity" ] = sess[ "last_activity" ].isoformat()

            print( f"[NOTIFY] Returning {len( sessions )} sessions for {project} → {user_email}" )

            return sessions

    except HTTPException:
        raise
    except Exception as e:
        print( f"[NOTIFY] Error getting project sessions: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to get project sessions: {str( e )}"
        )


# =============================================================================
# GIST GENERATION ENDPOINT (Session 57 - Semantic Session Names)
# =============================================================================

@router.post(
    "/notifications/generate-gist",
    summary      = "Generate session gist",
    description  = "Use LLM to generate a concise semantic session name from notification messages.",
    dependencies = [ Depends( require_api_key_or_jwt ) ]
)
async def generate_session_gist(
    request_body: Dict[ str, Any ] = Body( ..., description="Request body with messages and abstracts lists" )
):
    """
    Generate a 3-4 word gist from conversation messages and abstracts.

    It uses the LLM-powered Gister class to summarize session notifications into a name.

    Requires:
        - messages and/or abstracts are lists of strings
        - At least one message or abstract with content

    Ensures:
        - Returns {"gist": "short summary"} with 3-4 words
        - Prioritizes abstracts (first 5) then messages (next 5) for 10 total
        - Returns "Empty session" for empty inputs

    Raises:
        - HTTPException with 500 for gist generation failures

    Args:
        request_body: Dict containing "messages" and optional "abstracts" lists

    Returns:
        dict: {"gist": "short summary"}

    Abstracts are prioritized because they carry richer semantic signal, such as plan details,
    technical context and URLs.

    """
    from cosa.memory.gister import Gister

    try:
        messages  = request_body.get( "messages", [] )
        abstracts = request_body.get( "abstracts", [] )

        if not messages and not abstracts:
            return { "gist": "Empty session" }

        # Combine: prioritize abstracts (stronger signal) then messages
        # Take first 5 abstracts (rich context) + first 5 messages (breadth)
        combined_parts = []
        combined_parts.extend( abstracts[ :5 ] )
        combined_parts.extend( messages[ :5 ] )

        combined = " ".join( combined_parts )

        if not combined.strip():
            return { "gist": "Empty session" }

        print( f"[NOTIFY] Generating session title from {len( messages )} messages + {len( abstracts )} abstracts ({len( combined )} chars)" )
        print( f"[NOTIFY] Combined text preview: {combined[ :200 ]}..." )

        # Use Gister with session title prompt (cache bypassed for this prompt type)
        # The prompt enforces 3-5 words, so no truncation needed
        # FM-7 event-loop offload: get_gist() does a LanceDB cache read +
        # (on miss) a blocking LLM HTTP call; run it OFF the event loop so the
        # gist path (and /health) can't stall under LLM latency.
        gister = Gister( debug=True )
        title = await asyncio.to_thread( gister.get_gist, combined, prompt_key="prompt template for session title" )

        print( f"[NOTIFY] Generated session title: '{title}'" )

        return { "gist": title }

    except Exception as e:
        print( f"[NOTIFY] Error generating gist: {str( e )}" )
        raise HTTPException(
            status_code = 500,
            detail      = f"Failed to generate gist: {str( e )}"
        )


