#!/usr/bin/env python3
"""
Unit tests for Presentation Generator Agent — Phases 1-2.

Tests cover:
    - PresentationGeneratorJob construction, class constants, properties
    - PresentationConfig defaults and from_config() loading
    - State models: OrchestratorState, ArcPosition, NarrativeSection,
      PresenterNotes, SlideModel, PresentationModel
    - create_initial_state factory function
    - PresentationOrchestratorAgent construction, state machine, cancellation
"""

import os
import pytest

import cosa.utils.util as cu
from cosa.utils.model_spec import tier_model_id

from cosa.rest.job_state import JobState
from cosa.agents.presentation_generator.job import PresentationGeneratorJob
from cosa.agents.presentation_generator.job import source_path_is_inside_the_project
from cosa.agents.presentation_generator.job import resolve_source_path
from cosa.agents.presentation_generator.config import PresentationConfig
from cosa.agents.presentation_generator.orchestrator import PresentationOrchestratorAgent
from cosa.agents.presentation_generator.state import (
    OrchestratorState,
    ArcPosition,
    NarrativeSection,
    SlideOutline,
    PresenterNotes,
    SlideModel,
    PresentationModel,
    create_initial_state,
)


# =============================================================================
# Fixtures
# =============================================================================

@pytest.fixture
def sample_job():
    """Create a sample PresentationGeneratorJob for testing."""
    return PresentationGeneratorJob(
        source_path             = "/io/deep-research/test@test.com/test-article.md",
        user_id                 = "user123",
        user_email              = "test@test.com",
        session_id              = "wise-penguin",
        target_duration_minutes = 15,
        audience                = "general",
        theme                   = "default",
        dry_run                 = True,
        debug                   = False,
        verbose                 = False
    )


@pytest.fixture
def default_config():
    """Create a default PresentationConfig."""
    return PresentationConfig()


@pytest.fixture
def sample_slide():
    """Create a sample SlideModel."""
    return SlideModel(
        number             = 5,
        arc_position       = "body",
        type               = "key_point",
        title              = "Three-Layer Cache Eliminates Cold Starts",
        visual_type        = "diagram",
        visual_description = "Flowchart: L1->L2->L3",
        content_bullets    = [ "L1: 80% hit rate", "L2: Redis", "L3: S3" ],
        presenter_notes    = PresenterNotes(
            transition     = "So we've seen the problem...",
            talking_points = [ "Explain the three cache layers", "Emphasize L1 hit rate" ],
            timing_seconds = 75,
            emphasis       = "Pause on the 80% L1 hit rate"
        )
    )


# =============================================================================
# Job Tests
# =============================================================================

class TestTheSourcePathGuardSurvivesTheDoor:
    """
    THE REGRESSION THIS PREVENTS. `/api/presentation-generator/submit` refused a source
    path that escaped the project root with a 403, and nothing downstream re-checked —
    the job simply opened whatever path it was handed. As that door retires into
    `/api/v2/submit`, which takes a command and an args dict and knows nothing about
    which of an agent's arguments happen to be file paths, the guard would have gone with
    the handler and the retirement would have quietly become a path-traversal hole.

    So the guard moved to where the file is actually opened. A guard on ONE entry point
    protects that entry point; a guard on the job protects every caller — the voice path,
    the v2 door, and whatever door is added next.
    """

    def _job( self, source_path ):
        return PresentationGeneratorJob(
            source_path = source_path,
            user_id     = "user123",
            user_email  = "test@test.com",
            session_id  = "wise-penguin",
            dry_run     = True,
        )

    def test_a_path_that_escapes_the_project_root_refuses_to_build( self ):
        """
        RED ON REVERT: drop the check from __init__ and the job builds happily around a
        path pointing outside the project.
        """
        with pytest.raises( ValueError, match="escapes the project root" ):
            self._job( "../../etc/passwd" )

    def test_a_dotdot_path_wearing_a_leading_slash_is_refused_too( self ):
        """`realpath` collapses the `..` segments before the comparison, so dressing the
        escape up as an absolute path does not get past it."""
        with pytest.raises( ValueError, match="escapes the project root" ):
            self._job( "/../../etc/passwd" )

    def test_an_ordinary_project_path_still_builds( self ):
        """The negative control. Without it, a guard that refused EVERYTHING would pass
        both tests above while breaking every real submission."""
        job = self._job( "/io/deep-research/test@test.com/test-article.md" )
        assert job.source_path == "/io/deep-research/test@test.com/test-article.md"

    def test_a_relative_project_path_still_builds( self ):
        job = self._job( "io/deep-research/test@test.com/test-article.md" )
        assert job.source_path == "io/deep-research/test@test.com/test-article.md"

    def test_a_leading_slash_means_project_relative_not_filesystem_absolute( self ):
        """
        This convention is the retiring door's, kept verbatim, and it is stated as a test
        because the alternative reading is alarming: `/etc/passwd` is accepted HERE. It
        resolves to `<project>/etc/passwd`, which does not exist, and the job's own
        existence check refuses it a moment later. Changing the convention would silently
        break every caller that writes `/io/deck.md` while looking like a hardening.
        """
        assert source_path_is_inside_the_project( "/etc/passwd" ) is True
        assert source_path_is_inside_the_project( "/io/deck.md" ) is True
        assert source_path_is_inside_the_project( "../outside.md" ) is False


