"""The hourly duplicate check: branch, usage, rate limit, back-off, the slot and the alerts."""
import asyncio
import datetime
import json

import pytest

from cosa.config.app_timezone import format_app_time

from cosa.repo.doc_lint import model_transport as mt
from cosa.repo.duplicate_check import errors as err
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import duplicate_check_filing as ff
from lupin_mcp import duplicate_check_history as hist
from tests.unit.test_duplicate_check_daily import NOW, FakeClient, commit, git, history, parts_of, repo   # noqa: F401  (repo is a fixture)
from tests.unit.test_duplicate_check_score_run import FakeBackend
from tests.unit.test_librarian_tick import cron   # noqa: F401  (fixture: the fake crontab and the fake lock)


# Lupin's repo context, the three fields the filing reads.
CONTEXT = { "task_project": "lupin", "title_prefix": "[LUPIN]", "accountable_manager": "cheech" }

class LimitedBackend( FakeBackend ):
    """A backend whose service refuses every call for its rate limit."""

    async def complete( self, model, system_prompt, user_prompt ):
        self.calls += 1
        raise mt.ModelRateLimited( "usage limit reached" )


class DeadLoginBackend( FakeBackend ):
    """A backend whose Claude login has expired, so every call fails on it."""

    async def complete( self, model, system_prompt, user_prompt ):
        self.calls += 1
        raise mt.ModelLoginExpired( "Failed to authenticate" )


class Meter:
    """A usage tally that grows by 10 calls' worth of tokens every time it is read after a call."""

    def __init__( self ): self.reads = 0

    def __call__( self ):
        self.reads += 1
        return { "calls": self.reads * 3, "input_tokens": self.reads * 5, "output_tokens": self.reads * 7, "cache_creation_input_tokens": self.reads * 100,
                 "cache_read_input_tokens": self.reads * 11, "cost_usd": self.reads * 0.12345 }


class Hooks:
    """Notifier stand-ins that remember what they were sent."""

    def __init__( self ): self.sent = []

    def hook( self, name ): return lambda spoken, abstract: self.sent.append( ( name, spoken, abstract ) ) or True


def test_a_rate_limited_call_is_counted_and_every_later_call_is_refused_without_reaching_the_service():
    inner = LimitedBackend()
    count = dd.Counting( inner )
    with pytest.raises( mt.ModelRateLimited, match="usage limit" ): asyncio.run( count.complete( "m", "s", "u" ) )
    with pytest.raises( mt.ModelRateLimited, match="no further call" ): asyncio.run( count.complete( "m", "s", "u" ) )
    assert ( count.calls, count.limited, inner.calls ) == ( 1, 1, 1 )


def test_a_dead_login_is_counted_as_failed_not_limited_and_stops_the_run_after_one_call():
    inner = DeadLoginBackend()
    count = dd.Counting( inner )
    with pytest.raises( mt.ModelLoginExpired, match="Failed to authenticate" ): asyncio.run( count.complete( "m", "s", "u" ) )
    with pytest.raises( mt.ModelLoginExpired, match="no further call" ): asyncio.run( count.complete( "m", "s", "u" ) )
    assert ( count.calls, count.limited, count.failed, inner.calls ) == ( 1, 0, 1, 1 )


def test_the_plan_limit_error_from_the_real_transport_is_counted_as_limited_and_stops_the_run_after_one_call():
    from tests.unit.test_model_transport_claude_usage import REAL_PLAN_LIMIT, result
    async def fake( prompt, options ): yield result( None, None, error=True, text=REAL_PLAN_LIMIT )
    count = dd.Counting( dd.proof_cli.judge.MaxPlanBackend( query_fn=fake ) )
    with pytest.raises( mt.ModelRateLimited, match="reached your Fable limit" ): asyncio.run( count.complete( "m", "s", "u" ) )
    with pytest.raises( mt.ModelRateLimited, match="no further call" ): asyncio.run( count.complete( "m", "s", "u" ) )
    assert ( count.calls, count.limited ) == ( 1, 1 )


def test_branch_auto_names_the_newest_wip_branch_by_tip_time_and_otherwise_main( repo ):
    commit( repo, { "a.py": "x = 1\n" }, "base", 48 )
    assert dd.resolve_branch( repo, "auto" ) == "main", "no wip branch exists"
    git( repo, "branch", "wip-old" )
    git( repo, "checkout", "-q", "-b", "wip-new" )
    commit( repo, { "b.py": "y = 2\n" }, "newer", 1 )
    git( repo, "checkout", "-q", "-b", "other-newest" )
    commit( repo, { "c.py": "z = 3\n" }, "newest of all", 0 )
    assert dd.resolve_branch( repo, "auto" ) == "wip-new", "a branch outside wip-* is never chosen, however new"
    assert dd.resolve_branch( repo, "wip-old" ) == "wip-old" and dd.resolve_branch( repo, "main" ) == "main", "a named branch is kept as given"


def test_the_usage_since_is_the_difference_with_the_cost_rounded():
    before = { "calls": 1, "input_tokens": 10, "cost_usd": 0.1 }
    assert dd.usage_since( before, { "calls": 4, "input_tokens": 25, "cost_usd": 0.3500004 } ) == { "calls": 3, "input_tokens": 15, "cost_usd": 0.25 }


def line( status="ok", at="2026-11-07T12:00:00-05:00", until=None, **over ):
    """Ensures: returns a history line of the daily mode."""
    return { **hist.line_of( { "status": status, "trigger": "cron", "started_at": at, "carried": [], "backoff_until": until, **over }, "x.json" ) }


def test_the_back_off_holds_while_the_newest_unskipped_run_names_a_later_time( tmp_path ):
    now = datetime.datetime.fromisoformat( "2026-11-07T12:30:00-05:00" )
    assert dd.backoff_until( tmp_path, now ) is None, "no history"
    hist.append_line( tmp_path, line( until="2026-11-07T13:30:00-05:00" ) )
    assert dd.backoff_until( tmp_path, now ) == "2026-11-07T13:30:00-05:00"
    hist.append_line( tmp_path, line( status="skipped", at="2026-11-07T12:20:00-05:00" ) )
    assert dd.backoff_until( tmp_path, now ) == "2026-11-07T13:30:00-05:00", "a skipped run in between does not end the back-off"
    assert dd.backoff_until( tmp_path, now + datetime.timedelta( hours=2 ) ) is None, "past its time it no longer holds"
    hist.append_line( tmp_path, line( at="2026-11-07T12:25:00-05:00" ) )
    assert dd.backoff_until( tmp_path, now ) is None, "a later run with no limit clears it"


def test_a_run_records_the_branch_the_backlog_total_and_the_tokens_the_calls_used( repo, tmp_path ):
    history( repo )
    meter = Meter()
    doc   = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts_of( tmp_path, usage=meter ), branch="main" )
    assert ( doc[ "branch" ], doc[ "backlog_total" ], doc[ "rate_limited" ], doc[ "backoff_until" ] ) == ( "main", 3, 0, None )
    assert doc[ "usage" ] == { "calls": 3, "input_tokens": 5, "output_tokens": 7, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 11, "cost_usd": 0.1235 }
    row = hist.read_lines( tmp_path / "io" / "duplicate-check-daily" )[ 0 ]
    assert ( row[ "branch" ], row[ "backlog_total" ], row[ "cache_creation_tokens" ], row[ "cache_read_tokens" ], row[ "usage_calls" ] ) == ( "main", 3, 100, 11, 3 )


