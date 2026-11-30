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
    for name in ( growth.RUN_ENV, growth.LOCK_KEY_ENV, growth.LOCK_WAIT_ENV ): monkeypatch.delenv( name, raising=False )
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
if [ "$2" = hold ]; then
    echo "hold" >> "$STUB_LOG"
    [ "${HOLD_RC:-0}" = 0 ] || exit "$HOLD_RC"
    echo "${READY_LINE:-held}" > "$3"
    exec sleep 30
fi
line="$2 ${4:-}"
[ "$#" -gt 4 ] && line="$line ${*:5}"
echo "$line" >> "$STUB_LOG"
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


@pytest.mark.parametrize( "run_rc, check_rc, expected", [ ( 0, 0, 0 ), ( 0, 1, 1 ), ( 7, 1, 7 ), ( 7, 0, 7 ), ( 0, 3, 3 ), ( 0, 5, 5 ) ] )
def test_the_runner_exit_is_the_tests_failure_first_then_the_check( tmp_path, run_rc, check_rc, expected ):
    rc, calls = _runner( tmp_path, f"row_growth_begin\nexit {run_rc}", CHECK_RC=str( check_rc ) )
    assert rc == expected and calls == [ "hold", "snapshot ", "check --purge-tokens" ]


def test_no_snapshot_means_the_tests_do_not_run( tmp_path ):
    rc, calls = _runner( tmp_path, "row_growth_begin\ntouch should-not-exist\nexit 0", SNAP_RC="3" )
    assert rc == 3 and calls == [ "hold", "snapshot " ]


def test_no_lock_means_no_snapshot_and_no_tests_and_the_holder_code_comes_through( tmp_path ):
    rc, calls = _runner( tmp_path, "row_growth_begin\nexit 0", HOLD_RC="4" )
    assert rc == 4 and calls == [ "hold" ]


def test_the_lock_is_held_while_the_tests_run_and_released_after( tmp_path ):
    pid  = tmp_path / "pid"
    body = f'row_growth_begin\nkill -0 "$ROW_GROWTH_HOLDER"\necho "$ROW_GROWTH_HOLDER" > "{pid}"\nexit 0'
    assert _runner( tmp_path, body )[ 0 ] == 0
    assert not growth._alive( int( pid.read_text() ) )


def test_a_nested_runner_leaves_the_check_to_the_outer_one( tmp_path ):
    rc, calls = _runner( tmp_path, "row_growth_begin\nexit 0", LUPIN_ROW_GROWTH_FILE="/tmp/outer" )
    assert rc == 0 and calls == [ ]


@pytest.mark.parametrize( "runner", [ "src/tests/run-lupin-smoke-tests.sh", "src/scripts/run-websocket-smoke-tests.sh" ] )
def test_both_dev_database_runners_begin_the_check( runner ):
    with open( os.path.join( cu.get_project_root(), runner ), encoding="utf-8" ) as handle: lines = [ l.strip() for l in handle ]
    assert lines.count( "row_growth_begin" ) == 1 and any( l.startswith( "source" ) and "test-row-growth.sh" in l for l in lines )


@pytest.mark.parametrize( "ready, expected", [ ( "held 4242", "--lock-backend 4242" ), ( "skipped", "" ) ] )
def test_the_end_of_a_run_passes_the_holders_backend_to_the_check( tmp_path, ready, expected ):
    rc, calls = _runner( tmp_path, "row_growth_begin\nexit 0", READY_LINE=ready )
    assert rc == 0 and calls[ -1 ] == f"check --purge-tokens {expected}".rstrip()


# ── a test file removing what it made ─────────────────────────────────────────

def _removing( db, name=growth.EXPECTED_DATABASE, **kwargs ):
    said = []
    kwargs.setdefault( "timeout_s", 1 )   # a wait that never settles ends the test in a second
    kwargs.setdefault( "connect", _LockServer().connect )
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


# ── runs take turns ───────────────────────────────────────────────────────────

class _LockServer:
    """Postgres's advisory lock as run_lock uses it: one holder per key, with its label."""

    def __init__( self ):
        self.holders = { }

    @contextlib.contextmanager
    def connect( self ):
        server, label = self, [ ]

        class _Connection:
            def execute( self, statement, params=None ):
                sql = str( statement )
                if "set_config" in sql:
                    label.append( params[ "label" ] )
                    return None
                if "pg_try_advisory_lock" in sql:
                    return _Result( server.holders.setdefault( params[ "key" ], ( self, label[ 0 ] ) )[ 0 ] is self )
                if "pg_backend_pid" in sql:
                    return _Result( 4242 )
                if "pg_advisory_unlock" in sql:
                    assert server.holders.pop( params[ "key" ] )[ 0 ] is self
                    return None
                held = server.holders.get( params[ "key" ] )
                return _Result( None if held is None else ( held[ 1 ], "13:00" ) )

        yield _Connection()


