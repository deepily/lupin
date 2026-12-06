"""
Unit tests for the fleet report reminder in the PostToolUse hook.

A seat that has the publish tool is reminded once when it wrote to the task store and has not
published since. A seat without the tool is never reminded.
"""

import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

import cosa.utils.util as cu
from lupin_cli.claude_code.hooks import post_tool_use
from lupin_cli.claude_code.hooks.lib import fleet_report_reminder as reminder
from lupin_cli.claude_code.hooks.lib import session_bridge

STABLE    = "3cea9cb6-70ae-4747-931b-93f74f25998d"
CLEARED   = "bbbbbbbb-70ae-4747-931b-93f74f25998d"
PREFIX    = "mcp__cosa-voice__"
PUBLISH   = PREFIX + "publish_fleet_report"
STORED    = json.dumps( { "session_id": STABLE, "as_of": "2026-11-29T23:35:00+00:00", "report": {} } )
REFUSED   = json.dumps( { "status": "error", "http_status": 422, "errors": [ "headline too long" ] } )
WRITTEN   = json.dumps( { "item": { "id": "x" }, "event": {} } )
READ_VERBS = { "task_query", "task_get", "task_approve_line", "task_approve_batch_line", "task_promotion_status" }


@pytest.fixture( autouse=True )
def marker_dir( tmp_path ):
    with patch.object( reminder, "MARKER_DIR", tmp_path ):
        yield tmp_path


@pytest.fixture
def bridge( tmp_path ):
    """A real bridge file in a temporary sessions directory, read through the real reader."""
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    path = sessions / "cc-1.json"

    def write( **fields ):
        data = { "session_id": STABLE, "stable_session_id": STABLE, "session_ids": [ STABLE ],
                 "voice_persona": { "name": "arnold" }, **fields }
        path.write_text( json.dumps( data ) )

    write( fleet_report_tool=True )
    with patch.object( session_bridge, "SESSION_DIR", sessions ), \
         patch.object( session_bridge, "_can_trust_host_pids", return_value=False ):
        yield write


def call( tool, response=WRITTEN, session_id=STABLE, **extra ):
    payload = { "tool_name": tool, "tool_response": response, **extra }
    return reminder.reminder_for( payload, session_id )


def write_row( verb="task_transition", response=WRITTEN ):
    return call( PREFIX + verb, response )


class TestReminding:

    def test_a_write_then_another_call_reminds_once( self, bridge ):
        assert write_row() == ""
        assert call( "Read" ) == reminder.REMINDER
        assert call( "Read" ) == ""

    @pytest.mark.parametrize( "verb", [ "task_create", "task_transition", "task_amend", "task_edit",
                                        "task_reassign", "task_correlate", "task_request", "task_ask_unpark" ] )
    def test_each_write_verb_arms_the_reminder( self, bridge, verb ):
        write_row( verb )
        assert call( "Bash" ) == reminder.REMINDER

    def test_back_to_back_writes_do_not_remind_between_them( self, bridge ):
        assert write_row( "task_amend" ) == ""
        assert write_row( "task_transition" ) == ""

    def test_a_later_write_arms_it_again( self, bridge ):
        write_row()
        call( "Read" )
        write_row()
        assert call( "Read" ) == reminder.REMINDER

    def test_no_write_no_reminder( self, bridge ):
        assert call( "Read" ) == ""

    def test_a_task_read_does_not_arm( self, bridge ):
        call( PREFIX + "task_query" )
        assert call( "Read" ) == ""

    def test_a_refused_write_does_not_arm( self, bridge ):
        write_row( response=REFUSED )
        assert call( "Read" ) == ""

    @pytest.mark.parametrize( "response", [ "not json", None, [ { "type": "text", "text": WRITTEN } ] ] )
    def test_a_write_with_an_unrecognised_result_still_arms( self, bridge, response ):
        write_row( response=response )
        assert call( "Read" ) == reminder.REMINDER


class TestPublishing:

    @pytest.mark.parametrize( "response", [ STORED, json.loads( STORED ), [ { "type": "text", "text": STORED } ] ] )
    def test_a_successful_publish_clears( self, bridge, response ):
        write_row()
        assert call( PUBLISH, response ) == ""
        assert call( "Read" ) == ""

    @pytest.mark.parametrize( "response", [
        REFUSED,
        json.dumps( { "status": "error", "as_of": "x" } ),
        json.dumps( { "ok": True } ),
        "Error: server unreachable",
        None,
        [],
        [ { "type": "image" } ],
        [ "text" ],
        json.dumps( [ 1 ] ),
    ] )
    def test_a_publish_without_a_success_result_does_not_clear( self, bridge, response ):
        write_row()
        assert call( PUBLISH, response ) == ""
        assert call( "Read" ) == reminder.REMINDER

    def test_a_publish_with_nothing_pending_is_quiet( self, bridge ):
        assert call( PUBLISH, STORED ) == ""


