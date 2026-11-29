"""
The SWE proxy's three-way (yes, no, neither) forecast, in shadow.

Covers the switch and the pure three_way_agreement function.
Covers the shadow fields a gated confirmation writes on its decision row.
Pins that, with the switch off, the row and the live counters are exactly as before.
Nothing here reaches a database or a notification: the boundaries are patched.
"""
import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cosa.agents.decision_proxy import agreement as ag
from cosa.agents.decision_proxy import config as proxy_config
from cosa.agents.swe_team.config import SweTeamConfig
from cosa.agents.swe_team.orchestrator import SweTeamOrchestrator
from cosa.agents.utils.agent_notification_dispatcher import ConfirmationAnswer

ROOT          = os.environ[ "LUPIN_ROOT" ]
SHADOW_SWITCH = "cosa.agents.swe_team.orchestrator.neither_forecast_shadow_enabled"
NEITHER_SWITCH= "cosa.agents.swe_team.orchestrator.neither_is_no_ruling_enabled"
STAMP         = { "user_id": "u-1", "account_email": "rick@example.com", "method": "jwt" }
SHADOW_KEYS   = ( "three_way_forecast", "three_way_agreement", "full_answer_forecast", "full_answer_agreement", "live_agreement" )
FULL_READER   = "cosa.agents.decision_proxy.shadow_stances.full_answer_stance"
NO_BASELINE   = { "status": "no_baseline_row" }


# --------------------------------------------------------------------------- the pure function
@pytest.mark.parametrize( "forecast, answer, expected", [
    ( "yes", "yes", True ), ( "no", "no", True ), ( "neither", "neither", True ),
    ( "yes", "no", False ), ( "no", "neither", False ), ( "neither", "yes", False ),
    ( None, "yes", None ), ( "yes", None, None ), ( None, None, None ),
    ( "approved", "yes", None ), ( "yes", "maybe", None ),
] )
def test_three_way_agreement_scores_the_stance_and_abstains_on_anything_else( forecast, answer, expected ):
    assert ag.three_way_agreement( forecast, answer ) is expected


def test_three_way_agreement_leaves_forecast_agreement_alone():
    assert ag.forecast_agreement( "approved", None ) is None
    assert ag.forecast_agreement( "approved", True ) is True


# --------------------------------------------------------------------------- the switch
def test_the_switch_is_off_by_default_and_shipped_on_with_an_explainer():
    # The code default stays off; the INI ships it on since Mr. Radio's go on 25 Nov 2026 (shadow only).
    assert proxy_config.DEFAULT_NEITHER_FORECAST_SHADOW is False
    key  = proxy_config.NEITHER_FORECAST_SHADOW_KEY
    assert key == "decision proxy neither forecast shadow enabled"
    ini  = [ l for l in open( f"{ROOT}/src/conf/lupin-app.ini" ) if l.startswith( key ) ]
    expl = [ l for l in open( f"{ROOT}/src/conf/lupin-app-splainer.ini" ) if l.startswith( key ) ]
    assert len( ini ) == 1 and ini[ 0 ].split( "=" )[ 1 ].strip() == "true" and len( expl ) == 1


@pytest.mark.parametrize( "value", [ True, False ] )
def test_the_switch_reads_the_ini_value( value ):
    manager = MagicMock()
    manager.return_value.get.return_value = value
    with patch( "cosa.config.configuration_manager.ConfigurationManager", manager ):
        assert proxy_config.neither_forecast_shadow_enabled() is value
    assert manager.return_value.get.call_args.args[ 0 ] == proxy_config.NEITHER_FORECAST_SHADOW_KEY


def test_an_unreadable_config_reads_off_and_prints_a_line( capsys ):
    with patch( "cosa.config.configuration_manager.ConfigurationManager", side_effect=RuntimeError( "no config" ) ):
        assert proxy_config.neither_forecast_shadow_enabled() is False
    assert "neither-forecast shadow switch unreadable" in capsys.readouterr().out


# --------------------------------------------------------------------------- the shadow fields
def _orch( value="approved", action="shadow" ):
    orch  = SweTeamOrchestrator( task_description="t", config=SweTeamConfig( trust_mode="disabled" ), job_id="swe-1" )
    proxy = MagicMock()
    proxy.trust_mode  = "shadow"
    proxy.trust_tracker.trust_model = "count"
    proxy.evaluate.return_value = SimpleNamespace( action=action, value=value, category="testing", confidence=0.9, trust_level=1, reason="r" )
    orch.proxy = proxy
    orch._ask_before_act = True
    orch._persist_trust_feedback          = MagicMock()
    orch._emit_proxy_summary_notification = MagicMock()
    return orch, proxy


def _io( raw, source="human" ):
    from cosa.utils.notification_utils import extract_qualifier_comment
    stance, comment = extract_qualifier_comment( raw )
    io = MagicMock()
    io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( stance, comment, raw, source=source, answered_by=STAMP ) )
    return io


def _repo( row ):
    """Patch the database boundary so get_by_notification_id answers with row."""
    repo = MagicMock()
    repo.return_value.get_by_notification_id.return_value = row
    return patch( "cosa.rest.db.database.get_db" ), patch( "cosa.rest.db.repositories.prediction_log_repository.PredictionLogRepository", repo ), repo


def _ask( orch, io, shadow, neither=False, row=None, notification_id="n-1", full=None ):
    db, repo_patch, repo = _repo( row )
    with patch( SHADOW_SWITCH, return_value=shadow ), patch( NEITHER_SWITCH, return_value=neither ), \
         patch( "cosa.agents.swe_team.orchestrator.take_last_ask_notification_id", side_effect=[ None, notification_id ] ), \
         patch( FULL_READER, return_value=NO_BASELINE if full is None else full ), \
         patch( "cosa.agents.swe_team.orchestrator.write_proxy_decision" ) as write, db, repo_patch:
        result = asyncio.run( orch._gated_confirmation( "Proceed?", "lead", "no", 60, None, io ) )
    return result, write, repo


def _metadata( write ):
    return write.call_args.kwargs[ "extra" ][ "metadata_json" ]


STANCE_NEITHER = SimpleNamespace( three_way_shadow={ "value": "neither", "confidence": 0.5, "probabilities": { "yes": 0.3, "no": 0.2, "neither": 0.5 }, "neighbours": 4 } )
STANCE_YES     = SimpleNamespace( three_way_shadow={ "value": "yes", "confidence": 0.6, "probabilities": { "yes": 0.6, "no": 0.2, "neither": 0.2 }, "neighbours": 4 } )


# --------------------------------------------------------------------------- the full-answer arm is a second source on the same row
FULL_NEITHER = { "value": "neither", "confidence": 0.6, "probabilities": { "yes": 0.2, "no": 0.2, "neither": 0.6 } }
FULL_YES     = { "value": "yes", "confidence": 0.7, "probabilities": { "yes": 0.7, "no": 0.2, "neither": 0.1 } }
