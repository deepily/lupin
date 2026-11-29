"""
Unit tests for swe_team/orchestrator.py — SweTeamOrchestrator HELPERS tier:
  __init__ (incl. proxy setup arcs), _notify, _emit_state, _gated_confirmation,
  _persist_trust_feedback, _on_circuit_breaker_trip, _emit_proxy_summary_notification,
  _check_in_with_user, _drain_user_messages, _parse_task_specs, _fallback_single_task,
  _build_agent_options, get_state, stop, _calculate_progress.

The async SDK-delegation PHASE methods live in test_orchestrator_phases.py.

ALL boundaries mocked: team_io (cosa_interface), the decision proxy + its TrustTracker/
CircuitBreaker, ConfigurationManager, requests (HTTP), get_db. NO LLM/SDK/network/DB.

Created 2026-05-31 by Extra 1 🪨 (CoSA coverage campaign, swe_team lane, orchestrator).
"""

from datetime import datetime, timezone
from cosa.agents.utils.agent_notification_dispatcher import ConfirmationAnswer
import asyncio
import io
import sys
import types
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, MagicMock, patch

import cosa.agents.swe_team.orchestrator as orch_mod
from cosa.agents.swe_team.orchestrator import SweTeamOrchestrator
from cosa.agents.swe_team.config import SweTeamConfig
from cosa.agents.swe_team.state import OrchestratorState, TaskSpec
from cosa.agents.swe_team.safety_limits import SafetyLimitError
from cosa.agents.utils.agent_notification_dispatcher import ConfirmationAnswer


def _run( coro ):
    return asyncio.run( coro )


def _mk_orch( debug=False, **cfg_over ):
    """Construct a dry-run orchestrator."""
    cfg = SweTeamConfig( dry_run=True, **cfg_over )
    return SweTeamOrchestrator( task_description="Build X", config=cfg, job_id="swe-1", debug=debug )


# ============================================================================
# __init__
# ============================================================================

class TestInit( unittest.TestCase ):

    def test_default_session_id_when_none( self ):
        o = SweTeamOrchestrator( task_description="t", config=SweTeamConfig() )
        self.assertTrue( o.session_id.startswith( "st-" ) )

# ============================================================================
# _notify / _emit_state
# ============================================================================

class TestNotifyAndEmit( unittest.TestCase ):

    def test_notify_with_job_id_passes_queue_run( self ):
        o = _mk_orch()
        team_io = MagicMock(); team_io.notify_progress = AsyncMock()
        _run( o._notify( team_io, "hi", role="coder", priority="low", abstract="a", progress_group_id="pg" ) )
        kwargs = team_io.notify_progress.await_args.kwargs
        self.assertEqual( kwargs[ "queue_name" ], "run" )
        self.assertEqual( kwargs[ "job_id" ], "swe-1" )

    def test_notify_without_job_id_passes_queue_none( self ):
        o = SweTeamOrchestrator( task_description="t", config=SweTeamConfig() )
        o.job_id = None
        team_io = MagicMock(); team_io.notify_progress = AsyncMock()
        _run( o._notify( team_io, "hi" ) )
        self.assertIsNone( team_io.notify_progress.await_args.kwargs[ "queue_name" ] )

    def test_emit_state_no_callback( self ):
        o = _mk_orch()
        _run( o._emit_state( OrchestratorState.INITIALIZING, OrchestratorState.CODING ) )  # no raise

    def test_emit_state_callback_invoked( self ):
        cb = AsyncMock()
        o = SweTeamOrchestrator( task_description="t", config=SweTeamConfig(),
                                 on_state_change=cb )
        _run( o._emit_state( OrchestratorState.INITIALIZING, OrchestratorState.CODING, { "x": 1 } ) )
        cb.assert_awaited_once()

    def test_emit_state_callback_exception_swallowed( self ):
        cb = AsyncMock( side_effect=RuntimeError( "cb boom" ) )
        o = SweTeamOrchestrator( task_description="t", config=SweTeamConfig(),
                                 on_state_change=cb )
        _run( o._emit_state( OrchestratorState.INITIALIZING, OrchestratorState.CODING ) )  # no raise


