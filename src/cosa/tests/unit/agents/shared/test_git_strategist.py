"""
Unit tests for cosa.agents.shared.git_strategist (GitStrategist).

NEW FILE 2026-05-31 by Extra 2 🪨 (CoSA coverage campaign, shared/ lane). GitStrategist
maps trust level → git action (commit_only / branch_and_pr / branch_only) and drives a
GitOps async wrapper. ALL git/gh I/O is boundary-mocked: git_ops is a SimpleNamespace of
AsyncMock methods returning result dicts, notify_fn is an AsyncMock. ZERO real git/gh/
network. The push_branch-present vs -absent arm is controlled by including/omitting that
attribute on the SimpleNamespace (so hasattr() resolves precisely).

STALE-SMOKE FLAG (reported to Tiberius, NOT tripwired — it lives in coverage-excluded
quick_smoke_test): the module header (lines 19-20), the §comment (line 224), and the
smoke test (lines 477-482, asserting commit_and_pr_multi "should raise
NotImplementedError") are stale — commit_and_pr_multi is fully implemented and returns a
dict, never raising. No runtime prod-code bug; doc/smoke drift only.

Must run via run-sdk-cov.sh (shared/__init__ pulls fix_executor → ClaudeAgentOptions).
"""

import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from cosa.agents.bug_fix_expediter.git_ops import GitOps
from cosa.agents.shared.git_strategist import GitStrategist


def make_git_ops( with_push_branch=True, **overrides ):
    ops = SimpleNamespace()
    ops.commit_on_branch   = AsyncMock( return_value={ "success": True, "commit_hash": "abcdef1234" } )
    ops.get_current_branch = AsyncMock( return_value="main" )
    ops.create_fix_branch  = AsyncMock( return_value={ "success": True, "branch_name": "fix/2026-05-31-x" } )
    ops.commit_and_push    = AsyncMock( return_value={ "success": True, "commit_hash": "abcdef1234" } )
    ops.checkout_branch    = AsyncMock( return_value={ "success": True } )
    ops.create_pr          = AsyncMock( return_value={ "success": True, "pr_url": "http://pr/1" } )
    if with_push_branch:
        ops.push_branch    = AsyncMock( return_value={ "success": True } )
    for k, v in overrides.items():
        setattr( ops, k, v )
    return ops


# ===========================================================================
# generate_slug, static
# ===========================================================================
class TestGenerateSlug( unittest.TestCase ):

    def test_with_words( self ):
        slug = GitStrategist.generate_slug( "Fix null pointer in auth module" )
        self.assertTrue( slug.startswith( "fix/" ) )
        self.assertIn( "fix-null-pointer", slug )

    def test_empty_falls_back_to_fix( self ):
        self.assertTrue( GitStrategist.generate_slug( "" ).endswith( "-fix" ) )

    def test_none_falls_back_to_fix( self ):
        self.assertTrue( GitStrategist.generate_slug( None ).endswith( "-fix" ) )


