"""
System administration and health monitoring endpoints.

Provides essential system management capabilities including health checks,
configuration refresh, session ID generation, authentication testing,
and WebSocket session management with cleanup functionality.
"""

import os
import time

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from cosa.config.app_timezone import get_app_timezone
from datetime import datetime
from typing import Dict, Any, Optional

# Import dependencies
from ..auth import get_current_user, get_current_user_id
from cosa.rest.auth_middleware import is_admin, require_admin
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from ..dependencies.config import get_config_manager, get_id_generator
from cosa.config.configuration_manager import ConfigurationManager
from cosa.agents.two_word_id_generator import TwoWordIdGenerator
from cosa.rest.code_identity import get_code_identity
import cosa.utils.util as du


# ─── Pydantic models for similarity confirmation toggle ──────────────
class SimilarityConfirmationRequest( BaseModel ):
    enabled: bool

class SimilarityConfirmationResponse( BaseModel ):
    enabled  : bool
    previous : Optional[ bool ] = None


def get_todo_queue():
    """
    Dependency to get todo queue from main module.

    Requires:
        - lupin_app.main module is available
        - main_module has jobs_todo_queue attribute

    Ensures:
        - Returns the todo queue instance

    Raises:
        - ImportError if main module not available
        - AttributeError if todo queue not found
    """
    import lupin_app.main as main_module
    return main_module.jobs_todo_queue

router = APIRouter(tags=["system"])

@router.get(
    "/",
    response_class = JSONResponse,
    summary        = "Root health check",
    description    = "Basic health check returning service name, status, version, and timestamp."
)
async def health_check():
    """
    Basic health check endpoint for service status monitoring.

    Requires:
        - FastAPI application is running and responsive

    Ensures:
        - Returns healthy status with service identification
        - Includes current timestamp in ISO format
        - Provides version information for monitoring systems
        - Includes `code_identity`, captured at import
        - Response is consistently formatted for health checks

    Raises:
        - None (endpoint is designed to always succeed)

    Returns:
        dict: Health status with service name, timestamp, version, and code identity
    """
    return {
        "status": "healthy",
        "service": "lupin-fastapi",
        "timestamp": du.get_current_datetime_iso(),
        # Hardcoded since 2025 and identifying nothing — kept because consumers assert
        # on it, superseded by code_identity below. THAT is what tells you which code
        # is running; this tells you only that someone typed a number once.
        "version": "0.1.0",
        "code_identity": get_code_identity()
    }

@router.get(
    "/health",
    response_class = JSONResponse,
    summary        = "Lightweight health check",
    description    = "Minimal health endpoint for high-frequency monitoring. Returns status and timestamp."
)
async def health():
    """
    Simplified health endpoint for lightweight monitoring checks.
    
    Requires:
        - FastAPI application is running and responsive
        
    Ensures:
        - Returns "ok" status for monitoring systems
        - Includes current timestamp in ISO format
        - Provides minimal response for high-frequency health checks

    Raises:
        - None (endpoint is designed to always succeed)

    Returns:
        dict: Simple status and timestamp for monitoring
    """
    # ⚠️ DELIBERATELY TWO FIELDS. `code_identity` was added here first and reverted:
    # this endpoint's stated contract is "minimal response for high-frequency health
    # checks", it backs a docker healthcheck that fires every 30s, and a test pins
    # the field count. Growing it to carry an identity payload would have been an
    # unannounced contract change for a caller that never asked. The identity lives
    # on `/` and on `/api/code-identity` instead.
    return {
        "status": "ok",
        "timestamp": du.get_current_datetime_iso()
    }


@router.get(
    "/api/busy",
    response_class = JSONResponse,
    summary        = "Is a job running on this server right now?",
    description    = "Queue occupancy for the managed-bounce guard (row 08919110) and the "
                     "venue-idle check (row e6b8fe56): inflight_agentic_jobs, run_queue_size, "
                     "todo_queue_size and the monopolize slot. Unauthenticated by design so a "
                     "host shell script can read it with no credential, and UNFILTERED — unlike "
                     "/api/get-queue/{q}, which shows only the caller's own jobs. Adds nothing "
                     "to /health."
)
async def busy():
    """
    Report whether a job is currently running, for the bounce-dev-server.sh guard.

    A restart of :7999 destroys any in-flight job. The bounce script has no auth credential,
    so it needs an unauthenticated read to refuse a bounce that would kill live work. The
    other job-state surfaces require get_current_user, and /health's contract is frozen.

    Requires:
        - lupin_app.main is importable and jobs_run_queue / jobs_todo_queue are
          initialized (server past startup)

    Ensures:
        - Returns {"inflight_agentic_jobs": int, "run_queue_size": int,
          "todo_queue_size": int, "monopolize_inflight": bool, "monopolize_id": str|None}
        - inflight_agentic_jobs = the CJ-flow shared agentic pool's in-flight count
          (running_fifo_queue.get_pool_status()); run_queue_size = the run FIFO queue
          depth. Either > 0 means a restart would destroy running work.
        - todo_queue_size = the ingress FIFO depth: work accepted but not yet started.
          No pool field moves for a queued job, which is why it is reported here.
        - Every count is fleet-wide, not per-user: these read the queue objects directly
          rather than /api/get-queue/{q}. That endpoint filters to the caller and returns
          403 to a non-admin asking for user_filter="*".
        - Adds no field to /health — that endpoint's 2-field contract is pinned by a test.

    Raises:
        - Propagates only if jobs_run_queue is absent/uninitialized. The host guard
          treats any non-200 or unreachable response as fail-open, so a transient error
          here never blocks a recovery bounce.
    """
    import lupin_app.main as main_module
    run_queue  = main_module.jobs_run_queue
    todo_queue = main_module.jobs_todo_queue
    pool       = run_queue.get_pool_status()
    return {
        "inflight_agentic_jobs" : int( pool[ "inflight_agentic_jobs" ] ),
        "run_queue_size"        : int( run_queue.size() ),
        # Row e6b8fe56 — the three fields below were the blind spot. MEASURED
        # 2026-08-25: with 2 jobs QUEUED in todo and 1 running INLINE on the
        # consumer thread, pool-status read inflight=0 / monopolize_id=null, so
        # every reader that derived "idle" from it called a backed-up venue free.
        # todo_queue_size is what makes "nothing is WAITING" answerable at all;
        # the monopolize pair is carried here so the whole verdict can be reached
        # WITHOUT credentials (pool-status requires get_current_user).
        "todo_queue_size"       : int( todo_queue.size() ),
        "monopolize_inflight"   : bool( pool[ "monopolize_inflight" ] ),
        "monopolize_id"         : pool[ "monopolize_id" ],
    }