class TestOneResolutionRuleForTheSourcePath:
    """
    THE DEFECT THIS CLOSES, found while retiring the door rather than by reading it.
    Two places resolved a source path by two DIFFERENT rules: the guard treated a leading
    slash as PROJECT-relative, and the job's own existence check treated the same leading
    slash as FILESYSTEM-absolute. Nothing noticed, because the retiring door always handed
    the job an already-absolute path — the job's rule never ran on a project-relative one.

    The browser cannot know the project root, so it sends `/io/deck.md`. Retire the door
    without settling this and the Re-render button starts reporting "Source document not
    found" for a file that is sitting right there. One rule now, read by both.
    """

    def test_a_project_relative_path_with_a_leading_slash_resolves_under_the_root( self ):
        """RED ON REVERT: put back `full_path = self.source_path` for a leading slash and
        `/io/deck.md` resolves to the filesystem root instead of the project."""
        root = cu.get_project_root()
        assert resolve_source_path( "/io/deck.md" ) == root + "/io/deck.md"

    def test_a_bare_relative_path_resolves_under_the_root_too( self ):
        root = cu.get_project_root()
        assert resolve_source_path( "io/deck.md" ) == root + "/io/deck.md"

    def test_a_path_already_under_the_root_is_left_alone( self ):
        """The negative control, and the one the naive rule got wrong: prepending the root
        to a path that already carries it double-roots into a misleading not-found. The
        retiring door refused this spelling with a 400 for exactly that reason; there is
        nothing left to refuse."""
        root = cu.get_project_root()
        assert resolve_source_path( root + "/io/deck.md" ) == root + "/io/deck.md"

    def test_the_root_itself_is_left_alone( self ):
        root = cu.get_project_root()
        assert resolve_source_path( root ) == root

    def test_resolving_twice_changes_nothing( self ):
        """Idempotence is the property that lets a caller resolve early without fear —
        without it, every layer that helpfully normalises would push the path deeper."""
        once = resolve_source_path( "/io/deck.md" )
        assert resolve_source_path( once ) == once

    def test_the_guard_reads_the_same_rule( self ):
        """The two must not drift apart again: whatever the resolver returns is what the
        guard judges."""
        assert source_path_is_inside_the_project( resolve_source_path( "/io/deck.md" ) ) is True
        assert source_path_is_inside_the_project( "../../etc/passwd" ) is False


class TestPresentationGeneratorJob:
    """Tests for PresentationGeneratorJob class."""

    def test_class_constants( self ):
        """JOB_TYPE and JOB_PREFIX are correct."""
        assert PresentationGeneratorJob.JOB_TYPE == "presentation"
        assert PresentationGeneratorJob.JOB_PREFIX == "pr"

    def test_job_construction( self, sample_job ):
        """Job instantiation sets all attributes correctly."""
        assert sample_job.source_path == "/io/deep-research/test@test.com/test-article.md"
        assert sample_job.user_id == "user123"
        assert sample_job.user_email == "test@test.com"
        assert sample_job.session_id == "wise-penguin"
        assert sample_job.target_duration_minutes == 15
        assert sample_job.audience == "general"
        assert sample_job.theme == "default"
        assert sample_job.dry_run is True

    def test_id_hash_prefix( self, sample_job ):
        """Job id_hash starts with 'pr-'."""
        assert sample_job.id_hash.startswith( "pr-" )

    def test_status_initial( self, sample_job ):
        """Job starts in PENDING state."""
        assert sample_job.state == JobState.PENDING

    def test_last_question_asked( self, sample_job ):
        """last_question_asked returns [Presentation] + filename."""
        lqa = sample_job.last_question_asked
        assert "[Presentation]" in lqa
        assert "test-article.md" in lqa

    def test_is_cacheable( self, sample_job ):
        """Presentations are never cacheable."""
        assert sample_job.is_cacheable is False

    def test_results_initially_none( self, sample_job ):
        """Result attributes are None before execution."""
        assert sample_job.yaml_path is None
        assert sample_job.marp_path is None
        assert sample_job.cost_summary is None

    def test_optional_params_default_none( self ):
        """Optional params default to None when not provided."""
        job = PresentationGeneratorJob(
            source_path = "/test.md",
            user_id     = "u1",
            user_email  = "u@t.com",
            session_id  = "s1"
        )
        assert job.target_duration_minutes is None
        assert job.target_slide_count is None
        assert job.audience is None
        assert job.theme is None
        assert job.dry_run is False


# =============================================================================
# Config Tests
# =============================================================================

class TestPresentationConfig:
    """Tests for PresentationConfig dataclass."""

    def test_defaults( self, default_config ):
        """Default config values are correct."""
        assert default_config.content_model == tier_model_id( "opus" )   # the INI key names the opus tier
        assert default_config.target_duration_minutes == 15
        assert default_config.slides_per_minute == 1.0
        assert default_config.title_style == "assertion"
        assert default_config.max_revisions == 3
        assert default_config.default_theme == "default"
        assert default_config.audience == "general"
        assert default_config.audience_context is None       # new field, no INI default
        assert default_config.target_slide_count is None     # unset -> derive from duration
        assert default_config.max_source_chars == 200000     # shared source ceiling default

    def test_get_output_path_yaml( self, default_config ):
        """get_output_path generates correct YAML path."""
        path = default_config.get_output_path( "test-user", "Three Layer Caching" )
        assert "presentations/test-user" in path
        assert "three-layer-caching" in path
        assert path.endswith( ".yaml" )

    def test_get_output_path_md( self, default_config ):
        """get_output_path generates correct Marp markdown path."""
        path = default_config.get_output_path( "test-user", "My Topic", file_type="md" )
        assert path.endswith( ".md" )

    def test_get_output_path_sanitizes_topic( self, default_config ):
        """get_output_path sanitizes special characters from topic."""
        path = default_config.get_output_path( "user", "Hello World! @#$%^&*()" )
        basename = os.path.basename( path )
        assert "@" not in basename
        assert "#" not in basename
        assert "!" not in basename

    def test_from_config( self ):
        """from_config loads from ConfigurationManager."""
        from cosa.config.configuration_manager import ConfigurationManager
        config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        config = PresentationConfig.from_config( config_mgr )
        # `presentation generator content model` names the opus tier (6 Dec 2026);
        # `model tier opus` holds the id it resolves to.
        assert config.content_model == tier_model_id( "opus" )
        assert config.target_duration_minutes == 15
        assert config.slides_per_minute == 1.0
        assert config.title_style == "assertion"
        assert config.max_revisions == 3
        assert config.audience == "general"
        # Shared `agent source content max chars` base key (also read by podcast).
        assert config.max_source_chars == 200000
        # Empty INI key `presentation generator target slide count` -> None (a None
        # default with return_type="int" would crash on int(None); the raw read + coerce
        # in from_config guards that). Unset -> the duration formula still governs.
        assert config.target_slide_count is None

    def test_from_config_coerces_explicit_slide_count( self ):
        """A non-empty INI slide-count value is coerced to int (the override path)."""
        class _FakeMgr:
            """Returns '40' for the slide-count key, the passed default for all else."""
            def get( self, key, default=None, return_type="string" ):
                if key == "presentation generator target slide count":
                    return "40"
                return default
            def get_required( self, key, return_type="string", **kwargs ):
                return f"model-for[{key}]"
        config = PresentationConfig.from_config( _FakeMgr() )
        assert config.target_slide_count == 40


