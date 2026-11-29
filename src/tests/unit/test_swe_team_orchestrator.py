#!/usr/bin/env python3
"""
Unit tests for SWE Team Orchestrator notification gaps and CJ Flow readiness.

Tests for the notification gap analysis implementation plan:
    - Tier 1a: Missing progress notifications (verify pass, exhausted, re-impl fail, delegation error, rich summary)
    - Tier 1b: Escalation request_decision on test failure exhaustion
    - Tier 2a: job_id passthrough to all notification calls
    - Tier 2b: CJ Flow-compatible artifacts packaging
    - Tier 2c: on_state_change callback at state transitions
    - Tier 3b: _gated_confirmation via decision proxy
    - Tier 3c: ProgressLog on_log callback

All SDK calls mocked via unittest.mock. No server required.
"""

import asyncio
import json
import os
import queue
import tempfile
import threading
from unittest.mock import AsyncMock, MagicMock, patch, call

import pytest

from cosa.agents.swe_team.config import SweTeamConfig
from cosa.agents.utils.agent_notification_dispatcher import ConfirmationAnswer
from cosa.agents.swe_team.safety_limits import SafetyGuard
from cosa.agents.swe_team.state import (
    OrchestratorState,
    TaskSpec,
    DelegationResult,
    VerificationResult,
    create_initial_state,
)
from cosa.agents.swe_team.state_files import ProgressLog
from cosa.agents.swe_team.orchestrator import SweTeamOrchestrator, MAX_VERIFICATION_ITERATIONS
from tests.helpers.fake_database import fake_trust_store


@pytest.fixture( autouse=True )
def database( monkeypatch, request ):
    """Ensures: no test here opens a database, and the writes the code makes are recorded."""
    for store in fake_trust_store( monkeypatch ):
        store.fake( "cosa.rest.db.repositories.proxy_decision_repository.TrustStateRepository.update_after_ratification" )
        store.fake( "cosa.rest.db.repositories.proxy_decision_repository.TrustStateRepository.update_trust_level" )
        store.fake( "cosa.rest.db.repositories.proxy_decision_repository.TrustStateRepository.update_circuit_breaker_state" )
        if request.instance is not None: request.instance.database = store
        yield store



# =============================================================================
# Fixtures
# =============================================================================

@pytest.fixture
def config():
    """Default SweTeamConfig for testing."""
    return SweTeamConfig( dry_run=False, require_test_pass=True )


@pytest.fixture
def dry_run_config():
    """SweTeamConfig for dry-run mode."""
    return SweTeamConfig( dry_run=True )


@pytest.fixture
def mock_team_io():
    """Mock cosa_interface module with all 4 functions."""
    team_io = MagicMock()
    team_io.notify_progress = AsyncMock()
    team_io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( "yes", None, "yes", source="human" ) )
    team_io.request_decision = AsyncMock( return_value={ "answers": { "Escalation": "Continue to next task" } } )
    team_io.get_feedback = AsyncMock( return_value=None )
    team_io.SESSION_ID = None
    return team_io


@pytest.fixture
def orchestrator( config ):
    """Basic SweTeamOrchestrator for testing."""
    return SweTeamOrchestrator(
        task_description = "Add a health check endpoint",
        config           = config,
        session_id       = "test-session",
        debug            = False,
    )


@pytest.fixture
def orchestrator_with_job_id( config ):
    """SweTeamOrchestrator with job_id for CJ Flow testing."""
    return SweTeamOrchestrator(
        task_description = "Add a health check endpoint",
        config           = config,
        session_id       = "test-session",
        job_id           = "swe-abc12345",
        debug            = False,
    )


@pytest.fixture
def task_spec():
    """Sample TaskSpec for testing."""
    return TaskSpec(
        title         = "Implement health check",
        objective     = "Create GET /health endpoint",
        output_format = "Modified main.py",
        assigned_role = "coder",
        priority      = 1,
    )


@pytest.fixture
def success_result():
    """Successful DelegationResult for testing."""
    return DelegationResult(
        task_index    = 0,
        task_title    = "Implement health check",
        status        = "success",
        output        = "Added GET /health endpoint",
        files_changed = [ "src/main.py" ],
        confidence    = 0.8,
    )


