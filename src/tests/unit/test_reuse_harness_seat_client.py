"""
Unit tests of the harness's side of the seat wrapper.

The "wrapper" here is a small Python program run by the real subprocess machinery, so the pipes, the exit codes and the kill are real.
Nothing runs sudo or any account verb.
"""
import json
import os
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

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


def manager_run( code=0, stderr="" ):
    """Return a stand-in for the root commands that records its calls and answers one exit code."""
    calls = []

    def run( argv, **kwargs ):
        calls.append( argv )
        return SimpleNamespace( returncode=code, stderr=stderr )

    run.calls = calls
    return run


def client( script, limits=None, seconds=None, run=None ):
    """Return a client over the given program; limits and seconds replace table entries."""
    return seat_client.SeatClient( command=( sys.executable, "-I", "-c", script ), limits={ **seat_client.LIMITS, **( limits or {} ) }, seconds={ **seat_client.SECONDS, **( seconds or {} ) },
                                   run=manager_run() if run is None else run, exists=lambda path : False )


def code_of( call ):
    """Return the code of the HarnessError a call raises."""
    with pytest.raises( err.HarnessError ) as caught: call()
    return caught.value.code


def test_the_default_command_is_the_wrapper_run_as_the_seat_account_through_sudo_without_asking_a_password():
    assert seat_client.COMMAND == ( "sudo", "-n", "-u", "lupin-seat", "/usr/bin/python3", "-I", seat_client.WRAPPER )
    assert seat_client.SeatClient().command == seat_client.COMMAND and seat_client.SeatClient().limits is seat_client.LIMITS


def test_every_verb_has_a_size_limit_and_a_time_limit():
    assert set( seat_client.LIMITS ) == set( seat_client.SECONDS ) == { "put-start", "commits", "transcript", "usage", "stop-all", "records", "drop-records", "test", "build", "start", "seats", "wake", "dismiss", "probe", "locked" }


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


# ---- the fleet verbs (row 98bc8f2e) ----

def test_start_sends_the_key_the_password_and_the_brief_on_input_and_never_as_an_argument():
    echoed = client( "import sys; sys.stdout.write( sys.stdin.read() + '>' + ' '.join( sys.argv[ 1: ] ) )" )
    data, _, arguments = echoed.start( "run1", 8123, "ck_live_k", "pw", "the brief" ).partition( ">" )
    assert data == "ck_live_k\npw\nthe brief" and arguments == "start run1 8123"


def test_seats_returns_the_records_and_the_process_count_and_refuses_anything_else():
    good = client( "import sys; sys.stdout.write( '{\"seats\": [{\"session_id\": \"a\"}], \"claude_processes\": 2}' )" )
    assert good.seats( "run1" ) == ( [ { "session_id" : "a" } ], 2 )
    for text in ( "not json", "{}", "[1]", "{\"seats\": 3, \"claude_processes\": 1}" ):
        assert code_of( lambda text=text : client( f"import sys; sys.stdout.write( {text!r} )" ).seats( "run1" ) ) == err.SEAT_WRAPPER


def test_wake_dismiss_and_probe_pass_only_ids_and_the_probe_returns_the_sessions_stream():
    sees = client( "import sys; sys.stdout.write( ' '.join( sys.argv[ 1: ] ) )" )
    assert sees.probe( "run1", "check_exists", 8123 ) == "probe run1 check_exists 8123"
    assert sees.wake( "run1", "sid", 8123 ) is None and sees.dismiss( "run1", "sid" ) is None
    client( "import sys; assert sys.stdin.read() == 'Last result: none'" ).wake( "run1", "sid", 8123, "Last result: none" )
    assert code_of( lambda : client( FAIL.replace( "int( sys.argv[ 2 ] )", "2" ) ).wake( "run1", "sid", 1 ) ) == err.SEAT_WRAPPER


def test_a_transcript_comes_back_as_text():
    assert client( "import sys; sys.stdin.buffer.read(); sys.stdout.write( 'line' )" ).transcript_text( "run1", "sid" ) == "line"


