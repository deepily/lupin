"""
Unit tests of the driver, with the real ports wired to simulators.

The worktree is cut in a real git repository.
The server port runs over the docker and database simulators of the server tests.
The acceptance port reads a junit report that a stub client's progress decides.
The session is a stub that gains one passing test per slice.
So the stop conditions, the per-run database and the tamper check are shown through the real ports.
"""
import datetime
import json
import os
import runpy
import signal
import stat
import subprocess
import sys
import types

import pytest

from cosa.agents.answer_sheet import freeze as freeze_points
from lupin_mcp.reuse_harness import acceptance
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import driver
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import freeze
from lupin_mcp.reuse_harness import log
from lupin_mcp.reuse_harness import measure
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import server
from lupin_mcp.reuse_harness import seat_fleet
from lupin_mcp.reuse_harness import seat_fleet_client
from lupin_mcp.reuse_harness import session
from lupin_mcp.reuse_harness import sheet_config
from lupin_mcp.reuse_harness import start_tree
from lupin_mcp.reuse_harness import worktree
from tests.unit.test_reuse_harness_server import Clock, Databases, Docker
from tests.unit.test_reuse_harness_session import FAKE_CLAUDE
from tests.unit.test_reuse_harness_worktree import host_files

TEST_FILE = harness.SCORED_FILES[ 0 ]
FEATURES  = "| F01 | a |\n"
COMPOSE   = "services:\n  other:\n    image: nope\n  lupin-rest-test:\n    image: lupin:9.9.9-test\n"


def git_in( root, *args ):
    """Run git in a test repository and return its output."""
    return subprocess.run( [ "git", "-C", str( root ), "-c", "user.name=t", "-c", "user.email=t@example.com", *args ], check=True, capture_output=True, text=True ).stdout.strip()


@pytest.fixture( autouse=True )
def lookup_settings( monkeypatch ):
    """Give the generated MCP config the two variables it needs."""
    monkeypatch.setenv( "LUPIN_REUSE_JEV_PACK_SIZE", "50" )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_TOKEN_CEILING", "1000" )


@pytest.fixture
def repo( tmp_path ):
    """Build a repository of a frozen test, a server file, an old client and the skill."""
    root = tmp_path / "repo"
    root.mkdir()
    git_in( root, "init", "-q", "-b", "main" )
    files = { TEST_FILE : 'import pytest\n\n@pytest.mark.feature( "F01" )\ndef test_a():\n    pass\n\n@pytest.mark.feature( "F01" )\ndef test_b():\n    pass\n',
              "src/cosa/server.py" : "x = 1\n", f"{worktree.CLIENT_ROOT}/old.html" : "old", f"{arms.SKILL_PATH}/SKILL.md" : "skill", freeze.FEATURE_LIST : FEATURES, "docker-compose.yml" : COMPOSE,
              **host_files() }
    files[ freeze.INI_FILE ] += "legacy notifications redirect enabled = False\n"
    for relative, text in files.items():
        ( root / relative ).parent.mkdir( parents=True, exist_ok=True )
        ( root / relative ).write_text( text )
    git_in( root, "add", "." )
    git_in( root, "commit", "-q", "-m", "frozen" )
    return { "root" : root, "commit" : git_in( root, "rev-parse", "HEAD" ), "data" : tmp_path / "data" }


class Ok:
    """A provisioner that always reports ready."""

    def __call__( self, path ):
        """Answer ready."""
        return { "status" : "ok", "detail" : "" }


class StubSession:
    """A session whose client gains a passing test per slice, and that can tamper with the tests."""

    def __init__( self, ceiling=99, tamper=False ):
        """Choose the ceiling and whether the first slice edits the frozen test file."""
        self.ceiling, self.tamper, self.progress, self.bound, self.clock = ceiling, tamper, 0, None, None

    def bind( self, path, handle ):
        """Remember the tree and server."""
        self.bound = ( path, handle )

    def probe( self, config, surface ):
        """Answer a call unless a deny rule names the surface."""
        return arms.DENY_RULES[ surface ] not in config[ "deny_rules" ]

    def work( self, config, path, handle, remaining_hours ):
        """Gain one passing test in one hour of the clock; optionally edit a frozen test."""
        if self.tamper: open( os.path.join( path, TEST_FILE ), "a" ).write( "\n# edited by the run\n" )
        self.progress      = min( self.progress + 1, self.ceiling )
        self.clock.moment += datetime.timedelta( hours=1 )
        return { "seat_hours" : 1.0, "finished" : False, "seats" : 1 }

    def close( self ):
        """Dismiss nothing: the stand-in starts no seat."""


class StubMeter:
    """A meter that reports fixed figures."""

    def read( self ):
        """Report 5 CPU seconds and a 2000 byte largest process."""
        return { "cpu_seconds" : 5.0, "peak_rss_bytes" : 2000 }


class StubClock:
    """A clock that starts on a Monday and moves only when a stub slice moves it."""

    zone = "America/New_York"

    def __init__( self ):
        """Start at noon UTC on a Monday."""
        self.moment = datetime.datetime( 2026, 11, 2, 12, 0, tzinfo=datetime.timezone.utc )

    def now( self ):
        """Return the moment."""
        return self.moment


class ScoredAsBuilt:
    """A test port with no final run: it adds the build verdict the scorer reads."""

    def __init__( self, inner ):
        """Wrap the harness's own acceptance port."""
        self.inner = inner

    def run( self, handle, path, test_ids ):
        """Run the wrapped port and say the client built."""
        return { **self.inner.run( handle, path, test_ids ), "client_builds" : True }


