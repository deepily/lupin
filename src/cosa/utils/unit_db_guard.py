"""
Refuse a real database connection, or a database command, from a unit-tier test.

A unit test that forgets its fake reaches the real session factory.
On a developer host that factory points at the development database, with real credentials.
One such test rewrote 215 rows. The outbound network guard cannot stop it.
The server is on loopback, and the driver connects through a C library that no Python socket patch sees.

Any refused attempt fails the whole run, even when the code under test caught the refusal.
The root conftest does that at the end of the session, from the list kept here.

The tier is told by the path of the test or module in flight, so a bare pytest run is covered with no environment variable.
A test that needs a real server marks itself allows_real_database, and even then the development and production
databases are refused. The state lives here, in one importable module, because src/conftest.py is loaded twice.

It does not reach a child process, a command hidden inside a shell string, or a write made through a running server.
A database program behind env, sudo or bash -c is not recognised, and pg_dumpall is not listed.
An opted-in test connected to a database that is not protected, such as postgres, can still send a statement that drops a database.
"""
import contextlib
import functools
import os
import re
import subprocess

import psycopg2
import psycopg2.extensions

PROTECTED         = ( "lupin_db_dev", "lupin_db_prod" )
DATABASE_PROGRAMS = ( "psql", "pg_dump", "pg_restore", "dropdb", "createdb" )
COSA_TESTS        = re.compile( r"/src/cosa/(?:[^/]+/)*tests/" )
ADVICE            = "Inject a fake session, or mark a test that truly needs a server with @pytest.mark.allows_real_database."

state   = { "unit": False, "marked": False, "test": "<before collection>", "allowed": 0 }
refused = []                       # ( test id, database name or command )
armed   = False


class RealDatabaseRefused( psycopg2.OperationalError ):
    """
    A refused connection.

    It is the driver's own "cannot connect" error, so code that survives an unreachable server survives this too.
    """


class RealDatabaseCommandRefused( OSError ):
    """A refused database command, raised where the program would have started."""


def is_unit_path( path ):
    """
    Say whether a test file or directory belongs to a unit tier.

    Requires:
        - path is an absolute path, as a string or a path object

    Ensures:
        - True under src/tests/unit, under any tests directory of src/cosa, and for the one parity-oracle file the unit runner adds
        - False for the integration, smoke and end-to-end tiers and for source files
    """
    text = str( path ).replace( os.sep, "/" ).rstrip( "/" ) + "/"
    return "/src/tests/unit/" in text or COSA_TESTS.search( text ) is not None or text.endswith( "/src/tests/parity_oracle/test_tier0.py/" )


def set_context( path, node_id, marked ):
    """
    Record what is in flight.

    Ensures:
        - mutates the module's own state, so every holder of it sees the change
    """
    state.update( unit=is_unit_path( path ), test=node_id, marked=marked )


@contextlib.contextmanager
def allowing():
    """
    Opt in for one block, for a fixture that outlives the test that first asked for it.

    Ensures:
        - connections to databases that are not protected are allowed inside the block, and the opt-in ends with it
    """
    state[ "allowed" ] += 1
    try:
        yield
    finally:
        state[ "allowed" ] -= 1


def database_of( dsn, kwargs ):
    """
    Name the database a connect call asks for.

    Requires:
        - dsn is None, a key=value string or a URL; kwargs are the call's keyword arguments

    Ensures:
        - a keyword wins over the dsn, as the driver has it, whether it is spelled dbname or database
        - a keyword whose value is None is ignored, as the driver ignores it
        - a name that is itself a connection string or URL is read for the database inside it, as the client library expands it
        - PGDATABASE is the fallback when neither the dsn nor a keyword names a database
        - returns None when nothing names a database, and for a connection string that does not parse or names none
    """
    parts = parsed( dsn ) if dsn else {}
    parts.update( { "dbname" if key == "database" else key: value for key, value in kwargs.items() if value is not None } )
    name = parts.get( "dbname" )
    if not name: return os.environ.get( "PGDATABASE" )
    if "=" in str( name ) or "://" in str( name ): return parsed( str( name ) ).get( "dbname" )
    return name


