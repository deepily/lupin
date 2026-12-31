"""The duplicate check status: backlog by kind, rates, projected zero, health and the page."""
import datetime
import json
import pathlib

import pytest

from lupin_mcp import duplicate_check_history as hist
from lupin_mcp import job_summary as js
from lupin_mcp import duplicate_check_status as st

TZ     = datetime.timezone( datetime.timedelta( hours=-5 ) )
NOW    = datetime.datetime( 2026, 11, 8, 12, 5, tzinfo=TZ )
HOURLY = [ "0 10-22 * * *" ]
DAILY  = [ "0 10 * * *" ]


def at( day, hour, minute=0 ): return datetime.datetime( 2026, 11, day, hour, minute, tzinfo=TZ ).isoformat()


def row( day, hour, mode="daily", status="ok", left=0, backlog=None, judged=0, calls=0, secs=60.0, trigger="cron", usage=None, **more ):
    """Ensures: returns the history line of a run with the given measures."""
    doc = { "status": status, "trigger": trigger, "mode": mode, "started_at": at( day, hour ), "left_to_judge": [ 0 ] * left if left is not None else None, "backlog_total": backlog,
            "judged": judged, "judge_calls": calls, "elapsed_seconds": secs, "branch": "wip-x", "usage": usage, **more }
    return hist.line_of( doc, f"{day}-{hour}.json" )


def folder_with( tmp_path, *lines ):
    for l in lines: hist.append_line( tmp_path, l )
    return tmp_path


def test_the_baseline_remaining_is_the_newest_measured_baseline_left_to_judge_count_or_none():
    assert st.baseline_remaining( [] ) is None and st.baseline_remaining( [ row( 7, 10 ) ] ) is None
    assert st.baseline_remaining( [ row( 7, 10, mode="baseline", left=900 ), row( 7, 11, mode="baseline", left=700 ), row( 7, 12, mode="baseline", status="failed", left=None ) ] ) == 700


def test_the_inflow_is_what_a_run_was_given_beyond_the_left_to_judge_count_before_it_averaged_over_the_days_with_one():
    lines = [ row( 6, 10, left=100, backlog=100 ), row( 6, 11, left=50, backlog=100 ), row( 6, 12, left=40, backlog=250 ),       # arrivals 0 then 200
             row( 7, 10, left=0, backlog=40 ), row( 7, 11, left=0, backlog=0 ),                                                    # arrivals 0 then 0
             row( 7, 12, status="failed", left=None ), row( 7, 13, left=0, backlog=30 ) ]                                       # a failed run is not a measurement; 30
    assert st.inflow_per_day( lines, NOW ) == 115, "day 6: 200, day 7: 30"
    assert st.inflow_per_day( [ row( 6, 10, left=5 ), row( 6, 11, left=5 ) ], NOW ) is None, "no backlog_total"
    assert st.inflow_per_day( [ row( 1, 10, left=0, backlog=0 ), row( 1, 11, left=0, backlog=9 ) ], NOW, days=2 ) is None, "older than the window"
    assert st.inflow_per_day( [ row( 7, 10, left=10, backlog=10 ), row( 7, 11, left=0, backlog=3 ) ], NOW ) == 0, "never below 0"


def test_the_clearing_rate_averages_the_judged_counts_of_both_modes_over_the_recent_days_with_a_run():
    lines = [ row( 1, 10, judged=999 ), row( 6, 10, judged=300 ), row( 6, 11, mode="baseline", judged=200 ), row( 7, 10, judged=100 ), row( 7, 11, status="failed", left=None, judged=None ) ]
    assert st.judged_per_day( lines, NOW ) == 300, "day 6: 500, day 7: 100; day 1 is too old"
    assert st.judged_per_day( [], NOW ) is None


@pytest.mark.parametrize( "backlog,drain,inflow,want", [ ( 0, None, None, "2026-11-08" ), ( None, 500, 10, None ), ( 900, None, 10, None ), ( 900, 100, 100, None ),
                                                      ( 900, 100, 150, None ), ( 900, 400, 100, "2026-11-11" ), ( 901, 400, None, "2026-11-11" ), ( 600, 400, 100, "2026-11-10" ) ] )
def test_the_projected_zero_date_is_the_whole_days_the_backlog_needs_at_the_net_rate( backlog, drain, inflow, want ):
    assert st.projected_zero( backlog, drain, inflow, NOW.date() ) == want


