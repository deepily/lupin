"""
The seat wrapper over real folders and git, with stand-in processes and pytest.

No process is signalled, no account is used and no test is run. Venue: :7999 (unit).
"""
import io
import json
import os
import pwd
import re
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from lupin_mcp import reuse_tools
from lupin_mcp.reuse_harness import seat_wrapper as wrapper

SESSION = "0af9981b-a884-4f7f-8a14-7d40a4146aa3"


def bundle_of( folder ):
    """Make a repo with one commit and return it as a git bundle of HEAD."""
    folder.mkdir()
    env = dict( os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t" )
    for args in ( [ "init", "-q" ], [ "commit", "-q", "--allow-empty", "-m", "start" ] ):
        subprocess.run( [ "git", "-C", str( folder ), *args ], check=True, env=env )
    return subprocess.run( [ "git", "-C", str( folder ), "bundle", "create", "-", "HEAD" ], check=True, capture_output=True ).stdout


def call( home, *argv, data=b"", verbs=wrapper.VERBS, hide=lambda : None ):
    """Run the wrapper and return ( exit code, what it wrote )."""
    sink = io.BytesIO()
    return wrapper.main( list( argv ), source=io.BytesIO( data ), sink=sink, home=home, verbs=verbs, isolated=1, hide=hide, check_caller=lambda : None ), sink.getvalue()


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


@pytest.mark.parametrize( "place", [ "seat", "shared", "earlier run" ] )
def test_a_run_is_refused_while_earlier_lookup_records_can_be_read( tmp_path, capsys, monkeypatch, place ):
    shared = tmp_path / "shared"
    monkeypatch.setattr( wrapper, "SHARED_DATA", shared )
    root   = tmp_path / "home" / "runs" / "projects-data" if place == "seat" else shared
    folder = root / "tree" / "reuse-review"
    if place == "earlier run": folder = tmp_path / "home" / "runs" / "run0" / "tree" / ".git" / "reuse-run"
    ( folder / "snapshots" ).mkdir( parents=True )
    root.mkdir( parents=True, exist_ok=True )
    ( root / "jev-spend-ledger.jsonl" ).write_text( "{}\n" )
    wrapper.check_no_records( tmp_path / "home" )                      # empty folders and a ledger are not records
    ( folder / "snapshots" / "one.json" ).write_text( "{}" )
    assert call( tmp_path / "home", "put-start", "run1" )[ 0 ] == 2
    said = capsys.readouterr().err
    assert "run reuse-seat-lockout.sh first" in said and str( folder ) in said
    assert not ( tmp_path / "home" / "runs" / "run1" ).exists()


@pytest.mark.parametrize( "argv, said", [
    ( [], "the verbs are" ), ( [ "shell" ], "the verbs are" ), ( [ "commits" ], "takes 1 arguments" ), ( [ "stop-all" ], "takes 1" ),
    ( [ "commits", "../x" ], "not a run id" ), ( [ "commits", "a;b" ], "not a run id" ), ( [ "commits", "Run" ], "not a run id" ),
    ( [ "transcript", "run-1", "*" ], "not a session id" ), ( [ "test", "run-1", "1/../2", "8000" ], "not a number" ),
] )
def test_anything_but_a_fixed_verb_and_checked_ids_is_refused( tmp_path, capsys, argv, said ):
    # Stand-in verbs of the same names and argument counts: a broken check must not stop this machine's processes.
    def reached( *args ):
        raise AssertionError( f"the check let {args} through" )

    fakes = { name : ( function if name in ( "commits", "transcript", "test" ) else reached, count ) for name, ( function, count ) in wrapper.VERBS.items() }
    assert call( tmp_path, *argv, verbs=fakes ) == ( 2, b"" )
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

    def stop_all( self, home, run_id, source, sink, caller="lupin-seat", **kwargs ):
        # Every process and command is a stand-in; nothing here can reach this machine.
        wrapper.stop_all( home, run_id, source, sink, find=self.find, kill=self.kill, clock=lambda : self.now, sleep=self.sleep, run=self.run, linger=home.parent / "linger",
                          caller=lambda : caller, **kwargs )


def stopped( host, home, caller="lupin-seat", account="lupin-seat", **kwargs ):
    """Run stop-all over the stand-ins, in a home folder of the given account."""
    ( home / account ).mkdir( exist_ok=True )
    verb = lambda h, run_id, source, sink : host.stop_all( h, run_id, source, sink, caller=caller, **kwargs )
    return call( home / account, "stop-all", "run-1", verbs={ "stop-all" : ( verb, 1 ) } )


@pytest.mark.parametrize( "caller, account", [ ( "rruiz", "lupin-seat" ), ( "lupin-seat", "rruiz" ), ( "root", "root" ) ] )
def test_no_other_account_has_a_crontab_removed_or_a_process_signalled( tmp_path, capsys, caller, account ):
    host = Host( [ [] ] )
    assert stopped( host, tmp_path, caller=caller, account=account ) == ( 2, b"" )
    assert "only lupin-seat may stop its own processes" in capsys.readouterr().err
    assert host.ran == [] and host.killed == []


def test_the_caller_is_read_from_the_password_file( monkeypatch ):
    monkeypatch.setenv( "USER", "lupin-seat" )
    assert wrapper.name_of_caller() == pwd.getpwuid( os.getuid() ).pw_name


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
    ( tmp_path / "lupin-seat" ).mkdir( parents=True )
    ( tmp_path / "linger" ).mkdir()
    if linger: ( tmp_path / "linger" / "lupin-seat" ).write_text( "" )
    assert stopped( Host( [ [] ], **kwargs ), tmp_path ) == ( 2, b"" )
    assert said in capsys.readouterr().err


def run_test( tmp_path, pytest_code=1, write=True, tree=True, seen=None ):
    """Run the test verb over a stand-in pytest and return ( exit code, what it wrote )."""
    root = tmp_path / "test-trees"
    if tree: ( root / "run-1-2" / "src" ).mkdir( parents=True )

    def run( argv, cwd, env, **kwargs ):
        if seen is not None: seen.update( argv=argv, cwd=cwd, env=env )
        report = next( a for a in argv if a.startswith( "--junitxml=" ) ).split( "=", 1 )[ 1 ]
        if write: Path( report ).write_text( "<testsuite/>" )
        return SimpleNamespace( returncode=pytest_code )

    verb = lambda home, run_id, number, port, source, sink : wrapper.test( home, run_id, number, port, source, sink, run=run, root=root )
    return call( tmp_path, "test", "run-1", "2", "8123", data=b"seat-key\n", verbs={ "test" : ( verb, 3 ) } )


def test_tests_run_on_a_fresh_copy_with_an_empty_home_and_a_cleared_environment( tmp_path, monkeypatch ):
    monkeypatch.setenv( "PYTEST_ADDOPTS", "-k nothing" )
    seen = {}
    assert run_test( tmp_path, seen=seen ) == ( 0, b"<testsuite/>" )
    env = seen[ "env" ]
    assert sorted( env ) == sorted( [ "PATH", "HOME", "PYTHONNOUSERSITE", "LUPIN_ROOT", "PYTHONPATH", "EXPERIMENT_SERVER_URL", "EXPERIMENT_NOTIFY_API_KEY", "PLAYWRIGHT_BROWSERS_PATH" ] )
    # The venv and browsers are the ones harness-provision puts in the experiment folder.
    assert seen[ "argv" ][ 0 ] == "/mnt/lupin-data/reuse-experiment/lupin/.venv/bin/python"
    assert env[ "PLAYWRIGHT_BROWSERS_PATH" ] == "/mnt/lupin-data/reuse-experiment/browsers"
    assert env[ "EXPERIMENT_NOTIFY_API_KEY" ] == "seat-key" and env[ "EXPERIMENT_SERVER_URL" ] == "http://127.0.0.1:8123"
    assert seen[ "cwd" ] == env[ "LUPIN_ROOT" ] and not seen[ "cwd" ].startswith( str( tmp_path / "test-trees" ) )
    assert not Path( seen[ "cwd" ] ).exists() and "seat-key" not in " ".join( seen[ "argv" ] )


@pytest.mark.parametrize( "kwargs", [ { "pytest_code" : 2 }, { "write" : False }, { "tree" : False } ] )
def test_no_report_is_given_for_a_run_that_did_not_finish( tmp_path, kwargs ):
    assert run_test( tmp_path, **kwargs ) == ( 2, b"" )


def run_build( tmp_path, codes, seen=None, tree=True, made=() ):
    """Run the build verb over stand-in steps and return ( exit code, what it wrote )."""
    root = tmp_path / "test-trees"
    if tree: ( root / "run-1-2" ).mkdir( parents=True )

    def step( argv, cwd, env, output=None ):
        if output is not None: output.write( f"said by {argv[ -1 ]}".encode() )
        if seen is not None: seen.append( ( argv[ 3: ], cwd, env ) )
        if argv[ -1 ] == "build":
            for name in made:
                path = Path( cwd ) / "src/lupin_app/static" / name
                path.parent.mkdir( parents=True, exist_ok=True )
                if name.startswith( "link" ): path.symlink_to( "/etc/hostname" )
                else: path.write_text( name )
        return codes.pop( 0 )

    verb = lambda home, run_id, number, source, sink : wrapper.build( home, run_id, number, source, sink, step=step, end=lambda : seen is not None and seen.append( "ended" ), root=root )
    return call( tmp_path, "build", "run-1", "2", verbs={ "build" : ( verb, 2 ) } )


def test_the_client_installs_from_its_lockfile_and_builds_without_the_sender_key( tmp_path ):
    seen = []
    code, out = run_build( tmp_path, [ 0, 0 ], seen=seen, made=( "dist/app.js", "node_modules/x.js", "link.js" ) )
    assert code == 0 and tarfile.open( fileobj=io.BytesIO( out ) ).getnames() == [ "src/lupin_app/static/dist/app.js" ]
    # Each step is followed by the stop of everything it started.
    assert [ entry if entry == "ended" else entry[ 0 ] for entry in seen ] == [ [ "ci", "--ignore-scripts" ], "ended", [ "run", "build" ], "ended" ]
    steps = [ entry for entry in seen if entry != "ended" ]
    assert all( "EXPERIMENT_NOTIFY_API_KEY" not in env and not cwd.startswith( str( tmp_path / "test-trees" ) ) for _, cwd, env in steps )


@pytest.mark.parametrize( "codes", [ [ 1 ], [ 0, 1 ], [ None ], [ 0, None ] ] )
def test_a_client_that_will_not_install_or_build_answers_three( tmp_path, codes ):
    assert run_build( tmp_path, codes ) == ( 3, b"" )


def test_a_failed_step_passes_back_the_end_of_what_it_wrote( tmp_path ):
    ( tmp_path / "test-trees" / "run-1-2" ).mkdir( parents=True )

    def step( argv, cwd, env, output ):
        return wrapper.run_step( [ "bash", "-c", "printf 'x%.0s' $(seq 4000); echo; echo npm-error-here >&2; exit 1" ], cwd, { "PATH" : "/usr/bin:/bin" }, output=output )

    with pytest.raises( wrapper.NotBuilt ) as caught: wrapper.build( tmp_path, "run-1", "2", io.BytesIO(), io.BytesIO(), step=step, end=lambda : None, root=tmp_path / "test-trees" )
    said = str( caught.value )
    assert said.startswith( "npm ci --ignore-scripts failed: x" ) and said.endswith( "npm-error-here" )
    assert len( said ) < wrapper.BUILD_TAIL + 100


def test_a_build_of_no_copy_is_refused( tmp_path ):
    assert run_build( tmp_path, [], tree=False ) == ( 2, b"" )


def test_a_step_gets_no_stream_of_this_program( tmp_path, capfd ):
    assert wrapper.run_step( [ "bash", "-c", "echo out; echo err >&2; exit 4" ], str( tmp_path ), { "PATH" : "/usr/bin:/bin" } ) == 4
    assert capfd.readouterr() == ( "", "" )
    assert wrapper.run_step( [ str( tmp_path / "absent" ) ], str( tmp_path ), {} ) is None


def gone( status ):
    """Say whether the process of a /proc status file has ended."""
    try:
        text = status.read_text()
        return "State:\tZ" in text or "State:\tX" in text
    except ( FileNotFoundError, ProcessLookupError ):
        return True


def test_a_step_that_runs_too_long_has_its_whole_group_killed( tmp_path, monkeypatch ):
    monkeypatch.setattr( wrapper, "BUILD_SECONDS", 5 )
    mark = tmp_path / "grandchild"
    code = wrapper.run_step( [ "bash", "-c", f"sleep 30 & echo $! > {mark}; wait" ], str( tmp_path ), { "PATH" : "/usr/bin:/bin" } )
    assert code is None
    status = Path( f"/proc/{mark.read_text().strip()}/status" )
    for _ in range( 50 ):
        if gone( status ): break
        time.sleep( 0.1 )
    assert gone( status )


def test_the_wrapper_hides_itself_before_a_verb_runs( tmp_path ):
    order = []
    verbs = { "go" : ( lambda home, source, sink : order.append( "verb" ), 0 ) }
    assert call( tmp_path, "go", verbs=verbs, hide=lambda : order.append( "hide" ) )[ 0 ] == 0
    assert order == [ "hide", "verb" ]


def test_a_kernel_that_will_not_hide_it_stops_it():
    asked = []
    wrapper.hide_from_own_account( SimpleNamespace( prctl=lambda *args : asked.append( args ) or 0 ) )
    assert asked == [ ( 4, 0, 0, 0, 0 ), ( 36, 1, 0, 0, 0 ) ]
    for refused in ( 4, 36 ):
        with pytest.raises( wrapper.Refused ):
            wrapper.hide_from_own_account( SimpleNamespace( prctl=lambda option, *rest : -1 if option == refused else 0 ) )


def test_the_processes_under_one_are_found_at_any_depth( tmp_path ):
    for pid, parent, state in ( ( 10, 1, "S" ), ( 11, 10, "S" ), ( 12, 11, "R" ), ( 13, 10, "Z" ), ( 14, 13, "S" ), ( 20, 1, "S" ) ):
        ( tmp_path / str( pid ) ).mkdir()
        ( tmp_path / str( pid ) / "status" ).write_text( f"Name:\tx\nState:\t{state} (x)\nPPid:\t{parent}\nbare\n" )
    ( tmp_path / "15" ).mkdir()
    ( tmp_path / "self" ).mkdir()
    assert wrapper.descendants_of( 10, tmp_path ) == [ 11, 12, 14 ]


def test_everything_under_it_is_stopped_before_it_returns():
    looks, killed, collected, now = [ [ 11, 12 ], [ 12 ], [] ], [], [], [ 0.0 ]

    def kill( pid, sig ):
        if pid == 12: raise ProcessLookupError()
        killed.append( pid )

    wrapper.end_descendants( find=lambda pid : looks.pop( 0 ), kill=kill, collect=lambda : collected.append( 1 ), clock=lambda : 0.0, sleep=lambda s : None )
    assert killed == [ 11 ] and len( collected ) == 3

    with pytest.raises( wrapper.Refused, match="left processes running" ):
        wrapper.end_descendants( find=lambda pid : [ 11 ], kill=lambda *a : None, collect=lambda : None,
                                 clock=lambda : now[ 0 ], sleep=lambda s : now.__setitem__( 0, now[ 0 ] + 10 ) )


def test_an_orphan_that_left_its_group_is_still_stopped( tmp_path ):
    mark    = tmp_path / "orphan"
    program = ( "from lupin_mcp.reuse_harness import seat_wrapper as w; import time\n"
                "w.hide_from_own_account()\n"
                f"w.run_step( [ 'bash', '-c', 'setsid sleep 30 & echo $! > {mark}' ], '/tmp', {{ 'PATH' : '/usr/bin:/bin' }} )\n"
                f"time.sleep( 0.3 ); import os, signal; only = int( open( '{mark}' ).read() ); w.end_descendants( kill=lambda pid, sig : os.kill( pid, sig ) if pid == only else None ); w.reap()\n"
                f"import os; print( os.path.exists( '/proc/' + open( '{mark}' ).read().strip() ) )" )
    done = subprocess.run( [ sys.executable, "-c", program ], capture_output=True, text=True, env=dict( os.environ ), timeout=60 )
    assert done.stdout.strip() == "False", done.stderr


def test_a_child_already_collected_is_not_an_error( monkeypatch ):
    def none_left( *args ): raise ChildProcessError()

    monkeypatch.setattr( wrapper.os, "waitpid", none_left )
    wrapper.reap()


def test_the_real_call_makes_a_process_non_dumpable( tmp_path ):
    program = ( "import ctypes; from lupin_mcp.reuse_harness import seat_wrapper as w; w.hide_from_own_account(); "
                "print( ctypes.CDLL( None ).prctl( 3, 0, 0, 0, 0 ) )" )
    done = subprocess.run( [ sys.executable, "-c", program ], capture_output=True, text=True, env=dict( os.environ ) )
    assert done.stdout.strip() == "0", done.stderr


def test_the_home_is_the_password_files_and_the_streams_are_the_programs( monkeypatch, capsys ):
    monkeypatch.setenv( "HOME", "/elsewhere" )
    assert str( wrapper.home_of_caller() ) != "/elsewhere"
    assert wrapper.main( [] ) == 2
    assert "python3 -I" in capsys.readouterr().err
    assert wrapper.main( [], isolated=1, hide=lambda : None, check_caller=lambda : None ) == 2
    assert "the verbs are" in capsys.readouterr().err


@pytest.mark.parametrize( "raised", [ FileNotFoundError, ProcessLookupError ] )
def test_a_status_file_that_cannot_be_read_any_more_is_a_process_that_has_ended( raised ):
    def read_text(): raise raised()

    assert gone( SimpleNamespace( read_text=read_text ) )


@pytest.mark.parametrize( "state, ended", [ ( "Z (zombie)", True ), ( "X (dead)", True ), ( "S (sleeping)", False ), ( "R (running)", False ) ] )
def test_a_zombie_or_dead_state_is_an_ended_process( state, ended ):
    assert gone( SimpleNamespace( read_text=lambda : f"Name:\tx\nState:\t{state}\n" ) ) is ended


# ---- the fleet verbs (row 98bc8f2e) ----

def fleet_call( *argv, data=b"", run=None ):
    """Run one fleet verb with a stand-in process; return ( exit code, output, calls )."""
    calls = []

    def fake( args, **kwargs ):
        calls.append( ( args, kwargs ) )
        return run( args, kwargs ) if run else SimpleNamespace( returncode=0, stdout=b"out", stderr=b"" )

    sink = io.BytesIO()
    original = wrapper.run_fleet
    wrapper.run_fleet = lambda action, args, home, source, sink_, run=fake: original( action, args, home, source, sink_, run=run )
    try:
        code = wrapper.main( list( argv ), source=io.BytesIO( data ), sink=sink, home=Path( "/h" ), isolated=1, hide=lambda : None, check_caller=lambda : None )
    finally:
        wrapper.run_fleet = original
    return code, sink.getvalue(), calls


@pytest.mark.parametrize( "argv", [
    [ "start", "run-1", "8001" ], [ "seats", "run-1" ], [ "wake", "run-1", SESSION, "8001" ], [ "dismiss", "run-1", SESSION ], [ "probe", "run-1", "check_exists", "8001" ], [ "probe", "run-1", "crew", "8001" ] ] )
def test_each_fleet_verb_runs_the_fixed_module_with_a_built_environment( argv ):
    code, out, calls = fleet_call( *argv, data=b"input" )
    args, kwargs = calls[ 0 ]
    assert ( code, out ) == ( 0, b"out" )
    assert args == [ wrapper.PYTHON, "-s", "-B", "-m", wrapper.FLEET_MODULE, *argv ]
    assert kwargs[ "input" ] == b"input" and kwargs[ "cwd" ] == wrapper.CHECKOUT
    assert kwargs[ "env" ] == { "PATH" : "/usr/bin:/bin", "HOME" : "/h", "PYTHONNOUSERSITE" : "1", "LUPIN_ROOT" : wrapper.CHECKOUT, "PYTHONPATH" : f"{wrapper.CHECKOUT}/src" }


@pytest.mark.parametrize( "argv", [
    [ "start", "../x", "8001" ], [ "start", "run-1", "80x1" ], [ "start", "run-1", "٣" ], [ "start", "run-1" ], [ "seats", "run-1\n" ], [ "wake", "run-1", "abc", "8001" ],
    [ "dismiss", "run-1", SESSION + "x" ], [ "probe", "run-1", "rm", "8001" ], [ "probe", "run-1", "check_exists;", "8001" ], [ "seats", "run-1", "extra" ] ] )
def test_a_fleet_verb_with_a_bad_argument_runs_nothing( argv ):
    code, _, calls = fleet_call( *argv )
    assert code == 2 and calls == []


def test_the_modules_own_refusal_is_passed_on_and_any_other_failure_says_only_that_it_failed( capsys ):
    code, _, _ = fleet_call( "seats", "run-1", run=lambda args, kwargs : SimpleNamespace( returncode=2, stdout=b"", stderr=b"REFUSED: no tree\n" ) )
    assert code == 2 and "REFUSED: no tree" in capsys.readouterr().err
    code, _, _ = fleet_call( "seats", "run-1", run=lambda args, kwargs : SimpleNamespace( returncode=1, stdout=b"", stderr=b"Traceback /etc/shadow" ) )
    err = capsys.readouterr().err
    assert code == 2 and "seats failed with 1" in err and "shadow" not in err


def test_a_fleet_verb_that_runs_too_long_is_refused( capsys ):
    def slow( args, kwargs ): raise subprocess.TimeoutExpired( args, 1 )

    code, _, _ = fleet_call( "seats", "run-1", run=slow )
    assert code == 2 and "ran past 60 seconds" in capsys.readouterr().err


@pytest.mark.parametrize( "name, uid", [ ( "admin", 1000 ), ( "lupin-seat", 0 ), ( "root", 0 ) ] )
def test_the_program_refuses_root_and_any_account_but_the_seat( name, uid ):
    with pytest.raises( wrapper.Refused ): wrapper.check_seat_caller( caller=lambda : name, uid=lambda : uid )


def test_the_seat_account_is_let_through_and_main_stops_for_anyone_else( capsys ):
    wrapper.check_seat_caller( caller=lambda : "lupin-seat", uid=lambda : 2001 )
    code = wrapper.main( [ "stop-all", "run-1" ], isolated=1, hide=lambda : None, check_caller=lambda : wrapper.check_seat_caller( caller=lambda : "admin", uid=lambda : 1000 ) )
    assert code == 2 and "runs only as lupin-seat" in capsys.readouterr().err


def test_the_default_caller_check_reads_the_real_account( capsys ):
    assert wrapper.main( [ "stop-all", "run-1" ], isolated=1, hide=lambda : None ) == 2
    assert "runs only as lupin-seat" in capsys.readouterr().err


def lay_out_a_used_home( tmp_path ):
    """Make a home as a run leaves it: login files, kept folders and what a run could leave."""
    home = tmp_path / "lupin-seat"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    ( elsewhere / "keep" ).write_text( "k" )
    for path in ( ".claude/skills", ".claude/projects", ".config/systemd/user", ".local/share/systemd/user", ".local/bin", ".venvs/a", ".cache/x", "rights-clone", "runs/old" ): ( home / path ).mkdir( parents=True )
    for path in ( ".claude/.credentials.json", ".claude/CLAUDE.md", ".claude.json", ".bashrc", ".gitconfig", ".tmux.conf", ".config/systemd/user/run.service", ".local/share/systemd/user/u.service", ".local/bin/tool", "runs/old/key" ):
        ( home / path ).write_text( path )
    ( home / ".config/systemd/user/link" ).symlink_to( elsewhere )
    ( home / ".profile" ).symlink_to( elsewhere / "keep" )
    return home, elsewhere


def test_stop_all_moves_everything_off_the_keep_list_into_the_runs_left_behind_folder_and_deletes_nothing( tmp_path ):
    home, elsewhere = lay_out_a_used_home( tmp_path )
    assert stopped( Host( [ [] ] ), tmp_path ) == ( 0, b"NO_PROCESS_LEFT\n" )
    for kept in ( ".claude/.credentials.json", ".claude.json", ".venvs/a", ".cache/x", "rights-clone", "runs/old/key", ".local/bin/tool" ): assert os.path.lexists( home / kept ), kept
    assert ( home / ".claude.json" ).read_text() == ".claude.json" and ( home / ".claude/.credentials.json" ).read_text() == ".claude/.credentials.json"
    for gone in ( ".bashrc", ".gitconfig", ".tmux.conf", ".profile", ".config", ".claude/skills", ".claude/projects", ".claude/CLAUDE.md", ".local/share/systemd" ): assert not os.path.lexists( home / gone ), gone
    left = next( ( home / "runs" / "run-1" / "left-behind" ).iterdir() )
    for there in ( ".bashrc", ".gitconfig", ".tmux.conf", ".claude/CLAUDE.md", ".claude/skills", ".config/systemd/user/run.service", ".local/share/systemd/user/u.service" ): assert os.path.lexists( left / there ), there
    assert ( left / ".profile" ).is_symlink() and ( left / ".config/systemd/user/link" ).is_symlink() and ( elsewhere / "keep" ).read_text() == "k"


def test_a_home_with_nothing_off_the_keep_list_moves_nothing_and_a_name_collision_goes_to_its_own_stamp( tmp_path ):
    home = tmp_path / "lupin-seat"
    ( home / "runs" ).mkdir( parents=True )
    ( home / ".claude.json" ).write_text( "j" )
    assert wrapper.leave_behind( home, "run-1" ) is None and not ( home / "runs" / "run-1" ).exists()
    ( home / ".bashrc" ).write_text( "1" )
    first = wrapper.leave_behind( home, "run-1", stamp="a" )
    ( home / ".bashrc" ).write_text( "2" )
    second = wrapper.leave_behind( home, "run-1", stamp="b" )
    assert ( first / ".bashrc" ).read_text() == "1" and ( second / ".bashrc" ).read_text() == "2"


def test_a_second_run_can_start_after_the_first_has_stopped( tmp_path ):
    home, _ = lay_out_a_used_home( tmp_path )
    assert stopped( Host( [ [] ] ), tmp_path ) == ( 0, b"NO_PROCESS_LEFT\n" )
    ( home / ".bashrc" ).write_text( "a second run's" )
    assert stopped( Host( [ [] ] ), tmp_path ) == ( 0, b"NO_PROCESS_LEFT\n" )
    assert len( list( ( home / "runs" / "run-1" / "left-behind" ).iterdir() ) ) == 2


def test_a_folder_that_holds_a_kept_path_but_is_a_link_is_moved_whole_and_its_target_is_left_alone( tmp_path ):
    home   = tmp_path / "lupin-seat"
    target = tmp_path / "elsewhere"
    target.mkdir()
    ( target / ".credentials.json" ).write_text( "x" )
    home.mkdir()
    ( home / ".claude" ).symlink_to( target )
    left = wrapper.leave_behind( home, "run-1", stamp="a" )
    assert ( left / ".claude" ).is_symlink() and not os.path.lexists( home / ".claude" )
    assert ( target / ".credentials.json" ).read_text() == "x"


class Missing( Host ):
    """A host whose run call raises, as a missing program or a failing one does."""

    def __init__( self, looks, absent=(), failing=(), error=PermissionError ):
        super().__init__( looks )
        self.absent, self.failing, self.error = absent, failing, error

    def run( self, argv, **kwargs ):
        if argv[ 0 ] in self.absent: raise FileNotFoundError( argv[ 0 ] )
        if argv[ 0 ] in self.failing: raise self.error( argv[ 0 ] )
        return super().run( argv, **kwargs )


def test_a_host_without_atq_has_no_queued_jobs_and_stop_all_still_answers( tmp_path ):
    host = Missing( [ [ 11 ], [] ], absent=( "atq", ) )
    assert stopped( host, tmp_path ) == ( 0, b"NO_PROCESS_LEFT\n" )
    assert host.killed == [ -1, -1 ] and "atrm" not in " ".join( host.ran )


def test_stop_all_on_a_machine_with_no_atq_program_at_all_answers_and_refuses_no_more_than_before( tmp_path, monkeypatch ):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ( bin_dir / "crontab" ).write_text( "#!/bin/sh\nexit 1\n" )
    ( bin_dir / "crontab" ).chmod( 0o755 )
    monkeypatch.setenv( "PATH", str( bin_dir ) )
    home = tmp_path / "lupin-seat"
    home.mkdir()
    sink = io.BytesIO()
    wrapper.stop_all( home, "run-1", io.BytesIO(), sink, find=lambda uid, keep : [], kill=lambda *a : None, linger=tmp_path / "linger", caller=lambda : "lupin-seat" )
    assert sink.getvalue() == b"NO_PROCESS_LEFT\n"


@pytest.mark.parametrize( "absent, failing", [ ( (), ( "crontab", ) ), ( ( "crontab", ), () ), ( (), ( "atq", ) ), ( (), ( "atrm", ) ) ] )
def test_a_failure_while_clearing_the_crontab_or_jobs_still_kills_every_process_and_then_refuses( tmp_path, capsys, absent, failing ):
    host = Missing( [ [ 11 ], [] ], absent=absent, failing=failing )
    host.queue = "4\tWed Dec 16\n"
    assert stopped( host, tmp_path ) == ( 2, b"" )
    assert host.killed == [ -1, -1 ]
    said = capsys.readouterr().err
    assert "every process is stopped, but the crontab or queued jobs could not be cleared" in said


# ---- the usage verb (design 2026.12.30, section 4) ----

REAL_USAGE = Path( __file__ ).parents[ 1 ] / "fixtures" / "reuse_harness" / "real-usage-lines-claude-transcript.jsonl"


def reply( message_id, output, role="assistant", **more ):
    """One transcript line of a reply, as bytes."""
    used = dict( { "input_tokens" : 1, "cache_creation_input_tokens" : 10, "cache_read_input_tokens" : 100, "output_tokens" : output }, **more )
    return json.dumps( { "message" : { "id" : message_id, "role" : role, "usage" : used } } ).encode() + b"\n"


def seat_transcript( home, data ):
    """Put one transcript of the session in a seat home."""
    project = home / ".claude" / "projects" / "p"
    project.mkdir( parents=True )
    ( project / f"{SESSION}.jsonl" ).write_bytes( data )


def test_a_real_transcript_that_repeats_a_reply_counts_it_once():
    # Six lines of a Claude Code transcript, its text removed: the third reply is written on four of them. The sums are added by hand.
    with open( REAL_USAGE, "rb" ) as lines: totals = wrapper.total_usage( lines )
    assert totals == { "input_tokens" : 8, "cache_creation_input_tokens" : 78115, "cache_read_input_tokens" : 218093, "output_tokens" : 1200, "replies" : 3 }


def test_the_last_usage_of_a_reply_is_the_one_counted():
    assert wrapper.total_usage( [ reply( "a", 5 ), reply( "b", 7 ), reply( "a", 30 ) ] ) == { "input_tokens" : 2, "cache_creation_input_tokens" : 20,
                                                                                            "cache_read_input_tokens" : 200, "output_tokens" : 37, "replies" : 2 }


def test_lines_a_seat_could_write_that_are_no_reply_add_nothing():
    junk = [ b"", b"not json", b"\xff\xfe", b"[" * 100000, b"[1]", b'{"message": "text"}', reply( "u", 9, role="user" ), reply( None, 9 ), reply( [ "a" ], 9 ),
             b'{"message": {"id": "x", "role": "assistant", "usage": 5}}' ]
    assert wrapper.total_usage( junk ) == dict.fromkeys( ( *wrapper.USAGE_FIELDS, "replies" ), 0 )


def test_a_count_that_is_not_a_whole_number_of_zero_or_more_is_left_out():
    totals = wrapper.total_usage( [ reply( "a", "9", input_tokens=True, cache_creation_input_tokens=-4, cache_read_input_tokens=1.5 ), reply( "b", 3 ) ] )
    assert totals == { "input_tokens" : 1, "cache_creation_input_tokens" : 10, "cache_read_input_tokens" : 100, "output_tokens" : 3, "replies" : 2 }


def test_the_usage_verb_reads_no_more_than_the_line_cap_at_a_time( tmp_path, monkeypatch ):
    # A reply one byte over the cap arrives in two pieces, neither of them a reply.
    line = reply( "a", 5 )
    seat_transcript( tmp_path, line )
    monkeypatch.setattr( wrapper, "LINE_BYTES", len( line.rstrip() ) - 1 )
    sink = io.BytesIO()
    wrapper.usage( tmp_path, "run-1", SESSION, None, sink )
    assert json.loads( sink.getvalue() )[ "replies" ] == 0


def test_the_usage_verb_writes_the_totals_of_its_session_and_leaves_no_alarm( tmp_path ):
    seat_transcript( tmp_path, reply( "a", 5 ) + reply( "a", 6 ) )
    before = signal.getsignal( signal.SIGALRM )
    code, out = call( tmp_path, "usage", "run-1", SESSION )
    assert code == 0 and json.loads( out ) == { "input_tokens" : 1, "cache_creation_input_tokens" : 10, "cache_read_input_tokens" : 100, "output_tokens" : 6, "replies" : 1 }
    assert signal.alarm( 0 ) == 0 and signal.getsignal( signal.SIGALRM ) == before


def test_the_usage_verb_reads_a_line_longer_than_its_limit_in_pieces_and_counts_the_rest( tmp_path, monkeypatch ):
    monkeypatch.setattr( wrapper, "LINE_BYTES", 250 )
    seat_transcript( tmp_path, b'{"pad": "' + b"x" * 1000 + b'"}\n' + reply( "a", 5 ) )
    assert json.loads( call( tmp_path, "usage", "run-1", SESSION )[ 1 ] )[ "output_tokens" ] == 5


def test_the_usage_verb_refuses_a_session_with_no_transcript( tmp_path, capsys ):
    assert call( tmp_path, "usage", "run-1", SESSION ) == ( 2, b"" )
    assert "0 transcripts" in capsys.readouterr().err
    assert signal.alarm( 0 ) == 0


def test_a_usage_read_that_hangs_is_ended_by_its_own_alarm_even_when_the_caller_ignored_it( tmp_path ):
    seat_transcript( tmp_path, reply( "a", 5 ) )
    program = f"""
import signal, sys, time
from pathlib import Path
from lupin_mcp.reuse_harness import seat_wrapper
class Stuck:
    def write( self, data ): time.sleep( 60 )
signal.signal( signal.SIGALRM, signal.SIG_IGN )
seat_wrapper.usage( Path( {str( tmp_path )!r} ), "run-1", {SESSION!r}, None, Stuck(), seconds=1 )
"""
    done = subprocess.run( [ sys.executable, "-c", program ], env=dict( os.environ, PYTHONPATH=os.pathsep.join( sys.path ) ), capture_output=True, timeout=30 )
    assert done.returncode == -signal.SIGALRM


def test_the_records_folder_is_the_one_the_settings_name():
    settings = ( Path( __file__ ).resolve().parents[ 2 ] / "conf" / "lupin-app.ini" ).read_text()
    assert re.search( r"^reuse review data subdir\s*=\s*(\S+)$", settings, re.M ).group( 1 ) == wrapper.RECORDS_FOLDER


def test_a_runs_records_are_handed_over_as_a_tar_and_then_removed( tmp_path, capsys ):
    home   = tmp_path / "home"
    folder = home / "runs" / "run1" / "tree" / wrapper.RUN_RECORDS
    assert call( home, "records", "run1" ) == ( 0, b"" ) and call( home, "drop-records", "run1" )[ 0 ] == 0
    ( folder / "receipts" ).mkdir( parents=True )
    ( folder / "receipts" / "one.json" ).write_text( "{}" )
    code, held = call( home, "records", "run1" )
    assert code == 0 and "lookup-records/receipts/one.json" in tarfile.open( fileobj=io.BytesIO( held ) ).getnames()
    assert call( home, "drop-records", "run1" )[ 0 ] == 0 and not folder.exists()


def test_records_that_are_a_link_are_neither_read_nor_removed( tmp_path, capsys ):
    home   = tmp_path / "home"
    folder = home / "runs" / "run1" / "tree" / wrapper.RUN_RECORDS
    other  = tmp_path / "other"
    other.mkdir()
    ( other / "kept" ).write_text( "x" )
    folder.parent.mkdir( parents=True )
    folder.symlink_to( other )
    assert call( home, "records", "run1" )[ 0 ] == 2 and call( home, "drop-records", "run1" )[ 0 ] == 2
    assert ( other / "kept" ).read_text() == "x" and "could not be removed" in capsys.readouterr().err


def test_the_records_folder_of_a_run_is_the_one_the_lookups_write():
    assert wrapper.RUN_RECORDS == f".git/{reuse_tools.RUN_RECORDS_FOLDER}"
