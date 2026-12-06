"""The cron wrapper survives a held lock, a missed slot, a refused login and a down store."""
import datetime
import fcntl
import json
import sys
import time
import types

import cosa.rest.job_registry as jr
from lupin_mcp import job_run as jr_mod
from lupin_mcp import job_summary as js


ON = types.SimpleNamespace( get_required=lambda key, return_type="string": "true" )


def fake( code=0, out="", err="" ):
    """Ensures: returns a runner stand-in that answers with the given result."""
    return lambda command, **kw: types.SimpleNamespace( returncode=code, stdout=out, stderr=err )


def never( command, **kw ):
    """Ensures: fails the test if the command is started."""
    raise AssertionError( "the command must not start" )


class Store:
    """A store stand-in that records what it was asked and answers as told."""

    def __init__( self, query=( True, 200, { "count": 0 } ), create=( True, 201, {} ) ):
        self.answer_query, self.answer_create, self.created, self.asked = query, create, [], []

    def query( self, key ):
        self.asked.append( key )
        return self.answer_query

    def create( self, payload ):
        self.created.append( payload )
        return self.answer_create


def runs( folder ):
    """Ensures: returns the run lines of a folder."""
    path = folder / js.RUNS_FILE
    return [ json.loads( line ) for line in path.read_text().splitlines() ] if path.exists() else []


# --- 1. Lock collision -------------------------------------------------------------------------------------------

def hold_lock( folder ):
    """Ensures: returns an open handle holding the job's run lock, as a run in flight would."""
    folder.mkdir( parents=True, exist_ok=True )
    handle = open( folder / jr_mod.LOCK_FILE, "a" )
    fcntl.flock( handle, fcntl.LOCK_EX | fcntl.LOCK_NB )
    return handle


def test_a_run_that_finds_the_lock_held_records_a_skipped_outcome_and_a_run_line( tmp_path ):
    held = hold_lock( tmp_path )
    try:
        code = jr_mod.run_and_report( tmp_path / "job-summary.json", "vector-refresh-lupin", [ "x" ], environ={}, runner=never, write_record=False, lines="vector_refresh" )
    finally:
        held.close()
    doc = json.loads( ( tmp_path / "job-summary.json" ).read_text() )
    assert code == 0
    assert doc[ "last_attempt" ][ "outcome" ] == "skipped" and doc[ "last_attempt" ][ "evidence" ] == jr_mod.HELD_REASON == "another run holds the lock"
    assert doc[ "consecutive_failures" ] == 0
    line = runs( tmp_path )[ -1 ]
    assert line[ "outcome" ] == "skipped" and line[ "reason" ] == "another run holds the lock" and line[ "trigger" ] == "cron"


def test_a_duplicate_check_that_finds_the_lock_held_gets_a_skipped_line_in_its_own_history_shape( tmp_path ):
    held = hold_lock( tmp_path )
    try:
        assert jr_mod.run_and_report( tmp_path / "job-summary.json", "duplicate-check-lupin-mobile", [ "x" ], environ={}, runner=never, write_record=False, lines="duplicate_check" ) == 0
    finally:
        held.close()
    line = runs( tmp_path )[ -1 ]
    assert line[ "status" ] == "skipped" and line[ "reason" ] == "another run holds the lock" and line[ "trigger" ] == "cron"
    assert "schema_version" in line and "judged" in line, "the line has the duplicate check's history shape"


def test_the_lock_is_free_again_after_a_run_so_the_next_run_starts( tmp_path ):
    seen = []
    def ran( command, **kw ):
        seen.append( command )
        return types.SimpleNamespace( returncode=0, stdout="", stderr="" )
    jr_mod.run_and_report( tmp_path / "s.json", "j", [ "a" ], environ={}, runner=ran )
    jr_mod.run_and_report( tmp_path / "s.json", "j", [ "b" ], environ={}, runner=ran )
    assert seen == [ [ "a" ], [ "b" ] ] and runs( tmp_path ) == []


def test_a_lock_that_cannot_be_opened_does_not_stop_the_job( tmp_path, capsys, monkeypatch ):
    import builtins
    real = builtins.open
    def refuse( path, *a, **kw ):
        if str( path ).endswith( jr_mod.LOCK_FILE ): raise PermissionError( "read-only" )
        return real( path, *a, **kw )
    monkeypatch.setattr( builtins, "open", refuse )
    assert jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=fake( 0 ) ) == 0
    assert "running without the lock" in capsys.readouterr().err