def test_a_rate_limit_carries_the_work_records_the_limit_and_skips_the_next_slot_then_resumes( repo, tmp_path ):
    history( repo )
    limited = parts_of( tmp_path, backend=LimitedBackend() )
    doc     = dd.run( repo, NOW, "cron", 10, "/bin/claude", limited )
    assert doc[ "status" ] == "carried" and doc[ "rate_limited" ] >= 1 and len( doc[ "left_to_judge" ] ) == 3 and doc[ "judged" ] == 0
    assert doc[ "backoff_until" ] == ( NOW + datetime.timedelta( seconds=dd.BACKOFF_SECONDS ) ).isoformat()
    skipped = dd.run( repo, NOW + datetime.timedelta( hours=1 ), "cron", 10, "/bin/claude", parts_of( tmp_path ) )
    assert skipped[ "status" ] == "skipped" and "backing off" in skipped[ "note" ] and skipped[ "judge_calls" ] == 0 and skipped[ "judged" ] is None
    later = dd.run( repo, NOW + datetime.timedelta( hours=2 ), "cron", 10, "/bin/claude", parts_of( tmp_path ) )
    assert later[ "status" ] == "ok" and later[ "judged" ] == 3


def test_a_failed_judging_stage_still_records_the_usage_and_the_count_of_limited_calls( repo, tmp_path, monkeypatch ):
    history( repo )
    monkeypatch.setattr( dd.pipeline, "judge_all", lambda *a, **k: ( _ for _ in () ).throw( RuntimeError( "boom" ) ) )
    doc = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts_of( tmp_path, usage=Meter() ) )
    assert doc[ "status" ] == "failed" and doc[ "stage" ] == dd.STAGE_JUDGING and doc[ "usage" ][ "calls" ] == 3 and doc[ "rate_limited" ] == 0


def test_the_chunk_fills_four_fifths_of_an_hour_at_the_measured_speed_and_never_passes_the_ceiling( tmp_path ):
    assert dd.chunk_for( tmp_path, 5000 ) == 822, "no history: 3.5 seconds a call"
    assert dd.chunk_for( tmp_path, 800 ) == 800
    hist.append_line( tmp_path, line( judge_calls=100, elapsed_seconds=720.0 ) )       # 7.2 seconds a call
    assert dd.chunk_for( tmp_path, 5000 ) == 400
    assert dd.chunk_for( tmp_path, 0 ) == 1, "at least one call"


def adaptive_args( repo, tmp_path, parts, ceiling=10 ):
    """Ensures: returns adaptive_run's positional arguments."""
    return ( repo, NOW, "cron", "/bin/claude", parts, "main", 4, ceiling )


def test_the_hourly_slot_with_work_owed_judges_it_and_with_the_chunk_spent_leaves_the_baseline_alone( repo, tmp_path ):
    history( repo )
    hooks = Hooks()
    parts = parts_of( tmp_path, noter=hooks.hook( "noter" ), urgent=hooks.hook( "urgent" ) )
    docs  = dd.adaptive_run( *adaptive_args( repo, tmp_path, parts, ceiling=2 ) )
    assert [ d[ "mode" ] for d in docs ] == [ "daily" ] and docs[ 0 ][ "status" ] == "carried" and docs[ 0 ][ "judge_calls" ] == 2
    assert [ s[ 0 ] for s in hooks.sent ] == [ "noter" ] and "Duplicate check daily run" in hooks.sent[ 0 ][ 1 ]


def test_the_hourly_slot_gives_the_baseline_what_the_daily_work_left_once_the_daily_work_is_clear( repo, tmp_path, monkeypatch ):
    history( repo )
    monkeypatch.setattr( dd, "MIN_BASELINE_CALLS", 1 )
    parts = parts_of( tmp_path )
    docs  = dd.adaptive_run( *adaptive_args( repo, tmp_path, parts, ceiling=10 ) )
    assert [ d[ "mode" ] for d in docs ] == [ "daily", "baseline" ] and docs[ 0 ][ "status" ] == "ok"
    assert docs[ 1 ][ "ceiling" ] == 10 - docs[ 0 ][ "judge_calls" ] and docs[ 1 ][ "branch" ] == "main"
    assert len( list( ( tmp_path / "io" / "duplicate-check-daily" ).glob( "*.json" ) ) ) >= 4, "two result files with distinct names, last-success and baseline.json"
    lines = hist.read_lines( tmp_path / "io" / "duplicate-check-daily" )
    assert [ l[ "mode" ] for l in lines ] == [ "daily", "baseline" ] and lines[ 0 ][ "run_file" ] != lines[ 1 ][ "run_file" ]


def test_the_hourly_slot_runs_no_baseline_when_it_is_complete_or_the_leftover_is_below_the_floor( repo, tmp_path, monkeypatch ):
    history( repo )
    folder = tmp_path / "io" / "duplicate-check-daily"
    dd.write_json( folder / dd.BASELINE, { "status": dd.BASELINE_DONE } )
    monkeypatch.setattr( dd, "MIN_BASELINE_CALLS", 1 )
    assert [ d[ "mode" ] for d in dd.adaptive_run( *adaptive_args( repo, tmp_path, parts_of( tmp_path ) ) ) ] == [ "daily" ]
    ( folder / dd.BASELINE ).unlink()
    monkeypatch.setattr( dd, "MIN_BASELINE_CALLS", 100 )
    assert [ d[ "mode" ] for d in dd.adaptive_run( repo, NOW + datetime.timedelta( hours=1 ), "cron", "/bin/claude", parts_of( tmp_path ), "main", 4, 10 ) ] == [ "daily" ]


def test_the_hourly_slot_with_nothing_owed_and_nothing_left_is_quiet( repo, tmp_path, monkeypatch ):
    history( repo )
    monkeypatch.setattr( dd, "MIN_BASELINE_CALLS", 10**6 )
    hooks = Hooks()
    parts = parts_of( tmp_path, noter=hooks.hook( "noter" ), urgent=hooks.hook( "urgent" ) )
    dd.adaptive_run( *adaptive_args( repo, tmp_path, parts ) )
    hooks.sent.clear()
    dd.adaptive_run( repo, NOW + datetime.timedelta( hours=1 ), "cron", "/bin/claude", parts, "main", 4, 10 )
    assert hooks.sent == [], "no calls, and the backlog is only the baseline, never measured: the note would say nothing but unknown"


def test_a_failed_run_sends_one_urgent_alert_and_a_branch_guard_refusal_sends_none_of_its_own( repo, tmp_path ):
    history( repo )
    hooks = Hooks()
    parts = parts_of( tmp_path, noter=hooks.hook( "noter" ), urgent=hooks.hook( "urgent" ), version_fn=lambda p: None )
    dd.adaptive_run( *adaptive_args( repo, tmp_path, parts ) )
    assert [ s[ 0 ] for s in hooks.sent ].count( "urgent" ) == 1 and "claude_binary" in hooks.sent[ 0 ][ 1 ]
    folder = tmp_path / "io" / "duplicate-check-daily"
    refusal = { "status": "failed", "trigger": "cron", "mode": "daily", "started_at": "2026-11-07T12:00:00-05:00", "stage": "branch_guard", "refusal": "stale_branch" }
    hooks.sent.clear()
    dd.announce( parts, folder, [ refusal ], NOW, None )
    assert [ s for s in hooks.sent if s[ 0 ] == "urgent" ] == []


