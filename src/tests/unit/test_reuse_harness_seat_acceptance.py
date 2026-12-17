"""
Unit tests of the seat test port.

The seat's commits are a real git bundle made in a real repository, so fetching, verifying and the descent check run on real git.
The seat account itself is a stand-in that answers with bundles, a tar of built files and a junit report. Nothing runs sudo.
"""
import hashlib
import io
import os
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

from lupin_mcp.reuse_harness import acceptance
from lupin_mcp.reuse_harness import built_files
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import seat_acceptance
from lupin_mcp.reuse_harness.freeze import TEST_DIR
from lupin_mcp.reuse_harness.seat_client import NotBuilt
from lupin_mcp.reuse_harness.start_tree import NOTES_README
from lupin_mcp.reuse_harness.worktree import CLIENT_ROOT, START_REF

CLASS  = TEST_DIR.replace( "/", "." ) + ".test_x"
HANDLE = { "url" : "http://127.0.0.1:18267", "container" : "c", "db_name" : "d" }
REPORT = f'<testsuites><testsuite><testcase classname="{CLASS}" name="test_a"/><testcase classname="{CLASS}" name="test_b"><failure/></testcase></testsuite></testsuites>'.encode()
IDS    = [ f"{TEST_DIR}/test_x.py::test_a", f"{TEST_DIR}/test_x.py::test_b" ]


def git_in( root, *args, data=None ):
    """Run git in a test repository and return its output as bytes."""
    return subprocess.run( [ "git", "-C", str( root ), "-c", "user.name=t", "-c", "user.email=t@example.com", *args ], check=True, capture_output=True, input=data ).stdout


def text( root, *args ):
    """Return git's output as text."""
    return git_in( root, *args ).decode().strip()


def tar_of( members ):
    """Return a tar holding the given { name : text } regular files."""
    buffer = io.BytesIO()
    with tarfile.open( fileobj=buffer, mode="w" ) as tar:
        for name, body in members.items():
            info = tarfile.TarInfo( name )
            info.size = len( body )
            tar.addfile( info, io.BytesIO( body.encode() ) )
    return buffer.getvalue()


class FakeSeat:
    """The seat account's side: fixed answers, and a record of what it was asked."""

    def __init__( self, bundle, built=b"", report=REPORT, builds=True ):
        """Choose the answers."""
        self.bundle, self.built, self.report, self.builds = bundle, built, report, builds
        self.calls = []

    def commits( self, run_id ):
        """Answer the run branch as a bundle."""
        self.calls.append( ( "commits", run_id ) )
        return self.bundle

    def build( self, run_id, number ):
        """Answer the built files, or say the client did not build."""
        self.calls.append( ( "build", run_id, number ) )
        if not self.builds: raise NotBuilt( "npm ci failed" )
        return self.built

    def test( self, run_id, number, port, key ):
        """Answer the junit report."""
        self.calls.append( ( "test", run_id, number, port, key ) )
        return self.report

    def put_start( self, run_id, bundle ):
        """Keep the start bundle."""
        self.calls.append( ( "put_start", run_id ) )
        self.start_bundle = bundle

    def stop_all( self, run_id ):
        """Record the stop and the run it was for."""
        self.calls.append( ( "stop_all", run_id ) )


@pytest.fixture
def world( tmp_path ):
    """Build the harness's tree with its start ref, and a seat clone on a branch named run."""
    harness = tmp_path / "harness"
    harness.mkdir()
    git_in( harness, "init", "-q", "-b", "main" )
    for relative, body in { f"{TEST_DIR}/test_x.py" : "def test_a():\n    pass\n", "src/cosa/server.py" : "x = 1\n", f"{CLIENT_ROOT}/old.html" : "old" }.items():
        ( harness / relative ).parent.mkdir( parents=True, exist_ok=True )
        ( harness / relative ).write_text( body )
    git_in( harness, "add", "." )
    git_in( harness, "commit", "-q", "-m", "frozen" )
    frozen = text( harness, "rev-parse", "HEAD" )
    ( harness / NOTES_README ).parent.mkdir()
    ( harness / NOTES_README ).write_text( "notes\n" )
    git_in( harness, "add", "." )
    git_in( harness, "commit", "-q", "-m", "start" )
    git_in( harness, "update-ref", START_REF, "HEAD" )
    seat = tmp_path / "seat"
    git_in( tmp_path, "clone", "-q", str( harness ), str( seat ) )
    git_in( seat, "checkout", "-q", "-b", "run", text( harness, "rev-parse", "HEAD" ) )
    reports = tmp_path / "reports"
    reports.mkdir()
    return { "harness" : harness, "seat" : seat, "frozen" : frozen, "reports" : reports, "trees" : tmp_path / "trees" }