@pytest.mark.parametrize( "before,after,want", [ ( None, "2026-11-20", False ), ( "2026-11-10", None, True ), ( "2026-11-10", "2026-11-11", False ), ( "2026-11-10", "2026-11-12", True ),
                                                ( "2026-11-10", "2026-11-09", False ) ] )
def test_a_projection_slips_when_it_moves_more_than_a_day_later_or_disappears( before, after, want ):
    assert st.slipped( before, after ) is want


@pytest.mark.parametrize( "last,want", [ ( at( 8, 12, 5 ), at( 8, 13, 30 ) ), ( at( 8, 22, 5 ), at( 9, 10, 30 ) ), ( at( 8, 3, 0 ), at( 8, 10, 30 ) ), ( None, at( 8, 13, 30 ) ) ] )
def test_the_next_run_is_expected_at_the_next_hourly_slot_with_half_an_hour_of_grace( last, want ):
    assert st.expected_by( datetime.datetime.fromisoformat( last ) if last else None, NOW, HOURLY ) == want


@pytest.mark.parametrize( "last,want", [ ( at( 8, 10, 0 ), at( 9, 10, 30 ) ), ( at( 8, 9, 59 ), at( 8, 10, 30 ) ), ( at( 8, 12, 5 ), at( 9, 10, 30 ) ), ( None, at( 9, 10, 30 ) ) ] )
def test_with_a_daily_schedule_the_next_run_is_expected_at_the_next_morning_slot_with_half_an_hour_of_grace( last, want ):
    assert st.expected_by( datetime.datetime.fromisoformat( last ) if last else None, NOW, DAILY ) == want


def test_the_earliest_of_several_schedules_decides_and_no_schedule_means_no_lateness_can_be_worked_out():
    assert st.expected_by( datetime.datetime.fromisoformat( at( 8, 10, 0 ) ), NOW, [ "7 11 * * *", *DAILY ] ) == at( 8, 11, 37 )
    assert st.expected_by( NOW, NOW, [] ) is None
    assert st.expected_by( NOW, NOW, [ "0 10 31 2 *" ] ) is None, "a schedule that never fires in a month is unknown, not due"


def test_the_installed_crons_are_the_tagged_five_field_lines_and_nothing_else():
    tab = ( "0 10 * * * cd /x && run >> /log 2>&1 # duplicate-check-daily-lupin\n@reboot sleep 300 && cd /x && run # duplicate-check-daily-lupin\n7 11 * * * other # a-different-job\n"
            "# 0 9 * * * cd /x && commented # duplicate-check-daily-lupin\n" )
    assert st.installed_crons( tab ) == [ "0 10 * * *" ] and st.installed_crons( None ) == [] and st.installed_crons( "" ) == []
    assert st.installed_crons( "@reboot sleep 300 && run # duplicate-check-daily-lupin\n" ) == []


def test_the_days_total_the_calls_and_tokens_and_leave_none_where_nothing_was_recorded():
    usage = { "input_tokens": 5, "output_tokens": 7, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 11, "cost_usd": 0.5 }
    days  = st.per_day_usage( [ row( 7, 10, calls=10, usage=usage ), row( 7, 11, calls=20, usage=usage ), row( 6, 10, calls=None ) ] )
    assert [ d[ "day" ] for d in days ] == [ "2026-11-06", "2026-11-07" ]
    assert days[ 1 ] == { "day": "2026-11-07", "runs": 2, "judge_calls": 30, "cost_usd": 1.0, "input_tokens": 10, "output_tokens": 14, "cache_creation_tokens": 200, "cache_read_tokens": 22 }
    assert days[ 0 ][ "judge_calls" ] is None and days[ 0 ][ "input_tokens" ] is None


def test_the_health_is_silent_failing_falling_behind_or_healthy_in_that_order():
    ok = row( 8, 11 )
    assert st.health_of( [], 0, None, None, NOW, HOURLY ) == st.SILENT
    assert st.health_of( [ row( 8, 9 ) ], 0, None, None, NOW, HOURLY ) == st.SILENT, "the 10:00 slot was due by 10:30"
    assert st.health_of( [ row( 8, 11, status="failed", left=None ) ], 5, 1, 9, NOW, HOURLY ) == st.FAILING
    assert st.health_of( [ ok ], 5, 100, 100, NOW, HOURLY ) == st.FALLING_BEHIND and st.health_of( [ ok ], 5, 100, None, NOW, HOURLY ) == st.HEALTHY
    assert st.health_of( [ ok ], 0, 0, 5, NOW, HOURLY ) == st.HEALTHY and st.health_of( [ ok ], 5, None, None, NOW, HOURLY ) == st.HEALTHY


