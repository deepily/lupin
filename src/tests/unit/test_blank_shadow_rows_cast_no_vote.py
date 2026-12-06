#!/usr/bin/env python3
"""
Unit tests: blank shadow and deferred rows cast no vote in the yes/no reader.

A blank row used to cast a "no" vote in PredictionEngine._predict_yes_no.
All mocked, with no database and no server.
"""

from unittest.mock import MagicMock

import pytest

from cosa.agents.prediction_engine.blank_case import is_blank_case
from cosa.agents.prediction_engine.prediction_engine import PredictionEngine


def _engine( cases ):
    """PredictionEngine whose embedding store returns `cases`."""
    engine = PredictionEngine( debug=False )
    engine._embedding_store = MagicMock()
    engine._embedding_store.find_similar.return_value = cases
    return engine


class TestIsBlankCase:
    @pytest.mark.parametrize( "record, expected", [
        ( { "ratification_state": "shadow", "decision_value": "yes" }, True  ),
        ( { "ratification_state": " Shadow ", "decision_value": "yes" }, True ),
        ( { "decision_value": "" },                                      True  ),
        ( { "decision_value": "   " },                                   True  ),
        ( { "decision_value": None },                                    True  ),
        ( {},                                                            True  ),
        ( { "ratification_state": None, "decision_value": "yes" },       False ),
        ( { "ratification_state": "approved", "decision_value": "no" },  False ),
    ] )
    def test_blank_predicate( self, record, expected ):
        assert is_blank_case( record ) is expected


class TestYesNoSkipsBlankRows:
    def test_blank_rows_cast_no_no_vote( self ):
        """Three blank rows used to out-vote one yes by 3 to 1 for "no"."""
        cases = [ ( 90.0, { "decision_value": "", "ratification_state": "shadow" } ) for _ in range( 3 ) ]
        cases.append( ( 80.0, { "decision_value": "yes" } ) )
        result = _engine( cases )._predict_yes_no( "q", "c", [ 0.1 ] )

        assert result.predicted_value == "yes"
        assert result.metadata[ "votes" ] == { "yes": 1.0 }
        assert result.similar_case_count == 1
        assert result.metadata[ "max_similarity" ] == 0.8

    def test_all_blank_rows_give_cold_start( self ):
        cases  = [ ( 90.0, { "decision_value": "", "ratification_state": "shadow" } ) ]
        result = _engine( cases )._predict_yes_no( "q", "c", [ 0.1 ] )

        assert result.predicted_value is None
        assert result.similar_case_count == 0
        assert result.metadata[ "reason" ] == "no_similar_cases"
