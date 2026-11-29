"""
The decision proxy's neither fix: a neither answer is no ruling.

Covers the switch, the pure agreement and re-frame functions, and the gated confirmation with the switch on and off.
It also covers the stored events and the replay of the 43 rows of 5 Nov 2026.
Those rows are a mocked orchestrator run, not Rick's answers; the replay measures the code's handling of them.
Nothing here reaches a database or a notification: the boundaries are patched.
"""
import asyncio
import importlib.util
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cosa.agents.decision_proxy import agreement as ag
from cosa.agents.decision_proxy import config as proxy_config
from cosa.agents.swe_team.config import SweTeamConfig
from cosa.agents.swe_team.orchestrator import SweTeamOrchestrator
from cosa.agents.utils.agent_notification_dispatcher import ConfirmationAnswer

ROOT    = os.environ[ "LUPIN_ROOT" ]
FIXTURE = f"{ROOT}/src/tests/unit/fixtures/proxy_decisions_2026_11_05_mocked_orchestrator.json"
SWITCH  = "cosa.agents.swe_team.orchestrator.neither_is_no_ruling_enabled"


# --------------------------------------------------------------------------- the pure functions
def test_forecast_agreement_of_no_ruling_is_none_whatever_the_forecast():
    assert [ ag.forecast_agreement( v, None ) for v in ( "approved", "requires_review", None, "rejected" ) ] == [ None ] * 4


@pytest.mark.parametrize( "forecast, answer, expected", [
    ( "approved", True, True ), ( "approved", False, False ), ( "rejected", False, True ),
    ( "rejected", True, False ), ( None, False, True ), ( None, True, False ),
    ( "requires_review", True, True ), ( "requires_review", False, True ),
] )
def test_forecast_agreement_for_a_plain_answer_is_unchanged( forecast, answer, expected ):
    assert ag.forecast_agreement( forecast, answer ) is expected


def test_the_re_frame_bar_blocks_one_ask_above_and_not_one_below():
    below = [ "neither" ] * 2 + [ "yes" ] * 18         # 2 of 20: exactly the 1-in-10 bar
    above = [ "neither" ] * 3 + [ "yes" ] * 17         # 3 of 20: one ask above
    assert ag.reframe_rate( below ) == 0.1 and ag.reframe_blocks_promotion( below ) is False
    assert ag.reframe_rate( above ) == 0.15 and ag.reframe_blocks_promotion( above ) is True
    one_under = [ "neither" ] + [ "yes" ] * 19         # 1 of 20: one ask below
    assert ag.reframe_blocks_promotion( one_under ) is False


def test_the_re_frame_rate_counts_only_the_last_twenty_asks_and_an_empty_list_is_zero():
    assert ag.reframe_rate( [ "neither" ] * 5 + [ "yes" ] * 20 ) == 0.0
    assert ag.reframe_rate( [] ) == 0.0


# --------------------------------------------------------------------------- the switch
def test_the_code_default_is_off_and_the_shipped_value_is_on_with_an_explainer():
    # Rick turned the switch on and renamed the key, 24 Nov 2026; the code default stays off for an unreadable INI
    assert proxy_config.DEFAULT_NEITHER_IS_NO_RULING is False
    key  = proxy_config.NEITHER_IS_NO_RULING_KEY
    assert key == "decision proxy neither means reframe enabled"
    ini  = [ l for l in open( f"{ROOT}/src/conf/lupin-app.ini" ) if l.startswith( key ) ]
    expl = [ l for l in open( f"{ROOT}/src/conf/lupin-app-splainer.ini" ) if l.startswith( key ) ]
    assert len( ini ) == 1 and ini[ 0 ].split( "=" )[ 1 ].strip() == "true" and len( expl ) == 1
    stale = [ l for l in open( f"{ROOT}/src/conf/lupin-app.ini" ) if l.startswith( "decision proxy neither is no ruling enabled" ) ]
    assert stale == [], "the old key name is retired"


@pytest.mark.parametrize( "value", [ True, False ] )
def test_the_switch_reads_the_ini_value( value ):
    manager = MagicMock()
    manager.return_value.get.return_value = value
    with patch( "cosa.config.configuration_manager.ConfigurationManager", manager ):
        assert proxy_config.neither_is_no_ruling_enabled() is value
    assert manager.return_value.get.call_args.args[ 0 ] == proxy_config.NEITHER_IS_NO_RULING_KEY


def test_an_unreadable_config_reads_off_and_prints_a_line( capsys ):
    with patch( "cosa.config.configuration_manager.ConfigurationManager", side_effect=RuntimeError( "no config" ) ):
        assert proxy_config.neither_is_no_ruling_enabled() is False
    assert "neither-is-no-ruling switch unreadable" in capsys.readouterr().out