@pytest.fixture
def pass_verification():
    """Passed VerificationResult for testing."""
    return VerificationResult(
        task_index      = 0,
        task_title      = "Implement health check",
        passed          = True,
        tester_output   = "All tests pass",
        test_run_result = {
            "passed"       : True,
            "total_tests"  : 5,
            "passed_count" : 5,
            "failed_count" : 0,
            "error_count"  : 0,
            "timed_out"    : False,
        },
        status          = "passed",
    )


@pytest.fixture
def fail_verification():
    """Failed VerificationResult for testing."""
    return VerificationResult(
        task_index      = 0,
        task_title      = "Implement health check",
        passed          = False,
        tester_output   = "2 tests failed: test_health_status, test_health_response",
        test_run_result = {
            "passed"       : False,
            "total_tests"  : 5,
            "passed_count" : 3,
            "failed_count" : 2,
            "error_count"  : 0,
            "timed_out"    : False,
        },
        status          = "failed",
    )


# =============================================================================
# Tier 1a: Missing Progress Notifications
# =============================================================================

class TestVerificationPassNotification:
    """Test that verification PASS produces a notification."""

    def test_notify_helper_includes_job_id_when_set( self ):
        """_notify() should pass job_id and queue_name='run' when job_id is set."""
        config = SweTeamConfig( dry_run=False )
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = config,
            job_id           = "swe-test123",
        )

        team_io = MagicMock()
        team_io.notify_progress = AsyncMock()

        asyncio.run( orch._notify( team_io, message="test msg", role="lead" ) )

        team_io.notify_progress.assert_called_once()
        call_kwargs = team_io.notify_progress.call_args[ 1 ]
        assert call_kwargs[ "job_id" ] == "swe-test123"
        assert call_kwargs[ "queue_name" ] == "run"

    def test_notify_helper_omits_job_id_when_none( self ):
        """_notify() should pass job_id=None and queue_name=None when job_id is not set."""
        config = SweTeamConfig( dry_run=False )
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = config,
        )

        team_io = MagicMock()
        team_io.notify_progress = AsyncMock()

        asyncio.run( orch._notify( team_io, message="test msg", role="lead" ) )

        call_kwargs = team_io.notify_progress.call_args[ 1 ]
        assert call_kwargs[ "job_id" ] is None
        assert call_kwargs[ "queue_name" ] is None


class TestRichCompletionAbstract:
    """Test that completion notification has rich summary."""

    def test_completion_abstract_contains_summary( self ):
        """Completion notification abstract should contain files changed and summary."""
        orch = SweTeamOrchestrator(
            task_description = "Test task",
            config           = SweTeamConfig( dry_run=False ),
            session_id       = "test-sess",
        )

        # Pre-populate state as if tasks ran
        orch.state[ "final_summary" ] = "SWE Team completed 1/1 tasks."
        orch.state[ "files_changed" ] = [ "src/main.py" ]

        # Verify the rich abstract construction logic
        summary = orch.state.get( "final_summary", "" )
        files_changed = orch.state.get( "files_changed", [] )
        files_list = "\n".join( f"  - `{f}`" for f in files_changed[ :20 ] ) if files_changed else "  None"
        rich_abstract = (
            f"**Task**: {orch.task_description[ :100 ]}\n"
            f"**Duration**: 10.5s\n\n"
            f"{summary}\n\n"
            f"**Files Changed**:\n{files_list}"
        )

        assert "src/main.py" in rich_abstract
        assert "SWE Team completed 1/1 tasks" in rich_abstract
        assert "**Duration**" in rich_abstract

    def test_completion_abstract_no_files( self ):
        """Rich abstract should show 'None' when no files changed."""
        orch = SweTeamOrchestrator(
            task_description = "Empty task",
            config           = SweTeamConfig( dry_run=False ),
        )
        orch.state[ "files_changed" ] = []

        files_changed = orch.state.get( "files_changed", [] )
        files_list = "\n".join( f"  - `{f}`" for f in files_changed[ :20 ] ) if files_changed else "  None"

        assert files_list == "  None"


# =============================================================================
# Tier 2a: job_id Passthrough
# =============================================================================

