"""
The assembled app starts the approved-job timed start pass, and cancels it at shutdown.

`test_approved_job_start_pass.py` and the loop's own tests prove the pass and its loop work. None of
them import the lifespan. So they stay green if the line that starts the loop is deleted, and then a
card's default of yes starts nothing. This file reads the compiled code of the real `lifespan` and its
step. So only a reference the interpreter would run counts.
The reading helpers and the positive and negative controls are the orphan-sweeper wiring test's.
"""
import os

os.environ.setdefault( "JWT_SECRET_KEY", "test-only-approved-job-start-wiring-guard" )

import pytest

from tests.unit.test_the_real_app_wires_the_orphan_sweeper_without_arming_it import _consts_reachable_from, _names_reachable_from


@pytest.fixture( scope="module" )
def names():
    import lupin_app.main as main_module
    from lupin_app import lifespan_steps
    lifespan = getattr( main_module.lifespan, "__wrapped__", main_module.lifespan )
    found    = _names_reachable_from( lifespan.__code__ )
    for name in sorted( found ):
        step = getattr( lifespan_steps, name, None )
        if step is not None and hasattr( step, "__code__" ): found |= _names_reachable_from( step.__code__ )
    return found


def test_the_lifespan_starts_the_pass_through_its_gate_and_hands_it_the_loop( names ):
    assert { "start_approved_job_start_task", "approved_job_start_loop" } <= names


def test_the_lifespan_cancels_the_task_at_shutdown():
    # The cancel call's log tag is a constant only that call passes, so deleting the call removes it.
    import lupin_app.main as main_module
    lifespan = getattr( main_module.lifespan, "__wrapped__", main_module.lifespan )
    assert { "APPROVED-JOBS", "timed start pass" } <= _consts_reachable_from( lifespan.__code__ )
    assert "approved_job_start_task" in _names_reachable_from( lifespan.__code__ )


def test_the_same_reading_finds_a_known_loop_and_not_an_invented_one( names ):
    assert "notification_expiry_sweep_loop" in names
    assert "a_loop_that_was_never_written" not in names