class _Result:
    def __init__( self, value ): self.value = value
    def scalar( self ): return self.value
    def first( self ): return self.value


def test_a_second_run_is_refused_and_neither_runs_nor_deletes_the_first_runs_rows( db ):
    server, ran = _LockServer(), [ ]
    first,  _    = _removing( db, connect=server.connect, sleep=lambda s: None )
    second, said = _removing( db, connect=server.connect, wait_s=0 )
    with first:
        _notify( db[ 1 ], "n-first", "u-test" )
        with pytest.raises( growth.RunLockHeld, match="rowgrowth .* pid .*connected since 13:00" ):
            with second: ran.append( "second" )
        assert [ r[ 0 ] for r in db[ 1 ]( "SELECT id FROM notifications" ) ] == [ "n-first" ]
    assert ran == [ ] and server.holders == { } and len( said ) == 1 and "waiting" in said[ 0 ]


def test_a_second_run_waits_and_starts_only_after_the_first_has_cleaned_up( db ):
    server        = _LockServer()
    first, first_said = _removing( db, connect=server.connect, sleep=lambda s: None )
    first.__enter__()
    _notify( db[ 1 ], "n-first", "u-test" )
    waits = [ ]
    def sleep( seconds ):
        if not waits: first.__exit__( None, None, None )
        waits.append( seconds )
    second, second_said = _removing( db, connect=server.connect, sleep=sleep, wait_s=60 )
    with second:
        assert db[ 1 ]( "SELECT * FROM notifications" ) == [], "the first run removed its own row before this one began"
        _notify( db[ 1 ], "n-second", "u-test" )
    assert first_said  == [ "[row-growth] removed 1 notifications rows this test file made" ]
    assert second_said[ 1: ] == [ "[row-growth] removed 1 notifications rows this test file made" ]
    assert server.holders == { }


def test_under_a_runner_that_holds_the_lock_a_test_file_does_not_ask_for_it( db, monkeypatch ):
    monkeypatch.setenv( growth.RUN_ENV, "/tmp/outer" )
    def connect(): raise AssertionError( "asked for a lock its runner already holds" )
    block, _ = _removing( db, connect=connect, sleep=lambda s: None )
    with block: _notify( db[ 1 ], "n-1", "u-test" )
    assert db[ 1 ]( "SELECT * FROM notifications" ) == []


def test_the_lock_is_released_when_the_block_raises():
    server = _LockServer()
    with pytest.raises( KeyError ):
        with growth.run_lock( server.connect ): raise KeyError( "boom" )
    assert server.holders == { }


def test_a_holder_that_ended_between_the_two_reads_is_said_to_be_unknown():
    server = _LockServer()
    server.holders[ growth.LOCK_KEY ] = ( object(), "gone" )
    said = [ ]
    def out( line ):
        said.append( line )
        server.holders.clear()
    with growth.run_lock( server.connect, out=out, sleep=lambda s: None ): pass
    assert "'gone'" in said[ 0 ]
    server.holders[ growth.LOCK_KEY ] = ( object(), "gone" )
    class _Vanishing( dict ):
        def get( self, key ): return None
    server.holders = _Vanishing( server.holders )
    with pytest.raises( growth.RunLockHeld, match="unknown" ):
        with growth.run_lock( server.connect, out=lambda line: None, wait_s=0 ): pass


def _hold( db, tmp_path, server, **kwargs ):
    ready, said = tmp_path / "ready", [ ]
    name        = kwargs.pop( "name", growth.EXPECTED_DATABASE )
    rc = growth.main( [ "hold", str( ready ), "--owner-pid", "123" ], db[ 0 ], lambda s: name,
                      out=said.append, connect=server.connect, **kwargs )
    return rc, ready, "\n".join( said )


def test_hold_keeps_the_lock_while_its_owner_runs( db, tmp_path ):
    server, answers, seen = _LockServer(), [ True, True, False ], [ ]
    def sleep( seconds ): seen.append( ( ( tmp_path / "ready" ).read_text(), list( server.holders ) ) )
    rc, _, _ = _hold( db, tmp_path, server, alive=lambda pid: answers.pop( 0 ), sleep=sleep )
    assert rc == 0 and seen == [ ( "held 4242\n", [ growth.LOCK_KEY ] ) ] * 2 and server.holders == { }


