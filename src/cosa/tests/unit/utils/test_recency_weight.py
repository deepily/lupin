"""
Unit tests for the shared half-life weight.

The literals are worked out by hand from the formula exp( -0.693 * age / half_life ).
"""
import pytest

from cosa.utils.recency_weight import recency_weight

DAY = 86400


@pytest.mark.parametrize( "age_days, half_life, expected", [
    ( 0,  14, 1.0 ),
    ( 14, 14, 0.500074 ),        # exp( -0.693 )
    ( 28, 14, 0.250074 ),        # exp( -1.386 )
    ( 7,  14, 0.707159 ),        # exp( -0.3465 )
    ( 14, 28, 0.707159 ),        # a longer half-life ages slower
] )
def test_the_weight_at_fixed_ages_matches_the_formula( age_days, half_life, expected ):
    assert recency_weight( age_days * DAY, half_life ) == pytest.approx( expected, abs=1e-5 )


def test_the_weight_falls_with_age_and_never_exceeds_one():
    weights = [ recency_weight( days * DAY, 14 ) for days in ( 0, 1, 10, 100 ) ]
    assert weights == sorted( weights, reverse=True ) and weights[ 0 ] == 1.0 and weights[ -1 ] < 0.01


@pytest.mark.parametrize( "half_life", [ 0, -3 ] )
def test_a_half_life_that_is_not_positive_is_refused( half_life ):
    with pytest.raises( ValueError, match="half_life_days must be positive" ):
        recency_weight( DAY, half_life )