class TestApplyJobOverrides:
    """_apply_job_overrides overlays per-job args onto config; audience_context sentinel-guarded."""

    def _job( self, **overrides ):
        base = dict(
            source_path = "/io/x.md", user_id = "u", user_email = "e@e.com",
            session_id  = "s", dry_run = True,
        )
        base.update( overrides )
        return PresentationGeneratorJob( **base )

    def test_all_none_leaves_config_untouched( self ):
        cfg    = PresentationConfig()
        before = ( cfg.target_duration_minutes, cfg.audience, cfg.default_theme,
                   cfg.content_model, cfg.audience_context )
        self._job()._apply_job_overrides( cfg )
        after  = ( cfg.target_duration_minutes, cfg.audience, cfg.default_theme,
                   cfg.content_model, cfg.audience_context )
        assert after == before

    def test_all_set_overrides_config( self ):
        cfg = PresentationConfig()
        self._job(
            target_duration_minutes = 60, audience = "expert", theme = "dark",
            content_model = "claude-opus-5", audience_context = "PhD physicists",
        )._apply_job_overrides( cfg )
        assert cfg.target_duration_minutes == 60
        assert cfg.audience              == "expert"
        assert cfg.default_theme         == "dark"
        assert cfg.content_model         == "claude-opus-5"
        assert cfg.audience_context      == "PhD physicists"

    @pytest.mark.parametrize( "sentinel", [ "none", "None", "  NONE  ", "", "   " ] )
    def test_audience_context_sentinel_not_copied( self, sentinel ):
        cfg = PresentationConfig()
        self._job( audience_context = sentinel )._apply_job_overrides( cfg )
        assert cfg.audience_context is None   # sentinel/empty treated as "not provided"

    def test_audience_context_real_value_copied( self ):
        cfg = PresentationConfig()
        self._job( audience_context = "startup founders" )._apply_job_overrides( cfg )
        assert cfg.audience_context == "startup founders"

    def test_target_slide_count_copied_when_set( self ):
        """An explicit per-job slide count overlays onto config (T1)."""
        cfg = PresentationConfig()
        self._job( target_slide_count = 40 )._apply_job_overrides( cfg )
        assert cfg.target_slide_count == 40

    def test_target_slide_count_none_leaves_config_default( self ):
        """No per-job slide count -> config keeps its INI/default value (None)."""
        cfg = PresentationConfig()
        assert cfg.target_slide_count is None
        self._job()._apply_job_overrides( cfg )
        assert cfg.target_slide_count is None


# =============================================================================
# OrchestratorState Tests
# =============================================================================

class TestOrchestratorState:
    """Tests for OrchestratorState enum."""

    def test_all_states_exist( self ):
        """All 12 expected states exist."""
        expected = [
            "initialized", "ingesting", "analyzing", "outlining",
            "elaborating", "serializing", "rendering_text",
            "rendering_visuals", "delivering", "completed", "failed", "cancelled"
        ]
        actual = [ s.value for s in OrchestratorState ]
        assert sorted( actual ) == sorted( expected )

    def test_state_count( self ):
        """Exactly 12 states defined."""
        assert len( OrchestratorState ) == 12

    def test_string_comparison( self ):
        """States compare correctly as strings."""
        assert OrchestratorState.INITIALIZED == "initialized"
        assert OrchestratorState.COMPLETED == "completed"


# =============================================================================
# ArcPosition Tests
# =============================================================================

class TestArcPosition:
    """Tests for ArcPosition enum."""

    def test_all_positions_exist( self ):
        """All 6 arc positions exist."""
        expected = [ "setup", "argument", "evidence", "transition", "conclusion", "cta" ]
        actual = [ p.value for p in ArcPosition ]
        assert sorted( actual ) == sorted( expected )

    def test_position_count( self ):
        """Exactly 6 arc positions defined."""
        assert len( ArcPosition ) == 6


# =============================================================================
# NarrativeSection Tests
# =============================================================================

class TestNarrativeSection:
    """Tests for NarrativeSection Pydantic model."""

    def test_construction( self ):
        """NarrativeSection constructs with all fields."""
        section = NarrativeSection(
            heading      = "Background",
            content      = "Current tools miss 40% of edge cases.",
            arc_position = ArcPosition.SETUP,
            proposed_slides = 2
        )
        assert section.heading == "Background"
        assert section.content == "Current tools miss 40% of edge cases."
        assert section.arc_position == ArcPosition.SETUP
        assert section.proposed_slides == 2

    def test_default_proposed_slides( self ):
        """proposed_slides defaults to 1."""
        section = NarrativeSection(
            heading      = "Test",
            content      = "Content",
            arc_position = ArcPosition.ARGUMENT
        )
        assert section.proposed_slides == 1


# =============================================================================
# PresenterNotes Tests
# =============================================================================