# --------------------------------------------------------------------------- the gated confirmation
def _orch( action="shadow", value="approved", category="testing" ):
    orch  = SweTeamOrchestrator( task_description="t", config=SweTeamConfig( trust_mode="disabled" ), job_id="swe-1" )
    proxy = MagicMock()
    proxy.trust_mode  = "shadow"
    proxy.trust_tracker.trust_model = "count"
    proxy.evaluate.return_value = SimpleNamespace( action=action, value=value, category=category, confidence=0.9, trust_level=1, reason="r" )
    orch.proxy = proxy
    orch._ask_before_act = True
    orch._persist_trust_feedback    = MagicMock()
    orch._emit_proxy_summary_notification = MagicMock()
    return orch, proxy


STAMP = { "user_id": "u-1", "account_email": "rick@example.com", "method": "jwt" }


def _io( raw ):
    from cosa.utils.notification_utils import extract_qualifier_comment
    stance, comment = extract_qualifier_comment( raw )
    io = MagicMock()
    io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( stance, comment, raw, source="human", answered_by=STAMP ) )
    io.ask_confirmation        = AsyncMock( return_value=raw.lower().strip().startswith( "yes" ) )
    return io


def _ask( orch, io, switch ):
    with patch( SWITCH, return_value=switch ), patch( "cosa.agents.swe_team.orchestrator.write_proxy_decision" ) as write:
        result = asyncio.run( orch._gated_confirmation( "Proceed?", "lead", "no", 60, None, io ) )
    return result, write


def _real_strategy( category="general" ):
    """Build a real strategy over a real tracker: level 2 after 4 successes, level 3 after 7."""
    from cosa.agents.decision_proxy.trust_tracker import TrustTracker
    from cosa.agents.swe_team.proxy.engineering_strategy import EngineeringStrategy
    tracker = TrustTracker( l2_threshold=3, l3_threshold=6, l4_threshold=9, l5_threshold=12 )
    return EngineeringStrategy( trust_tracker=tracker, trust_mode="active", cap_levels={ category: 5 } )


def _succeed( strategy, times, category="general" ):
    for _ in range( times ): strategy.trust_tracker.record_decision( category, success=True )


def _rise_while_asking( neithers ):
    """Reach level 2, record 20 asks with some neithers, then earn level 3."""
    strategy = _real_strategy()
    _succeed( strategy, 4 )
    assert strategy.get_trust_level( "general" ) == 2
    for stance in [ "neither" ] * neithers + [ "yes" ] * ( 20 - neithers ): strategy.note_stance( "general", stance )
    _succeed( strategy, 3 )
    return strategy


def test_promotion_is_blocked_one_ask_above_the_bar_and_allowed_at_it():
    above = _rise_while_asking( 3 )          # 3 of 20 asks: over 1 in 10
    at    = _rise_while_asking( 2 )          # 2 of 20 asks: exactly 1 in 10
    assert above.trust_tracker.get_level( "general" ) == 3 and above.get_trust_level( "general" ) == 2 and above.reframe_blocked( "general" ) is True
    assert at.trust_tracker.get_level( "general" ) == 3 and at.get_trust_level( "general" ) == 3 and at.reframe_blocked( "general" ) is False


def test_the_block_reaches_the_gate_through_evaluate():
    blocked = _rise_while_asking( 3 )
    free    = _rise_while_asking( 2 )
    assert blocked.evaluate( "Proceed?" ).trust_level == 2
    assert free.evaluate( "Proceed?" ).trust_level == 3


def test_the_block_lifts_once_the_rate_falls_to_the_bar_and_never_touches_the_counters():
    strategy = _rise_while_asking( 3 )
    before   = strategy.trust_tracker.get_stats()
    assert strategy.reframe_blocked( "general" ) is True
    strategy.note_stance( "general", "yes" )         # the oldest neither leaves the window: 2 of 20
    assert strategy.reframe_blocked( "general" ) is False and strategy.get_trust_level( "general" ) == 3
    assert strategy.trust_tracker.get_stats() == before


def test_a_blocked_category_can_still_be_demoted_and_other_categories_are_free():
    strategy = _rise_while_asking( 3 )
    assert strategy.get_trust_level( "testing" ) == strategy.trust_tracker.get_level( "testing" )
    assert strategy.trust_tracker.get_level( "general" ) == 3
    strategy.trust_tracker.demote_category( "general", levels=1 )
    after = strategy.trust_tracker.get_level( "general" )
    assert after < 3 and strategy.get_trust_level( "general" ) == after


def test_a_category_with_no_stance_gets_exactly_the_trackers_level():
    strategy = _real_strategy()
    _succeed( strategy, 7 )
    assert strategy.get_trust_level( "general" ) == strategy.trust_tracker.get_level( "general" ) == 3


def test_the_stance_history_keeps_only_the_last_twenty():
    strategy = _real_strategy()
    for i in range( 25 ): strategy.note_stance( "general", "yes" if i < 24 else "neither" )
    assert strategy._stance_history[ "general" ] == [ "yes" ] * 19 + [ "neither" ]