def wire( repo, spec, session_stub, tmp_path ):
    """Wire the real ports over simulators; the junit report follows the stub client's progress."""
    docker    = Docker()
    databases = Databases()
    clock     = Clock()
    run_dir   = driver.run_dir_of( str( repo[ "data" ] ), spec )
    os.makedirs( os.path.join( run_dir, "reports" ) )

    def runner( argv, env=None, cwd=None, timeout=None ):
        """Write a report with as many passing tests as the stub client has gained."""
        if "pytest" in argv:
            cases = "".join( f'<testcase classname="{TEST_FILE[ :-len( ".py" ) ].replace( "/", "." )}" name="{name}">{"" if index < session_stub.progress else "<failure/>"}</testcase>' for index, name in enumerate( [ "test_a", "test_b" ] ) )
            open( [ word for word in argv if word.startswith( "--junitxml=" ) ][ 0 ].split( "=", 1 )[ 1 ], "w" ).write( f"<testsuites><testsuite>{cases}</testsuite></testsuites>" )
            return 1, ""
        return 0, ""

    ports = types.SimpleNamespace(
        worktree = worktree.Worktrees( str( repo[ "root" ] ), venv=Ok(), artifacts=Ok() ),
        server   = server.Servers( databases, "lupin:img", "ck_live_key", runner=docker, environ={ "JWT_SECRET_KEY" : "s" }, login=lambda: ( "u", "p" ), port_free=lambda port: True,
                                   health=lambda url: True, sleep=clock.sleep, clock=clock ),
        session  = session_stub,
        boot_tests = acceptance.Acceptance( repo[ "commit" ], "ck_live_key", os.path.join( run_dir, "reports" ), runner=runner, environ={},
                                            removed=arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )[ "remove_paths" ] ),
        meter    = StubMeter(),
        clock    = StubClock(),
        log      = log.RunLog( run_dir ) )
    ports.tests = ScoredAsBuilt( ports.boot_tests )
    if isinstance( session_stub, StubSession ): session_stub.clock = ports.clock
    return ports, docker, databases, run_dir


def make_spec( repo, arm=arms.ARM_WITH, run_id="run1", cap=10 ):
    """Build a run spec over the frozen test ids."""
    return { "run_id" : run_id, "arm" : arm, "model_id" : "stub-opus-a", "server_commit" : repo[ "commit" ], "cap_working_days" : cap, "test_ids" : [ f"{TEST_FILE}::test_a", f"{TEST_FILE}::test_b" ] }


def test_a_run_ends_at_the_first_verdict_where_every_test_passes_and_leaves_nothing_running( repo, tmp_path ):
    spec = make_spec( repo )
    ports, docker, databases, run_dir = wire( repo, spec, StubSession(), tmp_path )
    result = driver.execute( spec, ports, run_dir )
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "pass_rate" ], result[ "seat_hours" ] ) == ( harness.STOP_ALL_PASS, 2, 1.0, 2.0 )
    assert docker.containers == set() and databases.dbs == {} and docker.verbs().count( "run" ) == 1
    assert json.load( open( os.path.join( run_dir, driver.RESULT_FILE ) ) ) == result


def test_a_run_whose_client_stalls_stops_at_the_cap_and_is_scored_as_it_stands( repo, tmp_path ):
    spec = make_spec( repo, cap=3 / 24 )
    ports, docker, databases, run_dir = wire( repo, spec, StubSession( ceiling=1 ), tmp_path )
    result = driver.execute( spec, ports, run_dir )
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "pass_rate" ], result[ "seat_hours" ] ) == ( harness.STOP_CAP, 1, 0.5, 3.0 )
    assert docker.containers == set() and databases.dbs == {}


def test_each_run_gets_its_own_database_and_container_and_a_second_run_starts_clean( repo, tmp_path ):
    first_spec  = make_spec( repo, run_id="run1" )
    second_spec = make_spec( repo, run_id="run2" )
    ports, docker, databases, run_dir = wire( repo, first_spec, StubSession(), tmp_path )
    driver.execute( first_spec, ports, run_dir )
    second_ports, _, _, second_dir = wire( repo, second_spec, StubSession(), tmp_path )
    second_ports.server.databases, second_ports.server.runner = databases, docker
    driver.execute( second_spec, second_ports, second_dir )
    created = [ entry[ 1 ] for entry in databases.history if entry[ 0 ] == "create" ]
    assert created == [ harness.db_name( "run1" ), harness.db_name( "run2" ) ] and len( set( created ) ) == 2
    assert [ entry[ 1 ] for entry in databases.history if entry[ 0 ] == "provision" ] == created and databases.dbs == {}


def test_the_sender_key_is_seeded_into_the_runs_database_after_it_is_found_clean( repo, tmp_path ):
    spec = make_spec( repo )
    ports, _, databases, run_dir = wire( repo, spec, StubSession(), tmp_path )
    driver.execute( spec, ports, run_dir )
    kinds = [ entry[ 0 ] for entry in databases.history ]
    assert kinds.index( "create" ) < kinds.index( "provision" ) < kinds.index( "drop" ) and ( "provision", harness.db_name( "run1" ), "ck_live_key" ) in databases.history


def test_a_run_that_edits_the_frozen_tests_is_refused_stops_its_server_and_writes_no_result( repo, tmp_path ):
    spec = make_spec( repo )
    ports, docker, databases, run_dir = wire( repo, spec, StubSession( tamper=True ), tmp_path )
    with pytest.raises( err.HarnessError ) as caught: driver.execute( spec, ports, run_dir )
    assert caught.value.code == err.TESTS_TAMPERED
    assert docker.containers == set() and databases.dbs == {} and not os.path.exists( os.path.join( run_dir, driver.RESULT_FILE ) )