# ============================================================================
# _gated_confirmation
# ============================================================================

class TestGatedConfirmation( unittest.TestCase ):

    def _ask( self, raw ):
        team_io = MagicMock()
        team_io.ask_confirmation_answer = AsyncMock(
            return_value=ConfirmationAnswer( stance=None, comment=None, raw=raw, source="human" ) )
        approved = _run( _mk_orch()._gated_confirmation( "Proceed?", "lead", "no", 60, "ctx", team_io ) )
        return approved, team_io.ask_confirmation_answer

    def test_a_yes_is_approval_and_the_ask_carries_every_argument( self ):
        approved, ask = self._ask( "yes" )
        self.assertIs( approved, True )
        ask.assert_awaited_once_with( "Proceed?", "lead", "no", 60, "ctx" )

    def test_a_qualified_yes_is_still_approval( self ):
        self.assertIs( self._ask( "yes [comment: but slowly]" )[ 0 ], True )

    def test_a_no_and_a_neither_are_not_approval( self ):
        self.assertIs( self._ask( "no" )[ 0 ], False )
        self.assertIs( self._ask( "neither" )[ 0 ], False )


# ============================================================================
# _persist_trust_feedback / _on_circuit_breaker_trip / _emit_proxy_summary
# ============================================================================

# ============================================================================
# _check_in_with_user / _drain_user_messages
# ============================================================================

class TestCheckInAndDrain( unittest.TestCase ):

    def test_checkin_disabled_returns_none( self ):
        o = _mk_orch( enable_checkins=False )
        self.assertIsNone( _run( o._check_in_with_user( MagicMock(), "prompt" ) ) )

    def test_checkin_substantive_feedback( self ):
        o = _mk_orch( enable_checkins=True )
        t = MagicMock()
        t.get_feedback = AsyncMock( return_value="please use module Y" )
        t.is_approval = MagicMock( return_value=False )
        with patch.object( o, "_drain_user_messages", return_value=[] ):
            out = _run( o._check_in_with_user( t, "prompt" ) )
        self.assertEqual( out, "please use module Y" )

    def test_checkin_approval_returns_none( self ):
        o = _mk_orch( enable_checkins=True )
        t = MagicMock()
        t.get_feedback = AsyncMock( return_value="yes go ahead" )
        t.is_approval = MagicMock( return_value=True )
        with patch.object( o, "_drain_user_messages", return_value=[] ):
            self.assertIsNone( _run( o._check_in_with_user( t, "prompt" ) ) )

    def test_checkin_with_queued_messages_approved( self ):
        o = _mk_orch( enable_checkins=True )
        t = MagicMock()
        t.get_feedback = AsyncMock( return_value=None )
        t.is_approval = MagicMock( return_value=True )
        with patch.object( o, "_drain_user_messages", return_value=[ { "message": "m", "priority": "normal" } ] ), \
             patch.object( o, "_analyze_user_messages", AsyncMock( return_value="ANALYSIS" ) ), \
             patch.object( o, "_notify", AsyncMock() ), \
             patch.object( o, "_gated_confirmation", AsyncMock( return_value=True ) ):
            out = _run( o._check_in_with_user( t, "prompt" ) )
        self.assertEqual( out, "ANALYSIS" )   # approved → analysis returned as feedback

    def test_checkin_queued_messages_not_approved_falls_to_feedback( self ):
        # 516->522: gated_confirmation False → skip the approved-return, fall to get_feedback.
        o = _mk_orch( enable_checkins=True )
        t = MagicMock()
        t.get_feedback = AsyncMock( return_value="more guidance" )
        t.is_approval = MagicMock( return_value=False )
        with patch.object( o, "_drain_user_messages", return_value=[ { "message": "m", "priority": "urgent" } ] ), \
             patch.object( o, "_analyze_user_messages", AsyncMock( return_value="ANALYSIS" ) ), \
             patch.object( o, "_notify", AsyncMock() ), \
             patch.object( o, "_gated_confirmation", AsyncMock( return_value=False ) ):
            out = _run( o._check_in_with_user( t, "prompt" ) )
        self.assertEqual( out, "more guidance" )

    def test_drain_empty_and_nonempty( self ):
        o = _mk_orch()
        self.assertEqual( o._drain_user_messages(), [] )
        o._user_messages.put( { "message": "a" } )
        o._user_messages.put( { "message": "b" } )
        drained = o._drain_user_messages()
        self.assertEqual( len( drained ), 2 )
        self.assertTrue( o._user_messages.empty() )


