"""
Unit tests for the demo seed, over an in-memory stand-in for the session.

The stand-in keeps real rows per table, so "removes only what it created" is asserted on data, not on call order.
"""

import json
import re

import pytest

from cosa.rest.password_service import verify_password
from lupin_mcp.demo_video import demo_replay

from cosa.agents.test_suite import demo_seed
from cosa.agents.test_suite.demo_seed import DemoSeed, DemoSeedRefused, check_test_database, load_seed, record_seeded

SEED = {
    "demo_id"       : "abc-1",
    "jobs"          : [ { "job_type": "podcast", "question_text": "q1" }, { "status": "running" } ],
    "notifications" : [ { "title": "Hello", "message": "m" } ],
}


class _Result:
    def __init__( self, value ): self.value = value
    def scalar( self ): return self.value


DELETES = {
    "DELETE FROM notifications WHERE id = :id",
    "DELETE FROM job_history WHERE id_hash = :id",
    "DELETE FROM job_history WHERE user_id = :id",
    "DELETE FROM users WHERE id = :id",
}


class FakeSession:
    """
    Rows per table, keyed by id; sql is routed by its leading words.

    A delete is accepted only when its text is one of the pinned ones, so a widened filter fails the test.
    A failed insert aborts the transaction, as Postgres does, until rollback() is called.
    """

    def __init__( self, database="lupin_db_test", keep=False ):
        self.database = database
        self.keep     = keep      # True: DELETE does nothing, to model a cleanup that fails
        self.rows     = { "users": {}, "job_history": {}, "notifications": {} }
        self.commits  = 0
        self.fail_on  = None      # a table name whose INSERT raises
        self.aborted  = False     # True after a failed statement, until rollback
        self.rollbacks = 0

    def execute( self, statement, params=None ):
        sql   = str( statement )
        if self.aborted: raise RuntimeError( "current transaction is aborted" )
        table = re.search( r"(?:INTO|FROM)\s+(\w+)", sql )
        if "current_database" in sql: return _Result( self.database )
        table = table.group( 1 )
        if sql.startswith( "INSERT" ):
            if table == self.fail_on:
                self.aborted = True
                raise RuntimeError( "insert failed" )
            self.rows[ table ][ params[ "id_hash" ] if table == "job_history" else params[ "id" ] ] = params
            return _Result( None )
        if sql.startswith( "DELETE" ):
            assert sql in DELETES, f"unexpected DELETE text: {sql}"
            if not self.keep: self.rows[ table ] = { key: row for key, row in self.rows[ table ].items() if not self._hit( sql, key, row, params ) }
            return _Result( None )
        if "count(*)" in sql: return _Result( sum( self._hit( sql, key, row, params ) for key, row in self.rows[ table ].items() ) )
        found = [ row for row in self.rows[ table ].values() if row.get( "email" ) == params[ "email" ] ]
        return _Result( found[ 0 ][ "id" ] if found else None )

    @staticmethod
    def _hit( sql, key, row, params ): return ( row.get( "user_id" ) if "WHERE user_id" in sql else key ) == params[ "id" ]

    def commit( self ): self.commits += 1

    def rollback( self ):
        self.aborted   = False
        self.rollbacks += 1


def _write_seed( tmp_path, document ):
    path = tmp_path / "seed.json"
    path.write_text( json.dumps( document ) )
    return str( path )


def test_load_seed_reads_a_good_document( tmp_path ):
    seed = load_seed( _write_seed( tmp_path, { "demo_id": "x-1", "jobs": [ { "a": 1 } ] } ) )
    assert seed == { "demo_id": "x-1", "jobs": [ { "a": 1 } ], "notifications": [] }


@pytest.mark.parametrize( "document", [ {}, { "demo_id": "has space" }, { "demo_id": 5 }, { "demo_id": "a" * 41 } ] )
def test_load_seed_refuses_a_bad_demo_id( tmp_path, document ):
    with pytest.raises( DemoSeedRefused, match="demo_id" ): load_seed( _write_seed( tmp_path, document ) )


@pytest.mark.parametrize( "section", [ "jobs", "notifications" ] )
def test_load_seed_refuses_a_section_that_is_not_a_list( tmp_path, section ):
    with pytest.raises( DemoSeedRefused, match=section ): load_seed( _write_seed( tmp_path, { "demo_id": "x", section: {} } ) )