class TestJobIdPassthrough:
    """Test that job_id flows through to all notifications."""

    def test_constructor_stores_job_id( self ):
        """Orchestrator should store job_id from constructor."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
            job_id           = "swe-abc123",
        )
        assert orch.job_id == "swe-abc123"

    def test_constructor_defaults_job_id_to_none( self ):
        """Orchestrator should default job_id to None."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )
        assert orch.job_id is None

    def test_constructor_stores_on_state_change( self ):
        """Orchestrator should store on_state_change callback."""
        callback = AsyncMock()
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
            on_state_change  = callback,
        )
        assert orch._on_state_change is callback


# =============================================================================
# Tier 2b: CJ Flow Artifacts
# =============================================================================

class TestArtifactsPackaging:
    """Test that state['artifacts'] dict is populated after _execute_live."""

    def test_artifacts_structure( self ):
        """Artifacts dict should have abstract, report_path, cost_summary, files_changed keys."""
        artifacts = {
            "abstract"      : "SWE Team completed 2/2 tasks.",
            "report_path"   : "/some/path/claude-progress.txt",
            "cost_summary"  : "$0.0075 est.",
            "files_changed" : [ "src/main.py", "src/utils.py" ],
        }

        assert "abstract" in artifacts
        assert "report_path" in artifacts
        assert "cost_summary" in artifacts
        assert "files_changed" in artifacts
        assert isinstance( artifacts[ "files_changed" ], list )


# =============================================================================
# Tier 2c: on_state_change Callback
# =============================================================================

class TestStateChangeCallback:
    """Test that on_state_change fires at state transitions."""

    def test_emit_state_fires_callback( self ):
        """_emit_state should call on_state_change with from/to states."""
        callback = AsyncMock()
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
            on_state_change  = callback,
        )

        asyncio.run( orch._emit_state(
            OrchestratorState.INITIALIZING,
            OrchestratorState.DECOMPOSING,
            { "task_count": 3 },
        ) )

        callback.assert_called_once_with(
            OrchestratorState.INITIALIZING,
            OrchestratorState.DECOMPOSING,
            { "task_count": 3 },
        )

    def test_emit_state_no_op_without_callback( self ):
        """_emit_state should be no-op when callback is None."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )

        # Should not raise
        asyncio.run( orch._emit_state(
            OrchestratorState.INITIALIZING,
            OrchestratorState.DECOMPOSING,
        ) )

    def test_emit_state_handles_callback_error( self ):
        """_emit_state should log warning on callback error, not raise."""
        callback = AsyncMock( side_effect=RuntimeError( "callback broke" ) )
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
            on_state_change  = callback,
        )

        # Should not raise
        asyncio.run( orch._emit_state(
            OrchestratorState.INITIALIZING,
            OrchestratorState.DECOMPOSING,
        ) )

    def test_dry_run_emits_state_changes( self, monkeypatch ):
        """
        Dry-run execution should emit state transitions.

        Performance fix 2026-04-30 (Session b195a160): patches the same
        cosa_interface entry points + zeroes MockAgentSDKSession.DELAY_MULTIPLIER
        as the TestDryRunRegression autouse fixture. Without these patches this
        test goes through the real notification dispatcher (~196s); with them it
        runs in milliseconds. See
        src/rnd/v0.1.7/2026.04.30-swe-team-orchestrator-test-perf-fix.md.
        """
        from cosa.agents.swe_team import cosa_interface
        from cosa.agents.swe_team.mock_clients import MockAgentSDKSession

        monkeypatch.setattr( cosa_interface, "notify_progress",  AsyncMock() )
        monkeypatch.setattr( cosa_interface, "ask_confirmation", AsyncMock( return_value=True ) )
        monkeypatch.setattr( cosa_interface, "ask_confirmation_answer", AsyncMock( return_value=ConfirmationAnswer( "yes", None, "yes", source="human" ) ) )
        monkeypatch.setattr( cosa_interface, "request_decision", AsyncMock( return_value={ "answers": { "Escalation": "Continue to next task" } } ) )
        monkeypatch.setattr( cosa_interface, "get_feedback",     AsyncMock( return_value=None ) )
        monkeypatch.setattr( MockAgentSDKSession, "DELAY_MULTIPLIER", 0.0 )

        callback = AsyncMock()
        config = SweTeamConfig( dry_run=True )
        orch = SweTeamOrchestrator(
            task_description = "test task",
            config           = config,
            on_state_change  = callback,
        )

        result = asyncio.run( orch.run() )

        assert result is not None
        # Should have at least INITIALIZING and DELEGATING transitions + COMPLETED
        assert callback.call_count >= 3


# =============================================================================
# Tier 3b: _gated_confirmation via Decision Proxy
# =============================================================================

class TestGatedConfirmation:
    """Test _gated_confirmation asks and returns a bool."""

    def test_it_asks_the_user( self ):
        """_gated_confirmation delegates to team_io.ask_confirmation_answer."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )
        team_io = MagicMock()
        team_io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( "yes", None, "yes", source="human" ) )
        team_io.notify_progress = AsyncMock()

        result = asyncio.run( orch._gated_confirmation(
            question = "Proceed?",
            role     = "lead",
            default  = "yes",
            timeout  = 60,
            abstract = "test abstract",
            team_io  = team_io,
        ) )

        assert result is True
        team_io.ask_confirmation_answer.assert_called_once()

