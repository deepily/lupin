"""
Unit tests of the shared boot sequence of the run harness's two server checks.

The ports are recorders, so each test reads the order the sequence called them in.
"""
import types

import pytest

from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import boot_run

SPEC = { "run_id" : "r1", "arm" : arms.ARM_EVERYTHING, "model_id" : "m", "server_commit" : "c" * 40, "test_ids" : ( "t1", "t2" ) }


class Recorder:
    """The three ports, writing each call to one list; a name in `fail` raises when called."""

    def __init__( self, fail=() ):
        self.calls, self.fail = [], set( fail )
        self.worktree   = types.SimpleNamespace( create=self.make( "create", "/tree" ), remove=self.make( "remove" ) )
        self.server     = types.SimpleNamespace( start=self.make( "start", { "url" : "u" } ), seed=self.make( "seed" ), stop=self.make( "stop" ) )
        self.boot_tests = types.SimpleNamespace( run=self.make( "tests", { "results" : { "t1" : True, "t2" : False } } ) )

    def make( self, name, answer=None ):
        def port( *args ):
            self.calls.append( name )
            if name in self.fail: raise RuntimeError( f"{name} broke" )
            return answer
        return port


def test_the_sequence_runs_in_order_with_each_hook_in_its_place_and_returns_what_they_gave():
    ports = Recorder()
    hooks = { "check_tree" : lambda path, config: ports.calls.append( f"check_tree {path}" if isinstance( config, dict ) else "bad config" ),
              "check_server" : lambda handle: ports.calls.append( "check_server" ) or "checked",
              "sample_seeded" : lambda handle: ports.calls.append( "sample" ) or "sampled" }
    out   = boot_run.boot_and_test( SPEC, ports, **hooks )
    assert ports.calls == [ "create", "check_tree /tree", "start", "check_server", "seed", "sample", "tests", "stop", "remove" ]
    assert out == { "handle" : { "url" : "u" }, "outcome" : { "results" : { "t1" : True, "t2" : False } }, "checked" : "checked", "sampled" : "sampled" }


def test_without_hooks_it_only_starts_seeds_tests_and_cleans_up():
    ports = Recorder()
    out   = boot_run.boot_and_test( SPEC, ports )
    assert ports.calls == [ "create", "start", "seed", "tests", "stop", "remove" ] and out[ "checked" ] is None and out[ "sampled" ] is None


@pytest.mark.parametrize( "broken, expected", [
    ( "tests",   [ "create", "start", "seed", "tests", "stop", "remove" ] ),
    ( "seed",    [ "create", "start", "seed", "stop", "remove" ] ),
    ( "start",   [ "create", "start", "remove" ] ),
    ( "stop",    [ "create", "start", "seed", "tests", "stop", "remove" ] ),
] )
def test_a_port_that_raises_still_stops_the_server_and_removes_the_tree( broken, expected ):
    ports = Recorder( fail=[ broken ] )
    with pytest.raises( RuntimeError, match=f"{broken} broke" ): boot_run.boot_and_test( SPEC, ports )
    assert ports.calls == expected


def test_a_hook_that_raises_stops_the_server_and_removes_the_tree_and_a_tree_hook_stops_before_any_server():
    ports = Recorder()
    def refuse_server( handle ): raise ValueError( "not own" )
    with pytest.raises( ValueError, match="not own" ): boot_run.boot_and_test( SPEC, ports, check_server=refuse_server )
    assert ports.calls == [ "create", "start", "stop", "remove" ]
    ports = Recorder()
    def refuse_tree( path, config ): raise ValueError( "not host" )
    with pytest.raises( ValueError, match="not host" ): boot_run.boot_and_test( SPEC, ports, check_tree=refuse_tree )
    assert ports.calls == [ "create", "remove" ]