@router.get(
    "/api/code-identity",
    response_class = JSONResponse,
    summary        = "Which code is this process actually running?",
    description    = "The git sha, branch and load time captured at MODULE IMPORT — not re-read per request."
)
async def code_identity():
    """
    The running process's frozen code identity, captured at import.

    Requires:
        - FastAPI application is running and responsive

    Ensures:
        - Returns the record captured at import; the value does not move between
          requests
        - Never re-reads the repository (a per-request read would reproduce exactly
          the lie this endpoint exists to remove)

    Raises:
        - None

    Returns:
        dict: git_sha, git_branch, git_sha_source, imported_at, pid

    Why the endpoint exists: `:8000` bind-mounts `./src` and runs `reload=False`. The file
    inside the container is the host's current file, while the imported module is whatever
    loaded at process start. Every cheap check reads the filesystem and answers the wrong
    question confidently. `docker exec <c> grep -c <symbol> <file>` finds hits that are not
    running. `docker exec <c> git rev-parse --short HEAD` reports the host's working tree.

    How to use it: compare `imported_at` against a commit's author date. If the commit is
    newer, the running process does not have it, whatever any file or any in-container
    `git` says. `src/scripts/verify-running-code.sh` makes the same comparison against
    `docker inspect`. This endpoint makes it available without a docker socket.
    """
    return get_code_identity()

@router.get(
    "/api/server-info",
    response_class = JSONResponse,
    summary        = "Get server info",
    description    = "Return current config block ID, masked database URL, and environment name."
)
async def get_server_info( config_mgr: ConfigurationManager = Depends( get_config_manager ) ):
    """
    Return current server configuration state for infrastructure monitoring.

    Requires:
        - FastAPI application is running with initialized config manager

    Ensures:
        - Returns current config block ID, masked database URL, and environment
        - Database password is always masked in the response
        - No authentication required (infrastructure metadata only)

    Returns:
        dict: config_block_id, database_url (masked), environment
    """
    from cosa.rest.db import database as db_module

    env    = os.environ.get( "LUPIN_ENV", "development" ).lower()
    db_url = str( db_module.engine.url )
    masked = db_url.replace( str( db_module.engine.url.password or "" ), "***" )

    return {
        "config_block_id" : config_mgr.config_block_id,
        "database_url"    : masked,
        "environment"     : env
    }


