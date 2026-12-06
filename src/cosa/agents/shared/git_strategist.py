"""
Shared git strategy engine for agentic repair agents.

Shared by BugFixExpediter and TestFixExpediter so both read the same two git
strategies and use the same commit, branch and PR machinery.
Extracted from cosa.agents.bug_fix_expediter.orchestrator.

This module is a peer of the agent packages and does not import from any
specific agent. The caller (orchestrator) is responsible for:
  - Constructing commit messages, PR titles, PR bodies (agent-specific)
  - Providing an async `notify_fn(message, priority)` callable for voice I/O
  - Updating their own agent-specific state machine (BFEPhase, TFEPhase, etc.)
  - Updating their own agent-specific plan docs via PlanWriter

GitStrategist owns:
  - The list of allowed git strategies and the check on a configured one
  - Branch slug generation (fix/YYYY-MM-DD-{words})
  - `commit_and_pr_single` — BFE path (one commit or one branch+PR)
  - `commit_and_pr_multi` — TFE path (one branch, N commits, one PR)

See: src/rnd/v0.1.6/2026.04.10-test-fix-expediter/07-phase5-multi-cluster-git-plan.md
"""

import logging
import re
from datetime import datetime
from typing import Callable, Optional

import cosa.utils.util as cu

logger = logging.getLogger( __name__ )


GIT_STRATEGIES = ( "commit", "branch_and_pr" )


def require_git_strategy( value, ini_key ):
    """
    Return a configured git strategy, or refuse it by name.

    Requires:
        - ini_key is the name of the setting the value came from

    Ensures:
        - returns value unchanged when it is one of GIT_STRATEGIES

    Raises:
        - ValueError naming ini_key, the allowed values and the value, for anything else
    """
    if value not in GIT_STRATEGIES:
        raise ValueError( f"'{ini_key}' must be one of {', '.join( GIT_STRATEGIES )}; got {value!r}" )
    return value


