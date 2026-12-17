#!/usr/bin/env python3
"""
Shared agent notification dispatcher for COSA agents.

Encapsulates the common async wrapper and notification dispatch pattern shared by every agent's cosa_interface module. All methods use asyncio.to_thread() to bridge the blocking notification API with async agent orchestrators.

Example:
    dispatcher = AgentNotificationDispatcher( agent_type="deep.research" )
    await dispatcher.notify_progress( "Starting research..." )
    approved  = await dispatcher.ask_confirmation( "Proceed?" )
    feedback  = await dispatcher.get_feedback( "Any preferences?" )
    selection = await dispatcher.present_choices( questions, timeout=120 )

    # For role-aware agents (SWE Team):
    dispatcher = AgentNotificationDispatcher(
        agent_type="swe", supports_role=True, default_priority="high"
    )
    await dispatcher.notify_progress( "Planning...", role="lead" )
"""

import asyncio
import json
import logging
from contextvars import ContextVar
from typing import NamedTuple, Optional

from lupin_cli.notifications.notification_models import (
    NotificationRequest,
    AsyncNotificationRequest,
    NotificationResponse,
    NotificationType,
    NotificationPriority,
    ResponseType
)
from lupin_cli.notifications.notify_user_sync import notify_user_sync as _notify_user_sync
from lupin_cli.notifications.notify_user_async import notify_user_async as _notify_user_async
from cosa.utils.notification_utils import format_questions_for_tts, convert_open_ended_batch_for_api, convert_questions_for_api, extract_qualifier_comment
from cosa.agents.utils.sender_id import build_sender_id
from cosa.rest.task_promotion_gate import answer_posted_by_the_operator

logger = logging.getLogger( __name__ )


# =============================================================================
# Per-task dispatch context (concurrent-job isolation, OOS Phase 4 backlog #1)
# =============================================================================
#
# ContextVars carry per-asyncio-task / per-thread state so concurrent agentic
# jobs of the same type don't clobber each other's sender_id / target_user /
# session_name when emitting notifications. Each pool worker's `asyncio.run()`
# creates an isolated context; jobs set these vars at execution start and the
# dispatcher reads them in priority over `self.*` instance state.
#
# Without these, the legacy "module-global SENDER_ID + shared dispatcher
# instance" pattern races: two concurrent DR jobs both write
# `cosa_interface.SENDER_ID`, and the most-recently-launched job's value
# leaks onto the earlier still-running job's notifications. Symptom seen in
# 2026-04-28 RUN 2 logs: dr-de05b9d0's notifications carried dr-d5e4408a's
# sender_id.
#
# Reset semantics: callers should use `.set(value)` and store the returned
# token, then `.reset(token)` at job end to restore the prior context. In
# practice agentic jobs run in fresh asyncio.run() contexts per worker
# thread, so the reset is mostly cosmetic — but explicit cleanup is good
# practice and prevents leaks if the same thread runs multiple jobs.
ctx_sender_id    : ContextVar[ Optional[ str ] ] = ContextVar( "agent_dispatcher_sender_id",    default=None )
ctx_target_user  : ContextVar[ Optional[ str ] ] = ContextVar( "agent_dispatcher_target_user",  default=None )
ctx_session_name : ContextVar[ Optional[ str ] ] = ContextVar( "agent_dispatcher_session_name", default=None )
ctx_session_id   : ContextVar[ Optional[ str ] ] = ContextVar( "agent_dispatcher_session_id",   default=None )


def set_dispatch_context(
    sender_id    : Optional[ str ] = None,
    target_user  : Optional[ str ] = None,
    session_name : Optional[ str ] = None,
    session_id   : Optional[ str ] = None,
) -> dict:
    """
    Set the per-task dispatch context for this asyncio task / thread.

    Use this rather than changing module-level `SENDER_ID`, `TARGET_USER` or `SESSION_NAME`
    inside the agentic pool. Concurrent jobs share those globals and the shared `_dispatcher`,
    so writing to them leaks state across jobs. ContextVars isolate each task.

    Requires:
        - At least one of sender_id, target_user, session_name, session_id is provided.
          (None values are skipped — only set what's provided.)

    Ensures:
        - Each provided value is stored in its corresponding ContextVar.
        - Returns a dict of {var_name: token} that callers can pass to
          `reset_dispatch_context()` for explicit teardown.

    Args:
        sender_id    : Per-task sender_id override (None = leave ContextVar unchanged).
        target_user  : Per-task target_user override.
        session_name : Per-task session_name override.
        session_id   : Per-task session id, the sender suffix of a role-aware dispatcher.

    Returns:
        dict[str, contextvars.Token]: Tokens for resetting the ContextVars
            via `reset_dispatch_context()`. Pool workers running a single
            job typically don't need to reset (the asyncio.run() context
            ends when the worker finishes), but explicit cleanup is good
            hygiene.
    """
    tokens = { }
    if sender_id is not None:
        tokens[ "sender_id" ] = ctx_sender_id.set( sender_id )
    if target_user is not None:
        tokens[ "target_user" ] = ctx_target_user.set( target_user )
    if session_name is not None:
        tokens[ "session_name" ] = ctx_session_name.set( session_name )
    if session_id is not None:
        tokens[ "session_id" ] = ctx_session_id.set( session_id )
    return tokens