# ===========================================================================
# commit_and_pr_single (BFE path)
# ===========================================================================
class TestCommitAndPrSingle( unittest.IsolatedAsyncioTestCase ):

    async def _run( self, git_ops, strategy, notify=None ):
        gs = GitStrategist( debug=True )
        notify = notify or AsyncMock()
        return await gs.commit_and_pr_single(
            git_ops=git_ops, files_changed=[ "a.py" ], commit_message="msg",
            pr_title="t", pr_body="b", git_strategy=strategy, notify_fn=notify,
            push_enabled=True,   # these tests exercise the push path; the flag is off by default
        ), notify

    async def test_l1_commit_only_success( self ):
        result, _ = await self._run( make_git_ops(), strategy="commit" )
        self.assertEqual( result[ "git_strategy" ], "commit_only" )
        self.assertEqual( result[ "commit_hash" ], "abcdef1234" )

    async def test_l1_commit_fail( self ):
        ops = make_git_ops()
        ops.commit_on_branch = AsyncMock( return_value={ "success": False, "error": "dirty tree" } )
        result, _ = await self._run( ops, strategy="commit" )
        self.assertIsNone( result[ "git_strategy" ] )
        self.assertEqual( result[ "error" ], "dirty tree" )

    async def test_l3_branch_create_fail( self ):
        ops = make_git_ops()
        ops.create_fix_branch = AsyncMock( return_value={ "success": False, "error": "no branch" } )
        result, _ = await self._run( ops, strategy="branch_and_pr" )
        self.assertEqual( result[ "error" ], "no branch" )
        self.assertIsNone( result[ "git_strategy" ] )

    async def test_l3_push_disabled_no_original_branch_skips_checkout( self ):
        ops = make_git_ops( get_current_branch=AsyncMock( return_value=None ) )
        gs  = GitStrategist( debug=True )
        result = await gs.commit_and_pr_single(
            git_ops=ops, files_changed=[ "a.py" ], commit_message="msg",
            pr_title="t", pr_body="b", git_strategy="branch_and_pr", notify_fn=AsyncMock(),
            push_enabled=False,
        )
        self.assertEqual( result[ "git_strategy" ], "commit_only" )
        self.assertIn( "push disabled", result[ "error" ] )
        ops.commit_and_push.assert_not_called()
        ops.checkout_branch.assert_not_called()

    async def test_l3_push_fail_checks_out_original( self ):
        ops = make_git_ops()
        ops.commit_and_push = AsyncMock( return_value={ "success": False, "error": "push denied" } )
        result, _ = await self._run( ops, strategy="branch_and_pr" )
        self.assertEqual( result[ "error" ], "push denied" )
        ops.checkout_branch.assert_awaited_once_with( "main" )

    async def test_l3_push_fail_no_original_branch( self ):
        # get_current_branch "" → 190 `if original_branch:` false (no checkout).
        ops = make_git_ops()
        ops.get_current_branch = AsyncMock( return_value="" )
        ops.commit_and_push = AsyncMock( return_value={ "success": False, "error": "push denied" } )
        result, _ = await self._run( ops, strategy="branch_and_pr" )
        ops.checkout_branch.assert_not_awaited()

    async def test_l3_full_success_pr( self ):
        ops = make_git_ops()
        result, _ = await self._run( ops, strategy="branch_and_pr" )
        self.assertEqual( result[ "git_strategy" ], "branch_and_pr" )
        self.assertEqual( result[ "pr_url" ], "http://pr/1" )
        ops.checkout_branch.assert_awaited_once_with( "main" )

    async def test_l3_pr_fail_degrades_branch_only_no_original( self ):
        # pr fail → branch_only; original_branch "" → 211 `if original_branch:` false.
        ops = make_git_ops()
        ops.get_current_branch = AsyncMock( return_value="" )
        ops.create_pr = AsyncMock( return_value={ "success": False, "error": "gh missing" } )
        result, _ = await self._run( ops, strategy="branch_and_pr" )
        self.assertEqual( result[ "git_strategy" ], "branch_only" )
        self.assertEqual( result[ "error" ], "gh missing" )
        ops.checkout_branch.assert_not_awaited()

    async def test_exception_path_notify_ok( self ):
        ops = make_git_ops()
        ops.commit_on_branch = AsyncMock( side_effect=RuntimeError( "git exploded" ) )
        result, notify = await self._run( ops, strategy="commit" )
        self.assertEqual( result[ "error" ], "git exploded" )
        notify.assert_awaited()

    async def test_exception_path_notify_also_errors( self ):
        # both git_ops AND notify_fn raise → inner except swallows (219-220).
        ops = make_git_ops()
        ops.commit_on_branch = AsyncMock( side_effect=RuntimeError( "git exploded" ) )
        notify = AsyncMock( side_effect=RuntimeError( "voice down" ) )
        result, _ = await self._run( ops, strategy="commit", notify=notify )
        self.assertEqual( result[ "error" ], "git exploded" )


