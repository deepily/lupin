"""
The host watcher starts the test promotion after each landing on the working branch.

The real watcher script runs against a scratch checkout with a real git repository. The job entry script is a stub
that records its arguments, and a stub crontab says whether this host runs the daily promotion. Nothing is deployed.
"""
import datetime
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zoneinfo

from lupin_mcp import daily_test_promotion as dtp
from tests.unit.test_daily_test_promotion import Runner, Store

REPO_ROOT   = os.path.abspath( os.path.join( os.path.dirname( __file__ ), "..", "..", ".." ) )
WATCHER     = os.path.join( REPO_ROOT, "src", "scripts", "bounce-watcher.sh" )
CONFIG_NAME = "lupin-app" + ".ini"
SWITCH_KEY  = "cron job side-services " + "enabled"
CRON_LINE   = "0 18 * * * /x/src/scripts/cron-job.sh test-promotion cron >> /x/log 2>&1 # test-promotion"
GIT_ENV     = { "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com" }


def _wait_for( predicate, timeout=15.0, interval=0.1 ):
    """Poll predicate() until true or timeout; return its final truthiness."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate(): return True
        time.sleep( interval )
    return predicate()


class WatcherCase( unittest.TestCase ):
    """A scratch checkout on branch wip-x with the watcher running over it."""

    cron_line    = CRON_LINE
    promote_secs = "1"
    retry_secs   = "3"
    min_gap      = "0"      # the hourly gate is off unless a test turns it on

    def setUp( self ):
        self.root = tempfile.mkdtemp( prefix="watcher-promote-" )
        self.addCleanup( shutil.rmtree, self.root, True )
        scripts, bin_dir = os.path.join( self.root, "src", "scripts" ), os.path.join( self.root, "bin" )
        for folder in ( scripts, bin_dir, os.path.join( self.root, "src", "conf" ) ): os.makedirs( folder )
        for package in ( "lupin_mcp", "lupin_cli", "cosa" ): os.symlink( os.path.join( REPO_ROOT, "src", package ), os.path.join( self.root, "src", package ) )
        self._write( os.path.join( self.root, "src", "conf", CONFIG_NAME ), f"[Lupin: Development]\n{SWITCH_KEY} = true\n" )
        self.ran    = os.path.join( self.root, "jobs-ran" )
        self.polls  = os.path.join( self.root, "crontab-calls" )
        self.folder = os.path.join( self.root, "io", "jobs", "test-promotion" )
        self._write( os.path.join( scripts, "cron-job.sh" ), f'#!/usr/bin/env bash\necho "$@" >> {self.ran}\n', mode=0o755 )
        self._write( os.path.join( bin_dir, "crontab" ), f'#!/usr/bin/env bash\necho poll >> {self.polls}\necho "{self.cron_line}"\n', mode=0o755 )
        # The scratch repo has no venv, so the watcher runs python3 from PATH. The host's python3 may not import
        # lupin_mcp.daily_test_promotion (row a98b55b9), so the test's own bin folder, first on PATH, answers
        # python3 with the interpreter running this suite.
        self.python3 = os.path.join( bin_dir, "python3" )
        self._write( self.python3, f'#!/usr/bin/env bash\nexec {sys.executable} "$@"\n', mode=0o755 )
        self._git( "init", "-q", "-b", "wip-x" )
        self._commit( "one" )
        self.log_file = os.path.join( self.root, "watcher.log" )
        env = dict( os.environ, LUPIN_ROOT=self.root, BOUNCE_WATCHER_POLL_SECS="1", BOUNCE_WATCHER_SWITCH_SECS="1",
                    BOUNCE_WATCHER_PROMOTE_SECS=self.promote_secs, BOUNCE_WATCHER_PROMOTE_RETRY_SECS=self.retry_secs,
                    BOUNCE_WATCHER_PROMOTE_MIN_GAP_SECS=self.min_gap,
                    BOUNCE_WATCHER_DETACH="none", PATH=bin_dir + os.pathsep + os.environ[ "PATH" ] )
        env.pop( "BOUNCE_WATCHER_RUNNER", None )
        self.env = env
        self.log = open( self.log_file, "w" )
        self.addCleanup( self.log.close )

    def _start( self ):
        proc = subprocess.Popen( [ "bash", WATCHER ], env=self.env, stdout=self.log, stderr=subprocess.STDOUT )
        self.addCleanup( proc.wait, 5 )
        self.addCleanup( proc.terminate )
        return proc

    def _write( self, path, text, mode=0o644 ):
        with open( path, "w" ) as f: f.write( text )
        os.chmod( path, mode )

    def _git( self, *args ):
        subprocess.run( [ "git", *args ], cwd=self.root, check=True, capture_output=True, env={ **os.environ, **GIT_ENV } )

    def _commit( self, message ):
        self._git( "commit", "-q", "--allow-empty", "-m", message )

    def _runs( self ):
        if not os.path.exists( self.ran ): return []
        with open( self.ran ) as f: return f.read().splitlines()

    def _poll_count( self ):
        if not os.path.exists( self.polls ): return 0
        with open( self.polls ) as f: return len( f.read().splitlines() )

    def _wait_polls( self, more ):
        """Wait until the watcher has polled the branch this many more times."""
        target = self._poll_count() + more
        self.assertTrue( _wait_for( lambda: self._poll_count() >= target, timeout=60.0 ), self._log() )

    def _beat( self ):
        try:
            with open( os.path.join( self.root, "io", "bounce", "watcher-heartbeat" ) ) as f: return int( f.read().strip() )
        except ( FileNotFoundError, ValueError ):
            return 0

    def _mark_deferred( self, sha ):
        os.makedirs( self.folder, exist_ok=True )
        self._write( os.path.join( self.folder, "deferred-tip" ), sha + "\n" )

    def _tip( self ):
        return subprocess.run( [ "git", "rev-parse", "HEAD" ], cwd=self.root, check=True, capture_output=True, text=True ).stdout.strip()

    def _log( self ):
        with open( self.log_file ) as f: return f.read()


class TestTheWatcherPromotesLandings( WatcherCase ):

    def test_a_landing_starts_one_promotion_and_an_unmoved_branch_starts_no_more( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: self._runs() == [ "test-promotion landing" ] ), self._log() )
        time.sleep( 3 )
        self.assertEqual( len( self._runs() ), 1, "an unmoved branch was promoted again" )
        self._commit( "two" )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 2 ), self._log() )

    def test_landings_during_a_running_promotion_wait_and_then_start_exactly_one( self ):
        folder = os.path.join( self.root, "io", "jobs", "test-promotion" )
        os.makedirs( folder )
        with open( os.path.join( folder, "run.lock" ), "w" ) as held:
            fcntl.flock( held, fcntl.LOCK_EX )
            self._start()
            for message in ( "two", "three", "four" ): self._commit( message )
            time.sleep( 4 )
            self.assertEqual( self._runs(), [], "a second promotion was started beside a running one" )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1 ), self._log() )
        time.sleep( 3 )
        self.assertEqual( len( self._runs() ), 1, "three landings were not collapsed into one run" )

    def test_a_restart_of_the_watcher_does_not_promote_the_same_commit_again( self ):
        first = self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1 ), self._log() )
        first.terminate()
        first.wait( timeout=5 )
        self._start()
        time.sleep( 4 )
        self.assertEqual( len( self._runs() ), 1 )


class TestADeferredPromotionIsRetried( WatcherCase ):

    def _first_run( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )

    def test_a_tip_marked_deferred_is_run_again_once( self ):
        self._first_run()
        self._mark_deferred( self._tip() )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 2, timeout=60.0 ), self._log() )
        self._wait_polls( 5 )
        self.assertEqual( len( self._runs() ), 2, "one deferral was retried more than once" )

    def test_a_run_that_ends_without_a_deferred_mark_is_never_retried( self ):
        self._first_run()
        self._wait_polls( 6 )
        self.assertEqual( len( self._runs() ), 1, "a tip with no deferred mark, as after a failure or a rollback, was run again" )

    def test_a_mark_for_another_commit_retries_nothing( self ):
        self._first_run()
        self._mark_deferred( "f" * 40 )
        self._wait_polls( 6 )
        self.assertEqual( len( self._runs() ), 1 )


class FakeClockCase( WatcherCase ):
    """`date +%s` answers from a file, so the watcher's time moves only when the test moves it."""

    promote_secs = "0"
    retry_secs   = "300"
    start_at     = 1_000_000

    def setUp( self ):
        super().setUp()
        self.clock = os.path.join( self.root, "clock" )
        self._set_clock( self.start_at )
        self._write( os.path.join( self.root, "bin", "date" ),
                     f'#!/usr/bin/env bash\nif [ "$*" = "+%s" ]; then cat {self.clock}; else exec {shutil.which( "date" )} "$@"; fi\n', mode=0o755 )

    def _set_clock( self, seconds ):
        self._write( self.clock + ".new", f"{seconds}\n" )
        os.replace( self.clock + ".new", self.clock )

    def _stamp_mark( self, seconds ):
        os.utime( os.path.join( self.folder, "deferred-tip" ), ( seconds, seconds ) )

    def _assert_run_again_after( self, marked_at, wait, number ):
        """Run `number` starts `wait` seconds after the mark and not one second sooner."""
        self._set_clock( marked_at + wait - 1 )
        self._wait_polls( 3 )
        self.assertEqual( len( self._runs() ), number - 1, f"retried before {wait} s had passed" )
        self._set_clock( marked_at + wait )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == number, timeout=60.0 ), f"not retried after {wait} s\n{self._log()}" )


