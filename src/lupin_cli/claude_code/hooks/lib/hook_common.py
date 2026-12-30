#!/usr/bin/env python3
"""
Shared library for all Claude Code hook scripts.

Provides common utilities for reading hook input from stdin and logging payloads.
It also emits JSON responses and sends TTS notifications via lupin_cli.notifications.

Usage from hook scripts:

    import sys
    import os

    sys.path.insert( 0, os.path.join( os.environ.get( "LUPIN_ROOT", "" ), "src" ) )

    from lupin_cli.claude_code.hooks.lib.hook_common import (
        read_hook_input, log_payload, emit_json, send_tts, get_target_email,
        is_tts_enabled, build_progress_group_id
    )
"""
import configparser
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


# ── Constants ─────────────────────────────────────────────────────────────────

# Canonical path resolution via cu.get_project_root() — keeps runtime output
# in io/ directory, consistent with existing io/log/ convention.
import cosa.utils.util as cu
from cosa.config.app_timezone import get_app_timezone
from cosa.config.configuration_manager import ConfigurationManager
from cosa.utils.edt_timestamp import split_leading_stamp
from lupin_cli.claude_code.hooks.lib.sessions_dir import sessions_dir


def _logs_dir():
    """
    Runtime-resolved hook-log directory, so a test can redirect it with LUPIN_HOOK_LOG_DIR.

    An import-time constant could not be redirected by monkeypatching cu.get_project_root.
    Test emissions then reached the real production hook-events.jsonl and faked an arbiter
    false-poke signature. Resolving at call time with an env override fixes that.

    Requires:
        - (none)

    Ensures:
        - LUPIN_HOOK_LOG_DIR set (non-empty) gives Path( that )  (test-hermetic override)
        - else gives <project root>/io/claude_code_hooks/logs  (production default,
          byte-identical to the earlier constant; production leaves it unset)
        - Never raises
    """
    override = os.environ.get( "LUPIN_HOOK_LOG_DIR" )
    if override:
        return Path( override )
    return Path( cu.get_project_root() ) / "io" / "claude_code_hooks" / "logs"

# Tool classification for smart TTS filtering (PostToolUse)
TOOLS_SILENT   = frozenset( { "Read", "Grep", "Glob", "TaskCreate", "TaskUpdate", "TaskGet", "TaskList" } )
TOOLS_ANNOUNCE = frozenset( { "Bash", "Write", "Edit" } )

# MCP voice tool prefix — skip drain when Claude is already talking to user
MCP_VOICE_PREFIX = "mcp__cosa-voice__"

# Stop hook safety valve — max consecutive blocks before allowing stop
MAX_STOP_BLOCKS = 3

# Delay before tmux injection after stop block (seconds)
TMUX_INJECTION_DELAY = 0.25

# Transport budget for the FIELD-CARRIED notification path (row 204911ca, F1
# 2026-07-20). Set to 6 — **deliberately NOT the cohort's 30.**
#
# 🔴 THIS MEMBER IS CARRIED IN A PYDANTIC FIELD, NOT PASSED AT THE CALL.
# `AsyncNotificationRequest( timeout=… )` is consumed at
# inside `notify_user_async()`'s retry loop as a bare `requests.post( timeout=request.timeout )`
# (cited by SYMBOL, not by line — the old `:197-201` form rotted under a fix above it)
# — bare governs BOTH the connect and the read leg, so the read leg is exposed
# to a `:7999` reload just like a direct call site. The first pass raised the
# direct `urlopen` sites in this package and left this one at 3s, because
# `grep -rn _SERVER_TRANSPORT_TIMEOUT_SECONDS` cannot see a field assignment.
# At 3s a reload silently dropped the notification — the caller swallows the
# failure, so nothing observed the loss.
#
# 🔴 WHY 6 AND NOT 30 — THIS PATH RETRIES, AND THE SCHEDULE IS DERIVED FROM
# THIS VERY NUMBER. `calculate_retry_intervals( request.timeout )`
# (in `notify_user_async.py`) builds the retry ladder from the timeout, so
# raising it inflates BOTH the per-attempt budget AND the attempt count. The
# cohort's 30 does not cost 30s here; it costs **267s**:
#
#   timeout │ attempt starts (s)        │ rides out an 18.76s reload? │ wall clock
#   ────────┼───────────────────────────┼─────────────────────────────┼───────────
#      3    │ 0, 4, 8                   │ NO — all inside the window  │   11s
#      5    │ 0, 6, 12, 19              │ yes, by 0.24s               │   24s
#    * 6 *  │ 0, 7, 14, 22              │ yes, TWO covering attempts  │   28s
#     10    │ 0, 11, 22, 34, 46, 59     │ yes                         │   69s
#     30    │ 0, 31, 63, …              │ yes                         │  267s
#
# These are fire-and-forget notifications on a HOOK path, wrapped in
# `except: pass` precisely so a notification failure never blocks Claude Code.
# A hook that stalls 267s is a far worse defect than a dropped best-effort
# notification — so the cohort value is not merely oversized here, it is wrong.
#
# At 6 the RETRY LOOP rides out the window rather than any single fat timeout:
# attempt 3 (14s→20s) is still open when a max-length window ends at 18.76s, and
# attempt 4 starts at 22s after it. Two independent covering attempts, for 28s
# worst case against the 11s this path already cost. That is the trade, and it
# is 2.5x — not the 24x that copying the cohort would have bought.
#
# ⚠️ DO NOT "fix" this by aligning it to _SERVER_TRANSPORT_TIMEOUT_SECONDS. The
# two numbers answer different questions: the cohort's covers ONE call with no
# retry; this one covers a RETRY SCHEDULE it also generates. They are not the
# same quantity and should not be made to match.
#
# Ceiling note: `AsyncNotificationRequest.timeout` is `Field( ge=1, le=30 )`
# (in `notification_models.py`), so 6 sits well inside the bound.
#
# The derivation document is no longer in the tree; it is in git history.
NOTIFY_TRANSPORT_TIMEOUT_SECONDS = 6

# Fails loudly at import if THIS module's budget is pushed past the Pydantic bound
# it has to fit through. A comment warning about the hazard is not a control; this is.
#
# This guard is deliberately DUPLICATED rather than shared with
# cc_notification_listener.py's identical assert. The two constants are separate by
# design (each module owns its own), so a guard in one module CANNOT protect the
# other — importing the sibling to share it would reintroduce the cross-package
# import edge on the hook boot path that this whole cohort exists to avoid.
# Each exposure needs its own guard, at its own definition.
assert NOTIFY_TRANSPORT_TIMEOUT_SECONDS <= 30, (
    "NOTIFY_TRANSPORT_TIMEOUT_SECONDS exceeds AsyncNotificationRequest.timeout's "
    "Field( le=30 ) — raise the field bound in notification_models.py first, or "
    "this fails as an opaque ValidationError inside a swallowed except"
)


# ── Core Functions ────────────────────────────────────────────────────────────

def read_hook_input():
    """
    Read and parse JSON payload from stdin (provided by Claude Code).

    Requires:
        - sys.stdin contains valid JSON

    Ensures:
        - Returns parsed dict with hook payload
        - Returns empty dict on parse failure (non-blocking: never crashes the hook)

    Returns:
        dict: Parsed hook input with session_id, hook_event_name, cwd, etc.
    """
    try:
        return json.load( sys.stdin )
    except ( json.JSONDecodeError, EOFError, ValueError ):
        return {}


def log_to_stream( hook_name, payload, extra=None ):
    """
    Append single-line JSON entry to hook-events.jsonl for tail -f debugging.

    Requires:
        - hook_name is a non-empty string
        - payload is a dict or None

    Ensures:
        - Creates logs directory if it doesn't exist
        - Appends one compact JSON line to STREAM_LOG
        - Includes hook name, timestamp, PID, and compact payload summary
        - Extra dict fields are merged into the entry when provided
        - Never raises exceptions (logging failure is non-fatal)

    Args:
        hook_name: Name of the hook (e.g., "stop", "mcp_ask_yes_no")
        payload: Hook input dict (only summary fields extracted)
        extra: Optional dict of hook-specific fields to merge into entry
    """
    try:
        logs_dir = _logs_dir()
        logs_dir.mkdir( parents=True, exist_ok=True )
        entry = {
            "ts"   : get_timestamp(),
            "hook" : hook_name,
            "pid"  : os.getpid(),
        }
        # Compact payload summary (avoid multi-MB last_assistant_message dumps)
        if isinstance( payload, dict ):
            entry[ "event" ]      = payload.get( "hook_event_name", "" )
            from lupin_cli.claude_code.hooks.lib.session_bridge import resolve_stable_session_id
            raw_sid = payload.get( "session_id", "" )
            entry[ "session_id" ] = resolve_stable_session_id( raw_sid )[:8]
            entry[ "tool" ]       = payload.get( "tool_name", "" )
        if extra:
            entry.update( extra )
        with open( logs_dir / "hook-events.jsonl", "a" ) as f:
            f.write( json.dumps( entry, default=str ) + "\n" )
    except Exception:
        pass  # Logging failure is non-fatal