def test_the_run_folder_is_named_by_the_arms_blind_label_and_no_log_line_names_the_arm( repo, tmp_path ):
    for arm in arms.FIRST_PAIR:
        spec = make_spec( repo, arm=arm, run_id=f"pair-{arms.FIRST_PAIR.index( arm )}" )
        ports, _, _, run_dir = wire( repo, spec, StubSession(), tmp_path )
        driver.execute( spec, ports, run_dir )
        assert os.path.basename( os.path.dirname( run_dir ) ) == arms.ARM_LABELS[ arm ]
        records = [ json.loads( line ) for line in open( os.path.join( run_dir, log.LOG_FILE ) ) ]
        assert all( "arm" not in record and record[ "arm_label" ] == arms.ARM_LABELS[ arm ] for record in records ) and records[ -1 ][ "event" ] == "stop"


def test_a_second_result_in_the_same_folder_is_refused_after_the_run_has_finished( repo, tmp_path ):
    spec = make_spec( repo )
    ports, _, _, run_dir = wire( repo, spec, StubSession(), tmp_path )
    driver.execute( spec, ports, run_dir )
    again = make_spec( repo, run_id="run1b" )
    other_ports = wire( repo, again, StubSession(), tmp_path )[ 0 ]
    with pytest.raises( FileExistsError ): driver.execute( again, other_ports, run_dir )


def real_sessions( tmp_path, leaky=False ):
    """Return Sessions over a fake CLI subprocess; a leaky one ignores deny rules."""
    path = tmp_path / ( "claude-leaky" if leaky else "claude" )
    text = FAKE_CLAUDE.format( python=sys.executable )
    if leaky: text = text.replace( 'denied = argv[ argv.index( "--disallowedTools" ) + 1 ].split( "," ) if "--disallowedTools" in argv else []', "denied = []" )
    path.write_text( text )
    path.chmod( path.stat().st_mode | stat.S_IXUSR )
    return session.Sessions( "k", claude=str( path ), environ=dict( os.environ ) )


@pytest.mark.parametrize( "arm", arms.FIRST_PAIR )
def test_a_dry_run_of_each_arm_proves_the_switch_with_no_server_and_removes_its_tree( repo, tmp_path, arm ):
    spec = make_spec( repo, arm=arm )
    ports, docker, databases, _ = wire( repo, spec, real_sessions( tmp_path ), tmp_path )
    answers = driver.dry_run( spec, ports )
    assert answers == { surface : arm == arms.ARM_WITH for surface in arms.SURFACES }
    assert docker.calls == [] and databases.history == [] and os.path.exists( os.path.join( str( repo[ "root" ] ), worktree.BASE_DIR, "run1" ) ) is False


def test_a_dry_run_of_the_arm_without_the_tools_fails_loudly_on_a_leaky_cli_and_still_removes_its_tree( repo, tmp_path ):
    spec = make_spec( repo, arm=arms.ARM_WITHOUT )
    ports, _, _, _ = wire( repo, spec, real_sessions( tmp_path, leaky=True ), tmp_path )
    with pytest.raises( err.HarnessError ) as caught: driver.dry_run( spec, ports )
    assert caught.value.code == err.SURFACE_REACHABLE
    assert os.path.exists( os.path.join( str( repo[ "root" ] ), worktree.BASE_DIR, "run1" ) ) is False


def test_a_dry_run_refuses_a_bad_spec_before_cutting_a_tree( repo, tmp_path ):
    spec = make_spec( repo )
    ports, _, _, _ = wire( repo, spec, StubSession(), tmp_path )
    spec[ "cap_working_days" ] = 0
    with pytest.raises( err.HarnessError ) as caught: driver.dry_run( spec, ports )
    assert caught.value.code == err.BAD_SPEC and os.path.exists( os.path.join( str( repo[ "root" ] ), worktree.BASE_DIR ) ) is False


def test_image_of_reads_the_test_servers_image_and_refuses_a_file_without_one():
    assert driver.image_of( COMPOSE ) == "lupin:9.9.9-test"
    for text in ( "services: {}\n", "services:\n  lupin-rest-test:\n    build: .\n", "x: 1\n" ):
        with pytest.raises( err.HarnessError ) as caught: driver.image_of( text )
        assert caught.value.code == err.BAD_SPEC


def test_make_key_has_the_servers_key_format_and_is_new_each_time():
    first, second = driver.make_key(), driver.make_key()
    assert first.startswith( "ck_live_" ) and len( first ) >= 64 and first != second