def test_check_test_database_accepts_a_test_database():
    assert check_test_database( FakeSession( "lupin_db_test" ) ) == "lupin_db_test"


@pytest.mark.parametrize( "name", [ "lupin_db_dev", "lupin_db_prod", "lupin_db_test_shadow", "contest", "lupin_db_latest", None ] )
def test_check_test_database_refuses_any_other_database( name ):
    with pytest.raises( DemoSeedRefused, match="refusing: database" ): check_test_database( FakeSession( name ) )


@pytest.mark.parametrize( "name", [ "lupin_db_dev", "lupin_db_prod", "lupin_db_test_shadow" ] )
def test_seed_on_a_real_database_writes_nothing( name ):
    session = FakeSession( name )
    with pytest.raises( DemoSeedRefused ):
        with DemoSeed( session, SEED, "hash" ): pytest.fail( "the block must not run" )
    assert session.commits == 0 and not any( session.rows.values() )


def test_seed_creates_rows_then_removes_them():
    session = FakeSession()
    with DemoSeed( session, SEED, "hash" ) as seeded:
        assert seeded.email == "demo-abc-1@test.com"
        assert len( session.rows[ "users" ] ) == 1 and len( session.rows[ "job_history" ] ) == 2
        assert len( session.rows[ "notifications" ] ) == 1
        job = session.rows[ "job_history" ][ f"demo-abc-1-0::{seeded.user_id}" ]
        assert job[ "job_type" ] == "podcast" and job[ "status" ] == "done"
    assert not any( session.rows.values() )


def test_cleanup_runs_when_the_body_raises():
    session = FakeSession()
    with pytest.raises( ValueError ):
        with DemoSeed( session, SEED, "hash" ): raise ValueError( "boom" )
    assert not any( session.rows.values() )


def test_cleanup_removes_only_rows_it_created():
    session = FakeSession()
    session.rows[ "users" ][ "other-user" ]           = { "id": "other-user", "email": "keep@test.com" }
    session.rows[ "job_history" ][ "other-job" ]      = { "id_hash": "other-job" }
    session.rows[ "notifications" ][ "other-note" ]   = { "id": "other-note" }
    with DemoSeed( session, SEED, "hash" ): pass
    assert list( session.rows[ "users" ] ) == [ "other-user" ]
    assert list( session.rows[ "job_history" ] ) == [ "other-job" ]
    assert list( session.rows[ "notifications" ] ) == [ "other-note" ]


def test_an_existing_demo_user_is_refused_and_left_alone():
    session = FakeSession()
    session.rows[ "users" ][ "mine" ] = { "id": "mine", "email": "demo-abc-1@test.com" }
    with pytest.raises( DemoSeedRefused, match="already exists" ):
        with DemoSeed( session, SEED, "hash" ): pytest.fail( "the block must not run" )
    assert list( session.rows[ "users" ] ) == [ "mine" ]


def test_a_failed_create_removes_what_was_written_and_reraises():
    session = FakeSession()
    session.fail_on = "notifications"
    with pytest.raises( RuntimeError, match="insert failed" ):
        with DemoSeed( session, SEED, "hash" ): pytest.fail( "the block must not run" )
    assert not any( session.rows.values() )


def test_rows_left_after_cleanup_are_reported():
    session = FakeSession( keep=True )
    with pytest.raises( DemoSeedRefused, match="still present" ):
        with DemoSeed( session, SEED, "hash" ): pass


def test_remove_twice_is_harmless():
    session = FakeSession()
    with DemoSeed( session, SEED, "hash" ) as seeded: pass
    seeded.remove()
    assert not any( session.rows.values() )


def test_a_seed_with_no_rows_still_makes_and_removes_the_user():
    session = FakeSession()
    with DemoSeed( session, { "demo_id": "bare", "jobs": [], "notifications": [] }, "hash" ):
        assert len( session.rows[ "users" ] ) == 1
    assert not any( session.rows.values() )