def test_a_projected_zero_date_that_moves_more_than_a_day_later_sends_an_urgent_alert( repo, tmp_path ):
    history( repo )
    hooks = Hooks()
    folder = tmp_path / "io" / "duplicate-check-daily"
    parts = parts_of( tmp_path, urgent=hooks.hook( "urgent" ) )
    dd.run( repo, NOW, "cron", 10, "/bin/claude", parts )
    dd.announce( parts, folder, [], NOW + datetime.timedelta( minutes=5 ), "2020-01-01" )
    assert [ s[ 0 ] for s in hooks.sent ] == [ "urgent" ] and "2020.01.01" in hooks.sent[ 0 ][ 1 ]


def test_a_missing_or_broken_hook_changes_nothing_about_the_run( repo, tmp_path ):
    history( repo )
    def broken( spoken, abstract ): raise OSError( "down" )
    docs = dd.adaptive_run( *adaptive_args( repo, tmp_path, parts_of( tmp_path, noter=broken, urgent=broken ), ceiling=2 ) )
    assert docs[ 0 ][ "status" ] == "carried"
    assert dd.adaptive_run( repo, NOW + datetime.timedelta( hours=1 ), "cron", "/bin/claude", parts_of( tmp_path ), "main", 4, 10 )[ 0 ][ "status" ] == "ok", "no hooks at all"


def test_the_exit_code_is_three_for_a_refusal_one_for_a_failure_and_otherwise_zero():
    assert dd.exit_code( [ { "status": "ok" } ] ) == 0 and dd.exit_code( [ { "status": "ok" }, { "status": "failed" } ] ) == 1
    assert dd.exit_code( [ { "status": "failed", "refusal": "stale_branch" }, { "status": "failed" } ] ) == dd.REFUSED_EXIT and dd.exit_code( [ { "status": "skipped" } ] ) == 0


def test_the_live_urgent_and_note_hooks_post_at_their_own_priority():
    seen = []
    def query( base, key, path, params ): seen.append( params ); return 200, ""
    kwargs = dict( environ={ }, query=query, api_key=lambda: "k", target_of=lambda e: "rick@x" )
    assert dd.live_urgent( "s", "a", **kwargs ) is True and dd.live_noter( "s", "a", **kwargs ) is True
    assert [ ( p[ "priority" ], p[ "type" ] ) for p in seen ] == [ ( "urgent", "alert" ), ( "low", "progress" ) ]


def test_the_hourly_cron_lines_run_adaptively_each_hour_from_ten_to_ten_and_at_the_reboot_with_no_baseline_line():
    lines = dd.cron_lines( "/r", "/py", "/log", None, "/bin/claude", branch="auto", ceiling=800, baseline=True, adaptive=True )
    assert len( lines ) == 2 and all( l.endswith( dd.CRON_TAG ) and "--adaptive" in l and "--ceiling 800" in l and "--branch auto" in l for l in lines )
    assert lines[ 0 ].startswith( "0 10-22 * * * " ) and "--trigger cron" in lines[ 0 ] and "--trigger reboot" in lines[ 1 ] and "--baseline" not in " ".join( lines )


def test_main_installs_the_adaptive_lines_and_refuses_an_adaptive_run_without_a_ceiling_or_with_the_baseline( tmp_path, cron ):
    from tests.unit.test_duplicate_check_daily import cron_main
    code, out, _ = cron_main( tmp_path, [ "--print-install", "--ceiling", "800", "--adaptive", "--branch", "auto", "--claude-cli-path", "/bin/claude", "--python", "/py" ], cron )
    assert code == 0 and out[ 0 ].count( dd.CRON_TAG ) == 2 and "--adaptive" in out[ 0 ]
    with pytest.raises( SystemExit ): dd.main( [ "--cap", "5", "--adaptive", "--root", "." ] )
    with pytest.raises( SystemExit ): dd.main( [ "--ceiling", "5", "--adaptive", "--baseline", "--root", "." ] )


def test_main_runs_the_hourly_slot_on_the_resolved_branch_and_prints_every_document( repo, tmp_path, monkeypatch ):
    history( repo )
    git( repo, "checkout", "-q", "-b", "wip-now" )
    monkeypatch.setattr( dd.model_transport, "configure", lambda path=None: None )
    out = []
    rc  = dd.main( [ "--ceiling", "10", "--adaptive", "--branch", "auto", "--root", str( repo ), "--claude-cli-path", "/bin/claude" ], parts=parts_of( tmp_path ), now=NOW, out=out.append )
    docs = json.loads( out[ 0 ] )
    assert rc == 0 and docs[ 0 ][ "branch" ] == "wip-now" and docs[ 0 ][ "status" ] == "ok"
    monkeypatch.setattr( dd, "adaptive_run", lambda *a: [ { "status": "failed" } ] )
    assert dd.main( [ "--ceiling", "10", "--adaptive", "--root", str( repo ), "--claude-cli-path", "/bin/claude" ], parts=parts_of( tmp_path ), now=NOW, out=out.append ) == 1
    assert json.loads( out[ 1 ] ) == [ { "status": "failed" } ]



class Board:
    """A task-store client stand-in: a board page and a held page."""

    def __init__( self, board, held, cut=False, held_ok=True, boom=False ):
        self.board, self.held, self.cut, self.held_ok, self.boom, self.asked, self.keys = board, held, cut, held_ok, boom, [], []

    def read_api_key( self ): return "own"

    def fetch_board( self, settings, api_key, max_rows ):
        self.keys.append( api_key )
        if self.boom: raise RuntimeError( "HTTP 401" )
        return self.board, self.cut

    def query_tasks( self, settings, api_key, params ):
        self.keys.append( api_key )
        self.asked.append( params )
        return self.held_ok, 200, { "tasks": self.held if not params[ "offset" ] else [], "has_more": len( self.held ) > 0 and not params[ "offset" ] }


def row( rid, status, key="epic:dupcheck-run-0123456789abcdef", by="cheech (duplicate-check-daily)", project="lupin" ):
    return { "id": rid, "status": status, "created_by": by, "correlation_key": key, "project": project }


def test_the_store_count_finds_the_rows_that_carry_the_mark_held_ones_included_and_counts_the_open_ones():
    board = Board( [ row( "a", "done" ), row( "b", "queued" ), row( "c", "queued", key="epic:wiki-librarian", by="Cheech 1" ), row( "e", "queued", key=None ) ],
                   [ row( "d", "not_approved", key="epic:dupcheck-3cb0a1e7dd0eb7e4", by="duplicate-check-daily" ), row( "b", "queued" ) ] )
    assert dd.live_rows_by_mark( { }, "k", board ) == { "found": 3, "open": 2 }, "a row on both lists counts once; another job's key and no key are not counted"
    assert board.asked[ 0 ][ "status" ] == "not_approved" and board.asked[ -1 ][ "offset" ] == 2
    assert set( board.keys ) == { "k" }, "every read carries the key it was given"
    other = Board( [ ], [ ] )
    dd.live_rows_by_mark( { }, None, other )
    assert set( other.keys ) == { "own" }, "no key given: the client's own key is read once and used for every read"



def test_the_held_rows_are_read_through_the_shared_pager( monkeypatch ):
    from lupin_cli.claude_code.hooks.lib import task_store_client as tsc
    seen = [ ]
    real = tsc.query_all_pages
    monkeypatch.setattr( tsc, "query_all_pages", lambda *a, **k: seen.append( ( a[ 2 ], k[ "query" ].__self__ ) ) or real( *a, **k ) )
    board = Board( [ ], [ row( "d", "not_approved" ) ] )
    assert dd.live_rows_by_mark( { }, "k", board ) == { "found": 1, "open": 1 }
    assert seen == [ ( { "status": "not_approved", "project": "lupin" }, board ) ]