def parsed( dsn ):
    """
    Split a connection string into its parts.

    Ensures:
        - returns an empty dict for a string the driver cannot parse
    """
    try:
        return psycopg2.extensions.parse_dsn( dsn )
    except psycopg2.ProgrammingError:
        return {}


def guarded_connect( real ):
    """
    Wrap the driver's connect.

    Ensures:
        - outside a unit tier and outside an opted-in block, calls the driver unchanged
        - an opted-in caller reaches a named database that is not protected
        - every other call is recorded and raises RealDatabaseRefused before the driver is reached
    """
    @functools.wraps( real )
    def connect( dsn=None, connection_factory=None, cursor_factory=None, **kwargs ):
        if state[ "unit" ] or state[ "allowed" ]:
            database = database_of( dsn, kwargs )
            opted    = state[ "marked" ] or state[ "allowed" ]
            if not opted or database is None or database in PROTECTED:
                refused.append( ( state[ "test" ], database ) )
                raise RealDatabaseRefused( f"REAL DATABASE REFUSED in a unit test: database {database!r}, test {state[ 'test' ]}. {ADVICE}" )
        return real( dsn, connection_factory, cursor_factory, **kwargs )
    return connect


def is_database_command( args ):
    """
    Say whether a command starts a database program.

    Requires:
        - args is a command line as str or bytes, one program as a path object, or a list of arguments

    Ensures:
        - True when the program is one of the database programs, or docker running one of them through exec
        - a program name that is only an argument, as in a search for it, is not a match
    """
    if isinstance( args, ( str, bytes ) ):
        tokens = os.fsdecode( args ).split()
    elif isinstance( args, os.PathLike ):
        tokens = [ os.fsdecode( args ) ]
    else:
        tokens = [ os.fsdecode( a ) if isinstance( a, ( bytes, os.PathLike ) ) else str( a ) for a in args ]
    if not tokens: return False
    names = [ os.path.basename( token ) for token in tokens ]
    return names[ 0 ] in DATABASE_PROGRAMS or ( names[ 0 ] == "docker" and "exec" in names and any( n in DATABASE_PROGRAMS for n in names ) )


def guarded_popen( real ):
    """
    Wrap the process constructor.

    Ensures:
        - in a unit tier a database command is recorded and raises RealDatabaseCommandRefused, marked or not
        - every other command starts with the same arguments
        - an iterable of arguments is read once into a list, and the list is what starts
    """
    @functools.wraps( real )
    def start( self, args, *rest, **kwargs ):
        if not isinstance( args, ( str, bytes, os.PathLike ) ): args = list( args )
        if state[ "unit" ] and is_database_command( args ):
            refused.append( ( state[ "test" ], str( args ) ) )
            raise RealDatabaseCommandRefused( f"REAL DATABASE COMMAND REFUSED in a unit test: {args}, test {state[ 'test' ]}. {ADVICE}" )
        real( self, args, *rest, **kwargs )
    return start


def summary_lines():
    """
    Report the refused attempts of a run, the zero case included.

    Ensures:
        - the first line gives the number of attempts, then one line per test and database or command
        - a last line says the run is failed, when there was any attempt
    """
    lines = [ f"[unit-database] refused attempts: {len( refused )}" ]
    lines.extend( f"  {test} -> {target}" for test, target in sorted( set( refused ), key=str ) )
    if refused: lines.append( "[unit-database] FAILING THE RUN: a refusal the code caught would otherwise leave the run green." )
    return lines


def arm():
    """
    Install both wrappers, at most once per process.

    Ensures:
        - returns True when this call armed the guard, False when it was already armed
        - the wrappers act only while a unit-tier test or module is in flight
    """
    global armed
    if armed: return False
    psycopg2.connect          = guarded_connect( psycopg2.connect )
    subprocess.Popen.__init__ = guarded_popen( subprocess.Popen.__init__ )
    armed = True
    return True