def reset_dispatch_context( tokens: dict ) -> None:
    """
    Reset the per-task dispatch context to its prior state.

    Args:
        tokens: dict returned by `set_dispatch_context()`.

    Ensures:
        - Each ContextVar is reset to the value it held before the matching
          set_dispatch_context() call.
        - Missing keys in `tokens` are silently skipped.
    """
    if "sender_id" in tokens:
        ctx_sender_id.reset( tokens[ "sender_id" ] )
    if "target_user" in tokens:
        ctx_target_user.reset( tokens[ "target_user" ] )
    if "session_name" in tokens:
        ctx_session_name.reset( tokens[ "session_name" ] )
    if "session_id" in tokens:
        ctx_session_id.reset( tokens[ "session_id" ] )


def answer_source_of( response ):
    """
    Say who gave the answer a response carries.

    The operator test is the promotion gate's own, `answer_posted_by_the_operator`.
    So a stored answer counts as a person's only when the gate would count it as the operator's.
    The result is "default", "human", "not_operator" or "unattributed".

    Requires:
        - response has default_used and answered_by, as a NotificationResponse does

    Ensures:
        - "default" when the server applied the question's default, whatever else the response carries
        - "human" iff the promotion gate's predicate accepts the response's stamp
        - "not_operator" when a stamp is present and the gate's predicate refuses it, such as an API-key answer
        - "unattributed" when there is no stamp
    """
    if response.default_used: return "default"
    if not response.answered_by: return "unattributed"
    return "human" if answer_posted_by_the_operator( response.answered_by ) else "not_operator"


class ConfirmationAnswer( NamedTuple ):
    """
    One answer to a yes/no card, kept whole.

    The stance is "yes", "no" or "neither". It is None when the text is not one of those shapes.
    The comment is the qualifier typed with the answer, or None.
    The raw text is the response value exactly as the card returned it.
    The source says who gave it.
    It is "human" when the server stamped a person who posted the answer.
    It is "default" when the server applied the question's default, as it does for an offline user.
    It is "not_operator" when a stamp is present but the promotion gate would not count it as the operator's, such as an API-key answer.
    It is "unattributed" when nobody was stamped, as with a test double or a server that predates the stamp.
    The answered_by dict is the server's stamp, or None.
    """

    stance      : Optional[ str ]
    comment     : Optional[ str ]
    raw         : str
    source      : str = "unattributed"
    answered_by : Optional[ dict ] = None

    @property
    def approved( self ):
        """Say whether the raw text starts with "yes", the bool ask_confirmation has always returned."""
        return self.raw.lower().strip().startswith( "yes" )


# Row 1b3202de (F9): get_feedback returns a string and present_choices a dict, so who gave the answer
# travels beside them in a ContextVar. A ContextVar is per task, so concurrent jobs sharing one
# dispatcher never read each other's answer source.
_last_ask_answer_source = ContextVar( "last_ask_answer_source", default=None )


def take_last_ask_answer_source():
    """
    Return and forget who gave the latest open-ended or multiple-choice answer.

    Requires:
        - called from the task that awaited get_feedback or present_choices

    Ensures:
        - returns "human", "default", "not_operator" or "unattributed", as answer_source_of decided it for that answer
        - returns None when no such ask has answered in this task, or when the ask raised: a timeout, an empty selection or an unreachable gate leaves no label
        - a second call returns None
    """
    source = _last_ask_answer_source.get()
    _last_ask_answer_source.set( None )
    return source


def _prepend_operator_routing( abstract: Optional[ str ], original_target: str ) -> str:
    """
    Prefix an abstract with an operator-routing context line.

    The operator answering a voice gate then understands they are acting on behalf of a service account.
    """
    header = f"**Operator routing**: originally owned by `{original_target}`"
    if not abstract:
        return header
    return f"{header}\n\n{abstract}"