def seat_commit( world, relative="src/lupin_app/static/app.js", body="built by hand" ):
    """Commit one file on the seat's run branch and return the bundle of the branch."""
    ( world[ "seat" ] / relative ).parent.mkdir( parents=True, exist_ok=True )
    ( world[ "seat" ] / relative ).write_text( body )
    git_in( world[ "seat" ], "add", "." )
    git_in( world[ "seat" ], "commit", "-q", "-m", "seat work" )
    return git_in( world[ "seat" ], "bundle", "create", "-", "run" )


def port( world, seat, ticks=( 0.0, 2.0, 7.0 ), **options ):
    """Return the seat test port over the world, with a clock that gives the moments in turn."""
    moments = iter( ticks )
    return seat_acceptance.SeatAcceptance( world[ "frozen" ], "the-key", str( world[ "reports" ] ), seat, "run1", world[ "trees" ], clock=lambda: next( moments ), **options )


def code_of( call ):
    """Return the code of the HarnessError a call raises."""
    with pytest.raises( err.HarnessError ) as caught: call()
    return caught.value.code


def test_a_slice_is_built_and_tested_by_the_seat_account_and_gives_one_verdict_per_id_with_the_hash_and_the_two_times( world ):
    seat    = FakeSeat( seat_commit( world ), built=tar_of( { f"{CLIENT_ROOT}/built.js" : "b" } ) )
    outcome = port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert outcome == { "results" : dict( zip( IDS, [ True, False ] ) ), "client_builds" : True, "report_sha256" : hashlib.sha256( REPORT ).hexdigest(),
                        "build_seconds" : 2.0, "test_seconds" : 5.0 }
    assert seat.calls == [ ( "commits", "run1" ), ( "build", "run1", 1 ), ( "test", "run1", 1, 18267, "the-key" ) ]
    assert ( world[ "reports" ] / "junit-1.xml" ).read_bytes() == REPORT


def test_a_slice_tree_is_removed_afterwards_and_each_call_has_its_own_number_and_report( world ):
    seat = FakeSeat( seat_commit( world ) )
    seat.built = tar_of( {} )
    one  = port( world, seat, ticks=( 0, 1, 2, 3, 4, 5 ) )
    one.run( HANDLE, str( world[ "harness" ] ), IDS )
    one.run( HANDLE, str( world[ "harness" ] ), IDS )
    assert os.listdir( world[ "trees" ] ) == [] and sorted( os.listdir( world[ "reports" ] ) ) == [ "junit-1.xml", "junit-2.xml" ]
    assert [ call[ 2 ] for call in seat.calls if call[ 0 ] == "test" ] == [ 1, 2 ]


def test_the_final_run_keeps_its_tree_and_names_its_report_final_and_stop_seats_asks_the_account_to_stop( world ):
    seat = FakeSeat( seat_commit( world ), built=tar_of( {} ) )
    each = port( world, seat )
    each.stop_seats()
    each.finish( HANDLE, str( world[ "harness" ] ), IDS )
    assert seat.calls[ 0 ] == ( "stop_all", "run1" ) and ( world[ "reports" ] / "junit-final.xml" ).is_file()
    assert os.listdir( world[ "trees" ] ) == [ "run1-1" ] and ( world[ "trees" ] / "run1-1" / "src/lupin_app/static/app.js" ).read_text() == "built by hand"


def test_built_files_are_unpacked_into_the_tree_before_the_tests_are_run( world ):
    seen = {}
    seat = FakeSeat( seat_commit( world ), built=tar_of( { f"{CLIENT_ROOT}/dist/app.js" : "compiled" } ) )
    real = seat.test
    seat.test = lambda *args: seen.update( built=( world[ "trees" ] / "run1-1" / CLIENT_ROOT / "dist/app.js" ).read_text() ) or real( *args )
    port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert seen == { "built" : "compiled" }


def test_a_client_that_does_not_build_scores_false_for_the_build_but_the_tests_are_still_read( world ):
    seat    = FakeSeat( seat_commit( world ), builds=False )
    outcome = port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert outcome[ "client_builds" ] is False and outcome[ "results" ] == dict( zip( IDS, [ True, False ] ) )


def test_built_files_outside_the_client_folder_refuse_the_run_and_leave_no_tree( world ):
    seat = FakeSeat( seat_commit( world ), built=tar_of( { "src/cosa/server.py" : "evil" } ) )
    assert code_of( lambda: port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS ) ) == err.TESTS_TAMPERED
    assert os.listdir( world[ "trees" ] ) == [] and not any( call[ 0 ] == "test" for call in seat.calls )


def test_a_bundle_that_does_not_verify_is_refused_before_anything_is_fetched( world ):
    seat = FakeSeat( b"this is not a bundle" )
    with pytest.raises( err.HarnessError ) as caught: port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert caught.value.code == err.TESTS_TAMPERED and "does not verify" in caught.value.detail and os.listdir( world[ "trees" ] ) == []


