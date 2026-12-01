"""The duplicate check status router: the snapshot and the page, read from a real ledger."""
import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cosa.rest.routers import duplicate_check_status as dcs
from lupin_mcp import duplicate_check_history as hist

NOW = datetime.datetime( 2026, 11, 8, 12, 5, tzinfo=datetime.timezone( datetime.timedelta( hours=-5 ) ) )


@pytest.fixture
def client( tmp_path, monkeypatch ):
    """Ensures: a client over the router, with one finished run and a fixed clock."""
    hist.append_line( tmp_path, hist.line_of( { "status": "carried", "trigger": "cron", "started_at": "2026-11-08T11:00:00-05:00", "carried": [ 1, 2, 3 ], "owed": 9, "judged": 6,
                                                 "judge_calls": 6, "elapsed_seconds": 20.0, "branch": "wip-x" }, "r.json" ) )
    monkeypatch.setattr( dcs, "runs_folder", lambda: tmp_path )
    monkeypatch.setattr( dcs.job_summary, "clock", lambda: NOW )
    monkeypatch.setattr( dcs, "installed_crontab", lambda: ( "0 10 * * * run # duplicate-check-daily-lupin\n", None ) )
    app = FastAPI()
    app.include_router( dcs.router )
    return TestClient( app )


def test_the_status_endpoint_answers_the_snapshot( client ):
    body = client.get( "/api/duplicate-check/status" ).json()
    assert body[ "backlog" ][ "left_to_judge" ] == 3 and body[ "runs" ][ 0 ][ "branch" ] == "wip-x" and body[ "as_of" ] == NOW.isoformat()


def test_the_job_summary_endpoint_answers_the_v1_record( client ):
    body = client.get( "/api/duplicate-check/job-summary" ).json()
    assert body[ "schema" ] == "job-summary/1" and body[ "scan_debt" ][ "count" ] == 3 and "health" not in body and body[ "target" ] is None


def test_the_page_is_html_that_browsers_revalidate( client ):
    page = client.get( "/app/duplicate-check" )
    assert page.status_code == 200 and page.headers[ "content-type" ].startswith( "text/html" ) and page.headers[ "cache-control" ] == "no-cache"
    assert "Duplicate check" in page.text and "wip-x" in page.text


