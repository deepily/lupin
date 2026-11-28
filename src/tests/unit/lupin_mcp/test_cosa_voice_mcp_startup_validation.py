"""
Importing `cosa_voice_mcp` must dial no server; the server entry point checks the account.

The module used to log in to the notification server at import. A unit run that merely collected
a test importing it dialled the live :7999, and posted an alert there when the login failed.
"""

import ast
import logging
import pathlib
import subprocess
import sys

# Records and refuses every IP connect, so the probe cannot reach a server whatever the module does.
_IMPORT_PROBE = (
    "import socket, sys\n"
    "sys.path.insert( 0, sys.argv[ 1 ] )\n"
    "dials = []\n"
    "def refuse( self, address ):\n"
    "    if isinstance( address, tuple ):\n"
    "        dials.append( address )\n"
    "    raise ConnectionRefusedError( 111, 'refused by the probe' )\n"
    "socket.socket.connect = refuse\n"
    "socket.socket.connect_ex = refuse\n"
    "import lupin_mcp.cosa_voice_mcp\n"
    "print( 'DIALS', dials )\n"
)


def test_importing_the_module_dials_no_server():
    """A fresh interpreter that imports the module makes no IP connect at all."""
    from lupin_mcp import cosa_voice_mcp as mcp_module     # imported here: the suite evicts modules between tests
    src = str( pathlib.Path( mcp_module.__file__ ).parents[ 1 ] )
    out = subprocess.run( [ sys.executable, "-c", _IMPORT_PROBE, src ], capture_output=True, text=True, timeout=120 )
    assert out.stdout.strip().splitlines()[ -1:] == [ "DIALS []" ], out.stdout + out.stderr


def test_startup_checks_the_account_and_logs_its_status( monkeypatch, caplog ):
    """Each account outcome is checked for the module's project and named in the banner."""
    from lupin_mcp import cosa_voice_mcp as mcp_module
    for outcome, word in ( ( True, "validated" ), ( False, "FAILED" ), ( None, "skipped" ) ):
        asked = []
        monkeypatch.setattr( mcp_module, "_ACCOUNT_VALIDATED", outcome )
        monkeypatch.setattr( mcp_module, "_validate_repo_account", asked.append )
        caplog.clear()
        with caplog.at_level( logging.INFO, logger=mcp_module.logger.name ):
            mcp_module._validate_and_announce_startup()
        assert asked == [ mcp_module.PROJECT ]
        assert f"  Account : {word}" in caplog.messages


def test_the_banner_names_a_project_that_config_maps_to_another( monkeypatch, caplog ):
    """A canonical project that differs from the detected one is shown beside it."""
    from lupin_mcp import cosa_voice_mcp as mcp_module
    monkeypatch.setattr( mcp_module, "_validate_repo_account", lambda project: None )
    monkeypatch.setattr( mcp_module, "PROJECT", "folder-name" )
    monkeypatch.setattr( mcp_module, "CANONICAL_PROJECT", "mapped" )
    with caplog.at_level( logging.INFO, logger=mcp_module.logger.name ):
        mcp_module._validate_and_announce_startup()
    assert any( line.endswith( "-> mapped (config)" ) and "folder-name" in line for line in caplog.messages )


def test_the_main_block_checks_the_account_before_the_server_runs():
    """The __main__ block that runs the server calls the startup check first."""
    from lupin_mcp import cosa_voice_mcp as mcp_module
    tree    = ast.parse( pathlib.Path( mcp_module.__file__ ).read_text() )
    blocks  = [ n for n in tree.body if isinstance( n, ast.If ) and ast.unparse( n.test ) == "__name__ == '__main__'" ]
    per     = [ [ ast.unparse( c.func ) for stmt in b.body for c in ast.walk( stmt ) if isinstance( c, ast.Call ) ] for b in blocks ]
    servers = [ calls for calls in per if "mcp.run" in calls ]
    assert len( servers ) == 1, f"expected one __main__ block that runs the server, found {len( servers )}"
    assert servers[ 0 ].index( "_validate_and_announce_startup" ) < servers[ 0 ].index( "mcp.run" )
