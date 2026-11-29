#!/usr/bin/env python3
r"""
Delete the rows that unit and smoke tests wrote into the development database.

Dry run by default: it counts the rows each rule matches, inside a read-only transaction, and writes nothing.
Only `--apply` writes. It works on `lupin_db_dev` and refuses any other database.

The four rules:
    - proxy_decisions: pending swe dry-run rows whose job id has no `::<user>` suffix. The queue adds that
      suffix to every job it takes, so such a job ran inside a test process.
    - auth_audit_log: `admin_user_delete` by admin@test.com from 127.0.0.1, deleting regular@test.com.
    - input_and_output: the three literal messages of `NotificationFifoQueue.quick_smoke_test`.
    - trust_states: one-decision rows for an `st-<8 hex>@swe.deepily.ai` address that no user holds,
      the address an orchestrator built without a session id or a user email makes up.

With `--apply`, each table gets one transaction:
    1. Select the matching ids.
    2. Dump those rows to `<backup dir>/<table>.jsonl`, read the file back, and write its sha256 beside it.
    3. Delete exactly those ids. The row count must equal the number of ids, and the table must shrink by it.
    4. Commit, then check in a new read-only transaction that none of the ids is left.
A failed check rolls that table back and stops the run. Tables already committed stay committed.

Each backup line is `to_jsonb(row)`. To put one row back:
    `INSERT INTO <table> SELECT * FROM jsonb_populate_record( NULL::<table>, '<line>'::jsonb );`

A swe dry run or a trust write that a person made from the command line has the same marks and is deleted too.
The backup is the way back.

Usage, from the repository root:
    LUPIN_ROOT="$PWD" PYTHONPATH=src python3 src/scripts/cleanup_test_made_rows.py [--apply [--backup-dir <new folder>]]

Exit codes:
    0 means the dry run printed its counts, or every table was cleaned and checked.
    1 means a database or disk error stopped the run, with a traceback; an uncommitted table is rolled back.
    2 means the connection is not to lupin_db_dev. Nothing was written.
    3 means a table failed a check before its commit and was rolled back.
    4 means a committed delete did not read back clean.
"""

import argparse
import os
import sys
from dataclasses import dataclass

lupin_root = os.environ.get( "LUPIN_ROOT" )
if lupin_root is None:
    raise RuntimeError( "LUPIN_ROOT not set. Export LUPIN_ROOT=/path/to/lupin" )
src_path = os.path.join( lupin_root, "src" )
if src_path not in sys.path: sys.path.insert( 0, src_path )

from sqlalchemy import text

import cosa.utils.util as cu
from cosa.utils.file_hash import file_sha256
from cosa.utils.jsonl_file import read_jsonl
from cosa.utils.utc_stamp import utc_compact_stamp

EXPECTED_DATABASE = "lupin_db_dev"
RUN_FROM_ROOT     = 'from the repository root: LUPIN_ROOT="$PWD" PYTHONPATH=src python3 src/scripts/cleanup_test_made_rows.py'


@dataclass( frozen=True )
class Rule:
    """
    One table and the condition that picks out its test-made rows.

    Requires:
        - table is a table with an `id` primary key
        - id_type is the SQL type of that key
        - where is a SQL condition over the table under the alias t
    """

    table   : str
    id_type : str
    where   : str


