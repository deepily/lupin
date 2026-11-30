"""
The row growth check: only a test account's new rows fail a run, and only new tokens go.

Venue: :7999 (unit, an in-memory sqlite database and a fake interpreter for the shell library).
"""
import contextlib
import json
import os
import shutil
import subprocess

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import cosa.utils.util as cu
from scripts import test_row_growth as growth

_LOGIN = "mock.jobs@lupin.example.org"


@pytest.fixture
def db( monkeypatch ):
    monkeypatch.setenv( growth.LOGIN_ENV, _LOGIN )
    engine = create_engine( "sqlite://", poolclass=StaticPool, connect_args={ "check_same_thread": False } )
    with engine.begin() as c:
        for table, ( key, id_columns, email_columns ) in growth.OWNED_TABLES.items():
            columns = [ "id" ] if table == "users" else [ key, *id_columns ]
            c.execute( text( f"CREATE TABLE {table} ( {', '.join( [ *columns, *email_columns ] )} )" ) )
        for uid, email in ( ( "u-test", "A@Test.com" ), ( "u-ex", "b@example.com" ), ( "u-mock", _LOGIN ), ( "u-real", "rick@gmail.com" ) ):
            c.execute( text( "INSERT INTO users VALUES ( :i, :e )" ), { "i": uid, "e": email } )

    @contextlib.contextmanager
    def open_session():
        with Session( engine ) as session:
            yield session
            session.commit()

    def run( sql, **params ):
        with open_session() as s:
            result = s.execute( text( sql ), params )
            return result.fetchall() if result.returns_rows else None

    return open_session, run


def _main( db, argv, name=growth.EXPECTED_DATABASE ):
    said = []
    rc   = growth.main( argv, db[ 0 ], lambda session: name, out=said.append )
    return rc, "\n".join( said )


def _notify( run, key, recipient ):
    run( "INSERT INTO notifications VALUES ( :k, :r )", k=key, r=recipient )


