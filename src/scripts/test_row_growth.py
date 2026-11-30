#!/usr/bin/env python3
"""
Fail a dev-database test run that leaves rows owned by a test account behind.

The rule: a test that writes rows to a shared database removes them before it finishes, and fails if it cannot.
The runner takes a snapshot before the tests and checks after them. Only rows a test account owns are compared,
so live fleet traffic cannot turn the check red. A test account is a user at test.com or example.com, plus the
login in LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL. A column that names a user by id is also matched against
those addresses, because some writers store an email there.

Usage, from the repository root:
    PYTHONPATH=src python3 src/scripts/test_row_growth.py snapshot <file>
    PYTHONPATH=src python3 src/scripts/test_row_growth.py check <file> [--purge-tokens]

`--purge-tokens` first deletes the refresh tokens the run's test logins created. It is the only write.
The snapshot holds a hash of each row id, never the id.

Not covered:
    - auth_audit_log: an audit trail is kept, so the check leaves it out.
    - input_and_output rows whose user_id is NULL: no signed-in user, or written before the column existed.
    - rows of a test user that the run itself deleted, in a table that names the user by id only.

Exit codes:
    0 means no new row is left, or the database is not lupin_db_dev and nothing was checked.
    1 means rows are left.
    3 means the check could not run.
"""

import argparse
import contextlib
import hashlib
import json
import os
import sys
import time

lupin_root = os.environ.get( "LUPIN_ROOT" )
if lupin_root is None:
    raise RuntimeError( "LUPIN_ROOT not set. Export LUPIN_ROOT=/path/to/lupin" )  # pragma: no cover - fires only for a script run with no root set
src_path = os.path.join( lupin_root, "src" )
if src_path not in sys.path: sys.path.insert( 0, src_path )  # pragma: no cover - the script run by hand, before cosa is importable

from sqlalchemy import bindparam, text

from cosa.utils.polling import poll_until
from scripts.cleanup_test_made_rows import EXPECTED_DATABASE

TEST_DOMAINS      = ( "test.com", "example.com" )
LOGIN_ENV         = "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL"
UNCOVERED         = "not covered: input_and_output rows with no user_id"

# an audit trail is kept by design, so rows a test adds to it are not a leak
EXCLUDED_TABLES = ( "auth_audit_log", )

# the tables a leaking test file clears of what it made, in delete order
MADE_BY_TESTS = ( "prediction_log", "query_log", "input_and_output", "job_history", "notifications" )

# table -> ( primary key, columns naming a user by id, columns naming a user by email )
OWNED_TABLES = {
    "users"                     : ( "id",      (),                    ( "email", ) ),
    "api_keys"                  : ( "id",      ( "user_id", ),        () ),
    "email_verification_tokens" : ( "token",   ( "user_id", ),        () ),
    "failed_login_attempts"     : ( "id",      (),                    ( "email", ) ),
    "fcm_tokens"                : ( "id",      ( "user_id", ),        ( "user_email", ) ),
    "input_and_output"          : ( "id",      ( "user_id", ),        () ),
    "job_history"               : ( "id_hash", ( "user_id", ),        ( "user_email", ) ),
    "notifications"             : ( "id",      ( "recipient_id", ),   () ),
    "password_reset_tokens"     : ( "token",   ( "user_id", ),        () ),
    "prediction_decisions"      : ( "id",      ( "owner_user_id", ),  () ),
    "prediction_log"            : ( "id",      (),                    ( "owner_email", ) ),
    "preference_principles"     : ( "id",      ( "owner_id", ),       () ),
    "query_log"                 : ( "id",      ( "user_id", ),        () ),
    "refresh_tokens"            : ( "jti",     ( "user_id", ),        () ),
    "solution_snapshots"        : ( "id_hash", ( "user_id", ),        () ),
}


def owned_rows( session, login_email=None ):
    """
    Return, per table, the ids of the rows a test account owns now.

    Requires:
        - session is an open database session holding every table of OWNED_TABLES
        - login_email is None or the email of the extra test login

    Ensures:
        - reads only
        - a row is owned when a column naming a user holds a test account's id or a test account's email
        - returns { table: { sha256 of the id: id as text } } for every table of OWNED_TABLES
    """
    login  = ( login_email or "" ).lower()
    def by_email( column ):
        return " OR ".join( [ f"lower( {column} ) LIKE '%@{domain}'" for domain in TEST_DOMAINS ] + [ f"lower( {column} ) = :login" ] )

    accounts = [ row[ 0 ] for row in session.execute( text( f"SELECT CAST( id AS text ) FROM users WHERE {by_email( 'email' )}" ), { "login" : login } ) ]
    found    = {}
    for table, ( key, id_columns, email_columns ) in OWNED_TABLES.items():
        clauses  = [ by_email( column ) for column in email_columns ]
        # some writers put an email where the account id goes; a uuid column needs the cast to be compared
        # the '@' test comes first so that the million rows holding a plain id are not lowercased
        clauses += [ f"( CAST( {column} AS text ) LIKE '%@%' AND ( {by_email( f'CAST( {column} AS text )' )} ) )" for column in id_columns ]
        values   = { "login" : login }
        if accounts: clauses += [ f"CAST( {column} AS text ) IN :accounts" for column in id_columns ]
        statement = text( f"SELECT CAST( {key} AS text ) FROM {table} WHERE {' OR '.join( clauses )}" )
        if accounts and id_columns:
            statement = statement.bindparams( bindparam( "accounts", expanding=True ) )
            values[ "accounts" ] = accounts
        found[ table ] = { hashlib.sha256( row[ 0 ].encode() ).hexdigest(): row[ 0 ] for row in session.execute( statement, values ) }
    return found