class TestTheRetryWaitOnAFakeClock( FakeClockCase ):

    def test_a_deferred_tip_is_not_run_again_until_the_retry_wait_has_passed( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        self._mark_deferred( self._tip() )
        os.utime( os.path.join( self.folder, "deferred-tip" ), ( self.start_at, self.start_at ) )
        for elapsed in ( 0, 299 ):
            self._set_clock( self.start_at + elapsed )
            self._wait_polls( 3 )
            self.assertEqual( len( self._runs() ), 1, f"retried after {elapsed} s of a 300 s wait" )
        self._set_clock( self.start_at + 300 )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 2, timeout=60.0 ), self._log() )


    def test_a_deferred_tip_waits_the_same_time_before_every_retry( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        for number, marked_at in ( ( 2, self.start_at ), ( 3, self.start_at + 300 ), ( 4, self.start_at + 600 ) ):
            self._mark_deferred( self._tip() )
            self._stamp_mark( marked_at )
            self._assert_run_again_after( marked_at, 300, number )


class TestAnUnreachableVmIsRetriedWithABackoff( FakeClockCase ):
    """The real job, with a VM that does not answer, writes the mark the real watcher reads."""

    def _run_the_job_with_no_vm( self ):
        vm   = dtp.Vm( self.root, Runner( **{ "vm-status": ( 1, "" ) } ) )
        now  = datetime.datetime( 2026, 11, 14, 23, 0, tzinfo=datetime.timezone.utc )
        code = dtp.run( self.root, now, "landing", "auto", vm, Store(), "someone", zoneinfo.ZoneInfo( "America/New_York" ) )
        self.assertEqual( code, 1 )

    def test_each_retry_waits_twice_as_long_as_the_one_before_up_to_an_hour( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        marked_at = self.start_at
        for number, wait in enumerate( ( 300, 600, 1200, 2400, 3600, 3600 ), start=2 ):
            self._run_the_job_with_no_vm()
            self._stamp_mark( marked_at )
            self._assert_run_again_after( marked_at, wait, number )
            marked_at += wait
        self.assertIn( "did not reach the VM", self._log() )


class TestAVmWithNoShaStampIsNotRetried( FakeClockCase ):
    """A real job run that finds no stamp leaves the real watcher nothing to retry."""

    def _run_the_job( self, **replies ):
        vm   = dtp.Vm( self.root, Runner( **replies ) )
        now  = datetime.datetime( 2026, 11, 14, 23, 0, tzinfo=datetime.timezone.utc )
        code = dtp.run( self.root, now, "landing", "auto", vm, Store(), "someone", zoneinfo.ZoneInfo( "America/New_York" ) )
        self.assertEqual( code, 1 )

    def test_after_an_unreachable_retry_finds_no_stamp_no_further_run_starts( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        self._run_the_job( **{ "vm-status": ( 1, "" ) } )
        self._stamp_mark( self.start_at )
        self._assert_run_again_after( self.start_at, 300, 2 )
        self._run_the_job( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, "" ) } )
        if os.path.exists( os.path.join( self.folder, "deferred-tip" ) ): self._stamp_mark( self.start_at + 300 )      # a mark must be on the fake clock to come due
        self._set_clock( self.start_at + 100_000 )
        self._wait_polls( 4 )
        self.assertEqual( len( self._runs() ), 2, self._log() )


class TestADeferredPromotionStopsAtTheCap( WatcherCase ):

    retry_secs = "0"
    gave_up    = "giving up"

    def setUp( self ):
        super().setUp()
        self.env[ "BOUNCE_WATCHER_PROMOTE_RETRY_MAX" ] = "2"
        self.mark = os.path.join( self.folder, "deferred-tip" )

    def _defer_and_wait_for_run( self, number ):
        self._mark_deferred( self._tip() )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == number, timeout=60.0 ), self._log() )

    def _reach_the_cap( self ):
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        for number in ( 2, 3 ): self._defer_and_wait_for_run( number )
        self._mark_deferred( self._tip() )
        self.assertTrue( _wait_for( lambda: not os.path.exists( self.mark ), timeout=60.0 ), self._log() )

    def test_at_the_cap_it_starts_no_more_runs_removes_the_mark_and_says_so_once( self ):
        self._start()
        self._reach_the_cap()
        self._wait_polls( 4 )
        self.assertEqual( ( len( self._runs() ), self._log().count( self.gave_up ) ), ( 3, 1 ), self._log() )

    def test_a_restart_of_the_watcher_keeps_the_count( self ):
        first = self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        for number in ( 2, 3 ): self._defer_and_wait_for_run( number )
        first.terminate()
        first.wait( timeout=5 )
        self._start()
        self._mark_deferred( self._tip() )
        self.assertTrue( _wait_for( lambda: self.gave_up in self._log(), timeout=60.0 ), self._log() )
        self.assertEqual( len( self._runs() ), 3 )

    def test_a_new_tip_starts_the_count_again( self ):
        self._start()
        self._reach_the_cap()
        self._commit( "two" )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 4, timeout=60.0 ), self._log() )
        for number in ( 5, 6 ): self._defer_and_wait_for_run( number )

    def test_a_count_that_is_not_a_number_reads_as_none( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        self._write( os.path.join( self.folder, "deferred-retries" ), "lots\n" )
        for number in ( 2, 3 ): self._defer_and_wait_for_run( number )


class TestTheBranchIsAskedOnlyAtItsInterval( WatcherCase ):

    promote_secs = "3600"

    def test_a_landing_inside_the_interval_is_not_asked_about_yet( self ):
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        self._commit( "two" )
        seen = self._beat()
        self.assertTrue( _wait_for( lambda: self._beat() >= seen + 3, timeout=60.0 ), "the watcher loop did not go round" )
        self.assertEqual( ( self._poll_count(), len( self._runs() ) ), ( 1, 1 ) )


class TestTheHourlyGate( FakeClockCase ):
    """At most one deploy an hour, counted from the last real deploy (Rick, 2 Dec 2026)."""

    min_gap = "3600"

    def _seed( self, **state ):
        os.makedirs( self.folder, exist_ok=True )
        self._write( os.path.join( self.folder, "state.json" ), json.dumps( state ) )

    def test_a_landing_five_minutes_after_the_evening_deploy_waits_out_the_hour( self ):
        # The 18:00 entry deployed the tip at start_at; the watcher has seen it. Rachel's case: a code commit at 18:05.
        tip = self._tip()
        self._seed( last_promoted_sha=tip, last_promoted_at=self.start_at )
        self._write( os.path.join( self.folder, "watched-tip" ), tip + "\n" )
        self._start()
        self._commit( "two" )
        self._commit( "three" )
        newest = self._tip()
        self._set_clock( self.start_at + 300 )
        self.assertTrue( _wait_for( lambda: "holding " in self._log(), timeout=60.0 ), self._log() )
        self._set_clock( self.start_at + 3599 )
        self._wait_polls( 3 )
        self.assertEqual( self._runs(), [], "a landing started inside the hour after a deploy" )
        self.assertEqual( self._log().count( "holding " ), 1, self._log() )
        self._set_clock( self.start_at + 3600 )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        with open( os.path.join( self.folder, "watched-tip" ) ) as f: self.assertEqual( f.read().strip(), newest )
        self._wait_polls( 3 )
        self.assertEqual( len( self._runs() ), 1 )

    def test_a_run_that_deployed_nothing_does_not_start_the_hour( self ):
        self._seed( last_promoted_sha="f" * 40 )
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        self._commit( "two" )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 2, timeout=60.0 ), self._log() )
        self.assertNotIn( "holding ", self._log() )


