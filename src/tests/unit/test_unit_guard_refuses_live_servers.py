"""
The unit tier refuses dials to the running fleet servers on this host.

The outbound guard lets every loopback address through, so unit tests reached the dev server on 7999.
Measured 28 Nov 2026: 115 tests dialled it.

Venue: :7999-eligible. The socket arms use a fake "real" method or run in a sandbox subprocess.
"""
import errno
import functools
import os
import types

import pytest

import cosa.utils.unit_network_guard as ung
import cosa.utils.util as cu
from cosa.utils.testing_server import in_testing_server

from tests.unit.test_unit_network_guard import _install_real_guard, _run_pytest


_TESTING = { "LUPIN_ENV": "testing", "LUPIN_CONFIG_MGR_CLI_ARGS": "config_path=/x.ini config_block_id=Lupin:+Testing" }


@pytest.fixture( autouse=True )
def _outside_the_testing_server( monkeypatch ):
    """Start every test as a developer host, whatever shell it was launched from."""
    for name in _TESTING: monkeypatch.delenv( name, raising=False )


@pytest.fixture
def armed( monkeypatch ):
    """Block mode, an empty refusal list, and a recorder in place of the real socket method."""
    monkeypatch.setattr( ung, "NETWORK_MODE", "block" )
    monkeypatch.setattr( ung, "NETWORK_MODE_RAW", "block" )
    monkeypatch.setattr( ung, "live_refusals", [ ] )
    monkeypatch.setitem( ung.current_test, "id", "a_test" )
    monkeypatch.setitem( ung.current_test, "exempt", False )
    dialled = [ ]

    def real( self, address, *args, **kwargs ):
        dialled.append( address )
        return 0

    return dialled, real


@pytest.mark.parametrize( "address", [
    ( "127.0.0.1", 7999 ), ( "127.0.0.1", 8000 ), ( "127.0.0.1", 8001 ), ( "::1", 7999, 0, 0 ), ( "localhost", 8000 ), ( "0.0.0.0", 8001 )
] )
def test_a_dial_to_a_live_server_is_refused_before_it_leaves( armed, address ):
    dialled, real = armed

    with pytest.raises( ung.LiveServerRefused ) as refusal:
        ung.network_guard( real )( None, address )

    assert refusal.value.errno == errno.ECONNREFUSED
    assert dialled == [ ], "the dial reached the real socket method"
    assert [ ( t, a ) for t, a, _ in ung.live_refusals ] == [ ( "a_test", address ) ]


def test_the_outbound_marker_does_not_open_a_live_server( armed, monkeypatch ):
    dialled, real = armed
    monkeypatch.setitem( ung.current_test, "exempt", True )

    with pytest.raises( ung.LiveServerRefused ):
        ung.network_guard( real )( None, ( "127.0.0.1", 7999 ) )

    assert dialled == [ ]


def test_connect_ex_gets_a_number_back_instead_of_an_exception( armed ):
    dialled, real = armed

    assert ung.network_guard( real, returns_errno=True )( None, ( "127.0.0.1", 7999 ) ) == errno.ECONNREFUSED
    assert dialled == [ ]


@pytest.mark.parametrize( "address", [ ( "127.0.0.1", 8765 ), ( "127.0.0.1", 5432 ), "/tmp/some.sock", ( ) ] )
def test_a_throwaway_server_on_its_own_port_is_untouched( armed, address ):
    dialled, real = armed

    ung.network_guard( real )( None, address )

    assert dialled == [ address ]
    assert ung.live_refusals == [ ]


def test_a_routed_address_on_a_live_port_is_the_outbound_guards_business( armed ):
    assert ung.is_live_server( ( "192.0.2.1", 7999 ) ) is False


def test_count_mode_records_and_lets_the_dial_through( armed, monkeypatch ):
    dialled, real = armed
    monkeypatch.setattr( ung, "NETWORK_MODE", "count" )

    ung.network_guard( real )( None, ( "127.0.0.1", 7999 ) )

    assert dialled == [ ( "127.0.0.1", 7999 ) ]
    assert ung.live_summary_lines() == [ "[unit-network:count] live-server connections seen: 1", "  a_test -> port 7999" ]


def test_the_summary_counts_attempts_and_names_each_test_once( armed ):
    ung.live_refusals.extend( [ ( "b", ( "127.0.0.1", 8000 ), [ ] ) ] * 2 )

    assert ung.live_summary_lines() == [ "[unit-network:block] live-server connections refused: 2", "  b -> port 8000" ]


def test_the_summary_is_silent_when_the_guard_is_off( armed, monkeypatch ):
    monkeypatch.setattr( ung, "NETWORK_MODE", "off" )

    assert ung.live_summary_lines() == [ ]


