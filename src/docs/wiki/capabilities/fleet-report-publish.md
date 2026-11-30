---
capability: fleet-report-publish
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - lupin_mcp.fleet_report_tools.publish_fleet_report_impl@3d039f5a3d
  - lupin_mcp.fleet_report_tools.mark_fleet_report_tool@5f8f19badc
  - lupin_mcp.cosa_voice_mcp.publish_fleet_report@d88dc3c84d
  - lupin_cli.claude_code.hooks.lib.fleet_report_reminder.reminder_for@f1e5d9b6ea
---
# Publishing a seat's fleet report
A seat tells the fleet map what it is doing with the `publish_fleet_report` MCP tool. A hook reminds it after a task-store write. The server tools are listed in [[mcp-tool-index]].

## The tool
- `publish_fleet_report( headline, work_state, ... )` takes no identity. Session and persona come from the seat's session bridge, and the project is the server's own.
- A seat whose identity was guessed is refused.
- `publish_fleet_report_impl` posts to `/api/fleet/reports`, and each report replaces the last. An omitted part is left out of the body.
- With no persona nothing is sent, and the reason is `no_persona`. The server's refusals come back verbatim. It never raises.

## The bridge flag
- `mark_fleet_report_tool( session_id )` writes `fleet_report_tool: true` into the seat's bridge, keeping the other fields. It never creates a bridge file.
- The MCP server's session-file watcher calls it, but not for a bridge found by working directory alone.

## The reminder
- `reminder_for( payload, session_id )` runs from the PostToolUse hook and makes no network call.
- A task-store write leaves a marker in `/tmp`. The seat needs the bridge flag and a persona name, and a refused write leaves none.
- A publish removes the marker only when its result has `as_of` and no error status.
- The next other call on the main thread removes the marker and returns the reminder, once.
