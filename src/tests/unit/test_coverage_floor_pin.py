"""
The coverage gate's floor is 100, the mandate's number.

At a floor of 97 the gate passed a run that missed 73 lines, so it could not report a gap.
"""
import os
import tomllib

from coverage.results import should_fail_under


def _report_settings():
    with open( os.path.join( os.environ[ "LUPIN_ROOT" ], "pyproject.toml" ), "rb" ) as f:
        return tomllib.load( f )[ "tool" ][ "coverage" ][ "report" ]


def test_the_coverage_floor_is_exactly_100():
    """The shipped floor is 100."""
    assert _report_settings()[ "fail_under" ] == 100


def test_at_the_shipped_floor_the_smallest_shown_shortfall_fails():
    """At the shipped floor, coverage's own rule fails 99.99 and passes 100."""
    floor = _report_settings()[ "fail_under" ]

    assert should_fail_under( 99.99, floor, 2 ) is True
    assert should_fail_under( 99.99999, floor, 2 ) is True
    assert should_fail_under( 100.0, floor, 2 ) is False
