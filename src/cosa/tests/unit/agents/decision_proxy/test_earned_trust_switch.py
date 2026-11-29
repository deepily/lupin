#!/usr/bin/env python3
"""
Unit tests for the earned-trust switch, in both states.

The bug fix expediter and the standalone decision proxy are driven for real. So are the INI
strategy builder, the tracker, the classifier and the git strategist. The doubles are the
configuration read, the database session, the trust repository, git and the row writer.
"""

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import cosa.agents.decision_proxy.__main__ as dm
import cosa.agents.decision_proxy.config as dpc
import cosa.agents.decision_proxy.responder as responder_module
import cosa.utils.util as cu
from cosa.agents.bug_fix_expediter.config import BugFixExpediterConfig
from cosa.agents.bug_fix_expediter.orchestrator import BFEOrchestrator
from cosa.agents.bug_fix_expediter.state import DeadJobContext, FixResult, ProposedFix
from cosa.agents.decision_proxy.base_decision_strategy import BaseDecisionStrategy
from cosa.agents.shared.git_strategist import GitStrategist
from cosa.agents.swe_team.strategy_builder import build_ini_engineering_strategy, load_trust_state

OWNER = "owner@test.local"

# Comfortably past each count threshold (50, 200, 500, 1000), so time decay cannot drop a level
SUCCESSES_FOR_LEVEL = { 1: 0, 2: 60, 3: 220, 4: 540, 5: 1100 }


class FakeConfig:
    """A configuration manager that answers only the keys it was given."""

    def __init__( self, values ):
        self.values = values

    def get( self, key, default=None, return_type=None ):
        value = self.values.get( key, default )
        return value in ( True, "True" ) if return_type == "boolean" else value


def set_switch( monkeypatch, on ):
    """Make the real switch reader see the earned-trust key as on or off."""
    config = FakeConfig( { dpc.EARNED_TRUST_KEY: on } )
    monkeypatch.setattr( dpc, "_configuration_manager", lambda env_var_name: config )


def trust_row( category, successes, rejections=0, trip=None ):
    """One stored trust_states row, with the fields the loader reads."""
    return SimpleNamespace(
        category=category, successful_decisions=successes, rejected_decisions=rejections,
        updated_at=datetime.now( timezone.utc ), circuit_breaker_state=trip, decision_history=None, blr_state=None
    )


@pytest.fixture( autouse=True )
def stored( monkeypatch ):
    """The stored rows and the repository calls made to read them; no database is reached."""
    state = SimpleNamespace( rows=[], repo=MagicMock() )
    state.repo.get_all_for_user.side_effect = lambda email, domain: list( state.rows ) if ( email, domain ) == ( OWNER, "swe" ) else []
    monkeypatch.setattr( "cosa.rest.db.database.get_db", MagicMock() )
    monkeypatch.setattr( "cosa.rest.db.repositories.proxy_decision_repository.TrustStateRepository", lambda session: state.repo )
    return state


def make_expediter( title="Fix the unit test fixture", description="The pytest fixture mocks the wrong object", trust_mode="active" ):
    """A real expediter orchestrator with a selected fix."""
    context = DeadJobContext(
        id_hash="dr-1", job_type="deep_research", user_id="u1", user_email=OWNER, session_id="s1",
        status="failed", question_text="q", error="boom"
    )
    orchestrator = BFEOrchestrator( context, "", BugFixExpediterConfig( trust_mode=trust_mode ), "s1", "bfe-1" )
    orchestrator.selected_fix = ProposedFix( title=title, description=description, fix_type="code_patch", confidence=0.9 )
    return orchestrator


def run_git( monkeypatch, orchestrator, details="Fix verified on iteration 1" ):
    """Run the git phase on a fake git; return ( the git, the trust level it was given )."""
    git = MagicMock()
    git.commit_on_branch  = AsyncMock( return_value={ "success": True, "commit_hash": "abcdef123456", "error": None } )
    git.get_current_branch = AsyncMock( return_value="work" )
    git.create_fix_branch = AsyncMock( return_value={ "success": True, "branch_name": "fix/x", "error": None } )
    git.checkout_branch   = AsyncMock()
    monkeypatch.setattr( "cosa.agents.bug_fix_expediter.git_ops.GitOps", lambda **kw: git )
    levels = []
    real   = GitStrategist.commit_and_pr_single

    async def spy( self, **kwargs ):
        levels.append( kwargs[ "trust_level" ] )
        return await real( self, **kwargs )

    monkeypatch.setattr( GitStrategist, "commit_and_pr_single", spy )
    monkeypatch.setattr( orchestrator, "_emit_state", AsyncMock() )
    monkeypatch.setattr( orchestrator, "_notify", AsyncMock() )
    monkeypatch.setattr( orchestrator, "_finalize_git_strategy", lambda result, path, voice: result )
    result = FixResult( applied=True, success=True, details=details )
    asyncio.run( orchestrator.run_git_strategy( result, [ "a.py" ], "plan.md" ) )
    return git, levels[ 0 ]


