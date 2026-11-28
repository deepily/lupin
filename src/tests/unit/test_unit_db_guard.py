"""
A unit test cannot open a real database connection (added after a test rewrote rows).

The planted test below calls the real session factory, as a test that forgot its fake would.
"""
import os
import pathlib
import subprocess
import types

import psycopg2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from cosa.utils import unit_db_guard as guard
from tests.unit.test_unit_guard_refuses_live_servers import _root_hooks
from tests.unit.test_unit_network_guard import _install_real_guard, _run_pytest


@pytest.fixture( autouse=True )
def context():
    """
    Give a test the guard's state to move about, and put it back.

    The refusals a test plants are dropped too, or this file would fail every run it is in.
    """
    before, seen = dict( guard.state ), len( guard.refused )
    yield guard.state
    guard.state.update( before )
    del guard.refused[ seen: ]


def test_a_planted_get_db_is_refused():
    from cosa.rest.db.database import get_db
    with pytest.raises( OperationalError ) as caught:
        with get_db() as session: session.execute( text( "select 1" ) )
    assert isinstance( caught.value.orig, guard.RealDatabaseRefused )


def test_a_direct_driver_connect_is_refused():
    with pytest.raises( guard.RealDatabaseRefused, match="lupin_db_dev" ): psycopg2.connect( dbname="lupin_db_dev", host="localhost" )


def test_a_planted_psql_command_is_refused():
    with pytest.raises( guard.RealDatabaseCommandRefused ): subprocess.run( [ "docker", "exec", "lupin-postgres", "psql", "-c", "select 1" ] )


@pytest.mark.allows_real_database
@pytest.mark.parametrize( "database", [ "lupin_db_dev", "lupin_db_prod" ] )
def test_the_opt_in_still_refuses_the_development_and_production_databases( database ):
    with pytest.raises( guard.RealDatabaseRefused, match=database ): psycopg2.connect( dbname=database, host="localhost" )


@pytest.mark.parametrize( "path, unit", [
    ( "/r/src/tests/unit/test_a.py", True ), ( "/r/src/tests/unit/deploy/test_a.py", True ), ( "/r/src/tests/unit", True ),
    ( "/r/src/cosa/tests/unit/rest/test_a.py", True ), ( "/r/src/cosa/tests/smoke/test_a.py", True ),
    ( "/r/src/cosa/agents/prediction_engine/tests/test_a.py", True ), ( "/r/src/tests/parity_oracle/test_tier0.py", True ),
    ( "/r/src/tests/integration/test_a.py", False ), ( "/r/src/tests/smoke/test_a.py", False ), ( "/r/src/tests/e2e_ui/test_a.py", False ),
    ( "/r/src/cosa/rest/db/database.py", False ), ( "/r", False ) ] )
def test_the_tier_is_told_by_path( path, unit ):
    assert guard.is_unit_path( path ) is unit


def test_the_roots_the_unit_runners_name_are_all_unit_paths():
    root = os.environ[ "LUPIN_ROOT" ]
    with open( os.path.join( root, "src/tests/run-cosa-tests.sh" ) ) as handle:
        line = next( l for l in handle if l.startswith( "CORE_DIRS=" ) )
    directories = line.split( '"' )[ 1 ].split()
    assert directories, "the runner names no directory"
    for directory in directories + [ "src/tests/unit/", "src/tests/parity_oracle/test_tier0.py" ]:
        assert guard.is_unit_path( os.path.join( root, directory ) ), directory


@pytest.mark.parametrize( "dsn, kwargs, expected", [
    ( None, { "dbname": "a" }, "a" ), ( None, { "database": "b" }, "b" ), ( "host=h dbname=c", {}, "c" ),
    ( "postgresql://u@h:5/d", {}, "d" ), ( "dbname=c", { "dbname": "e" }, "e" ), ( "not a dsn", {}, None ), ( None, {}, None ) ] )
def test_the_database_name_is_read_from_every_form( dsn, kwargs, expected, monkeypatch ):
    monkeypatch.delenv( "PGDATABASE", raising=False )
    assert guard.database_of( dsn, kwargs ) == expected


def test_the_environment_names_the_database_when_nothing_else_does( monkeypatch ):
    monkeypatch.setenv( "PGDATABASE", "from-env" )
    assert guard.database_of( None, {} ) == "from-env"


def connects():
    """A stand-in driver that records what reached it."""
    reached = []
    return reached, guard.guarded_connect( lambda *args, **kwargs: reached.append( ( args, kwargs ) ) )