def log_payload( hook_name, payload ):
    """
    Write timestamped JSON payload to logs directory for empirical analysis.

    Requires:
        - hook_name is a non-empty string
        - payload is a JSON-serializable dict

    Ensures:
        - Creates logs directory if it doesn't exist
        - Writes payload to logs/{hook_name}-{timestamp}.json
        - Appends compact summary to JSONL stream (via log_to_stream)
        - Never raises exceptions (logging failure is non-fatal)

    Args:
        hook_name: Name of the hook (e.g., "post_tool_use")
        payload: Full hook input dict to log
    """
    try:
        logs_dir  = _logs_dir()
        logs_dir.mkdir( parents=True, exist_ok=True )
        timestamp = datetime.now( timezone.utc ).strftime( "%Y%m%dT%H%M%S_%f" )
        log_file  = logs_dir / f"{hook_name}-{timestamp}.json"

        log_entry = {
            "hook_name"  : hook_name,
            "timestamp"  : get_timestamp(),
            "pid"        : os.getpid(),
            "ppid"       : os.getppid(),
            "payload"    : payload
        }

        with open( log_file, "w" ) as f:
            json.dump( log_entry, f, indent=2, default=str )

    except Exception:
        pass  # Logging failure is non-fatal

    log_to_stream( hook_name, payload )


def emit_json( data ):
    """
    Emit JSON response to stdout for Claude Code to consume.

    Requires:
        - data is a JSON-serializable dict

    Ensures:
        - Prints JSON string to stdout (single line)
        - Flushes stdout to ensure Claude Code receives it

    Args:
        data: Response dict (hook-specific output)
    """
    print( json.dumps( data ), flush=True )


# One read per hook process: ConfigurationManager parses the whole INI, and a stamp is taken on every log line.
_APP_ZONE = { "name": None, "failed": False }