# ----------------------------------------------------------------------------
# The switch itself
# ----------------------------------------------------------------------------

def test_the_switch_reads_off_when_the_key_is_absent( monkeypatch ):
    monkeypatch.setattr( dpc, "_configuration_manager", lambda env_var_name: FakeConfig( {} ) )
    assert dpc.earned_trust_enabled() is False


def test_the_switch_reads_on_when_the_key_is_true( monkeypatch ):
    set_switch( monkeypatch, True )
    assert dpc.earned_trust_enabled() is True


def test_an_unreadable_switch_reads_off_and_says_so( monkeypatch, capsys ):
    monkeypatch.setattr( dpc, "_configuration_manager", MagicMock( side_effect=RuntimeError( "no config" ) ) )
    assert dpc.earned_trust_enabled() is False
    assert "earned-trust switch unreadable" in capsys.readouterr().out


def test_the_shipped_ini_has_the_switch_off_and_explained():
    conf  = Path( cu.get_project_root() ) / "src" / "conf"
    lines = [ line for line in ( conf / "lupin-app.ini" ).read_text().splitlines() if line.startswith( dpc.EARNED_TRUST_KEY ) ]
    assert [ line.split( "=" )[ 1 ].strip() for line in lines ] == [ "false" ]
    assert ( conf / "lupin-app-splainer.ini" ).read_text().count( "\n" + dpc.EARNED_TRUST_KEY + " " ) == 1


# ----------------------------------------------------------------------------
# The shared loader
# ----------------------------------------------------------------------------

def test_the_loader_restores_each_stored_category_and_only_reads( stored ):
    strategy, _ = build_ini_engineering_strategy( "shadow" )
    stored.rows = [ trust_row( "testing", 220 ), trust_row( "deps", 60 ), trust_row( "no such category", 220 ) ]
    assert load_trust_state( strategy, OWNER ) == 2
    assert ( strategy.get_trust_level( "testing" ), strategy.get_trust_level( "deps" ) ) == ( 3, 2 )
    assert [ call[ 0 ] for call in stored.repo.method_calls ] == [ "get_all_for_user" ]


@pytest.mark.parametrize( "has_strategy, email", [ ( False, OWNER ), ( True, None ) ] )
def test_the_loader_touches_nothing_without_a_strategy_or_a_user( stored, has_strategy, email ):
    strategy = MagicMock() if has_strategy else None
    assert load_trust_state( strategy, email ) == 0
    assert stored.repo.method_calls == []


def test_a_database_failure_leaves_level_one( stored ):
    strategy, _ = build_ini_engineering_strategy( "shadow" )
    stored.repo.get_all_for_user.side_effect = RuntimeError( "db down" )
    assert load_trust_state( strategy, OWNER ) == 0
    assert strategy.get_trust_level( "testing" ) == 1


# ----------------------------------------------------------------------------
# Expediter, switch off: as before
# ----------------------------------------------------------------------------

def test_off_the_expediter_reads_no_trust_rows_and_commits_only( monkeypatch, stored ):
    set_switch( monkeypatch, False )
    stored.rows  = [ trust_row( "testing", 1100 ) ]
    orchestrator = make_expediter()
    assert stored.repo.method_calls == []
    assert orchestrator._trust_fix_text( FixResult( applied=True, success=True, details="d" ) ) is None
    git, level = run_git( monkeypatch, orchestrator )
    assert level == 1
    git.create_fix_branch.assert_not_called()
    git.commit_on_branch.assert_awaited_once()