class TestDocsOnlyLandings( WatcherCase ):
    """A docs-only landing starts nothing; a code landing still does."""

    def _commit_file( self, rel, message ):
        path = os.path.join( self.root, rel )
        os.makedirs( os.path.dirname( path ), exist_ok=True )
        self._write( path, message + "\n" )
        self._git( "add", rel )
        self._git( "commit", "-q", "-m", message )
        return self._tip()

    def test_a_docs_only_tip_is_set_aside_and_a_code_tip_is_promoted( self ):
        os.makedirs( self.folder, exist_ok=True )
        self._write( os.path.join( self.folder, "state.json" ), '{"last_promoted_sha": "%s"}' % self._tip() )
        self._start()
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 1, timeout=60.0 ), self._log() )
        docs = self._commit_file( "src/docs/guide.md", "docs" )
        self.assertTrue( _wait_for( lambda: "not promoting " + docs[ :12 ] in self._log(), timeout=60.0 ), self._log() )
        self._wait_polls( 3 )
        self.assertEqual( len( self._runs() ), 1, "a docs-only landing started a promotion" )
        self.assertEqual( self._log().count( "not promoting" ), 1, self._log() )
        with open( os.path.join( self.folder, "watched-tip" ) ) as f: self.assertEqual( f.read().strip(), docs )
        self._commit_file( "src/lupin_mcp_extra/x.py", "code" )
        self.assertTrue( _wait_for( lambda: len( self._runs() ) == 2, timeout=60.0 ), self._log() )