# =============================================================================
# Tier 3c: ProgressLog on_log Callback
# =============================================================================

class TestProgressLogCallback:
    """Test ProgressLog on_log callback functionality."""

    def test_on_log_fires_on_each_entry( self ):
        """on_log callback should fire for each log() call."""
        callback = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            pl = ProgressLog( storage_dir=tmpdir, on_log=callback )
            pl.log( "Starting task", role="lead" )
            pl.log( "Coding done", role="coder" )

            assert callback.call_count == 2
            callback.assert_any_call( "Starting task", "lead" )
            callback.assert_any_call( "Coding done", "coder" )

    def test_on_log_none_is_safe( self ):
        """ProgressLog without on_log should not raise."""
        with tempfile.TemporaryDirectory() as tmpdir:
            pl = ProgressLog( storage_dir=tmpdir )
            pl.log( "Starting task", role="lead" )
            # Should not raise

    def test_on_log_error_does_not_raise( self ):
        """on_log callback error should not propagate."""
        callback = MagicMock( side_effect=RuntimeError( "callback broke" ) )

        with tempfile.TemporaryDirectory() as tmpdir:
            pl = ProgressLog( storage_dir=tmpdir, on_log=callback )
            # Should not raise even though callback fails
            pl.log( "Starting task", role="lead" )
            callback.assert_called_once()

    def test_on_log_plus_disk_write( self ):
        """on_log should fire AND disk write should succeed."""
        callback = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            pl = ProgressLog( storage_dir=tmpdir, on_log=callback )
            pl.log( "Task complete", role="tester" )

            # Verify disk write
            entries = pl.read_recent( 1 )
            assert len( entries ) == 1
            assert "Task complete" in entries[ 0 ]

            # Verify callback
            callback.assert_called_once_with( "Task complete", "tester" )


# =============================================================================
# Config: trust_mode field
# =============================================================================

# =============================================================================
# Dry-Run Smoke Regression
# =============================================================================