class GitStrategist:
    """
    Shared engine that runs a configured git strategy.

    "commit": commit_only on the current branch.
    "branch_and_pr": a new fix branch, then a push and a PR via the gh CLI, or branch_only without gh.

    Requires:
        - debug / verbose are bool flags
        - Caller provides GitOps instance (agents own their GitOps import
          so this module stays free of BFE-specific imports)

    Ensures:
        - Never raises from public methods — failures surface via returned dict
        - Returned dict has stable schema: {git_strategy, commit_hash, branch_name, pr_url, error}
    """

    def __init__( self, debug: bool = False, verbose: bool = False ):
        self.debug   = debug
        self.verbose = verbose

    # ───── static helpers (pure — no state dependencies) ─────

    @staticmethod
    def generate_slug( text: str ) -> str:
        """
        Generate a fix/YYYY-MM-DD-{slug} branch name from text.

        Requires:
            - text is a string (may be empty or None)

        Ensures:
            - Returns string of form "fix/YYYY-MM-DD-{word1-word2-word3}"
            - At least "fix/YYYY-MM-DD-fix" if text yields no words
        """
        cleaned = re.sub( r"[^a-z0-9\s]", "", ( text or "" ).lower() )
        words   = cleaned.split()[ :3 ]
        slug    = "-".join( words ) if words else "fix"
        date_str = datetime.now().strftime( "%Y-%m-%d" )
        return f"fix/{date_str}-{slug}"

    # ───── commit_and_pr_single (BFE path) ─────

    async def commit_and_pr_single(
        self,
        git_ops,
        files_changed: list,
        commit_message: str,
        pr_title: str,
        pr_body: str,
        git_strategy: str,
        notify_fn: Callable,
        push_enabled: bool = False,
        push_flag_key: str = "bug fix expediter push fix branch enabled",
    ) -> dict:
        """
        Single-fix git strategy: commit on the current branch, or branch plus PR.

        Requires:
            - git_ops is a GitOps instance (async git/gh wrapper)
            - files_changed is a non-empty list of paths
            - commit_message, pr_title, pr_body are non-empty strings
            - git_strategy is one of GIT_STRATEGIES
            - notify_fn is async callable(message, priority="low"|"medium"|"high"|"urgent")

        Ensures:
            - Returns dict with keys: git_strategy, commit_hash, branch_name, pr_url, error
            - git_strategy in {"commit_only", "branch_and_pr", "branch_only", None}
            - Any key may be None on failure
            - Never raises
            - Any other git_strategy value runs no git command and returns the refusal in error
            - On a branch_and_pr error, checks out original branch before returning
            - branch_and_pr with push_enabled false (the default): commits on the fix branch, pushes nothing,
              opens no PR, restores the original branch; the error says so and names push_flag_key

        Args:
            git_ops: GitOps instance
            files_changed: List of files modified
            commit_message: Commit message subject+body
            pr_title: PR title (used only by branch_and_pr)
            pr_body: PR body markdown (used only by branch_and_pr)
            git_strategy: "commit" or "branch_and_pr"
            notify_fn: Async notification callable

        Returns:
            dict: {git_strategy, commit_hash, branch_name, pr_url, error}
        """
        result = {
            "git_strategy" : None,
            "commit_hash"  : None,
            "branch_name"  : None,
            "pr_url"       : None,
            "error"        : None,
        }
        original_branch = None   # set once branch_and_pr has read it; the error path goes back to it

        try:
            require_git_strategy( git_strategy, "git_strategy" )

            if git_strategy == "commit":
                commit_result = await git_ops.commit_on_branch( files_changed, commit_message )
                if commit_result[ "success" ]:
                    result[ "git_strategy" ] = "commit_only"
                    result[ "commit_hash" ]  = commit_result[ "commit_hash" ]
                    await notify_fn( f"Committed {commit_result[ 'commit_hash' ][ :8 ]}", priority="low" )
                else:
                    result[ "error" ] = commit_result[ "error" ]
                    await notify_fn( f"Commit failed: {commit_result[ 'error' ]}", priority="high" )
                return result

            # branch_and_pr: create fix branch + push + PR
            original_branch = await git_ops.get_current_branch()
            slug = self.generate_slug( commit_message )

            br_result = await git_ops.create_fix_branch( slug )
            if not br_result[ "success" ]:
                result[ "error" ] = br_result[ "error" ]
                await notify_fn( f"Branch creation failed: {br_result[ 'error' ]}", priority="high" )
                return result

            result[ "branch_name" ] = br_result[ "branch_name" ]

            if not push_enabled:
                # Flag off: keep the fix as a local commit on its branch, push nothing, open no PR.
                commit_result = await git_ops.commit_on_branch( files_changed, commit_message )
                if commit_result[ "success" ]:
                    result[ "git_strategy" ] = "commit_only"
                    result[ "commit_hash" ]  = commit_result[ "commit_hash" ]
                    result[ "error" ] = (
                        f"push disabled ({push_flag_key} is false): nothing was pushed and no pull request was opened"
                    )
                else:
                    result[ "error" ] = commit_result[ "error" ]
                await notify_fn( result[ "error" ], priority="high" )
                if original_branch:
                    await git_ops.checkout_branch( original_branch )
                return result

            push_result = await git_ops.commit_and_push( slug, files_changed, commit_message )
            if not push_result[ "success" ]:
                result[ "error" ] = push_result[ "error" ]
                await notify_fn( f"Push failed: {push_result[ 'error' ]}", priority="high" )
                if original_branch:
                    await git_ops.checkout_branch( original_branch )
                return result

            result[ "commit_hash" ] = push_result[ "commit_hash" ]
            await notify_fn( f"Pushed to {slug}", priority="low" )

            await self._open_pr_and_restore( git_ops, slug, pr_title, pr_body, original_branch, notify_fn, result )

        except Exception as e:
            await self._report_git_error( "Git strategy error", e, git_ops, original_branch, notify_fn, result )

        return result

    # ───── commit_and_pr_multi (TFE path, implemented in step 11) ─────

    async def commit_and_pr_multi(
        self,
        git_ops,
        clusters: list,
        git_strategy: str,
        notify_fn: Callable,
        pr_title: str,
        pr_body: str,
        branch_slug_hint: Optional[ str ] = None,
        push_enabled: bool = False,
        push_flag_key: str = "test fix expediter push fix branch enabled",
    ) -> dict:
        """
        Multi-cluster git strategy: one branch, N commits (one per cluster), one PR.

        Used by TFE, with the same two strategies as commit_and_pr_single. "commit" makes
        N commits on the current branch; "branch_and_pr" makes a new fix branch, N commits,
        a push and a PR. Without gh it degrades to branch_only (no PR).

        Requires:
            - git_ops is a GitOps instance
            - clusters is a non-empty list of tuples:
                (cluster_id, cluster_title, files_list, commit_message)
            - git_strategy is one of GIT_STRATEGIES
            - notify_fn is async callable(message, priority)
            - pr_title and pr_body are non-empty strings (used only by branch_and_pr)
            - branch_slug_hint is optional; when absent the slug source is "multi-cluster-" plus the cluster count

        Ensures:
            - Returns dict: {git_strategy, branch_name, commit_hashes, pr_url, error}
            - commit_hashes is a list (one hash per successful cluster commit,
              in cluster-order); length equals len(clusters) on full success,
              fewer on partial failure
            - git_strategy in {"commit_only", "branch_and_pr", "branch_only", None}
            - Any field may be None on failure; error is set
            - Never raises
            - Any other git_strategy value runs no git command and returns the refusal in error
            - On a branch_and_pr error, checks out original branch before returning
            - No successful push (push_enabled false, no push_branch, or it failed): commit_only, error set, no PR
            - push_enabled is false by default; the error then says nothing was pushed and names push_flag_key

        Args:
            git_ops: GitOps instance (async git/gh wrapper)
            clusters: List of (cluster_id, title, files, commit_message) tuples
            git_strategy: "commit" or "branch_and_pr"
            notify_fn: Async notification callable
            pr_title: PR title (branch_and_pr only)
            pr_body: PR body markdown (branch_and_pr only)
            branch_slug_hint: Optional slug hint for branch naming

        Returns:
            dict: {git_strategy, branch_name, commit_hashes, pr_url, error}
        """
        result = {
            "git_strategy"  : None,
            "branch_name"   : None,
            "commit_hashes" : [],
            "pr_url"        : None,
            "error"         : None,
        }

        if not clusters:
            result[ "error" ] = "commit_and_pr_multi called with empty clusters list"
            return result

        original_branch = None   # set once branch_and_pr has read it; the error path goes back to it

        try:
            require_git_strategy( git_strategy, "git_strategy" )

            if git_strategy == "commit":
                # N sequential commits on the current branch
                for cluster_id, _title, files, commit_message in clusters:
                    if not files:
                        await notify_fn(
                            f"Cluster {cluster_id}: no files to commit (skipping)",
                            priority="low",
                        )
                        continue

                    commit_result = await git_ops.commit_on_branch( files, commit_message )
                    if commit_result[ "success" ]:
                        result[ "commit_hashes" ].append( commit_result[ "commit_hash" ] )
                        await notify_fn(
                            f"Cluster {cluster_id}: committed {commit_result[ 'commit_hash' ][ :8 ]}",
                            priority="low",
                        )
                    else:
                        result[ "error" ] = commit_result[ "error" ]
                        await notify_fn(
                            f"Cluster {cluster_id}: commit failed: {commit_result[ 'error' ]}",
                            priority="high",
                        )
                        # Continue committing remaining clusters — partial progress
                        # is better than none. Caller decides what to do with
                        # partial commit_hashes.

                if result[ "commit_hashes" ]:
                    result[ "git_strategy" ] = "commit_only"
                return result

            # branch_and_pr: create branch, N commits, push, PR
            original_branch = await git_ops.get_current_branch()

            slug_source = branch_slug_hint or f"multi-cluster-{len( clusters )}"
            slug = self.generate_slug( slug_source )

            br_result = await git_ops.create_fix_branch( slug )
            if not br_result[ "success" ]:
                result[ "error" ] = br_result[ "error" ]
                await notify_fn(
                    f"Branch creation failed: {br_result[ 'error' ]}",
                    priority="high",
                )
                return result

            result[ "branch_name" ] = br_result[ "branch_name" ]

            # Make N commits on the new branch. GitOps.commit_and_push expects a
            # slug + files + message — but it commits AND pushes on every call.
            # For multi-commit batches we want to commit each cluster separately
            # and push ONCE at the end. We do that via the lower-level commit_on_branch
            # (already on the new branch after create_fix_branch), then a single
            # explicit push at the end.
            for cluster_id, _title, files, commit_message in clusters:
                if not files:
                    await notify_fn(
                        f"Cluster {cluster_id}: no files to commit (skipping)",
                        priority="low",
                    )
                    continue

                commit_result = await git_ops.commit_on_branch( files, commit_message )
                if commit_result[ "success" ]:
                    result[ "commit_hashes" ].append( commit_result[ "commit_hash" ] )
                    await notify_fn(
                        f"Cluster {cluster_id}: committed {commit_result[ 'commit_hash' ][ :8 ]}",
                        priority="low",
                    )
                else:
                    result[ "error" ] = commit_result[ "error" ]
                    await notify_fn(
                        f"Cluster {cluster_id}: commit failed: {commit_result[ 'error' ]}",
                        priority="high",
                    )
                    # Same partial-progress behavior

            if not result[ "commit_hashes" ]:
                # Nothing committed — roll back branch and return
                if original_branch:
                    await git_ops.checkout_branch( original_branch )
                return result

            # Push the branch. GitOps.commit_and_push commits AND pushes, so after separate
            # commits only a dedicated push_branch can push. When the caller's flag is off,
            # or git_ops has no push_branch, nothing was pushed: say so and open no PR
            # (row c07aef9f).
            push_ok = False
            if not push_enabled:
                result[ "error" ] = (
                    f"push disabled ({push_flag_key} is false): nothing was pushed and no pull request was opened"
                )
                await notify_fn( result[ "error" ], priority="high" )
            elif hasattr( git_ops, "push_branch" ):
                push_result = await git_ops.push_branch( slug )
                if push_result.get( "success" ):
                    push_ok = True
                else:
                    result[ "error" ] = push_result.get( "error" )
                    await notify_fn(
                        f"Push failed: {push_result.get( 'error' )}",
                        priority="high",
                    )
            else:
                result[ "error" ] = "git_ops has no push_branch: nothing was pushed, so no PR was opened"
                await notify_fn( result[ "error" ], priority="high" )

            if not push_ok:
                # Branch + local commits exist but push failed — restore branch
                if original_branch:
                    await git_ops.checkout_branch( original_branch )
                result[ "git_strategy" ] = "commit_only"   # effectively local-only
                return result

            await notify_fn( f"Pushed {len( result[ 'commit_hashes' ] )} commit(s) to {slug}", priority="low" )

            await self._open_pr_and_restore( git_ops, slug, pr_title, pr_body, original_branch, notify_fn, result )

        except Exception as e:
            await self._report_git_error( "commit_and_pr_multi error", e, git_ops, original_branch, notify_fn, result )

        return result

    # ───── the end both strategies share ─────

    async def _open_pr_and_restore( self, git_ops, slug: str, pr_title: str, pr_body: str, original_branch: str, notify_fn: Callable, result: dict ) -> None:
        """
        Open the pull request for a pushed fix branch, then go back to the original branch.

        Requires:
            - the branch named by slug is already pushed
            - result holds git_strategy, pr_url and error

        Ensures:
            - on success result holds branch_and_pr and the PR URL
            - on failure result holds branch_only and the error, and the branch is left for a manual PR
            - the original branch is checked out when its name is not empty

        Raises:
            - whatever git_ops or notify_fn raises
        """
        pr_result = await git_ops.create_pr( slug, pr_title, pr_body )
        if pr_result[ "success" ]:
            result[ "git_strategy" ] = "branch_and_pr"
            result[ "pr_url" ]       = pr_result[ "pr_url" ]
            await notify_fn( f"PR created: {pr_result[ 'pr_url' ]}", priority="low" )
        else:
            # gh missing or PR creation failed — degrade to branch_only
            result[ "git_strategy" ] = "branch_only"
            result[ "error" ]        = pr_result.get( "error" )
            await notify_fn( f"PR creation failed: {pr_result.get( 'error' )} (branch left for manual PR)", priority="high" )

        if original_branch:
            await git_ops.checkout_branch( original_branch )

    async def _report_git_error( self, label: str, error: Exception, git_ops, original_branch: Optional[ str ], notify_fn: Callable, result: dict ) -> None:
        """
        Record an unexpected git error, go back to the original branch, notify urgently.

        Ensures:
            - result[ "error" ] is the error's text and the log line starts with label
            - original_branch is checked out when its name is not empty, before the notification
            - a checkout that raises or reports failure is logged; result[ "error" ] keeps the first error
            - never raises: errors from git_ops and notify_fn are caught
        """
        logger.error( f"{label}: {error}" )
        result[ "error" ] = str( error )
        if original_branch:
            try:
                restored = await git_ops.checkout_branch( original_branch )
                if not restored[ "success" ]:
                    logger.error( f"{label}: could not go back to {original_branch}: {restored[ 'error' ]}" )
            except Exception as restore_error:
                logger.error( f"{label}: could not go back to {original_branch}: {restore_error}" )
        try:
            await notify_fn( f"Git error: {error}", priority="urgent" )
        except Exception:
            pass  # notify_fn itself errored — swallow


