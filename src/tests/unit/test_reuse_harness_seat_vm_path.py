"""
The path from driver.main and run_one to the first probe, through the real seat ports.

The client, the seat ports, the wrapper's verbs and seat_fleet's probe are the real code. Only sudo, systemctl, the root-owner check
and the claude program are replaced. So a profile or a tree that was never made fails the probe here as it does on the test VM.
Venue: :7999 (unit).
"""
import contextlib
import functools
import io
import itertools
import json
import os
import stat
import subprocess
import sys
import types

import pytest

from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import driver
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import seat_acceptance
from lupin_mcp.reuse_harness import seat_client
from lupin_mcp.reuse_harness import seat_fleet
from lupin_mcp.reuse_harness import seat_wrapper
from lupin_mcp.reuse_harness import session as fleet_session
from tests.unit.test_reuse_harness import Ports, StubServer, spec as run_spec, TEST_IDS
from tests.unit.test_reuse_harness_driver import StubSession, argv_of, lookup_settings, make_spec, repo, wire  # noqa: F401 (fixtures)
from tests.unit.test_reuse_harness_seat_acceptance import tar_of, world  # noqa: F401 (fixtures)

CLAUDE_TEXT = """#!{python}
import json, sys
argv  = sys.argv
deny  = json.loads( argv[ argv.index( "--settings" ) + 1 ] )[ "permissions" ][ "deny" ]
names = [ "mcp__cosa-voice__check_exists", "mcp__cosa-voice__fetch_similar", "mcp__cosa-voice__read_capability" ]
print( json.dumps( { "type" : "system", "subtype" : "init", "tools" : [ n for n in names if n not in deny ], "skills" : [] if "Skill(reuse-reviewer)" in deny else [ "reuse-reviewer" ] } ) )
for name in [ n for n in names if n not in deny and n + " " in argv[ argv.index( "-p" ) + 1 ] ]:
    print( json.dumps( { "type" : "assistant", "message" : { "content" : [ { "type" : "tool_use", "id" : "t1", "name" : name, "input" : {} } ] } } ) )
    print( json.dumps( { "type" : "user", "message" : { "content" : [ { "type" : "tool_result", "tool_use_id" : "t1", "content" : json.dumps( { "status" : "ok", "stats" : { "attempts_answered" : 1 } } ) } ] } } ) )
"""


class ReachedFirstSlice( Exception ):
    """Raised by the stand-in for the first slice, so a run stops where the seats would start."""


@contextlib.contextmanager
def opened( home ):
    """Open the seat's home for the wrapper's part, as sudo does, and close it again."""
    home.chmod( 0o750 )
    try:
        yield
    finally:
        home.chmod( 0 )


class Child:
    """Stands in for the sudo process and runs the real wrapper main in this process."""

    def __init__( self, verbs, home, argv, errors ):
        """Keep the verb line, and the file the wrapper's refusals go to."""
        self.verbs, self.home, self.argv, self.errors = verbs, home, argv, errors
        self.data    = b""
        self.stdin   = types.SimpleNamespace( write=self._take, close=self._run )
        self.stdout  = io.BytesIO()
        self.code    = None

    def _take( self, data ):
        """Collect the input."""
        self.data += data

    def _run( self ):
        """Run the wrapper's main on the collected input."""
        sink, said = io.BytesIO(), io.StringIO()
        with contextlib.redirect_stderr( said ), opened( self.home ):
            self.code = seat_wrapper.main( self.argv, source=io.BytesIO( self.data ), sink=sink, home=self.home, verbs=self.verbs, isolated=1, hide=lambda : None, check_caller=lambda : None )
        self.errors.write( said.getvalue().encode( "utf-8" ) )
        self.stdout = io.BytesIO( sink.getvalue() )

    def wait( self, timeout=None ):
        """Return the wrapper's exit code."""
        return self.code

    def kill( self ):
        """Nothing runs after the input is closed."""


