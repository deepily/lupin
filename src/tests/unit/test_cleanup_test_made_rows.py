"""
Unit tests for the test-made rows clean-up script, on a fake database held in memory.

No test touches a real database. The fake keeps a copy of the committed tables, so a rollback puts
rows back. It cannot run a rule's SQL condition. A fake row says itself whether it matches. The
conditions are pinned against the code that writes the rows.
"""

import contextlib
import copy
import hashlib
import importlib.util
import json
import os
import re
import sys

import pytest

import cosa.rest.db.database as database
from cosa.rest.queue_extensions import UserJobTracker

ROOT   = os.environ[ "LUPIN_ROOT" ]
SCRIPT = os.path.join( ROOT, "src", "scripts", "cleanup_test_made_rows.py" )


def load( name="cleanup_test_made_rows" ):
    """Import the script by path, as a fresh module."""
    spec   = importlib.util.spec_from_file_location( name, SCRIPT )
    module = importlib.util.module_from_spec( spec )
    sys.modules[ spec.name ] = module   # a dataclass resolves its annotations through sys.modules
    spec.loader.exec_module( module )
    return module


cl     = load()
TABLES = [ rule.table for rule in cl.RULES ]
RULE   = { rule.table : rule for rule in cl.RULES }


class Result:
    """The part of a SQLAlchemy result the script reads."""

    def __init__( self, rows=(), rowcount=0 ):
        self.rows, self.rowcount = list( rows ), rowcount

    def __iter__( self ):
        return iter( self.rows )

    def scalar( self ):
        return self.rows[ 0 ][ 0 ]


class FakeDatabase:
    """Tables of { id: matches }, with commit, rollback and switches that break one step."""

    def __init__( self, name="lupin_db_dev" ):
        self.name       = name
        self.committed  = { table : { f"{table}-t1" : True, f"{table}-t2" : True, f"{table}-real" : False } for table in TABLES }
        self.statements = []
        self.on_delete  = None
        self.dump       = None
        self.after_commit = None

    @contextlib.contextmanager
    def open_session( self ):
        session = FakeSession( self )
        yield session
        session.commit()


class FakeSession:

    def __init__( self, db ):
        self.db     = db
        self.tables = copy.deepcopy( db.committed )
        self.closed = False
        self.read_only = False
        self.wrote  = False

    def commit( self ):
        if self.closed: return
        self.db.committed = self.tables
        self.closed       = True
        if self.wrote and self.db.after_commit: self.db.after_commit( self.db )

    def rollback( self ):
        self.closed = True

    def execute( self, statement, params=None ):
        sql = " ".join( str( statement ).split() )
        self.db.statements.append( sql )
        if sql.startswith( "SET TRANSACTION" ):
            self.read_only = sql.endswith( "READ ONLY" )
            return Result()
        if sql == "SELECT current_database()": return Result( [ ( self.db.name, ) ] )

        table = re.search( r"(?:FROM|DELETE FROM) (\w+)", sql ).group( 1 )
        rows  = self.tables[ table ]
        ids   = ( params or {} ).get( "ids" )
        if ids is not None: assert f"CAST( :ids AS {RULE[ table ].id_type}[] )" in sql

        if sql.startswith( "SELECT CAST( t.id AS text )" ):
            assert " ".join( RULE[ table ].where.split() ) in sql
            return Result( [ ( i, ) for i in sorted( rows ) if rows[ i ] ] )
        if sql.startswith( "SELECT CAST( to_jsonb( t ) AS text )" ):
            found = [ i for i in sorted( rows ) if i in ids ]
            if self.db.dump: found = self.db.dump( table, found )
            return Result( [ ( json.dumps( { "id" : i, "note" : f"row of {table}" } ), ) for i in found ] )
        if sql.startswith( "SELECT count(*)" ):
            return Result( [ ( len( rows ) if ids is None else len( set( ids ) & set( rows ) ), ) ] )

        assert sql.startswith( "DELETE FROM" ) and ids is not None and not self.read_only
        found = [ i for i in ids if i in rows ]
        for i in found: del rows[ i ]
        self.wrote = True
        count = len( found )
        if self.db.on_delete: count = self.db.on_delete( table, rows, count )
        return Result( rowcount=count )


def run( db, apply, tmp_path ):
    """Run the script against the fake and return ( exit code, printed lines, backup folder )."""
    lines, folder = [], str( tmp_path / "backup" )
    return cl.run( db.open_session, apply, folder, lines.append ), lines, folder


def untouched( db ):
    return db.committed == FakeDatabase().committed


def test_the_dry_run_counts_and_writes_nothing( tmp_path ):
    db                  = FakeDatabase()
    code, lines, folder = run( db, False, tmp_path )
    assert code == 0 and untouched( db ) and not os.path.exists( folder )
    assert lines[ 0 ] == "DRY RUN" and "  trust_states: 2 of 3 rows match" in lines
    assert db.statements[ 0 ] == "SET TRANSACTION READ ONLY"
    assert not any( s.startswith( "DELETE" ) for s in db.statements )