def test_outside_the_unit_tier_the_driver_is_reached( context ):
    context.update( unit=False, marked=False )
    reached, connect = connects()
    connect( dbname="lupin_db_dev" )
    assert reached == [ ( ( None, None, None ), { "dbname": "lupin_db_dev" } ) ]


def test_an_opted_in_test_reaches_another_database_but_not_an_unnamed_one( context, monkeypatch ):
    monkeypatch.delenv( "PGDATABASE", raising=False )
    context.update( unit=True, marked=True )
    reached, connect = connects()
    connect( dbname="lupin_db_test" )
    with pytest.raises( guard.RealDatabaseRefused ): connect()
    assert len( reached ) == 1


def test_allowing_opts_in_for_its_block_only_and_never_for_a_protected_database( context ):
    context.update( unit=True, marked=False )
    reached, connect = connects()
    with guard.allowing():
        connect( dbname="postgres" )
        with pytest.raises( guard.RealDatabaseRefused ): connect( dbname="lupin_db_dev" )
    with pytest.raises( guard.RealDatabaseRefused ): connect( dbname="postgres" )
    assert len( reached ) == 1 and context[ "allowed" ] == 0


def test_a_refusal_is_recorded_with_the_test_that_asked( context ):
    guard.set_context( "/r/src/tests/unit/test_a.py", "the-node", False )
    seen = len( guard.refused )
    with pytest.raises( guard.RealDatabaseRefused, match="the-node" ): connects()[ 1 ]( dbname="postgres" )
    assert guard.refused[ seen: ] == [ ( "the-node", "postgres" ) ]


@pytest.mark.parametrize( "command", [
    [ "psql", "-c", "x" ], [ "/usr/bin/pg_dump", "db" ], [ "dropdb", "x" ], "psql -c x",
    [ "docker", "exec", "-i", "lupin-postgres", "psql" ], [ "docker", "compose", "exec", "postgres", "pg_restore" ] ] )
def test_a_database_command_is_recognised( command ):
    assert guard.is_database_command( command )


@pytest.mark.parametrize( "command", [
    [ "git", "grep", "psql" ], [ "docker", "ps" ], [ "docker", "exec", "c", "ls" ], "echo psql", [], "" ] )
def test_other_commands_are_not( command ):
    assert not guard.is_database_command( command )


def test_a_command_outside_the_unit_tier_runs( context ):
    context.update( unit=False )
    reached = []
    guard.guarded_popen( lambda self, args, *a, **k: reached.append( args ) )( object(), [ "psql" ] )
    assert reached == [ [ "psql" ] ]


@pytest.mark.parametrize( "command", [
    pathlib.Path( "/bin/true" ), b"/bin/true", ( a for a in [ "/bin/echo", "hi" ] ), [ pathlib.Path( "/bin/echo" ), b"hi" ] ] )
def test_every_legal_command_form_still_starts( command ):
    assert subprocess.run( command, capture_output=True ).returncode == 0


@pytest.mark.parametrize( "command", [
    pathlib.Path( "/nonexistent/psql" ), b"/nonexistent/psql -c x", ( a for a in [ "/nonexistent/psql", "-c", "x" ] ),
    [ pathlib.Path( "/nonexistent/dropdb" ), b"x" ] ] )
def test_a_database_command_is_refused_in_every_form( command ):
    # The programs are named at paths that do not exist, so a guard that misses one starts nothing.
    with pytest.raises( guard.RealDatabaseCommandRefused ): subprocess.run( command )


@pytest.mark.parametrize( "dsn, kwargs", [
    ( None, { "dbname": "postgresql://u@h/lupin_db_dev" } ), ( None, { "dbname": "postgres://u@h/lupin_db_dev" } ),
    ( None, { "dbname": "host=h dbname=lupin_db_dev" } ), ( None, { "database": "postgresql://u@h/lupin_db_dev" } ),
    ( "dbname=lupin_db_test", { "database": "lupin_db_dev" } ) ] )
def test_the_opt_in_never_reaches_the_development_database_by_another_spelling( dsn, kwargs, context ):
    context.update( unit=True, marked=True )
    reached, connect = connects()
    with pytest.raises( guard.RealDatabaseRefused, match="lupin_db_dev" ): connect( dsn, **kwargs )
    assert reached == []


@pytest.mark.parametrize( "name", [ "host=h user=u", "not a=dsn here" ] )
def test_a_connection_string_that_names_no_database_is_refused_when_opted_in( name, context, monkeypatch ):
    monkeypatch.setenv( "PGDATABASE", "lupin_db_test" )
    context.update( unit=True, marked=True )
    with pytest.raises( guard.RealDatabaseRefused, match="None" ): connects()[ 1 ]( dbname=name )


