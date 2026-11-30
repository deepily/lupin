#!/usr/bin/env python3
"""
Which USER-BLOCKED option the Stop-hook poke gives each seat.

Rick ruled that a worker may contact him directly only in speakerphone mode.
A manager keeps the direct ask. A muted worker DMs its manager.
A seat the hook cannot read gets the manager route too.

Every case drives the real `_resolve_owed_state` over a real bridge file in a temporary directory.
So the role read, the speakerphone read, the decision and the template are all real.

Venue: :7999-eligible; no server, no network.
"""
import json
import os
from unittest.mock import patch

import pytest

from lupin_cli.claude_code.hooks import stop
from lupin_cli.claude_code.hooks.lib import session_bridge
from lupin_cli.claude_code.hooks.lib.heartbeat_work_owed import (
    TODO_IN_PROGRESS, build_poke_reason, evaluate_work_owed,
)

SID = "11111111-2222-3333-4444-555555555555"

DIRECT_ASK = "3. USER-BLOCKED — fire ask_yes_no / ask_multiple_choice / converse THIS turn."
ESCALATE   = ( "3. USER-BLOCKED — DM your manager the question (dm_send); your manager asks Rick. "
               "Do not call ask_* yourself while speakerphone is off." )

SETTINGS = { "enabled": True, "poke_cap": 3, "owed_source_from_store": False,
             "verification_threshold_seconds": 600, "poke_output_enabled": True }


@pytest.fixture
def sessions( tmp_path, monkeypatch ):
    """A private sessions directory; returns a writer for this session's bridge file."""
    monkeypatch.setattr( session_bridge, "SESSION_DIR", tmp_path )
    monkeypatch.setattr( session_bridge, "_can_trust_host_pids", lambda: False )

    def write( text=None, **fields ):
        data = { "session_id": SID, "stable_session_id": SID, **fields }
        ( tmp_path / f"cc-{os.getpid()}.json" ).write_text( json.dumps( data ) if text is None else text )

    return write


def _poke_reason():
    """The reason the real owed-state resolution would block this Stop with."""
    p = "lupin_cli.claude_code.hooks.stop."
    with patch( p + "load_heartbeat_settings", return_value=dict( SETTINGS ) ), \
         patch( p + "read_hold_resilient", return_value=None ), \
         patch( p + "get_poke_count", return_value=0 ), \
         patch( p + "replay_task_state", return_value={ "1": "in_progress" } ), \
         patch( p + "_gather_outstanding_delegations", return_value=[ ] ), \
         patch( p + "_gather_unanswered_inbound_questions", return_value={ "owed": [ ], "stale": [ ] } ), \
         patch( p + "verify_tick_line", return_value="" ), \
         patch( p + "_board_sweep_line", return_value="" ), \
         patch( p + "_backlog_count_from_store", return_value=( True, 0 ) ), \
         patch( p + "log_to_stream" ):
        state = stop._resolve_owed_state( SID, "/t.jsonl" )
    return state[ "result" ][ "hook_output" ][ "reason" ]


def _assert_direct( reason ):
    assert DIRECT_ASK in reason and "Re-ask until answered." in reason
    assert "DM your manager" not in reason


def _assert_escalates( reason ):
    assert ESCALATE in reason
    assert "--awaiting peer:<manager>" in reason
    assert "ask_yes_no" not in reason and "Re-ask until answered" not in reason


@pytest.mark.parametrize( "speakerphone_on", [ True, False ] )
def test_a_manager_seat_keeps_the_direct_ask( sessions, speakerphone_on ):
    sessions( role="manager", speakerphone_on=speakerphone_on )
    _assert_direct( _poke_reason() )


def test_a_standing_manager_spawned_with_another_role_keeps_the_direct_ask( sessions ):
    sessions( role="author", manager_figure_implicit=True, speakerphone_on=False )
    _assert_direct( _poke_reason() )


def test_a_worker_with_speakerphone_off_is_sent_to_its_manager( sessions ):
    sessions( role="author", manager_figure_implicit=False, speakerphone_on=False )
    _assert_escalates( _poke_reason() )


def test_a_worker_with_speakerphone_on_keeps_the_direct_ask( sessions ):
    sessions( role="author", manager_figure_implicit=False, speakerphone_on=True )
    _assert_direct( _poke_reason() )


def test_no_bridge_file_is_sent_to_its_manager( sessions ):
    _assert_escalates( _poke_reason() )


def test_a_corrupt_bridge_file_is_sent_to_its_manager( sessions ):
    sessions( text="{ not json" )
    _assert_escalates( _poke_reason() )


@pytest.mark.parametrize( "reader", [
    "lupin_cli.claude_code.hooks.lib.manager_figure.is_manager_figure",
    "lupin_cli.claude_code.hooks.stop.get_speakerphone",
] )
def test_a_reader_that_raises_is_sent_to_its_manager( sessions, reader ):
    sessions( role="author", manager_figure_implicit=False, speakerphone_on=True )
    with patch( reader, side_effect=RuntimeError( "unreadable" ) ):
        _assert_escalates( _poke_reason() )


def test_a_caller_that_says_nothing_gets_the_safe_text():
    verdict = evaluate_work_owed( todo_items=[ { "status": TODO_IN_PROGRESS, "owned_by_me": True } ] )
    _assert_escalates( build_poke_reason( verdict ) )
    _assert_direct( build_poke_reason( verdict, may_ask_user=True ) )
