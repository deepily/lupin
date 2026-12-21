"""
The test port for a tree the seat account wrote.

The seat's commits come out of the wrapper as a git bundle.
The harness checks the bundle and makes a tree of it that the seat cannot write.
The seat account then builds the client and runs the tests on fresh copies of that tree.
The harness never runs seat code.

Every slice is tested while the seats live, and its verdict decides the stop.
After the seats are dismissed and the account's processes are stopped, one final run is made on the last commit.
Only the final run can name a run's score.
Each run's junit report is kept and hashed, and the build is timed apart from the tests.
"""
import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from lupin_mcp.reuse_harness import built_files
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness.acceptance import TAIL, Acceptance
from lupin_mcp.reuse_harness.seat_client import NotBuilt

BRANCH         = "refs/heads/run"
LOCAL_REF      = "refs/seat/run"
GIT_SECONDS    = 900
TREE_MAX_BYTES = 2 * 1024 * 1024 * 1024
# git reads no settings file and runs no hook, whatever the seat put in its bundle; objects are checked as they come in.
GIT            = ( "git", "-c", "core.hooksPath=/dev/null", "-c", "transfer.fsckObjects=true" )
GIT_ENV        = { "PATH" : "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM" : "1", "GIT_CONFIG_GLOBAL" : "/dev/null", "HOME" : "/nonexistent" }


def run_seat_git( tree, *args ):
    """
    Run git in a tree with no settings file and no hook, and return the CompletedProcess.

    Requires:
        - tree is a path-like or string naming a folder
        - args are the git arguments after the folder

    Ensures:
        - returns the CompletedProcess with bytes output; a non-zero exit does not raise
        - uses the module's GIT and GIT_ENV as they stand at the call, and the GIT_SECONDS limit
    """
    return subprocess.run( [ *GIT, "-C", str( tree ), *args ], env=GIT_ENV, capture_output=True, timeout=GIT_SECONDS )