class TestPresenterNotes:
    """Tests for PresenterNotes Pydantic model."""

    def test_defaults( self ):
        """Default PresenterNotes has sensible defaults."""
        notes = PresenterNotes()
        assert notes.transition is None
        assert notes.talking_points == []
        assert notes.timing_seconds == 60
        assert notes.emphasis is None

    def test_full_construction( self ):
        """PresenterNotes constructs with all fields."""
        notes = PresenterNotes(
            transition     = "Moving on...",
            talking_points = [ "Point 1", "Point 2", "Point 3" ],
            timing_seconds = 90,
            emphasis       = "Key takeaway"
        )
        assert notes.transition == "Moving on..."
        assert len( notes.talking_points ) == 3
        assert notes.timing_seconds == 90
        assert notes.emphasis == "Key takeaway"


# =============================================================================
# SlideModel Tests
# =============================================================================

class TestSlideModel:
    """Tests for SlideModel Pydantic model."""

    def test_full_construction( self, sample_slide ):
        """SlideModel constructs with all fields."""
        assert sample_slide.number == 5
        assert sample_slide.arc_position == "body"
        assert sample_slide.type == "key_point"
        assert sample_slide.title == "Three-Layer Cache Eliminates Cold Starts"
        assert sample_slide.visual_type == "diagram"
        assert len( sample_slide.content_bullets ) == 3
        assert sample_slide.presenter_notes.timing_seconds == 75

    def test_minimal_construction( self ):
        """SlideModel constructs with minimum required fields."""
        slide = SlideModel(
            number       = 1,
            arc_position = "opening",
            type         = "title",
            title        = "My Talk"
        )
        assert slide.visual_type == "text_only"
        assert slide.visual_description is None
        assert slide.content_bullets == []
        assert slide.presenter_notes.timing_seconds == 60

    def test_subtitle_optional( self ):
        """subtitle defaults to None."""
        slide = SlideModel( number=1, arc_position="opening", type="title", title="Test" )
        assert slide.subtitle is None


# =============================================================================
# PresentationModel Tests
# =============================================================================

class TestPresentationModel:
    """Tests for PresentationModel Pydantic model."""

    def test_construction_with_slides( self, sample_slide ):
        """PresentationModel constructs with a list of slides."""
        pres = PresentationModel(
            title            = "Test Presentation",
            duration_minutes = 15,
            total_slides     = 1,
            slides           = [ sample_slide ]
        )
        assert pres.title == "Test Presentation"
        assert pres.duration_minutes == 15
        assert len( pres.slides ) == 1
        assert pres.slides[ 0 ].title == "Three-Layer Cache Eliminates Cold Starts"

    def test_defaults( self ):
        """PresentationModel has sensible defaults."""
        pres = PresentationModel( title="Minimal" )
        assert pres.speaker == ""
        assert pres.date == ""
        assert pres.duration_minutes == 15
        assert pres.total_slides == 0
        assert pres.slides == []
        assert pres.theme == "default"
        assert pres.theme_overrides == {}

    def test_theme_overrides( self ):
        """PresentationModel accepts theme_overrides dict."""
        pres = PresentationModel(
            title           = "Branded",
            theme           = "deepily-brand",
            theme_overrides = { "colors": { "primary": "#FF0000" } }
        )
        assert pres.theme == "deepily-brand"
        assert pres.theme_overrides[ "colors" ][ "primary" ] == "#FF0000"


# =============================================================================
# create_initial_state Tests
# =============================================================================

class TestCreateInitialState:
    """Tests for create_initial_state factory function."""

    def test_initial_state( self ):
        """create_initial_state returns correct initial dict."""
        state = create_initial_state( "/path/to/doc.md", "user123" )
        assert state[ "source_path" ] == "/path/to/doc.md"
        assert state[ "user_id" ] == "user123"
        assert state[ "revision_count" ] == 0
        assert state[ "source_content" ] is None
        assert state[ "narrative_sections" ] is None
        assert state[ "slide_outline" ] is None
        assert state[ "elaborated_slides" ] is None
        assert state[ "presentation_model" ] is None
        assert state[ "yaml_path" ] is None
        assert state[ "marp_path" ] is None
        assert state[ "human_feedback" ] is None

    def test_all_keys_present( self ):
        """create_initial_state includes all expected keys."""
        state = create_initial_state( "/test", "u" )
        expected_keys = {
            "source_path", "source_content", "source_format", "raw_sections",
            "word_count", "narrative_sections",
            "slide_outline", "elaborated_slides", "presentation_model",
            "yaml_path", "marp_path", "revision_count",
            "outline_revision_count", "elaborate_revision_count",
            "human_feedback", "user_id",
            "visuals_rendered", "delivery_summary"
        }
        assert set( state.keys() ) == expected_keys


# =============================================================================
# PresentationOrchestratorAgent Tests
# =============================================================================