def _app_zone_name():
    """
    Return the configured `app timezone`, read once per process, or None if unreadable.

    ConfigurationManager prints to stdout, which is the hook's return channel, so the read runs under quiet_stdout.

    Ensures:
        - Returns the IANA zone name from the resolved config block, never a code default
        - Returns None when the key is missing, blank or invalid, and writes one line naming the cause to stderr
        - A failed read is remembered, so stderr gets one line per process, not one per stamp
        - Never writes to stdout; never raises
    """
    if _APP_ZONE[ "name" ] is not None or _APP_ZONE[ "failed" ]: return _APP_ZONE[ "name" ]

    def read():
        return get_app_timezone( ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", silent=True, mute_splainer=True ) )

    try:
        _APP_ZONE[ "name" ] = quiet_stdout( read )
    except Exception as e:
        _APP_ZONE[ "failed" ] = True
        print( f"hook_common: cannot read the configured zone, stamping UTC: {e}", file=sys.stderr )
    return _APP_ZONE[ "name" ]


def get_timestamp():
    """
    Get the current timestamp in the configured `app timezone`, in human-readable format.

    The zone comes from the INI key `app timezone` and from nowhere else. The conversion is explicit because the host is
    often UTC; otherwise hook-event times read 4-5h ahead of what the rest of the system reports.

    Ensures:
        - Returns formatted string with date, time, and milliseconds
        - When the zone cannot be read, returns the UTC instant ending in an explicit `+00:00`, so it is never taken for the user's zone
        - Never raises; never writes to stdout

    Returns:
        str: Formatted timestamp (e.g., "2026.06.05 @ 21:15 56,123ms", or "2026.06.05 @ 21:15 56,123ms+00:00" on a failed read)
    """
    zone = _app_zone_name()
    now  = cu.get_current_datetime_raw( tz_name=zone ) if zone is not None else datetime.now( timezone.utc )
    return now.strftime( "%Y.%m.%d @ %H:%M %S" ) + f",{now.microsecond // 1000:03d}ms" + ( "" if zone is not None else "+00:00" )


def _config_file_path():
    """
    Resolve the path to the ~/.lupin/config fallback file.

    Resolved at call time, not as an import-time constant. A test fixture setting
    LUPIN_CONFIG_FILE is then honored regardless of import order, as with _logs_dir.

    Requires:
        - (none)

    Ensures:
        - LUPIN_CONFIG_FILE set (non-empty) gives Path( that )  (test-hermetic override)
        - else gives ~/.lupin/config  (production default)
        - Never raises

    Returns:
        Path: The config file location (may not exist on disk)
    """
    override = os.environ.get( "LUPIN_CONFIG_FILE" )
    if override:
        return Path( override )
    return Path.home() / ".lupin" / "config"


def _read_email_from_config_file():
    """
    Resolve the notification target email from the ~/.lupin/config fallback file.

    The recipient lives at `[<active-env>] global_notification_recipient`, where the active env
    is `[environments] default`. This backstops get_target_email(); env keeps precedence.
    The file is the host's INI-format Lupin config, the one the cosa-voice tooling also reads.

    Requires:
        - (none)

    Ensures:
        - Returns the active environment's global_notification_recipient
          (stripped) when the file parses and that env pointer + section + key
          all resolve to a non-empty value
        - Returns None when the file is missing/unreadable, the [environments]
          default pointer is absent/empty, or the target recipient is
          absent/empty
        - Never raises (a missing, binary, or malformed file degrades to None)

    Returns:
        str or None: Configured notification recipient email
    """
    parser = configparser.ConfigParser()
    try:
        if not parser.read( _config_file_path(), encoding="utf-8" ):
            return None  # file missing/unreadable → read() returns [] (no raise)
        env_name = parser.get( "environments", "default", fallback="" ).strip()
        if not env_name:
            return None
        recipient = parser.get( env_name, "global_notification_recipient", fallback="" ).strip()
        return recipient or None
    except ( configparser.Error, UnicodeDecodeError ):
        return None  # malformed / binary config → no fallback available


def get_target_email():
    """
    Resolve the notification target email, env-first with a file fallback.

    First non-empty hit wins: 1. LUPIN_DEV_EMAIL env var, then 2. the ~/.lupin/config INI
    `[<active-env>] global_notification_recipient`, where the active env is `[environments] default`.

    Requires:
        - (none)

    Ensures:
        - Returns the env value (stripped) when LUPIN_DEV_EMAIL is set non-empty
        - Else returns the file-configured email when ~/.lupin/config supplies one
        - Returns None when neither source yields a non-empty email
        - Never raises
        - the file fallback exists because the SessionStart hello-world notification is a new
          session's only registration on the focus bar, and send_tts() no-ops silently on None
        - a tmux-server restart can freeze a global env without LUPIN_DEV_EMAIL; the fallback
          stops that from making every new session invisible, and the env var still wins

    Returns:
        str or None: Target email address
    """
    env_email = os.environ.get( "LUPIN_DEV_EMAIL" )
    if env_email and env_email.strip():
        return env_email.strip()
    return _read_email_from_config_file()


def is_tts_enabled():
    """
    Check if TTS notifications are enabled via HOOK_TTS_ENABLED env var.

    Default is True (enabled). Set HOOK_TTS_ENABLED=false to silence TTS
    while logging continues.

    Ensures:
        - Returns True if env var is missing, empty, or "true"
        - Returns False only if env var is explicitly "false" (case-insensitive)

    Returns:
        bool: Whether TTS notifications should be sent
    """
    value = os.environ.get( "HOOK_TTS_ENABLED", "true" ).strip().lower()
    return value != "false"


def build_progress_group_id( prefix, session_id ):
    """
    Build progress_group_id from hook prefix and session ID.

    Produces IDs like "pt-6c54ecc2" for in-place DOM counter updates.
    Extensible: any hook can call with its own prefix.

    Requires:
        - prefix is a 2-3 char lowercase string (e.g., "pt", "pu", "ss")
        - session_id is a string (may be full UUID or truncated hex)

    Ensures:
        - Returns string matching regex ^[a-z]{2,3}-[a-f0-9]{6,8}(-\\d+)?$
        - Truncates session_id to first 8 chars
        - Falls back to "00000000" if session_id is falsy

    Args:
        prefix: Hook type prefix (e.g., "pt" for PreToolUse, "pu" for PostToolUse)
        session_id: Claude Code session ID (full or truncated)

    Returns:
        str: Progress group ID (e.g., "pt-6c54ecc2")
    """
    hex_part = session_id[:8] if session_id else "00000000"
    return f"{prefix}-{hex_part}"


def send_tts( message, priority="low", sender_id=None, progress_group_id=None, suppress_ding=False ):
    """
    Send fire-and-forget TTS notification via lupin_cli.notifications.

    Uses AsyncNotificationRequest + notify_user_async() for non-blocking delivery.
    Respects HOOK_TTS_ENABLED env var toggle. Silently fails if notification
    infrastructure is unavailable (hooks must never block Claude Code).

    Requires:
        - message is a non-empty string
        - priority is one of: low, medium, high, urgent
        - LUPIN_DEV_EMAIL environment variable is set for target resolution

    Ensures:
        - Sends TTS notification if TTS is enabled and target email is available
        - Auto-resolves sender_id via session bridge when not explicitly provided
        - Passes progress_group_id through to AsyncNotificationRequest for counter grouping
        - Returns silently on any failure (non-blocking)
        - Never raises exceptions

    Args:
        message: TTS message text
        priority: Notification priority (default: "low")
        sender_id: Explicit sender_id string (default: None = auto-resolve from session bridge)
        progress_group_id: Progress group ID for in-place DOM updates (default: None)
    """
    if not is_tts_enabled():
        return

    target_email = get_target_email()
    if not target_email:
        return

    try:
        from lupin_cli.notifications.notification_models import (
            AsyncNotificationRequest,
            NotificationType,
            NotificationPriority
        )
        from lupin_cli.notifications.notify_user_async import notify_user_async

        # Auto-resolve sender_id from session bridge when not explicitly provided
        if sender_id is None:
            try:
                from lupin_cli.claude_code.hooks.lib.session_bridge import build_sender_id_for_cc
                sender_id = build_sender_id_for_cc()
            except Exception:
                pass  # Graceful degradation — notification fires without sender_id

        request = AsyncNotificationRequest(
            message            = message,
            notification_type  = NotificationType.PROGRESS,
            priority           = NotificationPriority( priority ),
            target_user        = target_email,
            sender_id          = sender_id,
            progress_group_id  = progress_group_id,
            suppress_ding      = suppress_ding,
            timeout            = NOTIFY_TRANSPORT_TIMEOUT_SECONDS
        )

        notify_user_async( request=request )

    except Exception:
        pass  # Hook must never block Claude Code due to notification failure


# ── Tool Summary + Voice Drain Helpers ────────────────────────────────────────

def format_tool_summary( tool_name, tool_input ):
    """
    Build a concise one-liner for TTS announcements in PostToolUse.

    Requires:
        - tool_name is a string
        - tool_input is a dict or None

    Ensures:
        - Bash: "Bash: <command>" (truncated at 60 chars)
        - Write/Edit: "Write: <basename>" or "Edit: <basename>"
        - Other: just tool_name

    Args:
        tool_name: Name of the tool (e.g., "Bash", "Write")
        tool_input: Tool input dict from hook payload

    Returns:
        str: TTS-friendly tool summary
    """
    if tool_input is None:
        tool_input = {}

    if tool_name == "Bash":
        command = tool_input.get( "command", "" )
        if len( command ) > 60:
            command = command[:60] + "..."
        return f"Bash: {command}" if command else "Bash"

    if tool_name in ( "Write", "Edit" ):
        file_path = tool_input.get( "file_path", "" )
        basename  = os.path.basename( file_path ) if file_path else ""
        return f"{tool_name}: {basename}" if basename else tool_name

    return tool_name


def acknowledge_drained( messages ):
    """
    No-op kept for API compatibility with drain_and_acknowledge().

    Gist auto-response is handled by CCNotificationListener at message receipt time, not at drain time.
    """
    pass


def drain_and_acknowledge( session_id ):
    """
    Convenience wrapper: drain voice buffer then acknowledge messages.

    Requires:
        - session_id is a non-empty string

    Ensures:
        - Calls drain_voice_buffer( session_id )
        - Calls acknowledge_drained( messages ) for any buffered messages
        - Returns the list of drained messages
        - Never raises exceptions

    Args:
        session_id: Claude Code session ID

    Returns:
        list[dict]: Drained messages (may be empty)
    """
    try:
        messages = drain_voice_buffer( session_id )
        if messages:
            acknowledge_drained( messages )
        return messages
    except Exception:
        return []


# ── Voice Context Injection Helpers ───────────────────────────────────────────

# Marker that prefixes every human-voice context line. Its PRESENCE in an
# assembled context string is the signal that a human spoke — used by
# enrich_voice_context() to decide whether to append the TTS-acknowledge rider.
# Peer-DM (ai_to_ai) blocks deliberately carry NO such marker (they are
# self-contained <system-reminder> blocks), so a pure-DM context skips the rider.
VOICE_LINE_PREFIX = "[Voice]: "

# ── Backlog disclosure (row 298af249) ────────────────────────────────────────
#
# WHY THIS EXISTS, and it is a measured failure rather than a tidiness concern.
# When a session is busy the listener BUFFERS inbound messages, and the drain is
# uncapped at both steps — `drain_voice_buffer` returns every line and this
# formatter turned every one of them into a flat run of blocks. A reader then
# receives a wall with nothing in it saying it IS a wall.
#
# Measured 2026-08-30: a review approval reached its recipient as buffered
# message #78 of 78 and did not register; the manager read the silence as "the
# reviewer has not finished" and chased it by hand an hour later. The message was
# never lost — `dispatched: true` was honest and the row was in the store the
# whole time. What was missing was any signal that seventy-seven other messages
# arrived with it.
#
# THIS IS DISCLOSURE, NOT A CAP. Dropping or truncating a backlog would convert a
# hard-to-read delivery into a silent non-delivery, which is strictly worse and is
# the defect one row over. Everything still gets through; the block now states its
# own depth so a reader knows to scan rather than skim.
#
# 🔴 WHAT THIS DOES NOT DO, stated here so the tests below are not read as
# proving more than they do (Mr Radio's challenge, 2026-08-30): 78 items still
# arrive as one wall. THIS LABELS THE FLOOD, it does not end it. The reader is
# told it is a wall before reading it, which is the whole of the improvement.
# Ranking the run — verdicts first, or a separate high-priority block — would be
# the real fix and is deliberately not attempted here.
BACKLOG_HEADER_THRESHOLD = 5
BACKLOG_HEADER_PREFIX    = "[Backlog]: "


def format_backlog_header( count, threshold=BACKLOG_HEADER_THRESHOLD ):
    """
    Build the one-line header that discloses how deep a drained backlog is.

    Requires:
        - count is an int (the number of formatted messages in this drain)
        - threshold is an int

    Ensures:
        - returns "" when count <= threshold — an ordinary handful reads fine as
          itself, and a header on every drain would be noise that teaches the
          reader to skip the one line that matters
        - returns a single line naming the exact count when count > threshold
        - the line carries no message content, so it cannot itself bury anything
        - never raises

    Args:
        count: number of messages in this drain
        threshold: disclose only above this depth

    Returns:
        str: the header line, or "" when at or under the threshold
    """
    if count <= threshold:
        return ""
    return (
        f"{BACKLOG_HEADER_PREFIX}{count} messages arrived while this session was busy "
        f"and are delivered together below. They are NOT one conversation — read to the "
        f"end before replying; a verdict or an approval may be anywhere in the run."
    )


# bug d0d7f068 (Part 2 / option C): the peer-DM envelope's frame prefix as a SHARED
# constant. build_peer_dm_reminder emits it; is_injected_peer_dm + the Stop-hook
# poke-cap reset guard MATCH on it. Deriving both the emit and the match from ONE
# constant (never a re-typed literal) is the 46a17f5a literal-drift lesson — the
# "Heartbeat arbiter (" family is exactly how a match silently drifts from its source.
PEER_DM_FRAME_PREFIX = "PEER DM from "

# The sender name the arbiter puts on its DMs. It has no inbox, so a frame from it never offers a reply.
ARBITER_DM_PERSONA = "heartbeat-arbiter"


# Rick's brevity mandate, 2026-07-19 (canonical: planning-is-prompting →
# workflow/brevity-mandate.md). The compact carrier form of KISS · Say 3LoL ·
# NoMC C2C, shared by BOTH injection riders below.
#
# The escape clause reads "ONLY WHEN ASKED" — never "when the content requires
# it". That earlier wording was drafted and rejected the same hour: a self-
# assessed exception hands length-discretion back to the verbose author, which
# makes the rule a receipt rather than a control. Do NOT soften this string.
BREVITY_TAG = (
    "[KISS · 3LoL · NoMC C2C · NoAA — verdict first, 3 lines or less; "
    "longer ONLY WHEN ASKED. Detail → abstract.]"
)


# The DM Style Contract tag (DM brevity/tone contract, Rick 2026-07-31 — always
# on, no toggle). Finalized merged line from Rick's editorial pass: folds the
# acronym list + the decisions/evidence clause into ONE line and keeps the
# acronym-dense register deliberately (WaHH added, decisions/evidence slash-
# joined). Kept as a SEPARATE constant rather than merged into BREVITY_TAG:
# BREVITY_TAG's closing "Detail → abstract" clause doesn't apply to dm_send
# (no abstract parameter) and must not be misquoted onto a DM.
# See src/rnd/v0.1.9/2026.07.31-dm-verbosity-reduction/.
DM_STYLE_TAG = (
    "[KISS · 3LoL · NoMC C2C · NoAA · WaHH — verdict first, 3 lines or less; "
    "decisions/evidence/risks/required actions only; longer ONLY WHEN ASKED.]"
)


# The human-voice TTS-acknowledge rider (appended by enrich_voice_context when a
# drained message is human voice). Hoisted to a module constant so its BYTE COST
# is visible at the top of the file — this string rides EVERY spoken utterance.
#
# Sized deliberately (task 6a3941b8 × the pre-existing micro-prompt-reduction
# ask): the brevity tag was folded in while the rider was CUT from 325 chars /
# 47 words to 215 / 37 — a net-SMALLER payload that happens to carry the tag,
# never a straight addition. Any future edit must keep that ratchet: measure
# before and after, and do not let this grow back.
VOICE_ACK_RIDER = (
    "IMPORTANT: ack by voice — notify() or converse(), priority=high. "
    "The user is listening, not reading the terminal. "
    f"{BREVITY_TAG}"
)


def build_peer_dm_reminder( body, persona=None, icon=None, msg_id=None, thread_id=None, one_way=False ):
    """
    Build the peer-DM <system-reminder> block: one framing for both delivery paths.

    The listener's idle tmux-wake and the buffer-drain ai_to_ai branch share it, so the paths cannot drift.
    A peer DM is not human voice: no speakerphone voice rider, and peers reply via dm_send, never TTS.
    See: src/rnd/v0.1.8/2026.06.13-cosa-voice-token-reduction/02-notification-native-aixai-design.md

    Requires:
        - body is the message text (any string; caller strips/validates emptiness)
        - persona, icon, msg_id, thread_id are strings or None
        - one_way is a bool (True only for arbiter-authored one-way advisories)

    Ensures:
        - Returns a complete "<system-reminder>...</system-reminder>" block
        - Missing persona falls back to "a peer session"; missing icon/ids become ""
        - the header carries the sender's persona and icon; message_id and thread_id ride only the reply affordance, not the header
        - one_way=False gives the dm_send reply affordance (bidirectional peer DM), followed by DM_STYLE_TAG
          (the DM Style Contract governs how you reply, so it rides the reply affordance; always on, no toggle)
        - one_way=True gives an honest one-way notice (no dm_send line, and no brevity rider, because no reply is
          possible and a reply-shaping rider would be pure byte cost); resuming work is named as the acknowledgment
        - the one-way variant exists because the arbiter is a pure observer with no deliverable inbox, so no manager can DM it back
        - the default affordance would be a false promise on arbiter pokes: each poked session burns a turn on an impossible reply
        - resuming work is the real signal, since bridge, hold and store freshness is the acknowledgment the arbiter reads
        - genuine peer DMs keep the default one_way=False affordance untouched
        - a persona of ARBITER_DM_PERSONA is one-way whatever one_way says, so every delivery path frames it alike

    Args:
        body: The inline DM body
        persona: Sender's voice persona name
        icon: Sender's persona icon
        msg_id: Originating notification id (for reply_to threading)
        thread_id: Conversation thread id (for thread_id threading)
        one_way: True marks an arbiter-authored one-way advisory (no reply affordance)

    Returns:
        str: The peer-DM system-reminder block
    """
    persona      = persona or "a peer session"
    icon         = icon or ""
    msg_id       = msg_id or ""
    thread_id    = thread_id or ""
    sender_label = f"{persona} {icon}".strip()
    if one_way or persona == ARBITER_DM_PERSONA:
        # bug 8894e597: the arbiter has no inbox — state the honest signal path
        # instead of a dm_send affordance that cannot be delivered.
        reply_affordance = (
            "↳ This is a ONE-WAY advisory — the arbiter is an observer with no inbox "
            "and cannot receive a reply. Do NOT reply; signal by posting status to the presence topic or "
            "resuming work (your bridge / hold / store-transition freshness IS the acknowledgment)."
        )
    else:
        reply_affordance = (
            f'↳ Reply via dm_send( recipient="{persona}", body="<your reply>", '
            f'reply_to="{msg_id}", thread_id="{thread_id}" )\n'
            f'↳ {DM_STYLE_TAG}'
        )
    # Header carries the shared PEER_DM_FRAME_PREFIX + sender — the msg_id/thread_id
    # are NOT repeated here: they already ride the reply affordance below (the string a
    # reader pastes to reply), so printing them in the header too was pure duplication
    # (72 chars of UUIDs twice). The prefix is left intact so is_injected_peer_dm + the
    # Stop-hook poke-cap guard still match this envelope. (row: peer-DM header de-dup)
    #
    # Fold a leading EDT stamp INTO the header (row e990722a, Rick 23:24 / Rachel-approved
    # RENDER-LAYER extraction — the stored body is NOT mutated): when the body begins with
    # a stamp, the header reads "PEER DM from <sender> <icon> at [ts]" and the body is the
    # stamp-stripped rest; with no leading stamp, split_leading_stamp returns the body
    # byte-identical and the header keeps its trailing ":". PEER_DM_FRAME_PREFIX is intact
    # in both branches.
    stamp, clean_body = split_leading_stamp( body )
    header = (
        f"{PEER_DM_FRAME_PREFIX}{sender_label} on {stamp}" if stamp
        else f"{PEER_DM_FRAME_PREFIX}{sender_label}:"
    )
    reminder_body = (
        f"{header}\n\n"
        f"{clean_body}\n\n"
        f"{reply_affordance}"
    )
    return f"<system-reminder>\n{reminder_body}\n</system-reminder>"


def is_injected_peer_dm( prompt ):
    """
    True when `prompt` is an injected peer-DM envelope, not genuine user typing.

    An injected peer DM or arbiter tap is never user re-engagement. So the Stop-hook poke-cap reset must not treat it as one.
    That reset kept reopening the poke budget on every inbound DM or tap, so the cap relief valve never engaged.

    Requires:
        - prompt is a string or None (foreign hook-payload data)

    Ensures:
        - Returns True iff prompt is a str containing PEER_DM_FRAME_PREFIX
    - the frame is the shared PEER_DM_FRAME_PREFIX, never a re-typed literal, and matches by substring inside the wrapper
        - Returns False for None / non-string / genuine user prompts; never raises
    """
    if not isinstance( prompt, str ):
        return False
    return PEER_DM_FRAME_PREFIX in prompt


def format_voice_context( messages ):
    """
    Format drained buffer messages into a context string for Claude Code injection.

    Branches on each message's `direction`: a `human_to_ai` voice message becomes a "[Voice]: ..." line.
    An `ai_to_ai` peer DM becomes a self-contained peer-DM block built by build_peer_dm_reminder.
    That block has no "[Voice]:" prefix and no voice rider.

    Requires:
        - messages is a list of dicts (from drain_voice_buffer)

    Ensures:
        - Returns empty string if messages is empty or all messages are blank
        - Each non-empty voice message gets a "[Voice]: " prefix
        - Each non-empty ai_to_ai message becomes a peer-DM reminder block
        - Lines/blocks are joined with newlines
        - Whitespace is stripped from each message body

    Args:
        messages: List of buffered message dicts from voice buffer drain

    Returns:
        str: Newline-joined context (voice lines and/or peer-DM blocks), or ""
    """
    if not messages:
        return ""
    lines = []
    for msg in messages:
        text = msg.get( "message", msg.get( "text", "" ) ).strip()
        if not text:
            continue
        if msg.get( "direction" ) == "ai_to_ai":
            lines.append( build_peer_dm_reminder(
                text,
                persona   = msg.get( "sender_persona" ),
                icon      = msg.get( "sender_icon" ),
                msg_id    = msg.get( "notification_id" ) or msg.get( "id" ),
                thread_id = msg.get( "thread_id" ),
            ) )
        else:
            lines.append( f"{VOICE_LINE_PREFIX}{text}" )
    # Disclose the depth BEFORE the run, never after: a header under a wall is
    # read at the same moment as the thing it was meant to warn about.
    header = format_backlog_header( len( lines ) )
    if header:
        lines.insert( 0, header )
    return "\n".join( lines )


def build_additional_context( context_text, hook_event_name ):
    """
    Build the hookSpecificOutput dict carrying additionalContext for a hook event.

    Requires:
        - context_text is a string
        - hook_event_name is the event identifier expected by Claude Code's
          hook output schema, e.g. "UserPromptSubmit", "PostToolUse", "PreToolUse"

    Ensures:
        - Returns {} when context_text is empty or falsy (passthrough)
        - Returns { "hookSpecificOutput": { "hookEventName": ..., "additionalContext": ... } } when non-empty

    Args:
        context_text: Formatted voice context string
        hook_event_name: Hook event identifier required by Claude Code schema

    Returns:
        dict: Hook output ready for emit_json(), or empty dict
    """
    if not context_text:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName"   : hook_event_name,
            "additionalContext": context_text
        }
    }


