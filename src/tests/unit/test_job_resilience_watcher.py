"""The jobs page reads a refused login, a live run and a long rebuild without a false alert."""
import datetime
import fcntl
import json
import pathlib
import types
import zoneinfo

import cosa.rest.job_registry as jr
import cosa.rest.job_service as svc
from lupin_mcp import job_run as jr_mod
from lupin_mcp import job_summary as js

NY = zoneinfo.ZoneInfo( "America/New_York" )


def at( hhmm, day=2 ):
    """Ensures: returns 2 Dec 2026 (or the given day) at hh:mm in New York."""
    hour, minute = ( int( part ) for part in hhmm.split( ":" ) )
    return datetime.datetime( 2026, 12, day, hour, minute, tzinfo=NY )


def write_registry( root, jobs ):
    """Ensures: writes a job-registry/1 file under root and returns root."""
    base = { "grace_minutes": 30, "notify_interval_minutes": 30, "window_days": 7, "growth_min_items": 5, "growth_min_percent": 5, "lock_stale_seconds": 10800, "run_env": { "LUPIN_ROOT": "{root}" } }
    path = pathlib.Path( root ) / jr.REGISTRY_FILE
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( json.dumps( { "schema": "job-registry/1", "defaults": base, "jobs": jobs } ) )
    return root


def job( name, **over ):
    """Ensures: returns a registry job whose summary is s/<name>/job-summary.json."""
    return { "job": name, "title": name.upper(), "description": "Does a small thing. It runs on a timer.", "owner": "cheech", "schedule": [ { "cron": "0 10 * * *" } ],
             "summary_path": f"{{root}}/s/{name}/job-summary.json", **over }


class Deps:
    """Fake inputs: a boot time and a set of held lock paths."""

    def __init__( self, boot, locks=(), since=None ):
        self.boot, self.locks, self.since = boot, { str( p ) for p in locks }, since

    def lock_since( self, path ): return self.since

    def boot_time( self ): return self.boot

    def unit_state( self, unit, health_url=None ): return None

    def crontab_text( self ): return None

    def host_zone( self ): return None

    def in_container( self ): return False

    def lock_held( self, path ): return str( path ) in self.locks

    def store_counts( self, key, now, days, project=None ): return None


def attempt( started, outcome="clean", **over ):
    """Ensures: returns an attempt that began and ended at started."""
    return { "started_at": js.iso_now( started ), "finished_at": js.iso_now( started ), "trigger": "cron", "outcome": outcome, "stage": None, "failure": None, "evidence": None, "mode": None, **over }


def page( root, now, deps ):
    """Ensures: returns the one job of the page."""
    return svc.build_response( root, pathlib.Path( root ) / "data", now, deps )[ "jobs" ][ 0 ]


# --- auth_failed is an outcome of its own ------------------------------------------------------------------------

def test_auth_failed_is_an_outcome_that_counts_as_a_failure_and_never_as_finished( tmp_path ):
    path = tmp_path / "s.json"
    js.write_summary( path, "j", attempt( at( "10:00" ) ) )
    doc = js.write_summary( path, "j", attempt( at( "11:00" ), "auth_failed", stage="judging", failure="API Error: 401" ) )
    assert "auth_failed" in js.OUTCOMES and "auth_failed" not in js.FINISHED
    assert doc[ "consecutive_failures" ] == 1 and doc[ "last_finished" ][ "started_at" ] == js.iso_now( at( "10:00" ) )
    kept = js.write_summary( path, "j", attempt( at( "12:00" ), "skipped" ), keep_failed=True )
    assert kept[ "last_attempt" ][ "outcome" ] == "auth_failed", "keep_failed keeps a refused login in view as it keeps a failure"


def test_the_page_calls_a_refused_login_failing_and_says_to_log_in( tmp_path ):
    root = write_registry( tmp_path, [ job( "j" ) ] )
    js.write_summary( tmp_path / "s" / "j" / "job-summary.json", "j", attempt( at( "10:00" ), "auth_failed", failure="API Error: 401" ) )
    got  = page( root, at( "10:10" ), Deps( at( "08:00" ) ) )
    assert got[ "state" ] == "failing"
    assert any( "log in again" in r[ "text" ] for r in got[ "reasons" ] ), got[ "reasons" ]


def test_job_run_records_a_refused_login_as_auth_failed( tmp_path ):
    store = types.SimpleNamespace( query=lambda key: ( True, 200, { "count": 1 } ), create=lambda payload: ( True, 201, {} ) )
    out   = "API Error: 401 authentication_error\n"
    jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=lambda c, **kw: types.SimpleNamespace( returncode=1, stdout=out, stderr="" ), store=store )
    doc = json.loads( ( tmp_path / "s.json" ).read_text() )
    assert doc[ "last_attempt" ][ "outcome" ] == "auth_failed" and doc[ "consecutive_failures" ] == 1


# --- a run in flight is alive ------------------------------------------------------------------------------------