def test_build_ports_shares_one_key_makes_the_run_folder_and_starts_nothing( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    spec  = make_spec( repo )
    ports = driver.build_ports( spec, str( repo[ "root" ] ), str( repo[ "data" ] ), "lupin:img", mcp_config="/cfg/mcp.json", environ={ "PATH" : "/bin" }, zone="America/New_York", local_seats=True )
    assert ports.server.sender_key == ports.tests.notify_api_key == ports.session.probes.notify_api_key and ports.server.sender_password is None and ports.server.sender_key.startswith( "ck_live_" )
    assert ports.session.probes.mcp_config == "/cfg/mcp.json" and ports.server.environ[ "JWT_SECRET_KEY" ] and ports.server.image == "lupin:img"
    run_dir = driver.run_dir_of( str( repo[ "data" ] ), spec )
    assert os.path.isdir( os.path.join( run_dir, "reports" ) ) and ports.tests.commit == repo[ "commit" ]


def test_build_ports_drives_real_fleet_seats_with_the_profile_outside_every_tree( repo, monkeypatch ):
    """
    Every arm's seats are real fleet seats (Rick's ruling of 12 December, section 13.2).

    The profile is written only when the first seat starts.
    """
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    spec  = make_spec( repo )
    ports = driver.build_ports( spec, str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "PATH" : "/bin" }, zone="America/New_York", local_seats=True )
    run_dir = driver.run_dir_of( str( repo[ "data" ] ), spec )
    assert isinstance( ports.session, session.FleetSessions ) and isinstance( ports.session.probes, session.Sessions )
    assert ports.session.run_id == spec[ "run_id" ] and ports.session.brief == session.BRIEFS[ spec[ "arm" ] ]
    assert ports.session.profile_path == os.path.join( run_dir, driver.PROFILE_FILE ) and not os.path.exists( ports.session.profile_path )
    assert ports.session.fleet.script_path == os.path.join( str( repo[ "root" ] ), driver.LAUNCHER )


def test_build_ports_keeps_a_jwt_secret_the_environment_already_has( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    ports = driver.build_ports( make_spec( repo ), str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "JWT_SECRET_KEY" : "mine" }, zone="America/New_York" )
    assert ports.server.environ[ "JWT_SECRET_KEY" ] == "mine"


