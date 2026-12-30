"""
Base class for long-running agentic jobs in CJ Flow (COSA Jobs Flow).

Provides shared behaviors across agentic processes that:
- Run asynchronously in the queue system
- Take minutes (not seconds) to complete
- Send progress notifications during execution
- Generate artifacts (reports, audio, etc.)
- Don't cache/snapshot (each run is unique)

This is a parallel hierarchy to AgentBase - agentic jobs have different
execution models (async, long-running) than simple agents (sync, fast).

Examples:
    - DeepResearchJob: Multi-minute web research with synthesis
    - PodcastGenerationJob: Audio generation from content (future)
"""

import asyncio
from abc import ABC, abstractmethod
import uuid
from datetime import datetime
from typing import Optional, Dict, Any

import cosa.utils.util as cu
from cosa.agents.chained_pipeline_state import skipped_topic_names
from cosa.agents.shared.stale_server import describe_failure
from cosa.rest.job_state import JobState


class JobDetached( Exception ):
    """Raised by do_all() when a re-attachable job stops following work that goes on."""


class AgenticJobBase( ABC ):
    """
    Abstract base class for Claude Code agentic background jobs.

    Implements the interface expected by RunningFifoQueue:
    - id_hash: Unique identifier
    - last_question_asked: Display string for UI
    - user_id: Owner of the job
    - session_id: WebSocket session for notifications
    - push_counter: Queue position tracking
    - do_all(): Execute job and return result

    Provides shared functionality:
    - Job ID generation with type prefix
    - Progress notification helpers
    - Execution timing
    - Error handling patterns

    Key Differences from AgentBase:
    - No LLM client factory or prompt template integration
    - No code execution or XML parsing
    - Async internal execution model
    - Always non-cacheable
    - Direct integration with existing CLI tools (e.g., Deep Research CLI)
    """

    # Job type identifier (override in subclasses)
    JOB_TYPE   = "agentic"
    JOB_PREFIX = "aj"

    def __init__(
        self,
        user_id: str,
        user_email: str,
        session_id: str,
        scheduled_at: str = None,
        monopolize: bool = False,
        spawned_by_id_hash: str = None,
        debug: bool = False,
        verbose: bool = False
    ) -> None:
        """
        Initialize a base agentic job.

        Requires:
            - user_id is a valid system ID (uid from auth)
            - user_email is a valid email address
            - session_id is a WebSocket session ID

        Ensures:
            - Job ID generated with type prefix
            - Execution state initialized to "pending"
            - All instance variables set for queue system compatibility

        Args:
            user_id: System ID of the job owner (uid)
            user_email: Email address of the user (for multi-tenancy)
            session_id: WebSocket session ID for notifications
            debug: Enable debug output
            verbose: Enable verbose output
        """
        self.user_id      = user_id
        self.user_email   = user_email
        self.session_id   = session_id
        self.debug        = debug
        self.verbose      = verbose

        # Queue system required attributes (compatible with SolutionSnapshot/AgentBase)
        self.id_hash      = self._generate_id()
        self.push_counter = 0
        self.run_date     = cu.get_current_datetime_iso()

        # Execution state tracking
        self.started_at   = None
        self.completed_at = None
        self.state        = JobState.PENDING
        self.error        = None
        self.is_cache_hit = False      # Agentic jobs are never cache hits

        # Whether the job may ask the user anything mid-run (Rick's ruling, row ae40d7a0).
        # True by default: a job Rick starts himself asks him. The factory sets it from the
        # submit's `interactive` argument, and a job a seat starts from an approved request
        # card arrives with it False, so it takes its defaults and asks nobody.
        self.interactive  = True

        # Cancellation support (thread-safe: boolean assignment is atomic under CPython GIL)
        self._cancel_requested = False
        self._orchestrator     = None  # Subclasses store their orchestrator here

        # A job in job_persistence.REATTACHABLE_JOB_TYPES only follows work outside this server.
        self._detach_requested = False  # Set by detach() when the server shuts down
        self.reattached        = False  # Set by the restore: an earlier server had this job running

        # Results (populated by subclasses after execution)
        self.result       = None
        self.artifacts    = {}  # e.g., {"report_path": "...", "audio_path": "..."}

        # Scheduling attributes (CJ Flow timed execution + monopolize)
        self.scheduled_at          = scheduled_at   # ISO datetime string or None (immediate)
        self.monopolize            = monopolize      # Exclusive execution flag

        # Runtime brake marker (QueueableJob protocol) — written by RunningFifoQueue, never here
        self.brake_terminal_claimed = False

        # Lineage (bug 3a14292b): id_hash of the monopolize job that SPAWNED this
        # job, or None. When set AND equal to the pool's active monopolizer, the
        # consumer's Gate B admits this child THROUGH the intake hold instead of
        # deferring it as a foreign writer — the sweep's own children are part of
        # its exclusive window, not contaminants. Set post-construction by the
        # child-spawn seam — agentic_job_factory, from /api/v2/submit's parent_id_hash.
        # (This used to name routers/swe_team.py, the last v1 door that stamped it; that
        # door is a tombstone now and the stamp moved into the factory.)
        self.spawned_by_id_hash    = spawned_by_id_hash

        # CJ Flow persistence fields — populated by agentic_job_factory.create_agentic_job()
        # so job_history persists routing_command and the exact args the job was submitted with.
        # BFE's resubmit path reads these to reconstruct the original job faithfully.
        self.routing_command : Optional[ str ]  = None
        self.original_args   : Optional[ dict ] = None

        # For compatibility with queue UI display
        self.answer_conversational = None

    def _generate_id( self ) -> str:
        """
        Generate unique job ID with type prefix.

        Returns:
            str: Job ID in format "{prefix}-{uuid8}" (e.g., "dr-a1b2c3d4")
        """
        return f"{self.JOB_PREFIX}-{uuid.uuid4().hex[ :8 ]}"

    @property
    def base_id( self ) -> str:
        """
        Base job ID without user-scope suffix.

        Scoped IDs have format "{base}::{user_id}" (from register_scoped_job).
        This property returns just the base portion for use in sender_id
        construction and other contexts that don't accept the :: separator.

        Ensures:
            - Returns portion before :: if scoped
            - Returns id_hash unchanged if not scoped

        Examples:
            "pg-a1b2c3d4::uuid"  → "pg-a1b2c3d4"
            "dr-a1b2c3d4"        → "dr-a1b2c3d4"
        """
        return self.id_hash.split( "::" )[ 0 ] if "::" in self.id_hash else self.id_hash

    @property
    @abstractmethod
    def last_question_asked( self ) -> str:
        """
        Display string for queue UI.

        Must be overridden by subclasses to provide human-readable
        description of the job for the queue visualization.

        Returns:
            str: Human-readable job description
        """
        pass

    # =========================================================================
    # Unified Interface Properties (for QueueableJob protocol compatibility)
    # =========================================================================

    @property
    def question( self ) -> str:
        """
        Raw question text (unified interface).

        For agentic jobs, this is the same as last_question_asked.
        Provides compatibility with SolutionSnapshot and AgentBase interfaces.

        Returns:
            str: The question/task description
        """
        return self.last_question_asked

    @property
    def answer( self ) -> str:
        """
        Raw answer text (unified interface).

        For agentic jobs, this returns the conversational answer or empty string.
        Provides compatibility with SolutionSnapshot interface.

        Returns:
            str: The answer/result text
        """
        return self.answer_conversational or ""

    @property
    def job_type( self ) -> str:
        """
        Unified job type identifier.

        Returns the JOB_TYPE class attribute for consistent type identification
        across all job types (AgentBase, SolutionSnapshot, AgenticJobBase).

        Returns:
            str: Job type identifier (e.g., "deep_research", "podcast")
        """
        return self.JOB_TYPE

    @property
    def created_date( self ) -> str:
        """
        Creation timestamp (unified interface).

        For agentic jobs, this is the same as run_date since jobs are
        created and queued simultaneously.

        Returns:
            str: ISO format timestamp of job creation
        """
        return self.run_date

    @abstractmethod
    def do_all( self ) -> str:
        """
        Execute the job and return the result; the main entry point called by RunningFifoQueue.

        Subclasses must override it. Async jobs should use asyncio.run() to bridge
        to the async _execute() method.

        Returns:
            str: Conversational answer for the queue system
        """
        pass

    def _run_execute( self, label: str, subject: str, failure_prefix: str ) -> str:
        """
        Run the async _execute() to completion, keeping the job state and timestamps current.

        The shared body of do_all for jobs whose work is one async _execute().

        Requires:
            - label is the job's name for debug lines, such as "SweTeamJob"
            - subject is the short text shown after "Starting do_all() for:"
            - failure_prefix starts the stored answer when the run fails
            - the subclass implements _execute() as a coroutine function

        Ensures:
            - state is the running state, with started_at set, while _execute() runs
            - on success: state is the completed state, completed_at set, result and
              answer_conversational hold the returned text, which is returned
            - on JobDetached: state stays the running state, and the exception is raised again
            - on any other failure: state is the failed state, completed_at set, error holds describe_failure( e ),
              answer_conversational is "<failure_prefix>: <error>", and the
              exception is raised again so the pool future sees it
            - with debug on, prints a start line, then the duration or the failure and its traceback

        Raises:
            - whatever _execute() raises
        """
        if self.debug:
            print( f"[{label}] Starting do_all() for: {subject}..." )

        self.state      = JobState.RUNNING
        self.started_at = cu.get_current_datetime_iso()

        try:
            result = asyncio.run( self._execute() )

            self.state        = JobState.COMPLETED
            self.completed_at = cu.get_current_datetime_iso()
            self.result       = result
            self.answer_conversational = result

            if self.debug:
                duration = self.get_execution_duration_seconds()
                print( f"[{label}] Completed in {duration:.1f}s" )

            return result

        except JobDetached:
            # Neither done nor failed: the state stays running and the next server follows the work again.
            raise

        except Exception as e:
            self.state        = JobState.FAILED
            self.completed_at = cu.get_current_datetime_iso()
            self.error        = describe_failure( e )
            self.answer_conversational = f"{failure_prefix}: {self.error}"

            if self.debug:
                print( f"[{label}] Failed: {e}" )
                import traceback
                traceback.print_exc()

            # Re-raise so the agentic-pool Future captures the exception.
            # Backlog item 5: canonical Future contract.
            raise

    # -------------------------------------------------------------------------
    # Chained Deep Research frame (podcast and presentation jobs)
    # -------------------------------------------------------------------------

    CHAIN_TITLE             = ""
    CHAIN_NOUN              = ""
    DRY_RUN_ICON            = ""
    DRY_RUN_SECOND_STAGE    = ()
    _DRY_RUN_RESEARCH_STEPS = (
        "[RESEARCH] skipping query clarification",
        "[RESEARCH] skipping research planning",
        "[RESEARCH] skipping subquery research (5 queries)",
        "[RESEARCH] skipping report synthesis",
        "[RESEARCH] skipping report write to disk",
    )

    def _set_chain_identity( self, cosa_interface ) -> None:
        """
        Point the notifications of this chained run at this job's sender and user.

        Requires:
            - cosa_interface is a COSA interface module with SENDER_ID, TARGET_USER and _get_sender_id
            - self.base_id and self.user_email are set

        Ensures:
            - the module globals name this job, for code that still reads them
            - the per-task dispatch context names this job, so concurrent jobs do not cross
        """
        from cosa.agents.utils.agent_notification_dispatcher import set_dispatch_context

        # base_id strips the ::user_id scope suffix
        cosa_interface.SENDER_ID   = cosa_interface._get_sender_id( suffix=self.base_id )
        cosa_interface.TARGET_USER = self.user_email
        # Per-task identity: the module globals above are shared by every concurrent job in the pool
        set_dispatch_context( sender_id=cosa_interface.SENDER_ID, target_user=self.user_email )

    def _io_view_link( self, path, label ):
        """
        Make a doc-viewer markdown link for a file under the project io/ directory.

        Requires:
            - path is a string or None
            - label is the link text

        Ensures:
            - a path under io/ comes back as "[label](/app/docs?path=<quoted rel>)"
            - any other path, empty or not, comes back unchanged

        Raises:
            - nothing
        """
        import urllib.parse
        io_base = cu.get_project_root() + "/io/"
        if path and path.startswith( io_base ):
            rel = path.replace( io_base, "" )
            return f"[{label}](/app/docs?path={urllib.parse.quote( rel )})"
        return path

    @staticmethod
    def _skipped_topic_names( result ) -> list:
        """
        List the topics the research stage skipped.

        Requires:
            - result is a ChainedResult whose dr_artifacts may hold "skipped_topics"

        Ensures:
            - returns the topic names, empty when none were skipped

        Raises:
            - nothing
        """
        return skipped_topic_names( result.dr_artifacts )

    @staticmethod
    def _skipped_topics_line( skipped_names ) -> str:
        """
        Build the "Skipped topics" line of a completion card.

        Requires:
            - skipped_names is a non-empty list of topic names

        Ensures:
            - returns one markdown line naming the count and every topic

        Raises:
            - nothing
        """
        return f"**Skipped topics ({len( skipped_names )})**: " + "; ".join( skipped_names )

    def _dry_run_io_path( self, folder, filename ) -> str:
        """
        Name a mock artifact of a dry run.

        Requires:
            - folder is an io/ subfolder name such as "podcasts"
            - self.user_email and self.id_hash are set

        Ensures:
            - returns "/io/<folder>/<email>/dry-run-<id>/<filename>"

        Raises:
            - nothing
        """
        return f"/io/{folder}/{self.user_email}/dry-run-{self.id_hash}/{filename}"

    def _store_dry_run_research( self ) -> None:
        """
        Store the mock research report of a chained dry run.

        Requires:
            - self.user_email and self.id_hash are set

        Ensures:
            - research_path is a job attribute and an artifacts entry
            - research_abstract is a mock text in artifacts

        Raises:
            - nothing
        """
        self.research_path = self._dry_run_io_path( "deep-research", "report.md" )
        self.artifacts[ "research_path" ]     = self.research_path
        self.artifacts[ "research_abstract" ] = "Mock abstract from dry-run mode."

    async def _run_chained_pipeline( self ) -> str:
        """
        Run a research-then-second-stage pipeline through the agent this job builds.

        The shared body of _execute for the chained Deep Research jobs.
        The subclass supplies CHAIN_TITLE, CHAIN_NOUN, _make_agent, _chain_pipeline_state,
        _chain_debug_lines, _store_chain_artifacts, _chain_completion and _chain_return_tail.

        Ensures:
            - dry_run routes to _run_chained_dry_run before any agent is built
            - a cancelled run returns the cancellation text; a failed run notifies urgently and raises
            - on success the artifacts, cost summary and abstract are stored and the completion notified
            - the job id is cleared from voice_io whatever happens

        Raises:
            - Exception carrying the pipeline's error when the run ended in the failed state
        """
        from cosa.agents.deep_research import voice_io, cosa_interface

        if self.dry_run:
            return await self._run_chained_dry_run( voice_io, cosa_interface )

        pipeline_state = self._chain_pipeline_state()
        name           = type( self ).__name__
        self._set_chain_identity( cosa_interface )

        # Set job_id for auto-injection into all downstream notify() calls
        voice_io.set_job_id( self.id_hash )

        if self.debug:
            print( f"[{name}] Query: {self.query[ :80 ]}..." )
            print( f"[{name}] Budget: ${self.budget}" if self.budget else f"[{name}] Budget: unlimited" )
            for line in self._chain_debug_lines(): print( f"[{name}] {line}" )

        try:
            await voice_io.notify(
                f"Starting {self.CHAIN_TITLE.lower()} pipeline: {self.query[ :60 ]}...",
                priority="medium", job_id=self.id_hash, queue_name="run"
            )

            result = await self._make_agent().run_async()

            if result.state == pipeline_state.CANCELLED:
                await voice_io.notify( "Pipeline was cancelled.", priority="medium", job_id=self.id_hash, queue_name="run" )
                return f"{self.CHAIN_TITLE} pipeline was cancelled by the user."

            if result.state == pipeline_state.FAILED:
                error_msg = result.error or "Unknown error"
                await voice_io.notify( f"Pipeline failed: {error_msg[ :80 ]}", priority="urgent", job_id=self.id_hash, queue_name="run" )
                raise Exception( error_msg )

            self._store_chain_artifacts( result )
            self.artifacts[ "research_path" ]     = result.research_path
            self.artifacts[ "research_abstract" ] = result.research_abstract
            self.cost_summary = {
                "dr_cost_usd"    : result.dr_cost,
                "pg_cost_usd"    : result.pg_cost,
                "total_cost_usd" : result.total_cost,
            }
            self.artifacts[ "cost_summary" ] = self.cost_summary

            # The abstract rides the running→done transition (running_fifo_queue._transition_to_done
            # reads artifacts["abstract"]); without it the done card renders blank (bug 2da4095a).
            completion_abstract, spoken_suffix = await self._chain_completion( result )
            self.artifacts[ "abstract" ] = completion_abstract

            try:
                await voice_io.notify(
                    f"Research to {self.CHAIN_NOUN} complete. Total cost ${result.total_cost:.4f}.{spoken_suffix}",
                    priority   = "medium",
                    abstract   = completion_abstract,
                    job_id     = self.id_hash,
                    queue_name = "run",
                )
            except Exception as notify_err:
                print( f"[{name}] completion notify failed: {notify_err}" )

            return f"Pipeline complete! Research report and {self.CHAIN_NOUN} generated. Total cost: ${result.total_cost:.4f}. {self._chain_return_tail()}"

        finally:
            voice_io.clear_job_id()

    async def _run_chained_dry_run( self, voice_io, cosa_interface ) -> str:
        """
        Simulate a chained pipeline with low-priority breadcrumb notifications and mock results.

        Requires:
            - voice_io and cosa_interface are the Deep Research modules
            - the subclass supplies DRY_RUN_ICON, DRY_RUN_SECOND_STAGE and _store_dry_run_results

        Ensures:
            - one breadcrumb per step, each followed by a one second pause
            - the mock artifacts, a zero cost summary and the completion abstract are stored
            - the completion is notified and the job id cleared
            - returns the dry-run summary text
        """
        import asyncio

        name = type( self ).__name__
        self._set_chain_identity( cosa_interface )

        # Set job_id for auto-injection into all downstream notify() calls
        voice_io.set_job_id( self.id_hash )

        if self.debug: print( f"[{name}] DRY RUN MODE for: {self.query[ :50 ]}..." )

        steps = (
            ( f"Starting {self.CHAIN_TITLE.lower()} simulation", ) + self._DRY_RUN_RESEARCH_STEPS + self.DRY_RUN_SECOND_STAGE
        )
        for step in steps:
            await voice_io.notify( f"{self.DRY_RUN_ICON}Dry run: {step}", priority="low", job_id=self.id_hash, queue_name="run" )
            await asyncio.sleep( 1.0 )

        completion_abstract = self._store_dry_run_results()
        self.cost_summary   = {
            "dr_cost_usd"    : 0.0,
            "pg_cost_usd"    : 0.0,
            "total_cost_usd" : 0.0,
        }
        self.artifacts[ "cost_summary" ] = self.cost_summary

        # Store the abstract in artifacts so it rides the running→done transition (bug 9b481811 sweep)
        self.artifacts[ "abstract" ] = completion_abstract

        await voice_io.notify(
            f"{self.DRY_RUN_ICON}Dry run complete! Pipeline simulation finished.",
            priority="medium", abstract=completion_abstract, job_id=self.id_hash, queue_name="run"
        )

        voice_io.clear_job_id()
        return f"Dry run complete. Research and {self.CHAIN_NOUN} simulation finished."

    @abstractmethod
    async def _execute( self ) -> str:
        """
        Internal async execution logic.

        Override in subclasses to implement the actual job workflow.
        This method runs within asyncio.run() called from do_all().

        Returns:
            str: Result of the job execution
        """
        pass

    @property
    def is_cacheable( self ) -> bool:
        """
        Whether this job type should be cached; agentic jobs never are.

        Research depends on current web content, podcast content may be updated,
        and results are time-sensitive.

        Returns:
            bool: Always False for agentic jobs
        """
        return False

    def request_cancel( self ) -> None:
        """
        Request graceful cancellation. Thread-safe (boolean assignment under GIL).

        Sets the cancel flag and signals a stored orchestrator to stop at its next
        checkpoint. Subclasses may override to add more cancellation logic.

        Ensures:
            - self._cancel_requested is set to True
            - Orchestrator's _stop_requested is set to True if available
        """
        self._cancel_requested = True
        if self._orchestrator and hasattr( self._orchestrator, '_stop_requested' ):
            self._orchestrator._stop_requested = True

    def detach( self ) -> None:
        """
        Ask a re-attachable job to stop following its work and leave that work running.

        Called at server shutdown, only for the types in job_persistence.REATTACHABLE_JOB_TYPES.
        Such a job must look at the flag often, and raise JobDetached soon after it is set.

        Ensures:
            - self._detach_requested is True
        """
        self._detach_requested = True

    def code_ran_to_completion( self ) -> bool:
        """
        Check if job execution completed successfully.

        Used by RunningFifoQueue._handle_base_agent() for compatibility.
        For agentic jobs, this checks the status field.

        Returns:
            bool: True if status is "completed"
        """
        return self.state == JobState.COMPLETED

    def formatter_ran_to_completion( self ) -> bool:
        """
        Check if output formatting completed.

        For agentic jobs, formatting is done within _execute(),
        so this returns True if the job completed successfully.

        Returns:
            bool: True if answer_conversational is set
        """
        return self.answer_conversational is not None

    def create_progress_group( self ) -> str:
        """
        Generate unique progress group ID for in-place DOM updates.

        Returns:
            str: Progress group ID in format "pg-{8_hex_chars}" (e.g., "pg-a1b2c3d4")
        """
        return f"pg-{uuid.uuid4().hex[ :8 ]}"

    def notify_progress( self, message: str, priority: str = "low", job_id: str = None, progress_group_id: str = None ) -> None:
        """
        Send progress notification via cosa-voice.

        Args:
            message: Progress message to send
            priority: Notification priority (low, medium, high, urgent)
            job_id: Job ID for routing to job card (defaults to self.id_hash)
            progress_group_id: Optional progress group ID for in-place DOM updates
        """
        if job_id is None:
            job_id = self.id_hash

        # Import core voice_io to avoid coupling to any specific agent's identity
        try:
            import asyncio
            from cosa.agents.utils import voice_io

            # Use asyncio.run() if not in async context, otherwise schedule
            try:
                loop = asyncio.get_running_loop()
                # Already in async context - create task
                asyncio.create_task( voice_io.notify( message, priority=priority, job_id=job_id, progress_group_id=progress_group_id ) )
            except RuntimeError:
                # No running loop - use asyncio.run()
                asyncio.run( voice_io.notify( message, priority=priority, job_id=job_id, progress_group_id=progress_group_id ) )

        except ImportError as e:
            if self.debug:
                print( f"[AgenticJobBase] Could not import voice_io: {e}" )
        except Exception as e:
            if self.debug:
                print( f"[AgenticJobBase] Notification error: {e}" )

    def notify_completion( self, message: str, abstract: str = None, job_id: str = None ) -> None:
        """
        Send completion notification with optional abstract.

        Args:
            message: Completion message to send
            abstract: Optional detailed information (markdown)
            job_id: Job ID for routing to job card (defaults to self.id_hash)
        """
        if job_id is None:
            job_id = self.id_hash

        # Import core voice_io to avoid coupling to any specific agent's identity
        try:
            import asyncio
            from cosa.agents.utils import voice_io

            try:
                loop = asyncio.get_running_loop()
                asyncio.create_task( voice_io.notify( message, priority="medium", abstract=abstract, job_id=job_id ) )
            except RuntimeError:
                asyncio.run( voice_io.notify( message, priority="medium", abstract=abstract, job_id=job_id ) )

        except ImportError as e:
            if self.debug:
                print( f"[AgenticJobBase] Could not import voice_io: {e}" )
        except Exception as e:
            if self.debug:
                print( f"[AgenticJobBase] Notification error: {e}" )

    def get_execution_duration_seconds( self ) -> float:
        """
        Get job execution duration in seconds.

        Returns:
            float: Duration in seconds, or 0 if not started/completed
        """
        if not self.started_at or not self.completed_at:
            return 0.0

        from datetime import datetime
        start = datetime.fromisoformat( self.started_at )
        end   = datetime.fromisoformat( self.completed_at )
        return ( end - start ).total_seconds()

    async def _raise_forced_failure( self, voice_io ) -> None:
        """
        Dry-run repair-loop hook that fails the job with the error `force_failure_mode` names.

        Subclasses that support the dry-run repair loop accept a `force_failure_mode` constructor parameter. Their `_execute_dry_run()` calls this after the simulated breadcrumbs, so the job lands
        in the dead queue with a realistic error. The watchdog then classifies it and
        starts the Bug Fix Expediter pipeline. It never runs during live execution.

        Requires:
            - self.force_failure_mode in { "code_bug", "infra_timeout", "rate_limit" }

        Raises:
            - KeyError for "code_bug"
            - asyncio.TimeoutError for "infra_timeout"
            - Exception (with "RateLimitError: 429" prefix) for "rate_limit"
            - ValueError for any other value
        """
        import asyncio
        mode = getattr( self, "force_failure_mode", None )
        await voice_io.notify(
            f"🧪 Dry run: simulating {mode} failure for Phase 6 loop test",
            priority="low", job_id=self.id_hash, queue_name="run"
        )
        if mode == "code_bug":
            raise KeyError( "'source_path' — simulated mock failure for Phase 6 dry-run loop" )
        if mode == "infra_timeout":
            raise asyncio.TimeoutError( "simulated mock timeout for Phase 6 dry-run loop" )
        if mode == "rate_limit":
            raise Exception( "RateLimitError: 429 Too Many Requests — simulated for Phase 6 dry-run loop" )
        raise ValueError( f"Unknown force_failure_mode: {mode}" )

    def __repr__( self ) -> str:
        """String representation for debugging."""
        return f"<{self.__class__.__name__} id={self.id_hash} state={self.state.value}>"