@router.get(
    "/api/init",
    response_class = JSONResponse,
    summary        = "Hot-reload configuration",
    description    = "Reload configuration and optionally swap active config block and database connection at runtime. ADMIN ONLY.",
    # Declared so the gate is visible in /docs, which CLAUDE.md names as the
    # authoritative API reference. `require_admin` reads the Authorization header
    # as a plain dependency, so it contributes NO security block and NO 401/403 to
    # the OpenAPI schema on its own — the spec would show this route looking exactly
    # as public as it did before the gate. admin.py declares the same pair at the
    # ROUTER level; system.py cannot, because most of its routes really are public.
    responses      = {
        401 : { "description": "Unauthorized — no bearer token" },
        403 : { "description": "Forbidden — the admin role is required" }
    }
)
async def init( config_block_id: Optional[ str ] = None, admin_user: Dict = Depends( require_admin ) ):
    """
    Refresh configuration and reload application resources without restart.

    Optionally accepts a config_block_id query parameter to hot-swap
    the server's configuration block and database connection at runtime.

    Requires:
        - caller holds a JWT carrying the "admin" role (401 without a token, 403 without the role)
        - FastAPI application is running with initialized components
        - Configuration files exist at specified paths (lupin-app.ini)
        - `LUPIN_CONFIG_MGR_CLI_ARGS` environment variable is set
        - lupin_app.main module is accessible with global components

    Ensures:
        - Reinitializes the singleton ConfigurationManager (not a throwaway)
        - If config_block_id provided, swaps database connection to match
        - Reloads solution snapshots from disk if snapshot_mgr exists
        - Returns success status with current config state

    Raises:
        - None (catches all exceptions and returns error status)

    Returns:
        dict: Success/error status with config state and timestamp

    The route is admin only. The router declares no router-level dependencies, and
    `main.py` includes it with none, behind only CORS and a security-header middleware.
    Without the admin dependency, anyone who could reach the port could swap the active
    config block and the database connection underneath a running server.
    """
    try:
        from cosa.rest.db.database import swap_database
        import cosa.rest.dependencies.config as config_module
        import lupin_app.main as main_module

        # Get the singleton config manager (not a throwaway instance)
        config_mgr = config_module.get_config_manager()

        if config_block_id is not None:
            block_id = config_block_id.replace( "+", " " )
            env_map  = {
                "Lupin: Testing"     : "testing",
                "Lupin: Development" : "development",
                "Lupin: Production"  : "production"
            }
            new_env = env_map.get( block_id, "development" )

            # Reinitialize config manager with new block (in place)
            config_mgr.init( config_block_id=block_id )

            # Swap database connection to match
            new_db_url = swap_database( new_env )
        else:
            config_mgr.init()
            new_db_url = "(unchanged)"

        config_mgr.print_configuration( brackets=True )

        # Flush every registered cache uniformly. Each cache module
        # (snapshot_mgr in main.py, prediction_engine, scope_registry,
        # any future cache) self-registers an invalidator at import time
        # via cosa.config.cache_registry; /api/init no longer needs to
        # know about each cache explicitly. Resolves Mr. Radio's
        # /api/init invalidation bug (filed 2026-05-15, session ea85fd64).
        from cosa.config.cache_registry import invalidate_all
        caches_invalidated = invalidate_all()

        # Eagerly rebuild PredictionEngine after reset so the first request
        # hitting the engine doesn't pay the cold-start cost.
        try:
            from cosa.agents.prediction_engine.prediction_engine import get_prediction_engine
            get_prediction_engine( config_mgr=config_mgr )
        except Exception as pe:
            print( f"[INIT] PredictionEngine eager-rebuild note: {pe}" )

        return {
            "status"             : "success",
            "config_block_id"    : config_mgr.config_block_id,
            "database_url"       : new_db_url,
            "environment"        : os.environ.get( "LUPIN_ENV", "development" ),
            "caches_invalidated" : caches_invalidated,
            "timestamp"          : du.get_current_datetime_iso()
        }
    except Exception as e:
        return {
            "status"    : "error",
            "message"   : f"Init failed: {str( e )}",
            "timestamp" : du.get_current_datetime_iso()
        }

@router.post(
    "/api/prediction-engine/reset",
    response_class = JSONResponse,
    summary        = "Reset PredictionEngine singleton",
    description    = "Destroy and re-create the PredictionEngine singleton with current config. Used by integration tests to ensure LanceDB table isolation between tests. Requires a credential; clears the decision rows only when drop_table is passed true.",
    # 🔴 THREE CHANGES ON 2026-09-25 (row 2d6f2221), each closing a different half of the
    # same hazard. MEASURED AT THE PATH before any of them: a TestClient call carrying no
    # credential returned 200 and reached the handler.
    #   GET -> POST      it deletes rows. A GET is reachable by a link, a prefetch or an
    #                    <img src>, with no form and no preflight — the caller need not even
    #                    intend the request. A destructive verb does not belong on GET.
    #   default True -> False   the destructive behaviour was the DEFAULT. All six callers in
    #                    the tree pass drop_table explicitly (integration fixtures), so this
    #                    breaks none of them and stops a bare call from clearing the table.
    #   + credential     require_api_key_or_jwt, not require_admin. The defect is "anyone who
    #                    can reach the port", which any-valid-credential closes. This route's
    #                    real callers are a test harness and internal server-side code — the
    #                    two shapes that dependency's own docstring names — whereas /api/init
    #                    took require_admin because it swaps the whole server's config block
    #                    and DB connection. Different blast radius, different bar. Admin
    #                    remains a one-line hardening if the operator wants it.
    dependencies   = [ Depends( require_api_key_or_jwt ) ],
    responses      = {
        401 : { "description": "Unauthorized — no valid API key or bearer token" }
    }
)
async def reset_prediction_engine( drop_table: bool = False, clear_pending: bool = False ):
    """
    Lightweight endpoint to reset the PredictionEngine singleton.

    Ensures:
        - LanceDB table is dropped if it exists and drop_table=True (server has write permission)
        - PredictionEngine singleton is destroyed and re-created
        - New instance reads current config (e.g., test LanceDB table after hot-swap)
        - No config reinit, DB swap, or snapshot reload (use /api/init for those)
        - drop_table=True with a failed clear still resets the singleton, but answers status "error"
          with table_dropped false and the cause in message, so a caller never reads it as success
        - drop_table=True and clear_pending=True are each refused unless the server runs a [Lupin: Testing]
          config block: the answer is status "error" and nothing is reset or cleared
        - clear_pending=True (test-only) empties the notification router's in-memory pending_responses map,
          which is the state a server restart loses, and reports how many entries it dropped as pending_cleared;
          the default leaves the map alone
    """
    try:
        from cosa.agents.prediction_engine.prediction_engine import PredictionEngine, get_prediction_engine
        import cosa.utils.util as cu

        config_mgr  = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        table_name  = config_mgr.get( "prediction engine lancedb table", default="prediction_decisions" )

        # clear_pending empties the map the live SSE waits read, and drop_table empties the decision rows,
        # so only a test server may be asked to do either.
        asked = [ name for name, flag in ( ( "drop_table", drop_table ), ( "clear_pending", clear_pending ) ) if flag ]
        if asked and not str( config_mgr.config_block_id ).startswith( "Lupin: Testing" ):
            return {
                "status"    : "error",
                "message"   : f"{' and '.join( asked )} {'is' if len( asked ) == 1 else 'are'} honoured only under a [Lupin: Testing] config block, not {config_mgr.config_block_id!r}; nothing was reset",
                "timestamp" : du.get_current_datetime_iso()
            }
        table_dropped = False
        clear_error   = None

        # Clear the decision store (server process has write permission, test process may not).
        # The rows go; the alembic-managed table itself is kept.
        if drop_table:
            try:
                from cosa.rest.db.database import get_db
                from cosa.rest.db.repositories.prediction_decision_repository import PredictionDecisionRepository
                with get_db() as session:
                    PredictionDecisionRepository( session ).delete_all()
                table_dropped = True
            except Exception as drop_err:
                clear_error = drop_err
                print( f"[PE-RESET] Postgres clear note: {drop_err}" )

        PredictionEngine.reset()
        engine = get_prediction_engine( config_mgr=config_mgr )

        pending_cleared = 0
        if clear_pending:
            from cosa.rest.routers import notifications
            pending_cleared = len( notifications.pending_responses )
            notifications.pending_responses.clear()

        if clear_error is not None:
            return {
                "status"           : "error",
                "message"          : f"PredictionEngine reset ran, but the decision store was not cleared: {clear_error}",
                "prediction_table" : engine.lancedb_table,
                "table_dropped"    : False,
                "pending_cleared"  : pending_cleared,
                "timestamp"        : du.get_current_datetime_iso()
            }

        return {
            "status"           : "success",
            "prediction_table" : engine.lancedb_table,
            "table_dropped"    : table_dropped,
            "pending_cleared"  : pending_cleared,
            "timestamp"        : du.get_current_datetime_iso()
        }
    except Exception as e:
        return {
            "status"  : "error",
            "message" : f"PredictionEngine reset failed: {str( e )}",
            "timestamp": du.get_current_datetime_iso()
        }