def test_the_store_count_is_none_when_the_store_cannot_be_read_in_full( monkeypatch ):
    assert dd.live_rows_by_mark( { }, "k", Board( [ ], [ ], cut=True ) ) is None, "a truncated board is no answer"
    assert dd.live_rows_by_mark( { }, "k", Board( [ ], [ ], held_ok=False ) ) is None
    assert dd.live_rows_by_mark( { }, "k", Board( [ ], [ ], boom=True ) ) is None
    stalled, calls = Board( [ ], [ ] ), [ ]
    def stalled_page( settings, api_key, params ):
        """Ensures: answers "more pages, no rows" and records the call; a second call raises."""
        calls.append( params )
        if len( calls ) > 1: raise AssertionError( "the held read was asked twice: the pager is looping on a stalled page" )
        return True, 200, { "tasks": [ ], "has_more": True }
    stalled.query_tasks = stalled_page
    assert dd.live_rows_by_mark( { }, "k", stalled ) is None, "a held page that says has_more with no rows is a short read, not a count"
    assert len( calls ) == 1, "the pager stops at the stalled page; the function swallows exceptions, so the count of calls is the witness"
    from lupin_cli.claude_code.hooks.lib import task_store_settings
    monkeypatch.setattr( task_store_settings, "load_task_store_settings", lambda: { } )
    assert dd.live_rows_by_mark( None, None, Board( [ ], [ ], boom=True ) ) is None, "settings are loaded when none are given, and a failing read gives no count"


def test_the_job_summary_is_rewritten_after_each_invocation_with_the_store_count_and_a_failed_write_is_printed( repo, tmp_path, monkeypatch, capsys ):
    history( repo )
    monkeypatch.setattr( dd.model_transport, "configure", lambda path=None: None )
    folder = tmp_path / "io" / "duplicate-check-daily"
    argv   = [ "--cap", "10", "--root", str( repo ), "--claude-cli-path", "/bin/claude" ]
    assert dd.main( argv, parts=parts_of( tmp_path, rows_by_mark=lambda: { "found": 5, "open": 2 } ), now=NOW, out=lambda t: None ) == 0
    fix = json.loads( ( folder / "job-summary.json" ).read_text() )[ "fix_debt" ]
    assert ( fix[ "found_by_mark" ], fix[ "open_by_mark" ], fix[ "filed_in_ledger" ], fix[ "gap" ] ) == ( 5, 2, 0, -5 )
    def broken(): raise OSError( "store down" )
    assert dd.main( argv, parts=parts_of( tmp_path, rows_by_mark=broken ), now=NOW + datetime.timedelta( hours=1 ), out=lambda t: None ) == 0
    fix = json.loads( ( folder / "job-summary.json" ).read_text() )[ "fix_debt" ]
    assert ( fix[ "found_by_mark" ], fix[ "gap" ] ) == ( None, None ), "an unread store is a null, never a zero"
    monkeypatch.setattr( dd.status_mod, "write_job_summary", lambda f, n, r, own_mark: ( _ for _ in () ).throw( OSError( "disk full" ) ) )
    assert dd.main( argv, parts=parts_of( tmp_path ), now=NOW + datetime.timedelta( hours=2 ), out=lambda t: None ) == 0
    assert "the job summary was not written: OSError: disk full" in capsys.readouterr().err


def hooked( tmp_path, **over ):
    """Ensures: returns the parts with both notifier stand-ins, and the hooks that log them."""
    hooks = Hooks()
    return parts_of( tmp_path, noter=hooks.hook( "noter" ), urgent=hooks.hook( "urgent" ), **over ), hooks


def test_a_rate_limited_slot_sends_an_urgent_alert_and_the_next_skipped_slot_says_it_is_backing_off_and_until_when( repo, tmp_path ):
    history( repo )
    parts, hooks = hooked( tmp_path, backend=LimitedBackend() )
    docs = dd.adaptive_run( repo, NOW, "cron", "/bin/claude", parts, "main", 4, 100 )
    assert len( docs ) == 1 and docs[ 0 ][ "status" ] == "carried", "a limited daily run is not followed by a baseline run, though most of the chunk is left"
    urgent = [ s for s in hooks.sent if s[ 0 ] == "urgent" ]
    assert len( urgent ) == 1 and "hit the rate limit" in urgent[ 0 ][ 1 ] and format_app_time( docs[ 0 ][ "backoff_until" ] ) in urgent[ 0 ][ 1 ]
    hooks.sent.clear()
    skipped = dd.adaptive_run( repo, NOW + datetime.timedelta( hours=1 ), "cron", "/bin/claude", parts, "main", 4, 100 )
    assert len( skipped ) == 1 and skipped[ 0 ][ "status" ] == "skipped", "a skipped slot is not followed by a baseline run"
    assert [ s[ 0 ] for s in hooks.sent ] == [ "noter" ] and "slot skipped: backing off after a rate limit until" in hooks.sent[ 0 ][ 1 ]


def test_a_failed_daily_run_is_not_followed_by_a_baseline_run_however_much_of_the_chunk_is_left( repo, tmp_path ):
    history( repo )
    docs = dd.adaptive_run( repo, NOW, "cron", "/bin/claude", parts_of( tmp_path, version_fn=lambda p: None ), "main", 4, 100 )
    assert [ ( d[ "mode" ], d[ "status" ] ) for d in docs ] == [ ( "daily", "failed" ) ]


def doc_of( calls, judged, **over ):
    """Ensures: returns a finished run's result document."""
    return { "status": "carried", "trigger": "cron", "mode": "daily", "started_at": "2026-11-03T12:00:00+00:00", "judge_calls": calls, "judged": judged, "carried": [], **over }


def test_a_run_that_made_twenty_calls_and_judged_none_is_urgent_and_one_with_fewer_is_only_a_note( tmp_path ):
    parts, hooks = hooked( tmp_path )
    folder = tmp_path / "io" / "duplicate-check-daily"
    dd.announce( parts, folder, [ doc_of( 800, 0 ) ], NOW, None )
    assert [ s[ 0 ] for s in hooks.sent ].count( "urgent" ) == 1 and "made 800 calls and judged none" in hooks.sent[ 0 ][ 1 ]
    hooks.sent.clear()
    dd.announce( parts, folder, [ doc_of( 19, 0 ), doc_of( 800, 5 ) ], NOW, None )
    assert [ s[ 0 ] for s in hooks.sent ].count( "urgent" ) == 0


def test_a_run_reports_unknown_tokens_as_none_when_the_sdk_counted_none_of_its_calls( repo, tmp_path ):
    history( repo )
    doc = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts_of( tmp_path ) )
    assert doc[ "judge_calls" ] == 3 and doc[ "usage" ] is None
    row = hist.read_lines( tmp_path / "io" / "duplicate-check-daily" )[ 0 ]
    assert ( row[ "input_tokens" ], row[ "cache_creation_tokens" ], row[ "cost_usd" ] ) == ( None, None, None )
    assert dd.usage_since( { "calls": 1 }, { "calls": 1 }, 0 ) == { "calls": 0 }, "no calls made: zeros are true"


