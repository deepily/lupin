"""
Unit tests of the harness's side of the seat wrapper.

The "wrapper" here is a small Python program run by the real subprocess machinery, so the pipes, the exit codes and the kill are real.
Nothing runs sudo or any account verb.
"""
import sys

import pytest

from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import seat_client

ECHO     = "import sys; sys.stdout.buffer.write( sys.stdin.buffer.read() + b'|' + ' '.join( sys.argv[ 1: ] ).encode() )"
FAIL     = "import sys; sys.stdin.buffer.read(); sys.stderr.write( 'it went wrong' ); sys.stdout.write( 'partial' ); sys.exit( int( sys.argv[ 2 ] ) )"
LONG     = "import sys; sys.stdin.buffer.read(); sys.stdout.write( 'x' * 100000 ); sys.stdout.flush()"
SLEEPS   = "import time; time.sleep( 60 )"
DEAF     = "import sys; sys.stdout.write( 'done' )"
STOPPED  = "import sys; sys.stdin.buffer.read(); sys.stdout.write( 'NO_PROCESS_LEFT\\n' )"
UNSTOPPED = "import sys; sys.stdin.buffer.read(); sys.stdout.write( 'one is left\\n' )"


def client( script, limits=None, seconds=None ):
    """Return a client over the given program; limits and seconds replace table entries."""
    return seat_client.SeatClient( command=( sys.executable, "-I", "-c", script ), limits={ **seat_client.LIMITS, **( limits or {} ) }, seconds={ **seat_client.SECONDS, **( seconds or {} ) } )


def code_of( call ):
    """Return the code of the HarnessError a call raises."""
    with pytest.raises( err.HarnessError ) as caught: call()
    return caught.value.code


def test_the_default_command_is_the_wrapper_run_as_the_seat_account_through_sudo_without_asking_a_password():
    assert seat_client.COMMAND == ( "sudo", "-n", "-u", "lupin-seat", "/usr/bin/python3", "-I", seat_client.WRAPPER )
    assert seat_client.SeatClient().command == seat_client.COMMAND and seat_client.SeatClient().limits is seat_client.LIMITS


def test_every_verb_has_a_size_limit_and_a_time_limit():
    assert set( seat_client.LIMITS ) == set( seat_client.SECONDS ) == { "put-start", "commits", "transcript", "stop-all", "test", "build" }


def test_the_verb_and_its_arguments_follow_the_command_and_the_input_goes_to_stdin_and_the_output_comes_back():
    assert client( ECHO ).call( "commits", ( "run1", "2" ), b"input" ) == b"input|commits run1 2"


@pytest.mark.parametrize( "method, arguments, expected", [
    ( "commits",    ( "r1", ),               b"|commits r1" ),
    ( "transcript", ( "r1", "s9" ),          b"|transcript r1 s9" ),
    ( "build",      ( "r1", 4 ),             b"|build r1 4" ),
    ( "test",       ( "r1", 4, 18267, "k" ), b"k|test r1 4 18267" ),
] )
def test_each_verb_method_sends_the_arguments_the_wrapper_reads_and_returns_what_it_wrote( method, arguments, expected ):
    assert getattr( client( ECHO ), method )( *arguments ) == expected


def test_put_start_sends_the_bundle_on_stdin_and_returns_nothing():
    calls = []
    port  = client( ECHO )
    port.call = lambda verb, arguments=(), data=b"": calls.append( ( verb, arguments, data ) )
    assert port.put_start( "r1", b"bundle" ) is None and calls == [ ( "put-start", ( "r1", ), b"bundle" ) ]


def test_a_wrapper_that_exits_nonzero_is_an_error_even_when_it_printed_something():
    with pytest.raises( err.HarnessError ) as caught: client( FAIL ).call( "commits", ( "7", ) )
    assert caught.value.code == err.SEAT_WRAPPER and "answered 7" in caught.value.detail and "it went wrong" in caught.value.detail


def test_exit_three_from_build_means_not_built_but_from_any_other_verb_is_an_error():
    with pytest.raises( seat_client.NotBuilt ) as caught: client( FAIL ).call( "build", ( "3", ) )
    assert "it went wrong" in str( caught.value )
    assert code_of( lambda: client( FAIL ).call( "commits", ( "3", ) ) ) == err.SEAT_WRAPPER


def test_output_over_the_limit_is_refused_and_the_wrapper_is_stopped():
    assert code_of( lambda: client( LONG, limits={ "commits" : 1000 } ).call( "commits" ) ) == err.OUTPUT_TOO_BIG
    assert client( LONG, limits={ "commits" : 100000 } ).call( "commits" ) == b"x" * 100000


def test_a_wrapper_still_running_after_its_time_is_killed_and_refused():
    assert code_of( lambda: client( SLEEPS, seconds={ "commits" : 0.3 } ).call( "commits" ) ) == err.SEAT_WRAPPER


def test_a_wrapper_that_never_reads_its_input_is_judged_by_its_answer_not_by_the_broken_pipe():
    assert client( DEAF ).call( "put-start", ( "r", ), b"y" * 5_000_000 ) == b"done"


def test_a_wrapper_that_cannot_be_started_is_a_wrapper_error():
    assert code_of( lambda: seat_client.SeatClient( command=( "/no/such/program", ) ).call( "commits" ) ) == err.SEAT_WRAPPER


def test_stop_all_succeeds_only_when_the_wrapper_says_no_process_is_left():
    client( STOPPED ).stop_all()
    assert code_of( client( UNSTOPPED ).stop_all ) == err.SEATS_NOT_STOPPED


def test_a_kill_for_time_or_size_is_followed_by_a_stop_of_the_accounts_processes_and_a_refusal_there_changes_nothing():
    stops = []
    def watched( script, **options ):
        port = client( script, **options )
        port.stop_all = lambda: stops.append( "stop" ) or ( _ for _ in () ).throw( err.HarnessError( err.SEATS_NOT_STOPPED, "left" ) )
        return port
    assert code_of( lambda: watched( SLEEPS, seconds={ "commits" : 0.3 } ).call( "commits" ) ) == err.SEAT_WRAPPER
    assert code_of( lambda: watched( LONG, limits={ "commits" : 1000 } ).call( "commits" ) ) == err.OUTPUT_TOO_BIG
    assert stops == [ "stop", "stop" ]


def test_a_stop_all_that_runs_out_of_time_does_not_ask_for_a_stop_again():
    port = client( SLEEPS, seconds={ "stop-all" : 0.3 } )
    port.stop_all = lambda: ( _ for _ in () ).throw( AssertionError( "stop_all called again" ) )
    assert code_of( lambda: port.call( "stop-all" ) ) == err.SEAT_WRAPPER