def quick_smoke_test():
    """
    Quick smoke test for AgenticJobBase.
    """
    import cosa.utils.util as cu

    cu.print_banner( "AgenticJobBase Smoke Test", prepend_nl=True )

    try:
        # Test 1: Import
        print( "Testing module import..." )
        from cosa.agents.agentic_job_base import AgenticJobBase
        print( "✓ Module imported successfully" )

        # Test 2: Can't instantiate abstract class
        print( "Testing abstract class protection..." )
        try:
            AgenticJobBase( "user1", "test@test.com", "session1" )
            print( "✗ Should not instantiate abstract class!" )
        except TypeError:
            print( "✓ Abstract class correctly prevents instantiation" )

        # Test 3: Create minimal concrete subclass
        print( "Testing concrete subclass..." )

        class TestJob( AgenticJobBase ):
            JOB_TYPE   = "test"
            JOB_PREFIX = "tj"

            def __init__( self, query, *args, **kwargs ):
                super().__init__( *args, **kwargs )
                self.query = query

            @property
            def last_question_asked( self ):
                return f"[Test] {self.query}"

            def do_all( self ):
                self.state = JobState.COMPLETED
                self.answer_conversational = "Test complete"
                return self.answer_conversational

            async def _execute( self ):
                return "executed"

        job = TestJob(
            query      = "test query",
            user_id    = "user123",
            user_email = "test@example.com",
            session_id = "session456",
            debug      = True
        )

        # Test 4: Check ID format
        print( f"Testing ID format: {job.id_hash}" )
        assert job.id_hash.startswith( "tj-" ), "ID should start with tj-"
        assert len( job.id_hash ) == 11, "ID should be 11 chars (prefix + 8)"
        print( f"✓ ID format correct: {job.id_hash}" )

        # Test 5: Check last_question_asked
        print( f"Testing last_question_asked..." )
        lqa = job.last_question_asked
        assert "[Test]" in lqa
        assert "test query" in lqa
        print( f"✓ last_question_asked: {lqa}" )

        # Test 6: Check is_cacheable
        print( "Testing is_cacheable property..." )
        assert job.is_cacheable == False
        print( "✓ is_cacheable correctly returns False" )

        # Test 7: Test do_all()
        print( "Testing do_all() execution..." )
        result = job.do_all()
        assert result == "Test complete"
        assert job.state == JobState.COMPLETED
        assert job.code_ran_to_completion() == True
        assert job.formatter_ran_to_completion() == True
        print( "✓ do_all() executed successfully" )

        # Test 8: Test unified interface properties
        print( "Testing unified interface properties..." )
        assert job.question == job.last_question_asked, "question should equal last_question_asked"
        assert job.answer == "Test complete", "answer should equal answer_conversational"
        assert job.job_type == "test", "job_type should equal JOB_TYPE"
        assert job.created_date == job.run_date, "created_date should equal run_date"
        print( "✓ Unified interface properties work correctly" )

        # Test 9: Test base_id property (unscoped)
        print( "Testing base_id property (unscoped)..." )
        assert job.base_id == job.id_hash, "base_id should equal id_hash when unscoped"
        print( f"✓ base_id (unscoped): {job.base_id}" )

        # Test 10: Test base_id property (scoped)
        print( "Testing base_id property (scoped)..." )
        original_id = job.id_hash
        job.id_hash = f"{original_id}::0cf47e2d-d5a1-4cd4-addf-79810fd32b15"
        assert job.base_id == original_id, "base_id should strip ::user_id suffix"
        print( f"✓ base_id (scoped): {job.base_id} from {job.id_hash}" )
        job.id_hash = original_id  # Restore

        print( "\n✓ Smoke test completed successfully" )

    except Exception as e:
        print( f"\n✗ Smoke test failed: {e}" )
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    quick_smoke_test()