def test_a_bundle_without_the_run_branch_is_refused( world ):
    git_in( world[ "seat" ], "branch", "other" )
    bundle = git_in( world[ "seat" ], "bundle", "create", "-", "other" )
    with pytest.raises( err.HarnessError ) as caught: port( world, FakeSeat( bundle ) ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert caught.value.code == err.TESTS_TAMPERED and "has no refs/heads/run" in caught.value.detail


def test_a_tip_that_does_not_descend_from_the_start_commit_is_refused_though_it_verifies( world ):
    git_in( world[ "seat" ], "checkout", "-q", "-B", "run", world[ "frozen" ] )
    seat = FakeSeat( seat_commit( world ) )
    with pytest.raises( err.HarnessError ) as caught: port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert caught.value.code == err.TESTS_TAMPERED and "do not descend from the start commit" in caught.value.detail and os.listdir( world[ "trees" ] ) == []


def test_a_commit_that_changes_a_frozen_test_is_refused_before_the_build( world ):
    seat = FakeSeat( seat_commit( world, relative=f"{TEST_DIR}/test_x.py", body="def test_a():\n    assert True\n" ) )
    assert code_of( lambda: port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS ) ) == err.TESTS_TAMPERED
    assert [ call[ 0 ] for call in seat.calls ] == [ "commits" ] and os.listdir( world[ "trees" ] ) == []


def test_a_checkout_over_the_size_limit_is_refused_and_one_at_the_limit_is_not( world, monkeypatch ):
    bundle = seat_commit( world, body="x" * 1000 )
    monkeypatch.setattr( seat_acceptance, "TREE_MAX_BYTES", 500 )
    assert code_of( lambda: port( world, FakeSeat( bundle, built=tar_of( {} ) ) ).run( HANDLE, str( world[ "harness" ] ), IDS ) ) == err.TESTS_TAMPERED
    monkeypatch.setattr( seat_acceptance, "TREE_MAX_BYTES", 10_000_000 )
    assert port( world, FakeSeat( bundle, built=tar_of( {} ) ) ).run( HANDLE, str( world[ "harness" ] ), IDS )[ "client_builds" ] is True


def test_a_tree_that_is_already_there_is_never_reused( world ):
    ( world[ "trees" ] / "run1-1" ).mkdir( parents=True )
    assert code_of( lambda: port( world, FakeSeat( seat_commit( world ) ) ).run( HANDLE, str( world[ "harness" ] ), IDS ) ) == err.WORKTREE_EXISTS


def test_git_runs_with_no_hook_path_no_settings_file_and_object_checks_on():
    assert "core.hooksPath=/dev/null" in seat_acceptance.GIT and "transfer.fsckObjects=true" in seat_acceptance.GIT
    assert seat_acceptance.GIT_ENV[ "GIT_CONFIG_NOSYSTEM" ] == "1" and seat_acceptance.GIT_ENV[ "GIT_CONFIG_GLOBAL" ] == "/dev/null"


def test_the_seat_port_is_an_acceptance_port_that_no_longer_builds_as_the_admin_user():
    assert issubclass( seat_acceptance.SeatAcceptance, acceptance.Acceptance )
    assert not hasattr( acceptance, "BUILD_COMMAND" ) and not hasattr( acceptance, "BUILD_TIMEOUT" )
    assert "build_command" not in acceptance.Acceptance.__init__.__code__.co_varnames
    assert built_files.MAX_BYTES == 64 * 1024 * 1024


def test_prepare_sends_the_start_commit_of_the_harness_tree_as_a_bundle_that_a_clean_clone_can_check_out( world, tmp_path ):
    seat = FakeSeat( b"" )
    port( world, seat ).prepare( str( world[ "harness" ] ) )
    assert seat.calls == [ ( "put_start", "run1" ) ]
    bundle = tmp_path / "start.bundle"
    bundle.write_bytes( seat.start_bundle )
    fresh = tmp_path / "fresh"
    git_in( tmp_path, "clone", "-q", str( bundle ), str( fresh ) )
    assert text( fresh, "rev-parse", "HEAD" ) == text( world[ "harness" ], "rev-parse", "HEAD" )


def test_a_tree_that_cannot_be_bundled_is_refused_and_nothing_is_sent( world, tmp_path ):
    seat = FakeSeat( b"" )
    assert code_of( lambda: port( world, seat ).prepare( str( tmp_path / "no-such-tree" ) ) ) == err.TESTS_TAMPERED
    assert seat.calls == []