def test_a_run_that_leaves_nothing_passes_and_says_what_is_not_covered( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    assert _main( db, [ "snapshot", snap ] )[ 0 ] == 0
    rc, said = _main( db, [ "check", snap ] )
    assert rc == 0 and "passed" in said and "input_and_output rows with no user_id" in said


def _io_row( run, key, user_id ):
    run( "INSERT INTO input_and_output VALUES ( :k, :u )", k=key, u=user_id )


def test_a_new_io_row_of_a_test_account_fails_the_check( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    _io_row( db[ 1 ], 7001, "u-test" )
    rc, said = _main( db, [ "check", snap ] )
    assert rc == 1 and "input_and_output: 1 test-account rows left behind" in said and "7001" in said


def test_io_rows_with_no_user_id_or_a_real_user_do_not_fail_the_check( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    _io_row( db[ 1 ], 7002, None )
    _io_row( db[ 1 ], 7003, "u-real" )
    assert _main( db, [ "check", snap ] )[ 0 ] == 0


@pytest.mark.parametrize( "email", [ "A@Test.com", "gone@example.com", _LOGIN ] )
def test_a_row_that_stores_a_test_accounts_email_where_the_id_goes_fails_the_check( db, tmp_path, email ):
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    _io_row( db[ 1 ], 7006, email )
    rc, said = _main( db, [ "check", snap ] )
    assert rc == 1 and "input_and_output: 1 test-account rows left behind" in said and "7006" in said


def test_an_email_keyed_test_row_is_seen_when_no_test_account_is_registered( db, tmp_path ):
    db[ 1 ]( "DELETE FROM users" )
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    _io_row( db[ 1 ], 7007, "late@test.com" )
    assert _main( db, [ "check", snap ] )[ 0 ] == 1


def test_a_service_address_stored_where_the_id_goes_does_not_fail_the_check( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    _io_row( db[ 1 ], 7008, "claude.code@lupin.deepily.ai" )
    assert _main( db, [ "check", snap ] )[ 0 ] == 0


def test_the_block_removes_its_io_rows_and_keeps_the_ones_with_no_user_id( db ):
    block, said = _removing( db, sleep=lambda s: None )
    with block:
        _io_row( db[ 1 ], 7004, "u-test" )
        _io_row( db[ 1 ], 7005, None )
    assert [ r[ 0 ] for r in db[ 1 ]( "SELECT id FROM input_and_output" ) ] == [ 7005 ]
    assert said == [ "[row-growth] removed 1 input_and_output rows this test file made" ]


@pytest.mark.parametrize( "recipient", [ "u-test", "u-ex", "u-mock" ] )
def test_a_new_row_of_each_kind_of_test_account_fails_the_check( db, tmp_path, recipient ):
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    _notify( db[ 1 ], "n-1", recipient )
    rc, said = _main( db, [ "check", snap ] )
    assert rc == 1 and "notifications: 1 test-account rows left behind" in said and "n-1" in said


def test_live_traffic_and_the_audit_trail_do_not_fail_the_check( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    _notify( db[ 1 ], "n-real", "u-real" )
    db[ 1 ]( "CREATE TABLE auth_audit_log ( id, user_id, email )" )
    db[ 1 ]( "INSERT INTO auth_audit_log VALUES ( 1, 'u-test', 'a@test.com' )" )
    assert _main( db, [ "check", snap ] )[ 0 ] == 0


def test_a_row_that_was_there_before_is_not_new_even_when_another_was_removed( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    _notify( db[ 1 ], "n-old", "u-test" )
    _main( db, [ "snapshot", snap ] )
    db[ 1 ]( "DELETE FROM notifications" )
    _notify( db[ 1 ], "n-new", "u-test" )
    rc, said = _main( db, [ "check", snap ] )
    assert rc == 1 and "n-new" in said and "n-old" not in said


def test_rows_named_by_email_count_and_the_snapshot_holds_no_id( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    db[ 1 ]( "INSERT INTO password_reset_tokens VALUES ( 'secret-token', 'u-test' )" )
    _main( db, [ "snapshot", snap ] )
    assert "secret-token" not in ( tmp_path / "s.json" ).read_text()
    db[ 1 ]( "INSERT INTO failed_login_attempts VALUES ( 'f-1', 'never.made@test.com' )" )
    rc, said = _main( db, [ "check", snap ] )
    assert rc == 1 and "failed_login_attempts: 1" in said


def test_purge_deletes_only_the_new_tokens_of_test_accounts( db, tmp_path ):
    snap = str( tmp_path / "s.json" )
    add  = lambda jti, uid: db[ 1 ]( "INSERT INTO refresh_tokens VALUES ( :j, :u )", j=jti, u=uid )
    add( "old-test", "u-test" )
    _main( db, [ "snapshot", snap ] )
    add( "new-test", "u-mock" )
    add( "new-real", "u-real" )
    assert _main( db, [ "check", snap ] )[ 0 ] == 1
    assert len( db[ 1 ]( "SELECT * FROM refresh_tokens" ) ) == 3, "a check without the flag writes nothing"
    rc, said = _main( db, [ "check", snap, "--purge-tokens" ] )
    assert rc == 0 and "deleted 1 refresh tokens" in said
    assert sorted( r[ 0 ] for r in db[ 1 ]( "SELECT jti FROM refresh_tokens" ) ) == [ "new-real", "old-test" ]


def test_with_no_test_account_only_the_email_columns_are_read( db, tmp_path ):
    db[ 1 ]( "DELETE FROM users WHERE id != 'u-real'" )
    _notify( db[ 1 ], "n-1", "u-real" )
    with db[ 0 ]() as session:
        found = growth.owned_rows( session )
    assert found[ "notifications" ] == { } and found[ "users" ] == { }


def test_another_database_is_skipped_and_nothing_is_written( db, tmp_path ):
    snap     = tmp_path / "s.json"
    rc, said = _main( db, [ "snapshot", str( snap ) ], name="lupin_db_test" )
    assert rc == 0 and "SKIPPED" in said and "lupin_db_test" in said and not snap.exists()


def test_a_check_that_cannot_run_says_why_and_returns_three( db, tmp_path ):
    rc, said = _main( db, [ "check", str( tmp_path / "missing.json" ) ] )
    assert rc == 3 and "COULD NOT CHECK" in said and "FileNotFoundError" in said


def test_a_snapshot_that_names_no_table_is_refused( db, tmp_path ):
    snap = tmp_path / "s.json"
    snap.write_text( json.dumps( { } ) )
    assert _main( db, [ "check", str( snap ) ] )[ 0 ] == 3


# ── the shell library ─────────────────────────────────────────────────────────

_STUB = """#!/bin/bash
echo "$2 ${4:-}" >> "$STUB_LOG"
[ "$2" = snapshot ] && exit "${SNAP_RC:-0}"
exit "${CHECK_RC:-0}"
"""


def _runner( tmp_path, body, **env ):
    lib = tmp_path / "src" / "scripts" / "lib"
    lib.mkdir( parents=True )
    shutil.copy( os.path.join( cu.get_project_root(), "src/scripts/lib/test-row-growth.sh" ), lib )
    stub = tmp_path / ".venv" / "bin" / "python"
    stub.parent.mkdir( parents=True )
    stub.write_text( _STUB )
    stub.chmod( 0o755 )
    log    = tmp_path / "calls"
    clean  = { k: v for k, v in os.environ.items() if k != "LUPIN_ROW_GROWTH_FILE" }
    script = f'set -e\nsource "{lib}/test-row-growth.sh"\n{body}'
    done   = subprocess.run( [ "bash", "-c", script ], env={ **clean, "STUB_LOG": str( log ), **env }, capture_output=True, text=True, timeout=30 )
    return done.returncode, log.read_text().split( "\n" )[ :-1 ] if log.exists() else [ ]


@pytest.mark.parametrize( "run_rc, check_rc, expected", [ ( 0, 0, 0 ), ( 0, 1, 1 ), ( 7, 1, 7 ), ( 7, 0, 7 ), ( 0, 3, 3 ) ] )
def test_the_runner_exit_is_the_tests_failure_first_then_the_check( tmp_path, run_rc, check_rc, expected ):
    rc, calls = _runner( tmp_path, f"row_growth_begin\nexit {run_rc}", CHECK_RC=str( check_rc ) )
    assert rc == expected and calls == [ "snapshot ", "check --purge-tokens" ]


def test_no_snapshot_means_the_tests_do_not_run( tmp_path ):
    rc, calls = _runner( tmp_path, "row_growth_begin\ntouch should-not-exist\nexit 0", SNAP_RC="3" )
    assert rc == 3 and calls == [ "snapshot " ]


def test_a_nested_runner_leaves_the_check_to_the_outer_one( tmp_path ):
    rc, calls = _runner( tmp_path, "row_growth_begin\nexit 0", LUPIN_ROW_GROWTH_FILE="/tmp/outer" )
    assert rc == 0 and calls == [ ]


@pytest.mark.parametrize( "runner", [ "src/tests/run-lupin-smoke-tests.sh", "src/scripts/run-websocket-smoke-tests.sh" ] )
def test_both_dev_database_runners_begin_the_check( runner ):
    with open( os.path.join( cu.get_project_root(), runner ), encoding="utf-8" ) as handle: lines = [ l.strip() for l in handle ]
    assert lines.count( "row_growth_begin" ) == 1 and any( l.startswith( "source" ) and "test-row-growth.sh" in l for l in lines )


# ── a test file removing what it made ─────────────────────────────────────────

def _removing( db, name=growth.EXPECTED_DATABASE, **kwargs ):
    said = []
    kwargs.setdefault( "timeout_s", 1 )   # a wait that never settles ends the test in a second
    return growth.removing_new_rows( db[ 0 ], lambda session: name, out=said.append, **kwargs ), said


def test_the_block_removes_only_the_new_test_account_rows( db ):
    _notify( db[ 1 ], "n-old", "u-test" )
    block, said = _removing( db, sleep=lambda s: None )
    with block:
        _notify( db[ 1 ], "n-new",  "u-test" )
        _notify( db[ 1 ], "n-real", "u-real" )
        db[ 1 ]( "INSERT INTO api_keys VALUES ( 'k-1', 'u-test' )" )
    assert sorted( r[ 0 ] for r in db[ 1 ]( "SELECT id FROM notifications" ) ) == [ "n-old", "n-real" ]
    assert len( db[ 1 ]( "SELECT * FROM api_keys" ) ) == 1, "a table outside the list is left for the check to report"
    assert said == [ "[row-growth] removed 1 notifications rows this test file made" ]


def test_a_row_written_after_the_block_ends_is_waited_for_and_removed( db ):
    waits = []
    def sleep( seconds ):
        waits.append( seconds )
        if len( waits ) == 2: _notify( db[ 1 ], "n-late", "u-test" )
    block, _ = _removing( db, sleep=sleep, quiet_polls=3, poll_seconds=5 )
    with block: pass
    assert db[ 1 ]( "SELECT * FROM notifications" ) == [] and len( waits ) > 3 and set( waits ) == { 5 }


def test_the_wait_ends_as_soon_as_the_rows_stay_quiet( db ):
    waits = []
    block, _ = _removing( db, sleep=waits.append, clock=lambda: len( waits ), timeout_s=100, quiet_polls=3 )
    with block: _notify( db[ 1 ], "n-1", "u-test" )
    assert len( waits ) == 3


def test_the_wait_ends_at_the_time_limit_while_rows_keep_coming( db ):
    count = []
    def sleep( seconds ):
        count.append( 1 )
        _notify( db[ 1 ], f"n-{len( count )}", "u-test" )
    block, _ = _removing( db, sleep=sleep, clock=lambda: len( count ) * 5, timeout_s=15, poll_seconds=5 )
    with block: pass
    assert len( count ) == 3
    assert db[ 1 ]( "SELECT * FROM notifications" ) == [], "every row seen by the last read is removed"


def test_rows_are_removed_when_the_block_raises_and_the_error_comes_through( db ):
    block, _ = _removing( db, sleep=lambda s: None )
    with pytest.raises( RuntimeError, match="boom" ):
        with block:
            _notify( db[ 1 ], "n-1", "u-test" )
            raise RuntimeError( "boom" )
    assert db[ 1 ]( "SELECT * FROM notifications" ) == []


def test_another_database_runs_the_block_and_deletes_nothing( db ):
    block, said = _removing( db, name="lupin_db_test" )
    with block: _notify( db[ 1 ], "n-1", "u-test" )
    assert len( db[ 1 ]( "SELECT * FROM notifications" ) ) == 1 and said == []


def test_with_no_arguments_it_binds_the_configured_database( db, monkeypatch ):
    from cosa.rest.db import database
    asked = []
    class _Session:
        def execute( self, statement ):
            asked.append( str( statement ) )
            return type( "R", (), { "scalar": lambda self: "lupin_db_test" } )()
    @contextlib.contextmanager
    def fake_get_db(): yield _Session()
    monkeypatch.setattr( database, "get_db", fake_get_db )
    with growth.removing_new_rows(): pass
    assert asked == [ "SELECT current_database()" ]


@pytest.mark.parametrize( "name", [ "test_notifications.py", "test_queue_workflow.py", "test_queue_filtering_smoke.py" ] )
def test_each_leaking_smoke_file_removes_its_rows_under_pytest_and_as_a_script( name ):
    with open( os.path.join( cu.get_project_root(), "src/tests/lupin_smoke", name ), encoding="utf-8" ) as handle: source = handle.read()
    uses = 1 if name == "test_queue_filtering_smoke.py" else 2
    assert source.count( "with removing_new_rows():" ) == uses and "autouse=True" in source