def test_the_boot_run_and_the_cron_run_of_2_dec_leave_one_run_and_one_skipped_record( tmp_path ):
    """The incident: the 10:26 boot run held the lock when the 10:30 cron line started."""
    path    = tmp_path / "job-summary.json"
    outcome = {}
    def boot( command, **kw ):
        outcome[ "cron" ] = jr_mod.run_and_report( path, "duplicate-check-lupin-mobile", [ "cron" ], environ={}, runner=never, write_record=False, lines="duplicate_check" )
        return types.SimpleNamespace( returncode=0, stdout="", stderr="" )
    assert jr_mod.run_and_report( path, "duplicate-check-lupin-mobile", [ "boot" ], environ={}, runner=boot, write_record=False, lines="duplicate_check", trigger="boot" ) == 0
    assert outcome[ "cron" ] == 0
    assert [ ( l[ "trigger" ], l[ "status" ] ) for l in runs( tmp_path ) ] == [ ( "cron", "skipped" ) ]


# --- 2. Missed slot: catch-up ------------------------------------------------------------------------------------

NOW = datetime.datetime( 2026, 12, 2, 11, 0, tzinfo=datetime.timezone.utc )


def summary_at( path, started ):
    """Ensures: writes a record whose last success began at started."""
    attempt = { "started_at": js.iso_now( started ), "finished_at": js.iso_now( started ), "trigger": "cron", "outcome": "clean", "stage": None, "failure": None, "evidence": None, "mode": None }
    js.write_summary( path, "j", attempt )


def test_a_job_is_due_when_its_last_success_is_older_than_the_window_or_missing( tmp_path ):
    path = tmp_path / "s.json"
    assert jr_mod.catch_up_due( path, 24, NOW ) is True, "no record at all"
    summary_at( path, NOW - datetime.timedelta( hours=2 ) )
    assert jr_mod.catch_up_due( path, 24, NOW ) is False
    summary_at( path, NOW - datetime.timedelta( hours=24, minutes=1 ) )
    assert jr_mod.catch_up_due( path, 24, NOW ) is True


def test_a_job_that_never_finished_is_due( tmp_path ):
    path    = tmp_path / "s.json"
    attempt = { "started_at": js.iso_now( NOW ), "finished_at": js.iso_now( NOW ), "trigger": "cron", "outcome": "failed", "stage": "command", "failure": "exit 1", "evidence": None, "mode": None }
    js.write_summary( path, "j", attempt )
    assert jr_mod.catch_up_due( path, 24, NOW ) is True


def registry( tmp_path, monkeypatch ):
    """Ensures: returns the env of a root whose registry holds job j, summary under out/."""
    reg = tmp_path / jr.REGISTRY_FILE
    reg.parent.mkdir( parents=True )
    entry = { "job": "j", "title": "J", "description": "Does a small thing.", "owner": "cheech", "summary_path": "{root}/out/j.json" }
    reg.write_text( json.dumps( { "schema": "job-registry/1", "defaults": {}, "jobs": [ entry ] } ) )
    import cosa.repo.symindex.paths as paths
    monkeypatch.setattr( paths, "data_dir", lambda root: tmp_path / "data" )
    return { "LUPIN_ROOT": str( tmp_path ) }


def test_a_catch_up_slot_runs_a_job_whose_last_success_is_stale_and_skips_a_fresh_one_without_a_record( tmp_path, monkeypatch, capsys ):
    env  = registry( tmp_path, monkeypatch )
    path = tmp_path / "out" / "j.json"
    now  = datetime.datetime.now().astimezone()
    summary_at( path, now - datetime.timedelta( hours=3 ) )
    before = path.read_text()
    assert jr_mod.main( [ "--job", "j", "--trigger", "cron", "--catch-up-hours", "24", "--", "x" ], env, never, config=ON ) == 0
    assert path.read_text() == before, "a slot that is not due writes nothing, so the record keeps its real runs"
    assert "not due" in capsys.readouterr().out
    summary_at( path, now - datetime.timedelta( hours=25 ) )
    assert jr_mod.main( [ "--job", "j", "--trigger", "cron", "--catch-up-hours", "24", "--", "x" ], env, fake( 0 ), config=ON ) == 0
    assert json.loads( path.read_text() )[ "last_finished" ][ "started_at" ] > js.iso_now( now - datetime.timedelta( minutes=1 ) )