def _context_has_human_voice( messages ):
    """
    True when the drained buffer holds a human-voice message with a non-blank body.

    Mirrors format_voice_context's branch and blank-skip exactly. The answer comes from message direction
    (structure), never from sniffing the assembled string for "[Voice]: ".
    A peer-DM body containing that text must not be misread as human voice.

    Requires:
        - messages is a list of buffer dicts, or None

    Ensures:
        - Returns True iff some msg has direction != "ai_to_ai" and a non-blank
          message/text body (the same predicate that yields a [Voice]: line)
        - Returns False for None/empty/all-ai_to_ai/all-blank

    Args:
        messages: The drained buffer list (same list passed to format_voice_context)

    Returns:
        bool: Whether a human-voice line is present in the rendered context
    """
    for msg in ( messages or [] ):
        if msg.get( "direction" ) == "ai_to_ai":
            continue
        text = msg.get( "message", msg.get( "text", "" ) ).strip()
        if text:
            return True
    return False


def enrich_voice_context( voice_ctx, messages=None ):
    """
    Append notification reminder suffix to voice context string.

    Used by every hook (PreToolUse, PostToolUse, Stop) so Claude always gets the cosa-voice acknowledgment instruction.
    The human-voice rider decision is made structurally from `messages`, not by sniffing `voice_ctx` for "[Voice]: ".
    Callers pass the same `messages` list they handed to format_voice_context.

    Requires:
        - voice_ctx is a string (may be empty)
        - messages is the drained buffer list (or None, treated as "no human
          voice", the safe default: never wrongly attach the human rider)

    Ensures:
        - Returns empty string if voice_ctx is empty/falsy (passthrough)
        - Returns voice_ctx unchanged when no drained message is human voice
          (a pure peer-DM context): a peer DM must not be answered via TTS
          notify(), so the voice-acknowledge rider is suppressed; the peer-DM
          block already carries its own dm_send reply affordance.
        - Returns voice_ctx + notification reminder when human voice is present
          (mixed voice+DM keeps the rider, since the voice line still needs it)
        - a substring check would leak the rider onto a pure peer-DM context whose body contains the "[Voice]: " marker

    Args:
        voice_ctx: Formatted voice context string from format_voice_context()
        messages:  The drained buffer list (direction-bearing); None means no rider

    Returns:
        str: Enriched voice context with reminder, or voice_ctx unchanged, or ""
    """
    if not voice_ctx:
        return ""
    if not _context_has_human_voice( messages ):
        # Pure peer-DM context (or no human voice) — no TTS-ack rider (§6a).
        return voice_ctx
    return f"{voice_ctx}\n\n{VOICE_ACK_RIDER}"