class TestPresentationOrchestratorAgent:
    """Tests for PresentationOrchestratorAgent class."""

    @pytest.fixture
    def agent( self ):
        """Create a sample orchestrator for testing."""
        return PresentationOrchestratorAgent(
            source_path = "/test/doc.md",
            user_id     = "test-user",
            debug       = False
        )

    def test_construction( self, agent ):
        """Orchestrator initializes with correct attributes."""
        assert agent.source_path == "/test/doc.md"
        assert agent.user_id == "test-user"
        assert agent.state == OrchestratorState.INITIALIZED
        assert agent.presentation_id.startswith( "pres-" )

    def test_initial_state( self, agent ):
        """Orchestrator starts in INITIALIZED state."""
        assert agent.state == OrchestratorState.INITIALIZED

    def test_default_config( self, agent ):
        """Orchestrator uses default PresentationConfig when none provided."""
        assert agent.config.target_duration_minutes == 15
        assert agent.config.slides_per_minute == 1.0
        assert agent.config.title_style == "assertion"

    def test_custom_config( self ):
        """Orchestrator accepts custom config."""
        config = PresentationConfig( target_duration_minutes=20, audience="expert" )
        agent = PresentationOrchestratorAgent(
            source_path = "/test.md",
            user_id     = "u1",
            config      = config
        )
        assert agent.config.target_duration_minutes == 20
        assert agent.config.audience == "expert"

    def test_get_state( self, agent ):
        """get_state returns expected dict structure."""
        state = agent.get_state()
        assert state[ "state" ] == "initialized"
        assert state[ "presentation_id" ].startswith( "pres-" )
        assert state[ "source_path" ] == "/test/doc.md"
        assert "metrics" in state
        assert "internal_state" in state

    def test_check_stop_default( self, agent ):
        """_check_stop returns False initially."""
        assert agent._check_stop() is False

    def test_request_stop( self, agent ):
        """request_stop sets the stop flag."""
        agent.request_stop()
        assert agent._check_stop() is True

    def test_presentation_state_initialized( self, agent ):
        """Internal state dict is properly initialized."""
        ps = agent._presentation_state
        assert ps[ "source_path" ] == "/test/doc.md"
        assert ps[ "user_id" ] == "test-user"
        assert ps[ "revision_count" ] == 0
        assert ps[ "source_content" ] is None

    def test_metrics_initialized( self, agent ):
        """Metrics dict starts with None timestamps."""
        assert agent.metrics[ "start_time" ] is None
        assert agent.metrics[ "end_time" ] is None
        assert agent.metrics[ "api_calls" ] == 0


# =============================================================================
# Runtime Argument Expeditor Integration Tests
# =============================================================================

class TestExpeditorIntegration:
    """Tests for Runtime Argument Expeditor integration."""

    def test_user_visible_args_protocol( self ):
        """--user-visible-args returns correct JSON list via CLI."""
        import os
        import subprocess
        import sys
        import json

        import cosa.utils.util as cu

        # The subprocess needs the parent project's `src/` on PYTHONPATH so
        # `python -m cosa.agents.presentation_generator` resolves. Without
        # this, the venv interpreter has no idea where the cosa package lives.
        env = os.environ.copy()
        src_path = os.path.join( cu.get_project_root(), "src" )
        existing = env.get( "PYTHONPATH", "" )
        env[ "PYTHONPATH" ] = f"{src_path}:{existing}" if existing else src_path

        result = subprocess.run(
            [ sys.executable, "-m", "cosa.agents.presentation_generator", "--user-visible-args" ],
            capture_output = True,
            text           = True,
            timeout        = 10,
            env            = env
        )
        assert result.returncode == 0, f"stderr: {result.stderr}"
        args_list = json.loads( result.stdout.strip() )
        assert args_list == [ "source", "target_duration_minutes", "target_slide_count", "audience", "audience_context", "theme" ]

    def test_registry_entry_exists( self ):
        """Presentation generator is registered in JOB_ARG_CONTRACTS."""
        from cosa.agents.runtime_argument_expeditor.agent_registry import JOB_ARG_CONTRACTS

        entry = JOB_ARG_CONTRACTS.get( "agent router go to presentation generator" )
        assert entry is not None
        assert entry[ "job_prefix" ] == "pr"
        assert entry[ "display_name" ] == "Presentation Generator"

    def test_registry_entry_required_keys( self ):
        """Registry entry has all required keys."""
        from cosa.agents.runtime_argument_expeditor.agent_registry import JOB_ARG_CONTRACTS

        entry = JOB_ARG_CONTRACTS[ "agent router go to presentation generator" ]
        required_keys = {
            "job_prefix", "cli_module", "job_class_path", "display_name",
            "required_user_args", "system_provided", "arg_mapping",
            "fallback_questions", "fallback_defaults"
        }
        assert required_keys.issubset( set( entry.keys() ) )

    def test_registry_required_user_args( self ):
        """Only 'source' is a required user arg."""
        from cosa.agents.runtime_argument_expeditor.agent_registry import JOB_ARG_CONTRACTS

        entry = JOB_ARG_CONTRACTS[ "agent router go to presentation generator" ]
        assert entry[ "required_user_args" ] == [ "source" ]

    def test_registry_special_handlers( self ):
        """Source arg uses fuzzy_file_match handler."""
        from cosa.agents.runtime_argument_expeditor.agent_registry import JOB_ARG_CONTRACTS

        entry = JOB_ARG_CONTRACTS[ "agent router go to presentation generator" ]
        assert "special_handlers" in entry
        assert entry[ "special_handlers" ][ "source" ] == "fuzzy_file_match"

    def test_registry_arg_mapping_aliases( self ):
        """Arg mapping includes common voice aliases for source."""
        from cosa.agents.runtime_argument_expeditor.agent_registry import JOB_ARG_CONTRACTS

        mapping = JOB_ARG_CONTRACTS[ "agent router go to presentation generator" ][ "arg_mapping" ]
        # All these voice aliases should map to "source"
        for alias in [ "source", "source_path", "document", "file", "doc" ]:
            assert mapping[ alias ] == "source", f"Alias '{alias}' should map to 'source'"

    def test_factory_creates_job_from_expeditor_args( self ):
        """Factory creates PresentationGeneratorJob from expeditor-style args_dict."""
        from cosa.rest.agentic_job_factory import create_agentic_job

        job = create_agentic_job(
            command    = "agent router go to presentation generator",
            args_dict  = {
                "source"                  : "/io/deep-research/test@test.com/test.md",
                "target_duration_minutes" : "20",
                "audience"                : "expert",
                "audience_context"        : "ML engineers familiar with transformers",
                "theme"                   : "default",
            },
            user_id    = "user123",
            user_email = "test@test.com",
            session_id = "wise-penguin"
        )
        assert job is not None
        assert isinstance( job, PresentationGeneratorJob )
        assert job.source_path == "/io/deep-research/test@test.com/test.md"
        assert job.target_duration_minutes == 20
        assert job.audience == "expert"
        assert job.audience_context == "ML engineers familiar with transformers"
        assert job.theme == "default"

    def test_factory_handles_semantic_none_values( self ):
        """Factory treats 'default' and 'none' as None for optional int args."""
        from cosa.rest.agentic_job_factory import create_agentic_job

        job = create_agentic_job(
            command    = "agent router go to presentation generator",
            args_dict  = {
                "source"                  : "/test.md",
                "target_duration_minutes" : "default",
                "audience_context"        : "none",
            },
            user_id    = "u1",
            user_email = "u@e.com",
            session_id = "s1"
        )
        assert job is not None
        assert job.target_duration_minutes is None  # "default" → None

    def test_job_accepts_audience_context( self ):
        """PresentationGeneratorJob constructor accepts audience_context."""
        job = PresentationGeneratorJob(
            source_path      = "/test.md",
            user_id          = "u1",
            user_email       = "u@e.com",
            session_id       = "s1",
            audience_context = "Data scientists with Python experience"
        )
        assert job.audience_context == "Data scientists with Python experience"

    def test_job_audience_context_default_none( self ):
        """audience_context defaults to None when not provided."""
        job = PresentationGeneratorJob(
            source_path = "/test.md",
            user_id     = "u1",
            user_email  = "u@e.com",
            session_id  = "s1"
        )
        assert job.audience_context is None