@pytest.mark.parametrize( "workers", [ "", "-n 4" ], ids=[ "serial", "four_workers" ] )
def test_a_real_run_refuses_the_dial_and_names_the_test( tmp_path, workers ):
    _install_real_guard( tmp_path )
    path = tmp_path / "test_dials_the_arbiter.py"
    path.write_text(
        "import socket\n\n"
        "def test_dials_the_arbiter():\n"
        "    with socket.socket() as s:\n"
        "        s.connect( ( '127.0.0.1', 8001 ) )\n"
    )

    code, output = _run_pytest( path, "block", extra_env={ "PYTEST_ADDOPTS": workers } )

    assert code == 1
    assert "LiveServerRefused" in output
    assert "live-server connections refused: 1" in output
    assert "test_dials_the_arbiter.py::test_dials_the_arbiter -> port 8001" in output


def test_count_mode_leaves_a_live_server_dial_unfailed( tmp_path ):
    """Count mode reports the dial and keeps the exit code, so it stays a way to measure."""
    _install_real_guard( tmp_path )
    path = tmp_path / "test_counts_the_dial.py"
    path.write_text(
        "import socket\n\n"
        "def test_counts_the_dial():\n"
        "    with socket.socket() as s:\n"
        "        s.settimeout( 1 )\n"
        "        s.connect_ex( ( '127.0.0.1', 8001 ) )\n"
    )

    code, output = _run_pytest( path, "count" )

    assert code == 0
    assert "live-server connections seen: 1" in output
    assert "FAILING THE RUN" not in output


@pytest.mark.parametrize( "workers", [ "", "-n 4" ], ids=[ "serial", "four_workers" ] )
def test_a_swallowed_routed_dial_still_fails_the_run( tmp_path, workers ):
    """The dialer swallows its refusal, so only the end-of-run list can fail the run."""
    _install_real_guard( tmp_path )
    path = tmp_path / "test_swallows.py"
    path.write_text(
        "import socket\n\n"
        "def test_swallows_the_refusal():\n"
        "    with socket.socket() as s:\n"
        "        try: s.connect( ( '192.0.2.1', 9 ) )\n"
        "        except Exception: pass\n"
    )

    code, output = _run_pytest( path, "block", extra_env={ "PYTEST_ADDOPTS": workers } )

    assert "1 passed" in output
    assert code == 1
    assert "outbound connections: 1" in output
    assert "FAILING THE RUN" in output


def test_a_workers_records_arrive_in_the_controllers_lists( monkeypatch ):
    monkeypatch.setattr( ung, "outbound_attempts", [ ( "a", ( "192.0.2.1", 9 ), [ "f" ] ) ] )
    monkeypatch.setattr( ung, "live_refusals", [ ( "b", ( "127.0.0.1", 7999 ), [ ] ) ] )
    records = ung.worker_records()
    monkeypatch.setattr( ung, "outbound_attempts", [ ] )
    monkeypatch.setattr( ung, "live_refusals", [ ] )

    ung.take_worker_records( records )
    ung.take_worker_records( { } )

    assert ung.outbound_attempts == [ ( "a", ( "192.0.2.1", 9 ), [ "f" ] ) ]
    assert ung.live_refusals == [ ( "b", ( "127.0.0.1", 7999 ), [ ] ) ]


def _root_hooks( pytestconfig, name ):
    """Return the named hook from each loaded copy of the root conftest, at least one."""
    root  = os.path.join( cu.get_project_root(), "src", "conftest.py" )
    hooks = [ vars( p )[ name ] for p in pytestconfig.pluginmanager.get_plugins()
              if isinstance( p, types.ModuleType ) and p.__file__ == root and name in vars( p ) ]
    assert hooks, "the root conftest is not loaded, so this test would check nothing"
    return hooks


def test_a_worker_that_crashed_before_reporting_adds_nothing( monkeypatch, pytestconfig ):
    monkeypatch.setattr( ung, "outbound_attempts", [ ] )

    for hook in _root_hooks( pytestconfig, "pytest_testnodedown" ): hook( object(), "crashed" )

    assert ung.outbound_attempts == [ ]


def test_a_worker_hands_both_records_over_when_it_finishes( monkeypatch, pytestconfig ):
    sent   = [ ( "a", ( "127.0.0.1", 7999 ), [ ] ) ]
    config = types.SimpleNamespace( workeroutput={ }, getoption=lambda *a, **k: False )
    monkeypatch.setattr( ung, "live_refusals", [ ] )
    ung.live_refusals.extend( sent )
    monkeypatch.setattr( ung, "worker_records", lambda: { "outbound": [ ], "live": list( sent ) } )
    hook = _root_hooks( pytestconfig, "pytest_sessionfinish" )[ 0 ]
    monkeypatch.setitem( hook.__globals__, "_worker_records", ung.worker_records )

    hook( types.SimpleNamespace( config=config, exitstatus=0 ), 0 )

    assert config.workeroutput[ "lupin_network_records" ][ "live" ] == sent


