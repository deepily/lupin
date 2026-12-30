"""Unit tests of how a harness run meets its stop signals. Venue: :7999 (unit)."""
import os
import signal
import subprocess
import sys

import pytest

from lupin_mcp.reuse_harness import seat_wrapper
from lupin_mcp.reuse_harness import stopping

# A process that cleans up slowly, says when it can be signalled, and shows what a program it starts does with SIGTERM.
PROGRAM = '''
import signal, subprocess, sys, time
from lupin_mcp.reuse_harness import stopping
try:
    with stopping.stops_once():
        try:
            print( "ready", flush=True )
            time.sleep( 30 )
        finally:
            print( "cleaning", flush=True )
            sys.stdin.readline()
            child = subprocess.run( [ sys.executable, "-c", "import signal; print( signal.getsignal( signal.SIGTERM ) == signal.SIG_DFL )" ], capture_output=True, text=True )
            print( "cleaned", child.stdout.strip(), flush=True )
except KeyboardInterrupt as stop:
    print( "stopped by", stop )
'''


@pytest.mark.parametrize( "first, second", [ ( signal.SIGINT, signal.SIGTERM ), ( signal.SIGTERM, signal.SIGINT ), ( signal.SIGTERM, signal.SIGTERM ) ] )
def test_a_real_process_cleans_up_to_the_end_whatever_signals_follow_the_first( first, second ):
    child = subprocess.Popen( [ sys.executable, "-c", PROGRAM ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ )
    try:
        assert child.stdout.readline() == "ready\n"
        child.send_signal( first )
        assert child.stdout.readline() == "cleaning\n"
        child.send_signal( second )
        rest, _ = child.communicate( "go\n", timeout=30 )
    finally:
        child.kill()
        child.wait()
    assert rest == f"cleaned True\nstopped by {first.name}\n" and child.returncode == 0


def test_the_handlers_from_before_are_back_after_the_block():
    before = [ signal.getsignal( one ) for one in stopping.STOP_SIGNALS ]
    with stopping.stops_once(): assert [ signal.getsignal( one ) for one in stopping.STOP_SIGNALS ] != before
    assert [ signal.getsignal( one ) for one in stopping.STOP_SIGNALS ] == before


def test_the_run_id_pattern_of_the_script_is_the_seat_wrappers():
    root = os.environ.get( "LUPIN_ROOT", os.getcwd() )
    with open( os.path.join( root, "src", "scripts", "lib", "reuse-harness-vm.sh" ), encoding="utf-8" ) as f:
        assert f"=~ ^{seat_wrapper.RUN_ID.pattern}$ ]]" in f.read()