@router.get(
    "/api/prediction-engine/accuracy",
    response_class = JSONResponse,
    summary        = "Prediction engine accuracy summary",
    description    = "Accuracy of the prediction log over a window: strict whole-card correctness over scored rows, with per-category and per-type breakdowns. Admin only, because it reports across users.",
    # Declared so the gate shows in /docs; require_admin adds no 401/403 to the schema by itself.
    responses      = {
        401 : { "description": "Unauthorized — no bearer token" },
        403 : { "description": "Forbidden — the admin role is required" }
    }
)
async def prediction_engine_accuracy(
    window_days   : int           = Query( 30, ge=1, le=3650, description="Days to look back" ),
    category      : Optional[str] = Query( None, description="Only this category" ),
    response_type : Optional[str] = Query( None, description="Only this response type" ),
    sender_id     : Optional[str] = Query( None, description="Only this sender" ),
    admin_user    : Dict          = Depends( require_admin )
):
    """
    Report prediction accuracy across all users.

    Requires:
        - caller holds a JWT carrying the "admin" role (401 without a token, 403 without the role)

    Ensures:
        - returns PredictionLogRepository.get_accuracy_summary for the window and filters
        - accuracy_rate is correct over scored rows; with none scored it is None and status
          is "insufficient data"
        - rows whose forecast_source is test_override are left out of every count
        - a database failure answers 500 and never a zero that reads as an accuracy
    """
    from cosa.rest.db.database import get_db
    from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository

    with get_db() as session:
        return PredictionLogRepository( session ).get_accuracy_summary(
            window_days   = window_days,
            category      = category,
            response_type = response_type,
            sender_id     = sender_id
        )


@router.get(
    "/api/get-session-id",
    summary     = "Generate session ID",
    description = "Generate and return a unique two-word session ID for WebSocket routing."
)
async def get_session_id(
    id_gen: TwoWordIdGenerator = Depends(get_id_generator)
):
    """
    Generate and return a unique session ID for WebSocket communication routing.
    
    Requires:
        - id_gen dependency is properly initialized TwoWordIdGenerator
        - TwoWordIdGenerator has loaded word lists and is functional
        
    Ensures:
        - Generates a unique two-word hyphenated ID string
        - Logs the generated session ID for debugging
        - Returns session ID with current timestamp
        - ID is suitable for WebSocket message routing
        
    Raises:
        - None (TwoWordIdGenerator handles internal errors gracefully)
        
    Args:
        id_gen: Injected TwoWordIdGenerator dependency
        
    Returns:
        dict: Contains generated session_id and timestamp
        
    Note:
        This ID will be used to route asynchronous WebSocket messages
        to the correct client in future implementations
    """
    session_id = id_gen.get_id()
    print(f"[API] Generated new session ID: {session_id}")
    
    return {
        "session_id": session_id,
        "timestamp": du.get_current_datetime_iso()
    }