def build_deny_response( reason ):
    """
    Build the plain PreToolUse deny envelope every guard answers with.

    Requires:
        - reason is a string naming why the tool call is refused

    Ensures:
        - returns { hookSpecificOutput: { hookEventName: "PreToolUse",
          permissionDecision: "deny", permissionDecisionReason: <reason> } }
        - carries no additionalContext; build_voice_deny_response adds that
    """
    return {
        "hookSpecificOutput": {
            "hookEventName"            : "PreToolUse",
            "permissionDecision"       : "deny",
            "permissionDecisionReason" : reason,
        }
    }


def build_voice_deny_response( voice_ctx, messages=None ):
    """
    Build PreToolUse deny response when voice buffer has content.

    Combines permissionDecision deny (blocks tool, forces attention)
    with additionalContext (persists voice message into subsequent turns).

    Requires:
        - voice_ctx is a non-empty string containing formatted voice messages
        - messages is the drained buffer list (threaded to enrich_voice_context
          for the structural rider decision), or None

    Ensures:
        - Returns dict with hookSpecificOutput containing:
          - hookEventName: "PreToolUse"
          - permissionDecision: "deny"
          - permissionDecisionReason: instruction to address voice message first
          - additionalContext: voice content + notification reminder (rider added
            only when `messages` carries human voice)
        - Structure is ready for emit_json()

    Args:
        voice_ctx: Formatted voice context string from format_voice_context()
        messages:  The drained buffer list (direction-bearing); None means no rider

    Returns:
        dict: Hook output that denies the tool call and injects voice context
    """
    response = build_deny_response(
        "A user-initiated voice message was received and takes precedence "
        "over this tool call. You must address the user's message before "
        "continuing. You may re-run this tool afterward if still needed."
    )
    response[ "hookSpecificOutput" ][ "additionalContext" ] = enrich_voice_context( voice_ctx, messages )
    return response


def build_stop_block( reason ):
    """
    Build top-level decision block for Stop hook.

    The Stop hook uses a different structure than PreToolUse/PostToolUse:
    it emits a top-level "decision" + "reason" dict, not wrapped in hookSpecificOutput.

    Requires:
        - reason is a non-empty string

    Ensures:
        - Returns { "decision": "block", "reason": reason }

    Args:
        reason: Human-readable reason for blocking the stop

    Returns:
        dict: Stop hook decision block ready for emit_json()
    """
    return { "decision": "block", "reason": reason }


def build_stop_block_with_system_message( reason, system_message ):
    """
    Build top-level decision block for Stop hook with systemMessage injection.

    Deprecated: Claude Code Stop hooks silently ignore systemMessage; qualifier injection now uses inject_qualifier_via_tmux().
    Kept for test compatibility. The reason is for hook logging and metadata (low salience, not reliably acted on).
    The systemMessage is for conversation injection (high salience, visible to the model).

    Requires:
        - reason is a non-empty string (short metadata summary)
        - system_message is a non-empty string (full instruction for the model)

    Ensures:
        - Returns { "decision": "block", "reason": reason, "systemMessage": system_message }

    Args:
        reason: Short metadata reason for blocking the stop
        system_message: Full instruction injected into Claude's conversation context

    Returns:
        dict: Stop hook decision block with systemMessage, ready for emit_json()
    """
    return {
        "decision"      : "block",
        "reason"        : reason,
        "systemMessage" : system_message
    }