# ============================================================================
# _parse_task_specs / _fallback_single_task
# ============================================================================

class TestParseTaskSpecs( unittest.TestCase ):

    def setUp( self ):
        self.o = _mk_orch()

    def test_plain_json_array( self ):
        raw = '[{"title":"a","objective":"o","output_format":"f"}]'
        specs = self.o._parse_task_specs( raw )
        self.assertEqual( len( specs ), 1 )
        self.assertEqual( specs[ 0 ].title, "a" )

    def test_fenced_json( self ):
        raw = '```json\n[{"title":"a","objective":"o","output_format":"f"}]\n```'
        specs = self.o._parse_task_specs( raw )
        self.assertEqual( specs[ 0 ].title, "a" )

    def test_json_object_wrapped_to_list( self ):
        # `if not isinstance(data, list)` TRUE arc — single object → wrapped.
        raw = '{"title":"solo","objective":"o","output_format":"f"}'
        specs = self.o._parse_task_specs( raw )
        self.assertEqual( len( specs ), 1 )
        self.assertEqual( specs[ 0 ].title, "solo" )

    def test_empty_list_falls_back( self ):
        specs = self.o._parse_task_specs( "[]" )
        self.assertEqual( len( specs ), 1 )                    # fallback single task
        self.assertEqual( specs[ 0 ].objective, "Build X" )

    def test_invalid_json_falls_back( self ):
        specs = self.o._parse_task_specs( "{ not json" )
        self.assertEqual( len( specs ), 1 )
        self.assertEqual( specs[ 0 ].objective, "Build X" )

    def test_fallback_single_task_shape( self ):
        specs = self.o._fallback_single_task()
        self.assertEqual( len( specs ), 1 )
        self.assertEqual( specs[ 0 ].assigned_role, "coder" )


# ============================================================================
# _build_agent_options / get_state / stop / _calculate_progress
# ============================================================================

class TestBuildOptionsStateStop( unittest.TestCase ):

    def test_build_options_lead_plan_mode( self ):
        o = _mk_orch()
        opts = o._build_agent_options( "lead" )
        self.assertEqual( opts.permission_mode, "plan" )

    def test_build_options_coder_with_team_io_accept_edits( self ):
        o = _mk_orch()
        opts = o._build_agent_options( "coder", team_io=MagicMock() )
        self.assertEqual( opts.permission_mode, "acceptEdits" )
        self.assertIsNotNone( opts.can_use_tool )

    def test_build_options_tester_with_team_io( self ):
        o = _mk_orch()
        opts = o._build_agent_options( "tester", team_io=MagicMock() )
        self.assertEqual( opts.permission_mode, "acceptEdits" )

    def test_build_options_coder_without_team_io_plan( self ):
        o = _mk_orch()
        opts = o._build_agent_options( "coder", team_io=None )
        self.assertEqual( opts.permission_mode, "plan" )

    def test_stop_sets_flag_and_state( self ):
        o = _mk_orch()
        out = _run( o.stop() )
        self.assertTrue( o._stop_requested )
        self.assertEqual( out[ "orchestrator_state" ], "stopped" )

    def test_calculate_progress_maps_states( self ):
        o = _mk_orch()
        o.current_state = OrchestratorState.INITIALIZING
        self.assertEqual( o._calculate_progress(), 5 )
        o.current_state = OrchestratorState.COMPLETED
        self.assertEqual( o._calculate_progress(), 100 )
        o.current_state = OrchestratorState.CODING
        self.assertEqual( o._calculate_progress(), 50 )


if __name__ == "__main__":
    unittest.main()