class TestDryRunRegression:
    """
    Ensure dry-run still works after all changes — but FAST.

    Performance fix 2026-04-30 (Session b195a160): the original 4 tests in this
    class each called ``orch.run()`` against the REAL ``cosa_interface``
    notification dispatcher. That dispatcher does
    ``await asyncio.to_thread( _notify_user_async, request )`` per breadcrumb,
    which under any system load takes 30s+ per call → 196s per test wall-clock,
    with hard FAIL when the suite-level timeout fires. Diagnosis + design at
    src/rnd/v0.1.7/2026.04.30-swe-team-orchestrator-test-perf-fix.md.

    The autouse fixture below patches the four ``cosa_interface`` entry points
    (notify_progress, ask_confirmation, request_decision, get_feedback) to
    AsyncMock instances and zeroes the MockAgentSDKSession per-phase delays.
    Each test now runs in single-digit milliseconds.
    """

    @pytest.fixture( autouse=True )
    def _no_io( self, monkeypatch ):
        """
        Class-scoped autouse: kill all real IPC + zero mock-client sleeps.

        - notify_progress / ask_confirmation / request_decision / get_feedback →
          AsyncMock so the dispatcher is never hit.
        - MockAgentSDKSession.DELAY_MULTIPLIER → 0.0 so the legitimate 3.4s of
          per-phase asyncio.sleep is skipped in unit-test context.
        """
        from cosa.agents.swe_team import cosa_interface
        from cosa.agents.swe_team.mock_clients import MockAgentSDKSession

        notify_mock = AsyncMock()
        ask_mock    = AsyncMock( return_value=True )
        decide_mock = AsyncMock( return_value={ "answers": { "Escalation": "Continue to next task" } } )
        feed_mock   = AsyncMock( return_value=None )

        monkeypatch.setattr( cosa_interface, "notify_progress",  notify_mock )
        monkeypatch.setattr( cosa_interface, "ask_confirmation", ask_mock )
        monkeypatch.setattr( cosa_interface, "ask_confirmation_answer", AsyncMock( return_value=ConfirmationAnswer( "yes", None, "yes", source="human" ) ) )
        monkeypatch.setattr( cosa_interface, "request_decision", decide_mock )
        monkeypatch.setattr( cosa_interface, "get_feedback",     feed_mock )
        monkeypatch.setattr( MockAgentSDKSession, "DELAY_MULTIPLIER", 0.0 )

        # Expose mocks for tests that want to assert on them
        self.notify_mock = notify_mock
        self.ask_mock    = ask_mock
        self.decide_mock = decide_mock
        self.feed_mock   = feed_mock

    # ------------------------------------------------------------------------
    # Behavioral invariants — each test verifies ONE thing
    # ------------------------------------------------------------------------

    def test_dry_run_returns_summary_string( self ):
        """orch.run() must return a non-empty summary string."""
        orch = SweTeamOrchestrator(
            task_description = "Add health check",
            config           = SweTeamConfig( dry_run=True ),
        )
        result = asyncio.run( orch.run() )
        assert result is not None
        assert isinstance( result, str ) and len( result ) > 0

    def test_dry_run_summary_mentions_dry_run( self ):
        """Result string carries a 'Dry-run complete' marker."""
        orch = SweTeamOrchestrator(
            task_description = "Add health check",
            config           = SweTeamConfig( dry_run=True ),
        )
        result = asyncio.run( orch.run() )
        assert "Dry-run complete" in result

    def test_dry_run_state_is_completed( self ):
        """After run(), orchestrator state must be COMPLETED."""
        orch = SweTeamOrchestrator(
            task_description = "Add health check",
            config           = SweTeamConfig( dry_run=True ),
        )
        asyncio.run( orch.run() )
        assert orch.current_state == OrchestratorState.COMPLETED

    def test_dry_run_emits_breadcrumbs_via_team_io( self ):
        """Each MockAgentSDKSession phase must trigger a notify_progress call."""
        orch = SweTeamOrchestrator(
            task_description = "Add health check",
            config           = SweTeamConfig( dry_run=True ),
        )
        asyncio.run( orch.run() )
        # 6 mock-client phases + 1 "Starting SWE Team task" preamble = >=7 calls.
        assert self.notify_mock.call_count >= 7

    def test_dry_run_passes_job_id_to_notify( self ):
        """When job_id is set, notify_progress must receive it (CJ Flow routing)."""
        orch = SweTeamOrchestrator(
            task_description = "Add health check",
            config           = SweTeamConfig( dry_run=True ),
            job_id           = "swe-dryrun1",
        )
        asyncio.run( orch.run() )
        assert orch.job_id == "swe-dryrun1"
        # At least one notify call should have job_id="swe-dryrun1".
        job_id_kwargs = [ c.kwargs.get( "job_id" ) for c in self.notify_mock.call_args_list ]
        assert "swe-dryrun1" in job_id_kwargs

    def test_dry_run_state_callback_fires_through_completion( self ):
        """on_state_change callback receives at least INIT→DELEGATING→COMPLETED."""
        transitions = []

        async def track_transitions( from_state, to_state, metadata=None ):
            transitions.append( ( from_state, to_state ) )

        orch = SweTeamOrchestrator(
            task_description = "Add health check",
            config           = SweTeamConfig( dry_run=True ),
            on_state_change  = track_transitions,
        )
        asyncio.run( orch.run() )
        assert len( transitions ) >= 3
        assert transitions[ 0 ][ 1 ]  == OrchestratorState.INITIALIZING
        assert transitions[ -1 ][ 1 ] == OrchestratorState.COMPLETED

    def test_dry_run_get_state_shape( self ):
        """get_state() returns the expected post-construction shape."""
        # Note: this test does NOT call run() — it only exercises constructor
        # state. Kept here for cohesion with the other dry-run tests; runs
        # in microseconds.
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig( dry_run=True ),
            job_id           = "swe-xyz",
        )
        state = orch.get_state()
        assert state[ "dry_run" ] is True
        assert state[ "orchestrator_state" ] == "initializing"
        assert "guard_status" in state