@pytest.fixture
def vm( tmp_path, monkeypatch ):
    """Give the seat account a home, a profile folder and two fixed files, under the real client."""
    root     = tmp_path.resolve()
    before   = os.umask( 0o022 )    # the install makes the folders and fixed files under this one
    home     = root / "lupin-seat"
    profiles = root / "profiles"
    fixed    = root / "fixed"
    ( home / ".claude" ).mkdir( parents=True )
    ( home / ".claude" / ".credentials.json" ).write_text( "{}" )
    profiles.mkdir()
    fixed.mkdir()
    for name in ( "seat-settings.json", "seat-mcp.json" ): ( fixed / name ).write_text( "{}" )
    claude = fixed / "claude"
    claude.write_text( CLAUDE_TEXT.replace( "{python}", sys.executable ) )
    claude.chmod( claude.stat().st_mode | stat.S_IXUSR )
    files = { "settings_file" : str( fixed / "seat-settings.json" ), "mcp_file" : str( fixed / "seat-mcp.json" ), "setting_sources" : [ "project", "local" ] }
    check = seat_fleet.check_fixed_file
    monkeypatch.setattr( driver, "SEAT_HOME", str( home ) )
    monkeypatch.setattr( driver, "SEAT_FILES", files )
    monkeypatch.setattr( seat_fleet, "PROFILE_ROOT", profiles )
    monkeypatch.setattr( seat_fleet, "check_fixed_file", lambda path, owner, own_uid=None : check( path, None, own_uid=-1 ) )    # the test cannot make root-owned files
    fleet_verbs = { "probe" : ( functools.partial( seat_fleet.probe, check=lambda : claude, root=profiles, home=str( home ) ), 3 ) }

    def run_fleet( action, args, home_, source, sink, run=None ):
        """Run seat_fleet's own verb in this process, refusing as the real runner does."""
        said = io.StringIO()
        with contextlib.redirect_stderr( said ):
            try:
                code = seat_fleet.main( [ action, *args ], source=io.BytesIO( source.read( seat_wrapper.INPUT_BYTES ) ), sink=sink, verbs=fleet_verbs )
            except Exception:
                raise seat_wrapper.Refused( f"{action} failed with 1" ) from None
        if code == 2: raise seat_wrapper.Refused( said.getvalue().strip()[ 9 : 509 ] )

    monkeypatch.setattr( seat_wrapper, "run_fleet", run_fleet )
    nothing = types.SimpleNamespace( returncode = 1, stdout = "", stderr = "" )
    stop    = functools.partial( seat_wrapper.stop_all, find=lambda uid, keep : [], kill=lambda *a : None, run=lambda *a, **k : nothing, linger=root / "linger", caller=lambda : "lupin-seat" )
    ( root / "experiment" / "lupin" / "src" / "lupin_mcp" ).mkdir( parents=True )
    locked  = functools.partial( seat_wrapper.locked, checkout=root / "experiment" / "lupin", root=root / "trees", bundle=root / "no-bundle" )
    verbs   = dict( seat_wrapper.VERBS, **{ "stop-all" : ( stop, 1 ), "locked" : ( locked, 1 ) } )
    calls   = []

    def popen( argv, stdin=None, stdout=None, stderr=None ):
        """Start the wrapper's verb in this process, and remember which verb it was."""
        calls.append( argv[ 1 ] )
        child = Child( verbs, home, argv[ 1: ], stderr )
        if stdin == subprocess.DEVNULL:    # a verb that only reads: it runs at once and writes to the given file
            child._run()
            stdout.write( child.stdout.read() )
        return child

    def run( argv, **kwargs ):
        """Answer systemctl as a manager that starts and stops."""
        calls.append( " ".join( argv[ 2: ] ) )
        return types.SimpleNamespace( returncode=0, stderr="" )

    client = seat_client.SeatClient( command=( "wrapper", ), popen=popen, run=run, exists=lambda path : False )
    os.umask( 0o002 )    # the VM's umask for the harness: a file it writes is group-writable, and the seat's check refuses that
    home.chmod( 0 )    # as on the VM: the admin user cannot look into the seat's home, so no harness code may
    yield types.SimpleNamespace( home=home, profiles=profiles, client=client, calls=calls, root=root, fleet_verbs=fleet_verbs, verbs=verbs )
    home.chmod( 0o750 )
    os.umask( before )


def seat_ports( vm, spec, ports ):
    """Replace a wired run's session and test ports by the seat account's, as build_ports does."""
    run_dir = driver.run_dir_of( str( vm.root / "data" ), spec )
    ports.session = driver.seat_sessions( spec, "ck_live_" + "k" * 24, "p" * 24, vm.client, run_dir )
    ports.tests   = seat_acceptance.SeatAcceptance( spec[ "server_commit" ], "ck_live_" + "k" * 24, os.path.join( run_dir, "reports" ), vm.client, spec[ "run_id" ], str( vm.root / "trees" ) )
    return ports