def test_a_rise_limit_of_zero_is_kept_and_not_replaced_by_the_default( repo, tmp_path, monkeypatch ):
    history( repo )
    monkeypatch.setattr( dd.model_transport, "configure", lambda path=None: None )
    seen = {}
    monkeypatch.setattr( dd, "run", lambda *a, **k: seen.update( k ) or { "status": "ok", "trigger": "hand" } )
    dd.main( [ "--cap", "1", "--rise-limit", "0", "--root", str( repo ), "--claude-cli-path", "/bin/claude" ], parts=parts_of( tmp_path ), now=NOW, out=lambda t: None )
    monkeypatch.setattr( dd, "adaptive_run", lambda *a: seen.update( limit=a[ -1 ] ) or [ { "status": "ok" } ] )
    dd.main( [ "--ceiling", "1", "--adaptive", "--rise-limit", "0", "--root", str( repo ), "--claude-cli-path", "/bin/claude" ], parts=parts_of( tmp_path ), now=NOW, out=lambda t: None )
    assert seen[ "rise_limit" ] == 0 and seen[ "limit" ] == 0


def test_a_second_wip_branch_cannot_inherit_the_first_ones_progress_and_the_refusal_is_urgent( repo, tmp_path ):
    history( repo )
    git( repo, "branch", "wip-a" )
    parts, hooks = hooked( tmp_path )
    first = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts, branch="wip-a" )
    assert first[ "status" ] == "ok" and json.loads( ( tmp_path / "io" / "duplicate-check-daily" / dd.LAST_SUCCESS ).read_text() )[ "branch" ] == "wip-a"
    git( repo, "branch", "wip-b" )
    second = dd.run( repo, NOW + datetime.timedelta( hours=1 ), "cron", 10, "/bin/claude", parts, branch="wip-b" )
    assert ( second[ "status" ], second[ "refusal" ], second[ "previous" ], second[ "judge_calls" ] ) == ( "failed", "branch_changed", "wip-a", 0 )
    assert second[ "notified" ] is True and hooks.sent[ -1 ][ 0 ] == "urgent" and "last judged wip-a and now chooses wip-b" in hooks.sent[ -1 ][ 1 ]
    assert "--branch wip-a" in hooks.sent[ -1 ][ 2 ]
    assert dd.run( repo, NOW + datetime.timedelta( hours=2 ), "cron", 10, "/bin/claude", parts, branch="wip-a" )[ "status" ] == "ok", "the recorded branch still runs"


def test_a_recorded_commit_that_is_not_on_the_branch_is_refused_and_a_record_without_a_branch_is_checked_on_the_commit_alone( repo, tmp_path ):
    c1, c2, c3 = history( repo )
    git( repo, "checkout", "-q", "-b", "side", c1 )
    stray = commit( repo, { "client/x.py": "x = 1\n" }, "off main", 1 )
    git( repo, "checkout", "-q", "main" )
    folder = tmp_path / "io" / "duplicate-check-daily"
    dd.write_json( folder / dd.LAST_SUCCESS, { "commit": stray, "at": NOW.isoformat() } )
    parts, hooks = hooked( tmp_path )
    refused = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts, branch="main" )
    assert refused[ "refusal" ] == "commit_not_on_branch" and refused[ "previous" ] is None and "not on main" in hooks.sent[ -1 ][ 1 ]
    dd.write_json( folder / dd.LAST_SUCCESS, { "commit": c1, "at": NOW.isoformat() } )
    assert dd.run( repo, NOW + datetime.timedelta( hours=1 ), "cron", 10, "/bin/claude", parts, branch="main" )[ "status" ] == "ok", "an ancestor passes, with no branch recorded"


def test_a_baseline_recorded_on_another_branch_is_refused_without_an_urgent_hook_being_needed( repo, tmp_path ):
    history( repo )
    git( repo, "branch", "wip-b" )
    folder = tmp_path / "io" / "duplicate-check-daily"
    dd.write_json( folder / dd.BASELINE, { "status": dd.BASELINE_OPEN, "branch": "wip-a", "left_to_judge": 5 } )
    doc = dd.run( repo, NOW, "cron", None, "/bin/claude", parts_of( tmp_path ), branch="wip-b", ceiling=10, baseline=True )
    assert doc[ "refusal" ] == "branch_changed" and doc[ "notified" ] is False


def test_exactly_twenty_calls_that_judged_none_is_urgent( tmp_path ):
    parts, hooks = hooked( tmp_path )
    dd.announce( parts, tmp_path / "io" / "duplicate-check-daily", [ doc_of( 20, 0 ) ], NOW, None )
    assert [ s[ 0 ] for s in hooks.sent ].count( "urgent" ) == 1


def test_the_mark_is_the_filers_key_prefix_so_a_persona_stamped_row_still_counts():
    # The filer now stamps "<persona> (duplicate-check-daily)", so the mark cannot be the creator.
    import lupin_mcp.duplicate_check_status as ds
    assert ds.OWN_MARK == "prefix:" + ff.KEY_PREFIX == "prefix:epic:dupcheck-"
    stamped = ff.triage_payload( [ { "id": "d-1", "name": "a1", "file": "a.py", "line": 3, "text": "def a1(): pass", "others": [ ],
                                     "window": { "start": "aaa", "end": "bbb" } } ], { "owner": "cheech", "note": "n" }, datetime.date( 2026, 11, 9 ), { "task_project": "lupin", "title_prefix": "[LUPIN]", "accountable_manager": "cheech" } )
    board = Board( [ { "id": "x", "status": "queued", "created_by": stamped[ "created_by" ], "correlation_key": stamped[ "correlation_key" ], "project": stamped[ "project" ] } ], [ ] )
    assert dd.live_rows_by_mark( { }, "k", board ) == { "found": 1, "open": 1 }


def test_a_wont_fix_row_is_not_open_and_the_held_read_is_limited_to_the_project():
    board = Board( [ row( "a", "wont_fix" ), row( "b", "dropped" ), row( "c", "done" ), row( "d", "in_progress" ) ], [ ] )
    assert dd.live_rows_by_mark( { }, "k", board ) == { "found": 4, "open": 1 }
    assert board.asked[ 0 ][ "project" ] == "lupin"


def test_the_rate_limit_alert_speaks_the_time_not_the_iso_string( tmp_path ):
    parts, hooks = hooked( tmp_path )
    dd.announce( parts, tmp_path / "io" / "duplicate-check-daily", [ doc_of( 5, 0, rate_limited=1, backoff_until="2026-11-03T13:30:00+00:00" ) ], NOW, None )
    assert "backing off until 2026.11.03 at 08:30:00." in hooks.sent[ 0 ][ 1 ] and "2026-11-03" not in hooks.sent[ 0 ][ 1 ]


def test_the_same_continuity_refusal_alerts_once_and_not_again_every_slot( repo, tmp_path ):
    history( repo )
    git( repo, "branch", "wip-a" )
    git( repo, "branch", "wip-b" )
    parts, hooks = hooked( tmp_path )
    dd.run( repo, NOW, "cron", 10, "/bin/claude", parts, branch="wip-a" )
    first  = dd.run( repo, NOW + datetime.timedelta( hours=1 ), "cron", 10, "/bin/claude", parts, branch="wip-b" )
    second = dd.run( repo, NOW + datetime.timedelta( hours=2 ), "cron", 10, "/bin/claude", parts, branch="wip-b" )
    assert ( first[ "repeat" ], first[ "notified" ], second[ "repeat" ], second[ "notified" ] ) == ( False, True, True, False )
    assert [ s[ 0 ] for s in hooks.sent ].count( "urgent" ) == 1