def test_a_daily_run_this_morning_is_not_silent_at_noon_on_a_daily_schedule_and_would_have_been_on_an_hourly_one():
    morning = row( 8, 10 )
    assert st.health_of( [ morning ], 0, None, None, NOW, DAILY ) == st.HEALTHY
    assert st.health_of( [ morning ], 0, None, None, NOW, HOURLY ) == st.SILENT, "the assumption this row removed"


def test_with_no_known_schedule_a_late_run_is_not_called_silent_and_the_snapshot_says_the_schedule_is_unverified( tmp_path ):
    old = row( 6, 10 )
    assert st.health_of( [ old ], 0, None, None, NOW, [] ) == st.HEALTHY and st.health_of( [], 0, None, None, NOW, [] ) == st.SILENT
    snap = st.snapshot( folder_with( tmp_path, old ), NOW )
    assert snap[ "schedule" ] == { "cron": [], "verified": False } and snap[ "health" ] == st.HEALTHY
    assert "unknown, so lateness is not judged" in st.render_html( snap )


def test_the_median_seconds_a_call_takes_uses_the_latest_sizeable_runs_that_did_not_fail():
    lines = [ row( 6, 10, calls=100, secs=300.0 ), row( 6, 11, calls=10, secs=999.0 ), row( 6, 12, status="failed", left=None, calls=100, secs=9999.0 ), row( 6, 13, calls=100, secs=500.0 ),
              row( 6, 14, calls=100, secs=None ) ]
    assert st.median_seconds_per_call( lines ) == 4.0, "3 and 5 seconds a call"
    assert st.median_seconds_per_call( [ row( 6, 10, calls=1, secs=1.0 ) ] ) is None


def snapshot_of( tmp_path ):
    lines = [ row( 7, 10, left=800, backlog=800, judged=0, calls=0 ), row( 7, 11, left=300, backlog=800, judged=500, calls=500, secs=1750.0, usage={ "input_tokens": 1500, "output_tokens": 900, "cache_creation_input_tokens": 90, "cache_read_input_tokens": 80, "cost_usd": 2.5 } ),
             row( 7, 12, mode="baseline", left=1000, backlog=1500, judged=500, calls=500, secs=1750.0, trigger="reboot" ), row( 8, 10, left=0, backlog=450, judged=300, calls=300, secs=1050.0 ), row( 8, 11, mode="baseline", left=700, backlog=1000, judged=300, calls=300, secs=1000.0 ) ]
    return st.snapshot( folder_with( tmp_path, *lines ), NOW )


def test_the_snapshot_reports_the_backlog_by_kind_the_rates_the_projection_and_the_runs_newest_first( tmp_path ):
    snap = snapshot_of( tmp_path )
    assert snap[ "backlog" ] == { "left_to_judge": 0, "baseline_remaining": 700, "total": 700, "inflow_per_day": 75 }
    assert snap[ "drain" ][ "judged_per_day" ] == 800 and snap[ "projected_zero" ] == "2026-11-09" and snap[ "health" ] == st.HEALTHY
    assert [ r[ "started_at" ][ 5:13 ] for r in snap[ "runs" ] ][ 0 ] == "11-08T11" and snap[ "runs" ][ 3 ][ "input_tokens" ] == 1500 and snap[ "runs" ][ 4 ][ "calls_per_hour" ] is None
    assert snap[ "days" ][ -1 ][ "day" ] == "2026-11-08" and snap[ "unreadable_lines" ] == []