def test_a_catch_up_slot_that_finds_a_run_in_flight_writes_nothing( tmp_path, monkeypatch, capsys ):
    """An hours-long rebuild must not fill the record with a skipped entry every hour."""
    env  = registry( tmp_path, monkeypatch )
    held = hold_lock( tmp_path / "out" )
    try:
        assert jr_mod.main( [ "--job", "j", "--trigger", "cron", "--catch-up-hours", "24", "--", "x" ], env, never, config=ON ) == 0
    finally:
        held.close()
    assert not ( tmp_path / "out" / "j.json" ).exists() and runs( tmp_path / "out" ) == []
    assert "already in flight" in capsys.readouterr().out


def test_without_the_catch_up_flag_every_slot_runs( tmp_path, monkeypatch ):
    env  = registry( tmp_path, monkeypatch )
    summary_at( tmp_path / "out" / "j.json", datetime.datetime.now().astimezone() )
    seen = []
    assert jr_mod.main( [ "--job", "j", "--", "x" ], env, lambda c, **kw: seen.append( c ) or types.SimpleNamespace( returncode=0, stdout="", stderr="" ), config=ON ) == 0
    assert seen == [ [ "x" ] ]


# --- 3. Refused login --------------------------------------------------------------------------------------------

LOGIN_OUT = "judging 3 definitions\nAPI Error: 401 {\"type\":\"error\",\"error\":{\"type\":\"authentication_error\"}}\n"


def test_a_run_that_hits_a_401_records_auth_failed_and_files_one_login_row( tmp_path ):
    store = Store()
    code  = jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=fake( 1, LOGIN_OUT ), store=store )
    doc   = json.loads( ( tmp_path / "s.json" ).read_text() )[ "last_attempt" ]
    assert code == jr_mod.EXIT_AUTH_FAILED
    assert doc[ "outcome" ] == jr_mod.AUTH_FAILED == "auth_failed" and doc[ "failure" ].startswith( "API Error: 401" )
    assert store.asked == [ jr_mod.AUTH_ROW_KEY ] and len( store.created ) == 1
    row = store.created[ 0 ]
    assert row[ "correlation_key" ] == jr_mod.AUTH_ROW_KEY and "log in" in row[ "title" ].lower() and "j" in row[ "body" ]
    assert "login row: filed" in doc[ "evidence" ]


def test_a_second_refused_run_does_not_file_a_second_row( tmp_path ):
    store = Store( query=( True, 200, { "count": 1 } ) )
    jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=fake( 1, LOGIN_OUT ), store=store )
    assert store.created == [] and "login row: already_filed" in json.loads( ( tmp_path / "s.json" ).read_text() )[ "last_attempt" ][ "evidence" ]


def test_each_known_login_failure_text_is_recognised_and_ordinary_text_is_not():
    for text in ( "API Error: 401 x", "Failed to authenticate. API Error", "ModelLoginExpired: the Claude login failed", "{\"type\":\"authentication_error\"}",
                  "JevConfigError: Jev refused the request with status 401" ):
        assert jr_mod.auth_failure( text ) is not None, text
    for text in ( "", "judged 401 definitions", "rate limit reached", "status 403" ):
        assert jr_mod.auth_failure( text ) is None, text


def test_an_own_record_job_that_failed_on_the_login_gets_its_record_relabelled_not_a_second_failure( tmp_path ):
    path = tmp_path / "s.json"
    def own( command, **kw ):
        attempt = { "started_at": js.iso_now(), "finished_at": js.iso_now(), "trigger": "cron", "outcome": "failed", "stage": "judging", "failure": "ModelLoginExpired: x", "evidence": None, "mode": None }
        js.write_summary( path, "j", attempt )
        return types.SimpleNamespace( returncode=1, stdout="ModelLoginExpired: the Claude login failed\n", stderr="" )
    assert jr_mod.run_and_report( path, "j", [ "x" ], environ={}, runner=own, write_record=False, store=Store() ) == jr_mod.EXIT_AUTH_FAILED
    doc = json.loads( path.read_text() )
    assert doc[ "consecutive_failures" ] == 1 and doc[ "last_attempt" ][ "outcome" ] == "auth_failed" and doc[ "last_attempt" ][ "stage" ] == "judging"
    assert doc[ "recent" ][ -1 ][ "outcome" ] == "auth_failed" and doc[ "last_attempt" ][ "failure" ] == "ModelLoginExpired: x"


def test_a_clean_run_that_mentions_a_401_in_passing_is_still_clean_and_files_nothing( tmp_path ):
    store = Store()
    assert jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=fake( 0, "judged 401 definitions\n" ), store=store ) == 0
    assert store.asked == [] and json.loads( ( tmp_path / "s.json" ).read_text() )[ "last_attempt" ][ "outcome" ] == "clean"