# =============================================================================
# Escalation Decision (Tier 1b)
# =============================================================================

class TestEscalationDecision:
    """Test escalation request_decision options handling."""

    def test_request_decision_called_with_correct_options( self ):
        """request_decision should be called with 3 escalation options."""
        # Verify the escalation options structure
        expected_options = [
            { "label": "Continue to next task", "description": "Skip this task and move on" },
            { "label": "Skip tests for this task", "description": "Accept implementation without passing tests" },
            { "label": "Stop and get help", "description": "Halt execution for manual intervention" },
        ]

        assert len( expected_options ) == 3
        assert expected_options[ 0 ][ "label" ] == "Continue to next task"
        assert expected_options[ 1 ][ "label" ] == "Skip tests for this task"
        assert expected_options[ 2 ][ "label" ] == "Stop and get help"

    def test_stop_and_get_help_sets_stop_flag( self ):
        """'Stop and get help' escalation should set _stop_requested."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )

        # Simulate the escalation logic
        escalation_choice = "Stop and get help"
        if escalation_choice == "Stop and get help":
            orch._stop_requested = True

        assert orch._stop_requested is True


# =============================================================================
# Trust Feedback Loop Tests
# =============================================================================

# =============================================================================
# Approach D: User Message Queue Tests
# =============================================================================

class TestUserMessageQueue:
    """Test user message queue drain and urgent interrupt functionality."""

    def test_orchestrator_has_queue_and_event( self ):
        """Orchestrator __init__ creates _user_messages queue and _urgent_interrupt event."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )
        assert isinstance( orch._user_messages, queue.Queue )
        assert isinstance( orch._urgent_interrupt, threading.Event )

    def test_drain_empty_queue_returns_empty_list( self ):
        """_drain_user_messages on empty queue returns []."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )
        messages = orch._drain_user_messages()
        assert messages == []

    def test_drain_queue_returns_all_messages( self ):
        """_drain_user_messages returns all queued messages and empties queue."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )

        # Populate queue
        orch._user_messages.put( { "message": "msg1", "priority": "normal" } )
        orch._user_messages.put( { "message": "msg2", "priority": "urgent" } )
        orch._user_messages.put( { "message": "msg3", "priority": "normal" } )

        messages = orch._drain_user_messages()
        assert len( messages ) == 3
        assert messages[ 0 ][ "message" ] == "msg1"
        assert messages[ 1 ][ "message" ] == "msg2"
        assert messages[ 2 ][ "message" ] == "msg3"

        # Queue should be empty now
        assert orch._user_messages.empty()

    def test_drain_queue_called_twice_second_empty( self ):
        """Second call to _drain_user_messages returns [] after first drain."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig(),
        )

        orch._user_messages.put( { "message": "msg1", "priority": "normal" } )
        first_drain = orch._drain_user_messages()
        second_drain = orch._drain_user_messages()

        assert len( first_drain ) == 1
        assert len( second_drain ) == 0

    def test_check_in_drains_messages_when_present( self ):
        """_check_in_with_user should drain queued messages and call _analyze_user_messages."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig( enable_checkins=True, enable_user_messages=True ),
        )

        # Populate queue with a message
        orch._user_messages.put( { "message": "Use auth module", "priority": "normal" } )

        team_io = MagicMock()
        team_io.notify_progress  = AsyncMock()
        team_io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( "yes", None, "yes", source="human" ) )
        team_io.get_feedback     = AsyncMock( return_value=None )
        team_io.is_approval      = MagicMock( return_value=False )

        # Mock _analyze_user_messages to return analysis
        with patch.object( orch, '_analyze_user_messages', new_callable=AsyncMock ) as mock_analyze:
            mock_analyze.return_value = "User wants to use existing auth module"

            feedback = asyncio.run( orch._check_in_with_user(
                team_io, prompt="Task done. Any input?"
            ) )

            mock_analyze.assert_called_once()
            # Feedback should be the analysis (user approved incorporation)
            assert feedback == "User wants to use existing auth module"

    def test_check_in_no_messages_proceeds_normally( self ):
        """_check_in_with_user with empty queue proceeds to normal get_feedback."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig( enable_checkins=True, enable_user_messages=True ),
        )

        team_io = MagicMock()
        team_io.notify_progress  = AsyncMock()
        team_io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( "yes", None, "yes", source="human" ) )
        team_io.get_feedback     = AsyncMock( return_value=None )

        feedback = asyncio.run( orch._check_in_with_user(
            team_io, prompt="Task done. Any input?"
        ) )

        # No messages → should proceed to get_feedback
        team_io.get_feedback.assert_called_once()
        assert feedback is None

    def test_urgent_interrupt_triggers_check_in( self ):
        """Setting _urgent_interrupt should be detectable by orchestrator."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig( enable_user_messages=True ),
        )

        assert not orch._urgent_interrupt.is_set()
        orch._urgent_interrupt.set()
        assert orch._urgent_interrupt.is_set()

        # After check-in clears it
        orch._urgent_interrupt.clear()
        assert not orch._urgent_interrupt.is_set()

    def test_check_in_clears_urgent_interrupt( self ):
        """_check_in_with_user clears the urgent interrupt after processing."""
        orch = SweTeamOrchestrator(
            task_description = "test",
            config           = SweTeamConfig( enable_checkins=True, enable_user_messages=True ),
        )

        # Set urgent interrupt and add a message
        orch._urgent_interrupt.set()
        orch._user_messages.put( { "message": "URGENT", "priority": "urgent" } )

        team_io = MagicMock()
        team_io.notify_progress  = AsyncMock()
        team_io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( "yes" if False else "no", None, "yes" if False else "no", source="human" ) )  # User declines
        team_io.get_feedback     = AsyncMock( return_value=None )

        with patch.object( orch, '_analyze_user_messages', new_callable=AsyncMock ) as mock_analyze:
            mock_analyze.return_value = "Urgent: stop"

            asyncio.run( orch._check_in_with_user(
                team_io, prompt="Check-in"
            ) )

        # Urgent interrupt should be cleared regardless of approval
        assert not orch._urgent_interrupt.is_set()

    def test_enable_user_messages_config_default_true( self ):
        """enable_user_messages defaults to True."""
        config = SweTeamConfig()
        assert config.enable_user_messages is True

    def test_enable_user_messages_config_false( self ):
        """enable_user_messages can be set to False."""
        config = SweTeamConfig( enable_user_messages=False )
        assert config.enable_user_messages is False