def test_hold_returns_four_and_writes_no_ready_file_when_another_run_holds_it( db, tmp_path, monkeypatch ):
    monkeypatch.setenv( growth.LOCK_WAIT_ENV, "0" )
    server = _LockServer()
    server.holders[ growth.LOCK_KEY ] = ( object(), "rowgrowth other pid 9" )
    rc, ready, said = _hold( db, tmp_path, server )
    assert rc == 4 and not ready.exists() and "NOT RUN" in said and "rowgrowth other pid 9" in said


def test_hold_on_another_database_takes_no_lock_and_lets_the_runner_go_on( db, tmp_path ):
    server = _LockServer()
    rc, ready, said = _hold( db, tmp_path, server, name="lupin_db_test" )
    assert rc == 0 and ready.read_text() == "skipped\n" and "SKIPPED" in said and server.holders == { }


def test_hold_needs_the_owner( db, tmp_path ):
    with pytest.raises( SystemExit ):
        growth.main( [ "hold", str( tmp_path / "r" ) ], db[ 0 ], lambda s: growth.EXPECTED_DATABASE )


def test_a_wait_that_ends_in_the_lock_runs_the_block_with_no_second_message():
    server = _LockServer()
    server.holders[ growth.LOCK_KEY ] = ( object(), "rowgrowth other pid 9" )
    said, waits = [ ], [ ]
    def sleep( seconds ):
        waits.append( seconds )
        if len( waits ) == 3: server.holders.clear()
    with growth.run_lock( server.connect, out=said.append, wait_s=60, sleep=sleep, clock=lambda: 0 ): pass
    assert len( waits ) == 3 and len( said ) == 1


@pytest.mark.parametrize( "row, lost", [
    ( ( "advisory", 1, 0, growth.LOCK_KEY, 1, 4242 ), False ),
    ( ( "advisory", 1, 0, growth.LOCK_KEY, 1, 9999 ), True ),
    ( ( "advisory", 0, 0, growth.LOCK_KEY, 1, 4242 ), True ),
    ( ( "advisory", 1, 0, 7, 1, 4242 ), True ),
    ( None, True ) ] )
def test_the_check_exits_five_unless_the_holders_backend_still_has_the_lock( db, tmp_path, row, lost ):
    db[ 1 ]( "CREATE TABLE pg_locks ( locktype, granted, classid, objid, objsubid, pid )" )
    if row: db[ 1 ]( "INSERT INTO pg_locks VALUES ( :a, :b, :c, :d, :e, :f )", **dict( zip( "abcdef", row ) ) )
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    rc, said = _main( db, [ "check", snap, "--lock-backend", "4242" ] )
    assert rc == ( growth.LOCK_LOST_RC if lost else 0 )
    assert ( "database backend 4242, no longer holds the run lock" in said ) is lost and ( "passed" in said ) is not lost


def test_a_lost_lock_still_purges_the_new_token_and_names_the_new_row( db, tmp_path ):
    db[ 1 ]( "CREATE TABLE pg_locks ( locktype, granted, classid, objid, objsubid, pid )" )
    snap = str( tmp_path / "s.json" )
    _main( db, [ "snapshot", snap ] )
    db[ 1 ]( "INSERT INTO refresh_tokens VALUES ( 'new-test', 'u-mock' )" )
    _io_row( db[ 1 ], 7001, "u-test" )
    rc, said = _main( db, [ "check", snap, "--lock-backend", "4242", "--purge-tokens" ] )
    assert rc == growth.LOCK_LOST_RC and "deleted 1 refresh tokens" in said
    assert "input_and_output: 1 test-account rows left behind" in said and "7001" in said
    assert db[ 1 ]( "SELECT * FROM refresh_tokens" ) == [ ]


def test_alive_is_true_for_a_running_process_and_false_once_it_ends_collected_or_not():
    child = subprocess.Popen( [ "sleep", "30" ] )
    assert growth._alive( child.pid )
    child.kill()
    os.waitid( os.P_PID, child.pid, os.WEXITED | os.WNOWAIT )   # ended, and left uncollected
    assert not growth._alive( child.pid )
    child.wait()
    assert not growth._alive( child.pid )


def test_the_default_lock_connection_is_one_autocommit_connection_of_the_engine( monkeypatch ):
    from cosa.rest.db import database
    engine = create_engine( "sqlite://" )
    monkeypatch.setattr( database, "engine", engine )
    monkeypatch.setattr( type( engine.connect() ), "execution_options", lambda self, **kw: self if kw == { "isolation_level": "AUTOCOMMIT" } else None )
    with growth._lock_connection() as connection:
        assert connection.execute( text( "SELECT 1" ) ).scalar() == 1