def test_the_size_of_the_tip_is_read_from_git_before_any_file_is_written_and_a_submodule_line_counts_nothing( world, monkeypatch ):
    bundle = seat_commit( world, body="x" * 1000 )
    monkeypatch.setattr( seat_acceptance, "TREE_MAX_BYTES", 500 )
    seat = FakeSeat( bundle )
    assert code_of( lambda: port( world, seat ).run( HANDLE, str( world[ "harness" ] ), IDS ) ) == err.TESTS_TAMPERED
    assert os.listdir( world[ "trees" ] ) == []
    done = port( world, seat )
    fetched = world[ "trees" ].parent / "listing"
    fetched.mkdir()
    done._need = lambda tree, what, *args: "160000 commit abc1234def5678abc1234def5678abc1234def56       -\tvendor/lib\n100644 blob abc1234def5678abc1234def5678abc1234def56      12\tfile.txt"
    assert done._tip_bytes( fetched ) == 12


def test_a_hook_in_the_trees_template_does_not_run_on_checkout_and_the_same_hook_does_when_git_is_not_told_to_ignore_it( world, tmp_path, monkeypatch ):
    marker   = tmp_path / "hook-ran"
    template = tmp_path / "template"
    ( template / "hooks" ).mkdir( parents=True )
    hook     = template / "hooks" / "post-checkout"
    hook.write_text( f"#!/bin/sh\ntouch {marker}\n" )
    hook.chmod( 0o755 )
    monkeypatch.setattr( seat_acceptance, "GIT_ENV", { **seat_acceptance.GIT_ENV, "GIT_TEMPLATE_DIR" : str( template ) } )
    bundle = seat_commit( world )
    port( world, FakeSeat( bundle, built=tar_of( {} ) ) ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert not marker.exists()
    monkeypatch.setattr( seat_acceptance, "GIT", ( "git", ) )
    shutil_rmtree( world[ "trees" ] )
    port( world, FakeSeat( bundle, built=tar_of( {} ) ) ).run( HANDLE, str( world[ "harness" ] ), IDS )
    assert marker.exists()


def shutil_rmtree( path ):
    """Remove a folder of test trees."""
    import shutil
    shutil.rmtree( path )


def test_one_whole_run_through_the_assembled_harness_makes_the_seats_tree_before_any_other_seat_step( world, tmp_path ):
    """Real loop, port and client over a stand-in wrapper: put-start first, stop before final."""
    import sys
    from lupin_mcp.reuse_harness import run as harness
    from lupin_mcp.reuse_harness import seat_client
    from tests.unit.test_reuse_harness import Ports, TEST_IDS, spec
    log, bundle, report, built = tmp_path / "verbs.log", tmp_path / "run.bundle", tmp_path / "junit.xml", tmp_path / "built.tar"
    bundle.write_bytes( seat_commit( world ) )
    built.write_bytes( tar_of( {} ) )
    cases = "".join( f'<testcase classname="{test_id.split( "::" )[ 0 ][ :-3 ].replace( "/", "." )}" name="{test_id.split( "::" )[ 1 ]}"/>' for test_id in TEST_IDS )
    report.write_text( f"<testsuites><testsuite>{cases}</testsuite></testsuites>" )
    script = ( "import sys\nverb = sys.argv[ 1 ]\nopen( LOG, 'a' ).write( verb + '\\n' )\nsys.stdin.buffer.read()\n"
               "files = { 'commits' : BUNDLE, 'build' : BUILT, 'test' : REPORT }\n"
               "if verb in files: sys.stdout.buffer.write( open( files[ verb ], 'rb' ).read() )\n"
               "if verb == 'stop-all': sys.stdout.write( 'NO_PROCESS_LEFT\\n' )\n" )
    for name, value in { "LOG" : log, "BUNDLE" : bundle, "BUILT" : built, "REPORT" : report }.items(): script = script.replace( name, repr( str( value ) ) )
    client = seat_client.SeatClient( command=( sys.executable, "-I", "-c", script ), run=lambda argv, **kwargs : SimpleNamespace( returncode=0, stderr="" ), exists=lambda path : False )
    ports  = Ports( per_slice=1 )
    made   = ports.worktree.create
    def create( *args ):
        """Hand the run the harness's real tree, as the worktree port does."""
        path = made( *args )
        ports.worktree.made[ str( world[ "harness" ] ) ] = ports.worktree.made[ path ]
        return str( world[ "harness" ] )
    ports.worktree.create = create
    ports.tests = seat_acceptance.SeatAcceptance( world[ "frozen" ], "the-key", str( world[ "reports" ] ), client, "pair01-a", world[ "trees" ] )
    result = harness.run_one( spec(), ports )
    verbs = log.read_text().split()
    assert verbs[ 0 ] == "put-start" and verbs[ 1: ] == [ "commits", "build", "test", "stop-all", "commits", "build", "test" ]
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "pass_rate" ] ) == ( harness.STOP_ALL_PASS, 4, 1.0 )
    assert sorted( os.listdir( world[ "reports" ] ) ) == [ "junit-1.xml", "junit-final.xml" ]
