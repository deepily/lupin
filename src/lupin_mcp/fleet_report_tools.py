"""
The transport of the `publish_fleet_report` MCP tool, and its bridge flag.

The identity is passed in by the caller, which reads it from its own session bridge. The tool
itself takes no identity argument, so a seat does not type who it is.
"""

from lupin_cli.claude_code.hooks.lib.session_bridge import (
    _load_bridge_object, atomic_write_json, find_session_path_by_id,
)
from lupin_mcp.task_store_tools import task_store_request


FLEET_REPORT_BRIDGE_FIELD = "fleet_report_tool"


def publish_fleet_report_impl(
    api_base_url,
    api_key,
    session_id,
    stable_session_id,
    persona,
    project,
    headline,
    work_state,
    now           = None,
    just_finished = None,
    up_next       = None,
    blocked_on    = None,
    depends_on    = None,
):
    """
    POST /api/fleet/reports — replace this seat's latest report.

    Requires:
        - the four identity values come from the caller's session bridge

    Ensures:
        - with no persona nothing is sent, and the result's reason is no_persona
        - an omitted form part is left out of the body, so the server applies its own default
        - returns the stored record on success, otherwise the task_store_request error shape;
          the server's validation and persona refusals surface verbatim
        - never raises
    """
    if not persona:
        return { "status": "error", "reason": "no_persona",
                 "detail": "This session has no voice persona, so its report cannot be filed under a name." }

    report = { "headline": headline, "work_state": work_state }
    parts  = { "now": now, "just_finished": just_finished, "up_next": up_next,
               "blocked_on": blocked_on, "depends_on": depends_on }
    report.update( { key: value for key, value in parts.items() if value is not None } )
    return task_store_request(
        "POST", "/api/fleet/reports", api_base_url, api_key,
        json_body={ "session_id": session_id, "stable_session_id": stable_session_id,
                    "persona": persona, "project": project, "report": report },
    )


def mark_fleet_report_tool( session_id ):
    """
    Record in this seat's bridge that its MCP server offers the report tool.

    Requires:
        - session_id is a full session id or an 8-character prefix

    Ensures:
        - writes the boolean true under FLEET_REPORT_BRIDGE_FIELD, keeping every other field
        - returns False when no bridge file exists yet or it cannot be read; never creates one
        - never raises
    """
    try:
        path = find_session_path_by_id( session_id )
        if not path: return False
        data = _load_bridge_object( path )
        if data.get( FLEET_REPORT_BRIDGE_FIELD ) is True: return True
        data[ FLEET_REPORT_BRIDGE_FIELD ] = True
        return atomic_write_json( path, data )
    except ( ValueError, OSError ):
        return False