# ===========================================================================
# commit_and_pr_multi (TFE path)
# ===========================================================================
class TestCommitAndPrMulti( unittest.IsolatedAsyncioTestCase ):

    async def _run( self, git_ops, clusters, strategy, notify=None, hint=None ):
        gs = GitStrategist( debug=False )
        notify = notify or AsyncMock()
        return await gs.commit_and_pr_multi(
            git_ops=git_ops, clusters=clusters, git_strategy=strategy,
            notify_fn=notify, pr_title="t", pr_body="b", branch_slug_hint=hint,
            push_enabled=True,   # these tests exercise the push path; the flag is off by default
        ), notify

    async def test_empty_clusters_errors( self ):
        result, _ = await self._run( make_git_ops(), clusters=[ ], strategy="commit" )
        self.assertIn( "empty clusters", result[ "error" ] )

    async def test_l1_commit_only_with_skip_and_fail( self ):
        ops = make_git_ops()
        # cluster 2 commit fails; cluster 3 has no files (skip); cluster 1 ok.
        ops.commit_on_branch = AsyncMock( side_effect=[
            { "success": True, "commit_hash": "hash1aaaa" },
            { "success": False, "error": "conflict" },
        ] )
        clusters = [
            ( "c1", "t1", [ "a.py" ], "m1" ),
            ( "c2", "t2", [ "b.py" ], "m2" ),
            ( "c3", "t3", [ ], "m3" ),          # no files → skip
        ]
        result, _ = await self._run( ops, clusters, strategy="commit" )
        self.assertEqual( result[ "git_strategy" ], "commit_only" )
        self.assertEqual( result[ "commit_hashes" ], [ "hash1aaaa" ] )
        self.assertEqual( result[ "error" ], "conflict" )

    async def test_l1_all_skipped_no_strategy( self ):
        # single no-files cluster → nothing committed → git_strategy stays None.
        result, _ = await self._run( make_git_ops(), [ ( "c1", "t", [ ], "m" ) ], strategy="commit" )
        self.assertIsNone( result[ "git_strategy" ] )
        self.assertEqual( result[ "commit_hashes" ], [ ] )

    async def test_l3_branch_create_fail( self ):
        ops = make_git_ops()
        ops.create_fix_branch = AsyncMock( return_value={ "success": False, "error": "no branch" } )
        result, _ = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "error" ], "no branch" )

    async def test_l3_full_success_with_push_branch( self ):
        ops = make_git_ops( with_push_branch=True )
        clusters = [ ( "c1", "t1", [ "a.py" ], "m1" ), ( "c2", "t2", [ "b.py" ], "m2" ) ]
        result, _ = await self._run( ops, clusters, strategy="branch_and_pr", hint="my-fix" )
        self.assertEqual( result[ "git_strategy" ], "branch_and_pr" )
        self.assertEqual( len( result[ "commit_hashes" ] ), 2 )
        self.assertEqual( result[ "pr_url" ], "http://pr/1" )
        ops.push_branch.assert_awaited_once()

    async def test_l3_no_push_branch_attr_reports_no_push_and_opens_no_pr( self ):
        # The real GitOps has no push_branch. Nothing was pushed, so no "Pushed" message and no PR
        # (row c07aef9f); the commits stay local and the original branch is restored.
        ops = make_git_ops( with_push_branch=False )
        result, notify = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "git_strategy" ], "commit_only" )
        self.assertIn( "push_branch", result[ "error" ] )
        self.assertIsNone( result[ "pr_url" ] )
        ops.create_pr.assert_not_awaited()
        ops.checkout_branch.assert_awaited_once_with( "main" )
        messages = [ c.args[ 0 ] for c in notify.await_args_list ]
        self.assertFalse( any( "Pushed" in m for m in messages ) )
        self.assertTrue( any( "push_branch" in m for m in messages ) )

    async def test_l3_says_pushed_only_after_a_successful_push( self ):
        ops = make_git_ops( with_push_branch=True )
        result, notify = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr", hint="my-fix" )
        messages = [ c.args[ 0 ] for c in notify.await_args_list ]
        self.assertTrue( any( m.startswith( "Pushed 1 commit(s)" ) for m in messages ) )

    async def test_l3_no_commits_rolls_back( self ):
        # all clusters no-files in L3 → no commit_hashes → checkout original + return.
        ops = make_git_ops()
        result, _ = await self._run( ops, [ ( "c1", "t", [ ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "commit_hashes" ], [ ] )
        ops.checkout_branch.assert_awaited_once_with( "main" )

    async def test_l3_commit_fail_in_loop( self ):
        ops = make_git_ops()
        ops.commit_on_branch = AsyncMock( return_value={ "success": False, "error": "conflict" } )
        result, _ = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        # no successful commits → rolled back
        self.assertEqual( result[ "commit_hashes" ], [ ] )

    async def test_l3_push_fail_restores_branch( self ):
        ops = make_git_ops( with_push_branch=True )
        ops.push_branch = AsyncMock( return_value={ "success": False, "error": "push denied" } )
        result, _ = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "git_strategy" ], "commit_only" )   # effectively local-only
        self.assertEqual( result[ "error" ], "push denied" )
        ops.checkout_branch.assert_awaited_once_with( "main" )

    async def test_l3_pr_fail_degrades_branch_only( self ):
        ops = make_git_ops( with_push_branch=True )
        ops.create_pr = AsyncMock( return_value={ "success": False, "error": "gh missing" } )
        result, _ = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "git_strategy" ], "branch_only" )
        self.assertEqual( result[ "error" ], "gh missing" )

    async def test_l3_no_commits_rollback_no_original( self ):
        # original_branch "" → 370->372 `if original_branch:` false (skip checkout).
        ops = make_git_ops()
        ops.get_current_branch = AsyncMock( return_value="" )
        result, _ = await self._run( ops, [ ( "c1", "t", [ ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "commit_hashes" ], [ ] )
        ops.checkout_branch.assert_not_awaited()

    async def test_l3_push_fail_no_original( self ):
        # original_branch "" → 393->395 `if original_branch:` false on push-fail restore.
        ops = make_git_ops( with_push_branch=True )
        ops.get_current_branch = AsyncMock( return_value="" )
        ops.push_branch = AsyncMock( return_value={ "success": False, "error": "push denied" } )
        result, _ = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "git_strategy" ], "commit_only" )
        ops.checkout_branch.assert_not_awaited()

    async def test_l3_success_no_original( self ):
        # original_branch "" → 417->428 `if original_branch:` false at end.
        ops = make_git_ops( with_push_branch=True )
        ops.get_current_branch = AsyncMock( return_value="" )
        result, _ = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "git_strategy" ], "branch_and_pr" )
        ops.checkout_branch.assert_not_awaited()

    async def test_exception_path_notify_ok( self ):
        ops = make_git_ops()
        ops.get_current_branch = AsyncMock( side_effect=RuntimeError( "git exploded" ) )
        result, notify = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr" )
        self.assertEqual( result[ "error" ], "git exploded" )
        notify.assert_awaited()

    async def test_exception_path_notify_also_errors( self ):
        ops = make_git_ops()
        ops.get_current_branch = AsyncMock( side_effect=RuntimeError( "git exploded" ) )
        notify = AsyncMock( side_effect=RuntimeError( "voice down" ) )
        result, _ = await self._run( ops, [ ( "c1", "t", [ "a.py" ], "m" ) ], strategy="branch_and_pr", notify=notify )
        self.assertEqual( result[ "error" ], "git exploded" )