def test_a_run_through_the_real_transport_records_the_tokens_the_sdk_reported_in_the_run_file_and_the_history_row( repo, tmp_path ):
    from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
    from cosa.repo.duplicate_check import judge
    answers = FakeBackend()

    async def query( prompt, options ):
        """Ensures: answers as the SDK would, with a text reply and then a result that reports usage."""
        yield AssistantMessage( content=[ TextBlock( answers.answer( prompt ) ) ], model=options.model )
        yield ResultMessage( subtype="success", duration_ms=5, duration_api_ms=4, is_error=False, num_turns=1, session_id="s", total_cost_usd=0.25,
                             usage={ "input_tokens": 11, "output_tokens": 13, "cache_creation_input_tokens": 17, "cache_read_input_tokens": 19 }, result="ok" )

    history( repo )
    doc = dd.run( repo, NOW, "hand", 10, "/bin/claude", parts_of( tmp_path, backend=judge.MaxPlanBackend( query_fn=query ) ), branch="main" )
    calls = doc[ "judge_calls" ]
    assert calls == 3 and doc[ "usage" ] == { "calls": 3, "input_tokens": 33, "output_tokens": 39, "cache_creation_input_tokens": 51, "cache_read_input_tokens": 57, "cost_usd": 0.75 }
    row = hist.read_lines( tmp_path / "io" / "duplicate-check-daily" )[ 0 ]
    assert ( row[ "input_tokens" ], row[ "output_tokens" ], row[ "cache_creation_tokens" ], row[ "cache_read_tokens" ], row[ "usage_calls" ], row[ "cost_usd" ] ) == ( 33, 39, 51, 57, 3, 0.75 )
    assert row[ "calls_per_hour" ] is not None


def test_a_baseline_part_that_raises_leaves_the_daily_record_standing_records_its_own_failure_alerts_and_exits_one( repo, tmp_path, monkeypatch ):
    # the clustering ValueError once killed the process: the slot showed one bare "exit 1" and no baseline line (row d8c78588)
    history( repo )
    monkeypatch.setattr( dd, "MIN_BASELINE_CALLS", 1 )
    real = dd.run
    def crashing( *args, **kwargs ):
        if kwargs.get( "baseline" ): raise ValueError( "pair names d-92909e2698, which is not a definition of the run" )
        return real( *args, **kwargs )
    monkeypatch.setattr( dd, "run", crashing )
    hooks  = Hooks()
    folder = tmp_path / "io" / "duplicate-check-daily"
    docs   = dd.adaptive_run( *adaptive_args( repo, tmp_path, parts_of( tmp_path, noter=hooks.hook( "noter" ), urgent=hooks.hook( "urgent" ) ), ceiling=10 ) )
    assert [ ( d[ "mode" ], d[ "status" ] ) for d in docs ] == [ ( "daily", "ok" ), ( "baseline", "failed" ) ]
    assert docs[ 1 ][ "stage" ] == dd.STAGE_BASELINE and "d-92909e2698" in docs[ 1 ][ "error" ] and docs[ 1 ][ "judge_calls" ] is None
    assert dd.exit_code( docs ) == 1 and ( folder / dd.LAST_SUCCESS ).exists() and not ( folder / dd.BASELINE ).exists()
    lines = hist.read_lines( folder )
    assert [ ( l[ "mode" ], l[ "status" ] ) for l in lines ] == [ ( "daily", "ok" ), ( "baseline", "failed" ) ] and lines[ 0 ][ "run_file" ] != lines[ 1 ][ "run_file" ]
    urgent = [ s for s in hooks.sent if s[ 0 ] == "urgent" ]
    assert len( urgent ) == 1 and "baseline" in urgent[ 0 ][ 1 ] + urgent[ 0 ][ 2 ] and "d-92909e2698" in urgent[ 0 ][ 1 ] + urgent[ 0 ][ 2 ]


def test_a_run_whose_new_calls_all_failed_without_a_limit_is_failed_not_carried_and_a_run_with_one_success_is_not( repo, tmp_path ):
    history( repo )
    broken = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts_of( tmp_path, backend=FakeBackend( call_error=True ) ) )
    assert broken[ "status" ] == "failed" and broken[ "stage" ] == dd.STAGE_JUDGING and broken[ "judge_failed" ] == broken[ "judge_calls" ] > 0 and broken[ "rate_limited" ] == 0
    assert "all " in broken[ "error" ] and len( broken[ "left_to_judge" ] ) == 3, "the work is still left to judge on the next run"
    mixed = dd.run( repo, NOW + datetime.timedelta( hours=1 ), "cron", 10, "/bin/claude", parts_of( tmp_path ) )
    assert mixed[ "status" ] == "ok" and mixed[ "judge_failed" ] == 0


class ScriptedBackend( FakeBackend ):
    """A backend that raises the next of its scripted errors on each call, repeating the last."""

    def __init__( self, *errors ):
        super().__init__()
        self.errors = list( errors )

    async def complete( self, model, system_prompt, user_prompt ):
        raise self.errors.pop( 0 ) if len( self.errors ) > 1 else self.errors[ 0 ]


def test_the_counting_backend_keeps_the_first_three_distinct_errors_on_one_line_each_and_cut():
    errors = [ mt.ModelCallError( "a\n  b" ), mt.ModelCallError( "a b" ), mt.ModelCallTimeout( "x" * 500 ), mt.ModelCallError( "c" ), mt.ModelCallError( "d" ) ]
    count  = dd.Counting( ScriptedBackend( *errors ) )
    for _ in errors:
        with pytest.raises( mt.ModelCallError ): asyncio.run( count.complete( "m", "s", "u" ) )
    cut = ( "ModelCallTimeout: " + "x" * 500 )[ :dd.ERROR_CHARS ]
    assert count.errors == [ "ModelCallError: a b", cut, "ModelCallError: c" ] and count.failed == 5


def test_a_run_whose_new_calls_all_failed_records_each_cause_and_ends_its_error_line_with_them( repo, tmp_path ):
    history( repo )
    backend = ScriptedBackend( mt.ModelCallError( "model call failed: boom" ), mt.ModelCallError( "model call returned no text" ) )
    doc     = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts_of( tmp_path, backend=backend ) )
    causes  = [ "ModelCallError: model call failed: boom", "ModelCallError: model call returned no text" ]
    assert sorted( doc[ "judge_errors" ] ) == causes and doc[ "status" ] == "failed"
    assert doc[ "error" ].endswith( f": {' | '.join( doc[ 'judge_errors' ] )}" ) and doc[ "error" ].startswith( f"all {doc[ 'judge_calls' ]} new judge calls failed" )
    saved = json.loads( next( ( tmp_path / "io" / "duplicate-check-daily" ).glob( "*-cron.json" ) ).read_text() )
    assert saved[ "judge_errors" ] == doc[ "judge_errors" ]
    line = hist.read_lines( tmp_path / "io" / "duplicate-check-daily" )[ -1 ]
    assert "model call failed: boom" in line[ "failure" ]


def test_a_run_with_no_failed_call_records_an_empty_error_list( repo, tmp_path ):
    history( repo )
    doc = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts_of( tmp_path ) )
    assert doc[ "status" ] == "ok" and doc[ "judge_errors" ] == [ ]


def test_a_run_that_dies_after_a_failed_call_keeps_that_calls_error( repo, tmp_path ):
    history( repo )
    backend = ScriptedBackend( mt.ModelCallError( "first" ), RuntimeError( "backend gone" ) )
    doc     = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts_of( tmp_path, backend=backend ), parallel=1 )
    assert doc[ "error" ] == "RuntimeError: backend gone" and doc[ "judge_errors" ] == [ "ModelCallError: first" ]