class AgentNotificationDispatcher:
    """
    Shared async notification dispatcher for COSA agents.

    Configurable via constructor for agent-specific behavior:
    - agent_type: Sender identity prefix (e.g., "deep.research")
    - default_priority: Default notification priority level
    - supports_role: Whether this agent uses role-aware sender IDs

    Attributes:
        sender_id: Current sender_id string (mutable for runtime suffixes)
        session_name: Optional session name for UI display
        session_id: Optional session ID for role-aware agents
    """

    def __init__(
        self,
        agent_type: str,
        default_priority: str = "medium",
        supports_role: bool = False,
        default_suffix: str = None
    ):
        """
        Initialize the dispatcher.

        Requires:
            - agent_type is a non-empty string

        Ensures:
            - Dispatcher ready to send notifications
            - sender_id computed from agent_type + auto-detected project

        Args:
            agent_type: Agent identifier prefix (e.g., "deep.research", "swe")
            default_priority: Default priority for blocking calls ("medium", "high")
            supports_role: If True, methods accept a `role` parameter for role-aware sender IDs
            default_suffix: Optional default suffix for sender_id (e.g., "cli")
        """
        self.agent_type       = agent_type
        self.default_priority = default_priority
        self.supports_role    = supports_role
        self.default_suffix   = default_suffix

        # Mutable state — job.py callers can modify these at runtime
        self.sender_id    = build_sender_id( agent_type, suffix=default_suffix )
        self.session_name = None
        self.session_id   = None  # For role-aware agents (SWE Team)
        self.target_user  = None  # Set by job.py callers at runtime

    def build_sender_id( self, suffix: str = None ) -> str:
        """
        Rebuild sender_id with an optional new suffix.

        Useful when job.py needs to append a job hash:
            dispatcher.sender_id = dispatcher.build_sender_id( suffix=self.id_hash )

        Args:
            suffix: Optional suffix (replaces default_suffix for this call)

        Returns:
            str: Newly constructed sender_id
        """
        return build_sender_id( self.agent_type, suffix=suffix or self.default_suffix )

    def _resolve_sender_id( self, role: str = None ) -> str:
        """
        Resolve the sender_id for a notification call.

        Priority: a role-aware agent with a role builds a role-specific sender_id, suffixed by the `ctx_session_id` ContextVar or else `self.session_id`. Otherwise the `ctx_sender_id` ContextVar wins (per-task isolation, set by job execution). Otherwise `self.sender_id` applies (the instance default for CLI and single-job paths).
        The role-aware path comes first because its role-suffixed id is orthogonal to the per-job sender. The ContextVar takes priority over instance state so concurrent agentic-pool jobs never see each other's sender_id leaking through the shared dispatcher instance.

        Args:
            role: Optional role name for role-aware agents

        Returns:
            str: Resolved sender_id
        """
        if self.supports_role and role:
            suffix     = None
            session_id = ctx_session_id.get() or self.session_id
            if session_id:
                # Strip user-scope suffix (::user_id) — only the base hash is needed
                suffix = session_id.split( "::" )[ 0 ] if "::" in session_id else session_id
            return build_sender_id( f"{self.agent_type}.{role}", suffix=suffix )
        ctx_value = ctx_sender_id.get()
        if ctx_value is not None:
            return ctx_value
        return self.sender_id

    def _resolve_target_user( self ) -> Optional[ str ]:
        """
        Resolve the target_user for a notification call.

        Priority: ContextVar > self.target_user > None. ContextVar set by
        agentic jobs at execution start; self.target_user is the legacy
        instance attribute mutated by single-job CLI / non-pool callers.
        """
        ctx_value = ctx_target_user.get()
        if ctx_value is not None:
            return ctx_value
        return self.target_user

    def _resolve_session_name( self, override: Optional[ str ] = None ) -> Optional[ str ]:
        """
        Resolve session_name for a notification call.

        Priority: explicit override arg > ContextVar > self.session_name.
        Per-call override wins (callers that want a one-off session name);
        ContextVar wins over instance state for per-task isolation.
        """
        if override is not None:
            return override
        ctx_value = ctx_session_name.get()
        if ctx_value is not None:
            return ctx_value
        return self.session_name

    def _resolve_routing( self, target_user: Optional[ str ] ) -> tuple:
        """
        Resolve the effective target_user for a blocking voice call.

        When target_user is a configured service account and an operator fallback is configured, swap to the operator so TTS reaches a human. Service accounts have no WebSocket sessions, so a blocking call to one would make /api/notify answer 503.
        It reads two INI keys, cached on first call. `voice gate operator email` is a str, and blank disables rerouting. `voice gate service accounts` is a comma-separated list of emails.

        Args:
            target_user: The user the caller originally intended to notify.

        Returns:
            tuple: ( effective_target, was_redirected, original_target )
                   - effective_target is the email the request should hit
                   - was_redirected is True iff a swap happened
                   - original_target is the input target_user unchanged
        """
        if not target_user:
            return ( target_user, False, target_user )

        # Lazy config load — ConfigurationManager is a global singleton so we
        # only actually parse the INI once per process.
        try:
            from cosa.config.configuration_manager import ConfigurationManager
            cfg = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
            operator = cfg.get( "voice gate operator email", default=None, return_type="string" ) or ""
            accounts_raw = cfg.get( "voice gate service accounts", default=None, return_type="string" ) or ""
        except Exception as e:
            # Never let a config read failure block notification dispatch.
            logger.warning( f"_resolve_routing config read failed: {e}" )
            return ( target_user, False, target_user )

        operator = operator.strip()
        if not operator:
            return ( target_user, False, target_user )

        service_set = { a.strip().lower() for a in accounts_raw.split( "," ) if a.strip() }
        if target_user.lower() in service_set:
            print( f"[NOTIFY] Operator routing: {target_user} (service account) → {operator}" )
            return ( operator, True, target_user )

        return ( target_user, False, target_user )

    # =========================================================================
    # Primary Interface Methods
    # =========================================================================

    async def notify_progress(
        self,
        message: str,
        priority: str = None,
        abstract: Optional[ str ] = None,
        session_name: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        queue_name: Optional[ str ] = None,
        progress_group_id: Optional[ str ] = None,
        role: str = None
    ) -> None:
        """
        Send fire-and-forget progress notification.

        Non-blocking — runs in thread pool to avoid blocking event loop.

        Args:
            message: Progress message to announce
            priority: "low", "medium", "high", or "urgent" (default: self.default_priority)
            abstract: Optional supplementary context (markdown, URLs)
            session_name: Optional human-readable session name for UI display
            job_id: Optional agentic job ID for routing to job cards
            queue_name: Optional queue where job is running
            progress_group_id: Optional progress group ID for in-place DOM updates
            role: Optional agent role (for role-aware dispatchers)
        """
        try:
            request = AsyncNotificationRequest(
                message           = message,
                notification_type = NotificationType.PROGRESS,
                priority          = NotificationPriority( priority or self.default_priority ),
                sender_id         = self._resolve_sender_id( role ),
                target_user       = self._resolve_target_user(),
                abstract          = abstract,
                session_name      = self._resolve_session_name( session_name ),
                job_id            = job_id,
                queue_name        = queue_name,
                progress_group_id = progress_group_id,
            )

            await asyncio.to_thread( _notify_user_async, request )

        except Exception as e:
            logger.warning( f"Failed to send progress notification: {e}" )

    async def ask_confirmation(
        self,
        question: str,
        default: str = "no",
        timeout: int = 60,
        abstract: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        role: str = None,
        priority: str = None
    ) -> bool:
        """
        Ask a yes/no question and return boolean result.

        A thin wrapper over ask_confirmation_answer, so the stance and comment are available to callers that want them.

        Requires:
            - the arguments of ask_confirmation_answer

        Ensures:
            - returns the answer's approved value: True exactly when the raw answer, lowercased and stripped, starts with "yes"
            - raises whatever ask_confirmation_answer raises

        Args:
            question: The yes/no question to ask
            default: Default answer if timeout ("yes" or "no")
            timeout: Seconds to wait for response
            abstract: Optional supplementary context
            job_id: Optional job ID for routing
            role: Optional agent role (for role-aware dispatchers)
            priority: "low"/"medium"/"high"/"urgent" (default: "high" for blocking calls)

        Returns:
            bool: True if user said yes, False otherwise
        """
        answer = await self.ask_confirmation_answer(
            question, default=default, timeout=timeout, abstract=abstract, job_id=job_id, role=role, priority=priority
        )
        return answer.approved

    async def ask_confirmation_answer(
        self,
        question: str,
        default: str = "no",
        timeout: int = 60,
        abstract: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        role: str = None,
        priority: str = None
    ) -> ConfirmationAnswer:
        """
        Ask a yes/no question and return the whole answer: stance, comment and raw text.

        Args:
            question: The yes/no question to ask
            default: Default answer if timeout ("yes" or "no")
            timeout: Seconds to wait for response
            abstract: Optional supplementary context
            job_id: Optional job ID for routing
            role: Optional agent role (for role-aware dispatchers)
            priority: "low"/"medium"/"high"/"urgent" (default: "high" for blocking calls)

        Returns:
            ConfirmationAnswer: stance and comment parsed by extract_qualifier_comment, the raw text, and who gave it (source, answered_by)

        Raises:
            VoiceGateTimeoutError: when the question was asked and no answer was received
            VoiceGateUnreachableError: when an unexpected error broke the asking itself
        """
        try:
            effective_target, was_redirected, original_target = self._resolve_routing( self._resolve_target_user() )
            if was_redirected:
                abstract = _prepend_operator_routing( abstract, original_target )
            request = NotificationRequest(
                message           = question,
                response_type     = ResponseType.YES_NO,
                notification_type = NotificationType.CUSTOM,
                priority          = NotificationPriority( priority or self.default_priority or "high" ),
                timeout_seconds   = timeout,
                response_default  = default,
                sender_id         = self._resolve_sender_id( role ),
                target_user       = effective_target,
                abstract          = abstract,
                job_id            = job_id,
            )

            response: NotificationResponse = await asyncio.to_thread( _notify_user_sync, request )

            if response.exit_code == 0 and response.response_value:
                stance, comment = extract_qualifier_comment( response.response_value )
                source          = answer_source_of( response )
                return ConfirmationAnswer( stance=stance, comment=comment, raw=response.response_value, source=source, answered_by=response.answered_by )

            # exit_code == 2 is the MCP server's explicit "user-unavailable timeout"
            # signal. Raise VoiceGateTimeoutError so checkpoint-resume can trigger
            # a clean stall instead of silently falling back to the default.
            # (Session 9056c113 Phase 1 — doc 16). Lazy import to avoid circular
            # dependency (TFE state imports utils).
            if response.exit_code == 2:
                from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
                raise VoiceGateTimeoutError(
                    phase   = "confirmation",
                    message = f"ask_confirmation timeout after {timeout}s — MCP exit_code=2"
                )

            # Bug 12 (2026-04-16): any other non-0 exit code (HTTP 503 "User is
            # offline", connection errors, etc.) is a "no answer received"
            # condition for the orchestrator — NOT an explicit user decline.
            # Raise so checkpoint-resume fires instead of silently applying
            # the default. Mirrors present_choices catch-all (line ~453).
            from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
            raise VoiceGateTimeoutError(
                phase   = "confirmation",
                message = (
                    f"ask_confirmation received no answer "
                    f"(exit_code={response.exit_code}, status={response.status}) "
                    f"after {timeout}s"
                )
            )

        except Exception as e:
            # VoiceGateTimeoutError must propagate up to the orchestrator gates;
            # don't swallow it here.
            from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
            if isinstance( e, VoiceGateTimeoutError ):
                raise
            # Bug 13 (2026-04-16): Pydantic ValidationError fires BEFORE the MCP
            # call (e.g. abstract > 5000 chars). Pre-MCP failures also mean
            # "voice gate could not fire" — raise VoiceGateTimeoutError so the
            # orchestrator stalls with a checkpoint instead of silently
            # applying the default. Matches Bug 12 stall philosophy.
            from pydantic import ValidationError
            if isinstance( e, ( ValidationError, ConnectionError ) ):
                raise VoiceGateTimeoutError(
                    phase   = "confirmation",
                    message = f"ask_confirmation pre-MCP failure ({type( e ).__name__}): {str( e )[:200]}"
                )
            # An unexpected error means the asking broke and nobody answered. Returning
            # `default` would present it to the caller as the user's answer and skip the
            # caller's own unattended_default. It is not a timeout either: the question
            # may never have been asked. Raise the type that says so.
            logger.warning( f"ask_confirmation failed: {e}" )
            from cosa.agents.test_fix_expediter.state import VoiceGateUnreachableError
            raise VoiceGateUnreachableError( "confirmation", e )

    async def get_feedback(
        self,
        prompt: str,
        timeout: int = 300,
        job_id: Optional[ str ] = None,
        role: str = None,
        priority: str = None,
        response_default: Optional[ str ] = None
    ) -> Optional[ str ]:
        """
        Get open-ended feedback from user via voice.

        Args:
            prompt: Text to speak to the user
            timeout: Maximum seconds to wait
            job_id: Optional job ID for routing to job cards
            role: Optional agent role (for role-aware dispatchers)
            priority: "low"/"medium"/"high"/"urgent" (default: "high" for blocking calls)
            response_default: If set and the user is offline, /api/notify returns 200
                              with default rather than 503. Leave None to preserve
                              the 503-for-offline behavior (caller handles stall).

        Returns:
            str or None: User's transcribed voice response
        """
        try:
            effective_target, was_redirected, _original_target = self._resolve_routing( self._resolve_target_user() )
            request = NotificationRequest(
                message           = prompt,
                response_type     = ResponseType.OPEN_ENDED,
                notification_type = NotificationType.CUSTOM,
                priority          = NotificationPriority( priority or self.default_priority or "high" ),
                timeout_seconds   = timeout,
                response_default  = response_default,
                sender_id         = self._resolve_sender_id( role ),
                target_user       = effective_target,
                job_id            = job_id,
            )

            _last_ask_answer_source.set( None )
            response: NotificationResponse = await asyncio.to_thread( _notify_user_sync, request )

            if response.exit_code == 0:
                _last_ask_answer_source.set( answer_source_of( response ) )
                return response.response_value

            # exit_code == 2 is the MCP server's explicit "user-unavailable
            # timeout" signal. Raise VoiceGateTimeoutError so checkpoint-resume
            # can trigger a clean stall instead of silently returning None.
            if response.exit_code == 2:
                from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
                raise VoiceGateTimeoutError(
                    phase   = "feedback",
                    message = f"get_feedback timeout after {timeout}s — MCP exit_code=2"
                )

            # Bug 12 (2026-04-16): any other non-0 exit code (HTTP 503 "User is
            # offline", connection errors, etc.) is a "no answer received"
            # condition for the orchestrator. Raise so checkpoint-resume fires
            # instead of silently returning None. Mirrors present_choices
            # catch-all and ask_confirmation Bug 12 fix.
            from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
            raise VoiceGateTimeoutError(
                phase   = "feedback",
                message = (
                    f"get_feedback received no answer "
                    f"(exit_code={response.exit_code}, status={response.status}) "
                    f"after {timeout}s"
                )
            )

        except Exception as e:
            # VoiceGateTimeoutError must propagate up to the orchestrator gates;
            # don't swallow it here.
            from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
            if isinstance( e, VoiceGateTimeoutError ):
                raise
            # Bug 13 (2026-04-16): Pre-MCP ValidationError → stall, not silent default.
            from pydantic import ValidationError
            if isinstance( e, ( ValidationError, ConnectionError ) ):
                raise VoiceGateTimeoutError(
                    phase   = "feedback",
                    message = f"get_feedback pre-MCP failure ({type( e ).__name__}): {str( e )[:200]}"
                )
            logger.warning( f"get_feedback failed: {e}" )
            return None

    async def present_choices(
        self,
        questions: list,
        timeout: int = 120,
        title: Optional[ str ] = None,
        abstract: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        role: str = None,
        priority: str = None,
        response_default: Optional[ str ] = None,
        response_options_extra: Optional[ dict ] = None
    ) -> dict:
        """
        Present multiple-choice questions and get user's selection.

        Args:
            questions: List of question objects with options
            timeout: Seconds to wait for response
            title: Optional title for the notification
            abstract: Optional supplementary context
            job_id: Optional job ID for routing to job cards
            role: Optional agent role (for role-aware dispatchers)
            priority: "low"/"medium"/"high"/"urgent" (default: "high" for blocking calls)
            response_default: If set and the user is offline, /api/notify returns 200
                              with this default rather than 503. Pass literal "{}"
                              (empty JSON) for the clean-stall path — dispatcher
                              interprets empty answers as timeout via Bug 7
                              normalization → VoiceGateTimeoutError.
            response_options_extra: Optional keys merged into the ask's response_options beside
                              "questions" (the review card sets "review_card" here). None adds nothing.

        Returns:
            dict: {"answers": {...}} with selections keyed by header
        """
        return await self._ask_for_answers( "present_choices", timeout, abstract, lambda: dict(
            message          = format_questions_for_tts( questions ),
            response_type    = ResponseType.MULTIPLE_CHOICE,
            priority         = NotificationPriority( priority or self.default_priority or "high" ),
            response_default = response_default,
            response_options = { **convert_questions_for_api( questions ), **( response_options_extra or {} ) },
            sender_id        = self._resolve_sender_id( role ),
            title            = title,
            job_id           = job_id,
        ) )

    async def edit_texts(
        self,
        questions: list,
        message: str,
        timeout: int = 120,
        title: Optional[ str ] = None,
        abstract: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        priority: str = "high"
    ) -> dict:
        """
        Show one card of text boxes, each filled in with a text the person may change.

        Requires:
            - questions are { header, question, default_value }, with headers that differ
            - message is the one sentence that is spoken

        Ensures:
            - returns { "answers": { header: text } }, with an empty dict when the card could not be read
            - the auto-answer proxy never answers the card

        Raises:
            - VoiceGateTimeoutError when nobody answers, or the card cannot be delivered
        """
        return await self._ask_for_answers( "edit_texts", timeout, abstract, lambda: dict(
            message          = message,
            response_type    = ResponseType.OPEN_ENDED_BATCH,
            priority         = NotificationPriority( priority ),
            response_options = convert_open_ended_batch_for_api( questions ),
            sender_id        = self._resolve_sender_id(),
            title            = title,
            job_id           = job_id,
            human_only       = True,
        ) )

    async def _ask_for_answers( self, asked_by, timeout, abstract, make_fields ):
        """
        Send a card whose reply is a set of answers, and wait for them.

        Requires:
            - asked_by is the public method's name, for the messages
            - make_fields returns the rest of NotificationRequest's fields; it runs in here, so bad input fails as sending does

        Ensures:
            - returns the reply's dict, { "answers": { header: answer } }
            - leaves who answered for take_last_ask_answer_source
            - returns { "answers": {} } when sending failed in a way that is neither a refusal nor a lost connection

        Raises:
            - VoiceGateTimeoutError when no answer came, every answer was empty, or the card could not be sent
        """
        try:
            effective_target, was_redirected, original_target = self._resolve_routing( self._resolve_target_user() )
            if was_redirected:
                abstract = _prepend_operator_routing( abstract, original_target )

            request = NotificationRequest(
                notification_type = NotificationType.CUSTOM,
                timeout_seconds   = timeout,
                target_user       = effective_target,
                abstract          = abstract,
                **make_fields()
            )

            _last_ask_answer_source.set( None )
            response: NotificationResponse = await asyncio.to_thread( _notify_user_sync, request )

            if response.exit_code == 0 and response.response_value:
                try:
                    parsed = json.loads( response.response_value )
                except json.JSONDecodeError:
                    _last_ask_answer_source.set( answer_source_of( response ) )
                    return { "answers": { "response": response.response_value } }

                # Defensive normalization (Session 2026-04-15): treat an empty
                # answers payload as a no-answer timeout, not an explicit empty
                # selection. Users never click "submit with nothing selected";
                # an empty dict means the MCP returned exit_code=0 before the
                # human interacted (observed with 3s timeout regression). This
                # keeps VoiceGateTimeoutError as the single signal for "no
                # answer" so checkpoint-resume fires reliably.
                answers = parsed.get( "answers", {} ) if isinstance( parsed, dict ) else {}
                if not answers or all( not v for v in answers.values() ):
                    from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
                    raise VoiceGateTimeoutError(
                        phase     = "choices",
                        message   = (
                            f"{asked_by} returned empty answers after {timeout}s — "
                            f"treating as no-response timeout"
                        ),
                        delivered = True,   # exit_code 0 came back → the ask reached a human, who did not answer (row 38a0b373)
                    )
                _last_ask_answer_source.set( answer_source_of( response ) )
                return parsed

            # exit_code == 2 is the MCP server's explicit timeout signal.
            # Raise VoiceGateTimeoutError for checkpoint-resume.
            if response.exit_code == 2:
                from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
                raise VoiceGateTimeoutError(
                    phase     = "choices",
                    message   = f"{asked_by} timeout after {timeout}s — MCP exit_code=2",
                    delivered = True,   # exit_code 2 is the MCP's own timeout signal → the ask reached the MCP/human (row 38a0b373)
                )

            # Catch-all (no response value at all): also treat as timeout so
            # checkpoint-resume applies instead of silently falling through
            # to an empty-selection completion.
            from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
            raise VoiceGateTimeoutError(
                phase   = "choices",
                message = f"{asked_by} returned no response after {timeout}s"
            )

        except Exception as e:
            from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
            if isinstance( e, VoiceGateTimeoutError ):
                raise
            # Bug 13 (2026-04-16): Pydantic ValidationError (e.g. abstract > 5000
            # chars on large TFE proposal lists) fires BEFORE the MCP call, so the
            # voice gate never reaches the user. Swallowing to empty-answers
            # masquerades as "user selected nothing" and the job wrongly finalizes
            # `status=completed` (observed in tfe-e4c73d5c on 2026-04-16). Treat
            # pre-MCP failures as "voice gate unreachable" and raise
            # VoiceGateTimeoutError so the orchestrator stalls with a checkpoint.
            from pydantic import ValidationError
            if isinstance( e, ( ValidationError, ConnectionError ) ):
                raise VoiceGateTimeoutError(
                    phase   = "choices",
                    message = f"{asked_by} pre-MCP failure ({type( e ).__name__}): {str( e )[:200]}"
                )
            logger.warning( f"{asked_by} failed: {e}" )
            return { "answers": {} }


