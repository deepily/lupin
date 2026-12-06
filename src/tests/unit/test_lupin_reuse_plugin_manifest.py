"""
Checks the lupin-reuse Claude Code plugin; its page is the reuse-plugin capability page.

The plugin lives in plugins/lupin-reuse/, and the marketplace that lists it in .claude-plugin/ at the repo root.
Its one server runs from the Lupin checkout that LUPIN_ROOT names.
The reuse-reviewer skill moved into the plugin. The old skill path is a symlink to it, so Lupin seats still load it.
"""
import importlib.util
import json
import os
import pathlib

import pytest

import cosa.utils.util as cu
from lupin_mcp import reuse_mcp_server

ROOT        = pathlib.Path( cu.get_project_root() )
PLUGIN_DIR  = ROOT / "plugins/lupin-reuse"
MANIFEST    = PLUGIN_DIR / ".claude-plugin/plugin.json"
MARKETPLACE = ROOT / ".claude-plugin/marketplace.json"
SKILL_DIR   = PLUGIN_DIR / "skills/reuse-reviewer"
SEAT_SKILL  = ROOT / ".claude/skills/reuse-reviewer"
SERVER_ENV  = {
    "LUPIN_ROOT"                    : "${LUPIN_ROOT}",
    "PYTHONPATH"                    : "${LUPIN_ROOT}/src",
    "LUPIN_REUSE_JEV_PACK_SIZE"     : "50",
    "LUPIN_REUSE_JEV_TOKEN_CEILING" : "64000",
}


def _json( path ):
    """Ensures: returns the parsed JSON of path."""
    return json.loads( path.read_text( encoding="utf-8" ) )


def test_the_manifest_names_one_server_that_runs_the_reuse_module_from_lupin_root():
    manifest = _json( MANIFEST )
    assert manifest[ "name" ] == "lupin-reuse"
    assert list( manifest[ "mcpServers" ] ) == [ "lupin-reuse" ]
    server = manifest[ "mcpServers" ][ "lupin-reuse" ]
    assert server[ "command" ] == "${LUPIN_ROOT}/.venv/bin/python"
    assert server[ "args" ] == [ "-m", "lupin_mcp.reuse_mcp_server" ]
    assert server[ "env" ] == SERVER_ENV


def test_the_module_the_server_runs_exists_and_runs_its_server_when_main():
    spec = importlib.util.find_spec( "lupin_mcp.reuse_mcp_server" )
    assert spec is not None and spec.origin is not None
    source = pathlib.Path( spec.origin ).read_text( encoding="utf-8" )
    assert source.count( "mcp.run()" ) == 1


def test_the_skill_lives_in_the_plugin_and_names_itself_reuse_reviewer():
    text = ( SKILL_DIR / "SKILL.md" ).read_text( encoding="utf-8" )
    assert text.startswith( "---\nname: reuse-reviewer\n" )


def test_the_seat_skill_path_is_a_symlink_to_the_plugin_skill():
    assert SEAT_SKILL.is_symlink()
    assert os.readlink( SEAT_SKILL ) == "../../plugins/lupin-reuse/skills/reuse-reviewer"
    assert SEAT_SKILL.resolve() == SKILL_DIR.resolve()


def test_the_marketplace_lists_the_plugin_by_its_folder_and_name():
    market  = _json( MARKETPLACE )
    entries = market[ "plugins" ]
    assert [ e[ "name" ] for e in entries ] == [ "lupin-reuse" ]
    source = entries[ 0 ][ "source" ]
    assert source == "./plugins/lupin-reuse"
    assert ( ROOT / source / ".claude-plugin/plugin.json" ).resolve() == MANIFEST.resolve()


def test_the_manifest_leaves_the_settings_block_to_the_server():
    text = MANIFEST.read_text( encoding="utf-8" )
    assert "LUPIN_MCP_CONFIG_BLOCK" not in text and "LUPIN_CONFIG_MGR_CLI_ARGS" not in text


@pytest.mark.parametrize( "environ", [ {}, { "LUPIN_MCP_CONFIG_BLOCK" : "" } ], ids=[ "unset", "empty" ] )
def test_the_server_reads_the_development_block_when_none_is_named( environ ):
    assert reuse_mcp_server.apply_config_block( environ ) == "Lupin:+Development"
    assert environ[ "LUPIN_CONFIG_MGR_CLI_ARGS" ].endswith( " config_block_id=Lupin:+Development" )


def test_the_server_reads_the_block_lupin_mcp_config_block_names():
    environ = { "LUPIN_MCP_CONFIG_BLOCK" : "Lupin:+Testing-GSC", "LUPIN_CONFIG_MGR_CLI_ARGS" : "stale" }
    assert reuse_mcp_server.apply_config_block( environ ) == "Lupin:+Testing-GSC"
    assert environ[ "LUPIN_CONFIG_MGR_CLI_ARGS" ] == reuse_mcp_server.CONFIG_ARGS_TEMPLATE.format( block="Lupin:+Testing-GSC" )


def test_the_entry_point_names_the_block_before_it_serves():
    source = pathlib.Path( reuse_mcp_server.__file__ ).read_text( encoding="utf-8" )
    main   = source[ source.rindex( 'if __name__ == "__main__":' ): ]
    assert main.index( "apply_config_block( os.environ )" ) < main.index( "mcp.run()" )