def test_a_dry_run_through_main_gives_the_seat_account_its_tree_and_profile_for_the_probes_then_stops_it_and_cleans_up( repo, tmp_path, capsys, vm ):
    with opened( vm.home ): ( vm.home / "stray.txt" ).write_text( "left by a seat" )
    spec = make_spec( repo, arm=arms.ARM_NOTHING )
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        return seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    assert driver.main( argv_of( repo, "--dry-run", arm=arms.ARM_NOTHING ), factory=factory ) == driver.EXIT_DONE
    answers = json.loads( capsys.readouterr().out )
    assert { surface : answers[ surface ] for surface in arms.SURFACES } == { surface : False for surface in arms.SURFACES }
    assert vm.calls[ :2 ] == [ "locked", "put-start" ] and vm.calls.count( "probe" ) == len( arms.SURFACES ) and vm.calls.index( "stop-all" ) > vm.calls.index( "probe" )
    with opened( vm.home ):
        assert ( vm.home / "runs" / "run1" / "tree" / ".git" ).is_dir() and not os.path.exists( vm.profiles / "run1.json" )
        assert not ( vm.home / "stray.txt" ).exists() and ( vm.home / ".claude" / ".credentials.json" ).is_file()
        assert list( ( vm.home / "runs" / "run1" / "left-behind" ).glob( "*/stray.txt" ) )


def test_a_dry_run_that_fails_still_stops_the_seat_account_and_removes_its_profile( repo, tmp_path, vm, monkeypatch ):
    spec  = make_spec( repo, arm=arms.ARM_NOTHING )
    ports = seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    monkeypatch.setattr( arms, "verify_arm", lambda arm, config, session : ( session.probe( config, arms.SURFACE_CHECK_EXISTS ), 1 / 0 ) )
    with pytest.raises( ZeroDivisionError ): driver.dry_run( spec, ports )
    assert "stop-all" in vm.calls and not os.path.exists( vm.profiles / "run1.json" )


def test_run_one_reaches_the_first_slice_with_the_profile_written_once_before_the_probes_and_the_tree_made( repo, tmp_path, vm ):
    spec  = make_spec( repo, arm=arms.ARM_NOTHING )
    ports = seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    seen  = {}
    def first_slice( config, path, handle, remaining ):
        """Stop where the first seat would start, noting what the probes needed."""
        seen[ "profile" ] = os.stat( vm.profiles / "run1.json" ).st_mtime_ns
        raise ReachedFirstSlice()
    ports.session.work = first_slice
    with pytest.raises( ReachedFirstSlice ): harness.run_one( spec, ports )
    assert vm.calls[ :2 ] == [ "locked", "put-start" ] and vm.calls.count( "probe" ) == len( arms.SURFACES ) and vm.calls[ -1 ] != "start"
    with opened( vm.home ): assert ( vm.home / "runs" / "run1" / "tree" ).is_dir()
    assert seen[ "profile" ] == os.stat( vm.profiles / "run1.json" ).st_mtime_ns
    profile = json.loads( ( vm.profiles / "run1.json" ).read_text() )
    assert profile[ "run_tree" ] == f"{vm.home}/runs/run1/tree" and profile[ "seat" ][ "settings_file" ].endswith( "seat-settings.json" )


def test_a_probe_whose_profile_or_tree_was_never_made_is_refused_as_on_the_vm( repo, tmp_path, vm ):
    spec   = make_spec( repo, arm=arms.ARM_NOTHING )
    ports  = seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    config = arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )
    ports.session.probes.bind( "unused", { "url" : "http://127.0.0.1:0" } )
    with pytest.raises( err.HarnessError ) as caught: ports.session.probes.probe( config, arms.SURFACE_CHECK_EXISTS )
    assert caught.value.code == err.SEAT_WRAPPER and "REFUSED" in caught.value.detail
    tree = vm.home / "runs" / "run1" / "tree"
    ports.session.bind( str( tree ), { "url" : "http://127.0.0.1:0" } )
    ports.session.write_profile( config, str( tree ) )    # the tree is not there, and the harness cannot look: the profile is still written
    assert stat.S_IMODE( os.stat( vm.profiles / "run1.json" ).st_mode ) == 0o644    # under umask 0002, which would have made it 0664
    with pytest.raises( err.HarnessError ) as caught: ports.session.probes.probe( config, arms.SURFACE_CHECK_EXISTS )
    assert caught.value.code == err.SEAT_WRAPPER and "cannot be honoured" in caught.value.detail    # the seat side keeps the full check
    with opened( vm.home ): tree.mkdir( parents=True )
    assert ports.session.probes.probe( config, arms.SURFACE_CHECK_EXISTS ) is False


