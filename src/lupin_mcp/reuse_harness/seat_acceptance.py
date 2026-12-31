"""
The test port for a tree the seat account wrote.

The seat's commits come out of the wrapper as a git bundle.
The harness checks the bundle and makes a tree of it that the seat cannot write.
The seat account then builds the client and runs the tests on fresh copies of that tree.
The harness never runs seat code.
The run's server serves the client folder of the run's own tree, so the tested commit's client files are put there before the tests.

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
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse

from cosa.utils.atomic_json import write_bytes_atomic
from lupin_mcp.reuse_harness import built_files
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness.acceptance import TAIL, Acceptance
from lupin_mcp.reuse_harness.seat_client import NotBuilt
from lupin_mcp.reuse_harness.worktree import CLIENT_ROOT

BRANCH         = "refs/heads/run"
LOCAL_REF      = "refs/seat/run"
SAVE_BUNDLE    = "before-final-review.bundle"    # the run's branch as it stood before the final review
RECORDS_FILE   = "lookup-records.tar"          # the run's lookup records and spend ledger
GIT_SECONDS    = 900
TREE_MAX_BYTES = 2 * 1024 * 1024 * 1024
# The result typed to the seat: one reason's length and the whole text's length, in characters.
REASON_CHARS   = 160
BUILD_CHARS    = 1200
SUMMARY_CHARS  = 4000
KEY_PIECE      = 6    # a reason holding this many characters of the sender key in a row is withheld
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

    def __init__( self, commit, notify_api_key, report_dir, seat, run_id, test_root, removed=(), clock=time.monotonic, keep_records=False ):
        """
        Remember what a seat test run needs.

        Requires:
            - commit, notify_api_key, report_dir and removed are those of Acceptance
            - seat answers commits( run_id ), build( run_id, number ), test( run_id, number, port, key ) and stop_all( run_id ), as SeatClient does
            - test_root is the folder the wrapper reads the harness's trees from; the seat account cannot write it
            - clock returns seconds as time.monotonic does
            - with keep_records, seat also answers records( run_id ) and drop_records( run_id )

        Ensures:
            - nothing is run yet
        """
        super().__init__( commit, notify_api_key, report_dir, removed=removed )
        self.seat      = seat
        self.run_id    = run_id
        self.test_root = Path( test_root )
        self.clock     = clock
        self.keep_records = keep_records

    def run( self, handle, path, test_ids ):
        """
        Test the seat's latest commit on a fresh copy, as one slice's verdict.

        Requires:
            - handle is the server handle of the run and path the harness's own tree of the run, which holds the start commit
            - test_ids are the frozen test ids, "<file>::<function>"

        Ensures:
            - returns { results, client_builds, report_sha256, build_seconds, test_seconds, summary }, results keyed by test_ids alone
            - the client folder of path holds the tested commit's client files and its build, and nothing else; it is left so
            - summary is one line naming the passed and failed tests, with a short reason for each failure and never the sender key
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

    def keep_save_point( self ):
        """
        Keep the commit the last verdict was about, before the seat reviews its own code.

        Requires:
            - run() has answered

        Ensures:
            - the last tested bundle is written to report_dir as SAVE_BUNDLE, which holds that commit and its history
            - returns that commit's sha
        """
        with open( os.path.join( self.report_dir, SAVE_BUNDLE ), "wb" ) as f: f.write( self.last_bundle )
        return self.last_tip

    def prepare( self, path ):
        """
        Give the seat account its tree: the run's start commit, sent as a git bundle.

        Requires:
            - path is the harness's tree of the run, checked out at the start commit, and the seat has no tree for this run yet

        Raises:
            - HarnessError TESTS_TAMPERED when git cannot bundle the tree; SEAT_WRAPPER from the wrapper,
              which is also the answer when the seat account can read something a run must not
        """
        self.seat.locked( self.run_id )
        done = self._git( path, "bundle", "create", "-", "HEAD" )
        if done.returncode != 0: raise err.HarnessError( err.TESTS_TAMPERED, f"the start commit could not be bundled: {done.stderr.decode( 'utf-8', 'replace' ).strip()}" )
        self.seat.put_start( self.run_id, done.stdout )

    def stop_seats( self ):
        """
        Stop every process of the seat account, and return only when none is left.

        Ensures:
            - with keep_records, the run's lookup records are then copied into the reports folder and removed from the account

        Raises:
            - HarnessError SEATS_NOT_STOPPED or SEAT_WRAPPER when the wrapper says otherwise
        """
        self.seat.stop_all( self.run_id )
        if not self.keep_records: return
        held = self.seat.records( self.run_id )
        if not held: return
        kept = os.path.join( self.report_dir, RECORDS_FILE )
        if not os.path.exists( kept ): write_bytes_atomic( kept, held )    # a second call must not lose the whole first copy
        self.seat.drop_records( self.run_id )    # only after the copy is written

    def _once( self, handle, path, test_ids, name, number, keep ):
        """Fetch the seat's commit, check it, have it built and tested, and read the report."""
        start = self._start_commit( path )
        self.last_bundle = self.seat.commits( self.run_id )
        tree  = self._fetch( self.last_bundle, number, start )
        self.last_tip = self._git( tree, "rev-parse", "HEAD" ).stdout.decode( "utf-8", "replace" ).strip()
        try:
            self._check_untouched( tree, start )
            began = self.clock()
            try:
                built_files.unpack_built( self.seat.build( self.run_id, number ), tree )
                builds, why = True, None
            except NotBuilt as failure:
                builds, why = False, str( failure )
                with open( os.path.join( self.report_dir, f"build-{number}.txt" ), "w", encoding="utf-8" ) as f: f.write( why )
            self._serve( tree, path )
            tested = self.clock()
            report = self.seat.test( self.run_id, number, urlparse( handle[ "url" ] ).port, self.notify_api_key )
            ended  = self.clock()
        except BaseException:
            shutil.rmtree( tree, ignore_errors=True )
            raise
        if not keep: shutil.rmtree( tree, ignore_errors=True )
        where = os.path.join( self.report_dir, name )
        with open( where, "wb" ) as f: f.write( report )
        results = self._read( where, test_ids )
        return { "results" : results, "client_builds" : builds, "report_sha256" : hashlib.sha256( report ).hexdigest(),
                 "build_seconds" : tested - began, "test_seconds" : ended - tested, "summary" : self._summarize( where, results, why ) }

    def _serve( self, tree, path ):
        """
        Copy the tested tree's client folder over the one the run's server reads.

        Requires:
            - tree passed _check_untouched and holds the build, path is the run's own tree

        Ensures:
            - path's client folder holds a copy of tree's client folder; a file the commit removed is gone
            - the folder itself stays, and nothing outside it is written

        Raises:
            - HarnessError TESTS_TAMPERED for a link or a special file in the tested client folder, which the server could follow out of it,
              or when path's client folder is reached through a link; path is unchanged
        """
        source = tree / CLIENT_ROOT
        target = os.path.join( os.path.realpath( path ), CLIENT_ROOT )
        if os.path.realpath( target ) != target: raise err.HarnessError( err.TESTS_TAMPERED, f"the served client folder {target} is reached through a link" )
        if source.is_symlink(): raise err.HarnessError( err.TESTS_TAMPERED, f"the client folder of the tested commit is a link" )
        for folder, folders, names in os.walk( source ):
            for name in folders + names:
                entry = os.path.join( folder, name )
                if os.path.islink( entry ) or not ( os.path.isdir( entry ) or os.path.isfile( entry ) ):
                    raise err.HarnessError( err.TESTS_TAMPERED, f"a link or special file in the client folder: {os.path.relpath( entry, tree )}" )
        os.makedirs( target, exist_ok=True )
        with os.scandir( target ) as entries:
            for entry in list( entries ):
                if entry.is_dir( follow_symlinks=False ): shutil.rmtree( entry.path )
                else: os.remove( entry.path )
        if source.is_dir(): shutil.copytree( source, target, dirs_exist_ok=True )

    def _summarize( self, report, results, why ):
        """
        Say in one line what a slice's tests did, for the seat that cannot run them.

        Requires:
            - report is a junit file _read accepted and results its verdict per test id
            - why is what a failed build said, or None

        Ensures:
            - names each passed test and each failed test by its function, with the first line of its failure for a failed one
            - a failed build is said first, with the end of its output
            - a reason or build output holding a piece of the sender key is withheld; the line holds no control character and at most SUMMARY_CHARS characters
        """
        reasons = {}
        for case in ET.parse( report ).getroot().iter( "testcase" ):
            test_id = case.get( "classname", "" ).replace( ".", "/" ) + ".py::" + case.get( "name" ).split( "[" )[ 0 ]
            for child in case:
                if child.tag in ( "failure", "error", "skipped" ): reasons.setdefault( test_id, f"{child.tag}: {child.get( 'message', '' )}" )
        passed = [ test_id.split( "::" )[ -1 ] for test_id, ok in results.items() if ok ]
        failed = [ f"{test_id.split( '::' )[ -1 ]} ({self._shorten( reasons.get( test_id, 'did not run' ) )})" for test_id, ok in results.items() if not ok ]
        parts  = [ f"Last result: {len( passed )} of {len( results )} tests passed." ]
        if why is not None: parts.append( f"The client did not install or build: {self._clean( why, BUILD_CHARS, last=True )}." )
        if failed: parts.append( "Failed: " + "; ".join( failed ) + "." )
        if passed: parts.append( "Passed: " + ", ".join( passed ) + "." )
        return " ".join( parts )[ :SUMMARY_CHARS ]

    def _shorten( self, reason ):
        """Return the first line of a failure message, fit to be typed to the seat."""
        return self._clean( reason.strip().split( "\n" )[ 0 ], REASON_CHARS )

    def _clean( self, text, limit, last=False ):
        """
        Return text as one printable line of at most limit characters.

        Ensures:
            - keeps the end when last, else the start; says withheld for text holding a piece of the sender key
        """
        key = self.notify_api_key
        if any( key[ at:at + KEY_PIECE ] in text for at in range( max( 1, len( key ) - KEY_PIECE + 1 ) ) ): return "withheld"
        line = "".join( char for char in " ".join( text.split() ) if char.isprintable() )
        return line[ -limit: ] if last else line[ :limit ]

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