def test_the_summary_is_the_fleets_v1_record_with_a_null_for_what_the_ledger_cannot_give( tmp_path ):
    s = snapshot_of( tmp_path )[ "summary" ]
    assert ( s[ "schema" ], s[ "job" ], s[ "target" ], s[ "written_at" ], "health" in s ) == ( "job-summary/1", "duplicate-check-lupin", None, NOW.isoformat(), False )
    assert s[ "last_attempt" ] == { "started_at": at( 8, 11 ), "finished_at": datetime.datetime.fromisoformat( at( 8, 11 ) ).replace( minute=16, second=40 ).isoformat(), "trigger": "cron",
                                    "outcome": "clean", "stage": None, "failure": None, "evidence": "code-health/duplicate-check-daily/runs.jsonl:5", "mode": "baseline" }
    assert s[ "last_finished" ] == { "started_at": at( 8, 11 ), "outcome": "clean", "evidence": "code-health/duplicate-check-daily/runs.jsonl:5" } and s[ "consecutive_failures" ] == 0
    assert s[ "scan_debt" ][ "count" ] == 0 and s[ "scan_debt" ][ "never_checked" ] == 700 and s[ "scan_debt" ][ "drained_last_run" ] == 300 and s[ "scan_debt" ][ "arrived_last_interval" ] == 150
    assert s[ "scan_debt" ][ "unit" ] == "definitions" and s[ "scan_debt" ][ "freshness" ] is None and s[ "scan_debt" ][ "as_of" ] == s[ "last_attempt" ][ "finished_at" ]
    assert s[ "scan_debt" ][ "points" ] == [ { "at": at( 7, 10 ), "count": 800, "drained": 0 }, { "at": at( 7, 11 ), "count": 300, "drained": 500 }, { "at": at( 8, 10 ), "count": 0, "drained": 300 } ]
    assert s[ "fix_debt" ] == { "unit": "rows", "kind": "rows", "own_mark": "prefix:epic:dupcheck-", "unfiled": None, "opened_in_run": None, "filed_in_ledger": 0, "found_by_mark": None, "open_by_mark": None, "open_reported": None, "gap": None, "points": [ { "at": l, "opened_total": 0 } for l in ( at( 7, 10 ), at( 7, 11 ), at( 7, 12 ), at( 8, 10 ), at( 8, 11 ) ) ] }
    assert s[ "work_found_last_run" ] is None, "the fixture's runs recorded no findings"


def test_a_failure_after_a_finished_run_names_its_stage_its_cause_and_the_count_of_failures_since():
    first = row( 8, 9, left=5, backlog=5, findings=[ {}, {} ], filing={ "filed": [ "a", "b", "c" ], "queued_for_retry": [ "d" ] } )
    guard = row( 8, 10, trigger="reboot", status="failed", left=None, stage="branch_guard", refusal="stale_branch" )
    plain = row( 8, 11, status="failed", left=None )
    s     = st.job_summary( [ first, guard, plain ], NOW )
    assert s[ "consecutive_failures" ] == 2 and s[ "last_attempt" ][ "stage" ] == "unknown" and s[ "last_attempt" ][ "failure" ] is None and s[ "last_attempt" ][ "outcome" ] == "failed"
    assert s[ "last_finished" ][ "evidence" ].endswith( ":1" ) and s[ "work_found_last_run" ] == 2 and s[ "fix_debt" ][ "unfiled" ] == 1 and s[ "fix_debt" ][ "opened_in_run" ] == 3
    named = st.job_summary( [ first, guard ], NOW )[ "last_attempt" ]
    assert ( named[ "stage" ], named[ "failure" ], named[ "trigger" ] ) == ( "branch_guard", "stale_branch", "boot" )


def test_a_run_with_no_recorded_time_has_no_finish_and_the_as_of_falls_back_to_its_start():
    s = st.job_summary( [ row( 8, 9, secs=None ) ], NOW )
    assert s[ "last_attempt" ][ "finished_at" ] is None and s[ "scan_debt" ][ "as_of" ] == at( 8, 9 ) and s[ "scan_debt" ][ "arrived_last_interval" ] is None


def test_the_summary_is_written_whole_beside_the_ledger_and_leaves_no_temporary_file( tmp_path ):
    import json
    hist.append_line( tmp_path, row( 8, 11, left=3, backlog=3 ) )
    path = st.write_job_summary( tmp_path, NOW )
    assert path == tmp_path / "job-summary.json" and json.loads( path.read_text() )[ "scan_debt" ][ "count" ] == 3
    assert sorted( p.name for p in tmp_path.iterdir() ) == [ "job-summary.json", "runs.jsonl" ]