_UNSET = object()


def make_interface_functions( namespace, notify_extras=(), ask_extras=(), feedback_extras=(), choices_extras=(), push_session_name=True ):
    """
    Build the four async wrappers an agent's cosa_interface module exposes.

    Each wrapper copies the module's identity onto the module's dispatcher, then awaits one dispatcher method.
    Everything is read from `namespace` on every call, never captured, because callers assign `SENDER_ID`, `TARGET_USER` and `SESSION_NAME` at run time and tests patch `_dispatcher`.

    Requires:
        - namespace is the calling module's globals(), holding _dispatcher, SENDER_ID and TARGET_USER
        - namespace also holds SESSION_NAME when push_session_name is True
        - each *_extras is a tuple naming the optional keywords that wrapper forwards, drawn from priority, response_default and progress_group_id

    Ensures:
        - Returns ( notify_progress, ask_confirmation, get_feedback, present_choices ), all coroutine functions
        - Each wrapper forwards its named extras on every call (None when the caller gave none) and nothing else
        - An extra the module does not forward raises TypeError when the caller passes it, even as None
        - Only notify_progress copies SESSION_NAME onto the dispatcher, and only when push_session_name is True
    """

    def extras_for( fn_name, supported, given ):
        for name, value in given.items():
            if value is not _UNSET and name not in supported:
                raise TypeError( f"{fn_name}() got an unexpected keyword argument '{name}'" )
        return { name: ( None if given[ name ] is _UNSET else given[ name ] ) for name in supported }

    def push_identity( dispatcher ):
        dispatcher.sender_id   = namespace[ "SENDER_ID" ]
        dispatcher.target_user = namespace[ "TARGET_USER" ]

    async def notify_progress(
        message: str,
        priority: str = "medium",
        abstract: Optional[ str ] = None,
        session_name: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        queue_name: Optional[ str ] = None,
        progress_group_id: Optional[ str ] = _UNSET
    ) -> None:
        """
        Send fire-and-forget progress notification.

        Non-blocking: the dispatcher runs it in a thread pool.
        """
        extras     = extras_for( "notify_progress", notify_extras, { "progress_group_id": progress_group_id } )
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        if push_session_name: dispatcher.session_name = namespace[ "SESSION_NAME" ]
        await dispatcher.notify_progress(
            message, priority=priority, abstract=abstract,
            session_name=session_name, job_id=job_id, queue_name=queue_name, **extras
        )

    async def ask_confirmation(
        question: str,
        default: str = "no",
        timeout: int = 60,
        abstract: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        priority: Optional[ str ] = _UNSET
    ) -> bool:
        """Ask a yes/no question and return boolean result."""
        extras     = extras_for( "ask_confirmation", ask_extras, { "priority": priority } )
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        return await dispatcher.ask_confirmation(
            question, default=default, timeout=timeout, abstract=abstract, job_id=job_id, **extras
        )

    async def get_feedback(
        prompt: str,
        timeout: int = 300,
        job_id: Optional[ str ] = None,
        priority: Optional[ str ] = _UNSET,
        response_default: Optional[ str ] = _UNSET
    ) -> Optional[ str ]:
        """Get open-ended feedback from user via voice."""
        extras     = extras_for( "get_feedback", feedback_extras, { "priority": priority, "response_default": response_default } )
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        return await dispatcher.get_feedback( prompt, timeout=timeout, job_id=job_id, **extras )

    async def present_choices(
        questions: list,
        timeout: int = 120,
        title: Optional[ str ] = None,
        abstract: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        priority: Optional[ str ] = _UNSET,
        response_default: Optional[ str ] = _UNSET
    ) -> dict:
        """Present multiple-choice questions and get user's selection."""
        extras     = extras_for( "present_choices", choices_extras, { "priority": priority, "response_default": response_default } )
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        return await dispatcher.present_choices(
            questions, timeout=timeout, title=title, abstract=abstract, job_id=job_id, **extras
        )

    wrappers = ( notify_progress, ask_confirmation, get_feedback, present_choices )
    for wrapper in wrappers:
        wrapper.__module__ = namespace[ "__name__" ]
    return wrappers