@pytest.mark.parametrize( "apply", [ False, True ] )
def test_another_database_is_refused( tmp_path, apply ):
    db                  = FakeDatabase( name="lupin_db" )
    code, lines, folder = run( db, apply, tmp_path )
    assert code == 2 and untouched( db ) and not os.path.exists( folder )
    assert lines[ -1 ] == "REFUSED: this script works on lupin_db_dev only"


def test_apply_deletes_only_the_matched_rows_after_backing_them_up( tmp_path ):
    db, backed_up = FakeDatabase(), []

    def on_delete( table, rows, count ):
        backed_up.append( os.path.exists( tmp_path / "backup" / f"{table}.jsonl.sha256" ) )
        return count

    db.on_delete        = on_delete
    code, lines, folder = run( db, True, tmp_path )

    assert code == 0 and backed_up == [ True ] * 4
    assert db.committed == { table : { f"{table}-real" : False } for table in TABLES }
    assert lines[ -1 ] == f"done: 8 rows deleted; backups in {folder}"
    for table in TABLES:
        path = os.path.join( folder, f"{table}.jsonl" )
        with open( path, "rb" ) as handle: raw = handle.read()
        assert [ json.loads( line )[ "id" ] for line in raw.splitlines() ] == [ f"{table}-t1", f"{table}-t2" ]
        with open( path + ".sha256" ) as handle:
            assert handle.read() == f"{hashlib.sha256( raw ).hexdigest()}  {table}.jsonl\n"
    assert db.statements.count( "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ" ) == 4


def test_a_table_with_nothing_to_delete_gets_no_file( tmp_path ):
    db = FakeDatabase()
    db.committed[ "auth_audit_log" ] = { "auth_audit_log-real" : False }
    code, lines, folder = run( db, True, tmp_path )
    assert code == 0 and "  auth_audit_log: no matching rows" in lines
    assert not os.path.exists( os.path.join( folder, "auth_audit_log.jsonl" ) )


def test_a_short_backup_deletes_nothing( tmp_path ):
    db      = FakeDatabase()
    db.dump = lambda table, found: found[ :-1 ]
    code, lines, _ = run( db, True, tmp_path )
    assert code == 3 and untouched( db )
    assert lines[ -1 ] == "ROLLED BACK proxy_decisions: the backup holds 1 rows, not the 2 selected"
    assert not any( s.startswith( "DELETE" ) for s in db.statements )


def test_a_backup_of_the_wrong_rows_deletes_nothing( tmp_path ):
    db      = FakeDatabase()
    db.dump = lambda table, found: [ found[ 0 ], "someone-else" ]
    code, _, _ = run( db, True, tmp_path )
    assert code == 3 and untouched( db )


def test_a_wrong_delete_count_rolls_the_table_back( tmp_path ):
    db           = FakeDatabase()
    db.on_delete = lambda table, rows, count: count - 1
    code, lines, _ = run( db, True, tmp_path )
    assert code == 3 and untouched( db )
    assert lines[ -1 ] == "ROLLED BACK proxy_decisions: selected 2, deleted 1, table went from 3 to 1"


def test_a_table_that_shrinks_by_more_than_the_ids_rolls_back( tmp_path ):
    db = FakeDatabase()

    def on_delete( table, rows, count ):
        rows.pop( f"{table}-real" )
        return count

    db.on_delete = on_delete
    code, lines, _ = run( db, True, tmp_path )
    assert code == 3 and untouched( db )
    assert lines[ -1 ] == "ROLLED BACK proxy_decisions: selected 2, deleted 2, table went from 3 to 0"


def test_a_failure_keeps_the_tables_already_done_and_stops( tmp_path ):
    db           = FakeDatabase()
    db.on_delete = lambda table, rows, count: 0 if table == "auth_audit_log" else count
    code, _, folder = run( db, True, tmp_path )
    assert code == 3
    assert db.committed[ "proxy_decisions" ] == { "proxy_decisions-real" : False }
    for table in TABLES[ 1: ]: assert db.committed[ table ] == FakeDatabase().committed[ table ]
    assert not os.path.exists( os.path.join( folder, "input_and_output.jsonl" ) )


def test_an_id_still_there_after_the_commit_is_reported( tmp_path ):
    db              = FakeDatabase()
    db.after_commit = lambda d: d.committed[ "proxy_decisions" ].update( { "proxy_decisions-t1" : True } )
    code, lines, _ = run( db, True, tmp_path )
    assert code == 4
    assert lines[ -1 ] == "VERIFY FAILED proxy_decisions: 1 deleted ids are still there after the commit"


def test_rows_written_after_the_delete_are_counted_not_failed( tmp_path ):
    db = FakeDatabase()

    def after_commit( d ):
        if "trust_states-t1" not in d.committed[ "trust_states" ]: d.committed[ "trust_states" ][ "trust_states-late" ] = True

    db.after_commit = after_commit
    code, lines, _ = run( db, True, tmp_path )
    assert code == 0
    assert "  trust_states: deleted 2, none of them left; 1 rows match now" in lines