# ===========================================================================
# an exception after the fix branch exists: both methods go back (row 45d596cc)
# ===========================================================================
class TestExceptionRestoresOriginalBranch( unittest.IsolatedAsyncioTestCase ):

    # ( label, git_ops method that raises, push_enabled )
    SINGLE_RAISES = (
        ( "commit, push off", "commit_on_branch", False ),
        ( "commit and push",  "commit_and_push",  True ),
        ( "create pr",        "create_pr",        True ),
    )
    MULTI_RAISES = (
        ( "commit",      "commit_on_branch", True ),
        ( "push branch", "push_branch",      True ),
        ( "create pr",   "create_pr",        True ),
    )

    async def _call( self, method, ops, push_enabled, notify=None ):
        gs = GitStrategist( debug=False )
        if method == "single":
            return await gs.commit_and_pr_single(
                git_ops=ops, files_changed=[ "a.py" ], commit_message="msg", pr_title="t", pr_body="b",
                git_strategy="branch_and_pr", notify_fn=notify or AsyncMock(), push_enabled=push_enabled,
            )
        return await gs.commit_and_pr_multi(
            git_ops=ops, clusters=[ ( "c1", "t", [ "a.py" ], "m" ) ], git_strategy="branch_and_pr",
            notify_fn=notify or AsyncMock(), pr_title="t", pr_body="b", push_enabled=push_enabled,
        )

    async def _assert_restores( self, method, raises ):
        self.assertTrue( raises )
        for label, name, push_enabled in raises:
            with self.subTest( label ):
                ops = make_git_ops()
                setattr( ops, name, AsyncMock( side_effect=OSError( "boom" ) ) )
                result = await self._call( method, ops, push_enabled )
                self.assertEqual( result[ "error" ], "boom" )
                ops.checkout_branch.assert_awaited_once_with( "main" )

    async def test_single_checks_out_original_after_an_exception( self ):
        await self._assert_restores( "single", self.SINGLE_RAISES )

    async def test_multi_checks_out_original_after_an_exception( self ):
        await self._assert_restores( "multi", self.MULTI_RAISES )

    async def test_both_check_out_original_when_notify_raises( self ):
        # The real GitOps returns failures as dicts, so notify_fn is a likely source of the exception.
        for method in ( "single", "multi" ):
            for push_enabled in ( False, True ):
                with self.subTest( method=method, push_enabled=push_enabled ):
                    ops = make_git_ops()
                    notify = AsyncMock( side_effect=OSError( "voice down" ) )
                    result = await self._call( method, ops, push_enabled, notify=notify )
                    self.assertEqual( result[ "error" ], "voice down" )
                    ops.checkout_branch.assert_awaited_once_with( "main" )

    async def test_a_failed_restore_is_logged_and_keeps_the_first_error( self ):
        restores = (
            ( "raises",  AsyncMock( side_effect=OSError( "checkout died" ) ), "checkout died" ),
            ( "refused", AsyncMock( return_value={ "success": False, "error": "dirty tree" } ), "dirty tree" ),
        )
        for method in ( "single", "multi" ):
            for label, checkout, reason in restores:
                with self.subTest( method=method, restore=label ):
                    ops = make_git_ops( create_pr=AsyncMock( side_effect=OSError( "boom" ) ), checkout_branch=checkout )
                    with self.assertLogs( "cosa.agents.shared.git_strategist", level="ERROR" ) as logs:
                        result = await self._call( method, ops, True )
                    self.assertEqual( result[ "error" ], "boom" )
                    self.assertIn( f"could not go back to main: {reason}", "\n".join( logs.output ) )

