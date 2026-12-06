"""
Lupin's schedule lines, run commands and records, written out as literals.

They were read off the tree before a second repo's jobs were added. A change to one of them is a change to what Lupin does.
"""
import datetime
import json
import os
import pathlib

import pytest

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from cosa.rest import job_service
from lupin_mcp import cron_generate as cg
from lupin_mcp import duplicate_check_history as history
from lupin_mcp import job_summary as js
from lupin_mcp import job_summary_adapters as jsa

ROOT    = "/work/lupin"
DATA    = "/fleet/lupin/reuse-review"
FLEET   = "/fleet"
ENTRY   = "/work/lupin/src/scripts/cron-job.sh"
STARTED = datetime.datetime( 2026, 11, 29, 10, 17, 0 ).astimezone()
ENDED   = datetime.datetime( 2026, 11, 29, 10, 19, 0 ).astimezone()
NAMED   = ( "duplicate-check-lupin", "wiki-librarian-lupin", "vector-refresh-lupin" )


@pytest.fixture
def registry( monkeypatch ):
    """Ensures: returns the committed registry, with this host's paths fixed."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", FLEET )
    monkeypatch.setenv( "HOME", "/home/someone" )
    monkeypatch.setenv( "PLANNING_IS_PROMPTING_ROOT", "/work/planning-is-prompting" )
    return jr.load_registry( cu.get_project_root() )


def row( registry, name ):
    """Ensures: returns the registry row of one job."""
    return next( j for j in registry[ "jobs" ] if j[ "job" ] == name )


def test_the_three_lupin_cron_blocks_are_unchanged( registry ):
    got = [ line for name in NAMED for line in cg.lines_for_job( row( registry, name ), ROOT, DATA, {}, registry[ "defaults" ] ) if "--catch-up-hours" not in line ]      # the catch-up lines are pinned in test_cron_generate
    code = f"{FLEET}/lupin/code-health/duplicate-check-daily/daily.log"
    assert got == [
        f"0 10-22 * * * {ENTRY} duplicate-check-lupin cron >> {code} 2>&1 # duplicate-check-daily-lupin",
        f"@reboot sleep 300 && {ENTRY} duplicate-check-lupin boot >> {code} 2>&1 # duplicate-check-daily-lupin",
        f"17 10 * * * {ENTRY} wiki-librarian-lupin cron >> {DATA}/librarian/librarian.log 2>&1 # wiki-librarian-tick-lupin",
        f"@reboot sleep 120 && {ENTRY} wiki-librarian-lupin boot >> {DATA}/librarian/librarian.log 2>&1 # wiki-librarian-tick-lupin",
        f"47 10 * * * {ENTRY} vector-refresh-lupin cron >> {DATA}/refresh/refresh.log 2>&1 # reuse-vector-refresh-lupin",
        f"@reboot sleep 240 && {ENTRY} vector-refresh-lupin boot >> {DATA}/refresh/refresh.log 2>&1 # reuse-vector-refresh-lupin",
    ]


@pytest.mark.parametrize( "name, argv", [
    ( "duplicate-check-lupin", [ f"{ROOT}/.venv/bin/python", "-m", "lupin_mcp.duplicate_check_daily", "--adaptive", "--branch", "auto",
                           "--claude-cli-path", "/home/someone/.local/bin/claude", "--trigger", "hand" ] ),
    ( "wiki-librarian-lupin", [ f"{ROOT}/.venv/bin/python", "-m", "cosa.repo.symindex.librarian_tick" ] ),
    ( "vector-refresh-lupin", [ f"{ROOT}/src/scripts/reuse-vector-refresh.sh" ] ),
] )
def test_a_lupin_run_command_has_no_root_flag( registry, name, argv ):
    got, env = job_service.run_command( registry, row( registry, name ), ROOT, DATA, "hand", {} )
    assert got == argv
    assert env[ "LUPIN_JOB_NAME" ] == name and env[ "LUPIN_ROOT" ] == ROOT and "COSA_VOICE_MANAGERS__LUPIN_MOBILE" not in env


@pytest.fixture
def fixed_clock( monkeypatch ):
    """Ensures: record writers see one end time and no crontab snapshot."""
    real = js.iso_now
    monkeypatch.setattr( js, "iso_now", lambda now=None: real( ENDED if now is None else now ) )
    monkeypatch.setattr( jsa.hs, "refresh_best_effort", lambda environ=None, now=None, run=None: True )


def attempt( outcome ):
    """Ensures: returns the last_attempt block of a run with the two fixed times."""
    return { "started_at": STARTED.isoformat(), "finished_at": ENDED.isoformat(), "trigger": "cron", "outcome": outcome,
             "stage": None, "failure": None, "evidence": None, "mode": None }


def record_of( job, scan, fix, work ):
    """Ensures: returns the whole job-summary record of a first clean run."""
    return { "schema": "job-summary/1", "job": job, "target": None, "written_at": ENDED.isoformat(), "last_attempt": attempt( "clean" ),
             "last_finished": { "started_at": STARTED.isoformat(), "outcome": "clean", "evidence": None }, "consecutive_failures": 0,
             "work_found_last_run": work, "scan_debt": scan, "fix_debt": fix,
             "recent": [ { "at": STARTED.isoformat(), "outcome": "clean", "mode": None } ] }


def test_the_librarian_record_of_a_fixed_run_is_unchanged( tmp_path, fixed_clock ):
    summary = { "ran": True, "findings": 3, "cleared": 1, "deferred": 0, "created": 2 }
    jsa.record_librarian( str( tmp_path ), summary, 0, STARTED, {} )
    scan = { "unit": "findings", "count": 3, "never_checked": None, "drained_last_run": 1, "arrived_last_interval": None, "freshness": None,
             "as_of": ENDED.isoformat(), "points": [ { "at": ENDED.isoformat(), "count": 3, "drained": 1 } ] }
    fix  = { "unit": "rows", "own_mark": None, "unfiled": 0, "opened_in_run": 2, "kind": "rows", "open_reported": None,
             "points": [ { "at": ENDED.isoformat(), "opened_total": 2 } ] }
    assert json.loads( ( tmp_path / "job-summary.json" ).read_text() ) == record_of( "wiki-librarian-lupin", scan, fix, 3 )


def test_the_vector_refresh_record_of_a_fixed_run_is_unchanged( tmp_path, fixed_clock ):
    summary = { "ran": True, "outcome": "built", "rows": 12, "built_at": "2026-11-29T10:19:00" }
    jsa.record_refresh( str( tmp_path ), summary, 0, {}, STARTED, {} )
    scan = { "unit": "hours", "count": None, "never_checked": None, "drained_last_run": None, "arrived_last_interval": None,
             "freshness": { "built_at": "2026-11-29T10:19:00", "stale_after_hours": 36 }, "as_of": ENDED.isoformat(), "points": [] }
    assert json.loads( ( tmp_path / "job-summary.json" ).read_text() ) == record_of( "vector-refresh-lupin", scan, None, 12 )


def test_the_history_line_keys_of_the_duplicate_check_before_the_changed_file_record():
    line = history.line_of( { "status": "ok", "trigger": "cron", "started_at": STARTED.isoformat() }, "x.json" )
    before = { "schema_version", "run_file", "started_at", "elapsed_seconds", "trigger", "mode", "status", "failure", "window_start", "window_end", "commits",
               "left_to_judge", "judged", "cap", "ceiling", "judge_calls", "findings", "groups", "group_sizes", "findings_by_commit", "filed", "already_filed",
               "queued_for_retry", "refused", "unreadable", "backfilled", "branch", "judge_model", "backlog_total", "rate_limited", "backoff_until",
               "input_tokens", "output_tokens", "cache_creation_tokens", "cache_read_tokens", "cost_usd", "usage_calls", "calls_per_hour" }
    assert before <= set( line ) and line[ "status" ] == "ok" and line[ "trigger" ] == "cron" and line[ "schema_version" ] == 3