def test_the_folder_is_the_servers_own( monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", "/d" )
    assert str( dcs.runs_folder() ) == "/d/lupin/code-health/duplicate-check-daily"


def test_the_status_endpoint_carries_the_installed_schedule_and_is_not_silent_for_this_mornings_daily_run( client ):
    body = client.get( "/api/duplicate-check/status" ).json()
    assert body[ "schedule" ] == { "cron": [ "0 10 * * *" ], "verified": True } and body[ "health" ] != "silent"


def test_a_crontab_from_the_host_snapshot_is_read_in_the_hosts_zone( tmp_path, monkeypatch ):
    zone = datetime.timezone( datetime.timedelta( hours=-4 ) )
    hist.append_line( tmp_path, hist.line_of( { "status": "ok", "trigger": "cron", "started_at": "2026-11-08T10:00:00-04:00", "carried": [], "owed": 0, "judged": 0, "judge_calls": 0, "elapsed_seconds": 1.0 }, "r.json" ) )
    monkeypatch.setattr( dcs, "runs_folder", lambda: tmp_path )
    monkeypatch.setattr( dcs.job_summary, "clock", lambda: NOW )
    monkeypatch.setattr( dcs, "installed_crontab", lambda: ( "0 10 * * * run # duplicate-check-daily-lupin\n", zone ) )
    snap = dcs.snapshot_now()
    assert snap[ "as_of" ] == NOW.astimezone( zone ).isoformat() and snap[ "schedule" ][ "verified" ] is True


def test_installed_crontab_asks_the_job_cards_live_inputs_for_the_text_and_the_zone( monkeypatch ):
    from cosa.rest.routers import job_summary
    class Deps:
        """Ensures: answers like LiveDeps when the crontab came from the snapshot."""
        def crontab_text( self ): return "tab"
        def host_zone( self ): return "zone"
    monkeypatch.setattr( job_summary, "live_deps", lambda: ( "root", "data", Deps() ) )
    assert dcs.installed_crontab() == ( "tab", "zone" )


def test_the_page_carries_the_installed_schedule_so_a_snapshot_without_it_reddens( client ):
    page = client.get( "/app/duplicate-check" ).text
    assert "Schedule read from the crontab: 0 10 * * *." in page and "lateness is not judged" not in page


SCRATCH = "scratch-app"
ROWS    = [ { "job": "duplicate-check-lupin", "cron_tag": "duplicate-check-daily-lupin", "run": { "argv": [ "p", "-m", dcs.DAILY_MODULE ] } },
            { "job": f"duplicate-check-{SCRATCH}", "repo": SCRATCH, "cron_tag": f"duplicate-check-daily-{SCRATCH}", "correlation_key": f"epic:dupcheck-{SCRATCH}-",
              "run": { "argv": [ "p", "-m", dcs.DAILY_MODULE ] } },
            { "job": "wiki-librarian-rowless-app", "repo": "rowless-app", "run": { "argv": [ "p", "-m", "cosa.repo.symindex.librarian_tick" ] } } ]


@pytest.fixture
def repos( tmp_path, monkeypatch ):
    """
    Serve Lupin's row, the scratch repo's row and a repo with no duplicate-check row.

    Ensures:
        - each name but `unregistered` is registered, and the scratch repo has one finished run
        - the real reuse_ledger_sync.repo_root reads each row's checkout, which is not on disk, as in a server container
    """
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    rows = [ { **r, "repo_root": str( tmp_path / "checkouts" / r[ "repo" ] ) } if "repo" in r else r
             for r in ROWS + [ { **ROWS[ 1 ], "job": "x", "repo": "unregistered" } ] ]
    monkeypatch.setattr( dcs.job_registry, "load_registry", lambda root: { "jobs": rows } )
    monkeypatch.setattr( dcs.paths, "registered_repo_names", lambda config: [ "lupin", SCRATCH, "rowless-app" ] )
    monkeypatch.setattr( dcs, "installed_crontab", lambda: ( f"30 11 * * * run # duplicate-check-daily-{SCRATCH}\n", None ) )
    monkeypatch.setattr( dcs.job_summary, "clock", lambda: NOW )
    hist.append_line( tmp_path / "data" / SCRATCH / "code-health" / "duplicate-check-daily",
                      hist.line_of( { "status": "ok", "trigger": "cron", "started_at": "2026-11-08T11:30:00-05:00", "carried": [], "owed": 0, "judged": 4, "judge_calls": 4,
                                      "elapsed_seconds": 2.0, "branch": "wip-scratch" }, "r.json" ) )
    app = FastAPI()
    app.include_router( dcs.router )
    return TestClient( app )


def test_a_registered_repo_with_a_row_answers_with_its_name_folder_and_job( repos ):
    body = repos.get( f"/api/duplicate-check/status?repo={SCRATCH}" ).json()
    assert ( body[ "repo" ], body[ "job" ], body[ "runs" ][ 0 ][ "branch" ] ) == ( SCRATCH, f"duplicate-check-{SCRATCH}", "wip-scratch" )
    assert body[ "schedule" ][ "cron" ] == [ "30 11 * * *" ]
    record = repos.get( f"/api/duplicate-check/job-summary?repo={SCRATCH}" ).json()
    assert ( record[ "job" ], record[ "fix_debt" ][ "own_mark" ] ) == ( f"duplicate-check-{SCRATCH}", f"prefix:epic:dupcheck-{SCRATCH}-" )
    assert f"Duplicate check: {SCRATCH} " in repos.get( f"/app/duplicate-check?repo={SCRATCH}" ).text


def test_lupin_by_name_answers_from_lupins_row_with_the_default_mark( repos ):
    body = repos.get( "/api/duplicate-check/status?repo=lupin" ).json()
    assert ( body[ "repo" ], body[ "job" ], body[ "summary" ][ "fix_debt" ][ "own_mark" ] ) == ( "lupin", "duplicate-check-lupin", "prefix:epic:dupcheck-" )


@pytest.mark.parametrize( "name", [ "lupin-mobile", "rowless-app", "unregistered", "../lupin", "" ] )
@pytest.mark.parametrize( "path", [ "/api/duplicate-check/status", "/api/duplicate-check/job-summary", "/app/duplicate-check" ] )
def test_a_repo_without_a_registered_duplicate_check_row_is_404_on_every_route( repos, path, name ):
    assert repos.get( path, params={ "repo": name } ).status_code == 404