class TestAGateThatAnswersNonsense( WatcherCase ):

    def test_it_starts_nothing_and_says_so( self ):
        # The watcher uses $LUPIN_ROOT/.venv/bin/python when it exists. This one answers the gate with a verdict
        # the watcher does not know and hands every other call to the real interpreter. The setUp python3 on PATH
        # is the real interpreter, so a nonsense verdict can only come from here: this test guards that preference.
        tip  = self._tip()
        venv = os.path.join( self.root, ".venv", "bin" )
        os.makedirs( venv )
        self._write( os.path.join( venv, "python" ),
                     '#!/usr/bin/env bash\n'
                     f'case " $* " in *" --landing-gate "*) echo "maybe {tip} 0 who knows"; exit 0 ;; esac\n'
                     f'exec {sys.executable} "$@"\n', mode=0o755 )
        self._start()
        self.assertTrue( _wait_for( lambda: "the landing gate answered" in self._log(), timeout=60.0 ), self._log() )
        self.assertEqual( self._runs(), [] )


class TestATipThatCannotBeRead( WatcherCase ):

    def test_it_starts_nothing_and_says_so_once( self ):
        shutil.rmtree( os.path.join( self.root, ".git" ) )
        self._start()
        self.assertTrue( _wait_for( lambda: "could not read the working branch tip" in self._log(), timeout=60.0 ), self._log() )
        self._wait_polls( 3 )
        self.assertEqual( self._log().count( "could not read the working branch tip" ), 1 )
        self.assertEqual( self._runs(), [] )


class TestAHostWithoutTheDailyPromotionStartsNone( WatcherCase ):

    cron_line = "0 9 * * * /x/src/scripts/cron-job.sh vector-refresh-lupin cron # vector-refresh-lupin"

    def test_with_no_promotion_line_in_the_crontab_a_landing_starts_nothing( self ):
        self._start()
        self._commit( "two" )
        time.sleep( 4 )
        self.assertEqual( self._runs(), [], self._log() )


if __name__ == "__main__":
    unittest.main()