def quick_smoke_test():
    """Quick smoke test for shared GitStrategist (pure-logic checks, no network)."""
    cu.print_banner( "Shared GitStrategist Smoke Test", prepend_nl=True )

    try:
        # 1: require_git_strategy
        assert require_git_strategy( "commit", "k" ) == "commit"
        assert require_git_strategy( "branch_and_pr", "k" ) == "branch_and_pr"
        try:
            require_git_strategy( "push", "k" )
            raise AssertionError( "an unknown git strategy was accepted" )
        except ValueError as e:
            assert "'k'" in str( e ) and "'push'" in str( e )
        print( "✓ require_git_strategy works" )

        # 2: generate_slug
        slug = GitStrategist.generate_slug( "Fix null pointer in auth module" )
        assert slug.startswith( "fix/" )
        assert "null-pointer-in" in slug or "fix-null-pointer" in slug
        print( f"✓ generate_slug works: {slug}" )

        slug2 = GitStrategist.generate_slug( "" )
        assert slug2.endswith( "-fix" )
        print( f"✓ generate_slug empty: {slug2}" )

        slug3 = GitStrategist.generate_slug( "!!!weird---chars!!!" )
        assert slug3.startswith( "fix/" )
        print( f"✓ generate_slug punctuation: {slug3}" )

        # 3: Constructor
        gs = GitStrategist( debug=True, verbose=False )
        assert gs.debug is True
        assert gs.verbose is False
        print( "✓ Constructor works" )

        # 4: commit_and_pr_multi — empty clusters answer with an error dict, never a raise
        import asyncio
        async def test_multi_empty():
            gs2 = GitStrategist( debug=False )
            return await gs2.commit_and_pr_multi( None, [], "commit", None, "", "" )

        empty = asyncio.run( test_multi_empty() )
        assert empty[ "git_strategy" ] is None and empty[ "commit_hashes" ] == [], "empty clusters → nothing done"
        assert "empty clusters" in empty[ "error" ], "empty clusters → error names the cause"
        print( "✓ commit_and_pr_multi empty clusters returns an error dict" )

        # 5: commit_and_pr_multi with "commit" — one commit per cluster on the current branch
        class FakeGitOps:
            def __init__( self ): self.committed = []
            async def commit_on_branch( self, files, message ):
                self.committed.append( ( files, message ) )
                return { "success": True, "commit_hash": f"hash{len( self.committed )}00000000", "error": None }

        async def fake_notify( message, priority="low" ): pass

        async def test_multi_commit():
            ops = FakeGitOps()
            clusters = [ ( "c1", "one", [ "a.py" ], "msg one" ), ( "c2", "two", [ "b.py" ], "msg two" ) ]
            res = await GitStrategist( debug=False ).commit_and_pr_multi( ops, clusters, "commit", fake_notify, "", "" )
            return ops, res

        ops, res = asyncio.run( test_multi_commit() )
        assert res[ "git_strategy" ] == "commit_only" and res[ "error" ] is None
        assert res[ "commit_hashes" ] == [ "hash100000000", "hash200000000" ], "one hash per cluster, in order"
        assert [ m for _f, m in ops.committed ] == [ "msg one", "msg two" ]
        print( "✓ commit_and_pr_multi \"commit\" commits each cluster in order" )

        print( "\n✓ Shared GitStrategist smoke test completed successfully" )

    except Exception as e:
        print( f"\n✗ Smoke test failed: {e}" )
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    quick_smoke_test()