def test_the_streaming_runner_stops_the_command_at_the_first_login_failure_so_no_more_calls_are_spent():
    code    = "import sys, time; print('API Error: 401 unauthorized', flush=True); time.sleep( 30 ); print('second call')"
    began   = time.monotonic()
    done    = jr_mod.stream_run( [ sys.executable, "-c", code ], stop_on=jr_mod.auth_failure )
    assert time.monotonic() - began < 10, "the command was ended, not left to sleep"
    assert "second call" not in done.stdout and done.stopped_on.startswith( "API Error: 401" )


def test_the_streaming_runner_without_a_stop_rule_runs_to_the_end():
    done = jr_mod.stream_run( [ sys.executable, "-c", "print('API Error: 401'); print('after')" ] )
    assert "after" in done.stdout and done.stopped_on is None and done.returncode == 0


# --- 4. Store unreachable ----------------------------------------------------------------------------------------

def test_an_unreachable_store_queues_the_login_row_and_the_run_still_records( tmp_path ):
    store = Store( query=( False, None, { "error": "connection refused" } ) )
    code  = jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=fake( 1, LOGIN_OUT ), store=store )
    doc   = json.loads( ( tmp_path / "s.json" ).read_text() )[ "last_attempt" ]
    assert code == jr_mod.EXIT_AUTH_FAILED and store.created == [] and "login row: queued_for_retry" in doc[ "evidence" ]


def test_a_store_that_cannot_even_be_built_queues_the_row_and_never_raises( tmp_path, monkeypatch ):
    def broken(): raise OSError( "no api key file" )
    monkeypatch.setattr( jr_mod, "live_store", broken )
    assert jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=fake( 1, LOGIN_OUT ) ) == jr_mod.EXIT_AUTH_FAILED
    assert "login row: queued_for_retry" in json.loads( ( tmp_path / "s.json" ).read_text() )[ "last_attempt" ][ "evidence" ]


# --- the defensive branches ---------------------------------------------------------------------------------------

def test_a_lock_time_that_cannot_be_stamped_does_not_stop_the_run( tmp_path, monkeypatch ):
    def refuse( *a, **kw ): raise OSError( "read-only" )
    monkeypatch.setattr( jr_mod.os, "utime", refuse )
    assert jr_mod.run_and_report( tmp_path / "s.json", "j", [ "x" ], environ={}, runner=fake( 0 ) ) == 0


def test_the_live_store_is_the_duplicate_checks_store( monkeypatch ):
    from lupin_mcp import duplicate_check_filing as dcf
    made = types.SimpleNamespace()
    monkeypatch.setattr( dcf, "LiveStore", lambda: made )
    assert jr_mod.live_store() is made


def test_relabelling_leaves_a_missing_or_unfailed_record_and_an_unwritable_one_alone( tmp_path, monkeypatch ):
    path = tmp_path / "s.json"
    jr_mod.mark_auth_failed( path, "API Error: 401" )
    assert not path.exists()
    js.write_summary( path, "j", { "started_at": js.iso_now(), "finished_at": js.iso_now(), "trigger": "cron", "outcome": "clean" } )
    before = path.read_text()
    jr_mod.mark_auth_failed( path, "API Error: 401" )
    assert path.read_text() == before
    js.write_summary( path, "j", { "started_at": js.iso_now(), "finished_at": js.iso_now(), "trigger": "cron", "outcome": "failed" } )
    before = path.read_text()
    import cosa.utils.atomic_json as aj
    def refuse( *a, **kw ): raise OSError( "disk full" )
    monkeypatch.setattr( aj, "write_json_atomic", refuse )
    jr_mod.mark_auth_failed( path, "API Error: 401" )
    assert path.read_text() == before


def test_a_skipped_duplicate_check_line_that_cannot_be_written_is_dropped( tmp_path, monkeypatch ):
    from lupin_mcp import duplicate_check_history as history
    def refuse( *a, **kw ): raise OSError( "disk full" )
    monkeypatch.setattr( history, "append_line", refuse )
    jr_mod.record_skipped( tmp_path / "s.json", "dup", "cron", {}, None, "duplicate_check", jr_mod.HELD_REASON )
    assert json.loads( ( tmp_path / "s.json" ).read_text() )[ "last_attempt" ][ "outcome" ] == "skipped" and runs( tmp_path ) == []
