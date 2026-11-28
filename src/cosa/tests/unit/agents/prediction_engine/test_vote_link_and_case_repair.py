"""
Unit tests for the thumbs-vote link and for learning from an answer once, in time order.

The database is the forecast-ledger tests' in-memory fake and the case store is a list, so no test reaches a
real database or model. That holds on a red run too.
"""

import threading

import pytest

from cosa.agents.prediction_engine import config as cfg
from cosa.agents.prediction_engine.prediction_engine import PredictionEngine
from cosa.tests.unit.agents.prediction_engine.test_prediction_engine_forecast_ledger import _ND, _NID, _Provider, _result, rows

OWNER    = "owner-1"
ANSWERED = { "user_id": OWNER }


class _Cases:
    """A case store held in a list, answering the retrieval filters the engine passes."""

    def __init__( self ):
        self.rows, self.fail_next, self._write_lock = [], False, threading.RLock()

    def add_decision( self, **kwargs ):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError( "store down" )
        self.rows.append( kwargs )

    def exists( self, case_id ):
        return any( row[ "id" ] == case_id for row in self.rows )

    def update_ratification_state( self, case_id, state ):
        for row in self.rows:
            if row[ "id" ] == case_id: row[ "ratification_state" ] = state

    def find_similar( self, query_embedding, category=None, response_type=None, owner_user_id=None, answer_source=None, **_ ):
        wanted = { "category": category, "response_type": response_type, "owner_user_id": owner_user_id, "answer_source": answer_source }
        return [ ( 99.0, row ) for row in self.rows if all( v is None or row[ k ] == v for k, v in wanted.items() ) ]


@pytest.fixture
def cases():
    return _Cases()


@pytest.fixture
def engine( rows, cases ):
    PredictionEngine.reset()
    eng = PredictionEngine( debug=False )
    eng._embedding_provider = _Provider()
    eng._embedding_store    = cases
    yield eng
    PredictionEngine.reset()


def _ask( engine ):
    engine.record_forecast( _NID, _ND, prediction_result=_result() )


def _answer( engine, answer="yes" ):
    return engine.record_outcome_from_ledger( _NID, answer, answered_by=ANSWERED, answer_source="human" )


def _forecast( engine ):
    return engine._predict_yes_no( "Deploy?", "permission", [ 0.1, 0.2, 0.3 ], owner_user_id=OWNER )


# ---- time order ------------------------------------------------------------------

def test_a_late_answer_reaches_the_next_ask_after_it_arrives( engine, cases ):
    _ask( engine )
    assert _forecast( engine ).similar_case_count == 0
    _answer( engine )
    after = _forecast( engine )
    assert ( after.predicted_value, after.similar_case_count ) == ( "yes", 1 )


def test_processing_one_answer_again_gives_the_same_case_total( engine, cases ):
    engine.missing_case_repair_enabled = True
    _ask( engine )
    for _ in range( 3 ): _answer( engine )
    assert len( cases.rows ) == 1


_CARD  = { "questions": [ { "header": "Next", "options": [ { "label": "Ship" }, { "label": "Wait" } ] } ] }
_TYPED = [
    ( "multiple_choice", { "answers": { "Next": "Ship" } }, _CARD,
      lambda eng: eng._predict_multiple_choice( "Deploy?", "permission", [ 0.1, 0.2, 0.3 ], _CARD, owner_user_id=OWNER ) ),
    ( "open_ended", "ship it on Monday", None,
      lambda eng: eng._predict_open_ended( "Deploy?", "permission", [ 0.1, 0.2, 0.3 ], owner_user_id=OWNER ) ),
]


@pytest.mark.parametrize( "response_type, answer, options, forecast", _TYPED, ids=[ row[ 0 ] for row in _TYPED ] )
def test_a_late_typed_or_chosen_answer_reaches_the_next_ask( engine, cases, monkeypatch, response_type, answer, options, forecast ):
    monkeypatch.setattr( engine, "_get_llm_client", lambda: pytest.fail( "no model call expected" ) )
    engine.record_forecast( _NID, { **_ND, "response_type": response_type },
                            prediction_result=_result( response_type=response_type, predicted_value=None ) )
    before = forecast( engine )
    assert ( before.predicted_value, before.similar_case_count ) == ( None, 0 )
    assert engine.record_outcome_from_ledger( _NID, answer, answered_by=ANSWERED, response_options=options, answer_source="human" )
    after = forecast( engine )
    assert after.similar_case_count == 1
    assert after.predicted_value == answer


# ---- the lost case write ----------------------------------------------------------