@pytest.mark.parametrize( "keyword", [ "dbname", "database" ] )
def test_a_keyword_set_to_none_does_not_hide_the_dsn_database( keyword, context, monkeypatch ):
    monkeypatch.setenv( "PGDATABASE", "lupin_db_test" )
    context.update( unit=True, marked=True )
    reached, connect = connects()
    with pytest.raises( guard.RealDatabaseRefused, match="lupin_db_dev" ): connect( "dbname=lupin_db_dev", **{ keyword: None } )
    assert reached == []


def test_arming_twice_wraps_once():
    assert guard.arm() is False
    assert psycopg2.connect.__wrapped__.__module__.startswith( "psycopg2" )


def test_a_first_arm_wraps_the_driver_and_popen( monkeypatch ):
    def fake_connect( *a, **k ): return "real"
    monkeypatch.setattr( guard, "armed", False )
    monkeypatch.setattr( psycopg2, "connect", fake_connect )
    monkeypatch.setattr( subprocess.Popen, "__init__", lambda self, args, *a, **k: None )
    assert guard.arm() is True
    assert psycopg2.connect.__wrapped__ is fake_connect and subprocess.Popen.__init__.__wrapped__ is not None


SWALLOWED = {
    "connect" : 'psycopg2.connect( dbname="lupin_db_dev", host="127.0.0.1", port=1, password="x" )',
    "command" : 'subprocess.run( [ "psql", "--version" ] )',
}


@pytest.mark.parametrize( "workers", [ "", "-n 4" ], ids=[ "serial", "four_workers" ] )
@pytest.mark.parametrize( "kind", sorted( SWALLOWED ) )
def test_a_swallowed_refusal_still_fails_the_run( tmp_path, kind, workers ):
    """
    The planted test catches its refusal and passes, so only the end of the run can fail it.

    The run is given the sandbox directory, not the file, or the conftest above the file is not loaded.
    """
    _install_real_guard( tmp_path )
    path = tmp_path / "src" / "tests" / "unit" / "test_swallows.py"
    path.parent.mkdir( parents=True )
    path.write_text(
        "import subprocess\n\nimport psycopg2\n\n"
        "def test_swallows_the_refusal():\n"
        f"    try: {SWALLOWED[ kind ]}\n"
        "    except Exception: pass\n"
    )

    code, output = _run_pytest( tmp_path, "block", extra_env={ "PYTEST_ADDOPTS": workers } )

    assert "1 passed" in output
    assert code == 1
    assert "[unit-database] refused attempts: 1" in output
    assert "test_swallows.py::test_swallows_the_refusal -> " in output
    assert "FAILING THE RUN" in output


def test_a_run_with_no_attempt_passes_and_says_so( tmp_path ):
    _install_real_guard( tmp_path )
    path = tmp_path / "src" / "tests" / "unit" / "test_quiet.py"
    path.parent.mkdir( parents=True )
    path.write_text( "def test_quiet():\n    pass\n" )

    code, output = _run_pytest( tmp_path, "block" )

    assert code == 0
    assert "[unit-database] refused attempts: 0" in output
    assert "FAILING THE RUN" not in output


def test_the_summary_counts_attempts_and_names_each_once( monkeypatch ):
    monkeypatch.setattr( guard, "refused", [ ( "t", "lupin_db_dev" ) ] * 2 )

    lines = guard.summary_lines()

    assert lines[ :2 ] == [ "[unit-database] refused attempts: 2", "  t -> lupin_db_dev" ]
    assert len( lines ) == 3 and "FAILING THE RUN" in lines[ 2 ]


def test_a_worker_hands_its_refusals_to_the_controller( monkeypatch, pytestconfig ):
    monkeypatch.setattr( guard, "refused", [ ( "a", "lupin_db_dev" ) ] )
    config  = types.SimpleNamespace( workeroutput={ }, getoption=lambda *a, **k: False )
    session = types.SimpleNamespace( config=config, exitstatus=0 )
    _root_hooks( pytestconfig, "pytest_sessionfinish" )[ 0 ]( session, 0 )
    assert session.exitstatus == 1
    sent = config.workeroutput[ "lupin_database_refusals" ]
    monkeypatch.setattr( guard, "refused", [ ] )

    node = types.SimpleNamespace( workeroutput={ "lupin_database_refusals": sent } )
    for hook in _root_hooks( pytestconfig, "pytest_testnodedown" ): hook( node, None )
    for hook in _root_hooks( pytestconfig, "pytest_testnodedown" ): hook( object(), "crashed" )

    assert guard.refused == [ ( "a", "lupin_db_dev" ) ]