class TestParsing:

    TOO_DEEP = "[" * 100000

    def test_another_tools_result_is_never_parsed( self, bridge ):
        write_row()
        with patch.object( reminder, "_result_object", side_effect=AssertionError( "parsed" ) ):
            assert call( "mcp__x__y", self.TOO_DEEP ) == reminder.REMINDER

    def test_a_write_with_a_result_nested_too_deep_still_arms( self, bridge ):
        write_row( response=self.TOO_DEEP )
        assert call( "Read" ) == reminder.REMINDER

    def test_a_publish_with_a_result_nested_too_deep_does_not_clear( self, bridge ):
        write_row()
        assert call( PUBLISH, self.TOO_DEEP ) == ""
        assert call( "Read" ) == reminder.REMINDER


class TestWhoIsReminded:

    @pytest.mark.parametrize( "flag", [ None, False, "true" ] )
    def test_a_seat_without_the_tool_is_never_reminded( self, bridge, flag ):
        bridge( fleet_report_tool=flag )
        write_row()
        assert call( "Read" ) == ""

    @pytest.mark.parametrize( "persona", [ None, {}, { "name": "" }, { "name": None } ] )
    def test_a_seat_with_no_persona_is_never_reminded( self, bridge, persona ):
        bridge( fleet_report_tool=True, voice_persona=persona )
        write_row()
        assert call( "Read" ) == ""

    def test_a_seat_with_no_bridge_is_never_reminded( self, bridge ):
        reminder.reminder_for( { "tool_name": PREFIX + "task_create" }, "no-such-session" )
        assert reminder.reminder_for( { "tool_name": "Read" }, "no-such-session" ) == ""

    def test_the_marker_is_keyed_on_the_stable_id_so_it_survives_a_clear( self, bridge, marker_dir ):
        write_row()
        bridge( fleet_report_tool=True, session_id=CLEARED, session_ids=[ STABLE, CLEARED ] )
        assert [ p.name for p in marker_dir.glob( "claude-hook-*" ) ] == [ f"claude-hook-fleet-report-{STABLE}" ]
        assert call( "Read" ) == reminder.REMINDER

    def test_a_subagent_is_not_reminded_and_the_main_thread_still_is( self, bridge ):
        write_row()
        assert call( "Read", agent_id="a1" ) == ""
        assert call( "Read" ) == reminder.REMINDER

    def test_an_empty_session_id_does_nothing( self, bridge, marker_dir ):
        assert call( PREFIX + "task_create", session_id="" ) == ""
        assert not list( marker_dir.glob( "claude-hook-*" ) )

    def test_an_unwritable_marker_directory_is_quiet( self, bridge, marker_dir ):
        with patch.object( reminder, "MARKER_DIR", marker_dir / "absent" ):
            assert write_row() == ""
            assert call( "Read" ) == ""


class TestHookWiring:
    """The assembled PostToolUse main() carries the reminder out as additionalContext."""

    def run_hook( self, tool, response, messages=() ):
        out = []
        payload = { "tool_name": tool, "tool_input": {}, "tool_response": response, "session_id": CLEARED }
        with patch.object( post_tool_use, "read_hook_input", return_value=payload ), \
             patch.object( post_tool_use, "emit_json", side_effect=out.append ), \
             patch.object( post_tool_use, "resolve_stable_session_id", return_value=STABLE ), \
             patch.object( post_tool_use, "drain_and_acknowledge", return_value=list( messages ) ), \
             patch.object( post_tool_use, "format_voice_context", return_value="VOICE" if messages else "" ), \
             patch.object( post_tool_use, "enrich_voice_context", side_effect=lambda ctx, msgs: ctx ), \
             patch.object( post_tool_use, "touch_bridge_mtime" ), \
             patch.object( post_tool_use, "kill_idle_waiter" ), \
             patch.object( post_tool_use, "set_idle_detection_field" ), \
             patch.object( post_tool_use, "send_tts" ), \
             patch.object( post_tool_use, "log_payload" ), \
             patch( "lupin_cli.claude_code.hooks.lib.heartbeat_events.emit_task_transition" ):
            post_tool_use.main()
        return out[ 0 ]

    def test_a_write_then_a_read_injects_the_reminder_under_the_stable_id( self, bridge ):
        assert self.run_hook( PREFIX + "task_amend", WRITTEN ) == {}
        got = self.run_hook( "Read", "" )
        assert got[ "hookSpecificOutput" ][ "additionalContext" ] == reminder.REMINDER

    def test_the_reminder_follows_buffered_voice_messages( self, bridge ):
        self.run_hook( PREFIX + "task_amend", WRITTEN )
        got = self.run_hook( "Read", "", messages=[ "m" ] )
        assert got[ "hookSpecificOutput" ][ "additionalContext" ] == "VOICE\n\n" + reminder.REMINDER


def test_every_task_verb_on_the_mcp_server_is_listed_as_a_read_or_a_write():
    source = Path( cu.get_project_root(), "src/lupin_mcp/cosa_voice_mcp.py" ).read_text()
    verbs  = set( re.findall( r"^(?:async )?def (task_\w+)\(", source, re.MULTILINE ) )
    writes = { name.removeprefix( PREFIX ) for name in reminder.TASK_WRITE_TOOLS }
    assert verbs, "found no task verbs, so this guard is measuring nothing"
    assert writes.isdisjoint( READ_VERBS )
    assert verbs == writes | READ_VERBS
