"""The seats' token figures in the status file, and the port that reads them. Venue: :7999."""
import datetime

from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import driver
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import seat_client
from lupin_mcp.reuse_harness import status as run_status
from lupin_mcp.reuse_harness import tokens
from tests.unit.test_reuse_harness_fleet_session import Ports, drive
from tests.unit.test_reuse_harness_status import recording

WHEN = datetime.datetime( 2026, 12, 30, 18, 0, tzinfo=datetime.timezone.utc )


def figures( n ):
    """Token figures that are all n."""
    return dict.fromkeys( seat_client.USAGE_KEYS, n )


class Reader:
    """A usage read that answers from a table; a session with no entry fails as the verb does."""

    def __init__( self, **table ):
        self.table = table
        self.asked = []

    def __call__( self, session_id ):
        self.asked.append( session_id )
        if session_id not in self.table: raise err.HarnessError( err.SEAT_WRAPPER, "usage answered 2" )
        return self.table[ session_id ]


def ledger( read ):
    """A ledger over one read, at one fixed moment."""
    return tokens.TokenLedger( read, lambda : WHEN )


def test_before_any_session_the_total_is_null_and_not_stale():
    assert ledger( Reader() ).report() == { "sessions" : {}, "total" : dict( figures( None ), stale=False ) }


def test_good_reads_are_summed_over_the_sessions_with_the_moment_of_each():
    book = ledger( Reader( a=figures( 1 ), b=figures( 10 ) ) )
    book.read_sessions( { "a", "b" } )
    report = book.report()
    assert report[ "total" ] == dict( figures( 11 ), stale=False )
    assert report[ "sessions" ][ "a" ] == dict( figures( 1 ), stale=False, read_at=WHEN.isoformat() )


def test_a_failed_read_keeps_the_last_figures_and_marks_them_and_the_total_stale():
    read = Reader( a=figures( 3 ) )
    book = ledger( read )
    book.read_sessions( { "a" } )
    del read.table[ "a" ]
    book.read_sessions( { "a" } )
    report = book.report()
    assert report[ "sessions" ][ "a" ] == dict( figures( 3 ), stale=True, read_at=WHEN.isoformat() )
    assert report[ "total" ] == dict( figures( 3 ), stale=True )


def test_a_session_never_read_has_null_figures_and_adds_nothing():
    book = ledger( Reader( a=figures( 2 ) ) )
    book.read_sessions( { "a", "gone" } )
    report = book.report()
    assert report[ "sessions" ][ "gone" ] == dict( figures( None ), stale=True, read_at=None )
    assert report[ "total" ] == dict( figures( 2 ), stale=True )


def test_an_ended_session_is_read_until_one_read_succeeds_and_stays_in_the_total():
    read = Reader( a=figures( 1 ) )
    book = ledger( read )
    book.read_sessions( { "a" } )
    del read.table[ "a" ]
    book.read_sessions( set() )
    read.table[ "a" ] = figures( 5 )
    book.read_sessions( set() )
    read.table[ "a" ] = figures( 9 )
    book.read_sessions( set() )
    assert read.asked == [ "a", "a", "a" ] and book.report()[ "total" ] == dict( figures( 5 ), stale=False )


def test_a_session_that_comes_back_is_read_again():
    read = Reader( a=figures( 1 ) )
    book = ledger( read )
    book.read_sessions( { "a" } )
    book.read_sessions( set() )
    read.table[ "a" ] = figures( 7 )
    book.read_sessions( { "a" } )
    assert book.report()[ "total" ][ "replies" ] == 7


def test_a_report_is_a_copy():
    book = ledger( Reader( a=figures( 1 ) ) )
    book.read_sessions( { "a" } )
    book.report()[ "sessions" ][ "a" ][ "replies" ] = 100
    assert book.report()[ "total" ][ "replies" ] == 1


# ── the fleet port and the driver ───────────────────────────────────────────────────────────

def test_the_port_writes_the_token_figures_at_each_poll_and_once_after_the_seats_go( tmp_path ):
    read  = Reader( m1=figures( 2 ) )
    ports = Ports( tmp_path, poll_seconds=600, quiet_seconds=10 ** 6, slice_hours=0.5, usage=read )
    ( tmp_path / "status" ).mkdir()
    ports.session.status = status = recording( tmp_path / "status", ports.sim )
    drive( ports, 10 )
    read.table[ "m1" ] = figures( 6 )
    ports.session.close()
    assert [ one[ "tokens" ][ "total" ][ "replies" ] for one in status.seen ] == [ 2, 2, 2, 2, 6 ], "four polls, then the close"
    assert list( status.seen[ -1 ][ "tokens" ][ "sessions" ] ) == [ "m1" ]


def test_a_port_with_no_usage_read_leaves_tokens_empty( tmp_path ):
    ports = Ports( tmp_path, poll_seconds=600, quiet_seconds=10 ** 6 )
    ( tmp_path / "status" ).mkdir()
    ports.session.status = status = recording( tmp_path / "status", ports.sim )
    drive( ports, 0.5 )
    ports.session.close()
    assert { one[ "tokens" ] for one in status.seen } == { None }


class Client:
    """A seat client that only records the usage calls."""

    def __init__( self ):
        self.calls = []

    def usage( self, run_id, session_id ):
        self.calls.append( ( run_id, session_id ) )
        return figures( 1 )


SPEC = { "run_id" : "run9", "arm" : arms.ARM_EVERYTHING }


def test_a_run_with_a_status_file_reads_usage_through_the_seat_client_for_its_own_run( tmp_path ):
    client = Client()
    status = recording( tmp_path, Ports( tmp_path ).sim )
    made   = driver.seat_sessions( SPEC, "key", "pw", client, str( tmp_path ), status )
    made.tokens.read_sessions( { "m1" } )
    assert client.calls == [ ( "run9", "m1" ) ]


def test_a_run_without_a_status_file_reads_no_usage( tmp_path ):
    made = driver.seat_sessions( SPEC, "key", "pw", Client(), str( tmp_path ), run_status.NoStatus() )
    assert made.tokens is None
