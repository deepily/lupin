#!/usr/bin/env python3
"""
The expediters' git strategy setting: commit by default, branch and PR on request.

Covers the check on a configured value, the config defaults and the shipped INI lines.
Also covers what each orchestrator hands the strategist, and that a bad value fails the job.
All git, model and notification calls are faked.
"""

import asyncio
import configparser
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import cosa.utils.util as cu
from cosa.agents.shared.git_strategist import GIT_STRATEGIES, GitStrategist, require_git_strategy
from cosa.agents.bug_fix_expediter.config import BugFixExpediterConfig
from cosa.agents.bug_fix_expediter.job import BugFixExpediterJob
from cosa.agents.bug_fix_expediter.orchestrator import BFEOrchestrator
from cosa.agents.bug_fix_expediter.state import DeadJobContext, FixResult
from cosa.agents.test_fix_expediter.config import TestFixExpediterConfig
from cosa.agents.test_fix_expediter.job import TestFixExpediterJob

KEYS = ( "bug fix expediter git strategy", "test fix expediter git strategy" )


def _git_ops():
    """A GitOps fake whose every call succeeds."""
    ok  = { "success": True, "commit_hash": "abc1234567", "branch_name": "fix/x", "pr_url": "https://pr/1", "error": None }
    ops = MagicMock()
    for name in ( "commit_on_branch", "create_fix_branch", "commit_and_push", "push_branch", "create_pr", "checkout_branch" ):
        setattr( ops, name, AsyncMock( return_value=ok ) )
    ops.get_current_branch = AsyncMock( return_value="main" )
    return ops


def _context():
    return DeadJobContext(
        id_hash="dr-dead::u1", job_type="deep_research", user_id="u1", user_email="t@t.com",
        session_id="s1", status="failed", question_text="q", error="boom",
    )


class TestTheCheck:

    def test_the_two_allowed_values_pass_through( self ):
        assert GIT_STRATEGIES == ( "commit", "branch_and_pr" )
        assert [ require_git_strategy( v, "k" ) for v in GIT_STRATEGIES ] == list( GIT_STRATEGIES )

    @pytest.mark.parametrize( "bad", [ "", "Commit", "commit_only", "fixed_l3", "shadow", None ] )
    def test_anything_else_is_refused_by_key_and_value( self, bad ):
        with pytest.raises( ValueError ) as err:
            require_git_strategy( bad, "bug fix expediter git strategy" )
        assert "bug fix expediter git strategy" in str( err.value )
        assert repr( bad ) in str( err.value )
        assert "commit, branch_and_pr" in str( err.value )

    def test_the_single_path_runs_no_git_command_for_a_bad_value( self ):
        ops    = _git_ops()
        result = asyncio.run( GitStrategist().commit_and_pr_single(
            git_ops=ops, files_changed=[ "a.py" ], commit_message="m", pr_title="t", pr_body="b",
            git_strategy="push", notify_fn=AsyncMock(), push_enabled=True ) )
        assert "'push'" in result[ "error" ]
        assert ops.mock_calls == []

    def test_the_multi_path_runs_no_git_command_for_a_bad_value( self ):
        ops    = _git_ops()
        result = asyncio.run( GitStrategist().commit_and_pr_multi(
            git_ops=ops, clusters=[ ( "C1", "t", [ "a.py" ], "m" ) ], git_strategy="push",
            notify_fn=AsyncMock(), pr_title="t", pr_body="b", push_enabled=True ) )
        assert "'push'" in result[ "error" ]
        assert ops.mock_calls == []


