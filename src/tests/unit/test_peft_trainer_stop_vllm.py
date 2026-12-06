"""
Tests of PeftTrainer._stop_vllm_server, which stops vLLM through the shared group stop.

No server is started and no GPU is touched: the trainer is built without __init__, and the shared stop is replaced.
"""
import pytest

from cosa.training import peft_trainer as pt
from cosa.utils import process_group


def bare_trainer():
    """Ensures: a PeftTrainer holding only what the stop reads, with no model loaded."""
    trainer       = object.__new__( pt.PeftTrainer )
    trainer.debug = False
    return trainer


def test_the_trainer_uses_the_shared_group_stop():
    assert pt.stop_process_group is process_group.stop_process_group


def test_a_running_server_is_stopped_through_the_shared_group_stop( monkeypatch ):
    stopped = []
    monkeypatch.setattr( pt, "stop_process_group", stopped.append )
    process = object()
    assert bare_trainer()._stop_vllm_server( process ) is True and stopped == [ process ]


@pytest.mark.parametrize( "process", [ None ] )
def test_no_process_is_not_stopped_and_returns_false( monkeypatch, process ):
    monkeypatch.setattr( pt, "stop_process_group", lambda p: pytest.fail( "nothing to stop" ) )
    assert bare_trainer()._stop_vllm_server( process ) is False