@router.get(
    "/api/auth-test",
    summary     = "Test authentication",
    description = "Verify JWT authentication is functioning. Returns authenticated user details."
)
async def auth_test(current_user: dict = Depends(get_current_user)):
    """
    Test endpoint to verify authentication system functionality.

    Requires:
        - Valid JWT authentication token in Authorization header
        - get_current_user dependency is properly configured
        - Firebase authentication system is accessible

    Ensures:
        - Returns success status with authenticated user information
        - Confirms authentication system is working correctly
        - Includes user details from JWT token payload
        - Provides timestamp for testing verification

    Raises:
        - HTTPException with 401 status if authentication fails
        - HTTPException with 401 status if token is invalid/missing

    Args:
        current_user: Authenticated user information from JWT token

    Returns:
        dict: Success message, user details, and timestamp

    Note:
        Called without an auth token, this endpoint returns 401 (Unauthorized), not 403.
    """
    return {
        "status": "success",
        "message": "Authentication is working",
        "user": current_user,
        "timestamp": du.get_current_datetime_iso()
    }

@router.get(
    "/api/websocket-sessions",
    summary     = "List WebSocket sessions",
    description = "Return the caller's own active WebSocket sessions, or every user's for an admin, with user counts and policy state."
)
async def get_websocket_sessions(
    current_user: dict = Depends(get_current_user)
):
    """
    Get the active WebSocket sessions the caller may see, with metrics over those sessions.
    
    Requires:
        - Valid JWT authentication token in Authorization header
        - lupin_app.main module is accessible
        - WebSocketManager is initialized in main module
        - WebSocketManager has get_all_sessions_info() method
        
    Ensures:
        - An admin gets every session; anybody else gets only the sessions of their own
        - Calculates session metrics, total and unique users included, over the sessions returned
        - Identifies users with multiple concurrent sessions
        - Returns single session policy configuration status
        - Includes comprehensive session details and statistics
        
    Raises:
        - HTTPException with 403 status if authentication fails
        - AttributeError if WebSocketManager not properly initialized
        
    Args:
        current_user: Authenticated user information from JWT token
        
    Returns:
        dict: Session metrics, policy info, session list, and timestamp
    """
    # Get WebSocketManager from main module
    import lupin_app.main as main_module
    websocket_manager = main_module.websocket_manager
    
    sessions = websocket_manager.get_all_sessions_info()
    if not is_admin( current_user ):
        sessions = [ session for session in sessions if session[ "user_id" ] == current_user[ "uid" ] ]
    
    # Calculate metrics
    total_sessions = len(sessions)
    user_sessions = {}
    for session in sessions:
        user_id = session.get('user_id')
        if user_id:
            if user_id not in user_sessions:
                user_sessions[user_id] = 0
            user_sessions[user_id] += 1
    
    return {
        "total_sessions": total_sessions,
        "unique_users": len(user_sessions),
        "users_with_multiple_sessions": sum(1 for count in user_sessions.values() if count > 1),
        "single_session_policy": websocket_manager.single_session_per_user,
        "sessions": sessions,
        "timestamp": du.get_current_datetime_iso()
    }

@router.post(
    "/api/websocket-sessions/cleanup",
    summary     = "Cleanup stale sessions",
    description = "Disconnect every user's WebSocket sessions older than max_age_hours, 24 by default. An age of 0 disconnects all. Admin only.",
    # Declared so the gate shows in /docs; require_admin adds no 401/403 to the schema by itself.
    responses   = {
        401 : { "description": "Unauthorized — no bearer token" },
        403 : { "description": "Forbidden — the admin role is required" }
    }
)
async def cleanup_stale_sessions(
    max_age_hours : int  = Query( 24, ge=0, description="Age in hours; 0 disconnects every session" ),
    admin_user    : Dict = Depends( require_admin )
):
    """
    Disconnect every user's WebSocket sessions older than an age limit.

    Requires:
        - caller holds the admin role (enforced by `require_admin`)
        - lupin_app.main module is accessible and holds the WebSocketManager

    Ensures:
        - disconnects each session older than max_age_hours; an age of 0 disconnects all
        - returns the number disconnected, the age used and a timestamp

    Raises:
        - HTTPException 401 without a bearer token, 403 without the admin role
        - a request validation error (422) when max_age_hours is negative or not a whole number

    Returns:
        dict: Number of sessions cleaned, age limit, and timestamp
    """
    # Get WebSocketManager from main module
    import lupin_app.main as main_module
    websocket_manager = main_module.websocket_manager
    
    cleaned = websocket_manager.cleanup_stale_sessions(max_age_hours)
    
    return {
        "sessions_cleaned": cleaned,
        "max_age_hours": max_age_hours,
        "timestamp": du.get_current_datetime_iso()
    }

