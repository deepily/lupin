"""Unit tests of the MCP config the run harness writes for its sessions. No server starts."""
import json
import os

import pytest

from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import mcp_config

SET = { "LUPIN_REUSE_JEV_PACK_SIZE" : "50", "LUPIN_REUSE_JEV_TOKEN_CEILING" : "1000", "UNRELATED_SECRET" : "s" }


def test_it_names_one_cosa_voice_server_run_from_the_harness_checkout_with_no_other_variable( tmp_path ):
    path   = mcp_config.write_config( "/srv/lupin", str( tmp_path / "data" ), SET )
    server = json.loads( open( path ).read() )[ "mcpServers" ]
    assert path == str( tmp_path / "data" / "mcp.json" ) and list( server ) == [ "cosa-voice" ]
    assert server[ "cosa-voice" ] == { "type" : "stdio", "command" : "/srv/lupin/.venv/bin/python", "args" : [ "/srv/lupin/src/lupin_mcp/cosa_voice_mcp.py" ],
        "env" : { "LUPIN_ROOT" : "/srv/lupin", "PYTHONPATH" : "/srv/lupin/src", "LUPIN_REUSE_ONLY_FOLDER" : "src/lupin_app/static", "LUPIN_REUSE_RUN_RECORDS" : "1", "LUPIN_CONFIG_MGR_CLI_ARGS" : "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id=Lupin:+Development",
                  "LUPIN_REUSE_JEV_PACK_SIZE" : "50", "LUPIN_REUSE_JEV_TOKEN_CEILING" : "1000" } }
    assert os.listdir( tmp_path / "data" ) == [ "mcp.json" ]


def test_the_server_file_it_names_is_in_this_checkout():
    assert os.path.isfile( os.path.join( os.environ[ "LUPIN_ROOT" ], "src", "lupin_mcp", "cosa_voice_mcp.py" ) )


def test_the_notification_server_address_is_carried_when_set_and_the_process_environment_is_the_default( tmp_path, monkeypatch ):
    for name, value in SET.items(): monkeypatch.setenv( name, value )
    monkeypatch.setenv( "LUPIN_APP_SERVER_URL", "http://127.0.0.1:18001" )
    path = mcp_config.write_config( "/srv/lupin", str( tmp_path ) )
    assert json.loads( open( path ).read() )[ "mcpServers" ][ "cosa-voice" ][ "env" ][ "LUPIN_APP_SERVER_URL" ] == "http://127.0.0.1:18001"


@pytest.mark.parametrize( "environ, named", [ ( {}, "LUPIN_REUSE_JEV_PACK_SIZE and LUPIN_REUSE_JEV_TOKEN_CEILING" ),
                                              ( { "LUPIN_REUSE_JEV_PACK_SIZE" : "50", "LUPIN_REUSE_JEV_TOKEN_CEILING" : "" }, "set LUPIN_REUSE_JEV_TOKEN_CEILING" ) ] )
def test_it_refuses_a_missing_or_empty_lookup_variable_and_writes_nothing( tmp_path, environ, named ):
    with pytest.raises( err.HarnessError ) as caught: mcp_config.write_config( "/srv/lupin", str( tmp_path / "data" ), environ )
    assert caught.value.code == err.BAD_SPEC and named in caught.value.detail
    assert not ( tmp_path / "data" ).exists()


@pytest.mark.parametrize( "value, block", [ ( "Lupin:+Testing-GCS", "Lupin:+Testing-GCS" ), ( "", "Lupin:+Development" ) ] )
def test_the_settings_block_is_the_named_variable_and_development_when_it_is_empty( tmp_path, value, block ):
    path = mcp_config.write_config( "/srv/lupin", str( tmp_path ), { **SET, "LUPIN_MCP_CONFIG_BLOCK" : value } )
    env  = json.loads( open( path ).read() )[ "mcpServers" ][ "cosa-voice" ][ "env" ]
    assert env[ "LUPIN_CONFIG_MGR_CLI_ARGS" ].endswith( f" config_block_id={block}" )
    assert "LUPIN_MCP_CONFIG_BLOCK" not in env


def test_with_a_jev_address_the_server_gets_it_and_a_dummy_word_and_never_the_operators_key( tmp_path ):
    address = "http://127.0.0.1:17998/v1/systemone"
    path    = mcp_config.write_config( "/srv/lupin", str( tmp_path ), { **SET, "LUPIN_JEV_URL" : address, "JEV_API_TOASTER" : "operators-own" } )
    env     = json.loads( open( path ).read() )[ "mcpServers" ][ "cosa-voice" ][ "env" ]
    assert env[ "LUPIN_JEV_URL" ] == address and env[ "JEV_API_TOASTER" ] == mcp_config.DUMMY_JEV_KEY
    assert "operators-own" not in open( path ).read()


@pytest.mark.parametrize( "extra", [ {}, { "LUPIN_JEV_URL" : "" }, { "JEV_API_TOASTER" : "operators-own" } ] )
def test_without_a_jev_address_no_jev_variable_is_written( tmp_path, extra ):
    path = mcp_config.write_config( "/srv/lupin", str( tmp_path ), { **SET, **extra } )
    env  = json.loads( open( path ).read() )[ "mcpServers" ][ "cosa-voice" ][ "env" ]
    assert not [ name for name in env if "JEV_URL" in name or name == "JEV_API_TOASTER" ]


def test_the_command_line_writes_the_file_and_prints_its_path_and_refuses_what_it_cannot_write( tmp_path ):
    import io
    environ = { name : "5" for name in mcp_config.REQUIRED }
    out, errors = io.StringIO(), io.StringIO()
    assert mcp_config.main( [ str( tmp_path / "repo" ), str( tmp_path / "out" ) ], environ, out, errors ) == 0
    assert out.getvalue().strip() == str( tmp_path / "out" / "mcp.json" ) and ( tmp_path / "out" / "mcp.json" ).is_file() and errors.getvalue() == ""
    out, errors = io.StringIO(), io.StringIO()
    assert mcp_config.main( [ str( tmp_path / "repo" ), str( tmp_path / "other" ) ], {}, out, errors ) == 2
    assert "LUPIN_REUSE_JEV_PACK_SIZE" in errors.getvalue() and out.getvalue() == "" and not ( tmp_path / "other" ).exists()
    errors = io.StringIO()
    assert mcp_config.main( [ "one" ], environ, io.StringIO(), errors ) == 2 and "usage:" in errors.getvalue()
