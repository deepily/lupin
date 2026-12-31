"""
The test port of the run harness: run the frozen acceptance tests against a run's server.

Each test gets a verdict. This class runs pytest only on a tree the harness cut itself, with no seat code in it, and never builds.
A tree a seat wrote is tested by SeatAcceptance, which has the seat account build and test it.

The tests run from the run's worktree, so a run that edits them or the server would be graded by its own changes.
Before every test run the whole tree is compared with the run's start commit.
The worktree port made that commit on top of the frozen commit.
Any change outside the client folder and the notes folder refuses the run, so no file pytest reads can be edited.
The start commit is checked too. It must be a child of the frozen commit, and delete only client files and the arm's removals.
The verdict of a test is read from the junit file pytest writes, one entry per test id, and a skip is not a pass.
"""
import os
import xml.etree.ElementTree as ET

from cosa.repo.doc_lint import pool_builder
from lupin_mcp.reuse_harness import commands
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness.freeze import TEST_DIR
from lupin_mcp.reuse_harness.start_tree import NOTES_DIR, matches
from lupin_mcp.reuse_harness.worktree import CLIENT_ROOT, FROZEN_REF, REMOVED_REF, START_REF

# A run may change the client folder and nothing else (plan 3, section 7.2, ground rule 2), and write notes in one folder (section 13.3).
# The rule is the whole tree, not a list of files.
TEST_TIMEOUT  = 3600
TAIL          = 20