# --------------------------------------------------------------------------- the replay
def _replay():
    """
    Replay the 43 rows of 5 Nov 2026, the output of a mocked orchestrator run.

    The stored rows keep only a bool, so a stored False is either a no or a neither.
    The replay reports the lower bound (none is a neither) and the upper bound (all are).
    The bools are a test double's answers, so no figure here is Rick's neither rate.
    """
    rows   = json.load( open( FIXTURE ) )
    asked  = [ r for r in rows if r[ "user_answer" ] is not None ]
    report = {}
    for category in sorted( { r[ "category" ] for r in asked } ):
        mine    = [ r for r in asked if r[ "category" ] == category ]
        stances = [ "yes" if r[ "user_answer" ] else "neither" for r in mine ]
        changed = sum( 1 for r in mine if not r[ "user_answer" ] and ag.forecast_agreement( r[ "decision_value" ], False ) is not None )
        report[ category ] = {
            "asks"               : len( mine ),
            "neither_recorded"   : 0,
            "neither_upper"      : stances.count( "neither" ),
            "changed_upper"      : changed,
            "reframe_rate_upper" : ag.reframe_rate( stances ),
        }
    return rows, report


def test_the_replay_fixture_is_the_43_mocked_orchestrator_rows_of_5_nov():
    rows, _ = _replay()
    assert len( rows ) == 43
    assert { r[ "created_at" ][ :10 ] for r in rows } == { "2026-11-05" }
    assert sum( 1 for r in rows if r[ "user_answer" ] is None ) == 1      # the one auto-approved act row


def test_the_replay_reports_the_three_figures_per_category_and_pins_the_changed_agreements():
    _, report = _replay()
    # Measured 23 Nov 2026 on a mocked orchestrator's rows, not on Rick's answers. neither_recorded is 0 because the stored rows keep only a bool; the upper bound treats every stored False as a neither.
    assert report == {
        "general" : { "asks": 40, "neither_recorded": 0, "neither_upper": 8, "changed_upper": 8, "reframe_rate_upper": 0.1 },
        "testing" : { "asks": 2,  "neither_recorded": 0, "neither_upper": 1, "changed_upper": 1, "reframe_rate_upper": 0.5 },
    }
    assert sum( c[ "changed_upper" ] for c in report.values() ) == 9


# --------------------------------------------------------------------------- the capture script
def _script():
    spec   = importlib.util.spec_from_file_location( "capture_proxy_decisions_fixture", f"{ROOT}/src/scripts/capture_proxy_decisions_fixture.py" )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    return module


def test_the_capture_script_reads_read_only_and_maps_a_row():
    from datetime import datetime, timezone
    row     = SimpleNamespace( category="general", action="shadow", decision_value=None, rule_agreement=None,
                               metadata_json={ "user_answer": False }, question="q?", created_at=datetime( 2026, 11, 5, tzinfo=timezone.utc ) )
    session = MagicMock()
    session.execute.return_value.fetchall.return_value = [ row ]
    with patch( "cosa.rest.db.database.get_db" ) as get_db:
        get_db.return_value.__enter__.return_value = session
        rows = _script().capture( "2026-11-05" )
    assert str( session.execute.call_args_list[ 0 ].args[ 0 ] ) == "SET TRANSACTION READ ONLY"
    assert rows == [ { "category": "general", "action": "shadow", "decision_value": None, "rule_agreement": None,
                       "user_answer": False, "question": "q?", "created_at": "2026-11-05T00:00:00+00:00" } ]


def test_the_capture_script_reads_a_row_with_no_metadata_as_unanswered():
    from datetime import datetime, timezone
    row     = SimpleNamespace( category="c", action="act", decision_value="approved", rule_agreement=None,
                               metadata_json=None, question="q", created_at=datetime( 2026, 11, 5, tzinfo=timezone.utc ) )
    session = MagicMock()
    session.execute.return_value.fetchall.return_value = [ row ]
    with patch( "cosa.rest.db.database.get_db" ) as get_db:
        get_db.return_value.__enter__.return_value = session
        assert _script().capture( "2026-11-05" )[ 0 ][ "user_answer" ] is None


def test_the_capture_script_main_prints_the_rows_as_json( capsys ):
    script = _script()
    with patch.object( script, "capture", return_value=[ { "a": 1 } ] ):
        assert script.main( [ "--day", "2026-11-05" ] ) == 0
    assert json.loads( capsys.readouterr().out ) == [ { "a": 1 } ]


def _io_from( source, raw="neither", stamp=None ):
    io = MagicMock()
    io.ask_confirmation_answer = AsyncMock( return_value=ConfirmationAnswer( "neither" if raw == "neither" else raw, None, raw, source=source, answered_by=stamp ) )
    return io
