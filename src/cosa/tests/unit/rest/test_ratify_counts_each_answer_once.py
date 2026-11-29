"""
Ratifying a proxy decision moves the trust counters only when nothing else has counted it.

Two cases must not count: a row the live gate already scored when the person answered it, and a practice row.
The live rows are produced by the real orchestrator gate, so the metadata is the shape the router really reads.
Nothing here reaches a database or a notification: the boundaries are patched.
"""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import cosa.rest.routers.decision_proxy as dp
from cosa.agents.decision_proxy.agreement import ratification_skip_reason
from cosa.agents.swe_team.config import SweTeamConfig
from cosa.agents.swe_team.orchestrator import SweTeamOrchestrator
from cosa.agents.utils.agent_notification_dispatcher import ConfirmationAnswer

ORCH  = "cosa.agents.swe_team.orchestrator"
UUID  = "12345678-1234-5678-1234-567812345678"
EMAIL = "owner@example.com"


def _gated_row( raw, source="human", neither_switch=True ):
    """Ask once through the real gate; return ( row kwargs, live count calls )."""
    from cosa.utils.notification_utils import extract_qualifier_comment

    orch  = SweTeamOrchestrator( task_description="t", config=SweTeamConfig( trust_mode="disabled" ), job_id="swe-1" )
    proxy = MagicMock()
    proxy.trust_mode                = "suggest"
    proxy.trust_tracker.trust_model = "count"
    proxy.evaluate.return_value     = SimpleNamespace( action="suggest", value="approved", category="testing", confidence=0.9, trust_level=2, reason="r" )
    orch.proxy                            = proxy
    orch._persist_trust_feedback          = MagicMock()
    orch._emit_proxy_summary_notification = MagicMock()

    stance, comment = extract_qualifier_comment( raw )
    io = MagicMock()
    io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( stance, comment, raw, source=source, answered_by={ "user_id": "u-1", "method": "jwt" } ) )

    with patch( f"{ORCH}.neither_is_no_ruling_enabled", return_value=neither_switch ), \
         patch( f"{ORCH}.neither_forecast_shadow_enabled", return_value=False ), \
         patch( f"{ORCH}.write_proxy_decision" ) as write:
        asyncio.run( orch._gated_confirmation( "Run the tests?", "lead", "no", 60, None, io ) )

    return write.call_args.kwargs[ "extra" ], orch._persist_trust_feedback.call_count


def _ratify( data_origin, metadata_json, approved=True ):
    """Ratify a pending row on the real route; return ( response, trust, repo )."""
    decision = SimpleNamespace( id=UUID, domain="swe", category="testing", ratification_state="pending",
                                data_origin=data_origin, metadata_json=metadata_json )
    repo  = MagicMock()
    trust = MagicMock()
    repo.get_by_id.return_value = decision
    repo.ratify.return_value    = SimpleNamespace( ratification_state="approved" if approved else "rejected",
                                                   ratified_at=datetime( 2026, 1, 3 ), domain="swe", category="testing" )
    session = MagicMock()
    session.__enter__.return_value = MagicMock()
    session.__exit__.return_value  = False

    with patch.object( dp, "get_db", return_value=session ), \
         patch.object( dp, "ProxyDecisionRepository", return_value=repo ), \
         patch.object( dp, "TrustStateRepository", return_value=trust ):
        response = asyncio.run( dp.ratify_decision( decision_id=UUID, approved=approved, feedback="", user_email=EMAIL, audit_identity=EMAIL ) )
    return response, trust, repo


@pytest.mark.parametrize( "raw, neither_switch", [
    ( "yes", True ), ( "no", True ), ( "yes [comment: but x]", False ), ( "neither", False ),
] )
def test_an_answer_counted_live_is_not_counted_again_at_ratification( raw, neither_switch ):
    row, live_counts = _gated_row( raw, neither_switch=neither_switch )
    assert live_counts == 1, "the live gate must have counted this one, or the case proves nothing"

    response, trust, repo = _ratify( row[ "data_origin" ], row[ "metadata_json" ] )

    trust.update_after_ratification.assert_not_called()
    repo.ratify.assert_called_once()                       # the ruling itself is still recorded on the row
    assert response[ "trust_counted" ] is False
    assert response[ "trust_skip_reason" ] == "counted when answered"


@pytest.mark.parametrize( "raw, source, neither_switch", [
    ( "yes", "default", True ), ( "neither", "human", True ), ( "yes [comment: but x]", "human", True ),
] )
def test_an_answer_the_live_gate_did_not_count_still_counts_at_ratification( raw, source, neither_switch ):
    row, live_counts = _gated_row( raw, source=source, neither_switch=neither_switch )
    assert live_counts == 0

    response, trust, _ = _ratify( row[ "data_origin" ], row[ "metadata_json" ] )

    trust.update_after_ratification.assert_called_once()
    assert response[ "trust_counted" ] is True and response[ "trust_skip_reason" ] is None


@pytest.mark.parametrize( "origin", [ "synthetic_generated", "synthetic_seed" ] )
@pytest.mark.parametrize( "approved", [ True, False ] )
def test_a_practice_row_never_moves_the_trust_counters( origin, approved ):
    response, trust, repo = _ratify( origin, { "dry_run": True, "job_id": "swe-1" }, approved=approved )

    trust.update_after_ratification.assert_not_called()
    repo.ratify.assert_called_once()
    assert response[ "trust_counted" ] is False
    assert response[ "trust_skip_reason" ] == "practice row"


@pytest.mark.parametrize( "origin, metadata, expected", [
    ( "organic",   None,                                                  None ),
    ( None,        None,                                                  None ),
    ( "proxy",     { "user_answer": None, "answer_source": "proxy" },     None ),
    ( "organic",   { "job_id": "j" },                                     None ),
    # a row written before the answer source was stored: every answer was counted then
    ( "organic",   { "job_id": "j", "user_answer": False },               "counted when answered" ),
    ( "uncarded",  { "user_answer": True, "answer_source": "human" },     "counted when answered" ),
    ( "synthetic_generated", { "user_answer": True },                     "practice row" ),
] )
def test_the_skip_reason_for_each_row_shape( origin, metadata, expected ):
    assert ratification_skip_reason( origin, metadata ) == expected
