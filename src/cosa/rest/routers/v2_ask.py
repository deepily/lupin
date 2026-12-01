"""CJ Flow v2 — the /api/v2/ask endpoint.

One authenticated POST routes a question through AskFlow's four branches and
returns the terminal result dict as a typed body. The endpoint never waits for a human
(a missing argument parks the request and returns the first question at once). It never
500s for an agent, replay, router or extract failure, because AskFlow degrades each to
the receptionist. The only 4xx paths are auth (401, via get_current_user), body
validation (422, via the Pydantic Field constraints), and the feature gate. The gate
answers 503 when `v2 flow enabled` is off.

The real collaborator stack is V2Cache, RouterClient, RuntimeArgumentExpeditor,
InlineExecutor and PendingRequests. It is imported lazily inside build_ask_flow, so this
module stays importable without a live Postgres or model server. It is built once
per process. Unit tests override get_ask_flow with a fake flow through
app.dependency_overrides, so no real stack is touched on :7999.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import re
from typing import Any, Literal, Optional

import torch
from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from cosa.config.configuration_manager import ConfigurationManager
from cosa.memory.embedding_provider import EmbeddingProviderUnreachable
from cosa.rest.auth import get_current_user, identity_or_401
from cosa.rest.auth_middleware import is_admin
from cosa.rest import suite_run_token
from cosa.rest.routers import speech
from cosa.rest.v2.request_context import set_bearer_token, reset_bearer_token

router = APIRouter( tags=[ "v2-ask" ] )

# The ask tasks /api/v2/ask-audio has started and not yet settled. A strong reference is
# defence in depth, not what keeps an ask alive across a disconnect — that is creating the
# task before the StreamingResponse exists (see ask_audio). Deliberately NOT
# speech.get_active_tasks: that dict's one consumer, websocket.py, cancels by bare
# session_id when the audio WebSocket drops, which would kill exactly the ask this door
# promises survives a disconnect.
_INFLIGHT_ASKS: set = set()


# ═══════════════════════════════════════════════════════════════════════════════
# Pydantic contract (§8)
# ═══════════════════════════════════════════════════════════════════════════════

class AskRequest( BaseModel ):
    """Request body for POST /api/v2/ask."""
    question     : str            = Field( ..., min_length=1, max_length=4000,
                                           description="The user's natural-language question" )
    websocket_id : Optional[ str ] = Field( None, description="WebSocket session ID for TTS routing" )
    speak        : bool           = Field( True, description="Dispatch the answer as a TTS notification" )
    interactive  : bool           = Field( True,
                                           description="Whether a human is there to answer. Two effects: a missing "
                                                       "argument parks and asks (else the call returns needs_input), and a "
                                                       "near-match cache hit is confirmed before it is replayed (else the "
                                                       "match is declined and the question is routed normally)" )
    parent_id_hash : Optional[ str ] = Field( None, description="id_hash of the monopolize job whose own request this is. When it matches the pool's active monopolizer, the queued executor stamps it on the job as spawned_by_id_hash, so the consumer's Gate B admits the job through the intake hold instead of deferring it as a foreign writer (same field, same meaning as on /api/v2/submit). Absent = today's behaviour exactly" )


class SubmitRequest( BaseModel ):
    """Request body for POST /api/v2/submit — work whose command is already decided.

    `question` is optional here and required on `ask`, which is the whole difference
    between the two doors. `ask` is handed prose and has to work out what it means.
    `submit` is handed the answer up front. The text is only carried along for the
    record and for anything downstream that shows the user what ran.

    The last three fields are queue directives, not arguments. That is why they are
    top-level fields rather than keys inside `args`. `args` is checked against the
    command's own argument contract. A scheduling instruction put there would have to be
    written into some agent's contract as though the agent took it, and no agent does.
    Each retiring door declared these same three on its own request model. They arrive
    here for the same reason, and are passed on only when the caller actually set one.

    """
    command        : str            = Field( ..., min_length=1, max_length=200,
                                             description="The routing command, e.g. 'agent router go to weather'" )
    args           : dict           = Field( default_factory=dict,
                                             description="Every argument the command requires — no extraction is performed" )
    question       : Optional[ str ] = Field( None, max_length=4000,
                                             description="Optional human-readable text for the record" )
    websocket_id   : Optional[ str ] = Field( None, description="WebSocket session ID for TTS routing" )
    speak          : bool           = Field( True, description="Dispatch the answer as a TTS notification" )
    scheduled_at   : Optional[ str ] = Field( None, description="ISO datetime to defer execution to (None = run when the queue reaches it). The off-peak scheduling rule is built on this field" )
    monopolize     : bool           = Field( False, description="Run exclusively, holding every other job until this one finishes" )
    parent_id_hash : Optional[ str ] = Field( None, description="id_hash of the monopolize job that SPAWNED this one. When it matches the pool's active monopolizer, the consumer's Gate B admits this child THROUGH the intake hold instead of deferring it as a foreign writer (bugs 3a14292b, 5ed4f187). Reaches the job as spawned_by_id_hash" )


class ResumeRequest( BaseModel ):
    """Request body for POST /api/v2/resume — the second turn of a parked flow."""
    pending_id   : str            = Field( ..., min_length=1,
                                           description="The parked-request id returned by a prior needs_input response" )
    answer       : str            = Field( ..., min_length=1, max_length=4000,
                                           description="The human's reply to the parked question" )
    websocket_id : Optional[ str ] = Field( None, description="WebSocket session ID for TTS routing" )
    speak        : bool           = Field( True, description="Dispatch the answer as a TTS notification" )


class AskResponse( BaseModel ):
    """The terminal result of one v2 request."""
    path           : str                 = Field( ..., description="replay | agent | needs_input | receptionist" )
    status         : str                 = Field( ..., description="done | waiting | parked | needs_input | expired | failed" )
    route_reason   : str                 = Field( ..., description="Why this branch was taken" )
    answer         : Optional[ str ]     = Field( None, description="The conversational answer (or first question)" )
    answer_raw     : Optional[ str ]     = Field( None, description="The unformatted answer" )
    command        : Optional[ str ]     = Field( None, description="The resolved routing command" )
    args_known     : list                = Field( default_factory=list, description="Argument names successfully extracted" )
    args_missing   : list                = Field( default_factory=list, description="Argument names still required" )
    pending_id     : Optional[ str ]     = Field( None, description="Parked-request id when interactive + needs_input" )
    job_id         : Optional[ str ]     = Field( None, description="Executor job id (replay id_hash, etc.)" )
    snapshot_id    : Optional[ str ]     = Field( None, description="Written-back snapshot id, or null" )
    replayed_snapshot_id : Optional[ str ] = Field( None, description="id_hash of the cached row this request REPLAYED (set on both the served and the failed replay); null when nothing was replayed. Distinct from `snapshot_id`, which is the WRITE-BACK id and is null on a warm pass by construction, and from `job_id`, which means a queue job on the agent path" )
    similarity     : Optional[ float ]   = Field( None, description="Best cache-candidate similarity" )
    wrote_snapshot : bool                = Field( False, description="Whether a snapshot was written back" )
    cache_hit      : bool                = Field( False, description="Whether this was a tier-1 exact replay" )
    spoke          : bool                = Field( False, description="Whether a TTS notification was dispatched" )
    timings_ms     : dict                = Field( default_factory=dict, description="Per-stage millisecond offsets" )
    trace_id       : str                 = Field( ..., description="The request's trace id" )
    error          : Optional[ str ]     = Field( None, description="Degradation error string, when a stage failed" )
    queue_position : Optional[ int ]     = Field( None, description="The todo queue's size right after this request's job was queued — a snapshot taken at submit time, not kept current; null when nothing was queued (replay, inline agent, needs_input, failure)" )
    submit_details : Optional[ dict ]    = Field( None, description="What the command's builder learned about the job it built or declined to build — set only by commands that report it (agent router go to mock job: its resolved `config`, and for a cancelled expeditor test the notification status). Null otherwise" )


class AgentOption( BaseModel ):
    """One registry command, projected for a client that has to render it."""
    command        : str             = Field( ..., description="The full routing string — the value a client sends back as `command` on /api/v2/submit" )
    display_name   : str             = Field( ..., description="What to SHOW the user — the dropdown's option text, a proper name ('Date & Time'). CRUD-forked, so it names the agent that will actually run" )
    label          : str             = Field( ..., description="What the user HEARS — lowercase prose for spoken text ('date and time'). A different register from display_name, not a duplicate of it; CRUD-forked too" )
    cls            : str             = Field( ..., description="conversational | agentic | control | none" )
    description    : Optional[ str ] = Field( None, description="One-line help text; None for commands nobody picks by hand" )
    speakable      : bool            = Field( ..., description="Belongs in the voice router prompt" )
    user_initiable : bool            = Field( ..., description="A person may start this by typing into the Q&A card. NOT derived from `speakable` — see registry.AgentSpec" )
    aliases        : list            = Field( default_factory=list, description="Registered short forms" )
    required_args  : list            = Field( default_factory=list, description="Argument names this command needs before it can run" )
    arg_questions  : dict            = Field( default_factory=dict, description="Per-argument question text, for an inline argument interview" )
    job_prefix     : Optional[ str ] = Field( None, description="Agentic job-id prefix (dr, pg, cc, swe, …); None for non-agentic" )


class AutoRouteOption( BaseModel ):
    """The dropdown's "no command named, let the router decide" entry.

    It is carried in the response rather than hand-written into the page. The front end
    then holds no agent list of its own, not even the one legitimate option. See
    registry.AUTO_ROUTE_VALUE for why that is a named sentinel and not an exemption
    written into a guard.

    """
    value       : str = Field( ..., description="Sentinel option value; never a registry command" )
    label       : str = Field( ..., description="What to show the user" )
    description : str = Field( ..., description="One-line help text" )


class AgentsResponse( BaseModel ):
    """Response for GET /api/v2/agents."""
    auto_route : AutoRouteOption
    agents     : list[ AgentOption ]


# ═══════════════════════════════════════════════════════════════════════════════
# Factory + dependency seam
# ═══════════════════════════════════════════════════════════════════════════════

_ASK_FLOW_CACHE: dict = {}   # id(config_mgr) -> ( AskFlow, enabled: bool )

# The process-wide flow the SERVER runs on, handed here by lifespan (step 12).
# None until install_ask_flow() is called, which is the state every unit-test app
# is in: those build their own bare FastAPI and never run lifespan, so get_ask_flow
# falls back to building from INI exactly as it did before step 12.
_INSTALLED_FLOW: Optional[ tuple ] = None   # ( AskFlow, enabled: bool )


def install_ask_flow( flow: Any, enabled: bool ) -> None:
    """
    Hand `get_ask_flow` the flow lifespan built, so one object serves every caller.

    Requires:
        - flow is the AskFlow lifespan constructed, enabled is `v2 flow enabled`.

    Ensures:
        - get_ask_flow() serves this flow, and applies the same 503 gate to it.

    Without this, the request-time dependency built the flow and memoised it per
    config-manager. That is one flow per process only because ConfigurationManager is a
    @singleton, which is not a guarantee. The flow also did not exist until the first HTTP
    request, and the boot-time catch-up restore runs long before that. Lifespan builds the
    flow instead, and this is how the already-built object reaches the route rather than
    being rebuilt behind it.
    """
    global _INSTALLED_FLOW
    _INSTALLED_FLOW = ( flow, enabled )


def build_ask_flow( config_mgr: Any, todo_queue: Any=None ) -> tuple:
    """
    Build the v2 AskFlow with its real collaborator stack from INI.

    Requires:
        - config_mgr exposes .get( key, default, return_type ) for the v2 keys.
        - todo_queue is the live TodoFifoQueue when `v2 executor` is "queued";
          make_executor raises by name if it is missing, rather than building an
          executor that fails later on the live path.

    Ensures:
        - returns ( AskFlow, enabled ) where enabled reflects `v2 flow enabled`.
        - imports the cache/router/expeditor/executor/pending stack lazily so
          this module is importable with no live Postgres or model server.
        - writeback ships on when `v2 snapshot writeback enabled` is true, wired
          through AskFlow's own fail-loud construction guard.
    """
    # Lazy — heavy singletons (embedding provider, LLM factory) build only here.
    from cosa.agents.runtime_argument_expeditor.expeditor import RuntimeArgumentExpeditor
    from cosa.memory.query_log_table import QueryLogTable
    from cosa.rest.v2.cache          import V2Cache
    from cosa.rest.v2.executor       import make_executor
    from cosa.rest.v2.flow           import AskFlow
    from cosa.rest.v2.pending        import PendingRequests
    from cosa.rest.v2.router_client  import RouterClient

    enabled           = config_mgr.get( "v2 flow enabled",              default=False,    return_type="boolean" )
    executor_name     = config_mgr.get( "v2 executor",                  default="inline", return_type="string"  )
    writeback_enabled = config_mgr.get( "v2 snapshot writeback enabled", default=False,   return_type="boolean" )
    similarity_floor  = config_mgr.get( "v2 similarity floor",          default=100.0,    return_type="float"   )
    trace_dir         = config_mgr.get( "v2 trace dir",                 default=None,     return_type="string"  ) or None
    # The SAME key and the SAME default the v1 queue reads (todo_fifo_queue._crud_agents_enabled):
    # missing means enabled. resolve() applies the CRUD fork for every caller now, so the
    # flow has to know, and reading it anywhere else would let the two surfaces disagree.
    crud_enabled      = config_mgr.get( "crud for dataframes agents enabled", default="true", return_type="boolean" )
    # The same two keys the queue reads (todo_fifo_queue.__init__), so an agent built
    # by the flow gets the debug flags it would have got via push_job.
    auto_debug        = config_mgr.get( "debug auto",        default=False, return_type="boolean" )
    inject_bugs       = config_mgr.get( "debug inject bugs", default=False, return_type="boolean" )
    # The near-match ask (step 6b), from the SAME two keys the queue reads
    # (todo_fifo_queue push_job's confirmation branch) and with the same defaults, so
    # the prompt a user hears does not change with the door they came through. The
    # threshold is what ARMS the branch: AskFlow treats None as "no near-match
    # behaviour at all", which is what an app that never reads INI keeps getting.
    confirmation_threshold = config_mgr.get( "similarity threshold confirmation", default=90.0, return_type="float"   )
    confirmation_enabled   = config_mgr.get( "similarity confirmation enabled",   default=True, return_type="boolean" )

    def _source_document_scopes() -> dict:
        """The scopes a `source_document` may name.

        They are the doc-viewer's registry plus the two built-ins, and not a
        second allowlist. The set of files a research job may read is then the same set a
        human may browse at /api/docs/file and /api/io/file. Two allowlists that disagree
        about which files are reachable is the failure this avoids. That is why this
        resolves through build_scope_registry rather than listing directories here.

        `docs` and `io` are added by hand because build_scope_registry skips them by name
        (`_RESERVED_SCOPE_NAMES`). They are built-ins served from the project root. They are
        not entries in the `external repos` INI block, so the registry that describes
        external repos does not carry them.

        It is called per request rather than cached. The registry is cheap to rebuild, and
        a cached copy would freeze whatever was mounted when the flow was constructed.

        """
        import cosa.utils.util as cu
        from cosa.rest.routers._scope_registry import ScopeConfig, build_scope_registry

        project_root = cu.get_project_root()
        scopes       = dict( build_scope_registry( config_mgr ) )
        scopes[ "io" ]   = ScopeConfig( name="io",   root=os.path.join( project_root, "io" ),   allowed_prefixes=( ) )
        scopes[ "docs" ] = ScopeConfig( name="docs", root=os.path.join( project_root, "src" ),  allowed_prefixes=( ) )
        return scopes

    flow = AskFlow(
        cache             = V2Cache(),
        router            = RouterClient( config_mgr ),
        expeditor         = RuntimeArgumentExpeditor( config_mgr ),
        executor          = make_executor( executor_name, todo_queue=todo_queue ),
        pending           = PendingRequests(),
        crud_enabled      = crud_enabled,
        confirmation_threshold = confirmation_threshold,
        confirmation_enabled   = confirmation_enabled,
        query_log         = QueryLogTable(),
        auto_debug        = auto_debug,
        inject_bugs       = inject_bugs,
        similarity_floor  = similarity_floor,
        writeback_enabled = writeback_enabled,
        trace_dir         = trace_dir,
        scope_registry_fn = _source_document_scopes,
    )
    return flow, enabled


def get_ask_flow() -> Any:
    """
    FastAPI dependency: the process-wide AskFlow.

    Ensures:
        - serves the flow lifespan installed, when there is one. On the server there
          always is, and it is the same object the in-process callers submit to,
          so one flow means one guarded write-back path.
        - otherwise builds from INI and caches it keyed by config-mgr identity. That
          is the original behaviour, kept for apps that never run lifespan (every
          unit-test app builds a bare FastAPI and overrides this dependency anyway).
        - raises HTTP 503 when `v2 flow enabled` is off — the feature gate, applied
          to both paths.
    """
    if _INSTALLED_FLOW is not None:
        flow, enabled = _INSTALLED_FLOW
    else:
        config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        key        = id( config_mgr )
        if key not in _ASK_FLOW_CACHE:
            _ASK_FLOW_CACHE[ key ] = build_ask_flow( config_mgr )
        flow, enabled = _ASK_FLOW_CACHE[ key ]
    if not enabled:
        raise HTTPException( status_code=503, detail="CJ Flow v2 is disabled (v2 flow enabled = False)." )
    return flow


# ═══════════════════════════════════════════════════════════════════════════════
# Endpoint
# ═══════════════════════════════════════════════════════════════════════════════

@router.get( "/api/v2/agents", response_model=AgentsResponse )
async def v2_agents(
    current_user : dict = Depends( get_current_user ),
    flow         : Any  = Depends( get_ask_flow ),
) -> AgentsResponse:
    """List every command the registry knows, as a pure projection of `REGISTRY`.

    Requires:
        - an authenticated user (get_current_user).

    Ensures:
        - `agents` carries one entry per `REGISTRY` command — set-equal to `REGISTRY`,
          which is the first gate assertion.
        - the CRUD fork is applied exactly as resolve() applies it, by calling
          resolve() itself rather than reimplementing the fork.
        - `auto_route` carries the sentinel option, so the page hand-writes no
          option at all.
        - never 500s for an unknown-shaped spec: every field read is declared on
          AgentSpec or on the command's JOB_ARG_CONTRACTS entry.

    This is the read endpoint the front end needs. The Q&A card's agent list used to be
    sixteen hand-typed `<option>` tags in notifications.html, one of five hand-maintained
    lists describing the same set. This door is how that list stops being written by hand.

    Pure projection means every registry command appears exactly once, carrying its own
    fields. Nothing is filtered here, not the two expediters, not the control command and
    not `none`. A client renders what it should by reading `user_initiable` (the Q&A
    dropdown) or `speakable` (a voice surface). If the door filtered, the set-equality
    that proves the door matches the table would stop being checkable.

    It depends on the flow because it needs `crud_enabled`. The labels must name the agent
    that will actually run, so `todo` reads "todo (CRUD)" when the fork is on. Reading the
    INI key `crud for dataframes agents enabled` here would be a fourth read, and a fourth
    read is a fourth thing to drift. The flow already holds the value it routes with, so
    the label a user picks and the agent they get cannot disagree. The 503 that comes with
    the dependency is coherent. When `v2 flow enabled` is off, /api/v2/submit is off too,
    and a dropdown that drives it has nothing to drive.
    """
    from cosa.agents.runtime_argument_expeditor.agent_registry import JOB_ARG_CONTRACTS
    from cosa.rest.v2.registry import (
        AUTO_ROUTE_DESCRIPTION, AUTO_ROUTE_LABEL, AUTO_ROUTE_VALUE, REGISTRY, resolve,
    )

    agents = []
    for command, spec in REGISTRY.items():
        # resolve() returns the CRUD-forked spec for a conversational command and
        # None for every other class — so `or spec` is the fork for the six that
        # have one and identity for the rest. Calling resolve() instead of copying
        # its `if crud_enabled and spec.crud_factory` test is the whole point: one
        # implementation of the fork, not two that can disagree.
        effective = resolve( command, flow.crud_enabled ) or spec
        entry     = JOB_ARG_CONTRACTS.get( command, {} )
        agents.append( AgentOption(
            command        = command,
            # BOTH user-facing strings, because they are different registers: one is
            # read in a dropdown, one is spoken. A command with neither
            # (`agent router go to automatic`, `none`) falls back to its own command
            # string — nobody renders those, and an invented name would be the one
            # string in this response that came from nowhere.
            display_name   = effective.display_name or command,
            label          = effective.label or effective.display_name or command,
            cls            = effective.cls.value,
            description    = effective.description,
            speakable      = effective.speakable,
            user_initiable = effective.user_initiable,
            aliases        = list( effective.aliases ),
            required_args  = list( effective.required_args ),
            arg_questions  = dict( entry.get( "fallback_questions", {} ) ),
            job_prefix     = entry.get( "job_prefix" ),
        ) )

    return AgentsResponse(
        auto_route = AutoRouteOption(
            value       = AUTO_ROUTE_VALUE,
            label       = AUTO_ROUTE_LABEL,
            description = AUTO_ROUTE_DESCRIPTION,
        ),
        agents = agents,
    )


PARENT_STAMP_TEST_ACCOUNT_KEY = "v2 parent stamp test account email"


PARENT_STAMP_TEST_ACCOUNT_ENV = "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL"
PARENT_STAMP_LOG_MAX          = 80


def _test_account_email() -> Optional[ str ]:
    """
    The test account (lower-cased), or None when neither source names one.

    The env var is read at call time and wins. The suite's own tests log in as it, so it cannot
    drift from them the way a literal INI value could. The INI key is only the fallback,
    and it is set in Development and Testing only.
    """
    from_env = os.environ.get( PARENT_STAMP_TEST_ACCOUNT_ENV, "" ).strip().lower()
    if from_env: return from_env
    config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    value      = config_mgr.get( PARENT_STAMP_TEST_ACCOUNT_KEY, default=None, return_type="string" ) or ""
    return value.strip().lower() or None


def _suite_token_enabled() -> bool:
    """Whether this server accepts a per-run suite token; the job reads the same switch."""
    return suite_run_token.token_enabled()


def _active_monopolizer_id() -> Optional[ str ]:
    """
    The id of the job that holds the monopoly slot, read through the pool-status accessor.

    Ensures:
        - returns None when the running queue is not initialised
        - never reads the queue's private attribute
    """
    import lupin_app.main as main_module
    running_queue = main_module.jobs_run_queue
    if running_queue is None: return None
    return running_queue.get_pool_status()[ "monopolize_id" ]


def _active_suite_id() -> Optional[ str ]:
    """
    The id of the test-suite job that holds the monopoly slot, or None.

    Ensures:
        - returns None when the running queue is not initialised, when no job holds the slot,
          when the holder is no longer in the queue, or when the holder is not a test-suite job
        - never reads the queue's private attribute
    """
    import lupin_app.main as main_module
    running_queue = main_module.jobs_run_queue
    if running_queue is None: return None
    holder = running_queue.get_pool_status()[ "monopolize_id" ]
    if holder is None: return None
    try:
        job = running_queue.get_by_id_hash( holder )
    except KeyError:
        return None
    return holder if job.job_type == "test_suite" else None


def _claims_the_active_suite( parent_id_hash: str ) -> bool:
    """
    Whether a refused claim names the suite that holds the monopoly slot right now.

    Ensures:
        - True only when the slot holder is a test-suite job and its id equals the claim
        - False when the holder cannot be read: the refusal then stays the quiet drop, never a 500
    """
    try:
        return _active_suite_id() == parent_id_hash
    except Exception as error:
        print( f"[v2-lineage] suite slot read failed, so the refusal stays a quiet drop: {type( error ).__name__}" )
        return False


def _loggable( value: Any ) -> str:
    """The repr of the first PARENT_STAMP_LOG_MAX characters, so a caller cannot forge log lines."""
    text = str( value )
    shown = repr( text[ :PARENT_STAMP_LOG_MAX ] )
    return shown + "..." if len( text ) > PARENT_STAMP_LOG_MAX else shown


def vet_parent_id_hash( parent_id_hash: Optional[ str ], current_user: dict, user_id: str, user_email: str,
                        lineage_token: Optional[ str ] = None ) -> tuple:
    """
    Decide whether a caller's `parent_id_hash` lineage claim is honoured.

    GET /api/busy publishes the running suite's id, so an unchecked claim walks through the hold.
    A claim is honoured for an admin, the test account, the parent's owner, or a suite-token holder.

    Requires:
        - user_id / user_email come from the token (identity_or_401).
        - lineage_token is the X-Lupin-Lineage-Token header value, or None. It is consulted only
          when the INI switch is on, and it never reaches a log line, a trace or a flow kwarg.

    Ensures:
        - an absent or empty claim returns it unchanged and ( claim, None ): nothing to vet.
        - an honoured claim returns ( parent_id_hash, None ).
        - a refused claim returns ( None, reason ) and the request carries on without the stamp, except
          when the claim names the test-suite job that holds the monopoly slot right now.
        - that one refusal raises HTTPException 403 naming the reason. A dropped child of a real suite
          is not a small loss: Gate B defers every job that is not a lineage child while a monopolize
          job is active, so a quiet drop leaves it waiting behind the suite that is waiting on it.
        - reason is "not_owner" or "owner_unknown" (no job_history row for the parent), or, when a
          token was presented to a server that accepts one and failed, the token's own reason:
          token_unknown, token_mismatch, token_expired, not_active_monopolizer or
          token_check_failed (the switch or the slot reader raised).
        - a failed token never blocks the owner check: an owner presenting a bad token is honoured.
        - the refusal is never silent: one log line names caller and parent, both repr()'d and
          length-capped (a caller-supplied id cannot forge or flood log lines).
    """
    if not parent_id_hash: return parent_id_hash, None
    if is_admin( current_user ): return parent_id_hash, None
    test_account = _test_account_email()
    if test_account is not None and user_email.strip().lower() == test_account: return parent_id_hash, None
    token_reason = None
    if lineage_token is not None:
        try:
            if _suite_token_enabled():
                honoured, token_reason = suite_run_token.check( parent_id_hash, lineage_token, _active_monopolizer_id )
                if honoured: return parent_id_hash, None
        except Exception as error:
            # An unreadable switch or a slot reader that cannot answer fails closed: the token
            # is refused, the owner check below still runs, and the caller never sees a 500.
            print( f"[v2-lineage] suite token check failed: {type( error ).__name__}" )
            token_reason = "token_check_failed"
    owner = _job_owner_id( parent_id_hash )
    if owner is not None and str( owner ) == str( user_id ): return parent_id_hash, None
    reason  = token_reason or ( "owner_unknown" if owner is None else "not_owner" )
    refused = _claims_the_active_suite( parent_id_hash )
    print( f"[v2-lineage] parent_id_hash {'refused with 403' if refused else 'dropped'}: caller={_loggable( user_email )} "
           f"({_loggable( user_id )}) parent={_loggable( parent_id_hash )} reason={reason}" )
    if refused: raise HTTPException( status_code=403, detail=_refusal_detail( parent_id_hash, reason ) )
    return None, reason


def _refusal_detail( parent_id_hash: str, reason: str ) -> dict:
    """
    The 403 body for a refused claim on the active suite.

    Ensures:
        - names the reason word and the claimed id, which the caller sent and /api/busy already publishes
        - says how a real child proves its lineage; carries no token and no other caller's data
    """
    return {
        "error"          : "parent_id_hash_refused",
        "reason"         : reason,
        "parent_id_hash" : parent_id_hash,
        "message"        : "parent_id_hash names the test-suite job that holds the monopoly slot, and this caller may not claim its "
                           f"lineage (reason: {reason}). A suite's own child sends the run's {suite_run_token.TOKEN_HEADER} header; "
                           "an admin, the test account or the parent's owner needs no header.",
    }


PARENT_REFUSED_RESPONSE = { 403: { "description": "parent_id_hash names the test-suite job holding the monopoly slot and the caller may not claim its lineage; the body names the reason" } }


def _flow_kwargs_for_dropped_stamp( parent_id_hash: Optional[ str ], reason: Optional[ str ] ) -> dict:
    """Extra flow kwargs naming a dropped claim for the trace; empty when none was dropped."""
    if reason is None: return {}
    return { "parent_stamp_dropped": f"{_loggable( parent_id_hash )}:{reason}" }


@router.post( "/api/v2/ask", response_model=AskResponse, responses=PARENT_REFUSED_RESPONSE )
async def v2_ask(
    request       : AskRequest,
    current_user  : dict = Depends( get_current_user ),
    flow          : Any  = Depends( get_ask_flow ),
    lineage_token : Optional[ str ] = Header( None, alias=suite_run_token.TOKEN_HEADER ),
) -> AskResponse:
    """
    Route one question through CJ Flow v2 and return the terminal result.

    Requires:
        - an authenticated user (get_current_user) carrying uid + email.
        - request.question is a non-empty string ≤ 4000 chars (Field-validated).

    Ensures:
        - returns AskResponse; never 500 for an agent/replay/router/extract
          failure — AskFlow degrades each to the receptionist.
        - user_id / user_email come from the token, never the client body.
        - answers 503 with Retry-After when the shared embedding service is
          unreachable after its retries: the caller may retry, and nothing
          was asked.
    """
    user_id, user_email = identity_or_401( current_user )

    session_id = request.websocket_id or f"api-{user_id[ :8 ]}"
    claimed        = request.parent_id_hash
    parent_id_hash, dropped = await run_in_threadpool( lambda: vet_parent_id_hash( claimed, current_user, user_id, user_email, lineage_token ) )
    # flow.ask() is SYNCHRONOUS and takes as long as the agent takes — measured at
    # ~70s for a single ask on :8000, of which routing is ~1s (row 1c36199e). Called
    # directly from this coroutine it holds the event loop for that whole span, and
    # with workers=1 that means /health times out and every other request waits. Off
    # the loop it holds a worker thread instead, which is what a slow call should hold.
    try:
        result = await run_in_threadpool(
            lambda: flow.ask(
                question    = request.question,
                user_id     = user_id,
                user_email  = user_email,
                session_id  = session_id,
                websocket_id= request.websocket_id or session_id,
                speak       = request.speak,
                interactive = request.interactive,
                parent_id_hash = parent_id_hash,
                **_flow_kwargs_for_dropped_stamp( claimed, dropped ),
            )
        )
    except EmbeddingProviderUnreachable:
        # The embedding service is shared and can saturate under concurrent asks. Its retries are
        # already spent, so say so as a retryable 503 instead of an unhandled 500 (row 351aa5f3).
        raise HTTPException( status_code=503, detail="The embedding service is busy. Please retry in a few seconds.", headers={ "Retry-After": "5" } )
    return AskResponse( **result )


def _ndjson( obj: dict ) -> str:
    """
    One NDJSON line: a compact JSON object and its newline.

    Ensures:
        - no space after ':' or ',' and exactly one trailing "\\n", so the body is
          byte-comparable with the committed contract fixture
    """
    return json.dumps( obj, separators=( ",", ":" ) ) + "\n"


def _stream_headers() -> dict:
    """
    Headers for a streamed NDJSON reply.

    Ensures:
        - exactly Cache-Control: no-cache and X-Accel-Buffering: no — not the SSE set,
          which would also claim text/event-stream, keep-alive and a wildcard CORS origin
    """
    return { "Cache-Control": "no-cache", "X-Accel-Buffering": "no" }


async def _save_and_transcribe( file: UploadFile, current_user: dict, user_id: str, provider: Any,
                                whisper_pipeline: Any, config_mgr: Any, *, input_type: str,
                                log_label: str, failure_log: str, no_speech_detail: str,
                                failure_detail: str, empty_upload_detail: Optional[ str ]=None ) -> tuple:
    """
    Save one audio upload, transcribe it, log the io row and remove the file.

    Requires:
        - user_id is the signed-in user's id and current_user is that user's dict
        - input_type names the door in the io row
        - log_label and failure_log start this door's two server log lines
        - empty_upload_detail is None for a door that does not refuse an empty upload

    Ensures:
        - returns ( text, stt_ms, upload_bytes ), the text stripped and not empty
        - one io row is written on success and none otherwise
        - the uploaded audio is removed on every path

    Raises:
        - HTTPException 422 for no speech, or for an empty upload when a detail is given
        - HTTPException 503 with Retry-After on GPU OOM
        - HTTPException 500 with failure_detail for any other failure, never the exception text
    """
    temp_path = None
    try:
        # The read and the save are inside the try, as in both legacy audio doors: a full
        # disk or a bad upload dir must come back as the shaped 500 below, not a bare one.
        content = await file.read()
        # Checked before anything is written: an empty part is the client's mistake, not ours.
        if empty_upload_detail is not None and not content:
            raise HTTPException( status_code=422, detail=empty_upload_detail )
        suffix    = speech.audio_suffix_from_filename( file.filename, fallback=".wav" )
        temp_path = speech.save_audio_upload( content, user_id, suffix, speech.resolve_stt_upload_dir( config_mgr ) )
        started   = time.perf_counter()
        text      = ( await run_in_threadpool( lambda: provider.transcribe( temp_path, whisper_pipeline=whisper_pipeline ) ) ).strip()
        stt_ms    = round( ( time.perf_counter() - started ) * 1000, 1 )
        if not text: raise HTTPException( status_code=422, detail=no_speech_detail )
        # Inside the try too, as both legacy doors keep their io-row insert (J-A2): a database
        # failure here is the shaped 500, never a bare one.
        await run_in_threadpool( lambda: speech.insert_stt_io_row(
            input_type=input_type, input=text, output_raw=text, output_final=text, user=current_user ) )
    except torch.cuda.OutOfMemoryError:
        # The same status, message and header both legacy audio doors send.
        print( f"[ERROR] {log_label} failed: CUDA out of memory (after retry)" )
        raise HTTPException( status_code=503, detail="Server GPU memory temporarily unavailable. Please retry in a few seconds.", headers={ "Retry-After": "5" } )
    except HTTPException:
        # A 422 raised above. HTTPException is an Exception, so without
        # this clause the generic handler below would turn it into a 500 — the MP3 door's precedent.
        raise
    except Exception as e:
        # One fixed message and no exception text, following the MP3 door's correction:
        # naming every failure "transcription failed" once sent a config fault to the model
        # server for debugging.
        print( f"[ERROR] {failure_log}: {e}" )
        raise HTTPException( status_code=500, detail=failure_detail )
    finally:
        # A bare call, as the WAV door's: remove_audio_upload does nothing for None.
        speech.remove_audio_upload( temp_path )

    return text, stt_ms, len( content )


@router.post( "/api/v2/ask-audio" )
async def ask_audio(
    file             : UploadFile       = File( ... ),
    websocket_id     : Optional[ str ]  = None,
    speak            : bool             = True,
    interactive      : bool             = True,
    current_user     : dict             = Depends( get_current_user ),
    flow             : Any              = Depends( get_ask_flow ),
    provider         : Any              = Depends( speech.get_speech_provider ),
    whisper_pipeline : Any              = Depends( speech.get_whisper_pipeline ),
    config_mgr       : Any              = Depends( speech.get_config_manager ),
) -> StreamingResponse:
    """
    Transcribe a spoken question and ask it, in one request with a two-part reply.

    Requires:
        - an authenticated user carrying uid + email
        - file is audio the transcriber reads; websocket_id, when given, is a query parameter

    Ensures:
        - a non-200 means nothing was asked: 401 identity, 503 flow disabled or GPU OOM,
          500 any other failure reading, saving or transcribing the audio, 422 empty speech
        - a 200 body is NDJSON: a transcript line, then exactly one ask or error line
        - the ask is started before the response exists, so a client that disconnects after
          line 1 does not cancel it; its answer still reaches the session's WebSocket
        - the uploaded audio is removed on every path

    Raises:
        - HTTPException 401 / 422 / 500 / 503 as above
    """
    user_id, user_email = identity_or_401( current_user )
    session_id = websocket_id or f"api-{user_id[ :8 ]}"
    # Before the stream opens, so a failure is a real HTTP status.
    text, stt_ms, upload_bytes = await _save_and_transcribe(
        file, current_user, user_id, provider, whisper_pipeline, config_mgr,
        input_type       = "stt_wav_ask",
        log_label        = "ask-audio transcription",
        failure_log      = "ask-audio failed before the ask",
        no_speech_detail = "No speech was recognised, so nothing was asked.",
        failure_detail   = "Could not accept the audio. Nothing was asked.",
    )

    # START THE ASK HERE, before the StreamingResponse exists. Starlette cancels the
    # response's scope on disconnect, and anyio checks for cancellation before its worker
    # thread starts, so an ask created inside lines() could be killed after a 200 and a
    # transcript had already gone out. A plain task created now is outside that scope.
    ask_task = asyncio.create_task(
        run_in_threadpool( lambda: flow.ask( question=text, user_id=user_id, user_email=user_email,
                                             session_id=session_id, websocket_id=session_id,
                                             speak=speak, interactive=interactive ) ) )
    _INFLIGHT_ASKS.add( ask_task )

    def _release( task ):
        # Drop the reference, and retrieve the exception so an ask that fails after the
        # client left is not reported as "Task exception was never retrieved".
        _INFLIGHT_ASKS.discard( task )
        # Two lines, not one: on one line coverage cannot tell the cancelled arm from the other
        # (both end on this line), so a 100%-branch gate would pass with that arm never run.
        if not task.cancelled():
            task.exception()
    ask_task.add_done_callback( _release )

    trace = { "stt_ms": stt_ms, "upload_bytes": upload_bytes }

    async def lines():
        yield _ndjson( { "type": "transcript", "transcription": text, "trace": trace } )
        try:
            result = await asyncio.shield( ask_task )
            # The full AskResponse body /api/v2/ask returns: every field, in model order.
            yield _ndjson( { "type": "ask", "result": AskResponse( **result ).model_dump( mode="json" ) } )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            yield _ndjson( { "type": "error", "stage": "ask", "detail": str( e ) } )

    return StreamingResponse( lines(), media_type="application/x-ndjson", headers=_stream_headers() )


class TranscribeTrace( BaseModel ):
    stt_ms       : float
    upload_bytes : int


class TranscribeResponse( BaseModel ):
    """The transcript line of /api/v2/ask-audio, without its `type` and without an ask."""
    transcription : str
    trace         : TranscribeTrace


@router.post( "/api/v2/transcribe", response_model=TranscribeResponse )
async def transcribe(
    file             : UploadFile = File( ... ),
    current_user     : dict       = Depends( get_current_user ),
    provider         : Any        = Depends( speech.get_speech_provider ),
    whisper_pipeline : Any        = Depends( speech.get_whisper_pipeline ),
    config_mgr       : Any        = Depends( speech.get_config_manager ),
) -> TranscribeResponse:
    """
    Transcribe spoken audio and return the words, asking nothing.

    Requires:
        - an authenticated user carrying uid + email
        - file is audio the transcriber reads; its extension (.ogg, .wav, …) picks the decoder

    Ensures:
        - 200 body is { transcription, trace: { stt_ms, upload_bytes } }, the transcript stripped
        - 401 identity; 422 a missing file part, an empty upload, or no speech recognised;
          503 with Retry-After on GPU OOM; 500 with one fixed detail for any other failure
          reading, saving, transcribing or logging — never the exception text
        - the uploaded audio is removed on every path, and one io row is written on success

    Raises:
        - HTTPException 401 / 422 / 500 / 503 as above

    This serves a client that must show the transcript before deciding to send it, such as
    the phone's Quick Ask review and its focus-mode voice reply. It is /api/v2/ask-audio with
    the ask removed, so it takes no flow dependency and is not behind the `v2 flow enabled`
    gate.
    """
    user_id, _ = identity_or_401( current_user )
    text, stt_ms, upload_bytes = await _save_and_transcribe(
        file, current_user, user_id, provider, whisper_pipeline, config_mgr,
        input_type          = "stt_transcribe",
        log_label           = "transcribe",
        failure_log         = "transcribe failed",
        no_speech_detail    = "No speech was recognised.",
        failure_detail      = "Could not transcribe the audio.",
        empty_upload_detail = "The audio upload was empty, so nothing was transcribed.",
    )

    return TranscribeResponse( transcription=text, trace=TranscribeTrace( stt_ms=stt_ms, upload_bytes=upload_bytes ) )


@router.post( "/api/v2/submit", response_model=AskResponse, responses=PARENT_REFUSED_RESPONSE )
async def v2_submit(
    request       : SubmitRequest,
    http_request  : Request,
    current_user  : dict = Depends( get_current_user ),
    flow          : Any  = Depends( get_ask_flow ),
    lineage_token : Optional[ str ] = Header( None, alias=suite_run_token.TOKEN_HEADER ),
) -> AskResponse:
    """Run work whose command is already decided — the door beside /api/v2/ask.

    Two doors survive at v2. `ask` takes a bare question and works out what it is.
    `submit` takes work whose command the caller has already chosen, so it skips routing
    and argument extraction entirely.

    Requires:
        - an authenticated user (get_current_user) carrying uid + email.
        - request.command is a non-empty routing command (Field-validated), and
          request.args carries every argument that command requires.

    Ensures:
        - returns AskResponse; never 500 for a routing or agent failure — the flow
          degrades to the receptionist exactly as it does on `ask`.
        - user_id / user_email come from the token, never the client body.
        - a command missing arguments comes back status='needs_input' with args_missing
          filled in, and is never parked: there is no human behind a submit to answer it.
        - scheduled_at / monopolize / parent_id_hash reach the built job only on the
          agentic path, which is the only path that builds one; on the other paths the
          flow records that they were dropped rather than discarding them in silence.

    """
    user_id, user_email = identity_or_401( current_user )

    session_id = request.websocket_id or f"api-{user_id[ :8 ]}"
    claimed        = request.parent_id_hash
    parent_id_hash, dropped = await run_in_threadpool( lambda: vet_parent_id_hash( claimed, current_user, user_id, user_email, lineage_token ) )
    # Same reason as /api/v2/ask: submit skips the head (no routing, no cache read)
    # but still RUNS THE AGENT, so it holds the caller for the agent's full span.
    # On the loop that starves /health with workers=1 (row 1c36199e); off it, it
    # holds a worker thread instead.
    # The caller's JWT travels to the job builder through a ContextVar, not through
    # flow.submit(): the mock-job expeditor test has to authenticate its notifications AS the
    # caller, and no other command needs it (see cosa.rest.v2.request_context).
    auth_header = http_request.headers.get( "Authorization", "" )
    reset       = set_bearer_token( auth_header[ 7: ] if auth_header.startswith( "Bearer " ) else None )
    try:
        result = await run_in_threadpool(
            lambda: flow.submit(
                command        = request.command,
                args           = request.args,
                question       = request.question,
                user_id        = user_id,
                user_email     = user_email,
                session_id     = session_id,
                websocket_id   = request.websocket_id or session_id,
                speak          = request.speak,
                scheduled_at   = request.scheduled_at,
                monopolize     = request.monopolize,
                parent_id_hash = parent_id_hash,
                **_flow_kwargs_for_dropped_stamp( claimed, dropped ),
            )
        )
    finally:
        reset_bearer_token( reset )
    return AskResponse( **result )


@router.post( "/api/v2/resume", response_model=AskResponse )
async def v2_resume(
    request      : ResumeRequest,
    current_user : dict = Depends( get_current_user ),
    flow         : Any  = Depends( get_ask_flow ),
) -> AskResponse:
    """
    Resume a parked v2 flow with the human's answer — the second turn.

    Requires:
        - an authenticated user (get_current_user).
        - request.pending_id is a parked id; request.answer is the reply (Field-validated).

    Ensures:
        - returns AskResponse; an expired/unknown pending_id degrades to a
          needs_input refusal (status='expired'), never a 500.
        - resume runs off the event loop, in a worker thread. Running it on the loop
          itself would make /health time out during a call.
    """
    user_id, user_email = identity_or_401( current_user )

    session_id = request.websocket_id or f"api-{user_id[ :8 ]}"
    # Same shape as v2_ask above, and the same reason. resume is the SECOND turn of
    # every disambiguation, so a blocked loop here stalls exactly the conversations a
    # user is already waiting on.
    result = await run_in_threadpool(
        lambda: flow.resume(
            pending_id   = request.pending_id,
            answer       = request.answer,
            websocket_id = request.websocket_id or session_id,
            speak        = request.speak,
        )
    )
    return AskResponse( **result )


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/v2/resume-job — resume a STALLED JOB from its checkpoint (row 67a2a093)
#
# NOT `/api/v2/resume`, which answers a parked QUESTION (flow.resume). This is the verb
# that replaces the two v1 resume doors, `/api/jobs/{id_hash}/resume-from-checkpoint` and
# `/api/test-fix-expediter/resume-from`: an HTTP `SubmitRequest` can say command and args
# but never "resume job X", so `submit` could not absorb them (Rick, 2026-09-28: "Build v2
# resume, then retire").
#
# ONE BODY FOR BOTH KINDS. `resume_from` is door 7's free-form input (a `tfe-` id, a plan
# path, a description) OR door 6's bare job id_hash, which used to sit in the URL. The
# response keeps the two doors' field names on purpose (`resumed_job_id`, `original_job_id`,
# `resume_from_phase`, `phase_name`, `resume_count`, `source_type`), so the three call
# sites change their URL and nothing else.
# ─────────────────────────────────────────────────────────────────────────────

# A job id_hash as the factory mints them: `<prefix>-<8 hex>` with an optional `::<owner>`.
_JOB_ID_HASH = re.compile( r"^[a-z]+-[0-9a-f]{8}(::\S+)?$" )


class ResumeJobRequest( BaseModel ):
    """Request body for POST /api/v2/resume-job."""
    resume_from           : str                = Field( ..., min_length=1, max_length=2000,
                                                        description="A stalled job's id_hash, or (TFE) a job id, a plan document path, or a description of the job" )
    lead_model_override   : Optional[ str ]    = Field( None, description="Per-resume lead model; the INI default applies when absent" )
    worker_model_override : Optional[ str ]    = Field( None, description="Per-resume worker model; the INI default applies when absent" )
    thinking_effort       : Optional[ Literal[ "low", "medium", "high", "xhigh", "max" ] ] = Field( None, description="Extended-thinking level for this resume" )


class ResumeJobResponse( BaseModel ):
    """The result of one resume-job request."""
    status            : str                  = Field( ..., description="resumed | ambiguous" )
    resumed_job_id    : Optional[ str ]      = Field( None, description="The NEW job's id_hash (resumed only)" )
    original_job_id   : Optional[ str ]      = Field( None, description="The stalled job that was resumed (resumed only)" )
    resume_from_phase : Optional[ int ]      = Field( None, description="Phase ordinal the new job resumes from" )
    phase_name        : Optional[ str ]      = Field( None, description="Phase name the new job resumes from" )
    resume_count      : Optional[ int ]      = Field( None, description="How many times this lineage has been resumed" )
    queue_position    : Optional[ int ]      = Field( None, description="Todo-queue size right after the new job was pushed; null when nothing was pushed" )
    source_type       : Optional[ str ]      = Field( None, description="How resume_from was resolved: job_id | plan_path | fuzzy | direct" )
    matched_path      : Optional[ str ]      = Field( None, description="The plan path that matched, when source_type is plan_path" )
    confidence        : Optional[ float ]    = Field( None, description="Resolver confidence" )
    candidates        : Optional[ list ]     = Field( None, description="Possible matches, when status is ambiguous" )
    diagnostic        : Optional[ str ]      = Field( None, description="Why the resolver answered as it did" )


def _job_owner_id( id_hash: str ):
    """
    The user id that owns `id_hash`, read from its job_history row.

    Requires:
        - id_hash is a job id_hash string

    Ensures:
        - returns the row's user_id, or None when no row exists
        - the owner is never parsed out of the id string: its suffix is a user_id for ordinary
          queue jobs and an email for `tfe-` ids, so a parse would lock out real owners
    """
    from cosa.rest.job_persistence import get_original_args_for_job
    info = get_original_args_for_job( id_hash )
    return None if info is None else info[ "user_id" ]


def _not_resumable_detail( target_id: str ) -> str:
    """The one 404 text for every reason a direct resume is refused, so a refusal never says why."""
    return f"Job {target_id} not found, not stalled, has no checkpoint, or cannot be resumed"


def get_todo_queue():
    """The live todo queue, from the main module — the same dependency the v1 doors used."""
    import lupin_app.main as main_module
    return main_module.jobs_todo_queue


@router.post( "/api/v2/resume-job", response_model=ResumeJobResponse )
async def v2_resume_job(
    request      : ResumeJobRequest,
    current_user : dict = Depends( get_current_user ),
    todo_queue   : Any  = Depends( get_todo_queue ),
) -> ResumeJobResponse:
    """
    Resume a stalled job from its saved checkpoint and queue the new job.

    Requires:
        - an authenticated user (get_current_user) carrying uid + email.
        - request.resume_from names a stalled job with a checkpoint, by id_hash,
          `tfe-` id, plan document path, or description.

    Ensures:
        - a job-id-shaped resume_from that is not a `tfe-` id goes straight to the
          factory (the old `/api/jobs/{id_hash}/resume-from-checkpoint` behaviour);
          everything else goes through the TFE resolver (the old
          `/api/test-fix-expediter/resume-from` behaviour, including its `ambiguous`
          answer with candidates and no job pushed).
        - returns status='resumed' with the new job id and its resume phase, and
          queue_position = the todo queue's size right after the push.
        - the model / thinking-effort overrides reach the reconstructed job; None
          overrides are ignored.

    Raises:
        - HTTPException 404 when the target is unknown, not stalled, has no checkpoint,
          or cannot be reconstructed — and, on the direct path, when the caller does not own
          the job and is not an admin (the same text, so a refusal never reveals existence).
    """
    from cosa.agents.test_fix_expediter.resume_resolver import resolve_resume_target
    from cosa.rest.agentic_job_factory import resume_job

    user_id, user_email = identity_or_401( current_user )

    text      = request.resume_from.strip()
    overrides = { k: v for k, v in {
        "lead_model_override"   : request.lead_model_override,
        "worker_model_override" : request.worker_model_override,
        "thinking_effort"       : request.thinking_effort,
    }.items() if v is not None }

    source_type = "direct"
    extra       = {}
    if _JOB_ID_HASH.match( text ) and not text.startswith( "tfe-" ):
        target_id = text
        # Ownership (row a758bd0f): the factory rebuilds the job under the ORIGINAL owner's identity, so
        # the caller must be that owner or an admin. A non-owner, an unknown id and a row with no owner all
        # get the 404 below, which therefore cannot be used to find out which ids exist.
        if not is_admin( current_user ):
            owner = await run_in_threadpool( lambda: _job_owner_id( target_id ) )
            if owner is None or str( owner ) != str( user_id ):
                raise HTTPException( status_code=404, detail=_not_resumable_detail( target_id ) )
    else:
        target = resolve_resume_target( text, user_email )
        if target.source_type == "not_found":
            raise HTTPException( status_code=404, detail=target.diagnostic )
        if target.job_id is None and target.candidates:
            return ResumeJobResponse( status="ambiguous", candidates=target.candidates, diagnostic=target.diagnostic )
        target_id   = target.job_id
        source_type = target.source_type
        extra       = { "matched_path": target.matched_path, "confidence": target.confidence, "diagnostic": target.diagnostic }

    job = await run_in_threadpool( lambda: resume_job( target_id, config_mgr=None, args_overrides=overrides or None ) )
    if job is None:
        raise HTTPException( status_code=404, detail=_not_resumable_detail( target_id ) )

    todo_queue.push( job )
    checkpoint = job._resume_checkpoint

    return ResumeJobResponse(
        status            = "resumed",
        resumed_job_id    = job.id_hash,
        original_job_id   = target_id,
        resume_from_phase = checkpoint.get( "phase_ordinal" ),
        phase_name        = checkpoint.get( "phase_name" ),
        resume_count      = checkpoint.get( "resume_count", 1 ),
        queue_position    = todo_queue.size(),
        source_type       = source_type,
        **extra
    )