def test_an_existing_backup_folder_is_refused( tmp_path ):
    db = FakeDatabase()
    ( tmp_path / "backup" ).mkdir()
    with pytest.raises( FileExistsError ):
        run( db, True, tmp_path )
    assert untouched( db )


def test_main_is_a_dry_run_unless_told_to_apply( monkeypatch, capsys, tmp_path ):
    db = FakeDatabase()
    monkeypatch.setattr( database, "get_db", db.open_session )
    monkeypatch.setattr( cl.cu, "get_project_root", lambda: str( tmp_path ) )
    assert cl.main( [] ) == 0
    assert untouched( db ) and list( tmp_path.iterdir() ) == []
    assert "DRY RUN" in capsys.readouterr().out


def test_main_apply_backs_up_under_io_by_default( monkeypatch, tmp_path ):
    db = FakeDatabase()
    monkeypatch.setattr( database, "get_db", db.open_session )
    monkeypatch.setattr( cl.cu, "get_project_root", lambda: str( tmp_path ) )
    monkeypatch.setattr( cl, "utc_compact_stamp", lambda: "20261128T000000Z" )
    assert cl.main( [ "--apply" ] ) == 0
    assert ( tmp_path / "io" / "db-backups" / "test-made-rows-20261128T000000Z" / "trust_states.jsonl" ).exists()


def test_main_apply_takes_a_backup_folder( monkeypatch, tmp_path ):
    db = FakeDatabase()
    monkeypatch.setattr( database, "get_db", db.open_session )
    assert cl.main( [ "--apply", "--backup-dir", str( tmp_path / "mine" ) ] ) == 0
    assert ( tmp_path / "mine" / "auth_audit_log.jsonl" ).exists()


def test_the_help_gives_the_whole_command( capsys ):
    with pytest.raises( SystemExit ):
        cl.main( [ "--help" ] )
    printed = " ".join( capsys.readouterr().out.split() )
    assert 'LUPIN_ROOT="$PWD" PYTHONPATH=src python3 src/scripts/cleanup_test_made_rows.py' in printed.replace( "- ", "-" )


def test_it_needs_lupin_root( monkeypatch ):
    monkeypatch.delenv( "LUPIN_ROOT" )
    with pytest.raises( RuntimeError, match="LUPIN_ROOT not set" ):
        load( "cleanup_without_root" )


def test_it_puts_src_on_the_path_once( monkeypatch ):
    src = os.path.join( ROOT, "src" )
    monkeypatch.setattr( sys, "path", [ p for p in sys.path if p != src ] )
    load( "cleanup_first_load" )
    load( "cleanup_second_load" )
    assert sys.path.count( src ) == 1 and sys.path[ 0 ] == src


def source( relative ):
    with open( os.path.join( ROOT, "src", relative ), encoding="utf-8" ) as handle: return handle.read()


def pattern( table ):
    """Return the regular expression in a rule's condition."""
    return re.search( r"~ '([^']+)'", RULE[ table ].where ).group( 1 )


def test_the_job_id_rule_leaves_out_every_queued_job():
    queued = UserJobTracker.generate_user_scoped_hash( None, "swe-0a1b2c3d", "50c73ba7-36dd-4eaf-a7e2-63256252c84f" )
    assert re.search( pattern( "proxy_decisions" ), "swe-0a1b2c3d" )
    assert not re.search( pattern( "proxy_decisions" ), queued )


def test_the_conditions_name_what_the_writers_write():
    assert 'reason                = f"Dry-run classifier: ' in source( "cosa/agents/swe_team/job.py" )
    smoke = source( "cosa/rest/notification_fifo_queue.py" )
    for message in ( "[LUPIN] Normal priority test message", "High priority urgent message", "[COSA] Another normal message" ):
        assert f'message="{message}"' in smoke and f"'{message}'" in RULE[ "input_and_output" ].where
    orchestrator = source( "cosa/agents/swe_team/orchestrator.py" )
    assert 'f"st-{uuid.uuid4().hex[ :8 ]}"' in orchestrator and 'f"{self.session_id}@swe.deepily.ai"' in orchestrator
    assert re.search( pattern( "trust_states" ), "st-dc964aad@swe.deepily.ai" )
    assert not re.search( pattern( "trust_states" ), "swe-7e2cb6f8::50c73ba7@swe.deepily.ai" )


def test_the_audit_pattern_reads_a_stored_message():
    # copied from auth_audit_log row 196760 in lupin_db_dev, 28 Nov
    message = "Admin deleted user regular@test.com (ID: 46d9bd4a-fefb-48e1-bfaa-f21806327797)"
    assert re.search( pattern( "auth_audit_log" ), message )
    assert not re.search( pattern( "auth_audit_log" ), message.replace( "regular@test.com", "someone@deepily.ai" ) )