def test_off_the_level_lookup_still_asks_for_engineering():
    proxy = MagicMock()
    proxy.trust_tracker.get_level.return_value = 1
    assert GitStrategist.resolve_trust_level( proxy, None ) == 1
    proxy.trust_tracker.get_level.assert_called_once_with( "engineering" )
    proxy.classifier.classify.assert_not_called()


# ----------------------------------------------------------------------------
# Expediter, switch on: each earned level
# ----------------------------------------------------------------------------

@pytest.mark.parametrize( "earned", [ 1, 2, 3, 4, 5 ] )
def test_on_the_expediter_acts_on_the_level_its_fix_category_earned( monkeypatch, stored, earned ):
    set_switch( monkeypatch, True )
    stored.rows  = [ trust_row( "testing", SUCCESSES_FOR_LEVEL[ earned ] ) ]
    git, level   = run_git( monkeypatch, make_expediter() )
    assert level == earned
    assert git.create_fix_branch.await_count == ( 1 if earned >= 3 else 0 )


def test_on_trust_earned_in_another_category_does_not_carry_over( monkeypatch, stored ):
    set_switch( monkeypatch, True )
    stored.rows = [ trust_row( "deps", 1100 ) ]
    git, level  = run_git( monkeypatch, make_expediter() )
    assert level == 1
    git.create_fix_branch.assert_not_called()


def test_on_a_capped_category_stops_at_its_cap( monkeypatch, stored ):
    set_switch( monkeypatch, True )
    stored.rows = [ trust_row( "destructive", 1100 ) ]
    _, level    = run_git( monkeypatch, make_expediter( title="Delete the stale files", description="Remove and purge them" ) )
    assert level == 3


def test_on_a_stored_breaker_trip_holds_the_level_down( monkeypatch, stored ):
    set_switch( monkeypatch, True )
    stored.rows = [ trust_row( "testing", 540, trip={ "tripped_level": 2, "successes_at_trip": 540 } ) ]
    git, level  = run_git( monkeypatch, make_expediter() )
    assert level == 2
    git.create_fix_branch.assert_not_called()


# 30% rejected, over the 15% limit, with no trip stored. From level 5 a two-level demotion would still leave 3.
@pytest.mark.parametrize( "successes, rejections", [ ( 210, 90 ), ( 1100, 475 ) ] )
@pytest.mark.parametrize( "trust_mode", [ "suggest", "active" ] )
def test_on_a_category_over_the_rejection_limit_gets_no_earned_level( monkeypatch, stored, trust_mode, successes, rejections ):
    set_switch( monkeypatch, True )
    stored.rows  = [ trust_row( "testing", successes, rejections=rejections ) ]
    orchestrator = make_expediter( trust_mode=trust_mode )
    assert orchestrator.proxy.get_trust_level( "testing" ) >= 3
    git, level = run_git( monkeypatch, orchestrator )
    assert level == 1
    git.create_fix_branch.assert_not_called()
    assert [ call[ 0 ] for call in stored.repo.method_calls ] == [ "get_all_for_user" ]


def test_on_a_shadow_expediter_stays_at_level_one( monkeypatch, stored ):
    set_switch( monkeypatch, True )
    stored.rows = [ trust_row( "testing", 1100 ) ]
    git, level  = run_git( monkeypatch, make_expediter( trust_mode="shadow" ) )
    assert level == 1
    git.create_fix_branch.assert_not_called()


@pytest.mark.parametrize( "earned", [ 1, 2, 3, 4, 5 ] )
def test_on_a_suggest_expediter_stops_at_level_two( monkeypatch, stored, earned ):
    set_switch( monkeypatch, True )
    stored.rows = [ trust_row( "testing", SUCCESSES_FOR_LEVEL[ earned ] ) ]
    git, level  = run_git( monkeypatch, make_expediter( trust_mode="suggest" ) )
    assert level == min( earned, 2 )
    git.create_fix_branch.assert_not_called()
    git.commit_on_branch.assert_awaited_once()


def test_on_without_a_selected_fix_the_result_details_are_classified( monkeypatch, stored ):
    set_switch( monkeypatch, True )
    stored.rows  = [ trust_row( "deps", 220 ) ]
    orchestrator = make_expediter()
    orchestrator.selected_fix = None
    _, level = run_git( monkeypatch, orchestrator, details="Upgrade the package version" )
    assert level == 3


