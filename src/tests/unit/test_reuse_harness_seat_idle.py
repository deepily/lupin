"""
The lockout and the installer change nothing while a build is running.

The scripts run against stub commands, over the folders of their own tests; no process is looked for. Venue: :7999 (unit).
"""
import re

import pytest

from lupin_mcp.reuse_harness import seat_wrapper

from lupin_mcp.reuse_harness import unit_start
from tests.unit.test_reuse_harness_seat_install import host
from tests.unit.test_reuse_harness_seat_lockout import ROOT, others, vm

IDLE = ROOT / "src/scripts/lib/reuse-seat-idle.sh"
CASES = [ ( { "STUB_SEAT_ALIVE" : "0" }, "a process of lupin-seat is alive" ), ( { "STUB_SEAT_ALIVE" : "2" }, "could not list the processes" ),
          ( { "STUB_HARNESS_ALIVE" : "0" }, "a harness program is running" ), ( { "STUB_HARNESS_ALIVE" : "3" }, "could not look for a harness program" ) ]


@pytest.mark.parametrize( "alive, said", CASES )
def test_the_lockout_closes_and_moves_nothing_while_something_runs( vm, alive, said ):
    before = others( vm.tmp / "secrets" )
    done   = vm( **alive )
    assert done.returncode == 3 and said in done.stderr
    assert others( vm.tmp / "secrets" ) == before and ( vm.tmp / "seat/rights-clone" ).exists() and not ( vm.tmp / "runs" ).exists()


@pytest.mark.parametrize( "alive, said", CASES )
def test_the_installer_installs_nothing_while_something_runs( host, alive, said ):
    done = host( "admin", **alive )
    assert done.returncode == 3 and said in done.stderr
    assert not ( host.tmp / "lib" ).exists() and not ( host.tmp / "sudoers" ).exists()


def test_the_pattern_finds_the_units_the_harness_starts():
    pattern = re.search( r"^HARNESS_PROGRAMS='(.+)'$", IDLE.read_text(), re.M ).group( 1 )
    said    = []

    def run( argv, **kwargs ):
        said.append( " ".join( argv ) )
        return type( "Done", (), { "returncode" : 0, "stdout" : "", "stderr" : "" } )()

    assert re.search( pattern, " ".join( unit_start.cleanup_words( "r1", "/x", "/x/h", "/x/s" ) ) )
    for module in ( "lupin_mcp.reuse_harness", "lupin_mcp.reuse_harness.start_reds" ): assert re.search( pattern, f"{seat_wrapper.PYTHON} -u -m {module} --repo-root /x" )
    assert not re.search( pattern, "sudo bash src/scripts/lib/reuse-seat-lockout.sh" )