# =============================================================================
# Content Ingestion Tests (Phase 1: Ingest)
# =============================================================================

class TestMarkdownParsing:
    """Tests for _parse_markdown_sections() and related helpers."""

    def test_parse_markdown_with_headings( self ):
        """Markdown with ## headings splits into sections."""
        content = """# Title

Intro paragraph.

## Section One

Content of section one.

## Section Two

Content of section two.

### Sub-Section

Sub-section content.
"""
        sections = PresentationOrchestratorAgent._parse_markdown_sections( content )
        # Should have: Title (H1), Section One (H2), Section Two (H2), Sub-Section (H3)
        assert len( sections ) == 4
        assert sections[ 0 ][ 0 ] == "Title"
        assert sections[ 0 ][ 2 ] == 1  # H1
        assert sections[ 1 ][ 0 ] == "Section One"
        assert sections[ 1 ][ 2 ] == 2  # H2
        assert "Content of section one" in sections[ 1 ][ 1 ]
        assert sections[ 3 ][ 0 ] == "Sub-Section"
        assert sections[ 3 ][ 2 ] == 3  # H3

    def test_parse_markdown_no_headings( self ):
        """Markdown without headings returns single untitled section."""
        content = "Just some plain text without any headings.\n\nAnother paragraph."
        sections = PresentationOrchestratorAgent._parse_markdown_sections( content )
        assert len( sections ) == 1
        assert sections[ 0 ][ 0 ] == "(untitled)"
        assert "plain text" in sections[ 0 ][ 1 ]

    def test_parse_markdown_with_frontmatter( self ):
        """YAML frontmatter at start of file is stripped."""
        content = """---
title: My Document
date: 2026-03-24
---

## Real Content

The actual document content.
"""
        sections = PresentationOrchestratorAgent._parse_markdown_sections( content )
        assert len( sections ) == 1
        assert sections[ 0 ][ 0 ] == "Real Content"
        assert "actual document content" in sections[ 0 ][ 1 ]

    def test_parse_markdown_preamble_before_first_heading( self ):
        """Content before the first heading becomes a preamble section."""
        content = """This is a preamble paragraph.

## First Heading

Heading content.
"""
        sections = PresentationOrchestratorAgent._parse_markdown_sections( content )
        assert len( sections ) == 2
        assert sections[ 0 ][ 0 ] == "(preamble)"
        assert "preamble paragraph" in sections[ 0 ][ 1 ]
        assert sections[ 1 ][ 0 ] == "First Heading"

    def test_parse_markdown_empty_sections( self ):
        """Empty body between headings produces empty string."""
        content = """## Heading A

## Heading B

Content B.
"""
        sections = PresentationOrchestratorAgent._parse_markdown_sections( content )
        assert len( sections ) == 2
        assert sections[ 0 ][ 0 ] == "Heading A"
        assert sections[ 0 ][ 1 ] == ""  # Empty body
        assert sections[ 1 ][ 0 ] == "Heading B"
        assert "Content B" in sections[ 1 ][ 1 ]


class TestPlaintextParsing:
    """Tests for _parse_plaintext_sections()."""

    def test_parse_plaintext_paragraphs( self ):
        """Plain text splits into sections by double newlines."""
        content = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
        sections = PresentationOrchestratorAgent._parse_plaintext_sections( content )
        assert len( sections ) == 3
        assert sections[ 0 ][ 0 ] == "Section 1"
        assert sections[ 0 ][ 1 ] == "First paragraph."
        assert sections[ 2 ][ 0 ] == "Section 3"

    def test_parse_plaintext_single_block( self ):
        """Single block without double newlines returns one section."""
        content = "Just one continuous block of text."
        sections = PresentationOrchestratorAgent._parse_plaintext_sections( content )
        assert len( sections ) == 1

    def test_parse_plaintext_empty( self ):
        """Empty content returns single empty section."""
        sections = PresentationOrchestratorAgent._parse_plaintext_sections( "" )
        assert len( sections ) == 1
        assert sections[ 0 ][ 0 ] == "(empty)"


class TestFormatDetection:
    """Tests for _detect_format()."""

    def test_detects_markdown( self ):
        """Content with multiple markdown indicators detected as markdown."""
        content = "# Title\n\nSome text with **bold** and a [link](http://example.com).\n\n- Bullet item"
        assert PresentationOrchestratorAgent._detect_format( content ) == "markdown"

    def test_detects_plaintext( self ):
        """Content without markdown indicators detected as plaintext."""
        content = "This is just a normal paragraph.\n\nAnother paragraph without special formatting."
        assert PresentationOrchestratorAgent._detect_format( content ) == "plaintext"

    def test_single_indicator_not_enough( self ):
        """Single markdown indicator alone isn't enough (need >= 2)."""
        content = "# Just a heading\n\nBut nothing else special about this text."
        assert PresentationOrchestratorAgent._detect_format( content ) == "plaintext"