def test_a_profile_whose_read_back_fails_is_not_left_behind_and_one_already_there_is_kept( repo, tmp_path, vm ):
    spec  = make_spec( repo, arm=arms.ARM_NOTHING )
    ports = seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    config = dict( arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] ), model=" " )
    ports.session.bind( "unused", { "url" : "http://127.0.0.1:0" } )
    with pytest.raises( err.HarnessError ) as caught: ports.session.write_profile( config, "unused" )
    assert caught.value.code == err.BAD_SPEC and "model is blank" in caught.value.detail and not os.path.exists( vm.profiles / "run1.json" )
    ( vm.profiles / "run1.json" ).write_text( "someone else's" )
    with pytest.raises( err.HarnessError ): ports.session.write_profile( config, "unused" )
    assert ( vm.profiles / "run1.json" ).read_text() == "someone else's"


def refuse_to_stop( vm, monkeypatch ):
    """Make the seat account's stop-all refuse, as it did on the VM."""
    def refuse( run_id=None ):
        raise err.HarnessError( err.SEAT_WRAPPER, "stop-all answered 1: FileNotFoundError 'atq'" )
    monkeypatch.setattr( vm.client, "stop_all", refuse )


def test_a_refused_stop_says_what_the_arm_proof_gave_and_still_removes_the_profile( repo, tmp_path, vm, monkeypatch ):
    spec  = make_spec( repo, arm=arms.ARM_NOTHING )
    ports = seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    refuse_to_stop( vm, monkeypatch )
    with pytest.raises( err.HarnessError ) as caught: driver.dry_run( spec, ports )
    assert "atq" in caught.value.detail and "the arm proof answered" in caught.value.detail and "check_exists" in caught.value.detail
    assert not os.path.exists( vm.profiles / "run1.json" )


def test_a_refused_stop_after_a_failed_proof_says_how_the_proof_failed( repo, tmp_path, vm, monkeypatch ):
    spec  = make_spec( repo, arm=arms.ARM_NOTHING )
    ports = seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    refuse_to_stop( vm, monkeypatch )
    monkeypatch.setattr( arms, "verify_arm", lambda arm, config, session : 1 / 0 )
    with pytest.raises( err.HarnessError ) as caught: driver.dry_run( spec, ports )
    assert "the arm proof failed with ZeroDivisionError" in caught.value.detail


def test_a_stop_that_is_refused_before_the_proof_ran_says_so( repo, tmp_path, vm, monkeypatch ):
    spec  = make_spec( repo, arm=arms.ARM_NOTHING )
    ports = seat_ports( vm, spec, wire( repo, spec, StubSession(), tmp_path )[ 0 ] )
    refuse_to_stop( vm, monkeypatch )
    monkeypatch.setattr( ports.session, "bind", lambda path, handle : ( _ for _ in () ).throw( KeyboardInterrupt() ) )
    with pytest.raises( err.HarnessError ) as caught: driver.dry_run( spec, ports )
    assert "the arm proof was never reached" in caught.value.detail


SEAT_ID = "11111111-2222-3333-4444-555555555555"


class Crew:
    """The seat account's fleet side: one seat that commits in its tree and is woken once."""

    def __init__( self, vm, run_id, model ):
        """Remember the account's home; the seat's work is done inside it, opened as sudo opens it."""
        self.vm, self.run_id, self.model = vm, run_id, model
        self.tree    = vm.home / "runs" / run_id / "tree"
        self.alive   = False
        self.polls   = 0
        self.readies = 0
        self.woken   = 0
        self.ready_when = set()

    def commit( self, message, body ):
        """Commit one client file on the seat's run branch."""
        with opened( self.vm.home ):
            ( self.tree / "src" / "lupin_app" / "static" ).mkdir( parents=True, exist_ok=True )
            ( self.tree / "src" / "lupin_app" / "static" / "app.js" ).write_text( body )
            for args in ( [ "add", "." ], [ "commit", "-q", "-m", message ] ):
                subprocess.run( [ "git", "-C", str( self.tree ), "-c", "user.name=seat", "-c", "user.email=seat@example.com", *args ], check=True, capture_output=True )

    def start( self, run_id, port, source, sink ):
        """Start the seat: it writes a transcript and a first, unfinished commit."""
        source.read()
        self.alive = True
        with opened( self.vm.home ):
            where = self.vm.home / ".claude" / "projects" / "p"
            where.mkdir( parents=True )
            ( where / f"{SEAT_ID}.jsonl" ).write_text( json.dumps( { "type" : "assistant", "message" : { "model" : self.model } } ) + "\n" )
        self.commit( "work in progress", "one" )
        sink.write( b"fleet-seat-1\n" )

    def seats( self, run_id, source, sink ):
        """List the seat; the polls named in ready_when bring a commit that asks for a test."""
        self.polls += 1
        if self.alive and self.polls in self.ready_when:
            self.readies += 1
            self.commit( f"{fleet_session.READY_WORD} {self.readies}", f"ready {self.readies}" )
        seats = [ { "session_id" : SEAT_ID, "all_ids" : [ SEAT_ID ], "tmux_session" : "fleet-seat-1", "spawned_by" : run_id, "role" : "reviewer", "persona" : "x", "transcript_mtime" : float( self.polls ) } ] if self.alive else []
        sink.write( json.dumps( { "seats" : seats, "claude_processes" : len( seats ) } ).encode() )

    def wake( self, run_id, session_id, port, source, sink ):
        """Note the wake-up; a wake for the final review is answered with a commit."""
        self.woken += 1
        if fleet_session.FINAL_REVIEW.encode() in source.read(): self.ready_when.add( self.polls + 1 )

    def dismiss( self, run_id, session_id, source, sink ):
        """End the seat."""
        self.alive = False