def new_rows( before, now ):
    """
    Return the ids present now that the snapshot did not hold.

    Requires:
        - before is { table: list of id hashes }; now is the result of owned_rows

    Ensures:
        - returns { table: sorted ids } for the tables with at least one new row

    Raises:
        - KeyError when the snapshot does not name a table
    """
    added = { table: sorted( ids[ digest ] for digest in set( ids ) - set( before[ table ] ) ) for table, ids in now.items() }
    return { table: ids for table, ids in added.items() if ids }


@contextlib.contextmanager
def removing_new_rows( open_session=None, database_name=None, out=print, sleep=time.sleep, quiet_polls=3, poll_seconds=5, timeout_s=180, clock=time.monotonic ):
    """
    Delete, when the block ends, the test-account rows it made in the tables of MADE_BY_TESTS.

    Requires:
        - open_session() is a context manager that commits on a clean exit; None means the configured database
        - database_name( session ) names the connected database; None asks the database
        - sleep and clock are the seams poll_until takes

    Ensures:
        - on any database but lupin_db_dev, runs the block and touches nothing
        - after the block, waits until no new row has appeared for quiet_polls reads in a row, or timeout_s has passed,
          because a job the block started can still be writing
        - deletes only rows that are new since the block began and owned by a test account, also when the block raised

    Raises:
        - whatever the block raises
        - any database error, so a test that cannot remove its rows fails
    """
    if open_session is None:
        from cosa.rest.db.database import get_db as open_session
    if database_name is None:
        database_name = lambda session: session.execute( text( "SELECT current_database()" ) ).scalar()
    login = os.environ.get( LOGIN_ENV )
    with open_session() as session:
        before = owned_rows( session, login ) if database_name( session ) == EXPECTED_DATABASE else None
    if before is None:
        yield
        return
    try:
        yield
    finally:
        seen, quiet = None, 0
        def settled():
            nonlocal seen, quiet
            with open_session() as session: now = owned_rows( session, login )
            added = new_rows( { table: list( ids ) for table, ids in before.items() }, now )
            made  = { table: added[ table ] for table in MADE_BY_TESTS if table in added }
            quiet = quiet + 1 if made == seen else 0
            seen  = made
            return quiet >= quiet_polls
        poll_until( settled, timeout_s, poll_seconds, sleep=sleep, clock=clock )
        with open_session() as session:
            for table, ids in seen.items():
                key       = OWNED_TABLES[ table ][ 0 ]
                statement = text( f"DELETE FROM {table} WHERE CAST( {key} AS text ) IN :ids" ).bindparams( bindparam( "ids", expanding=True ) )
                session.execute( statement, { "ids" : ids } )
                out( f"[row-growth] removed {len( ids )} {table} rows this test file made" )


def main( argv, open_session, database_name, out=print ):
    """
    Take the snapshot, or check the tables against it.

    Requires:
        - argv is the command line after the program name
        - open_session() is a context manager that commits on a clean exit
        - database_name( session ) returns the name of the connected database

    Ensures:
        - on any database but lupin_db_dev, says so, writes nothing and returns 0
        - snapshot writes the id hashes to the file and returns 0
        - check returns 1 and names each table with its count when new rows are left, else 0
        - --purge-tokens deletes only refresh tokens that are new and owned by a test account
        - returns 3, naming the cause, when the check could not run
    """
    parser = argparse.ArgumentParser( description="Fail a test run that leaves test-account rows in lupin_db_dev." )
    parser.add_argument( "action", choices=( "snapshot", "check" ) )
    parser.add_argument( "file" )
    parser.add_argument( "--purge-tokens", action="store_true" )
    args  = parser.parse_args( argv )
    login = os.environ.get( LOGIN_ENV )
    try:
        with open_session() as session:
            name = database_name( session )
            if name != EXPECTED_DATABASE:
                out( f"[row-growth] SKIPPED: connected to {name}, not {EXPECTED_DATABASE}; nothing was checked" )
                return 0
            now = owned_rows( session, login )
            if args.action == "snapshot":
                with open( args.file, "w", encoding="utf-8" ) as handle: json.dump( { table: sorted( ids ) for table, ids in now.items() }, handle )
                out( f"[row-growth] snapshot of {sum( len( ids ) for ids in now.values() )} test-account rows; {UNCOVERED}" )
                return 0
            with open( args.file, encoding="utf-8" ) as handle: before = json.load( handle )
            added = new_rows( before, now )
            if args.purge_tokens and "refresh_tokens" in added:
                tokens    = added.pop( "refresh_tokens" )
                statement = text( "DELETE FROM refresh_tokens WHERE CAST( jti AS text ) IN :ids" ).bindparams( bindparam( "ids", expanding=True ) )
                session.execute( statement, { "ids" : tokens } )
                out( f"[row-growth] deleted {len( tokens )} refresh tokens the run's test logins created" )
    except Exception as e:
        out( f"[row-growth] COULD NOT CHECK: {type( e ).__name__}: {e}" )
        return 3
    for table, ids in added.items():
        out( f"[row-growth] {table}: {len( ids )} test-account rows left behind, first ids {ids[ :3 ]}" )
    out( f"[row-growth] {'FAILED' if added else 'passed'}; {UNCOVERED}" )
    return 1 if added else 0


if __name__ == "__main__":  # pragma: no cover - the entry point binds the real database
    from cosa.rest.db.database import get_db
    sys.exit( main( sys.argv[ 1: ], get_db, lambda session: session.execute( text( "SELECT current_database()" ) ).scalar() ) )