# =============================================================================
# Phase 4: SlideOutline Model Tests
# =============================================================================

class TestSlideOutlineModel:
    """Tests for SlideOutline Pydantic model."""

    def test_construction_with_all_fields( self ):
        outline = SlideOutline(
            number       = 3,
            arc_position = "body",
            type         = "key_point",
            title        = "Key Insight Here",
            visual_type  = "diagram",
            source_hint  = "Methods section"
        )
        assert outline.number == 3
        assert outline.arc_position == "body"
        assert outline.type == "key_point"
        assert outline.title == "Key Insight Here"
        assert outline.visual_type == "diagram"
        assert outline.source_hint == "Methods section"

    def test_defaults( self ):
        outline = SlideOutline(
            number       = 1,
            arc_position = "opening",
            type         = "title",
            title        = "My Talk"
        )
        assert outline.visual_type == "text_only"
        assert outline.source_hint is None

    def test_serialization_to_dict( self ):
        outline = SlideOutline(
            number       = 5,
            arc_position = "closing",
            type         = "cta",
            title        = "Start Today",
            visual_type  = "icon_only"
        )
        d = outline.model_dump()
        assert d[ "number" ] == 5
        assert d[ "title" ] == "Start Today"
        assert d[ "source_hint" ] is None

    def test_all_arc_positions_accepted( self ):
        for pos in [ "opening", "body", "closing" ]:
            outline = SlideOutline(
                number=1, arc_position=pos, type="key_point", title="Test"
            )
            assert outline.arc_position == pos

    def test_all_visual_types_accepted( self ):
        for vt in [ "diagram", "code_block", "chart", "screenshot",
                     "icon_only", "text_only", "before_after", "table" ]:
            outline = SlideOutline(
                number=1, arc_position="body", type="key_point",
                title="Test", visual_type=vt
            )
            assert outline.visual_type == vt


# =============================================================================
# Phase 4: create_initial_state revision counters
# =============================================================================

class TestInitialStateRevisionCounters:
    """Tests for Phase 4 additions to create_initial_state."""

    def test_outline_revision_count_initialized( self ):
        state = create_initial_state( "/path/doc.md", "user1" )
        assert state[ "outline_revision_count" ] == 0

    def test_elaborate_revision_count_initialized( self ):
        state = create_initial_state( "/path/doc.md", "user1" )
        assert state[ "elaborate_revision_count" ] == 0

    def test_all_revision_counters_present( self ):
        state = create_initial_state( "/path/doc.md", "user1" )
        assert "revision_count" in state
        assert "outline_revision_count" in state
        assert "elaborate_revision_count" in state


# =============================================================================
# Phase 4: Orchestrator Gate Auto-Approve Tests
# =============================================================================

class TestGateRefusesEmpty:
    """D6-STRICT: content gates REFUSE to proceed (return False) on empty input —
    they no longer auto-approve. (An empty narrative/outline/slide-set is a
    degenerate deck; do_all_async's empty-result guards fail the main path
    loudly before these gates are reached, and these guards cover the recursive
    re-analysis path.)"""

    @pytest.fixture
    def orchestrator( self, tmp_path ):
        source = tmp_path / "test.md"
        source.write_text( "# Test\n\nContent." )
        config = PresentationConfig()
        return PresentationOrchestratorAgent(
            source_path = str( source ),
            config      = config,
            user_id     = "test-user",
            debug       = True,
        )

    @pytest.mark.asyncio
    async def test_gate_2_refuses_empty_outline( self, orchestrator ):
        result = await orchestrator._gate_2_outline_review( [] )
        assert result is False

    @pytest.mark.asyncio
    async def test_gate_3_refuses_empty_slides( self, orchestrator ):
        result = await orchestrator._gate_3_content_review( [] )
        assert result is False


# =============================================================================
# Phase 5: YAML Serialization Tests
# =============================================================================