def make_role_interface_functions( namespace ):
    """
    Build the five async wrappers of a role-aware agent's cosa_interface module.

    The SWE team sends each notification under a role of its own, so its module has no SENDER_ID and takes role as its second parameter.
    Each wrapper copies the module's session id and target user onto the module's dispatcher, then awaits one dispatcher method with the role.
    Everything is read from `namespace` on every call, never captured, because callers assign SESSION_ID, SESSION_NAME and TARGET_USER at run time and tests patch `_dispatcher`.

    Requires:
        - namespace is the calling module's globals(), holding _dispatcher, SESSION_ID, SESSION_NAME and TARGET_USER

    Ensures:
        - Returns ( notify_progress, ask_confirmation, request_decision, get_feedback, ask_confirmation_answer ), all coroutine functions
        - ask_confirmation_answer takes the arguments of ask_confirmation and returns the dispatcher's ConfirmationAnswer
        - Each takes its text first and role second, so a positional call such as ask_confirmation( question, role, default, timeout, abstract ) keeps working
        - Only notify_progress copies SESSION_NAME onto the dispatcher
        - request_decision awaits the dispatcher's present_choices
    """

    def push_identity( dispatcher ):
        dispatcher.session_id  = namespace[ "SESSION_ID" ]
        dispatcher.target_user = namespace[ "TARGET_USER" ]

    async def notify_progress(
        message: str,
        role: str = "lead",
        priority: str = "medium",
        abstract: Optional[ str ] = None,
        session_name: Optional[ str ] = None,
        job_id: Optional[ str ] = None,
        queue_name: Optional[ str ] = None,
        progress_group_id: Optional[ str ] = None,
    ) -> None:
        """Send a fire-and-forget progress notification from one agent role."""
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        dispatcher.session_name = namespace[ "SESSION_NAME" ]
        await dispatcher.notify_progress(
            message, priority=priority, abstract=abstract,
            session_name=session_name, job_id=job_id,
            queue_name=queue_name, progress_group_id=progress_group_id,
            role=role
        )

    async def ask_confirmation(
        question: str,
        role: str = "lead",
        default: str = "no",
        timeout: int = 120,
        abstract: Optional[ str ] = None,
    ) -> bool:
        """Ask a yes/no question from one agent role and return the boolean result."""
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        return await dispatcher.ask_confirmation(
            question, default=default, timeout=timeout,
            abstract=abstract, role=role
        )

    async def ask_confirmation_answer(
        question: str,
        role: str = "lead",
        default: str = "no",
        timeout: int = 120,
        abstract: Optional[ str ] = None,
    ) -> ConfirmationAnswer:
        """Ask a yes/no question from one agent role and return the whole answer."""
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        return await dispatcher.ask_confirmation_answer(
            question, default=default, timeout=timeout,
            abstract=abstract, role=role
        )

    async def request_decision(
        question: str,
        options: list,
        role: str = "lead",
        timeout: int = 300,
        abstract: Optional[ str ] = None,
    ) -> dict:
        """Present multiple-choice questions from one agent role and return the answers."""
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        return await dispatcher.present_choices(
            options, timeout=timeout, abstract=abstract, role=role
        )

    async def get_feedback(
        prompt: str,
        role: str = "lead",
        timeout: int = 300,
    ) -> Optional[ str ]:
        """Get open-ended feedback from the user for one agent role."""
        dispatcher = namespace[ "_dispatcher" ]
        push_identity( dispatcher )
        return await dispatcher.get_feedback( prompt, timeout=timeout, role=role )

    wrappers = ( notify_progress, ask_confirmation, request_decision, get_feedback, ask_confirmation_answer )
    for wrapper in wrappers:
        wrapper.__module__ = namespace[ "__name__" ]
    return wrappers