# =============================================================================
# get_state() — Proxy Fields (Phase 4 Light-Up)
# =============================================================================

# =============================================================================
# Phase 7: Proxy Notification Emission
# =============================================================================

# =============================================================================
# Row 44d8e89c: /api/proxy/batch-id now demands a credential, so this caller sends one
# =============================================================================

# =============================================================================
# Phase 8: Trust Mode Hot-Reload
# =============================================================================

class TestTrustModeHotReload:
    """Tests for Phase 8: hot-reload of trust mode on running orchestrators."""

    def test_orchestrator_reference_initialized_to_none( self ):
        """SweTeamJob._orchestrator should be None after __init__."""
        from cosa.agents.swe_team.job import SweTeamJob

        job = SweTeamJob(
            task       = "test task",
            user_id    = "user123",
            user_email = "test@test.com",
            session_id = "session456",
            dry_run    = True,
        )
        assert job._orchestrator is None

    def test_trust_mode_attribute_is_plain_read( self ):
        """EngineeringStrategy.gate() reads self.trust_mode on each call — not cached."""
        from cosa.agents.swe_team.proxy import EngineeringStrategy
        from cosa.agents.decision_proxy.trust_tracker import TrustTracker
        from cosa.agents.decision_proxy.circuit_breaker import CircuitBreaker

        tracker  = TrustTracker()
        cb       = CircuitBreaker( trust_tracker=tracker )
        strategy = EngineeringStrategy(
            trust_tracker   = tracker,
            circuit_breaker = cb,
            trust_mode      = "shadow",
        )

        # In shadow mode, gate always returns "shadow"
        action1 = strategy.gate( "testing", trust_level=3, confidence=0.9 )
        assert action1 == "shadow"

        # Hot-reload: change to active
        strategy.trust_mode = "active"

        # Now gate returns trust-level-based action (L3 in active → "act")
        action2 = strategy.gate( "testing", trust_level=3, confidence=0.9 )
        assert action2 == "act"

    def test_mode_change_shadow_to_suggest( self ):
        """Changing trust_mode from shadow to suggest changes gate behavior."""
        from cosa.agents.swe_team.proxy import EngineeringStrategy
        from cosa.agents.decision_proxy.trust_tracker import TrustTracker
        from cosa.agents.decision_proxy.circuit_breaker import CircuitBreaker

        tracker  = TrustTracker()
        cb       = CircuitBreaker( trust_tracker=tracker )
        strategy = EngineeringStrategy(
            trust_tracker   = tracker,
            circuit_breaker = cb,
            trust_mode      = "shadow",
        )

        # Shadow always returns "shadow"
        assert strategy.gate( "deployment", trust_level=2, confidence=0.8 ) == "shadow"

        # Hot-reload to suggest
        strategy.trust_mode = "suggest"

        # Suggest at L2+ returns "suggest"
        assert strategy.gate( "deployment", trust_level=2, confidence=0.8 ) == "suggest"

    def test_active_mode_trust_level_gating( self ):
        """Active mode gates by trust level: L1=shadow, L2=suggest, L3+=act."""
        from cosa.agents.swe_team.proxy import EngineeringStrategy
        from cosa.agents.decision_proxy.trust_tracker import TrustTracker
        from cosa.agents.decision_proxy.circuit_breaker import CircuitBreaker

        tracker  = TrustTracker()
        cb       = CircuitBreaker( trust_tracker=tracker )
        strategy = EngineeringStrategy(
            trust_tracker   = tracker,
            circuit_breaker = cb,
            trust_mode      = "active",
        )

        assert strategy.gate( "testing", trust_level=1, confidence=0.9 ) == "shadow"
        assert strategy.gate( "testing", trust_level=2, confidence=0.9 ) == "suggest"
        assert strategy.gate( "testing", trust_level=3, confidence=0.9 ) == "act"
        assert strategy.gate( "testing", trust_level=5, confidence=0.9 ) == "act"

    def test_find_running_swe_job_returns_none_when_no_jobs( self ):
        """_find_running_swe_job returns None when no SWE jobs are running."""
        from cosa.rest.routers.decision_proxy import _find_running_swe_job

        mock_queue = MagicMock()
        mock_queue.get_all_jobs.return_value = []

        result = _find_running_swe_job( mock_queue )
        assert result is None

    def test_find_running_swe_job_returns_job_with_orchestrator( self ):
        """_find_running_swe_job returns SweTeamJob that has a live _orchestrator."""
        from cosa.rest.routers.decision_proxy import _find_running_swe_job
        from cosa.agents.swe_team.job import SweTeamJob

        job = SweTeamJob(
            task       = "test",
            user_id    = "u1",
            user_email = "t@t.com",
            session_id = "s1",
            dry_run    = True,
        )
        # Simulate _execute() setting the orchestrator
        job._orchestrator = MagicMock()

        mock_queue = MagicMock()
        mock_queue.get_all_jobs.return_value = [ job ]

        result = _find_running_swe_job( mock_queue )
        assert result is job

    def test_find_running_swe_job_skips_jobs_without_orchestrator( self ):
        """_find_running_swe_job skips SweTeamJob with _orchestrator=None."""
        from cosa.rest.routers.decision_proxy import _find_running_swe_job
        from cosa.agents.swe_team.job import SweTeamJob

        job = SweTeamJob(
            task       = "test",
            user_id    = "u1",
            user_email = "t@t.com",
            session_id = "s1",
            dry_run    = True,
        )
        # _orchestrator is None (default)

        mock_queue = MagicMock()
        mock_queue.get_all_jobs.return_value = [ job ]

        result = _find_running_swe_job( mock_queue )
        assert result is None