class TestPresentationModelYaml:
    """Tests for PresentationModel.to_yaml() and from_yaml() methods."""

    @pytest.fixture
    def full_presentation( self ):
        """Create a fully populated PresentationModel for testing."""
        return PresentationModel(
            title            = "Test Presentation: YAML Round-Trip",
            speaker          = "Test Speaker",
            date             = "2026-03-24",
            duration_minutes = 15,
            source_document  = "/path/to/doc.md",
            total_slides     = 2,
            slides           = [
                SlideModel(
                    number             = 1,
                    arc_position       = "opening",
                    type               = "title",
                    title              = "Hello World",
                    subtitle           = "A Deep Dive",
                    visual_type        = "text_only",
                    content_bullets    = [],
                    presenter_notes    = PresenterNotes(
                        transition     = None,
                        talking_points = [ "Welcome everyone" ],
                        timing_seconds = 30,
                        emphasis       = None
                    )
                ),
                SlideModel(
                    number             = 2,
                    arc_position       = "body",
                    type               = "key_point",
                    title              = "Key Insight: Data Shows 3x Improvement",
                    visual_type        = "diagram",
                    visual_description = "Flowchart: A → B → C",
                    content_bullets    = [ "Point 1", "Point 2", "Point 3" ],
                    presenter_notes    = PresenterNotes(
                        transition     = "Now let's look at...",
                        talking_points = [ "Explain the flow", "Note the branching" ],
                        timing_seconds = 75,
                        emphasis       = "Pause at the branching point"
                    )
                ),
            ],
            theme            = "corporate",
            theme_overrides  = { "accent_color": "#FF5733" },
        )

    def test_to_yaml_produces_valid_yaml( self, full_presentation ):
        import yaml
        yaml_str = full_presentation.to_yaml()
        parsed = yaml.safe_load( yaml_str )
        assert isinstance( parsed, dict )

    def test_to_yaml_contains_title( self, full_presentation ):
        yaml_str = full_presentation.to_yaml()
        assert "Test Presentation: YAML Round-Trip" in yaml_str

    def test_to_yaml_contains_nested_presenter_notes( self, full_presentation ):
        yaml_str = full_presentation.to_yaml()
        assert "talking_points" in yaml_str
        assert "Welcome everyone" in yaml_str

    def test_to_yaml_contains_visual_description( self, full_presentation ):
        yaml_str = full_presentation.to_yaml()
        assert "Flowchart:" in yaml_str

    def test_from_yaml_round_trip( self, full_presentation ):
        yaml_str = full_presentation.to_yaml()
        restored = PresentationModel.from_yaml( yaml_str )
        assert restored.title == full_presentation.title
        assert restored.total_slides == full_presentation.total_slides
        assert restored.theme == "corporate"

    def test_round_trip_preserves_slides( self, full_presentation ):
        yaml_str = full_presentation.to_yaml()
        restored = PresentationModel.from_yaml( yaml_str )
        assert len( restored.slides ) == 2
        assert restored.slides[ 0 ].title == "Hello World"
        assert restored.slides[ 1 ].visual_type == "diagram"

    def test_round_trip_preserves_presenter_notes( self, full_presentation ):
        yaml_str = full_presentation.to_yaml()
        restored = PresentationModel.from_yaml( yaml_str )
        notes = restored.slides[ 1 ].presenter_notes
        assert notes.timing_seconds == 75
        assert notes.emphasis == "Pause at the branching point"
        assert len( notes.talking_points ) == 2

    def test_round_trip_preserves_theme_overrides( self, full_presentation ):
        yaml_str = full_presentation.to_yaml()
        restored = PresentationModel.from_yaml( yaml_str )
        assert restored.theme_overrides == { "accent_color": "#FF5733" }

    def test_empty_slides_round_trip( self ):
        pres = PresentationModel( title="Empty", total_slides=0 )
        yaml_str = pres.to_yaml()
        restored = PresentationModel.from_yaml( yaml_str )
        assert restored.title == "Empty"
        assert restored.slides == []

    def test_from_yaml_invalid_raises( self ):
        with pytest.raises( ValueError ):
            PresentationModel.from_yaml( "just a string" )

    def test_from_yaml_non_dict_raises( self ):
        with pytest.raises( ValueError ):
            PresentationModel.from_yaml( "- item1\n- item2" )


# =============================================================================
# Phase 5: Serialize Orchestrator Tests
# =============================================================================

class TestSerializeAsync:
    """Tests for _serialize_async orchestrator method."""

    @pytest.fixture( autouse=True )
    def sent( self, monkeypatch ):
        """Ensures: the notice goes to a fake, never to a live server; returns the messages sent."""
        from cosa.agents.presentation_generator import orchestrator as orch_mod

        messages = []

        async def _fake_notify( message, **kwargs ):
            messages.append( message )

        monkeypatch.setattr( orch_mod.voice_io, "notify", _fake_notify )
        return messages

    @pytest.fixture
    def orchestrator( self, tmp_path ):
        source = tmp_path / "test.md"
        source.write_text( "# Test\n\nContent." )
        config = PresentationConfig()
        # Override output dir to use tmp_path
        config.output_dir_template = str( tmp_path / "output/{user}" )
        orch = PresentationOrchestratorAgent(
            source_path = str( source ),
            config      = config,
            user_id     = "test-user",
            debug       = True,
        )
        orch._presentation_state[ "user_id" ] = "test-user"
        return orch

    @pytest.fixture
    def sample_slides( self ):
        return [
            SlideModel(
                number=1, arc_position="opening", type="title",
                title="My Presentation",
                presenter_notes=PresenterNotes( timing_seconds=30 )
            ),
            SlideModel(
                number=2, arc_position="body", type="key_point",
                title="Key Point",
                content_bullets=[ "Bullet 1" ],
                presenter_notes=PresenterNotes( timing_seconds=60 )
            ),
        ]

    @pytest.mark.asyncio
    async def test_returns_presentation_model( self, orchestrator, sample_slides, sent ):
        result = await orchestrator._serialize_async( sample_slides )
        assert isinstance( result, PresentationModel )
        assert len( sent ) == 1 and "2 slides" in sent[ 0 ], sent

    @pytest.mark.asyncio
    async def test_sets_yaml_path_in_state( self, orchestrator, sample_slides ):
        await orchestrator._serialize_async( sample_slides )
        assert orchestrator._presentation_state[ "yaml_path" ] is not None
        assert orchestrator._presentation_state[ "yaml_path" ].endswith( ".yaml" )

    @pytest.mark.asyncio
    async def test_creates_yaml_file( self, orchestrator, sample_slides ):
        import os
        await orchestrator._serialize_async( sample_slides )
        yaml_path = orchestrator._presentation_state[ "yaml_path" ]
        assert os.path.exists( yaml_path )

    @pytest.mark.asyncio
    async def test_yaml_file_content_valid( self, orchestrator, sample_slides ):
        import yaml
        await orchestrator._serialize_async( sample_slides )
        yaml_path = orchestrator._presentation_state[ "yaml_path" ]
        with open( yaml_path, "r" ) as f:
            data = yaml.safe_load( f )
        assert data[ "title" ] == "My Presentation"
        assert data[ "total_slides" ] == 2

    @pytest.mark.asyncio
    async def test_title_from_first_title_slide( self, orchestrator, sample_slides ):
        result = await orchestrator._serialize_async( sample_slides )
        assert result.title == "My Presentation"

    @pytest.mark.asyncio
    async def test_empty_slides_returns_model( self, orchestrator ):
        result = await orchestrator._serialize_async( [] )
        assert isinstance( result, PresentationModel )
        assert result.total_slides == 0