@router.get(
    "/api/debug/websocket-state",
    summary     = "Debug WebSocket state",
    description = "Expose complete internal WebSocket manager state for troubleshooting. Debug endpoint."
)
async def get_websocket_state(
    admin_user: dict = Depends( require_admin )
):
    """
    Get complete internal state of WebSocket manager for debugging.

    This is a debug endpoint. It exposes internal WebSocket manager state
    for troubleshooting connection and authentication issues. It should be removed
    or protected in production environments.

    Requires:
        - caller holds the admin role (enforced by `require_admin`)
        - lupin_app.main module is accessible
        - WebSocketManager is initialized in main module

    Ensures:
        - Returns all active_connections (session IDs)
        - Returns session_to_user mapping (session → user ID)
        - Returns user_sessions mapping (user ID → list of sessions)
        - Returns session_subscriptions mapping (session → subscribed events)
        - Returns session_timestamps for age calculation
        - Includes helper analysis for quick diagnostics

    Raises:
        - AttributeError if WebSocketManager not properly initialized

    Returns:
        dict: Complete internal state with mappings and diagnostics

    Example Response:
        {
            "active_connections": ["faithful zebra", "wise penguin"],
            "session_to_user": {"wise penguin": "ricardo_felipe_ruiz_6bdc"},
            "user_sessions": {"ricardo_felipe_ruiz_6bdc": ["wise penguin"]},
            "session_subscriptions": {"wise penguin": ["*"]},
            "diagnostics": {
                "unmapped_sessions": ["faithful zebra"],
                "total_active": 2,
                "authenticated": 1,
                "unauthenticated": 1
            }
        }
    """
    # Get WebSocketManager from main module
    import lupin_app.main as main_module
    websocket_manager = main_module.websocket_manager

    # Extract internal state
    active_sessions = list(websocket_manager.active_connections.keys())
    session_to_user_map = dict(websocket_manager.session_to_user)
    user_sessions_map = {k: list(v) for k, v in websocket_manager.user_sessions.items()}
    session_subscriptions = {k: list(v) for k, v in websocket_manager.session_subscriptions.items()}

    # Build session timestamps (convert to ISO format)
    session_timestamps = {}
    for session_id, timestamp in websocket_manager.session_timestamps.items():
        session_timestamps[session_id] = timestamp.isoformat()

    # Diagnostic analysis
    unmapped_sessions = [sid for sid in active_sessions if sid not in session_to_user_map]
    authenticated_count = len(session_to_user_map)
    unauthenticated_count = len(unmapped_sessions)

    # Check for orphaned user mappings (user has sessions but none are active)
    orphaned_users = []
    for user_id, sessions in user_sessions_map.items():
        active_user_sessions = [s for s in sessions if s in active_sessions]
        if not active_user_sessions:
            orphaned_users.append(user_id)

    return {
        "active_connections": active_sessions,
        "session_to_user": session_to_user_map,
        "user_sessions": user_sessions_map,
        "session_subscriptions": session_subscriptions,
        "session_timestamps": session_timestamps,
        "diagnostics": {
            "total_active_connections": len(active_sessions),
            "authenticated_sessions": authenticated_count,
            "unauthenticated_sessions": unauthenticated_count,
            "unmapped_sessions": unmapped_sessions,
            "unique_users_connected": len(user_sessions_map),
            "orphaned_user_mappings": orphaned_users,
            "single_session_policy_enabled": websocket_manager.single_session_per_user
        },
        "timestamp": du.get_current_datetime_iso()
    }

