"""
Fixtures shared by every test of the test-suite job in this folder.
"""

import pytest

from cosa.agents.test_suite.job import TestSuiteJob


@pytest.fixture( autouse=True )
def no_between_suites_reset( monkeypatch ):
    """
    Replace the database reset the job runs between two suites with a recorder.

    In the :8000 container the engine names lupin_db_test, so the real reset reached that database.
    The unit database guard refused it, and the sweep stopped after its first suite.
    The reset itself is tested in src/tests/unit/test_test_suite_job.py with a stand-in engine.

    Ensures:
        - _reset_state_between_suites appends ( prev_suite, next_suite ) to the returned list and touches no database
    """
    calls = []
    monkeypatch.setattr( TestSuiteJob, "_reset_state_between_suites", lambda self, prev_suite, next_suite: calls.append( ( prev_suite, next_suite ) ) )
    return calls