def test_the_run_summary_prints_the_live_server_lines( monkeypatch, pytestconfig ):
    written = [ ]
    hook    = _root_hooks( pytestconfig, "pytest_terminal_summary" )[ 0 ]
    monkeypatch.setitem( hook.__globals__, "_NETWORK_MODE", "block" )
    monkeypatch.setitem( hook.__globals__, "_outbound_attempts", [ ] )
    monkeypatch.setitem( hook.__globals__, "_live_summary_lines", lambda: [ "the live line" ] )
    monkeypatch.setitem( hook.__globals__, "_live_refusals", [ ] )

    hook( types.SimpleNamespace( write_line=written.append ), 0, pytestconfig )

    assert written[ -2: ] == [ "the live line", "[unit-network:block] outbound connections: 0" ]


def test_a_run_with_no_workers_finishes_without_a_hand_over( pytestconfig ):
    config  = types.SimpleNamespace( getoption=lambda *a, **k: False )
    session = types.SimpleNamespace( config=config, exitstatus=0 )

    _root_hooks( pytestconfig, "pytest_sessionfinish" )[ 0 ]( session, 0 )

    assert not hasattr( config, "workeroutput" )


def test_a_real_run_answers_connect_ex_with_a_number( tmp_path ):
    _install_real_guard( tmp_path )
    path = tmp_path / "test_probes_the_dev_server.py"
    path.write_text(
        "import errno, socket\n\n"
        "def test_probes_the_dev_server():\n"
        "    with socket.socket() as s:\n"
        "        assert s.connect_ex( ( '127.0.0.1', 7999 ) ) == errno.ECONNREFUSED\n"
    )

    code, output = _run_pytest( path, "block" )

    assert "1 passed" in output
    assert code == 1, "the swallowed refusal must fail the run"
    assert "live-server connections refused: 1" in output
    assert "FAILING THE RUN: 1 refused live-server" in output


@pytest.mark.parametrize( "workers, refusals", [ ( "", 1 ), ( "-n 4", 4 ) ], ids=[ "serial", "four_workers" ] )
def test_a_dial_made_while_collecting_is_refused( tmp_path, workers, refusals ):
    """Import-time code dials before any test runs, and each worker collects for itself."""
    _install_real_guard( tmp_path )
    path = tmp_path / "test_dials_at_import.py"
    path.write_text(
        "import socket\n\n"
        "with socket.socket() as s:\n"
        "    try: s.connect( ( '127.0.0.1', 7999 ) ); OUTCOME = 'connected'\n"
        "    except OSError as e: OUTCOME = type( e ).__name__\n\n"
        "def test_what_the_import_met():\n"
        "    assert OUTCOME == 'LiveServerRefused'\n"
    )

    code, output = _run_pytest( path, "block", extra_env={ "PYTEST_ADDOPTS": workers } )

    assert "1 passed" in output
    assert code == 1, "a refusal while collecting must fail the run"
    assert f"FAILING THE RUN: {refusals} refused live-server" in output
    assert f"live-server connections refused: {refusals}" in output
    assert "<collection> -> port 7999" in output


_DIALER = (
    "import socket\n\n"
    "def met( address ):\n"
    "    with socket.socket() as s:\n"
    "        s.settimeout( 1 )\n"
    "        try: s.connect( address )\n"
    "        except Exception as e: return type( e ).__name__\n"
    "    return 'connected'\n\n"
)


def _sandbox_test( tmp_path, folder, body ):
    """Write a dialing test under the folder, with the shipped conftest beside it."""
    directory = tmp_path / folder
    directory.mkdir( parents=True )
    _install_real_guard( directory )
    path = directory / "test_bare_dialer.py"
    path.write_text( _DIALER + body )
    return path