RULES = (
    Rule( "proxy_decisions", "uuid", r"""
        t.domain = 'swe' AND t.data_origin = 'synthetic_generated' AND t.action = 'suggest'
        AND t.ratification_state = 'pending' AND t.ratified_by IS NULL
        AND t.metadata_json->>'dry_run' = 'true' AND t.metadata_json->>'classified' = 'true'
        AND t.metadata_json->>'job_id' ~ '^swe-[0-9a-f]{8}$'
        AND t.sender_id LIKE '%#' || ( t.metadata_json->>'job_id' )
        AND t.reason LIKE 'Dry-run classifier: %'
        AND NOT EXISTS ( SELECT 1 FROM job_history h WHERE h.id_hash LIKE ( t.metadata_json->>'job_id' ) || '%' )
    """ ),
    Rule( "auth_audit_log", "bigint", r"""
        t.event_type = 'admin_user_delete' AND t.email = 'admin@test.com' AND t.ip_address = '127.0.0.1' AND t.success
        AND t.details->>'message' ~ '^Admin deleted user regular@test\.com \(ID: [0-9a-f-]{36}\)$'
    """ ),
    Rule( "input_and_output", "bigint", r"""
        t.input_type = 'notification' AND t.solution_path_wo_root IS NULL
        AND ( t.input, t.output_raw, t.output_final ) IN (
            ( 'NOTIFICATION: task/medium', '[LUPIN] Normal priority test message', '[claude_code] [LUPIN] Normal priority test message' ),
            ( 'NOTIFICATION: alert/high', 'High priority urgent message', '[claude_code] High priority urgent message' ),
            ( 'NOTIFICATION: progress/medium', '[COSA] Another normal message', '[claude_code] [COSA] Another normal message' ) )
    """ ),
    Rule( "trust_states", "uuid", r"""
        t.domain = 'swe' AND t.user_email ~ '^st-[0-9a-f]{8}@swe\.deepily\.ai$'
        AND t.total_decisions = 1 AND t.successful_decisions + t.rejected_decisions = 1 AND t.trust_level = 1
        AND NOT EXISTS ( SELECT 1 FROM users u WHERE u.email = t.user_email )
    """ ),
)


class CheckFailed( Exception ):
    """A count or a read-back did not match; raising it rolls the open transaction back."""


class VerifyFailed( Exception ):
    """A committed delete did not read back clean."""


def _scalar( session, sql, **params ):
    """Return the single value the statement selects."""
    return session.execute( text( sql ), params ).scalar()


def _in_ids( rule ):
    """Return the condition that restricts the rule's table to the ids bound as :ids."""
    return f"t.id = ANY( CAST( :ids AS {rule.id_type}[] ) )"


def matching_ids( session, rule ):
    """
    Return the ids of the rows the rule matches now, as strings in id order.

    Requires:
        - session is an open database session

    Ensures:
        - reads only
    """
    rows = session.execute( text( f"SELECT CAST( t.id AS text ) FROM {rule.table} t WHERE {rule.where} ORDER BY t.id" ) )
    return [ row[ 0 ] for row in rows ]


def back_up( session, rule, ids, folder ):
    """
    Dump the rows with these ids to a JSONL file and write its sha256 beside it.

    Requires:
        - folder is an existing directory with no file for this table
        - ids is a non-empty list of ids in the rule's table

    Ensures:
        - writes <folder>/<table>.jsonl, one `to_jsonb(row)` object per line, flushed to disk
        - reads the file back and checks it holds exactly these ids
        - writes <folder>/<table>.jsonl.sha256 in the `sha256sum -c` shape
        - returns ( path, digest )

    Raises:
        - CheckFailed if the database or the file does not hold exactly these ids
        - FileExistsError if the table already has a backup file
    """
    rows = session.execute( text( f"SELECT CAST( to_jsonb( t ) AS text ) FROM {rule.table} t WHERE {_in_ids( rule )} ORDER BY t.id" ), { "ids" : ids } )
    path = os.path.join( folder, f"{rule.table}.jsonl" )
    with open( path, "x", encoding="utf-8" ) as handle:
        for row in rows: handle.write( row[ 0 ] + "\n" )
        handle.flush()
        os.fsync( handle.fileno() )

    kept = [ str( record[ "id" ] ) for record in read_jsonl( path ) ]
    if sorted( kept ) != sorted( ids ):
        raise CheckFailed( f"{rule.table}: the backup holds {len( kept )} rows, not the {len( ids )} selected" )

    digest = file_sha256( path )
    with open( path + ".sha256", "x", encoding="utf-8" ) as handle:
        handle.write( f"{digest}  {os.path.basename( path )}\n" )
    return path, digest