def test_the_failure_alert_speaks_no_error_text_and_lists_long_errors_in_its_abstract( repo, tmp_path ):
    history( repo )
    hooks   = Hooks()
    parts   = parts_of( tmp_path, urgent=hooks.hook( "urgent" ) )
    backend = ScriptedBackend( *[ mt.ModelCallError( letter * 500 ) for letter in "xyz" ] )
    doc     = dd.run( repo, NOW, "cron", 10, "/bin/claude", { **parts, "backend": backend } )
    dd.announce( parts, tmp_path / "io" / "duplicate-check-daily", [ doc ], NOW, None )
    spoken, abstract = next( ( s[ 1 ], s[ 2 ] ) for s in hooks.sent if "failed" in s[ 1 ] )
    assert len( spoken ) < 500 and "ModelCallError" not in spoken and spoken.endswith( "replayed from the ledger or earlier." )
    assert doc[ "judge_errors" ] and all( f"- {e}" in abstract for e in doc[ "judge_errors" ] )


def test_a_limited_run_keeps_its_carried_status_because_the_backoff_and_the_alert_already_name_the_limit( repo, tmp_path ):
    history( repo )
    doc = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts_of( tmp_path, backend=LimitedBackend() ) )
    assert doc[ "status" ] == "carried" and doc[ "judge_failed" ] == doc[ "judge_calls" ] and doc[ "rate_limited" ] >= 1


def test_the_live_limit_of_13_nov_through_the_real_transport_backs_the_run_off_with_no_marker_in_its_words( repo, tmp_path ):
    from tests.unit.test_model_transport_claude_usage import LIVE_PLAN_LIMIT, result
    async def fake( prompt, options ): yield result( None, None, error=True, text=LIVE_PLAN_LIMIT, subtype="success" )
    backend = dd.proof_cli.judge.MaxPlanBackend( query_fn=fake )
    history( repo )
    doc = dd.run( repo, NOW, "cron", 10, "/bin/claude", parts_of( tmp_path, backend=backend ) )
    assert doc[ "rate_limited" ] == 1 and doc[ "judge_calls" ] == 1 and doc[ "backoff_until" ] is not None
    skipped = dd.run( repo, NOW + datetime.timedelta( hours=1 ), "cron", 10, "/bin/claude", parts_of( tmp_path ) )
    assert skipped[ "status" ] == "skipped"


def test_the_count_for_another_repo_reads_its_project_and_leaves_out_other_projects_rows_with_the_same_prefix():
    board = Board( [ row( "a", "queued", key="epic:dupcheck-app-run-1", project="app" ), row( "b", "queued", key="epic:dupcheck-app-run-2" ) ], [ ] )
    assert dd.live_rows_by_mark( { }, "k", board, project="app", prefix="epic:dupcheck-app-" ) == { "found": 1, "open": 1 }
    assert board.asked[ 0 ][ "project" ] == "app"
    lupins = Board( [ row( "a", "queued" ), row( "m", "queued", key="epic:dupcheck-lupin-mobile-run-1", project="lupin-mobile" ) ], [ ] )
    assert dd.live_rows_by_mark( { }, "k", lupins ) == { "found": 1, "open": 1 }, "the mobile rows share Lupin's prefix and are not Lupin's"


def test_every_notice_after_a_run_names_the_folders_repo_and_links_its_status_page( tmp_path ):
    folder = tmp_path / "app" / "code-health" / "duplicate-check-daily"
    folder.mkdir( parents=True )
    hooks = Hooks()
    parts = { "urgent": hooks.hook( "urgent" ), "noter": hooks.hook( "noter" ) }
    docs  = [ { "status": "failed", "stage": "judging", "error": "x", "trigger": "cron", "mode": "daily", "started_at": NOW.isoformat(), "judge_calls": 20, "judged": 0 },
              { "status": "carried", "trigger": "cron", "mode": "daily", "started_at": NOW.isoformat(), "judge_calls": 3, "judged": 1, "left_to_judge": [ "a" ],
                "rate_limited": 1, "backoff_until": "2026-11-07T13:30:00+00:00" },
              { "status": "skipped", "note": "budget spent", "trigger": "cron", "mode": "daily", "started_at": NOW.isoformat() } ]
    dd.announce( parts, folder, docs, NOW, "2020-01-01" )
    spoken = [ s[ 1 ] for s in hooks.sent ]
    for kind in ( "run on app failed", "run on app hit the rate limit", "run on app made 20 calls and judged none", "on app: slot skipped: budget spent", "backlog of app now reaches zero" ):
        assert any( kind in s for s in spoken ), kind
    assert all( "/app/duplicate-check?repo=app" in s[ 2 ] for s in hooks.sent )


@pytest.mark.parametrize( "refusal, previous", [ ( dd.BRANCH_CHANGED, "old" ), ( dd.COMMIT_NOT_ON_BRANCH, None ), ( dd.STALE_BRANCH, None ), ( dd.MISSING_BRANCH, None ) ] )
def test_every_refusal_alert_names_the_repo_and_the_job_row_to_edit( refusal, previous ):
    doc = { "refusal": refusal, "branch": "wip-1", "previous": previous, "idle_days": 4, "newest": "wip-2", "newest_at": "t" }
    command = dd.reinstall_command( "/main", "/py", 1, "c", "wip-2", job="duplicate-check-app" )
    spoken, abstract = dd.refusal_message( doc, command, "app", "duplicate-check-app", "/main/app" )
    assert "on app refused to run" in spoken and "/app/duplicate-check?repo=app" in abstract and "duplicate-check-app" in abstract
    if refusal in dd.CONTINUITY: assert "--to-commit <commit> --root /main/app`" in abstract


def test_the_rising_alert_names_the_repo( repo, tmp_path ):
    folder = tmp_path / "rise"
    folder.mkdir()
    dd.history.append_line( folder, dd.history.line_of( { "status": "carried", "trigger": "cron", "mode": "daily", "started_at": NOW.isoformat(), "left_to_judge": [ 1 ] }, "" ) )
    sent = []
    dd.rising_guard( folder, { "status": "carried", "trigger": "cron", "mode": "daily", "left_to_judge": [ 1, 2 ] }, NOW + datetime.timedelta( hours=1 ), 1, lambda s, a: sent.append( ( s, a ) ), "app" )
    assert "on app is falling behind" in sent[ 0 ][ 0 ] and "?repo=app" in sent[ 0 ][ 1 ]


def test_the_live_notice_is_sent_from_the_repos_sender():
    seen = []
    def query( base, key, path, params ): seen.append( params ); return 200, ""
    assert dd.live_notifier( "s", "a", environ={ }, query=query, api_key=lambda: "k", target_of=lambda e: "rick@x", repo="app" ) is True
    assert seen[ 0 ][ "sender_id" ] == "claude.code@app.deepily.ai#duplicate-check-daily"


def owner_notice( monkeypatch, delivered=True, rick=True ):
    """Ensures: stands in for both senders and the context, and returns what each was sent."""
    sent = { "dm": [], "rick": [] }
    monkeypatch.setattr( dd.chs, "repo_context", lambda root: { "triage_owner": "Sam" } )
    monkeypatch.setattr( dd.lt, "notify_owner", lambda persona, text, environ, **kw: sent[ "dm" ].append( ( persona, text, kw ) ) or delivered )
    monkeypatch.setattr( dd, "live_notifier", lambda spoken, abstract, **kw: sent[ "rick" ].append( kw ) or rick )
    return sent