def test_the_account_manager_is_started_before_a_seat_and_stopped_after_stop_all_by_two_fixed_commands():
    run = manager_run()
    port = client( "import sys; sys.stdin.buffer.read(); sys.stdout.write( 'tmux-1' )", run=run )
    assert port.start( "run1", 8123, "ck_live_k", "pw", "brief" ) == "tmux-1"
    stopper = client( STOPPED, run=run )
    stopper.stop_all()
    assert run.calls == [ [ "sudo", "-n", "/usr/bin/systemctl", "start", "user@2001.service" ], [ "sudo", "-n", "/usr/bin/systemctl", "stop", "user@2001.service" ] ]


def test_a_manager_that_will_not_start_stops_the_start_and_one_not_stopped_is_reported():
    run = manager_run( 1, " no unit " )
    assert code_of( lambda : client( ECHO, run=run ).start( "run1", 8123, "k", "p", "b" ) ) == err.SEAT_FAILED
    assert len( run.calls ) == 1
    assert code_of( lambda : client( STOPPED, run=run ).stop_all() ) == err.SEAT_FAILED


def test_a_runtime_folder_left_by_a_past_run_stops_the_start_and_one_that_stays_after_the_stop_is_reported():
    run = manager_run()
    left = seat_client.SeatClient( command=( sys.executable, "-I", "-c", ECHO ), run=run, exists=lambda path : path == seat_client.RUNTIME_FOLDER )
    assert code_of( lambda : left.start( "run1", 8123, "k", "p", "b" ) ) == err.SEAT_FAILED and run.calls == []
    now   = [ 0.0 ]
    stays = seat_client.SeatClient( command=( sys.executable, "-I", "-c", STOPPED ), run=run, exists=lambda path : True,
                                    clock=lambda : now[ 0 ], sleep=lambda seconds : now.__setitem__( 0, now[ 0 ] + seconds ) )
    assert code_of( stays.stop_all ) == err.SEATS_NOT_STOPPED


def test_stop_all_waits_for_the_runtime_folder_that_goes_after_the_stop_returned():
    looks, slept = [], []
    port = seat_client.SeatClient( command=( sys.executable, "-I", "-c", STOPPED ), run=manager_run(), sleep=slept.append,
                                   exists=lambda path : looks.append( path ) is None and len( looks ) < 3 )
    port.stop_all()
    assert len( slept ) == 2 and set( looks ) == { seat_client.RUNTIME_FOLDER }


def test_stop_all_names_the_run_it_belongs_to_and_none_when_it_does_not_know():
    seen = "import sys; sys.stdin.buffer.read(); open( sys.argv[ 2 ] if False else '/dev/null' ); sys.stdout.write( 'NO_PROCESS_LEFT\\n' if sys.argv[ 1: ] == [ 'stop-all', 'RUN' ] else 'wrong' )"
    port = client( seen.replace( "RUN", "none" ) )
    port.stop_all()
    port = client( seen.replace( "RUN", "run9" ) )
    port.stop_all( "run9" )
    port = client( "import sys; sys.stdin.buffer.read(); sys.stdout.write( 'tmux-1' if sys.argv[ 1: ] == [ 'start', 'run7', '1' ] else 'NO_PROCESS_LEFT\\n' if sys.argv[ 1: ] == [ 'stop-all', 'run7' ] else 'wrong' )" )
    port.start( "run7", 1, "k", "p", "b" )
    port.stop_all()


# ---- the usage read, which can never stop the seat account (design 2026.12.30, section 4) ----

TOTALS = { "input_tokens" : 1, "cache_creation_input_tokens" : 2, "cache_read_input_tokens" : 3, "output_tokens" : 4, "replies" : 5 }


def says( text ):
    """A wrapper that prints one text."""
    return f"import sys; sys.stdout.write( {text!r} )"


def reader( script, **options ):
    """A client that fails the test if anything it does could touch the seat account."""
    def forbidden( *args, **kwargs ):
        raise AssertionError( "a read tried to touch the seat account" )
    port = client( script, run=forbidden, **options )
    port.stop_all = forbidden
    return port


def test_usage_passes_the_two_ids_and_returns_the_totals():
    script = "import json, sys; assert sys.argv[ 1: ] == [ 'usage', 'run1', 'sid' ]; sys.stdout.write( json.dumps( " + repr( dict( TOTALS, extra=1 ) ) + " ) )"
    assert reader( script ).usage( "run1", "sid" ) == TOTALS