@router.get(
    "/api/config/client",
    summary     = "Get client config",
    description = "Return client-side timing configuration including token refresh, heartbeat, and timezone."
)
async def get_client_config( user_id: str = Depends( get_current_user_id ) ):
    """
    Return client-side configuration parameters for authenticated users.

    Authentication is required: the JWT token is validated through dependency injection.

    Requires:
        - Valid JWT token in Authorization header
        - ConfigurationManager initialized
        - lupin-app.ini contains timing settings (or uses defaults)

    Ensures:
        - Returns JSON with all client timing parameters
        - Only accessible to authenticated users (401 if unauthenticated)
        - Units converted appropriately for client use
        - Fallback defaults provided for missing config values

    Args:
        user_id: Authenticated user ID (injected by dependency, ensures JWT valid)

    Returns:
        JSON response with timing parameters:
        {
            "token_refresh_check_interval_ms": 600000,    # 10 mins in milliseconds
            "token_expiry_threshold_secs": 300,           # 5 mins in seconds
            "token_refresh_dedup_window_ms": 60000,       # 60 secs in milliseconds
            "websocket_heartbeat_interval_secs": 30,      # Reference value (secs)
            "app_timezone": "America/New_York",           # IANA timezone for display
            "podcast_auto_play_here_on_finish": true      # a finished podcast starts in the Play Here player
        }
    """
    # Note: user_id parameter required by Depends() - validates JWT token
    # We don't use the actual user_id value, but it ensures authentication

    config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )

    # Fetch from config with fallback defaults
    refresh_check_interval_mins = config_mgr.get(
        "jwt token refresh check interval mins",
        default=10, return_type="int"
    )
    expiry_threshold_mins = config_mgr.get(
        "jwt token refresh expiry threshold mins",
        default=5, return_type="int"
    )
    dedup_window_secs = config_mgr.get(
        "jwt token refresh dedup window secs",
        default=60, return_type="int"
    )
    heartbeat_interval_secs = config_mgr.get(
        "websocket heartbeat interval seconds",
        default=30, return_type="int"
    )
    app_timezone = get_app_timezone( config_mgr )
    tfe_auto_fix_enabled = config_mgr.get(
        "test fix expediter auto fix enabled",
        default=False, return_type="boolean"
    )

    # TTS preview-and-pause cost-reduction feature (2026-05-13)
    tts_preview_enabled = config_mgr.get(
        "tts preview enabled",
        default=True, return_type="boolean"
    )
    tts_preview_fraction = config_mgr.get(
        "tts preview fraction",
        default=0.25, return_type="float"
    )
    tts_preview_min_chars = config_mgr.get(
        "tts preview min chars",
        default=100, return_type="int"
    )
    tts_urgent_floor_fraction = config_mgr.get(
        "tts urgent floor fraction",
        default=0.1, return_type="float"
    )

    # Podcast auto-play: a finished podcast job starts in the Play Here player by itself (row 802c94d3)
    podcast_auto_play_here_on_finish = config_mgr.get(
        "podcast auto play here on finish",
        default=True, return_type="boolean"
    )

    # Commons Traffic Visibility — broadcast-card Recent Activity feature flag (2026-05-14)
    commons_traffic_visibility_enabled = config_mgr.get(
        "commons traffic visibility enabled",
        default=True, return_type="boolean"
    )
    commons_traffic_visibility_default_hours_window = config_mgr.get(
        "commons traffic visibility default hours window",
        default="today"
    )

    lupin_env = os.environ.get( "LUPIN_ENV", "" ).lower()
    if lupin_env in [ "test", "testing" ]:
        env_label = "TEST"
    else:
        env_label = "DEVELOPMENT"

    return {
        "env_label": env_label,

        # Convert minutes → milliseconds (for setInterval)
        "token_refresh_check_interval_ms": int( refresh_check_interval_mins * 60 * 1000 ),

        # Convert minutes → seconds (for JWT exp comparison)
        "token_expiry_threshold_secs": int( expiry_threshold_mins * 60 ),

        # Convert seconds → milliseconds (for Date.now() comparison)
        "token_refresh_dedup_window_ms": int( dedup_window_secs * 1000 ),

        # Already in seconds (reference value for logging/debugging)
        "websocket_heartbeat_interval_secs": int( heartbeat_interval_secs ),

        # IANA timezone name for client-side date/time formatting.
        #
        # 🔴 THE KEY IS `app_timezone`, WITH AN UNDERSCORE, AND THAT IS THE FIX FOR
        # ROW 0e5bfa0e. This payload emitted "app timezone" — the INI key's own
        # spelling, space and all — while notifications.js has always read
        # `config.app_timezone`. So `this.appTimezone` was undefined on every
        # SUCCESSFUL fetch, and every timestamp fell back to the browser's local
        # zone. The nearby `= 'America/New_York'` in that client is the fetch-
        # FAILURE fallback only, which is why a working server looked broken and a
        # broken one looked right. The INI key keeps its space; only the wire
        # changes, and it now matches every other key in this payload and the
        # `app_timezone` that /api/arbiter/fleet-state has always emitted.
        "app_timezone": app_timezone,

        # TestFixExpediter auto-fix INI default — drives initial state of the
        # "auto-fix on failure" checkbox in the test runner submission card
        "test_fix_expediter_auto_fix_enabled": bool( tfe_auto_fix_enabled ),

        # TTS verbosity-limiter feature flags (2026-05-13; boundary-scan 2026-05-22)
        # When enabled, every TTS message is truncated client-side to roughly
        # <fraction> of its length and only that slice is synthesized. Saves TTS
        # provider character costs because providers charge at request-time.
        "tts_preview_enabled"            : bool( tts_preview_enabled ),
        "tts_preview_fraction"           : float( tts_preview_fraction ),
        "tts_preview_min_chars"          : int( tts_preview_min_chars ),
        # Urgent notifications speak at this fraction when the slider is at 0 (row cca07fd3)
        "tts_urgent_floor_fraction"      : float( tts_urgent_floor_fraction ),

        # Podcast auto-play: the page starts a finished podcast's audio in the Play Here player when true
        "podcast_auto_play_here_on_finish"                : bool( podcast_auto_play_here_on_finish ),

        # TTS interaction mode (chorus / solo) — drives mode-conditional icon
        # rendering for the per-session DND toggle on each sender card. Added
        # with the per-session DND toggle and slider move (the design note "2026.05.14-per-session-dnd-toggle-and-slider-move" was deleted in commit 8420e8b0a).
        "tts_interaction_mode"           : config_mgr.get( "tts interaction mode", default="chorus" ),

        # Commons Traffic Visibility (2026-05-14) — feature flag for the broadcast-card
        # Recent Activity stream. JS-side reads this at constructor time to gate the
        # render block + WS subscription. Default True per Q9 ratification.
        "commons_traffic_visibility_enabled"              : bool( commons_traffic_visibility_enabled ),
        "commons_traffic_visibility_default_hours_window" : commons_traffic_visibility_default_hours_window,
    }


@router.get(
    "/api/config/similarity-confirmation",
    summary     = "Get similarity confirmation toggle",
    description = "Return the current runtime state of the similarity confirmation feature."
)
async def get_similarity_confirmation(
    current_user = Depends( get_current_user ),
    todo_queue   = Depends( get_todo_queue )
):
    """
    Get current state of the similarity confirmation toggle.

    Requires:
        - Valid JWT authentication token in Authorization header
        - todo_queue dependency provides access to live config_mgr

    Ensures:
        - Returns JSON with current enabled/disabled state

    Returns:
        dict: { "enabled": true/false }
    """
    enabled = todo_queue.config_mgr.get(
        "similarity confirmation enabled", default=True, return_type="boolean"
    )
    return { "enabled": enabled }


@router.post(
    "/api/config/similarity-confirmation",
    summary     = "Set similarity confirmation toggle",
    description = "Toggle the similarity confirmation feature at runtime. Returns new and previous values."
)
async def set_similarity_confirmation(
    body: SimilarityConfirmationRequest,
    current_user = Depends( get_current_user ),
    todo_queue   = Depends( get_todo_queue )
):
    """
    Set the similarity confirmation toggle at runtime.

    Requires:
        - Valid JWT authentication token in Authorization header
        - body.enabled is a boolean
        - todo_queue dependency provides access to live config_mgr

    Ensures:
        - Updates similarity_confirmation_enabled in the queue's config_mgr
        - Returns new value and previous value for verification

    Returns:
        dict: { "enabled": true/false, "previous": true/false }
    """
    previous = todo_queue.config_mgr.get(
        "similarity confirmation enabled", default=True, return_type="boolean"
    )
    todo_queue.config_mgr.set_config(
        "similarity confirmation enabled", str( body.enabled ).lower()
    )
    return { "enabled": body.enabled, "previous": previous }