class SeatAcceptance( Acceptance ):
    """Runs the acceptance tests of one run on its seat's commits, as the seat account."""

    def __init__( self, commit, notify_api_key, report_dir, seat, run_id, test_root, removed=(), clock=time.monotonic ):
        """
        Remember what a seat test run needs.

        Requires:
            - commit, notify_api_key, report_dir and removed are those of Acceptance
            - seat answers commits( run_id ), build( run_id, number ), test( run_id, number, port, key ) and stop_all( run_id ), as SeatClient does
            - test_root is the folder the wrapper reads the harness's trees from; the seat account cannot write it
            - clock returns seconds as time.monotonic does

        Ensures:
            - nothing is run yet
        """
        super().__init__( commit, notify_api_key, report_dir, removed=removed )
        self.seat      = seat
        self.run_id    = run_id
        self.test_root = Path( test_root )
        self.clock     = clock

    def run( self, handle, path, test_ids ):
        """
        Test the seat's latest commit on a fresh copy, as one slice's verdict.

        Requires:
            - handle is the server handle of the run and path the harness's own tree of the run, which holds the start commit
            - test_ids are the frozen test ids, "<file>::<function>"

        Ensures:
            - returns { results, client_builds, report_sha256, build_seconds, test_seconds }, results keyed by test_ids alone
            - the tree the harness made of the commit is removed again
            - the junit report is kept as junit-<call>.xml in report_dir

        Raises:
            - HarnessError TESTS_TAMPERED for a bundle that does not verify or fetch, a tip that is not a descendant of the start commit,
              a tree that is too big, a change outside the client and notes folders, or built files that are refused
            - HarnessError SEAT_WRAPPER, OUTPUT_TOO_BIG or TESTS_NOT_RUN from the wrapper or its report
        """
        self.calls += 1
        return self._once( handle, path, test_ids, f"junit-{self.calls}.xml", self.calls, keep=False )

    def finish( self, handle, path, test_ids ):
        """
        Test the seat's last commit once the seats are gone, and keep the tree.

        Requires:
            - session.close() has been called and stop_seats() has answered, so no seat process can touch the run

        Ensures:
            - returns what run returns; the report is kept as junit-final.xml and its tree stays under test_root
        """
        self.calls += 1
        return self._once( handle, path, test_ids, "junit-final.xml", self.calls, keep=True )

    def prepare( self, path ):
        """
        Give the seat account its tree: the run's start commit, sent as a git bundle.

        Requires:
            - path is the harness's tree of the run, checked out at the start commit, and the seat has no tree for this run yet

        Raises:
            - HarnessError TESTS_TAMPERED when git cannot bundle the tree; SEAT_WRAPPER from the wrapper
        """
        done = self._git( path, "bundle", "create", "-", "HEAD" )
        if done.returncode != 0: raise err.HarnessError( err.TESTS_TAMPERED, f"the start commit could not be bundled: {done.stderr.decode( 'utf-8', 'replace' ).strip()}" )
        self.seat.put_start( self.run_id, done.stdout )

    def stop_seats( self ):
        """
        Stop every process of the seat account, and return only when none is left.

        Raises:
            - HarnessError SEATS_NOT_STOPPED or SEAT_WRAPPER when the wrapper says otherwise
        """
        self.seat.stop_all( self.run_id )

    def _once( self, handle, path, test_ids, name, number, keep ):
        """Fetch the seat's commit, check it, have it built and tested, and read the report."""
        start = self._start_commit( path )
        tree  = self._fetch( self.seat.commits( self.run_id ), number, start )
        try:
            self._check_untouched( tree, start )
            began = self.clock()
            try:
                built_files.unpack_built( self.seat.build( self.run_id, number ), tree )
                builds = True
            except NotBuilt:
                builds = False
            tested = self.clock()
            report = self.seat.test( self.run_id, number, urlparse( handle[ "url" ] ).port, self.notify_api_key )
            ended  = self.clock()
        except BaseException:
            shutil.rmtree( tree, ignore_errors=True )
            raise
        if not keep: shutil.rmtree( tree, ignore_errors=True )
        where = os.path.join( self.report_dir, name )
        with open( where, "wb" ) as f: f.write( report )
        return { "results" : self._read( where, test_ids ), "client_builds" : builds, "report_sha256" : hashlib.sha256( report ).hexdigest(),
                 "build_seconds" : tested - began, "test_seconds" : ended - tested }

    def _git( self, tree, *args ):
        """Run git in the harness's tree with no settings and no hook."""
        return run_seat_git( tree, *args )

    def _need( self, tree, what, *args ):
        """Run git and return its output, or refuse the run naming what failed."""
        done = self._git( tree, *args )
        if done.returncode != 0:
            raise err.HarnessError( err.TESTS_TAMPERED, f"{what}: {' | '.join( done.stderr.decode( 'utf-8', 'replace' ).strip().splitlines()[ -TAIL: ] )}" )
        return done.stdout.decode( "utf-8", "replace" ).strip()

    def _fetch( self, bundle, number, start ):
        """
        Make the harness's tree of the seat's commit.

        Requires:
            - bundle is what the wrapper wrote; start is the harness's start commit

        Ensures:
            - returns a tree under test_root, named as the wrapper expects, checked out at the tip of the bundle's run branch
            - the bundle was verified and its objects checked before the checkout; it is a descendant of start; the tip's files are under TREE_MAX_BYTES, checked before they are written
            - no tree is left behind for a refusal

        Raises:
            - HarnessError TESTS_TAMPERED for any of the above that fails
        """
        tree = self.test_root / f"{self.run_id}-{number}"
        if tree.exists(): raise err.HarnessError( err.WORKTREE_EXISTS, f"{tree} is there already" )
        tree.mkdir( parents=True )
        try:
            with tempfile.TemporaryDirectory( prefix="seat-bundle-" ) as scratch:
                where = Path( scratch ) / "run.bundle"
                where.write_bytes( bundle )
                self._need( tree, "git init", "init", "-q" )
                self._need( tree, "the bundle does not verify", "bundle", "verify", str( where ) )
                self._need( tree, f"the bundle has no {BRANCH}", "fetch", "-q", str( where ), f"{BRANCH}:{LOCAL_REF}" )
            if self._git( tree, "merge-base", "--is-ancestor", start, LOCAL_REF ).returncode != 0:
                raise err.HarnessError( err.TESTS_TAMPERED, f"the run's commits do not descend from the start commit {start}" )
            if self._tip_bytes( tree ) > TREE_MAX_BYTES: raise err.HarnessError( err.TESTS_TAMPERED, f"the tip's files are larger than {TREE_MAX_BYTES} bytes" )
            self._need( tree, "the checkout failed", "checkout", "-q", "--detach", LOCAL_REF )
        except BaseException:
            shutil.rmtree( tree, ignore_errors=True )
            raise
        return tree

    def _tip_bytes( self, tree ):
        """Return the bytes of the files at the fetched tip, read before anything is written."""
        listing = self._need( tree, "the tip could not be listed", "ls-tree", "-r", "-l", LOCAL_REF )
        return sum( int( line.split( None, 4 )[ 3 ] ) for line in listing.splitlines() if line.split( None, 4 )[ 3 ].isdigit() )
