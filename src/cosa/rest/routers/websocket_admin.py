"""
WebSocket administration endpoints for connection and session management.

Covers connection statistics, reading or disconnecting one session, the
single-session policy and the list of event types. The session list and the
cleanup are in system.py.
"""

from fastapi import APIRouter, Depends, HTTPException
from datetime import datetime
from typing import Dict

import cosa.utils.util as du

# Import dependencies
from cosa.rest.auth import get_current_user
from cosa.rest.auth_middleware import is_admin, require_admin
from cosa.rest.websocket_manager import WebSocketManager

router = APIRouter(prefix="/api", tags=["websocket-admin"])

# Global dependencies (temporary access via main module)
def get_websocket_manager():
    """
    Dependency to get WebSocket manager from main module.
    
    Requires:
        - lupin_app.main module is available
        - main_module has websocket_manager attribute
        
    Ensures:
        - Returns the WebSocket manager instance
        - Provides access to WebSocket administration
        
    Raises:
        - ImportError if main module not available
        - AttributeError if websocket_manager not found
    """
    import lupin_app.main as main_module
    return main_module.websocket_manager

@router.get(
    "/websocket-sessions/stats",
    summary     = "Get WebSocket statistics",
    description = "Return detailed connection statistics and subscription pattern breakdown."
)
async def get_websocket_stats(
    current_user: dict = Depends(get_current_user),
    websocket_manager: WebSocketManager = Depends(get_websocket_manager)
):
    """
    Get detailed statistics about WebSocket connections and subscription patterns.
    
    Requires:
        - Valid JWT authentication token in Authorization header
        - websocket_manager is properly initialized WebSocketManager
        - WebSocketManager has get_subscription_stats() method
        - WebSocketManager has get_connection_count() method
        - WebSocketManager has user_sessions attribute
        
    Ensures:
        - Retrieves comprehensive WebSocket connection statistics
        - Provides subscription pattern analysis and metrics
        - Returns connection and user counts with detailed breakdowns
        - Includes current timestamp for monitoring purposes
        
    Raises:
        - HTTPException with 403 status if authentication fails
        - AttributeError if WebSocketManager methods not available
        
    Args:
        current_user: Authenticated user information from JWT token
        websocket_manager: Injected WebSocket manager dependency
        
    Returns:
        dict: Connection statistics, subscription stats, and timestamp
    """
    subscription_stats = websocket_manager.get_subscription_stats()
    
    return {
        "connection_count": websocket_manager.get_connection_count(),
        "user_count": len(websocket_manager.user_sessions),
        "subscription_stats": subscription_stats,
        "timestamp": du.get_current_datetime_iso()
    }

@router.get(
    "/websocket-sessions/{session_id}",
    summary     = "Get session details",
    description = "Return one of your own WebSocket sessions by ID; an admin may read any. Any other ID answers 404."
)
async def get_websocket_session(
    session_id: str,
    current_user: dict = Depends(get_current_user),
    websocket_manager: WebSocketManager = Depends(get_websocket_manager)
):
    """
    Return one WebSocket session, to its owner or to an admin.

    Requires:
        - current_user holds `uid`; a missing `roles` counts as no roles

    Ensures:
        - an admin gets any connected session; anyone else gets only a session registered to their own uid
        - another user's session, a session with no owner and an unknown id raise the same 404

    Raises:
        - HTTPException 401 when the caller is not signed in
        - HTTPException 404 when there is no such session, or it is not the caller's to read

    Returns:
        dict: The session as `get_session_info` describes it
    """
    session_info = websocket_manager.get_session_info( session_id )

    # One answer for "not yours" and "no such session", so a caller cannot learn which ids exist
    if not session_info or not ( is_admin( current_user ) or session_info[ "user_id" ] == current_user[ "uid" ] ):
        raise HTTPException( status_code=404, detail="Session not found" )

    return session_info

@router.delete(
    "/websocket-sessions/{session_id}",
    summary     = "Force disconnect session",
    description = "Disconnect one of your own WebSocket sessions; an admin may disconnect any. Any other ID answers 404."
)
async def disconnect_websocket_session(
    session_id: str,
    current_user: dict = Depends(get_current_user),
    websocket_manager: WebSocketManager = Depends(get_websocket_manager)
):
    """
    Disconnect one WebSocket session, for its owner or for an admin.

    Requires:
        - current_user holds `uid`; a missing `roles` counts as no roles

    Ensures:
        - an admin disconnects any connected session; anyone else only a session registered to their own uid
        - another user's session, a session with no owner and an unknown id raise the same 404
        - a refused request leaves every session connected

    Raises:
        - HTTPException 401 when the caller is not signed in
        - HTTPException 404 when the session is not connected, or is not the caller's to disconnect

    Returns:
        dict: Session ID, disconnection status, and timestamp
    """
    is_allowed = is_admin( current_user ) or websocket_manager.session_to_user.get( session_id ) == current_user[ "uid" ]

    # One answer for "not yours" and "not connected", so a caller cannot learn which ids exist
    if not is_allowed or not websocket_manager.is_connected( session_id ):
        raise HTTPException( status_code=404, detail="Session not found or already disconnected" )

    websocket_manager.disconnect( session_id )

    return {
        "session_id": session_id,
        "status": "disconnected",
        "timestamp": du.get_current_datetime_iso()
    }

@router.put(
    "/websocket-sessions/single-session-policy",
    summary     = "Set single-session policy",
    description = "Enable or disable the single-session-per-user enforcement policy, for every user. Admin only.",
    # Declared so the gate shows in /docs; require_admin adds no 401/403 to the schema by itself.
    responses   = {
        401 : { "description": "Unauthorized — no bearer token" },
        403 : { "description": "Forbidden — the admin role is required" }
    }
)
async def update_single_session_policy(
    enabled: bool,
    admin_user: Dict = Depends( require_admin ),
    websocket_manager: WebSocketManager = Depends(get_websocket_manager)
):
    """
    Enable or disable the single-session-per-user policy, for every user.

    Requires:
        - caller holds the admin role (enforced by `require_admin`)

    Ensures:
        - the policy applies to new connections at once; live ones are left alone
        - returns the new state and a timestamp

    Raises:
        - HTTPException 401 without a bearer token, 403 without the admin role

    Returns:
        dict: Updated policy status and timestamp
    """
    websocket_manager.set_single_session_policy(enabled)
    
    return {
        "single_session_policy": enabled,
        "timestamp": du.get_current_datetime_iso()
    }

@router.get(
    "/websocket-events",
    summary     = "List available events",
    description = "Return sorted list of all available WebSocket event types."
)
async def get_available_events(
    current_user: dict = Depends(get_current_user),
    websocket_manager: WebSocketManager = Depends(get_websocket_manager)
):
    """
    Get comprehensive list of available WebSocket event types for introspection.
    
    Requires:
        - Valid JWT authentication token in Authorization header
        - websocket_manager is properly initialized WebSocketManager
        - WebSocketManager has available_events attribute
        
    Ensures:
        - Retrieves all available WebSocket event types
        - Returns events in sorted order for consistent output
        - Provides total count of available events
        - Includes timestamp for event type inventory
        
    Raises:
        - HTTPException with 403 status if authentication fails
        - AttributeError if WebSocketManager available_events not accessible
        
    Args:
        current_user: Authenticated user information from JWT token
        websocket_manager: Injected WebSocket manager dependency
        
    Returns:
        dict: Sorted event list, total count, and timestamp
    """
    return {
        "available_events": sorted(list(websocket_manager.available_events)),
        "total_events": len(websocket_manager.available_events),
        "timestamp": du.get_current_datetime_iso()
    }