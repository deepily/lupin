"""
Remind a seat to publish its fleet report after it writes to the task store.

The fleet map shows each seat's own report, and a report older than the seat's last task-store
write is flagged. This module decides, from the PostToolUse payloads alone, when to say so.
A task-store write leaves a marker file. A publish whose result is a stored record removes it.
The next other tool call that finds the marker removes it and returns the reminder, once.

A seat is reminded only when its session bridge carries `fleet_report_tool: true`, which the
cosa-voice MCP server writes when it has the publish tool. The bridge must also name a voice
persona, because the publish tool refuses a seat without one. No network call is made.

Workflow: planning-is-prompting workflow/seat-self-report.md
"""
import json
from pathlib import Path

from lupin_cli.claude_code.hooks.lib.session_bridge import find_session_by_id


_PREFIX = "mcp__cosa-voice__"

TASK_WRITE_TOOLS = tuple( _PREFIX + verb for verb in (
    "task_create", "task_transition", "task_amend", "task_edit",
    "task_reassign", "task_correlate", "task_request", "task_ask_unpark",
) )

PUBLISH_TOOL = _PREFIX + "publish_fleet_report"

REMINDER = (
    "Fleet report: you have written to the task store since your last published report. "
    "Publish it now with publish_fleet_report, then carry on."
)

MARKER_DIR = Path( "/tmp" )


def _result_object( tool_response ):
    """
    Return the JSON object a cosa-voice tool answered with, or None.

    Requires:
        - tool_response is the payload value: a JSON string, a dict, a list of content blocks, or None

    Ensures:
        - returns the dict itself, or the dict parsed from the string or from the first block's text
        - returns None for anything that does not hold a JSON object, text nested too deep to parse included
    """
    if isinstance( tool_response, list ):
        first         = tool_response[ 0 ] if tool_response else None
        tool_response = first.get( "text" ) if isinstance( first, dict ) else None
    if isinstance( tool_response, str ):
        try:
            tool_response = json.loads( tool_response )
        except ( json.JSONDecodeError, RecursionError ):
            return None
    return tool_response if isinstance( tool_response, dict ) else None


def reminder_for( payload, session_id ):
    """
    Track one tool call and return the reminder text when it is due.

    Requires:
        - payload is the PostToolUse hook payload
        - session_id is the stable session id, so the marker survives a /clear

    Ensures:
        - a task-store write by a seat with the tool and a persona name leaves a marker, unless the store refused it
        - a publish removes the marker only when its result carries `as_of` and no error status
        - any other call on the main thread removes a present marker and returns the reminder text
        - returns "" in every other case, including a subagent's call and a marker that cannot be written
    """
    if not session_id:
        return ""

    tool   = payload.get( "tool_name" )
    marker = MARKER_DIR / f"claude-hook-fleet-report-{session_id}"

    try:
        if tool in TASK_WRITE_TOOLS:
            result  = _result_object( payload.get( "tool_response" ) )
            refused = result is not None and result.get( "status" ) == "error"
            bridge  = find_session_by_id( session_id ) or {}
            named   = bool( ( bridge.get( "voice_persona" ) or {} ).get( "name" ) )
            if not refused and named and bridge.get( "fleet_report_tool" ) is True:
                marker.touch()
            return ""

        if tool == PUBLISH_TOOL:
            result = _result_object( payload.get( "tool_response" ) )
            if result is not None and "as_of" in result and result.get( "status" ) != "error":
                marker.unlink( missing_ok=True )
            return ""

        if payload.get( "agent_id" ) or not marker.exists():
            return ""

        marker.unlink()
        return REMINDER
    except OSError:
        return ""