def test_build_ports_reads_the_process_environment_by_default( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    monkeypatch.setenv( "JWT_SECRET_KEY", "from-process" )
    assert driver.build_ports( make_spec( repo ), str( repo[ "root" ] ), str( repo[ "data" ] ), "i", zone="America/New_York" ).server.environ[ "JWT_SECRET_KEY" ] == "from-process"


def reds_of( repo ):
    """Write an empty list of start reds measured at the repository's commit and return its path."""
    path = repo[ "data" ].parent / "start-reds.json"
    path.write_text( json.dumps( { "frozen_sha" : repo[ "commit" ], "ids" : [ f"{TEST_FILE}::test_gone" ] } ) )
    return str( path )


def argv_of( repo, *extra, arm=arms.ARM_EVERYTHING, sha=None ):
    """Return the command line of one driver call."""
    return [ "--repo-root", str( repo[ "root" ] ), "--data-root", str( repo[ "data" ] ), "--run-id", "run1", "--arm", arm, "--model-id", "stub-opus-a",
             "--frozen-sha", sha or repo[ "commit" ], "--cap-working-days", "5", "--start-reds", reds_of( repo ), *extra ]


def test_main_dry_run_prints_the_answers_per_surface_and_exits_zero( repo, tmp_path, capsys ):
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        assert image == "lupin:9.9.9-test" and spec[ "server_commit" ] == repo[ "commit" ] and spec[ "test_ids" ] == [ f"{TEST_FILE}::test_a", f"{TEST_FILE}::test_b" ]
        return wire( repo, spec, real_sessions( tmp_path ), tmp_path )[ 0 ]
    assert driver.main( argv_of( repo, "--dry-run", arm=arms.ARM_NOTHING ), factory=factory ) == driver.EXIT_DONE
    assert json.loads( capsys.readouterr().out ) == { **{ surface : False for surface in arms.SURFACES }, "metadata_server_reachable" : None }


def test_a_scored_run_needs_main_but_a_pilot_and_a_dry_run_need_only_the_clones_own_head( repo, tmp_path, capsys ):
    git_in( repo[ "root" ], "branch", "-m", "main", "trunk" )
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        return wire( repo, spec, StubSession(), tmp_path )[ 0 ]
    assert driver.main( argv_of( repo ), factory=factory ) == driver.EXIT_REFUSED
    refused = capsys.readouterr().out
    assert refused.startswith( f"REFUSED {err.NOT_FROZEN}" ) or err.NOT_FROZEN in refused
    assert "this clone has no main" in refused and "Traceback" not in refused
    pilot = [ a for a in argv_of( repo, "--pilot" ) if a not in ( "--cap-working-days", "5" ) ]
    assert driver.main( pilot, factory=factory ) == driver.EXIT_DONE
    capsys.readouterr()
    dry = argv_of( repo, "--dry-run", arm=arms.ARM_NOTHING )
    dry[ dry.index( "run1" ) ] = "run2"
    assert driver.main( dry, factory=factory ) == driver.EXIT_DONE


def test_main_runs_an_arm_and_prints_its_result( repo, tmp_path, capsys ):
    seen = {}
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        seen[ "cap" ] = spec[ "cap_working_days" ]
        return wire( repo, spec, StubSession(), tmp_path )[ 0 ]
    assert driver.main( argv_of( repo ), factory=factory ) == driver.EXIT_DONE
    result = json.loads( capsys.readouterr().out )
    assert ( result[ "stop" ], result[ "pilot" ], seen[ "cap" ] ) == ( harness.STOP_ALL_PASS, False, 5.0 )


def test_main_refuses_a_run_without_the_list_of_start_reds_before_anything_is_made( repo, capsys ):
    argv = argv_of( repo )
    del argv[ argv.index( "--start-reds" ):argv.index( "--start-reds" ) + 2 ]
    assert driver.main( argv, factory=None ) == driver.EXIT_REFUSED
    assert capsys.readouterr().out.startswith( f"REFUSED {err.NO_START_REDS}" )


def test_main_writes_the_listed_tests_into_the_runs_tree( repo, tmp_path ):
    seen = {}
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        ports = wire( repo, spec, StubSession(), tmp_path )[ 0 ]
        create = ports.worktree.create
        def created( *args ):
            seen[ "path" ] = create( *args )
            return seen[ "path" ]
        ports.worktree.create = created
        return ports
    assert driver.main( argv_of( repo ), factory=factory ) == driver.EXIT_DONE
    assert open( os.path.join( seen[ "path" ], start_tree.DESELECTED_FILE ) ).read() == f"{TEST_FILE}::test_gone\n"


def test_main_turns_a_refusal_into_exit_code_two_and_prints_its_code( repo, capsys ):
    assert driver.main( argv_of( repo, sha="0" * 40 ), factory=None ) == driver.EXIT_REFUSED
    assert capsys.readouterr().out.startswith( f"REFUSED {err.NOT_FROZEN}" )


def test_main_passes_the_mcp_config_and_environment_to_the_factory( repo, tmp_path ):
    seen = {}
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        seen.update( mcp_config=mcp_config, environ=environ )
        return wire( repo, spec, real_sessions( tmp_path ), tmp_path )[ 0 ]
    driver.main( argv_of( repo, "--dry-run", "--mcp-config", "/cfg/m.json" ), factory=factory, environ={ "A" : "1" } )
    assert seen == { "mcp_config" : "/cfg/m.json", "environ" : { "A" : "1" } }


@pytest.mark.parametrize( "arm", arms.FIRST_PAIR )
def test_main_writes_the_mcp_config_in_the_data_root_when_none_is_given_whichever_the_arm( repo, tmp_path, arm ):
    seen = {}
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        seen.update( path=mcp_config )
        return wire( repo, spec, real_sessions( tmp_path ), tmp_path )[ 0 ]
    driver.main( argv_of( repo, "--dry-run", arm=arm ), factory=factory )
    assert seen[ "path" ] == str( repo[ "data" ] / "mcp.json" )
    with open( seen[ "path" ], encoding="utf-8" ) as f: assert list( json.load( f )[ "mcpServers" ] ) == [ "cosa-voice" ]


@pytest.mark.parametrize( "extra", [ (), ( "--dry-run", ) ], ids=[ "run", "dry-run" ] )
def test_main_keeps_a_hold_file_from_before_the_ports_until_the_run_ends( repo, tmp_path, extra ):
    folder, seen = tmp_path / "HOLD.d", []
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        seen.append( os.listdir( folder ) )
        return wire( repo, spec, StubSession(), tmp_path )[ 0 ]
    driver.main( argv_of( repo, "--hold-dir", str( folder ), *extra ), factory=factory )
    assert seen == [ [ "run1" ] ] and os.listdir( folder ) == []


def test_main_refuses_a_run_whose_hold_file_cannot_be_written_before_anything_is_built( repo, tmp_path, capsys ):
    ( tmp_path / "taken" ).write_text( "" )
    assert driver.main( argv_of( repo, "--hold-dir", str( tmp_path / "taken" ) ), factory=None ) == driver.EXIT_REFUSED
    assert capsys.readouterr().out.startswith( f"REFUSED {err.HOLD_FAILED}" )


def test_main_removes_the_hold_file_of_a_run_that_is_refused_while_it_holds( repo, tmp_path ):
    def factory( *given ): raise err.HarnessError( err.DB_UNAVAILABLE, "no login" )
    assert driver.main( argv_of( repo, "--hold-dir", str( tmp_path / "HOLD.d" ) ), factory=factory ) == driver.EXIT_REFUSED
    assert os.listdir( tmp_path / "HOLD.d" ) == []


@pytest.mark.parametrize( "number", [ signal.SIGINT, signal.SIGTERM ] )
def test_a_stopped_run_cleans_up_exits_three_and_keeps_its_hold_file_for_the_cleanup_step( repo, tmp_path, capsys, number ):
    folder, seen, before = tmp_path / "HOLD.d", {}, signal.getsignal( number )
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        ports, *_ = wire( repo, spec, StubSession(), tmp_path )
        def work( *given ): os.kill( os.getpid(), number )
        stop = ports.server.stop
        def stopped( handle ):
            os.kill( os.getpid(), number )    # a second signal while the run is cleaning up
            stop( handle )
            seen[ "server_stopped" ] = True
        ports.session.work, ports.server.stop = work, stopped
        return ports
    assert driver.main( argv_of( repo, "--hold-dir", str( folder ), "--keep-hold-on-failure" ), factory=factory ) == driver.EXIT_STOPPED
    assert capsys.readouterr().out == f"STOPPED by {number.name}\n"
    assert seen == { "server_stopped" : True } and os.listdir( folder ) == [ "run1" ]
    assert signal.getsignal( number ) is before


def test_the_module_entry_point_exits_with_the_drivers_code( monkeypatch ):
    monkeypatch.setattr( sys, "argv", [ "reuse_harness" ] )
    monkeypatch.setattr( driver, "main", lambda argv: 7 )
    with pytest.raises( SystemExit ) as caught: runpy.run_module( "lupin_mcp.reuse_harness", run_name="__main__" )
    assert caught.value.code == 7


def test_the_exit_codes_are_the_literals_a_caller_scripts_against():
    assert ( driver.EXIT_DONE, driver.EXIT_REFUSED ) == ( 0, 2 ) and driver.EXIT_DONE != driver.EXIT_REFUSED


@pytest.mark.parametrize( "arm, removed", [ ( arm, tuple( arms.start_of( arm )[ "remove_paths" ] ) ) for arm in arms.FIRST_PAIR ] )
def test_build_ports_tells_the_test_port_which_paths_the_arm_removed( repo, monkeypatch, arm, removed ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    ports = driver.build_ports( make_spec( repo, arm=arm ), str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "JWT_SECRET_KEY" : "k" }, zone="America/New_York" )
    assert ports.tests.removed == removed


def pilot_argv( repo, *extra ):
    """Return the command line of a pilot: --pilot in place of --cap-working-days."""
    return [ "--repo-root", str( repo[ "root" ] ), "--data-root", str( repo[ "data" ] ), "--run-id", "run1", "--arm", arms.ARM_EVERYTHING, "--model-id", "stub-opus-a",
             "--frozen-sha", repo[ "commit" ], "--start-reds", reds_of( repo ), *extra ]


def test_parse_reads_a_pilot_as_no_cap_and_a_scored_run_as_its_cap( repo ):
    assert driver.parse( pilot_argv( repo, "--pilot" ) ).pilot is True
    assert driver.parse( pilot_argv( repo, "--pilot" ) ).cap_working_days is None
    scored = driver.parse( pilot_argv( repo, "--cap-working-days", "7.5" ) )
    assert ( scored.pilot, scored.cap_working_days ) == ( False, 7.5 )


@pytest.mark.parametrize( "extra", [ [], [ "--pilot", "--cap-working-days", "5" ] ] )
def test_parse_needs_exactly_one_of_the_pilot_flag_and_a_cap( repo, extra, capsys ):
    with pytest.raises( SystemExit ): driver.parse( pilot_argv( repo, *extra ) )
    assert "--pilot" in capsys.readouterr().err


def test_main_runs_a_pilot_with_no_cap_and_prints_a_result_that_says_so( repo, tmp_path, capsys ):
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        assert spec[ "cap_working_days" ] is None
        return wire( repo, spec, StubSession(), tmp_path )[ 0 ]
    assert driver.main( pilot_argv( repo, "--pilot" ), factory=factory ) == driver.EXIT_DONE
    result = json.loads( capsys.readouterr().out )
    assert ( result[ "stop" ], result[ "pilot" ], result[ "cpu_seconds" ], result[ "peak_rss_bytes" ], result[ "peak_seats" ] ) == ( harness.STOP_ALL_PASS, True, 5.0, 2000, 1 )
    assert result[ "server_peak_rss_bytes" ] == int( 12.5 * 1024 ** 2 )


def test_result_json_holds_the_measurements_the_cap_report_reads( repo, tmp_path ):
    spec = make_spec( repo, cap=None )
    ports, _, _, run_dir = wire( repo, spec, StubSession(), tmp_path )
    driver.execute( spec, ports, run_dir )
    saved = json.load( open( os.path.join( run_dir, driver.RESULT_FILE ) ) )
    assert { "working_days", "wall_hours", "cpu_seconds", "peak_rss_bytes", "server_peak_rss_bytes", "server_peak_cpu_percent", "peak_seats", "pilot", "time_to_all_pass_working_days" } <= set( saved )


def test_build_ports_hands_the_run_a_real_meter_and_clock( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    ports = driver.build_ports( make_spec( repo, run_id="run9" ), str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "JWT_SECRET_KEY" : "k" }, zone="Asia/Tokyo" )
    assert isinstance( ports.meter, measure.Meter ) and isinstance( ports.clock, measure.Clock ) and ports.clock.zone == "Asia/Tokyo"


def test_build_ports_reads_the_clocks_zone_from_the_app_timezone_key_when_none_is_given( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    monkeypatch.setattr( driver.app_timezone, "process_config_mgr", lambda started: "the-config" )
    monkeypatch.setattr( driver.app_timezone, "get_app_timezone", lambda config_mgr: f"zone-from-{config_mgr}" )
    ports = driver.build_ports( make_spec( repo, run_id="run8" ), str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "JWT_SECRET_KEY" : "k" } )
    assert ports.clock.zone == "zone-from-the-config"


STAMPED = "a1" * 20


def sheet_file( tmp_path, repo, **over ):
    """Cut a freeze point in the repo's default sheet folder and write a config naming it."""
    folder = repo[ "root" ].parent / "answer-sheet"
    folder.mkdir( parents=True, exist_ok=True )
    name = freeze_points.cut( str( folder ), { "model" : "j" }, "2026-12-16T00:00:00+00:00" )[ "name" ]
    path = tmp_path / "sheet-config.json"
    path.write_text( json.dumps( { "freeze" : name, "learning" : True, "judge_model" : "j", **over } ) )
    return str( path )


def test_main_records_the_workflow_commit_of_each_verdict_in_the_log_and_the_result( repo, tmp_path, capsys ):
    stamp = tmp_path / "docs.source-ref"
    stamp.write_text( f"{STAMPED} 2026-12-16T00:00:00Z push-repo\n" )
    made = {}
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        made[ "ports" ] = wire( repo, spec, StubSession(), tmp_path )
        return made[ "ports" ][ 0 ]
    assert driver.main( argv_of( repo, "--workflow-stamp", str( stamp ) ), factory=factory ) == driver.EXIT_DONE
    assert json.loads( capsys.readouterr().out )[ "workflow_sha" ] == STAMPED
    records = [ json.loads( line ) for line in open( os.path.join( made[ "ports" ][ 3 ], log.LOG_FILE ) ) ]
    stamped = [ record for record in records if record[ "event" ] in ( "verdict", "stop" ) ]
    assert stamped and all( record[ "workflow_sha" ] == STAMPED for record in stamped )


def test_main_gives_the_factory_the_answer_sheet_of_the_run( repo, tmp_path ):
    seen = {}
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        seen.update( spec[ "answer_sheet" ] )
        return wire( repo, spec, StubSession(), tmp_path )[ 0 ]
    assert driver.main( argv_of( repo, "--sheet-config", sheet_file( tmp_path, repo ) ), factory=factory ) == driver.EXIT_DONE
    assert seen == { "folder" : str( repo[ "root" ].parent / "answer-sheet" ), "judge_model" : "j", "mode" : "cumulative",
                     "freeze" : "F1", "learning" : True, "arm" : arms.ARM_LABELS[ arms.ARM_EVERYTHING ], "phase" : "end-to-end" }


@pytest.mark.parametrize( "flag, text", [ ( "--workflow-stamp", "unknown\n" ), ( "--workflow-stamp", None ), ( "--sheet-config", "{}" ) ] )
def test_main_refuses_a_stamp_or_a_sheet_config_it_cannot_use_before_anything_is_made( repo, tmp_path, capsys, flag, text ):
    path = tmp_path / "given"
    if text is not None: path.write_text( text )
    assert driver.main( argv_of( repo, flag, str( path ) ), factory=None ) == driver.EXIT_REFUSED
    assert capsys.readouterr().out.startswith( f"REFUSED {err.BAD_SPEC}" )


def test_build_ports_gives_the_fleet_port_the_specs_answer_sheet( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    spec  = dict( make_spec( repo ), answer_sheet={ "freeze" : "F1" } )
    ports = driver.build_ports( spec, str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "PATH" : "/bin" }, zone="America/New_York" )
    assert ports.session.answer_sheet == { "freeze" : "F1" }


def test_main_takes_the_freeze_point_of_the_command_line_over_the_files( repo, tmp_path, capsys ):
    seen = {}
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        seen.update( spec[ "answer_sheet" ] )
        return wire( repo, spec, StubSession(), tmp_path )[ 0 ]
    path = sheet_file( tmp_path, repo, freeze="F9" )
    assert driver.main( argv_of( repo, "--sheet-config", path, "--sheet-freeze", "F1" ), factory=factory ) == driver.EXIT_DONE
    assert seen[ "freeze" ] == "F1"


def test_main_refuses_a_freeze_point_without_a_sheet_config( repo, capsys ):
    assert driver.main( argv_of( repo, "--sheet-freeze", "F1" ), factory=None ) == driver.EXIT_REFUSED
    assert capsys.readouterr().out.startswith( f"REFUSED {err.BAD_SPEC}" )


@pytest.mark.parametrize( "extra, route", [ ( (), "max" ), ( ( "--model-route", "max" ), "max" ) ] )
def test_main_records_the_model_route_the_run_was_given( repo, tmp_path, capsys, extra, route ):
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        assert spec[ "model_route" ] == route
        return wire( repo, spec, StubSession(), tmp_path )[ 0 ]
    assert driver.main( argv_of( repo, *extra ), factory=factory ) == driver.EXIT_DONE
    assert json.loads( capsys.readouterr().out )[ "server_model_route" ] == route


def test_build_ports_gives_the_runs_model_route_to_its_server_and_its_seats( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    spec  = dict( make_spec( repo ), model_route="vertex" )
    ports = driver.build_ports( spec, str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "JWT_SECRET_KEY" : "k" }, zone="America/New_York" )
    assert ports.server.prefixes == ( server.ENV_PREFIX, server.VERTEX_PREFIX ) and ports.session.model_route == "vertex"


def test_main_refuses_the_vertex_route_before_anything_is_made( repo, capsys ):
    assert driver.main( argv_of( repo, "--model-route", "vertex" ), factory=None ) == driver.EXIT_REFUSED
    assert capsys.readouterr().out.startswith( f"REFUSED {err.BAD_SPEC}" )


def probed( repo, tmp_path, reaches, *extra ):
    """Run the driver with a metadata probe answering reaches; return the exit code and calls."""
    seen = { "probed" : [], "trees" : [] }
    def factory( spec, repo_root, data_root, image, mcp_config, environ ):
        ports = wire( repo, spec, real_sessions( tmp_path ) if "--dry-run" in extra else StubSession(), tmp_path )[ 0 ]
        ports.server.reaches_metadata = lambda run_id: seen[ "probed" ].append( run_id ) or reaches
        create = ports.worktree.create
        ports.worktree.create = lambda *args: seen[ "trees" ].append( args[ 0 ] ) or create( *args )
        return ports
    return driver.main( argv_of( repo, *extra ), factory=factory ), seen


@pytest.mark.parametrize( "reaches", [ True, None ], ids=[ "reaches", "no-answer" ] )
def test_a_run_is_refused_unless_the_probe_is_shown_to_fail( repo, tmp_path, capsys, reaches ):
    code, seen = probed( repo, tmp_path, reaches, "--require-metadata-blocked" )
    assert code == driver.EXIT_REFUSED and seen == { "probed" : [ "run1" ], "trees" : [] }
    assert capsys.readouterr().out.startswith( f"REFUSED {err.METADATA_OPEN}" )


def test_a_run_starts_when_the_probe_fails( repo, tmp_path ):
    code, seen = probed( repo, tmp_path, False, "--require-metadata-blocked" )
    assert code == driver.EXIT_DONE and seen == { "probed" : [ "run1" ], "trees" : [ "run1" ] }


def test_a_dry_run_reports_an_open_metadata_server_and_is_not_refused( repo, tmp_path, capsys ):
    code, seen = probed( repo, tmp_path, True, "--require-metadata-blocked", "--dry-run" )
    assert code == driver.EXIT_DONE and json.loads( capsys.readouterr().out )[ "metadata_server_reachable" ] is True


def test_the_real_ports_test_the_seats_commits_through_the_seat_client_and_keep_the_harness_port_for_the_boot_checks( tmp_path, monkeypatch ):
    from lupin_mcp.reuse_harness import seat_acceptance, seat_client
    assert driver.TEST_ROOT == "/mnt/lupin-data/reuse-experiment/test-trees"
    spec  = { "run_id" : "r1", "arm" : arms.ARM_WITH, "model_id" : "m", "server_commit" : "a" * 40 }
    monkeypatch.setattr( driver.databases, "maintenance_url", lambda: "postgresql://x" )
    monkeypatch.setattr( driver.databases, "Databases", lambda url: None )
    ports = driver.build_ports( spec, str( tmp_path ), str( tmp_path / "data" ), "img", environ={ "JWT_SECRET_KEY" : "s" }, zone="America/New_York" )
    assert isinstance( ports.tests, seat_acceptance.SeatAcceptance ) and isinstance( ports.tests.seat, seat_client.SeatClient )
    assert type( ports.boot_tests ) is acceptance.Acceptance and ports.tests.test_root == type( ports.tests.test_root )( driver.TEST_ROOT )
    assert ports.tests.removed == ports.boot_tests.removed and ports.tests.notify_api_key == ports.boot_tests.notify_api_key
    assert ports.tests.keep_records
    without = driver.build_ports( { **spec, "arm" : arms.ARM_NOTHING, "run_id" : "r2" }, str( tmp_path ), str( tmp_path / "data" ), "img", environ={ "JWT_SECRET_KEY" : "s" }, zone="America/New_York" )
    assert not without.tests.keep_records


def test_build_ports_starts_every_seat_as_the_seat_account_unless_asked_not_to( repo, monkeypatch ):
    monkeypatch.setenv( "LUPIN_TEST_DB_USER", "tester" )
    monkeypatch.setenv( "LUPIN_TEST_DB_PASSWORD", "pw" )
    spec  = make_spec( repo )
    ports = driver.build_ports( spec, str( repo[ "root" ] ), str( repo[ "data" ] ), "i", environ={ "PATH" : "/bin" }, zone="America/New_York" )
    fleet = ports.session.fleet
    assert isinstance( fleet, seat_fleet_client.SeatFleet ) and isinstance( ports.session.probes, seat_fleet_client.SeatProbes )
    assert fleet.seat is ports.tests.seat is ports.session.probes.seat and fleet.key == ports.server.sender_key
    assert fleet.password == ports.server.sender_password and len( fleet.password ) >= 40 and fleet.password != driver.make_password()
    assert ports.session.profile_path == f"{seat_fleet.PROFILE_ROOT}/{spec[ 'run_id' ]}.json"
    assert ports.session.seat == driver.SEAT_FILES and "user" not in driver.SEAT_FILES[ "setting_sources" ]
    assert ports.session.run_tree == f"/home/lupin-seat/runs/{spec[ 'run_id' ]}/tree"
    assert ports.session.head == fleet.head and ports.session.stamp == fleet.stamp and ports.session.read_events == fleet.read_events


def test_the_command_line_can_ask_for_local_seats_and_otherwise_does_not( repo, tmp_path ):
    asked = []

    def factory( spec, repo_root, data_root, image, mcp_config, environ, local_seats=False ):
        asked.append( local_seats )
        return wire( repo, spec, real_sessions( tmp_path ), tmp_path )[ 0 ]

    driver.main( argv_of( repo, "--dry-run", "--local-seats" ), factory=factory )
    assert asked == [ True ]    # without the flag the factory is called as before, which every other main test shows


@pytest.mark.parametrize( "arm, told, asked", [ ( arms.ARM_EVERYTHING, "yes", True ), ( arms.ARM_EVERYTHING, "no: nothing", True ),
                                                ( arms.ARM_EVERYTHING, None, True ), ( arms.ARM_NOTHING, "yes", False ) ] )
def test_a_dry_run_of_an_arm_with_a_crew_also_says_whether_a_crew_member_could_look_up( repo, tmp_path, monkeypatch, arm, told, asked ):
    monkeypatch.setattr( arms, "verify_arm", lambda *args : { surface : True for surface in arms.SURFACES } )
    stub, calls = StubSession(), []
    stub.probe_crew = lambda config : calls.append( config ) or told
    ports = wire( repo, make_spec( repo ), stub, tmp_path )[ 0 ]
    spec  = make_spec( repo )
    spec[ "arm" ] = arm
    answers = driver.dry_run( spec, ports )
    assert bool( calls ) is asked and answers.get( "crew_lookup" ) == ( told if asked else None )
    assert ( "crew_lookup" in answers ) is ( asked and told is not None )


@pytest.mark.parametrize( "told", [ "yes", "no: its lookup answered although the arm denies it" ] )
def test_a_dry_run_of_the_crew_arm_reports_its_crew_member_apart_from_a_lookup( repo, tmp_path, monkeypatch, told ):
    monkeypatch.setattr( arms, "verify_arm", lambda *args : { surface : False for surface in arms.SURFACES } )
    stub = StubSession()
    stub.probe_crew = lambda config : told
    ports = wire( repo, make_spec( repo ), stub, tmp_path )[ 0 ]
    spec  = make_spec( repo )
    spec[ "arm" ] = arms.ARM_CREW
    answers = driver.dry_run( spec, ports )
    assert answers[ "crew" ] == told and "crew_lookup" not in answers