def quick_smoke_test():
    """Quick smoke test for AgentNotificationDispatcher."""
    import inspect
    import cosa.utils.util as cu

    cu.print_banner( "AgentNotificationDispatcher Smoke Test", prepend_nl=True )

    try:
        # Test 1: Basic instantiation
        print( "Testing basic instantiation..." )
        d = AgentNotificationDispatcher( agent_type="deep.research" )
        assert "deep.research@" in d.sender_id
        assert ".deepily.ai" in d.sender_id
        assert d.supports_role is False
        assert d.default_priority == "medium"
        print( f"  sender_id: {d.sender_id}" )

        # Test 1b: target_user defaults to None
        print( "Testing target_user default..." )
        assert d.target_user is None
        print( "  target_user is None by default" )

        # Test 1c: target_user is mutable
        print( "Testing target_user mutability..." )
        d.target_user = "test@example.com"
        assert d.target_user == "test@example.com"
        d.target_user = None
        print( "  target_user can be set and cleared" )

        # Test 2: With suffix
        print( "Testing instantiation with suffix..." )
        d = AgentNotificationDispatcher( agent_type="podcast.gen", default_suffix="cli" )
        assert d.sender_id.endswith( "#cli" )
        print( f"  sender_id: {d.sender_id}" )

        # Test 3: Role-aware
        print( "Testing role-aware dispatcher..." )
        d = AgentNotificationDispatcher( agent_type="swe", supports_role=True, default_priority="high" )
        assert d.supports_role is True
        assert d.default_priority == "high"
        resolved = d._resolve_sender_id( "lead" )
        assert "swe.lead@" in resolved
        print( f"  role='lead' -> {resolved}" )

        # Test 4: Role-aware with session_id
        print( "Testing role-aware with session_id..." )
        d.session_id = "abc123::user42"
        resolved = d._resolve_sender_id( "coder" )
        assert "swe.coder@" in resolved
        assert resolved.endswith( "#abc123" )
        assert "::" not in resolved
        print( f"  role='coder', session_id='abc123::user42' -> {resolved}" )

        # Test 5: build_sender_id helper
        print( "Testing build_sender_id helper..." )
        d = AgentNotificationDispatcher( agent_type="deep.research" )
        new_sid = d.build_sender_id( suffix="jobhash123" )
        assert new_sid.endswith( "#jobhash123" )
        print( f"  build_sender_id(suffix='jobhash123') -> {new_sid}" )

        # Test 6: Mutable sender_id
        print( "Testing mutable sender_id..." )
        d.sender_id = d.build_sender_id( suffix="custom" )
        assert d.sender_id.endswith( "#custom" )
        print( f"  Mutated sender_id: {d.sender_id}" )

        # Test 7: Async method signatures
        print( "Testing async method signatures..." )
        assert inspect.iscoroutinefunction( d.notify_progress )
        assert inspect.iscoroutinefunction( d.ask_confirmation )
        assert inspect.iscoroutinefunction( d.get_feedback )
        assert inspect.iscoroutinefunction( d.present_choices )
        print( "  All methods are async" )

        # Test 8: notify_progress signature has all expected params
        print( "Testing notify_progress signature..." )
        sig = inspect.signature( d.notify_progress )
        expected = [ "message", "priority", "abstract", "session_name", "job_id", "queue_name", "progress_group_id", "role" ]
        for param in expected:
            assert param in sig.parameters, f"Missing: {param}"
        print( "  All expected parameters present" )

        # Test 9: Standard dispatcher (no role) ignores role param
        print( "Testing standard dispatcher ignores role..." )
        d = AgentNotificationDispatcher( agent_type="deep.research" )
        d.sender_id = "deep.research@lupin.deepily.ai#test"
        resolved = d._resolve_sender_id( role="anything" )
        assert resolved == "deep.research@lupin.deepily.ai#test"
        print( "  Role ignored for non-role-aware dispatcher" )

        print( "\n  AgentNotificationDispatcher smoke test completed successfully" )

    except Exception as e:
        print( f"\n  Smoke test failed: {e}" )
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    quick_smoke_test()