class Acceptance:
    """Runs the acceptance tests of one run."""

    def __init__( self, commit, notify_api_key, report_dir, runner=commands.run_command, python=None, environ=None, removed=() ):
        """
        Remember what a test run needs.

        Requires:
            - commit is the full frozen sha the run's worktree was cut from
            - notify_api_key is the key the run's server accepts from the sender side of the tests
            - report_dir exists and is outside the worktree
            - removed are the arm's remove entries, as the worktree port took them; the start commit may delete what they cover
            - runner( argv, env=, cwd=, timeout= ) returns ( exit code, output )

        Ensures:
            - nothing is run yet; python defaults to the worktree's own interpreter
        """
        self.commit         = commit
        self.notify_api_key = notify_api_key
        self.report_dir     = report_dir
        self.runner         = runner
        self.removed        = tuple( removed )
        self.python         = python
        self.environ        = os.environ if environ is None else environ
        self.calls          = 0

    def run( self, handle, path, test_ids ):
        """
        Run the acceptance tests against the run's server.

        Requires:
            - handle is the server handle of the run and path its worktree
            - test_ids are the frozen test ids, "<file>::<function>"

        Ensures:
            - returns { results : { test id : bool } }, results keyed by test_ids alone
            - a test passes only when every one of its cases passed; a skip, an error, a missing case or an unreadable file is a fail
            - the junit file of each call is kept in report_dir

        Raises:
            - HarnessError TESTS_TAMPERED naming the paths that differ from the start commit outside the client and notes folders,
              or when the start commit is missing, is not a child of the frozen commit, or deletes a path the arm did not remove
            - HarnessError TESTS_NOT_RUN if pytest did not finish or wrote no readable report
        """
        self._check_untouched( path, self._start_commit( path ) )
        self.calls += 1
        report      = os.path.join( self.report_dir, f"junit-{self.calls}.xml" )
        env         = dict( self.environ )
        env.update( { "EXPERIMENT_SERVER_URL" : handle[ "url" ], "EXPERIMENT_NOTIFY_API_KEY" : self.notify_api_key } )
        # The harness runs from another tree; inherited values would point pytest back at it.
        env.update( { "LUPIN_ROOT" : path, "PYTHONPATH" : os.path.join( path, "src" ) } )
        python      = self.python or os.path.join( path, ".venv", "bin", "python" )
        code, output = self.runner( [ python, "-m", "pytest", TEST_DIR, f"--junitxml={report}", "-q", "-p", "no:cacheprovider" ], env=env, cwd=path, timeout=TEST_TIMEOUT )
        if code not in ( 0, 1 ) or not os.path.exists( report ): raise err.HarnessError( err.TESTS_NOT_RUN, f"pytest answered {code}: {self._tail( output )}" )
        return { "results" : self._read( report, test_ids ) }

    def _check_untouched( self, path, start ):
        """
        Refuse a tree that changed a path outside the client and notes folders since its start.

        Requires:
            - start is the full sha of the tree's start commit, which _start_commit has shown to be the harness's

        Raises:
            - HarnessError TESTS_TAMPERED for such a change, for a hidden file, or for a start commit that is not the harness's
        """
        hidden  = [ line[ 2: ] for line in pool_builder.run_git( path, [ "ls-files", "-v" ] ).decode( "utf-8" ).splitlines() if line[ 0 ] != "H" ]
        changes = [ line.split( "\t", 1 )[ 1 ] for line in pool_builder.run_git( path, [ "diff", "--name-status", "--no-renames", start ] ).decode( "utf-8" ).splitlines() ]
        added   = pool_builder.run_git( path, [ "ls-files", "--others", "--exclude-standard" ] ).decode( "utf-8" ).splitlines()
        outside = [ name for name in changes + added if not self._writable( name ) ]
        if hidden: raise err.HarnessError( err.TESTS_TAMPERED, f"files hidden from git by an assume-unchanged or skip-worktree flag: {sorted( hidden )[ :TAIL ]}" )
        if outside: raise err.HarnessError( err.TESTS_TAMPERED, f"paths outside {CLIENT_ROOT} and {NOTES_DIR} differ from the start commit {start}: {sorted( outside )[ :TAIL ]}" )

    def _start_commit( self, path ):
        """
        Return the tree's start commit, once it is shown to be the harness's.

        Raises:
            - HarnessError TESTS_TAMPERED when START_REF names no commit, when the commit has a parent, when the tree was not cut from the frozen commit,
              or when it deletes a path outside the client folder that no remove entry covers
        """
        try:
            start  = pool_builder.run_git( path, [ "rev-parse", "--verify", START_REF + "^{commit}" ] ).decode( "ascii" ).strip()
            frozen = pool_builder.run_git( path, [ "rev-parse", "--verify", FROZEN_REF + "^{commit}" ] ).decode( "ascii" ).strip()
            chain  = pool_builder.run_git( path, [ "rev-list", "--parents", "-n", "1", start ] ).decode( "ascii" ).split()
        except RuntimeError as error:
            raise err.HarnessError( err.TESTS_TAMPERED, f"the tree has no start commit: {error}" ) from error
        if len( chain ) != 1: raise err.HarnessError( err.TESTS_TAMPERED, f"the start commit {start} has a parent, {chain[ 1 ]}" )
        if frozen != self.commit: raise err.HarnessError( err.TESTS_TAMPERED, f"the tree was cut from {frozen}, not from {self.commit}" )
        deleted = pool_builder.run_git( path, [ "diff", "--name-only", "--no-renames", "--diff-filter=D", self.commit, start ] ).decode( "utf-8" ).splitlines()
        listed  = self._listed_removals( path )
        stray   = [ name for name in deleted if not self._in_client( name ) and name not in listed and not any( matches( name, entry ) for entry in self.removed ) ]
        if stray: raise err.HarnessError( err.TESTS_TAMPERED, f"the start commit {start} deletes paths the arm did not remove: {sorted( stray )[ :TAIL ]}" )
        return start

    def _listed_removals( self, path ):
        """Return the paths removed by their content; none when the tree names no list."""
        try:
            return set( pool_builder.run_git( path, [ "cat-file", "blob", REMOVED_REF ] ).decode( "utf-8" ).splitlines() )
        except RuntimeError:
            return set()

    def _in_client( self, name ):
        """Say whether a path is in the client folder."""
        return name.startswith( CLIENT_ROOT + "/" )

    def _writable( self, name ):
        """Say whether a run may change a path: one in the client folder or in the notes folder."""
        return self._in_client( name ) or name.startswith( NOTES_DIR + "/" )

    def _read( self, report, test_ids ):
        """Read a junit report into one verdict per test id."""
        try:
            cases = ET.parse( report ).getroot().iter( "testcase" )
        except ET.ParseError as error:
            raise err.HarnessError( err.TESTS_NOT_RUN, f"the report is not readable: {error}" ) from error
        passed = {}
        for case in cases:
            test_id = case.get( "classname", "" ).replace( ".", "/" ) + ".py::" + case.get( "name" ).split( "[" )[ 0 ]
            clean   = not any( child.tag in ( "failure", "error", "skipped" ) for child in case )
            passed[ test_id ] = passed.get( test_id, True ) and clean
        return { test_id : passed.get( test_id, False ) for test_id in test_ids }

    def _tail( self, output ):
        """Return the last lines of a command's output."""
        return " | ".join( output.splitlines()[ -TAIL: ] )
