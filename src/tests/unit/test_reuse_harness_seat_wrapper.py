"""
The seat wrapper over real folders and git, with stand-in processes and pytest.

No process is signalled, no account is used and no test is run. Venue: :7999 (unit).
"""
import io
import json
import os
import signal
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from lupin_mcp.reuse_harness import seat_wrapper as wrapper

SESSION = "0af9981b-a884-4f7f-8a14-7d40a4146aa3"


def bundle_of( folder ):
    """Make a repo with one commit and return it as a git bundle of HEAD."""
    folder.mkdir()
    env = dict( os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t" )
    for args in ( [ "init", "-q" ], [ "commit", "-q", "--allow-empty", "-m", "start" ] ):
        subprocess.run( [ "git", "-C", str( folder ), *args ], check=True, env=env )
    return subprocess.run( [ "git", "-C", str( folder ), "bundle", "create", "-", "HEAD" ], check=True, capture_output=True ).stdout


def call( home, *argv, data=b"", verbs=wrapper.VERBS ):
    """Run the wrapper and return ( exit code, what it wrote )."""
    sink = io.BytesIO()
    return wrapper.main( list( argv ), source=io.BytesIO( data ), sink=sink, home=home, verbs=verbs, isolated=1 ), sink.getvalue()


def test_the_start_commit_goes_in_and_the_run_branch_comes_out( tmp_path ):
    start = bundle_of( tmp_path / "source" )
    home  = tmp_path / "home"
    assert call( home, "put-start", "run-1", data=start ) == ( 0, b"" )
    tree = home / "runs" / "run-1" / "tree"
    assert subprocess.run( [ "git", "-C", str( tree ), "branch", "--show-current" ], capture_output=True, text=True ).stdout.strip() == "run"
    code, out = call( home, "commits", "run-1" )
    assert code == 0 and out.startswith( b"# v2 git bundle" ) and b"refs/heads/run" in out
    assert not ( tree.parent / "start.bundle" ).exists()


def test_a_run_gets_one_tree_and_a_bad_bundle_is_refused( tmp_path, capsys ):
    home = tmp_path / "home"
    assert call( home, "put-start", "run-1", data=b"not a bundle" )[ 0 ] == 2
    assert "git fetch failed" in capsys.readouterr().err
    assert call( home, "put-start", "run-1" )[ 0 ] == 2
    assert "already has a tree" in capsys.readouterr().err


@pytest.mark.parametrize( "argv, said", [
    ( [], "the verbs are" ), ( [ "shell" ], "the verbs are" ), ( [ "commits" ], "takes 1 arguments" ), ( [ "stop-all", "now" ], "takes 0" ),
    ( [ "commits", "../x" ], "not a run id" ), ( [ "commits", "a;b" ], "not a run id" ), ( [ "commits", "Run" ], "not a run id" ),
    ( [ "transcript", "run-1", "*" ], "not a session id" ), ( [ "test", "run-1", "1/../2", "8000" ], "not a number" ),
] )
def test_anything_but_a_fixed_verb_and_checked_ids_is_refused( tmp_path, capsys, argv, said ):
    assert call( tmp_path, *argv ) == ( 2, b"" )
    assert said in capsys.readouterr().err


def test_a_transcript_is_the_one_regular_file_of_its_session( tmp_path ):
    project = tmp_path / ".claude" / "projects" / "p"
    project.mkdir( parents=True )
    assert call( tmp_path, "transcript", "run-1", SESSION )[ 0 ] == 2
    ( project / f"{SESSION}.jsonl" ).symlink_to( "/etc/hostname" )
    assert call( tmp_path, "transcript", "run-1", SESSION )[ 0 ] == 2
    ( project / f"{SESSION}.jsonl" ).unlink()
    ( project / f"{SESSION}.jsonl" ).write_bytes( b"{}\n" )
    assert call( tmp_path, "transcript", "run-1", SESSION ) == ( 0, b"{}\n" )


def test_processes_of_a_user_leave_out_the_kept_ended_and_other_users( tmp_path ):
    for pid, uid, state in ( ( 1, 0, "S" ), ( 2, 7, "S" ), ( 3, 7, "Z" ), ( 4, 7, "R" ) ):
        ( tmp_path / str( pid ) ).mkdir()
        ( tmp_path / str( pid ) / "status" ).write_text( f"Name:\tx\nState:\t{state} (x)\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nbare line\n" )
    ( tmp_path / "5" ).mkdir()
    ( tmp_path / "self" ).mkdir()
    assert sorted( wrapper.processes_of( 7, { 4 }, tmp_path ) ) == [ 2 ]


class Host:
    """A stand-in for the processes, the clock and the scheduling commands of the seat account."""

    def __init__( self, looks, table="", queue="", nobody=False ):
        self.looks, self.table, self.queue, self.nobody = list( looks ), table, queue, nobody
        self.killed, self.ran, self.now = [], [], 0.0

    def find( self, uid, keep ):
        assert os.getpid() in keep and os.getppid() in keep
        return self.looks.pop( 0 ) if len( self.looks ) > 1 else self.looks[ 0 ]

    def kill( self, pid, sig ):
        assert sig == signal.SIGKILL
        self.killed.append( pid )
        if self.nobody: raise ProcessLookupError()

    def run( self, argv, **kwargs ):
        self.ran.append( " ".join( argv ) )
        out = self.queue if argv[ 0 ] == "atq" else self.table
        return SimpleNamespace( returncode=0 if out else 1, stdout=out )

    def sleep( self, seconds ):
        self.now += 10

    def stop_all( self, home, source, sink ):
        wrapper.stop_all( home, source, sink, find=self.find, kill=self.kill, clock=lambda : self.now, sleep=self.sleep, run=self.run, linger=home / "linger" )


def stopped( host, home ):
    return call( home, "stop-all", verbs={ "stop-all" : ( host.stop_all, 0 ) } )


def test_stop_all_kills_until_none_remains_and_removes_what_would_start_one( tmp_path ):
    host = Host( [ [ 11, 12 ], [ 12 ], [] ] )
    assert stopped( host, tmp_path ) == ( 0, b"NO_PROCESS_LEFT\n" )
    assert host.killed == [ -1, -1, -1 ]
    assert host.ran[ :2 ] == [ "crontab -r", "atq" ]


def test_stop_all_with_nothing_to_signal_is_not_an_error( tmp_path ):
    assert stopped( Host( [ [] ], nobody=True ), tmp_path ) == ( 0, b"NO_PROCESS_LEFT\n" )


def test_stop_all_removes_queued_jobs( tmp_path ):
    host = Host( [ [] ], queue="4\tWed Dec 16\n\n" )
    assert stopped( host, tmp_path ) == ( 2, b"" )
    assert "atrm 4" in host.ran


def test_stop_all_refuses_a_process_that_outlives_the_deadline( tmp_path, capsys ):
    host = Host( [ [ 11 ] ] )
    assert stopped( host, tmp_path ) == ( 2, b"" )
    assert "still running after 30 seconds: [11]" in capsys.readouterr().err


@pytest.mark.parametrize( "kwargs, linger, said", [ ( { "table" : "* * * * * x\n" }, False, "crontab" ), ( { "queue" : "4 x\n" }, False, "at jobs" ), ( {}, True, "lingering" ) ] )
def test_stop_all_refuses_anything_that_could_start_a_process_later( tmp_path, capsys, kwargs, linger, said ):
    home = tmp_path / "lupin-seat"
    ( home / "linger" ).mkdir( parents=True )
    if linger: ( home / "linger" / home.name ).write_text( "" )
    assert stopped( Host( [ [] ], **kwargs ), home ) == ( 2, b"" )
    assert said in capsys.readouterr().err


def run_test( tmp_path, pytest_code=1, write=True, tree=True, seen=None, build=None ):
    """Run the test verb over a stand-in pytest and return ( exit code, what it wrote )."""
    root = tmp_path / "test-trees"
    if tree: ( root / "run-1-2" / "src" ).mkdir( parents=True )

    def run( argv, cwd, env, **kwargs ):
        if argv[ 0 ] == "npm":
            assert "EXPERIMENT_NOTIFY_API_KEY" not in env and env[ "HOME" ] != str( Path.home() )
            outcome = ( build or {} ).get( "ci" if "ci" in argv else argv[ -1 ], 0 )
            if "ci" in argv: assert argv[ -1 ] == "--ignore-scripts"
            if isinstance( outcome, Exception ): raise outcome
            return SimpleNamespace( returncode=outcome )
        if seen is not None: seen.update( argv=argv, cwd=cwd, env=env )
        report = next( a for a in argv if a.startswith( "--junitxml=" ) ).split( "=", 1 )[ 1 ]
        if write: Path( report ).write_text( "<testsuite/>" )
        return SimpleNamespace( returncode=pytest_code )

    verb = lambda home, run_id, number, port, source, sink : wrapper.test( home, run_id, number, port, source, sink, run=run, root=root )
    return call( tmp_path, "test", "run-1", "2", "8123", data=b"seat-key\n", verbs={ "test" : ( verb, 3 ) } )


def test_tests_run_on_a_fresh_copy_with_an_empty_home_and_a_cleared_environment( tmp_path, monkeypatch ):
    monkeypatch.setenv( "PYTEST_ADDOPTS", "-k nothing" )
    seen = {}
    code, out = run_test( tmp_path, seen=seen )
    report = json.loads( out )
    assert code == 0 and report.pop( "build_seconds" ) >= 0 and report == { "client_builds" : True, "junit" : "<testsuite/>" }
    env = seen[ "env" ]
    assert sorted( env ) == sorted( [ "PATH", "HOME", "PYTHONNOUSERSITE", "LUPIN_ROOT", "PYTHONPATH", "EXPERIMENT_SERVER_URL", "EXPERIMENT_NOTIFY_API_KEY" ] )
    assert env[ "EXPERIMENT_NOTIFY_API_KEY" ] == "seat-key" and env[ "EXPERIMENT_SERVER_URL" ] == "http://127.0.0.1:8123"
    assert seen[ "cwd" ] == env[ "LUPIN_ROOT" ] and not seen[ "cwd" ].startswith( str( tmp_path / "test-trees" ) )
    assert not Path( seen[ "cwd" ] ).exists() and "seat-key" not in " ".join( seen[ "argv" ] )


@pytest.mark.parametrize( "build", [ { "ci" : 1 }, { "build" : 1 }, { "ci" : FileNotFoundError() }, { "build" : subprocess.TimeoutExpired( "npm", 600 ) } ] )
def test_a_client_that_will_not_install_or_build_is_reported( tmp_path, build ):
    code, out = run_test( tmp_path, build=build )
    assert code == 0 and json.loads( out )[ "client_builds" ] is False


@pytest.mark.parametrize( "kwargs", [ { "pytest_code" : 2 }, { "write" : False }, { "tree" : False } ] )
def test_no_report_is_given_for_a_run_that_did_not_finish( tmp_path, kwargs ):
    assert run_test( tmp_path, **kwargs ) == ( 2, b"" )


def test_the_home_is_the_password_files_and_the_streams_are_the_programs( monkeypatch, capsys ):
    monkeypatch.setenv( "HOME", "/elsewhere" )
    assert str( wrapper.home_of_caller() ) != "/elsewhere"
    assert wrapper.main( [] ) == 2
    assert "python3 -I" in capsys.readouterr().err
    assert wrapper.main( [], isolated=1 ) == 2
    assert "the verbs are" in capsys.readouterr().err