def test_a_job_whose_wrapper_lock_is_held_is_running_not_silent_its_age_read_from_the_lock( tmp_path ):
    """The record still shows yesterday's run, so the lock's start time says the run is young."""
    root = write_registry( tmp_path, [ job( "lib" ) ] )
    js.write_summary( tmp_path / "s" / "lib" / "job-summary.json", "lib", attempt( at( "09:30", 1 ) ) )
    lock = tmp_path / "s" / "lib" / jr_mod.LOCK_FILE
    assert page( root, at( "11:00" ), Deps( at( "08:00" ) ) )[ "state" ] == "silent", "control: due 10:00, nothing since, no lock"
    got = page( root, at( "11:00" ), Deps( at( "08:00" ), locks=[ lock ], since=at( "10:20" ) ) )
    assert got[ "running" ] and got[ "state" ] != "silent"
    stale = page( root, at( "11:00" ), Deps( at( "08:00" ), locks=[ lock ], since=at( "06:00" ) ) )
    assert not stale[ "running" ] and stale[ "state" ] == "silent", "a lock held five hours is past the three-hour default"


def test_job_run_stamps_its_lock_with_the_run_start_and_the_live_inputs_read_it( tmp_path ):
    seen = {}
    def ran( command, **kw ):
        deps = svc.LiveDeps( str( tmp_path ), tmp_path )
        path = tmp_path / jr_mod.LOCK_FILE
        seen[ "held" ], seen[ "since" ] = deps.lock_held( path ), deps.lock_since( path )
        return types.SimpleNamespace( returncode=0, stdout="", stderr="" )
    before = datetime.datetime.now().astimezone().replace( microsecond=0 )
    jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=ran )
    assert seen[ "held" ] is True and seen[ "since" ] >= before - datetime.timedelta( seconds=1 )
    assert svc.LiveDeps( str( tmp_path ), tmp_path ).lock_since( tmp_path / "missing.lock" ) is None


# --- a long rebuild is alive -------------------------------------------------------------------------------------

def test_a_vector_refresh_holding_its_lock_for_eleven_hours_is_running_when_its_row_allows_it( tmp_path ):
    """1 Dec: the rebuild ran 40,503 s under the purpose-line limit of 10 jobs an hour."""
    lock = "{root}/vector-build.lock"
    for allow, want in ( ( None, "silent" ), ( 86400, "running" ) ):
        root = write_registry( tmp_path / str( allow ), [ job( "vec", lock_path=lock, schedule=[ { "cron": "17 11 * * *" } ], **( { "lock_stale_seconds": allow } if allow else {} ) ) ] )
        js.write_summary( pathlib.Path( root ) / "s" / "vec" / "job-summary.json", "vec", attempt( at( "10:20", 1 ), "skipped" ) )      # the boot run's start, still building
        got = page( root, at( "21:00", 1 ), Deps( at( "10:16", 1 ), locks=[ pathlib.Path( root ) / "vector-build.lock" ] ) )
        assert ( "running" if got[ "running" ] else got[ "state" ] ) == want, ( allow, got[ "state" ], got[ "running" ] )


def test_the_shipped_vector_refresh_rows_allow_a_day_long_rebuild():
    reg = jr.load_registry( pathlib.Path( __file__ ).resolve().parents[ 3 ] )
    rows = [ j for j in reg[ "jobs" ] if j[ "job" ].startswith( "vector-refresh-" ) ]
    assert len( rows ) == 2 and all( j[ "lock_stale_seconds" ] >= 86400 for j in rows )


# --- the morning of 2 Dec ----------------------------------------------------------------------------------------

def morning( tmp_path, monkeypatch, collision_recorded ):
    """
    Replay 2 Dec: boot 10:16, a boot run holds the lock 10:26-10:45, the 10:30 run collides.

    Ensures: returns the page's entry for the mobile duplicate check at 11:01, when the watcher filed its row.
    """
    entry = job( "dup", schedule=[ { "cron": "30 10-22 * * *" }, { "after_boot_seconds": 600 } ], own_summary=True, green_rule="duplicate_check" )
    root  = write_registry( tmp_path, [ entry ] )
    path  = tmp_path / "s" / "dup" / "job-summary.json"
    js.write_summary( path, "dup", attempt( at( "10:30", 1 ), mode="daily" ) )                       # the evening before
    path.parent.mkdir( parents=True, exist_ok=True )
    held = open( path.parent / jr_mod.LOCK_FILE, "a" )
    fcntl.flock( held, fcntl.LOCK_EX | fcntl.LOCK_NB )                                               # the boot run, in flight
    try:
        if collision_recorded:
            monkeypatch.setattr( js, "iso_now", lambda now=None: ( now or at( "10:30" ) ).replace( microsecond=0 ).isoformat() )
            assert jr_mod.run_and_report( path, "dup", [ "x" ], environ={}, runner=lambda c, **kw: 1 / 0, write_record=False, lines="duplicate_check" ) == 0
            monkeypatch.undo()
    finally:
        held.close()
    js.write_summary( path, "dup", attempt( at( "10:26" ), mode="daily", trigger="boot" ) )            # the boot run's own record, at 10:45
    return page( root, at( "11:01" ), Deps( at( "10:16" ) ) )


def test_the_10_30_collision_after_the_10_16_boot_raises_no_silent_alert( tmp_path, monkeypatch ):
    got = morning( tmp_path, monkeypatch, collision_recorded=True )
    assert got[ "state" ] != "silent" and not any( r[ "rule" ] == "silent" for r in got[ "reasons" ] ), got[ "reasons" ]


def test_control_without_the_skipped_record_the_same_morning_is_silent( tmp_path, monkeypatch ):
    """The test above can fail: this is the 2 Dec alert, reproduced."""
    assert morning( tmp_path, monkeypatch, collision_recorded=False )[ "state" ] == "silent"