def test_classifying_a_fix_records_nothing_in_the_circuit_breaker():
    strategy, _ = build_ini_engineering_strategy( "active" )
    strategy.circuit_breaker.record_confidence = MagicMock()
    assert GitStrategist.resolve_trust_level( strategy, "run the unit tests" ) == 1
    strategy.circuit_breaker.record_confidence.assert_not_called()


def test_a_proxy_that_cannot_classify_gives_level_one():
    proxy = SimpleNamespace( trust_tracker=MagicMock(), trust_mode="active" )
    assert GitStrategist.resolve_trust_level( proxy, "run the tests" ) == 1


# ----------------------------------------------------------------------------
# Standalone proxy, both states
# ----------------------------------------------------------------------------

def load_proxy( monkeypatch, on ):
    """Load the real SWE profile into an active responder; return ( responder, written rows )."""
    set_switch( monkeypatch, on )
    written = []
    monkeypatch.setattr( responder_module, "write_proxy_decision", lambda **kw: written.append( kw ) )
    responder = responder_module.DecisionResponder( trust_mode="active" )
    monkeypatch.setattr( responder, "submit_response", MagicMock( return_value=True ) )
    assert dm._load_swe_team_profile( responder, user_email=OWNER ) is True
    return responder, written


def ask( responder, question ):
    """Send one response-required notification from an accepted sender through the responder."""
    event = { "id_hash": "n1", "response_requested": True, "message": question, "sender_id": responder.accepted_senders[ 0 ], "response_type": "yes_no" }
    asyncio.run( responder.handle_event( "notification_queue_update", event ) )


def test_off_the_proxy_reads_no_trust_rows_and_writes_under_its_strategy_name( monkeypatch, stored ):
    stored.rows = [ trust_row( "testing", 1100 ) ]
    responder, written = load_proxy( monkeypatch, False )
    ask( responder, "Run the unit test suite?" )
    assert stored.repo.method_calls == []
    assert [ ( row[ "domain" ], row[ "result" ].trust_level, row[ "result" ].action ) for row in written ] == [ ( "swe_engineering", 1, "shadow" ) ]
    responder.submit_response.assert_not_called()


@pytest.mark.parametrize( "earned, action", [ ( 1, "shadow" ), ( 2, "suggest" ), ( 3, "suggest" ), ( 5, "act" ) ] )
def test_on_the_proxy_gates_on_the_earned_level_and_writes_domain_swe( monkeypatch, stored, earned, action ):
    stored.rows = [ trust_row( "testing", SUCCESSES_FOR_LEVEL[ earned ] ) ]
    responder, written = load_proxy( monkeypatch, True )
    # One keyword gives confidence 0.6, under the 0.8 a level 3 act needs
    ask( responder, "Shall we run pytest?" )
    assert [ ( row[ "domain" ], row[ "result" ].trust_level, row[ "result" ].action ) for row in written ] == [ ( "swe", earned, action ) ]
    assert responder.submit_response.call_count == ( 1 if action == "act" else 0 )


def test_a_strategy_without_a_shared_domain_uses_its_name():
    class Plain( BaseDecisionStrategy ):
        name     = "plain"
        classify = gate = decide = None

    assert Plain.trust_domain.fget( SimpleNamespace( name="plain" ) ) == "plain"


def test_main_hands_the_login_email_to_the_profile_loader( monkeypatch ):
    seen = []

    def loader( responder, debug=False, user_email=None ):
        seen.append( user_email )
        return False

    args = SimpleNamespace( verbose=False, debug=False, dry_run=False, email=None, password=None, host="srv", port=1,
                            session_id="p", profile=dm.DEFAULT_PROFILE, trust_mode="shadow" )
    cfg  = FakeConfig( { "decision proxy enabled": True } )
    cfg.get_required = lambda key, **kw: "x"
    monkeypatch.setattr( dm, "parse_args", lambda: args )
    monkeypatch.setattr( dm, "get_credentials", lambda e, p: ( OWNER, "pw" ) )
    monkeypatch.setattr( "cosa.config.configuration_manager.ConfigurationManager", lambda **kw: cfg )
    monkeypatch.setattr( dm, "responder_presence_kwargs", lambda *a: {} )
    monkeypatch.setattr( dm, "DecisionResponder", MagicMock() )
    monkeypatch.setattr( dm, "_load_swe_team_profile", loader )
    with pytest.raises( SystemExit ):
        asyncio.run( dm.main() )
    assert seen == [ OWNER ]
