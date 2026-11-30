"""
The dev-database run lock on a real Postgres: runs take turns, a killed runner frees it.

It drives the shell function the smoke runners use, with a lock key of its own. A smoke run in progress is
neither blocked nor disturbed. It writes nothing: an advisory lock is not a row.

The runners take no lock on any other database, so the file skips there, as it does in the :8000 smoke tier.

Venue: :7999 (read-only against lupin_db_dev, seconds).
"""
import os
import signal
import subprocess
import sys

import pytest
from sqlalchemy import text

import cosa.utils.util as cu
from cosa.rest.db.database import get_db
from scripts import test_row_growth as growth
from tests.helpers import template_database as td

_LIBRARY = os.path.join( cu.get_project_root(), "src/scripts/lib/test-row-growth.sh" )


@pytest.fixture( scope="module", autouse=True )
def only_on_the_development_database():
    """Skip, naming the database, when the configured one is not the one the runners lock."""
    with get_db() as session: name = session.execute( text( "SELECT current_database()" ) ).scalar()
    if name != growth.EXPECTED_DATABASE:
        pytest.skip( f"the run lock is taken only on {growth.EXPECTED_DATABASE}; connected to {name}" )


def _key():
    """Return a lock key of this test run's own, as the environment holds it."""
    return str( 1_000_000 + os.getpid() )


@pytest.fixture
def start():
    """Start shells that take the run lock as a runner does and stay; end them all afterwards."""
    started = [ ]
    env     = { k: v for k, v in os.environ.items() if k != growth.RUN_ENV }
    env[ growth.LOCK_KEY_ENV ] = _key()

    def _start( wait_s, after_lock=":" ):
        script = f'source "{_LIBRARY}"\n_row_growth_lock\necho LOCKED\n{after_lock}\nsleep 60'
        runner = subprocess.Popen( [ "bash", "-c", script ], env={ **env, growth.LOCK_WAIT_ENV: str( wait_s ) },
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True )
        started.append( runner )
        return runner

    yield _start
    for runner in started:
        try:
            os.killpg( runner.pid, signal.SIGKILL )
        except ProcessLookupError:
            pass
        runner.wait( timeout=10 )


def _read_until_locked( runner ):
    """Return the runner's lines up to the locked mark, or all of them if it ends without."""
    lines = [ ]
    for line in runner.stdout:
        lines.append( line.strip() )
        if lines[ -1 ] == "LOCKED": break
    return lines


def test_a_run_whose_holder_backend_was_ended_exits_five_and_one_that_kept_it_does_not( start, tmp_path ):
    runner = start( 0, after_lock='echo "BACKEND $ROW_GROWTH_BACKEND"' )
    assert _read_until_locked( runner )[ -1 ] == "LOCKED"
    backend = int( runner.stdout.readline().split()[ 1 ] )
    env     = { **os.environ, growth.LOCK_KEY_ENV: _key(), "PYTHONPATH": os.path.join( cu.get_project_root(), "src" ) }
    snap    = str( tmp_path / "snap.json" )

    def run( *argv ):
        script = os.path.join( cu.get_project_root(), "src/scripts/test_row_growth.py" )
        return subprocess.run( [ sys.executable, script, *argv ], env=env, capture_output=True, text=True, timeout=60 )

    run( "snapshot", snap )
    kept = run( "check", snap, "--lock-backend", str( backend ) )
    # not 0: a live run under the real key may add rows meanwhile, which is exit 1
    assert kept.returncode in ( 0, 1 ) and "LOCK LOST" not in kept.stdout, kept.stdout
    with get_db() as session:
        assert session.execute( text( td.TERMINATE_ONE_BACKEND_SQL ), { "pid" : backend } ).scalar()
    lost = run( "check", snap, "--lock-backend", str( backend ) )
    assert lost.returncode == growth.LOCK_LOST_RC, lost.stdout
    assert f"database backend {backend}, no longer holds the run lock" in lost.stdout


def test_a_second_run_is_refused_with_code_four_naming_the_holder( start ):
    assert _read_until_locked( start( 0 ) )[ -1 ] == "LOCKED"
    second = start( 0 )
    said   = "\n".join( _read_until_locked( second ) )
    assert second.wait( timeout=30 ) == growth.LOCK_HELD_RC
    assert "LOCKED" not in said and "rowgrowth" in said and "so the tests were not run" in said


def test_a_runner_killed_mid_run_frees_the_lock_for_the_next_one( start ):
    first = start( 0 )
    assert _read_until_locked( first )[ -1 ] == "LOCKED"
    second = start( 30 )
    assert "waiting up to 30s" in second.stdout.readline()
    first.kill()                      # SIGKILL of the runner alone: no trap runs, and its holder is left to notice
    assert _read_until_locked( second )[ -1 ] == "LOCKED"