def test_another_repos_note_goes_to_its_triage_owner_only_and_a_failure_to_rick_too( monkeypatch ):
    sent = owner_notice( monkeypatch )
    assert dd.live_owner_notice( "s", "a", "/main/app", "app" ) is True
    assert sent[ "rick" ] == [] and sent[ "dm" ] == [ ( "Sam", "s\na", { "project": "app", "sender": dd.DM_SENDER } ) ]
    assert dd.live_owner_notice( "s", "a", "/main/app", "app", priority="urgent" ) is True
    assert sent[ "rick" ] == [ { "priority": "urgent", "repo": "app" } ] and len( sent[ "dm" ] ) == 2


def test_an_alert_one_side_did_not_get_is_not_reported_as_delivered( monkeypatch ):
    owner_notice( monkeypatch, delivered=False )
    assert dd.live_owner_notice( "s", "a", "/main/app", "app", priority="high" ) is False
    sent = owner_notice( monkeypatch, rick=False )
    assert dd.live_owner_notice( "s", "a", "/main/app", "app", priority="high" ) is False and len( sent[ "dm" ] ) == 1


def test_a_repo_with_no_readable_owner_still_alerts_rick( monkeypatch ):
    sent = owner_notice( monkeypatch )
    def unreadable( root ): raise ValueError( "no owner" )
    monkeypatch.setattr( dd.chs, "repo_context", unreadable )
    assert dd.live_owner_notice( "s", "a", "/main/app", "app", priority="high" ) is False and len( sent[ "rick" ] ) == 1 and sent[ "dm" ] == []


APP_ROW = { "job": "duplicate-check-app", "repo": "app", "correlation_key": "epic:dupcheck-app-" }


def test_another_repos_live_parts_file_count_and_notify_under_its_row( tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    root = tmp_path / "app"
    root.mkdir()
    parts = dd.live_parts( root, APP_ROW )
    assert ( parts[ "repo" ], parts[ "job" ], parts[ "key_prefix" ] ) == ( "app", "duplicate-check-app", "epic:dupcheck-app-" )
    assert parts[ "filer" ].func is dd.live_filer and parts[ "filer" ].keywords == { "root": root, "prefix": "epic:dupcheck-app-" }
    assert parts[ "rows_by_mark" ].keywords == { "project": "app", "prefix": "epic:dupcheck-app-" }
    assert { parts[ k ].func for k in ( "notifier", "urgent", "noter" ) } == { dd.live_owner_notice }
    assert [ parts[ k ].keywords.get( "priority" ) for k in ( "notifier", "urgent", "noter" ) ] == [ "high", "urgent", None ]


@pytest.mark.parametrize( "row", [ { "job": "j", "repo": "app" }, { "job": "j", "repo": "app", "correlation_key": "" } ] )
def test_a_row_of_another_repo_with_no_key_prefix_is_refused( row ):
    with pytest.raises( ValueError, match="no correlation_key" ):
        dd.live_parts( None, row )


@pytest.mark.parametrize( "name, jobs, reason", [ ( None, [ ], "no LUPIN_JOB_NAME" ), ( "duplicate-check-app", [ { "job": "duplicate-check-app", "repo": "app" } ], "no correlation_key" ) ] )
def test_the_command_refuses_a_run_it_cannot_name_and_runs_nothing( tmp_path, monkeypatch, name, jobs, reason ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    root = tmp_path / "app"
    root.mkdir()
    dd.git( root, "init", "-q" )
    monkeypatch.setattr( dd.model_transport, "configure", lambda path=None: None )
    monkeypatch.setattr( dd.jr, "load_registry", lambda code: { "jobs": jobs } )
    said = []
    environ = {} if name is None else { "LUPIN_JOB_NAME": name }
    assert dd.main( [ "--root", str( root ), "--cap", "1", "--claude-cli-path", "c" ], environ=environ, err=said.append, out=lambda t: None ) == 1
    assert reason in said[ 0 ] and not ( tmp_path / "data" ).exists()


@pytest.mark.parametrize( "stage", [ "setup", "judging", "baseline" ] )
def test_a_run_that_dies_on_a_long_exception_speaks_only_its_stage_and_type_and_keeps_the_text_in_abstract_and_record( repo, tmp_path, monkeypatch, stage ):
    history( repo )
    text  = "a long cause " * 100
    hooks = Hooks()
    parts = parts_of( tmp_path, urgent=hooks.hook( "urgent" ), noter=hooks.hook( "noter" ) )
    def dying( *args, **kwargs ): raise RuntimeError( text )
    if stage == "setup":
        monkeypatch.setattr( dd, "window_of", dying )
        docs = [ dd.run( repo, NOW, "cron", 10, "/bin/claude", parts ) ]
    elif stage == "judging":
        docs = [ dd.run( repo, NOW, "cron", 10, "/bin/claude", { **parts, "backend": ScriptedBackend( RuntimeError( text ) ) } ) ]
    else:
        monkeypatch.setattr( dd, "MIN_BASELINE_CALLS", 1 )
        real = dd.run
        monkeypatch.setattr( dd, "run", lambda *args, **kwargs: dying() if kwargs.get( "baseline" ) else real( *args, **kwargs ) )
        docs = dd.adaptive_run( *adaptive_args( repo, tmp_path, parts, ceiling=10 ) )
    hooks.sent.clear()
    dd.announce( parts, tmp_path / "io" / "duplicate-check-daily", docs, NOW, None )
    spoken, abstract = next( ( s[ 1 ], s[ 2 ] ) for s in hooks.sent if "failed" in s[ 1 ] )
    assert docs[ -1 ][ "stage" ] == stage and docs[ -1 ][ "error" ] == f"RuntimeError: {text}"
    assert len( spoken ) < 500 and spoken.endswith( f"failed: {stage}: RuntimeError." )
    assert docs[ -1 ][ "error" ] in abstract


@pytest.mark.parametrize( "failing", [ "embeddings", "frozen", "no_file" ] )
def test_a_prerequisite_that_fails_on_a_long_exception_speaks_only_its_name_and_type( repo, tmp_path, failing ):
    history( repo )
    text  = "a long cause " * 100
    hooks = Hooks()
    parts = parts_of( tmp_path, urgent=hooks.hook( "urgent" ) )
    def dead(): raise RuntimeError( text )
    def drifted(): raise err.DuplicateCheckError( err.CONFIG_DRIFT, text )
    def missing(): raise FileNotFoundError( 2, "absent", text )
    client = FakeClient()
    client.info = dead
    over, name, said = { "embeddings": ( { "client": client }, dd.PREREQ_EMBEDDINGS, "RuntimeError" ),
                         "frozen"    : ( { "verify": drifted }, dd.PREREQ_FROZEN, err.CONFIG_DRIFT ),
                         "no_file"   : ( { "verify": missing }, dd.PREREQ_FROZEN, "FileNotFoundError" ) }[ failing ]
    doc = dd.run( repo, NOW, "cron", 10, "/bin/claude", { **parts, **over } )
    dd.announce( parts, tmp_path / "io" / "duplicate-check-daily", [ doc ], NOW, None )
    spoken, abstract = next( ( s[ 1 ], s[ 2 ] ) for s in hooks.sent if "failed" in s[ 1 ] )
    assert len( spoken ) < 500 and spoken.endswith( f"failed: {name}: {said}." )
    assert text in doc[ "detail" ] and doc[ "detail" ] in abstract