def test_a_failed_write_is_rolled_back_before_cleanup_so_the_first_error_survives():
    session = FakeSession()
    session.fail_on = "notifications"
    with pytest.raises( RuntimeError, match="insert failed" ):
        with DemoSeed( session, SEED, "hash" ): pytest.fail( "the block must not run" )
    assert session.rollbacks >= 1 and not session.aborted


def test_cleanup_works_after_the_body_aborted_the_transaction():
    session = FakeSession()
    with DemoSeed( session, SEED, "hash" ):
        session.aborted = True
    assert not any( session.rows.values() ) and not session.aborted


def test_a_widened_delete_is_caught_by_the_fake():
    session = FakeSession()
    with pytest.raises( AssertionError, match="unexpected DELETE" ):
        session.execute( "DELETE FROM users WHERE email LIKE '%@test.com' OR id = :id", { "id": "x" } )


def test_cleanup_failure_after_a_body_error_is_raised_from_the_body_error():
    session = FakeSession( keep=True )
    with pytest.raises( DemoSeedRefused, match="still present" ) as caught:
        with DemoSeed( session, SEED, "hash" ): raise ValueError( "body broke" )
    assert isinstance( caught.value.__cause__, ValueError )


def test_a_job_the_demo_made_is_removed_and_another_users_job_is_not():
    session = FakeSession()
    session.rows[ "job_history" ][ "theirs" ] = { "user_id": "someone-else" }
    with DemoSeed( session, SEED, "hash" ) as seeded:
        session.rows[ "job_history" ][ "made-while-recording" ] = { "user_id": seeded.user_id }
    assert list( session.rows[ "job_history" ] ) == [ "theirs" ]


def test_a_job_of_the_demo_user_left_after_cleanup_is_counted():
    session = FakeSession( keep=True )
    seeded  = DemoSeed( session, SEED, "hash" )
    seeded.user_id = "u"
    session.rows[ "job_history" ][ "late" ] = { "user_id": "u" }
    with pytest.raises( DemoSeedRefused, match="1 demo row" ): seeded.remove()


def test_the_replay_accepts_the_address_the_seed_makes():
    for demo_id in ( "abc-1", "a" * 40 ):
        assert demo_replay.SEEDED_EMAIL_RE.fullmatch( DemoSeed( None, { "demo_id": demo_id }, "hash" ).email )


@pytest.mark.parametrize( "code", [ 0, 3 ] )
def test_a_seeded_recording_signs_in_as_the_seeded_user_and_removes_it( tmp_path, code ):
    session, calls = FakeSession(), []
    def run( argv, **kwargs ):
        ( user, ) = session.rows[ "users" ].values()
        calls.append( ( argv, kwargs, user ) )
        return code
    assert record_seeded( session, "s.json", _write_seed( tmp_path, SEED ), "http://here:7999", "demo-x", run=run ) == code
    ( argv, kwargs, user ), = calls
    assert argv[ 1: ] == [ "-m", "lupin_mcp.demo_video.demo_replay", "s.json", "--venue", "8000", "--seeded", "--base-url", "http://here:7999", "--demo-id", "demo-x" ]
    password = kwargs[ "env" ][ demo_replay.PASSWORD_ENV ]
    assert kwargs[ "env" ][ demo_replay.EMAIL_ENV ] == user[ "email" ] and verify_password( password, user[ "hash" ] )
    assert password not in " ".join( argv ) and kwargs[ "timeout" ] == 600
    assert not any( session.rows.values() )


def test_the_replay_process_finds_its_module_without_a_python_path( tmp_path, monkeypatch ):
    monkeypatch.delenv( "PYTHONPATH", raising=False )
    done = record_seeded( FakeSession(), tmp_path / "no-script.json", _write_seed( tmp_path, SEED ), "http://h", "demo-x" )
    assert done.returncode == 1 and done.stderr.startswith( "demo replay: " ) and "no-script.json" in done.stderr


def test_a_replay_that_never_ends_still_leaves_no_rows( tmp_path ):
    session = FakeSession()
    def run( argv, **kwargs ): raise TimeoutError( "too long" )
    with pytest.raises( TimeoutError ): record_seeded( session, "s.json", _write_seed( tmp_path, SEED ), "http://h", "demo-x", run=run )
    assert not any( session.rows.values() )