@pytest.mark.parametrize( "workers", [ "", "-n 4" ], ids=[ "serial", "four_workers" ] )
@pytest.mark.parametrize( "folder", [ "src/tests/unit", "src/cosa/tests/unit" ] )
def test_a_bare_run_of_a_unit_path_refuses( tmp_path, folder, workers ):
    """No variable set: the path alone arms the guard, at import and in the test."""
    path = _sandbox_test( tmp_path, folder,
        "AT_IMPORT = met( ( '127.0.0.1', 7999 ) )\n\n"
        "def test_refused():\n"
        "    assert AT_IMPORT == met( ( '127.0.0.1', 8000 ) ) == 'LiveServerRefused'\n"
        "    assert met( ( '192.0.2.1', 9 ) ) == 'RuntimeError'\n" )

    code, output = _run_pytest( path, None, extra_env={ "PYTEST_ADDOPTS": workers } )

    assert "1 passed" in output
    assert code == 1, "the swallowed routed dial must fail the run"
    assert "network=block (unit-path default)" in output
    assert "<collection> -> port 7999" in output
    assert "outbound connections: 1" in output


@pytest.mark.parametrize( "folder, mode", [ ( "src/tests/unit", "off" ), ( "src/tests/integration", None ) ],
                          ids=[ "opted_out", "not_a_unit_path" ] )
def test_the_opt_out_and_other_tiers_keep_the_network( tmp_path, folder, mode ):
    path = _sandbox_test( tmp_path, folder,
        "def test_reaches_the_socket():\n"
        "    assert met( ( '192.0.2.1', 9 ) ) != 'RuntimeError'\n" )

    code, output = _run_pytest( path, mode )

    assert code == 0
    assert "1 passed" in output
    assert "[test-env] network=off" in output, "the shipped conftest did not load, so this checks nothing"
    assert "unit-network:block" not in output


@pytest.mark.parametrize( "path, unit", [
    ( "/r/src/tests/unit", True ), ( "/r/src/tests/unit/deploy/test_x.py", True ), ( "/r/src/cosa/agents/a/tests/test_x.py", True ),
    ( "/r/src/tests/integration/test_x.py", False ), ( "/r/src/cosa/utils/util.py", False )
] )
def test_which_paths_count_as_a_unit_tier( monkeypatch, path, unit ):
    monkeypatch.setattr( ung, "path_state", { "unit": False, "seen_unit": False } )

    ung.set_current_path( path )

    assert ung.path_state == { "unit": unit, "seen_unit": unit }


def test_a_defaulted_unit_run_with_a_routed_dial_is_failed_by_both_hooks( monkeypatch, pytestconfig ):
    written = [ ]
    summary = _root_hooks( pytestconfig, "pytest_terminal_summary" )[ 0 ]
    finish  = _root_hooks( pytestconfig, "pytest_sessionfinish" )[ 0 ]
    for hook in ( summary, finish ):
        monkeypatch.setitem( hook.__globals__, "_NETWORK_MODE_RAW", None )
        monkeypatch.setitem( hook.__globals__, "_run_mode", lambda: "block" )
        monkeypatch.setitem( hook.__globals__, "_outbound_attempts", [ ( "t", ( "192.0.2.1", 9 ), [ ] ) ] )
    session = types.SimpleNamespace( config=types.SimpleNamespace( getoption=lambda *a, **k: False ), exitstatus=0 )

    summary( types.SimpleNamespace( write_line=written.append ), 0, pytestconfig )
    finish( session, 0 )

    assert any( "FAILING THE RUN: 1 outbound" in line for line in written )
    assert session.exitstatus == 1

    del written[ : ]
    monkeypatch.setitem( summary.__globals__, "_run_mode", lambda: "count" )
    summary( types.SimpleNamespace( write_line=written.append ), 0, pytestconfig )

    assert not any( "FAILING THE RUN" in line for line in written ), "count mode reports and does not fail"


def test_inside_the_testing_server_its_own_port_is_open_and_the_others_are_not( armed, monkeypatch, tmp_path ):
    dialled, real = armed
    marker = tmp_path / ".dockerenv"
    marker.write_text( "" )
    for name, value in _TESTING.items(): monkeypatch.setenv( name, value )
    monkeypatch.setattr( ung, "in_testing_server", functools.partial( in_testing_server, container_marker=str( marker ) ) )

    ung.network_guard( real )( None, ( "127.0.0.1", 7999 ) )
    for port in ( 8000, 8001 ):
        with pytest.raises( ung.LiveServerRefused ):
            ung.network_guard( real )( None, ( "127.0.0.1", port ) )

    assert dialled == [ ( "127.0.0.1", 7999 ) ]


def test_a_host_with_both_testing_settings_still_refuses_the_dev_server( armed, monkeypatch, tmp_path ):
    dialled, real = armed
    for name, value in _TESTING.items(): monkeypatch.setenv( name, value )
    monkeypatch.setattr( ung, "in_testing_server", functools.partial( in_testing_server, container_marker=str( tmp_path / "absent" ) ) )

    with pytest.raises( ung.LiveServerRefused ):
        ung.network_guard( real )( None, ( "127.0.0.1", 7999 ) )

    assert dialled == [ ]