def test_with_the_switch_off_a_lost_case_write_stays_lost( engine, cases ):
    _ask( engine )
    cases.fail_next = True
    _answer( engine )
    _answer( engine )
    assert cases.rows == []


def test_with_the_switch_on_the_same_answer_again_writes_the_missing_case( engine, cases ):
    engine.missing_case_repair_enabled = True
    _ask( engine )
    cases.fail_next = True
    _answer( engine )
    assert cases.rows == []
    _answer( engine )
    assert [ ( row[ "id" ], row[ "decision_value" ], row[ "owner_user_id" ], row[ "answer_source" ] ) for row in cases.rows ] == [ ( _NID, "yes", OWNER, "human" ) ]


def test_a_different_second_answer_repairs_nothing( engine, cases ):
    engine.missing_case_repair_enabled = True
    _ask( engine )
    cases.fail_next = True
    _answer( engine, "yes" )
    _answer( engine, "no" )
    assert cases.rows == []


def test_repair_does_nothing_with_no_store_or_no_row( engine, cases, monkeypatch ):
    engine.missing_case_repair_enabled = True
    engine._repair_missing_case( type( "R", (), { "get_by_notification_id": lambda self, n: None } )(), _NID, _result(), "yes", { "value": "yes" }, "yes_no", ANSWERED, "human" )
    _ask( engine )
    cases.fail_next = True
    _answer( engine )
    monkeypatch.setattr( engine, "_get_embedding_store", lambda: None )
    _answer( engine )
    assert cases.rows == []


# ---- the vote -------------------------------------------------------------------------

def _vote( engine, notification_id=_NID, vote="down" ):
    engine.record_hint_vote( notification_id, "Deploy?", "no", "client-category", "client_type", vote )


def _stored( cases ):
    return [ ( row[ "decision_value" ], row[ "category" ], row[ "response_type" ] ) for row in cases.rows ]


def test_with_the_switch_off_the_vote_keeps_what_the_client_sent( engine, cases ):
    _ask( engine )
    _vote( engine )
    assert _stored( cases ) == [ ( "no", "client-category", "client_type" ) ]


def test_with_the_switch_on_the_vote_judges_the_forecast_row( engine, cases ):
    engine.hint_vote_judged_from_ledger_enabled = True
    _ask( engine )
    _vote( engine )
    assert _stored( cases ) == [ ( "yes", "permission", "yes_no" ) ]
    assert cases.rows[ 0 ][ "id" ] == f"hintvote-{_NID}"


@pytest.mark.parametrize( "notification_id, forecast_value", [ ( _NID, None ), ( "not-a-uuid", "yes" ), ( "87654321-4321-8765-4321-876543218765", "yes" ) ] )
def test_with_no_forecast_to_judge_the_clients_fields_stand( engine, cases, notification_id, forecast_value ):
    engine.hint_vote_judged_from_ledger_enabled = True
    engine.record_forecast( _NID, _ND, prediction_result=_result( predicted_value=forecast_value ) )
    _vote( engine, notification_id )
    assert _stored( cases ) == [ ( "no", "client-category", "client_type" ) ]


@pytest.mark.parametrize( "judged", [ False, True ] )
def test_a_vote_stays_out_of_the_next_forecast( engine, cases, judged ):
    engine.hint_vote_judged_from_ledger_enabled = judged
    _ask( engine )
    engine.record_hint_vote( _NID, "Deploy?", "yes", "permission", "yes_no", "up" )
    assert [ ( row[ "answer_source" ], row[ "owner_user_id" ] ) for row in cases.rows ] == [ ( "hint_vote", None ) ]
    assert _forecast( engine ).similar_case_count == 0


# ---- the switches ------------------------------------------------------------------------

def test_both_switches_are_off_by_default( engine ):
    assert cfg.DEFAULT_HINT_VOTE_JUDGED_FROM_LEDGER_ENABLED is False and cfg.DEFAULT_MISSING_CASE_REPAIR_ENABLED is False
    assert engine.hint_vote_judged_from_ledger_enabled is False and engine.missing_case_repair_enabled is False


def test_both_switches_are_read_from_the_ini():
    class Cfg:
        def get( self, key, default=None, return_type=None ):
            table = { "prediction engine hint vote judged from ledger enabled": True, "prediction engine missing case repair enabled": True,
                      "prediction engine retrieval metric": "cosine" }
            return table.get( key, { "boolean": False, "int": 5, "float": 0.5 }.get( return_type, default ) )

    PredictionEngine.reset()
    eng = PredictionEngine( config_mgr=Cfg() )
    assert ( eng.hint_vote_judged_from_ledger_enabled, eng.missing_case_repair_enabled ) == ( True, True )
    PredictionEngine.reset()
