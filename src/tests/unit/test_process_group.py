"""
Tests of cosa.utils.process_group, the shared stop for a process that leads its own group.

The group signal and the group lookup are injected, so no real signal is sent. One test starts a real
`sleep` in its own session and stops it, so the default os functions are exercised once.
"""
import signal
import subprocess
import sys

import pytest

from cosa.utils import process_group as pg


class FakeProc:
    """A process that exits on the first wait, or never, recording the direct terminate and kill."""

    def __init__( self, wait_times_out=False ):
        """Ensures: holds how waiting behaves and an empty record of direct signals."""
        self.pid, self.wait_times_out, self.direct, self.waits = 4242, wait_times_out, [], []

    def wait( self, timeout ):
        """Ensures: records the timeout, then returns or times out as told."""
        self.waits.append( timeout )
        if self.wait_times_out: raise subprocess.TimeoutExpired( "p", timeout )
        return 0

    def terminate( self ):
        """Ensures: records a direct SIGTERM."""
        self.direct.append( "terminate" )

    def kill( self ):
        """Ensures: records a direct SIGKILL."""
        self.direct.append( "kill" )


def recorder( kills, fail_on=None, error=ProcessLookupError ):
    """Ensures: a killpg stand-in recording ( group, signal ), raising error on fail_on."""
    def killpg( group, sig ):
        if sig == fail_on or fail_on == "all": raise error()
        kills.append( ( group, sig ) )
    return killpg


def test_a_group_that_exits_on_sigterm_gets_nothing_more():
    kills, proc = [], FakeProc()
    pg.stop_process_group( proc, killpg=recorder( kills ), getpgid=lambda pid: pid + 1 )
    assert kills == [ ( 4243, signal.SIGTERM ) ] and proc.waits == [ pg.DEFAULT_GRACE_SECONDS ] and proc.direct == []


def test_a_group_that_will_not_die_gets_sigkill_after_the_grace_period():
    kills, proc = [], FakeProc( wait_times_out=True )
    pg.stop_process_group( proc, grace_seconds=3, killpg=recorder( kills ), getpgid=lambda pid: pid )
    assert kills == [ ( 4242, signal.SIGTERM ), ( 4242, signal.SIGKILL ) ] and proc.waits == [ 3, 3 ]


@pytest.mark.parametrize( "error", [ ProcessLookupError, PermissionError, AttributeError ] )
def test_a_group_that_cannot_be_signalled_falls_back_to_the_process_itself( error ):
    proc = FakeProc( wait_times_out=True )
    pg.stop_process_group( proc, killpg=recorder( [], fail_on="all", error=error ), getpgid=lambda pid: pid )
    assert proc.direct == [ "terminate", "kill" ]


def test_a_group_lookup_that_fails_falls_back_to_the_process_itself():
    def gone( pid ): raise ProcessLookupError()
    proc = FakeProc()
    pg.stop_process_group( proc, killpg=recorder( [] ), getpgid=gone )
    assert proc.direct == [ "terminate" ]


def test_a_fallback_that_finds_the_process_gone_is_not_an_error():
    class Gone( FakeProc ):
        """A process already reaped: the direct signals raise."""
        def terminate( self ): raise ProcessLookupError()
        def kill( self ): raise ProcessLookupError()
    pg.stop_process_group( Gone( wait_times_out=True ), killpg=recorder( [], fail_on="all" ), getpgid=lambda pid: pid )


def test_the_group_dying_between_the_two_signals_is_not_an_error():
    kills, proc = [], FakeProc( wait_times_out=True )
    pg.stop_process_group( proc, killpg=recorder( kills, fail_on=signal.SIGKILL ), getpgid=lambda pid: pid )
    assert kills == [ ( 4242, signal.SIGTERM ) ] and proc.direct == [ "kill" ]


def test_the_defaults_stop_a_real_process_group():
    proc = subprocess.Popen( [ sys.executable, "-c", "import time; time.sleep( 60 )" ], start_new_session=True )
    pg.stop_process_group( proc, grace_seconds=5 )
    assert proc.returncode == -signal.SIGTERM