# ─── Managed dev-server bounce (R2/R3: the web-client button path) ────
# The web process CANNOT restart its own container, so this endpoint does not run
# the bounce script. It drops a trigger file into the shared io/ mount that the
# host-side daemon (src/scripts/bounce-watcher.sh) acts on — that daemon survives
# the restart, runs the sanctioned bounce-dev-server.sh (warn → restart → poll),
# and the restarted server self-emits the all-clear from its startup hook.
#
# The endpoint's job is to make sure the button never LIES: it refuses with a plain
# reason when the watcher is not running (503) or a bounce is already underway
# (409), so a press that can't take effect says so instead of spinning forever and
# looking exactly like a slow restart.
_BOUNCE_DIR_REL              = "/io/bounce"
_BOUNCE_HEARTBEAT_STALE_SECS = 30   # watcher stamps every ~2s; older than this ⇒ not running
_BOUNCE_INPROGRESS_MAX_SECS  = 90   # bounce-dev-server.sh health deadline is 60s + headroom


def _bounce_paths():
    """Return (base_dir, heartbeat, trigger, inprogress) under the shared io/ mount."""
    base = du.get_project_root() + _BOUNCE_DIR_REL
    return base, base + "/watcher-heartbeat", base + "/bounce.trigger", base + "/bounce.inprogress"


def _read_epoch( path ):
    """Read an epoch-second integer from path, or None if missing/unparseable."""
    try:
        with open( path ) as f:
            return int( f.read().strip() )
    except ( FileNotFoundError, ValueError ):
        return None


class BounceResponse( BaseModel ):
    status    : str
    reason    : Optional[ str ] = None
    detail    : Optional[ str ] = None
    timestamp : str


@router.post(
    "/api/system/bounce",
    response_class = JSONResponse,
    summary        = "Bounce the dev server",
    description    = "Request a managed restart of :7999 via the host-side watcher. Warns the fleet, restarts the container, and the restarted server self-emits the all-clear."
)
async def bounce_dev_server( current_user = Depends( get_current_user ) ):
    """
    Trigger the sanctioned managed bounce of the dev server from a web client.

    The web process lives inside the container it would restart, so it cannot run the
    bounce itself. This endpoint only drops a trigger file for the host-side watcher.
    It first verifies the watcher is alive and no bounce is already running.

    Requires:
        - Valid JWT (Authorization: Bearer …) — same as the clients' other POSTs
        - Host-side src/scripts/bounce-watcher.sh running against the same io/ mount

    Ensures:
        - 409 if a bounce is already in progress (checked first, so a heartbeat that
          goes quiet during a bounce is not misreported as a dead watcher)
        - 503 with a plain reason if the watcher heartbeat is missing or stale
        - 202 otherwise, and the trigger file is written; the watcher runs
          bounce-dev-server.sh and the server self-emits the all-clear on startup

    Raises:
        - HTTPException(401) via get_current_user if unauthenticated

    Returns:
        JSONResponse: { status, reason?/detail?, timestamp } with the code above
    """
    base, heartbeat_path, trigger_path, inprogress_path = _bounce_paths()
    now = int( time.time() )

    # Already bouncing? Checked FIRST: while the script runs, the watcher is busy and
    # its heartbeat goes stale — the in-progress marker is what tells the two apart.
    inprogress_ts = _read_epoch( inprogress_path )
    if inprogress_ts is not None and ( now - inprogress_ts ) < _BOUNCE_INPROGRESS_MAX_SECS:
        return JSONResponse(
            status_code = 409,
            content     = {
                "status"    : "in_progress",
                "reason"    : "A dev-server bounce is already running — wait for the all-clear.",
                "timestamp" : du.get_current_datetime_iso()
            }
        )

    # Watcher alive? A missing or stale heartbeat means the host-side daemon is not
    # running, so a trigger would sit unclaimed and the button would spin forever.
    heartbeat_ts = _read_epoch( heartbeat_path )
    if heartbeat_ts is None or ( now - heartbeat_ts ) > _BOUNCE_HEARTBEAT_STALE_SECS:
        age = "missing" if heartbeat_ts is None else f"{now - heartbeat_ts}s old"
        return JSONResponse(
            status_code = 503,
            content     = {
                "status"    : "watcher_unavailable",
                "reason"    : f"Bounce watcher is not running (heartbeat {age}). "
                              f"Start src/scripts/bounce-watcher.sh on the host, then retry.",
                "timestamp" : du.get_current_datetime_iso()
            }
        )

    # Drop the trigger. The watcher claims it within one poll interval (~2s).
    os.makedirs( base, exist_ok=True )
    with open( trigger_path, "w" ) as f:
        f.write( str( now ) )

    return JSONResponse(
        status_code = 202,
        content     = {
            "status"    : "triggered",
            "detail"    : "Warning the fleet, then restarting the server (~20s). Watch for the all-clear.",
            "timestamp" : du.get_current_datetime_iso()
        }
    )