def clean_table( open_session, rule, folder, out=print ):
    """
    Back up and delete one table's test-made rows in one transaction, then check the result.

    Requires:
        - open_session() is a context manager that commits on a clean exit and rolls back on an exception
        - folder is an existing directory

    Ensures:
        - no row is deleted unless its backup was written and read back first
        - deletes only the ids selected in the same transaction
        - with no matching row, writes no file and deletes nothing
        - returns the number of rows deleted

    Raises:
        - CheckFailed before the commit, which rolls the table back
        - VerifyFailed if a committed delete leaves one of the ids behind
    """
    with open_session() as session:
        session.execute( text( "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ" ) )
        ids = matching_ids( session, rule )
        if not ids:
            out( f"  {rule.table}: no matching rows" )
            return 0

        before       = _scalar( session, f"SELECT count(*) FROM {rule.table}" )
        path, digest = back_up( session, rule, ids, folder )
        out( f"  {rule.table}: backed up {len( ids )} rows to {path} (sha256 {digest})" )

        deleted = session.execute( text( f"DELETE FROM {rule.table} t WHERE {_in_ids( rule )}" ), { "ids" : ids } ).rowcount
        after   = _scalar( session, f"SELECT count(*) FROM {rule.table}" )
        if deleted != len( ids ) or before - after != len( ids ):
            raise CheckFailed( f"{rule.table}: selected {len( ids )}, deleted {deleted}, table went from {before} to {after}" )

    with open_session() as session:
        session.execute( text( "SET TRANSACTION READ ONLY" ) )
        left = _scalar( session, f"SELECT count(*) FROM {rule.table} t WHERE {_in_ids( rule )}", ids=ids )
        new  = len( matching_ids( session, rule ) )
    if left: raise VerifyFailed( f"{rule.table}: {left} deleted ids are still there after the commit" )
    out( f"  {rule.table}: deleted {len( ids )}, none of them left; {new} rows match now" )
    return len( ids )


def report( open_session, out=print ):
    """
    Print the database name and, per rule, how many rows match. Writes nothing.

    Requires:
        - open_session() is a context manager yielding a database session

    Ensures:
        - runs in a read-only transaction that is rolled back
        - returns False, having counted nothing, when the database is not lupin_db_dev
    """
    with open_session() as session:
        session.execute( text( "SET TRANSACTION READ ONLY" ) )
        name = _scalar( session, "SELECT current_database()" )
        out( f"database: {name}" )
        if name != EXPECTED_DATABASE:
            out( f"REFUSED: this script works on {EXPECTED_DATABASE} only" )
            return False
        for rule in RULES:
            total = _scalar( session, f"SELECT count(*) FROM {rule.table}" )
            out( f"  {rule.table}: {len( matching_ids( session, rule ) )} of {total} rows match" )
        session.rollback()
    return True


def run( open_session, apply, backup_dir=None, out=print ):
    """
    Count the matching rows, and with apply delete them table by table.

    Requires:
        - backup_dir is a folder that does not exist yet, required when apply is True

    Ensures:
        - without apply, writes nothing to the database or the disk
        - returns the exit code listed in the module docstring

    Raises:
        - FileExistsError if backup_dir already exists
    """
    out( "APPLY" if apply else "DRY RUN" )
    if not report( open_session, out ): return 2
    if not apply:
        out( "nothing written; run again with --apply to back up and delete" )
        return 0

    os.makedirs( backup_dir )
    total = 0
    for rule in RULES:
        try:
            total += clean_table( open_session, rule, backup_dir, out )
        except CheckFailed as failure:
            out( f"ROLLED BACK {failure}" )
            return 3
        except VerifyFailed as failure:
            out( f"VERIFY FAILED {failure}" )
            return 4
    out( f"done: {total} rows deleted; backups in {backup_dir}" )
    return 0


def main( argv=None ):
    """
    Parse the command line and run against the configured database.

    Requires:
        - argv is a list of arguments or None for sys.argv

    Ensures:
        - without --apply nothing is written
        - returns the exit code of run
    """
    parser = argparse.ArgumentParser( description="Delete test-made rows from lupin_db_dev. Dry run by default.", epilog=RUN_FROM_ROOT )
    parser.add_argument( "--apply", action="store_true", help="back up and delete (default: count only)" )
    parser.add_argument( "--backup-dir", help="a new folder for the backups (default: io/db-backups/test-made-rows-<utc>)" )
    args = parser.parse_args( argv )

    from cosa.rest.db.database import get_db

    folder = args.backup_dir or os.path.join( cu.get_project_root(), "io", "db-backups", f"test-made-rows-{utc_compact_stamp()}" )
    return run( get_db, args.apply, folder )


if __name__ == "__main__":
    sys.exit( main() )