def test_a_usage_read_past_its_time_is_given_up_without_stopping_anything():
    assert code_of( lambda: reader( SLEEPS, seconds={ "usage" : 0.3 } ).usage( "run1", "sid" ) ) == err.SEAT_WRAPPER


def test_a_usage_read_past_its_time_kills_the_program_it_started():
    started = []
    def popen( *given, **named ):
        started.append( subprocess.Popen( *given, **named ) )
        return started[ -1 ]
    port = reader( SLEEPS, seconds={ "usage" : 0.3 } )
    port.popen = popen
    code_of( lambda: port.usage( "run1", "sid" ) )
    assert [ child.returncode for child in started ] == [ -signal.SIGKILL ]


def test_a_usage_read_is_not_kept_waiting_by_a_process_that_still_holds_its_output( tmp_path ):
    # What a kill of sudo leaves behind: a child of the killed program, holding its output open.
    pid_file = tmp_path / "pid"
    script   = f"import subprocess, sys, time; child = subprocess.Popen( [ sys.executable, '-c', 'import time; time.sleep( 60 )' ] ); open( {str( pid_file )!r}, 'w' ).write( str( child.pid ) ); time.sleep( 60 )"
    started  = time.monotonic()
    try:
        assert code_of( lambda: reader( script, seconds={ "usage" : 2 } ).usage( "run1", "sid" ) ) == err.SEAT_WRAPPER
        assert time.monotonic() - started < 30
    finally:
        os.kill( int( pid_file.read_text() ), signal.SIGKILL )


def test_a_usage_read_that_writes_too_much_is_refused_without_stopping_anything():
    assert code_of( lambda: reader( LONG, limits={ "usage" : 1000 } ).usage( "run1", "sid" ) ) == err.OUTPUT_TOO_BIG


def test_a_usage_read_that_exits_nonzero_says_why():
    script = "import sys; sys.stderr.write( 'no such session' ); sys.exit( 2 )"
    with pytest.raises( err.HarnessError ) as caught: reader( script ).usage( "run1", "sid" )
    assert caught.value.code == err.SEAT_WRAPPER and "usage answered 2: no such session" in str( caught.value )


def test_a_usage_read_that_cannot_be_started_is_a_wrapper_error():
    port = seat_client.SeatClient( command=( "/no/such/program", ) )
    assert code_of( lambda: port.usage( "run1", "sid" ) ) == err.SEAT_WRAPPER


@pytest.mark.parametrize( "said", [ "not json", "[1]", "{}", json.dumps( dict( TOTALS, replies=-1 ) ), json.dumps( dict( TOTALS, output_tokens="4" ) ) ] )
def test_an_answer_that_is_not_token_totals_is_refused( said ):
    assert code_of( lambda: reader( says( said ) ).usage( "run1", "sid" ) ) == err.SEAT_WRAPPER


def test_the_client_reads_what_the_real_wrapper_writes( tmp_path ):
    project = tmp_path / ".claude" / "projects" / "p"
    project.mkdir( parents=True )
    sid = "0af9981b-a884-4f7f-8a14-7d40a4146aa3"
    ( project / f"{sid}.jsonl" ).write_text( json.dumps( { "message" : { "id" : "a", "role" : "assistant", "usage" : { "output_tokens" : 7 } } } ) + "\n" )
    script = ( f"import sys; sys.path[ :0 ] = {sys.path!r}; from pathlib import Path; from lupin_mcp.reuse_harness import seat_wrapper as w; "
               f"sys.exit( w.main( sys.argv[ 1: ], home=Path( {str( tmp_path )!r} ), isolated=1, hide=lambda : None, check_caller=lambda : None ) )" )
    assert reader( script ).usage( "run1", sid ) == dict.fromkeys( seat_client.USAGE_KEYS, 0 ) | { "output_tokens" : 7, "replies" : 1 }


def test_the_records_are_fetched_and_removed_by_their_own_verbs():
    said = []
    each = seat_client.SeatClient()
    each.call = lambda verb, arguments=(), data=b"" : said.append( ( verb, arguments ) ) or b"tar"
    assert each.records( "r1" ) == b"tar" and each.drop_records( "r1" ) is None
    assert said == [ ( "records", ( "r1", ) ), ( "drop-records", ( "r1", ) ) ]