def inject_qualifier_via_tmux( session_id, text, delay=TMUX_INJECTION_DELAY, wrap=True ):
    """
    Inject text into Claude Code's tmux input via a detached background process.

    After a stop block, Claude Code waits for user input. This spawns a background process that sleeps
    briefly, then uses tmux send-keys to inject the text as first-class user input.
    It passes text through bash positional args ($1, $2, $3) to avoid shell escaping.

    Requires:
        - session_id is a non-empty string
        - text is a non-empty string (the content to inject)
        - delay is a positive float (seconds before injection)
        - wrap is a bool. True (default) applies the speakerphone voice rider
          (the original idle-qualifier use, where the text is the human's reply).
          False injects the text verbatim, for callers that have already built a
          complete <system-reminder> block (e.g. a peer-DM reminder), which
          must not receive the human-voice rider.

    Ensures:
        - Resolves tmux session name from session_id via find_session_by_id()
        - Spawns detached subprocess (start_new_session=True)
        - Background process: sleep, then tmux send-keys -l, then Enter
        - Returns silently if session not found or on any failure
        - Never raises exceptions

    Args:
        session_id: Claude Code session ID (full or truncated)
        text: Text to inject into CC's input
        delay: Seconds to wait before tmux injection (default: TMUX_INJECTION_DELAY)
        wrap: Apply the speakerphone voice rider (default True); False = verbatim
    """
    try:
        from lupin_cli.claude_code.hooks.lib.session_bridge import find_session_by_id

        session_data = find_session_by_id( session_id )
        if not session_data:
            log_to_stream( "stop", {}, extra={
                "phase"   : "qualifier_tmux_inject_skip",
                "reason"  : "no session found",
                "session" : session_id[:8] if session_id else ""
            } )
            return

        tmux_session = session_data.get( "tmux_session" )
        if not tmux_session:
            log_to_stream( "stop", {}, extra={
                "phase"   : "qualifier_tmux_inject_skip",
                "reason"  : "no tmux_session in bridge data",
                "session" : session_id[:8] if session_id else ""
            } )
            return

        # Phase 5b — speakerphone rider: wrap qualifier text with the per-turn
        # rider. The qualifier comes from the user's reply to the idle-aware
        # Stop hook's "Anything else?" prompt and is injected back into
        # Claude's input — clear inbound path. Skipped for wrap=False callers
        # (e.g. peer-DM reminders), which carry no human-voice contract.
        # See: src/rnd/v0.1.7/2026.05.11-tts-interaction-mode-solo-chorus/14-phase5-hook-rider-design.md
        if wrap:
            try:
                text = speakerphone_wrap(
                    text,
                    source     = "hook-idle-prompt",
                    session_id = session_id
                )
            except Exception:
                pass  # Non-fatal — fall through with raw text

        subprocess.Popen(
            [ "bash", "-c",
              'sleep "$1" && tmux send-keys -t "$2" -l -- "$3" && sleep 0.25 && tmux send-keys -t "$2" Enter',
              "_",              # $0 placeholder
              str( delay ),    # $1
              tmux_session,    # $2
              text             # $3
            ],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

    except Exception:
        pass  # Hook must never block Claude Code


def deliver_pending_peer_dms( session_id ):
    """
    Drain the voice buffer and tmux-deliver pending peer DMs with no voice rider.

    Used where the main format_voice_context drain does not run, so a buffered DM would otherwise be discarded.
    Each ai_to_ai entry is framed by build_peer_dm_reminder and injected via inject_qualifier_via_tmux( wrap=False ) to wake the pane.
    See: src/rnd/v0.1.8/2026.06.13-cosa-voice-token-reduction/02-notification-native-aixai-design.md

    Requires:
        - session_id is a non-empty string

    Ensures:
        - Drains the buffer exactly once (atomic drain_voice_buffer)
        - tmux-injects each non-empty ai_to_ai entry, no voice rider
        - Returns the list of non-DM (voice) messages drained but not delivered
        - Never raises (drain + inject are each self-isolating)
        - the Stop hook speakerphone branch uses it, because that branch returns early before the main drain and every manager runs speakerphone
        - the Notification hook at idle_prompt uses it, replacing a drain-and-discard
        - non-DM voice entries are returned for the caller's normal voice handling; in practice the buffer holds only DMs, since the voice path injects directly

    Returns:
        list[dict]: the non-DM (voice) messages drained but not delivered here
    """
    voice_messages = []
    try:
        messages = drain_voice_buffer( session_id )
    except Exception:
        return voice_messages

    for msg in messages:
        if msg.get( "direction" ) != "ai_to_ai":
            voice_messages.append( msg )
            continue
        body = msg.get( "message", msg.get( "text", "" ) ).strip()
        if not body:
            continue
        reminder = build_peer_dm_reminder(
            body,
            persona   = msg.get( "sender_persona" ),
            icon      = msg.get( "sender_icon" ),
            msg_id    = msg.get( "notification_id" ) or msg.get( "id" ),
            thread_id = msg.get( "thread_id" ),
        )
        inject_qualifier_via_tmux( session_id, reminder, wrap=False )

    return voice_messages


def is_mcp_voice_tool( tool_name ):
    """
    Check if tool_name is a cosa-voice MCP tool (direct user communication).

    When Claude calls cosa-voice MCP tools, the LLM is already communicating
    directly with the user. Hooks should not drain the buffer or inject context
    during those calls, because it would interfere with an active voice conversation.

    Requires:
        - tool_name is a string or None

    Ensures:
        - Returns True if tool_name starts with MCP_VOICE_PREFIX
        - Returns False if tool_name is empty, None, or doesn't match

    Args:
        tool_name: Name of the tool being called

    Returns:
        bool: True if this is a cosa-voice MCP tool
    """
    return tool_name.startswith( MCP_VOICE_PREFIX ) if tool_name else False


# ── Stop Block Counter (safety valve) ────────────────────────────────────────

def _stop_counter_path( session_id ):
    """
    Get the path to the stop block counter file for a CC session.

    Args:
        session_id: Claude Code session ID

    Returns:
        Path: Counter file path in /tmp/
    """
    hash_part = session_id[:8] if session_id else "00000000"
    return Path( f"/tmp/claude-hook-stop-count-{hash_part}" )


def get_stop_block_count( session_id ):
    """
    Read the current block count from the stop counter file.

    Requires:
        - session_id is a string

    Ensures:
        - Returns integer count (0 if file doesn't exist or is unreadable)
        - Never raises exceptions

    Args:
        session_id: Claude Code session ID

    Returns:
        int: Current block count
    """
    try:
        path = _stop_counter_path( session_id )
        if path.exists():
            return int( path.read_text().strip() )
    except ( ValueError, OSError ):
        pass
    return 0


def increment_stop_block_count( session_id ):
    """
    Increment and persist the stop block count. Returns the new count.

    Requires:
        - session_id is a string

    Ensures:
        - Increments count by 1
        - Persists to file
        - Returns new count
        - Returns 1 on first call (file created)
        - Never raises exceptions (returns 0 on failure)

    Args:
        session_id: Claude Code session ID

    Returns:
        int: New block count after increment
    """
    try:
        count = get_stop_block_count( session_id ) + 1
        path  = _stop_counter_path( session_id )
        path.write_text( str( count ) )
        return count
    except OSError:
        return 0


def reset_stop_block_count( session_id ):
    """
    Reset the stop block count to 0 (deletes the counter file).

    Requires:
        - session_id is a string

    Ensures:
        - Counter file is deleted if it exists
        - Never raises exceptions

    Args:
        session_id: Claude Code session ID
    """
    try:
        path = _stop_counter_path( session_id )
        path.unlink( missing_ok=True )
    except OSError:
        pass


# ── Turn Start Marker (duration gating for stop hook) ─────────────────────────

TURN_MARKER_DIR = Path( "/tmp" )


def write_turn_start_marker( session_id ):
    """
    Write epoch timestamp to /tmp/cc-turn-start-{session_id[:8]}.

    Called by UserPromptSubmit hook to record when the user's prompt was submitted.
    The stop hook reads this marker to compute turn duration for gating.

    Requires:
        - session_id is a non-empty string

    Ensures:
        - Creates/overwrites marker file with current epoch timestamp
        - Never raises exceptions
    """
    try:
        marker = TURN_MARKER_DIR / f"cc-turn-start-{session_id[ :8 ]}"
        marker.write_text( str( time.time() ) )
    except OSError:
        pass  # Marker write failure is non-fatal


def get_turn_elapsed_seconds( session_id ):
    """
    Read turn start marker and return elapsed seconds since user prompt.

    Requires:
        - session_id is a non-empty string

    Ensures:
        - Returns float elapsed seconds if marker exists and is readable
        - Returns None if marker missing or unreadable (safe fallback)
        - Never raises exceptions

    Returns:
        float or None: Elapsed seconds since turn start, or None
    """
    try:
        marker      = TURN_MARKER_DIR / f"cc-turn-start-{session_id[ :8 ]}"
        start_epoch = float( marker.read_text().strip() )
        return time.time() - start_epoch
    except ( FileNotFoundError, ValueError, OSError ):
        return None


# ── Voice Buffer Functions ────────────────────────────────────────────────────

# Row 8ccc20ab — derived from the one seam (see lib/sessions_dir.py).
SESSION_DIR = sessions_dir()


def get_buffer_path( session_id ):
    """
    Get the JSONL buffer file path for a CC session.

    Requires:
        - session_id is a non-empty string

    Ensures:
        - Returns Path to buffer file in ~/.claude/sessions/
        - Truncates session_id to first 8 chars

    Args:
        session_id: Claude Code session ID (full or truncated)

    Returns:
        Path: Buffer file path (e.g., ~/.claude/sessions/cc-buffer-abc12345.jsonl)
    """
    hash_part = session_id[:8] if session_id else "00000000"
    return SESSION_DIR / f"cc-buffer-{hash_part}.jsonl"


def drain_voice_buffer( session_id ):
    """
    Atomically drain the voice buffer for a CC session.

    The buffer file is renamed to a random /tmp path, its JSONL lines are read, then the temp file is deleted.
    Only one concurrent drain succeeds: the first os.rename() wins and any other drain returns an empty list.
    A rename failing with any OSError, such as a cross-filesystem move, also returns an empty list, with no copy fallback.

    Requires:
        - session_id is a non-empty string

    Ensures:
        - Returns list of message dicts from buffer
        - Returns empty list if no buffer exists or drain fails
        - Buffer file is consumed (deleted) after successful drain
        - Thread-safe via atomic rename
        - Never raises exceptions

    Args:
        session_id: Claude Code session ID (full or truncated)

    Returns:
        list[dict]: List of buffered message dicts, in chronological order
    """
    buffer_path = get_buffer_path( session_id )

    if not buffer_path.exists():
        return []

    # Random drain path in /tmp to avoid collision with concurrent drains
    hash_part = session_id[:8] if session_id else "00000000"
    drain_id  = uuid.uuid4().hex[:8]
    drain_path = Path( f"/tmp/cc-drain-{hash_part}-{drain_id}.jsonl" )

    try:
        # Atomic rename — only one concurrent drain succeeds
        os.rename( str( buffer_path ), str( drain_path ) )
    except ( FileNotFoundError, OSError ):
        # Another hook already drained it, or file vanished
        return []

    messages = []
    try:
        with open( drain_path ) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        messages.append( json.loads( line ) )
                    except json.JSONDecodeError:
                        pass  # Skip malformed lines
    except OSError:
        pass  # File read error — return whatever we got
    finally:
        try:
            drain_path.unlink( missing_ok=True )
        except Exception:
            pass

    return messages


def peek_voice_buffer( session_id ):
    """
    Read the voice buffer for a CC session without consuming it.

    PermissionRequest must decide whether to drain before it drains. Its "allow" carries no context back to the seat,
    so a drained peer DM would be lost. It peeks, and drains only when a human line is present.

    Requires:
        - session_id is a non-empty string

    Ensures:
        - Returns the buffered message dicts, parsed exactly as drain_voice_buffer
          parses them (blank lines and malformed JSON skipped)
        - Returns [] when no buffer exists or it cannot be read
        - The buffer file is left exactly as found: no rename, no write, no delete
        - Never raises
        - a peek is not a claim on the lines it read: another hook may drain between peek and drain
        - so a caller must judge what its own drain returns, never what the peek saw

    Args:
        session_id: Claude Code session ID (full or truncated)

    Returns:
        list[dict]: Buffered message dicts, in chronological order
    """
    messages = []
    try:
        with open( get_buffer_path( session_id ) ) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        messages.append( json.loads( line ) )
                    except json.JSONDecodeError:
                        pass  # Skip malformed lines, as the drain does
    except OSError:
        return []
    return messages


# ── Permission Decision Builder ──────────────────────────────────────────────

def build_permission_decision( behavior, message=None, interrupt=False ):
    """
    Build the hookSpecificOutput dict for a PermissionRequest hook.

    Constructs the JSON structure that Claude Code expects from a
    PermissionRequest hook to allow or deny a tool call.

    Requires:
        - behavior is "allow" or "deny"
        - message is a string or None (only used for deny)
        - interrupt is a bool (only used for deny)

    Ensures:
        - Returns dict with hookSpecificOutput.decision.behavior
        - For "allow": ignores message and interrupt
        - For "deny": includes message and interrupt if provided
        - Structure: { "hookSpecificOutput": { "decision": { ... } } }

    Args:
        behavior: "allow" or "deny"
        message: Optional denial reason (ignored for allow)
        interrupt: Whether to interrupt Claude Code (ignored for allow)

    Returns:
        dict: Hook output ready for emit_json()
    """
    decision = { "behavior": behavior }

    if behavior == "deny":
        if message is not None:
            decision[ "message" ] = message
        if interrupt:
            decision[ "interrupt" ] = True

    return {
        "hookSpecificOutput": {
            "decision": decision
        }
    }


# ── Speakerphone Wrap (per-turn rider) ────────────────────────────────────────
#
# Slim-rider design, Rick-approved (its design documents are no longer
# in the tree; they are in git history).
#
# The per-turn rider is now SLIM and UNCONDITIONAL: it carries only what is
# true-now-and-changed (the live input modality + the one catastrophic rule,
# the spoken-char reject cap) and points at the standing TTS contract that
# lives once in the cosa-voice MCP server's `instructions` payload. The
# predecessor 4-variant matrix — solo/chorus framing and speakerphone-state
# branching — is dropped: speakerphone is assumed ON unconditionally (the
# get_session_info speakerphone flag is unreliable; decision §0.3). No flag
# reads, no branching.
#
# Sanitization at the boundary still closes the prompt-injection escape vector
# (§2.4a of the predecessor design doc).

# Markers stripped by sanitize_for_wrap to prevent user content from escaping
# the wrapper or injecting a fake system-reminder. First-marker-wins; case
# insensitive.
_SANITIZE_MARKERS = ( "</voice-message", "<system-reminder" )

# Sentinel substring used to detect already-wrapped strings for idempotency.
# The slim rider always contains this phrase, so the check is universal.
_SPEAKERPHONE_WRAP_SENTINEL = "TTS contract ACTIVE"

# Chars-per-word used to convert the server's CHARACTER reject cap into the WORD
# budget the rider actually states (Rick, 2026-07-19: "LLMs suck at counting
# characters, but they know what words are").
#
# 8.3 is DELIBERATELY PESSIMISTIC. Spoken English averages ~6 chars/word incl.
# the space; budgeting at 8.3 means a compliant reply lands ~360 chars against a
# 500-char cap — roughly 28% headroom. The asymmetry is intentional: overshooting
# the char cap fails SILENTLY (the whole notify/ask is rejected and reads as the
# assistant going mute), while undershooting merely costs a few words. Round the
# error toward the recoverable side.
#
# Calibrated so the default cap (500) yields Rick's stated budget of 60 words.
_SPOKEN_CHARS_PER_WORD = 8.3


def spoken_word_budget( char_cap ):
    """
    Convert the server's spoken character reject cap into a word budget.

    An LLM cannot reliably count characters but counts words well, so a character figure is an unactionable instruction dressed as a precise one.
    Deriving rather than hardcoding keeps one source of truth. If cu.get_spoken_char_cap() moves, the word budget moves with it,
    so it cannot drift into permitting a payload the server will reject.

    Requires:
        - char_cap is a positive number

    Ensures:
        - returns a positive int, floored at 1 (never a zero/negative budget)
        - the budget is conservative: budget * average-real-chars-per-word stays
          comfortably under char_cap (see _SPOKEN_CHARS_PER_WORD)
        - never raises on a positive numeric input
        - the enforcement threshold remains characters; the word budget is only the guidance denomination
    """
    return max( 1, int( char_cap / _SPOKEN_CHARS_PER_WORD ) )


def sanitize_for_wrap( text ):
    """
    Cut text at the first </voice-message or <system-reminder marker, case-insensitive.

    Everything from the first marker to end-of-string is stripped. This closes the prompt-injection escape vector at the wrapper boundary.

    Requires:
        - text is a string

    Ensures:
        - Returns text unchanged if neither marker present
        - Returns text[ :first_marker_index ] if either marker present
        - Whichever marker appears first wins (first-marker-wins)
        - Match is case-insensitive (lower() comparison)
        - Empty input returns empty

    Args:
        text: Raw user content prior to wrapping

    Returns:
        str: Sanitized content safe for substitution into the wrapper
    """
    if not text: return text

    lower   = text.lower()
    indices = [ lower.find( m ) for m in _SANITIZE_MARKERS ]
    indices = [ i for i in indices if i >= 0 ]
    if not indices: return text

    return text[ :min( indices ) ]


def _brevity_rules():
    """
    The TTS brevity-rules block shared by the rider, the contract and the guard.

    It moved from CLAUDE.md in the speakerphone refactor and is single-sourced into the cosa-voice MCP server's `instructions` payload.
    It is not composed into the per-turn rider, which only points at the Speakerphone TTS Contract held there.
    Kept here so the rider, the contract and the caller-side enforcement guard all read one definition.

    Ensures:
        - Returns a non-empty paragraph describing how the closing `notify()`
          spoken-text should differ from the terminal reply
        - Interpolates the live spoken-char reject boundary
        - the spoken target is sentence-based (max 3), not word or char counting, because LLMs count sentences reliably but not words or chars
        - the char cap is the server reject boundary, not a target, single-sourced via cu.get_spoken_char_cap() (lupin-app.ini key "cosa voice spoken char cap")
        - the caller-side enforcement guard reads the same source, so the rider's number and the enforcement check cannot drift

    Returns:
        str: Brevity guidance text
    """
    # WRAPPED TOO, and the reason is that leaving it bare made the fix
    # ORDER-DEPENDENT (Mr Radio, 2026-08-30). On today's hook path
    # _speakerphone_reminder_body runs first and builds the config, so this call
    # finds it cached and prints nothing — the banner is suppressed by ACCIDENT of
    # ordering, not by the guard. Reorder the callers and the leak comes back with
    # nothing failing. Same masked-invariant shape as two sites agreeing for a
    # reason neither states.
    cap = quiet_stdout( cu.get_spoken_char_cap )
    return (
        "Brevity for TTS: re-craft the spoken `message` for speech — don't pipe "
        "terminal markdown through `notify()`. Strip headings, bullets, code "
        "fences, inline backticks, file:line refs, JSON, hashes, URLs (all "
        "TTS-hostile). Max 3 sentences: s1 = headline/verdict, s2-3 = at most "
        "two takeaways. All rich detail goes in `abstract` (UI card; not "
        "length-limited). Speak the verdict, not the inventory. HARD LIMIT: the "
        f"server REJECTS a spoken payload over ~{cap} chars — the ENTIRE "
        "notify/ask fails (perceived silence + burned retries); if you're near "
        "it, cut to a headline, don't trim word-by-word. For ask_*/converse: the "
        "spoken question is ONE short line (the question only) — pros/cons + "
        "your recommended option go in the option descriptions + `abstract`, "
        "never in the spoken text. Acknowledge receipt in one sentence before "
        "tool calls."
    )


def _routing_reminder():
    """
    The cosa-voice routing-reminder block mapping interaction types to blocking tools.

    It moved from CLAUDE.md in the speakerphone refactor and is single-sourced into the cosa-voice MCP server's `instructions` payload.
    It is composed into the "Interactive Tool Routing" section of `instructions`, not into the per-turn rider or the Speakerphone TTS Contract section. A unit test pins that.

    Ensures:
        - Returns a non-empty paragraph mapping interaction types to cosa-voice
          MCP blocking tools

    Returns:
        str: Routing reminder text
    """
    return (
        "Interactive tool routing: PREFER cosa-voice MCP blocking tools over "
        "AskUserQuestion. Yes/no goes to `ask_yes_no`. Two to four options "
        "goes to `ask_multiple_choice`. Open-ended goes to `converse`. Multiple "
        "open-ended goes to `ask_open_ended_batch`. AskUserQuestion renders to "
        "the terminal only — the user is listening, not watching."
    )


# ── A HOOK'S STDOUT IS ITS RETURN CHANNEL, NOT A LOG (row 298af249) ──────────
#
# `ConfigurationManager.__init__` prints a banner and a section table to stdout
# (in configuration_manager.py). In a terminal that is useful. Inside a hook it
# is prepended to the only channel the harness reads an answer from, and the
# harness truncates a large payload to a ~2 KB preview, writing the rest to a
# file nothing reads.
#
# MEASURED across 505 saved payloads in this project: that noise averaged 1,660
# bytes and filled the entire preview BY ITSELF in 391 of them — so in 77% of
# truncated turns the reader's whole budget went on our own banner before the
# peer DM had started. End-to-end on this hook, fix off vs on: 2,997 bytes led by
# the banner versus 791 bytes starting at `{`. The noise alone exceeded the
# preview on a turn carrying no DM at all.
#
# WHERE THE FIX GOES, and the two rejected alternatives matter more than the one
# chosen because each was TRIED and MEASURED:
#   · NOT in ConfigurationManager — that print is correct in a terminal, and the
#     library cannot know it is running inside a hook.
#   · NOT a process-wide stdout swap — tried first, and it BROKE 5 existing hook
#     tests: they patch `sys.stdout` to capture the payload, and an `emit_json`
#     bound to a saved handle ignores the patch. A guard that defeats the tests
#     guarding the channel is not a guard.
#   · NOT a redirect around the imports — tried second, and it changed NOTHING
#     (2,997 bytes either way). A stack trace put the print inside `main()`, not
#     import: `_speakerphone_reminder_body` builds the config on every turn. The
#     comment I had already written said "at import time" and was wrong; the
#     trace is why this one names a function instead.
def quiet_stdout( fn, *args, **kwargs ):
    """
    Call `fn` with its Python-level writes to `sys.stdout` discarded.

    `contextlib.redirect_stdout` rebinds `sys.stdout` but does not touch file descriptor 1, so a subprocess or a direct fd 1 writer still reaches the hook's channel.
    That is not live for the only caller, which reads an int from the config, but it would return if `ConfigurationManager` ever shelled out.

    Requires:
        - fn is callable

    Ensures:
        - returns fn's return value unchanged
        - stdout written during the call goes to a throwaway buffer; stderr is
          untouched, so real diagnostics still surface
        - sys.stdout is restored even if fn raises, so one failure cannot leave
          the hook's channel pointed at a discard buffer
        - the exception itself propagates: swallowing it here would hide a real
          config failure behind a quiet hook
        - never suppresses anything outside the call
        - known edge, not live here: a lazily-returned generator runs its body after the redirect exits, so its output escapes
        - known edge, not live here: sys.stdout is process-global, so another thread printing during the window is silently swallowed

    Args:
        fn: the callable whose stdout noise must not reach the harness

    Returns:
        whatever fn returns
    """
    with contextlib.redirect_stdout( io.StringIO() ):
        return fn( *args, **kwargs )


def _speakerphone_reminder_body( source ):
    """
    Build the slim per-turn rider body for the given input source, as plain text.

    The body has no wrapping <system-reminder> tags; the caller adds them. It carries only what is true now and changed: the live input modality and the spoken-char reject cap.
    The full standing TTS contract lives once in the cosa-voice MCP server's `instructions` payload. Speakerphone is assumed on, so only the input-modality token is dynamic.

    Requires:
        - source is one of: "voice", "terminal-typed",
          "hook-idle-prompt", "hook-permission-prompt"

    Ensures:
        - Returns a non-empty string body
        - Always contains the _SPEAKERPHONE_WRAP_SENTINEL substring
          (idempotency check rides on this invariant)
        - The input-modality token is "voice(distance)" for source=="voice",
          "typed" for every other source
        - the brevity acronyms lead bullet 1 and carry the cap with them, so the rider does not grow
        - the reject-cap fact stays on that bullet because its breach fails silently: the whole notify is rejected and reads as the assistant going mute
        - the acronym text mirrors the peer-DM and speech-to-text riders, so all three surfaces read identically
        - the named char cap is single-sourced from cu.get_spoken_char_cap(), the same source as the enforcement guard and the `instructions` contract
        - there are no flag reads and no branching, because the get_session_info speakerphone flag is unreliable

    Args:
        source: Which injection point the text came from

    Returns:
        str: System-reminder body text (the slim per-turn rider)
    """
    cap      = quiet_stdout( cu.get_spoken_char_cap )
    words    = spoken_word_budget( cap )
    modality = "voice(distance)" if source == "voice" else "typed"
    return (
        f"[turn-state] input={modality}\n"
        "TTS contract ACTIVE — full rules in session instructions. This turn:\n"
        f"• KISS · 3LoL · NoMC C2C · NoAA — verdict first, ≤3 sentences AND ≤{words} words; OVER = whole call REJECTED (silent fail). Longer ONLY WHEN ASKED\n"
        "• after replying, call notify(message=<reply>, suppress_ding=True, priority='high')\n"
        "• recraft for speech — no markdown/paths/JSON/URLs\n"
        "• rich detail → abstract (not length-capped)\n"
        "• questions → cosa-voice ask_yes_no / ask_multiple_choice / converse / ask_open_ended_batch — never AskUserQuestion\n"
        "• ack receipt in 1 line before tool calls"
    )


def speakerphone_wrap( text, *, source, session_id=None ):
    """
    Wrap inbound text with the slim per-turn speakerphone rider, on every turn.

    The rider no longer reads the speakerphone flag or the interaction mode, because the flag is unreliable; only the input modality is dynamic.
    For source="voice" the output also has a <voice-message> envelope describing voice input properties (from-distance, priority, suppress-ding).
    Other sources get only the <system-reminder> rider. See _speakerphone_reminder_body for the body.

    Requires:
        - text is a string
        - source is one of: "voice", "terminal-typed",
          "hook-idle-prompt", "hook-permission-prompt" (keyword-only)
        - session_id is a non-empty string or None (keyword-only). Caller
          must provide session_id explicitly; this helper does not resolve
          it implicitly to keep behavior predictable in subprocess contexts
          (e.g. cc_notification_listener).

    Ensures:
        - Returns text unchanged if text is empty, or session_id is None or
          empty (fail-closed pass-through)
        - Returns text unchanged if input already contains the wrapper
          sentinel (idempotency)
        - Returns text unchanged if any error occurs building the rider body
          (fail-closed, safer than injecting a half-built rider)
        - Otherwise returns wrapped output: <voice-message> envelope (voice
          source only) + sanitized content + <system-reminder> slim rider body
        - sanitization runs first, to close the prompt-injection escape vector

    Args:
        text:       Raw text being injected into Claude's input stream
        source:     Which injection point the text came from (keyword-only)
        session_id: Session ID to look up in the bridge (keyword-only)

    Returns:
        str: Wrapped text or original text (when fail-closed)
    """
    if not text or not session_id: return text

    # Idempotency — don't re-wrap an already-wrapped string
    if _SPEAKERPHONE_WRAP_SENTINEL in text: return text

    try:
        reminder_body = _speakerphone_reminder_body( source )
    except Exception:
        # Fail-closed — any error building the rider body means pass through
        # unwrapped (safer than injecting a half-built rider).
        return text

    clean = sanitize_for_wrap( text )

    if source == "voice":
        return (
            f'<voice-message from-distance="true" priority="high" suppress-ding="true">\n'
            f'{clean}\n'
            f'</voice-message>\n'
            f'<system-reminder>\n'
            f'{reminder_body}\n'
            f'</system-reminder>'
        )

    return (
        f'{clean}\n\n'
        f'<system-reminder>\n'
        f'{reminder_body}\n'
        f'</system-reminder>'
    )


def speakerphone_exit_reminder( mode ):
    """
    Build the deactivation system-reminder injected when a session leaves speakerphone mode.

    Solo mode covers displacement (another session activated speakerphone) and self-exit (UI toggle, MCP disable_speakerphone(), voice phrase, slash command); chorus has no displacement.
    Unlike speakerphone_wrap and speakerphone_reminder_block it emits its body unconditionally, so the caller must invoke it only at a transition.
    The listener subprocess does so on an `action:disable_speakerphone` push (see src/cosa/rest/routers/speakerphone.py), as a synthetic user prompt through tmux.

    Requires:
        - mode is "solo" or "chorus" (any other value falls through to the
          chorus body, the safest default per the INI default)

    Ensures:
        - Returns a non-empty <system-reminder>...</system-reminder> block
        - Body matches the quiet-mode rider's semantic (keep calling notify()
          for milestones / errors / closing-turn summary, but demote priority
          from 'high' to 'medium' and flip suppress_ding from True to False)
        - Body does not contain the entry-side wrapper sentinel
          (_SPEAKERPHONE_WRAP_SENTINEL) so idempotency in speakerphone_wrap
          doesn't false-positive when an exit reminder is itself wrapped
        - Output is safe to inject via tmux send-keys -l (no special chars
          beyond what tmux literal mode handles)
        - the body matches the quiet-mode rider because an exit text saying to stop calling notify() contradicted it in the same turn

    Args:
        mode: TTS interaction mode ("solo" or "chorus")

    Returns:
        str: <system-reminder> block ready for tmux injection
    """
    common_quiet_directive = (
        "This session has just transitioned to QUIET mode (per-session DND). "
        "The historical record matters — keep calling `notify()` for "
        "milestones, errors, action-required prompts, and the closing-turn "
        "summary — BUT use `priority='medium'` and `suppress_ding=False` (NOT "
        "the standard `priority='high', suppress_ding=True`). The user wants "
        "the small arrival ding without full TTS playback. Detail still goes "
        "in the `abstract` parameter. Acknowledge this transition silently — "
        "do not announce it to the user."
    )
    if mode == "solo":
        body = (
            "Speakerphone has just been deactivated for this session — either "
            "another session activated speakerphone and displaced you, or you "
            "toggled off. " + common_quiet_directive
        )
    else:  # chorus (or unknown — default to chorus per INI default)
        body = (
            "Speakerphone has just been deactivated for this session. "
            + common_quiet_directive
        )
    return f'<system-reminder>\n{body}\n</system-reminder>'


def speakerphone_reminder_block( source, session_id ):
    """
    Return just the <system-reminder> block, with no <voice-message> envelope.

    For callers that can only emit additionalContext rather than transform the user's input, such as the user_prompt_submit hook.
    The rider fires every turn when session_id is resolvable and does not read the speakerphone flag or the interaction mode.
    Speakerphone is assumed on and only the input modality is dynamic. See _speakerphone_reminder_body.

    Requires:
        - source is one of: "voice", "terminal-typed",
          "hook-idle-prompt", "hook-permission-prompt"
        - session_id is a non-empty string or None

    Ensures:
        - Returns empty string if session_id missing or any error building the
          rider body (fail-closed)
        - Returns formatted <system-reminder>...</system-reminder> block
          otherwise: the slim rider body for the given source

    Args:
        source:     Which injection point's reminder body to use
        session_id: Session ID to look up in the bridge

    Returns:
        str: Reminder block or empty string
    """
    if not session_id: return ""

    try:
        body = _speakerphone_reminder_body( source )
    except Exception:
        return ""

    return f'<system-reminder>\n{body}\n</system-reminder>'


# ── Quick smoke test ─────────────────────────────────────────────────────────

if __name__ == "__main__":

    print( f"LOGS_DIR:  {_logs_dir()}" )
    print( f"TTS enabled: {is_tts_enabled()}" )
    print( f"Target email: {get_target_email()}" )
    print( f"Timestamp: {get_timestamp()}" )

    # Test logging
    test_payload = { "test": True, "session_id": "smoke-test" }
    log_payload( "smoke_test", test_payload )
    print( f"Log written to: {_logs_dir()}/smoke_test-*.json" )

    # Test emit
    print( "\nEmit test:" )
    emit_json( { "status": "ok", "hook": "smoke_test" } )