# ===========================================================================
# a detached worktree: real git, real GitOps, no remote (row 45d596cc)
# ===========================================================================
class TestDetachedWorktreeGoesBack( unittest.IsolatedAsyncioTestCase ):

    def setUp( self ):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup( folder.cleanup )
        self.repo = folder.name
        self._git( "init", "-q" )
        for key, value in ( ( "user.name", "t" ), ( "user.email", "t@example.invalid" ),
                            ( "commit.gpgsign", "false" ), ( "core.hooksPath", "/dev/null" ) ):
            self._git( "config", key, value )
        self._write( "a.py", "one\n" )
        self._git( "add", "a.py" )
        self._git( "commit", "-qm", "base" )
        self._git( "checkout", "-q", "--detach" )
        self.base = self._git( "rev-parse", "HEAD" )

    def _git( self, *args ):
        done = subprocess.run( [ "git", "-C", self.repo, *args ], check=True, capture_output=True, text=True )
        return done.stdout.strip()

    def _write( self, name, text ):
        with open( os.path.join( self.repo, name ), "w" ) as handle:
            handle.write( text )

    def _assert_back( self ):
        self.assertEqual( self._git( "rev-parse", "--abbrev-ref", "HEAD" ), "HEAD" )
        self.assertEqual( self._git( "rev-parse", "HEAD" ), self.base )

    async def _call( self, method, notify ):
        self._write( "a.py", "two\n" )
        gs  = GitStrategist( debug=False )
        ops = GitOps( cwd=self.repo )
        if method == "single":
            return await gs.commit_and_pr_single(
                git_ops=ops, files_changed=[ "a.py" ], commit_message=f"{method} fix", pr_title="t", pr_body="b",
                git_strategy="branch_and_pr", notify_fn=notify,
            )
        return await gs.commit_and_pr_multi(
            git_ops=ops, clusters=[ ( "c1", "t", [ "a.py" ], f"{method} fix" ) ], git_strategy="branch_and_pr",
            notify_fn=notify, pr_title="t", pr_body="b", branch_slug_hint=f"{method} fix",
        )

    async def test_single_goes_back_to_the_detached_commit( self ):
        result = await self._call( "single", AsyncMock() )
        self.assertTrue( result[ "branch_name" ] )
        self.assertTrue( result[ "commit_hash" ] )
        self._assert_back()

    async def test_multi_goes_back_to_the_detached_commit( self ):
        result = await self._call( "multi", AsyncMock() )
        self.assertEqual( len( result[ "commit_hashes" ] ), 1 )
        self._assert_back()

    async def test_single_goes_back_after_an_exception( self ):
        result = await self._call( "single", AsyncMock( side_effect=OSError( "voice down" ) ) )
        self.assertEqual( result[ "error" ], "voice down" )
        self._assert_back()


if __name__ == "__main__":
    unittest.main()