class TestTheShippedSetting:

    @pytest.mark.parametrize( "cls", [ BugFixExpediterConfig, TestFixExpediterConfig ] )
    def test_the_default_is_commit_only( self, cls ):
        assert cls().git_strategy == "commit"

    def test_both_ini_files_carry_both_keys_and_the_ini_says_commit( self ):
        root = cu.get_project_root()
        ini  = configparser.RawConfigParser( strict=False )
        ini.read( root + "/src/conf/lupin-app.ini" )
        found = { k: [ ini[ s ][ k ] for s in ini.sections() if k in ini[ s ] ] for k in KEYS }
        assert all( values and set( values ) == { "commit" } for values in found.values() ), found
        splainer = open( root + "/src/conf/lupin-app-splainer.ini" ).read()
        for key in KEYS:
            assert f"\n{key} " in splainer


class TestWhatEachOrchestratorHandsTheStrategist:

    @pytest.mark.parametrize( "strategy", GIT_STRATEGIES )
    def test_bfe_hands_over_the_configured_value( self, strategy ):
        orch   = BFEOrchestrator( dead_job_context=_context(), extra_context="",
                                  config=BugFixExpediterConfig( git_strategy=strategy ), session_id="s1", job_id="bfe-1" )
        single = AsyncMock( return_value={} )
        fix    = FixResult( applied=True, success=True, details="d" )
        with patch.object( GitStrategist, "commit_and_pr_single", single ), \
             patch( "cosa.agents.bug_fix_expediter.git_ops.GitOps" ), \
             patch.object( orch, "_notify", AsyncMock() ):
            asyncio.run( orch.run_git_strategy( fix, [ "a.py" ], "/nonexistent/plan.md" ) )
        assert single.await_args.kwargs[ "git_strategy" ] == strategy


class TestABadValueFailsTheJob:

    def test_bfe_job_raises_before_it_builds_an_orchestrator( self ):
        job  = BugFixExpediterJob( dead_job_id="dr-dead::u1", user_id="u1", user_email="t@t.com", session_id="s1" )
        orch = MagicMock()
        cfg  = MagicMock()
        cfg.from_config.return_value = SimpleNamespace( git_strategy="push" )
        dead = SimpleNamespace( job_type="x", status="failed", model_dump=lambda: {} )
        with patch( "cosa.agents.bug_fix_expediter.dead_job_packager.package_dead_job", return_value=dead ), \
             patch( "cosa.agents.bug_fix_expediter.voice_io.reconfigure" ), \
             patch( "cosa.agents.bug_fix_expediter.voice_io.clear_job_id" ), \
             patch( "cosa.agents.bug_fix_expediter.cosa_interface" ), \
             patch( "cosa.agents.bug_fix_expediter.voice_io.notify", AsyncMock() ), \
             patch( "cosa.agents.bug_fix_expediter.orchestrator.BFEOrchestrator", orch ), \
             patch( "cosa.agents.bug_fix_expediter.config.BugFixExpediterConfig", cfg ), \
             patch( "cosa.config.configuration_manager.ConfigurationManager" ), \
             patch.object( job, "_write_final_report" ):
            with pytest.raises( ValueError, match="bug fix expediter git strategy" ):
                asyncio.run( job._execute() )
        orch.assert_not_called()

    def test_tfe_job_raises_and_does_not_fall_back_to_the_default( self ):
        job = TestFixExpediterJob( remediation_snapshot_path="test-suite/fake.json", source_test_suite_job_id="ts-1",
                                   user_id="u1", user_email="t@t.com", session_id="s1" )
        orch = MagicMock()
        cfg  = MagicMock()
        cfg.from_config.return_value = SimpleNamespace( git_strategy="push" )
        with patch( "cosa.agents.test_fix_expediter.config.TestFixExpediterConfig", cfg ), \
             patch( "cosa.config.configuration_manager.ConfigurationManager" ), \
             patch( "cosa.agents.test_fix_expediter.orchestrator.TFEOrchestrator", orch ), \
             patch( "cosa.agents.test_fix_expediter.voice_io.notify", AsyncMock() ):
            with pytest.raises( ValueError, match="test fix expediter git strategy" ):
                asyncio.run( job._execute() )
        orch.assert_not_called()
        cfg.assert_not_called()