def test_an_empty_history_gives_a_snapshot_of_nothing_known( tmp_path ):
    snap = st.snapshot( tmp_path, NOW )
    assert snap[ "backlog" ][ "total" ] is None and snap[ "projected_zero" ] is None and snap[ "health" ] == st.SILENT and snap[ "runs" ] == []
    assert snap[ "summary" ][ "last_attempt" ] is None and snap[ "summary" ][ "last_finished" ] is None and snap[ "summary" ][ "scan_debt" ][ "count" ] is None and snap[ "summary" ][ "work_found_last_run" ] is None


def test_the_note_says_what_a_run_did_and_is_none_for_a_quiet_one( tmp_path ):
    snap = snapshot_of( tmp_path )
    busy = row( 8, 11, calls=300, judged=290 )
    assert st.note_of( busy, snap ) == "Duplicate check daily run on lupin: 290 judged in 300 calls; 700 left to judge; zero by 2026.11.09."
    assert st.note_of( row( 8, 12 ), { **snap, "backlog": { **snap[ "backlog" ], "total": 0 } } ) is None, "no calls and nothing left"
    quiet_but_owing = st.note_of( row( 8, 12 ), snap )
    assert quiet_but_owing is not None and "0 judged in 0 calls" in quiet_but_owing
    unknown = st.note_of( row( 8, 12, status="failed", left=None ), { **snap, "backlog": { **snap[ "backlog" ], "total": None }, "projected_zero": None } )
    assert "unknown left to judge; zero by not at the present rates" in unknown


def test_the_page_shows_the_backlog_by_kind_the_runs_and_the_days_and_escapes_what_the_history_says( tmp_path ):
    snap = snapshot_of( tmp_path )
    snap[ "runs" ][ 0 ][ "branch" ] = "<script>x</script>"
    snap[ "runs" ][ 1 ][ "branch" ] = None
    page = st.render_html( snap )
    assert page.startswith( "<!DOCTYPE html>" ) and "<script>" not in page and "&lt;script&gt;" in page
    assert "Projected zero: <b>2026.11.09</b>" in page and "<td>700</td>" in page and "baseline remaining" in page and "<td>2026.11.08</td>" in page and "2026-11-" not in page and "1,500" in page
    none = st.render_html( st.snapshot( tmp_path / "nothing", NOW ) )
    assert "not at the present rates" in none and "<td>-</td>" in none


def test_a_backlog_that_the_runs_do_not_shrink_reads_stalled_not_a_bare_null( tmp_path ):
    snap  = snapshot_of( tmp_path )
    stuck = { **snap, "projected_zero": None, "drain": { "judged_per_day": 100 }, "backlog": { **snap[ "backlog" ], "total": 700, "inflow_per_day": 100 } }
    assert st.zero_text( snap ) == "2026.11.09" and st.zero_text( stuck ) == "stalled"
    assert "Projected zero: <b>stalled</b>" in st.render_html( stuck )
    assert st.note_of( row( 8, 12 ), stuck ).endswith( "700 left to judge; stalled, no zero at the present rates." )
    unknown_drain = { **stuck, "drain": { "judged_per_day": None } }
    nothing_left  = { **stuck, "backlog": { **stuck[ "backlog" ], "total": 0 } }
    assert st.zero_text( unknown_drain ) == "not at the present rates" and st.zero_text( nothing_left ) == "not at the present rates"


def test_an_unknown_inflow_counts_as_zero_in_the_stalled_reading_and_never_raises( tmp_path ):
    snap     = snapshot_of( tmp_path )
    base     = { **snap, "projected_zero": None, "backlog": { **snap[ "backlog" ], "total": 700, "inflow_per_day": None } }
    no_drain = { **base, "drain": { "judged_per_day": 0 } }
    some     = { **base, "drain": { "judged_per_day": 100 } }
    assert st.zero_text( no_drain ) == "stalled", "nothing cleared and nothing known to arrive is still stalled"
    assert st.zero_text( some ) == "not at the present rates", "a clearing rate above 0 with no inflow is not stalled"


def test_the_folder_of_a_root_is_the_runs_folder_under_the_code_health_data_folder_not_io( tmp_path ):
    folder = st.folder_of( tmp_path )
    assert folder == tmp_path / "fleet-data" / tmp_path.name / "code-health" / "duplicate-check-daily"
    assert "io" not in folder.parts


