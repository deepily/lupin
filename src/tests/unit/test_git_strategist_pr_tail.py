"""
One fix and many share the end of a branch_and_pr run: PR, checkout, error report.

Each test runs once through commit_and_pr_single and once through commit_and_pr_multi.
"""
import asyncio

import pytest

from cosa.agents.shared.git_strategist import GitStrategist


class Ops:
    """A GitOps stand-in whose push succeeds; create_pr answers or raises as told."""

    def __init__( self, pr ):
        self.pr, self.checkouts, self.pr_calls = pr, [ ], [ ]

    async def get_current_branch( self ): return "work"
    async def create_fix_branch( self, slug ): return { "success": True, "branch_name": "fix/x", "error": None }
    async def commit_and_push( self, slug, files, message ): return { "success": True, "commit_hash": "a" * 40, "error": None }
    async def commit_on_branch( self, files, message ): return { "success": True, "commit_hash": "a" * 40, "error": None }
    async def push_branch( self, slug ): return { "success": True, "error": None }
    async def checkout_branch( self, branch ): self.checkouts.append( branch )

    async def create_pr( self, slug, title, body ):
        self.pr_calls.append( ( title, body ) )
        if isinstance( self.pr, Exception ): raise self.pr
        return self.pr


def run( kind, ops, notify_error=None ):
    """Ensures: returns ( result, notes ) of one run; a note is ( message, priority )."""
    notes = [ ]

    async def notify( message, priority="low" ):
        notes.append( ( message, priority ) )
        if notify_error is not None and priority == "urgent": raise notify_error

    strategist = GitStrategist()
    if kind == "single":
        call = strategist.commit_and_pr_single( ops, [ "a.py" ], "msg", "title", "body", "branch_and_pr", notify, push_enabled=True )
    else:
        call = strategist.commit_and_pr_multi( ops, [ ( "c1", "one", [ "a.py" ], "msg" ) ], "branch_and_pr", notify, "title", "body", push_enabled=True )
    return asyncio.run( call ), notes


KINDS = pytest.mark.parametrize( "kind", [ "single", "multi" ] )


@KINDS
def test_an_opened_pr_is_reported_and_the_original_branch_is_checked_out( kind ):
    ops           = Ops( { "success": True, "pr_url": "http://pr/1", "error": None } )
    result, notes = run( kind, ops )
    assert ( result[ "git_strategy" ], result[ "pr_url" ], result[ "error" ] ) == ( "branch_and_pr", "http://pr/1", None )
    assert notes[ -1 ] == ( "PR created: http://pr/1", "low" )
    assert ops.pr_calls == [ ( "title", "body" ) ] and ops.checkouts == [ "work" ]


@KINDS
def test_a_refused_pr_leaves_the_branch_and_reports_why( kind ):
    ops           = Ops( { "success": False, "pr_url": None, "error": "gh CLI not available" } )
    result, notes = run( kind, ops )
    assert ( result[ "git_strategy" ], result[ "pr_url" ], result[ "error" ] ) == ( "branch_only", None, "gh CLI not available" )
    assert notes[ -1 ] == ( "PR creation failed: gh CLI not available (branch left for manual PR)", "high" )
    assert ops.checkouts == [ "work" ]


@KINDS
@pytest.mark.parametrize( "notify_error", [ None, RuntimeError( "no voice" ) ] )
def test_an_error_is_returned_and_announced_even_when_announcing_fails( kind, notify_error, caplog ):
    result, notes = run( kind, Ops( OSError( "boom" ) ), notify_error=notify_error )
    assert result[ "error" ] == "boom" and notes[ -1 ] == ( "Git error: boom", "urgent" )
    label = "Git strategy error" if kind == "single" else "commit_and_pr_multi error"
    assert f"{label}: boom" in caplog.text