def test_one_whole_short_run_through_the_seat_account_never_has_the_harness_look_into_its_closed_home( world, tmp_path, vm, monkeypatch ):
    spec   = run_spec()
    model  = arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )[ "model" ]
    crew   = Crew( vm, "pair01-a", model )
    crew.ready_when = { 2, 5 }
    vm.fleet_verbs.update( { "start" : ( crew.start, 2 ), "seats" : ( crew.seats, 1 ), "wake" : ( crew.wake, 3 ), "dismiss" : ( crew.dismiss, 2 ) } )
    reports = []

    def pytest_says( argv, **kwargs ):
        """Stand in for the acceptance tests: the first report has a failure, every later one passes."""
        reports.append( 1 )
        cases = "".join( f'<testcase classname="{test_id.split( "::" )[ 0 ][ :-3 ].replace( "/", "." )}" name="{test_id.split( "::" )[ 1 ]}">{"<failure/>" if len( reports ) == 1 and index == 0 else ""}</testcase>' for index, test_id in enumerate( TEST_IDS ) )
        out = [ word for word in argv if word.startswith( "--junitxml=" ) ][ 0 ].split( "=", 1 )[ 1 ]
        open( out, "w" ).write( f"<testsuites><testsuite>{cases}</testsuite></testsuites>" )
        return types.SimpleNamespace( returncode=1 if len( reports ) == 1 else 0 )

    def npm( argv, cwd, env, output=None ):
        """Stand in for npm: a build writes one client file."""
        if "build" in argv: open( os.path.join( cwd, "src/lupin_app/static/built.js" ), "w" ).write( "b" )
        return 0

    vm.verbs[ "test" ]  = ( functools.partial( seat_wrapper.test, run=pytest_says, root=world[ "trees" ] ), 3 )
    vm.verbs[ "build" ] = ( functools.partial( seat_wrapper.build, step=npm, end=lambda : None, root=world[ "trees" ] ), 2 )
    ports = Ports( per_slice=1 )
    made  = ports.worktree.create
    def create( *args ):
        """Hand the run the harness's real tree, as the worktree port does."""
        path = made( *args )
        ports.worktree.made[ str( world[ "harness" ] ) ] = ports.worktree.made[ path ]
        return str( world[ "harness" ] )
    ports.worktree.create = create
    class Server( StubServer ):
        def start( self, run_id, path ):
            """Give the run server a port, as the real one has."""
            return dict( super().start( run_id, path ), url="http://127.0.0.1:18267" )
    ports.server  = Server()
    run_dir       = str( vm.root / "data" / "run" )
    ports.session = driver.seat_sessions( spec, "ck_live_" + "k" * 24, "p" * 24, vm.client, run_dir )
    clock         = itertools.count( 0, 60 )
    ports.session.clock, ports.session.sleep = lambda : float( next( clock ) ), lambda seconds : None
    ports.tests   = seat_acceptance.SeatAcceptance( world[ "frozen" ], "the-key", str( world[ "reports" ] ), vm.client, "pair01-a", str( world[ "trees" ] ) )
    result = harness.run_one( spec, ports )
    assert ( result[ "stop" ], result[ "passing_tests" ] ) == ( harness.STOP_ALL_PASS, 4 )
    assert crew.woken == 2 and crew.readies == 3 and not crew.alive                    # the second wake asks for the final review
    assert vm.calls[ :2 ] == [ "locked", "put-start" ] and "stop-all" in vm.calls and vm.calls.index( "stop-all" ) < len( vm.calls ) - 1
    assert { "commits", "build", "test", "seats", "wake", "dismiss", "transcript" } <= set( vm.calls )