def test_the_store_count_sits_beside_the_filed_total_and_the_gap_is_their_difference():
    lines = [ row( 8, 9, left=5, backlog=5, filing={ "filed": [ "a", "b", "c" ] } ), row( 8, 10, left=5, backlog=5, filing={ "filed": [ "d" ] } ) ]
    fix = st.job_summary( lines, NOW, { "found": 3, "open": 1 } )[ "fix_debt" ]
    assert ( fix[ "filed_in_ledger" ], fix[ "found_by_mark" ], fix[ "open_by_mark" ], fix[ "gap" ] ) == ( 4, 3, 1, 1 )
    assert st.job_summary( lines, NOW, { "found": 4, "open": 0 } )[ "fix_debt" ][ "gap" ] == 0
    assert st.job_summary( lines, NOW, { "found": 3, "open": 1 } )[ "fix_debt" ][ "open_reported" ] == 1 and st.job_summary( lines, NOW )[ "fix_debt" ][ "open_reported" ] is None


def test_the_scan_points_keep_the_newest_fourteen_runs():
    lines = [ row( 1 + n // 12, 10 + n % 12, left=n, backlog=n, judged=n ) for n in range( 20 ) ]
    points = st.job_summary( lines, NOW )[ "scan_debt" ][ "points" ]
    assert len( points ) == 14 and [ p[ "count" ] for p in points ] == list( range( 6, 20 ) ) and points[ 0 ][ "drained" ] == 6


@pytest.mark.parametrize( "status,trigger,mode", [ ( "ok", "cron", "daily" ), ( "carried", "reboot", "baseline" ), ( "failed", "hand", "daily" ), ( "skipped", "cron", "daily" ) ] )
def test_every_attempt_carries_every_key_the_fleet_reader_needs_with_values_it_accepts( status, trigger, mode ):
    attempt = st.job_summary( [ row( 8, 9, status=status, trigger=trigger, mode=mode, left=None if status in ( "failed", "skipped" ) else 1 ) ], NOW )[ "last_attempt" ]
    assert tuple( attempt ) == js.ATTEMPT_KEYS and js.check_attempt( attempt ) == attempt and attempt[ "mode" ] == mode        # the shared writer's own check, not a copy of its lists


def test_recent_holds_the_last_seven_attempts_oldest_first_with_their_modes():
    lines = [ row( 7, h, mode="baseline" if h % 2 else "daily", status="failed" if h == 12 else "ok", left=None if h == 12 else 1 ) for h in range( 5, 14 ) ]
    recent = st.job_summary( lines, NOW )[ "recent" ]
    assert [ r[ "at" ] for r in recent ] == [ at( 7, h ) for h in range( 7, 14 ) ]
    assert recent[ 5 ] == { "at": at( 7, 12 ), "outcome": "failed", "mode": "daily" } and recent[ 0 ][ "mode" ] == "baseline" and recent[ 1 ][ "outcome" ] == "clean"


def test_a_snapshot_reads_the_schedule_off_the_crontab_it_is_given_and_the_page_names_it( tmp_path ):
    tab  = "0 10 * * * cd /x && run >> /log 2>&1 # duplicate-check-daily-lupin\n"
    snap = st.snapshot( folder_with( tmp_path, row( 8, 10 ) ), NOW, tab )
    assert snap[ "schedule" ] == { "cron": [ "0 10 * * *" ], "verified": True } and snap[ "health" ] == st.HEALTHY
    assert "Schedule read from the crontab: 0 10 * * *." in st.render_html( snap )


def test_the_pages_schedule_agrees_with_the_cron_lines_the_installer_writes_for_each_mode():
    from lupin_mcp import duplicate_check_daily as dd
    common = ( "/repo", "/py", "/log", None, "/claude" )
    for kwargs, want in ( ( {}, [ dd.CRON_SCHEDULE ] ), ( { "baseline": True }, [ dd.CRON_SCHEDULE, dd.BASELINE_SCHEDULE ] ), ( { "adaptive": True }, [ dd.HOURLY_SCHEDULE ] ) ):
        lines = dd.cron_lines( *common, ceiling=1500, **kwargs )
        assert st.installed_crons( "\n".join( lines ) + "\n" ) == want, f"the installer's {kwargs or 'daily'} lines and the page's reading differ"
    assert dd.CRON_TAG == f"# {st.CRON_JOB_TAG}", "the page looks for the tag the installer writes"


def test_the_page_leads_each_run_with_what_is_left_to_judge_labels_the_total_as_the_backlog_total_and_explains_the_carried_status( tmp_path ):
    page = st.render_html( st.snapshot( folder_with( tmp_path, row( 7, 10, left=2, backlog=9, judged=7 ), row( 8, 10, status="carried", left=3, backlog=5, judged=2 ) ), NOW ) )
    head = page[ page.index( "<h2>Recent runs</h2>" ): ]
    assert head.index( "<th>left to judge</th>" ) < head.index( "<th>backlog total</th>" ) < head.index( "<th>judged</th>" )
    assert "<th>left to judge (daily)</th>" in page and "<th>total left to judge</th>" in page
    assert "<th>owed</th>" not in page and "<th>carried</th>" not in page and "owed" not in page.lower()
    assert "carried (left to judge)" in page, "the status word is shown with what it means"


def test_real_schema_2_history_lines_give_the_snapshot_and_the_summary_their_counts( tmp_path ):
    real = ( pathlib.Path( __file__ ).parent.parent / "fixtures" / "duplicate-check" / "runs-schema-2.jsonl" ).read_text( encoding="utf-8" )
    ( tmp_path / hist.RUNS_FILE ).write_text( real, encoding="utf-8" )
    now  = datetime.datetime( 2026, 11, 14, 21, 0, tzinfo=TZ )
    snap = st.snapshot( tmp_path, now )
    assert snap[ "backlog" ][ "left_to_judge" ] == 0 and snap[ "backlog" ][ "baseline_remaining" ] == 6935 and snap[ "backlog" ][ "total" ] == 6935
    assert [ r[ "backlog_total" ] for r in snap[ "runs" ] ] == [ 283, 12347, 487 ]
    assert "left to judge" in st.note_of( hist.read_lines( tmp_path )[ -1 ], snap )
    assert snap[ "summary" ][ "scan_debt" ][ "count" ] == 0 and snap[ "summary" ][ "scan_debt" ][ "never_checked" ] == 6935


def test_the_summary_carries_the_job_name_the_run_set_and_lupins_without_one( tmp_path, monkeypatch ):
    import datetime as dt
    now = dt.datetime( 2026, 11, 8, 12, 0, tzinfo=dt.timezone.utc )
    assert st.job_summary( [], now )[ "job" ] == "duplicate-check-lupin" and st.job_summary( [], now, job="x" )[ "job" ] == "x"
    monkeypatch.delenv( "LUPIN_JOB_NAME", raising=False )
    assert json.loads( st.write_job_summary( tmp_path, now ).read_text() )[ "job" ] == "duplicate-check-lupin"
    monkeypatch.setenv( "LUPIN_JOB_NAME", "duplicate-check-scratch-app" )
    assert json.loads( st.write_job_summary( tmp_path, now ).read_text() )[ "job" ] == "duplicate-check-scratch-app"


def test_a_note_and_a_page_name_the_repo_of_the_folder_they_were_read_from( tmp_path ):
    folder = tmp_path / "scratch-app" / "code-health" / "duplicate-check-daily"
    hist.append_line( folder, hist.read_lines( folder_with( tmp_path / "seed", row( 8, 11, judged=3, calls=3 ) ) )[ 0 ] )
    snap = st.snapshot( folder, NOW )
    assert snap[ "repo" ] == "scratch-app"
    assert st.note_of( hist.read_lines( folder )[ -1 ], snap ).startswith( "Duplicate check daily run on scratch-app: " )
    assert "Duplicate check: scratch-app " in st.render_html( snap )
    assert "<title>Duplicate check status: scratch-app</title>" in st.render_html( snap )
    assert st.snapshot( tmp_path / "elsewhere", NOW )[ "repo" ] == "lupin"


def test_a_job_rows_own_tag_name_and_mark_reach_the_snapshot( tmp_path ):
    tab  = "0 10 * * * run # duplicate-check-daily-lupin\n30 11 * * * run # duplicate-check-daily-scratch-app\n"
    snap = st.snapshot( tmp_path, NOW, tab, cron_tag="duplicate-check-daily-scratch-app", job="duplicate-check-scratch-app", own_mark="prefix:epic:dupcheck-scratch-app-" )
    assert snap[ "schedule" ][ "cron" ] == [ "30 11 * * *" ] and snap[ "job" ] == "duplicate-check-scratch-app"
    assert ( snap[ "summary" ][ "job" ], snap[ "summary" ][ "fix_debt" ][ "own_mark" ] ) == ( "duplicate-check-scratch-app", "prefix:epic:dupcheck-scratch-app-" )
