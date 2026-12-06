"""
The reuse-review MCP server: five tools that ask whether code already exists.

The tools are check_exists, fetch_similar, read_capability, record_search and replay.
Their logic lives in lupin_mcp/reuse_tools.py and lupin_mcp/reuse_search.py.
Each call imports that logic itself, so a broken module cannot stop a server from loading.
A tool that cannot import it answers with an error dict.
Design: src/docs/wiki/capabilities/reuse-search-tools.md.

The voice server in cosa_voice_mcp.py registers the same five tools, so every seat keeps them.
Run python -m lupin_mcp.reuse_mcp_server for a server with only these five, from Lupin's checkout.
A fix reaches a seat only when its MCP server restarts; /clear does not reload it.
"""

if __name__ == "__main__":  # pragma: no cover - the stdio entry point; a test reads this order from the source
    # A stdio server owns stdout for JSON-RPC, so every print goes to stderr from here on.
    from lupin_mcp.jsonrpc_stdout import reserve_stdout_for_jsonrpc
    reserve_stdout_for_jsonrpc()

import importlib
import os
from typing import Optional

from fastmcp import FastMCP

from lupin_mcp.offloaded_tool import offloaded_tool
from lupin_mcp.reuse_tool_descriptions import DESCRIPTIONS

mcp = FastMCP( name="Lupin Reuse Review" )

DEFAULT_CONFIG_BLOCK = "Lupin:+Development"
CONFIG_ARGS_TEMPLATE = "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id={block}"


def apply_config_block( environ ) -> str:
    """
    Name the settings block the server reads, as install-cosa-voice.sh does for voice.

    Requires:
        - environ is a mutable mapping of environment variables, os.environ when the server starts
    Ensures:
        - the block is LUPIN_MCP_CONFIG_BLOCK, or DEFAULT_CONFIG_BLOCK when that is unset or empty
        - sets LUPIN_CONFIG_MGR_CLI_ARGS in environ to CONFIG_ARGS_TEMPLATE with that block, and returns the block
    """
    block = environ.get( "LUPIN_MCP_CONFIG_BLOCK" ) or DEFAULT_CONFIG_BLOCK
    environ[ "LUPIN_CONFIG_MGR_CLI_ARGS" ] = CONFIG_ARGS_TEMPLATE.format( block=block )
    return block


def _reuse_unavailable( e ) -> dict:
    """Ensures: returns the error dict a reuse tool answers with when reuse_tools cannot be used."""
    return { "status": "error", "error": "REUSE_TOOLS_UNAVAILABLE", "detail": f"{type( e ).__name__}: {e}" }


def _reuse_call( impl_name, root, *args, module="reuse_tools", **kw ) -> dict:
    """
    Run one reuse_tools implementation for a wrapper, or say why it cannot run.

    Requires:
        - impl_name names a function in lupin_mcp.<module>, reuse_tools unless module says otherwise, that takes ( *args, ctx, **kw )
    Ensures:
        - imports reuse_tools and builds its context for root; if either fails, returns _reuse_unavailable
        - otherwise returns <module>.<impl_name>( *args, ctx, **kw )
    """
    try:
        from lupin_mcp import reuse_tools
        ctx = reuse_tools.context_from_environment( root )
    except Exception as e:
        return _reuse_unavailable( e )
    home = reuse_tools if module == "reuse_tools" else importlib.import_module( f"lupin_mcp.{module}" )
    return getattr( home, impl_name )( *args, ctx, **kw )


@mcp.tool( description=DESCRIPTIONS[ "check_exists" ] )
@offloaded_tool
def check_exists( need: str, language: Optional[ str ] = None, root: Optional[ str ] = None, include_tests: bool = False ) -> dict:
    """Run check_exists; a seat reads reuse_tool_descriptions.CHECK_EXISTS."""
    return _reuse_call( "check_exists_impl", root, need, language=language, include_tests=include_tests )


@mcp.tool( description=DESCRIPTIONS[ "fetch_similar" ] )
@offloaded_tool
def fetch_similar( entry: str, language: Optional[ str ] = None, root: Optional[ str ] = None, include_tests: bool = False ) -> dict:
    """Run fetch_similar; a seat reads reuse_tool_descriptions.FETCH_SIMILAR."""
    return _reuse_call( "fetch_similar_impl", root, entry, language=language, include_tests=include_tests )


@mcp.tool( description=DESCRIPTIONS[ "read_capability" ] )
@offloaded_tool
def read_capability( names: list, root: Optional[ str ] = None ) -> dict:
    """Run read_capability; a seat reads reuse_tool_descriptions.READ_CAPABILITY."""
    return _reuse_call( "read_capability_impl", root, names )


@mcp.tool( description=DESCRIPTIONS[ "record_search" ] )
@offloaded_tool
def record_search( receipt_id: Optional[ str ] = None, entry: Optional[ str ] = None, extra_terms: Optional[ list ] = None,
                   language: Optional[ str ] = None, root: Optional[ str ] = None ) -> dict:
    """Run record_search; a seat reads reuse_tool_descriptions.RECORD_SEARCH."""
    return _reuse_call( "record_search_impl", root, receipt_id, entry, extra_terms, language, module="reuse_search" )


@mcp.tool( description=DESCRIPTIONS[ "replay" ] )
@offloaded_tool
def replay( receipt_id: str, root: Optional[ str ] = None ) -> dict:
    """Run replay; a seat reads reuse_tool_descriptions.REPLAY."""
    return _reuse_call( "replay_impl", root, receipt_id )


TOOLS = ( check_exists, fetch_similar, read_capability, record_search, replay )


if __name__ == "__main__":  # pragma: no cover - the stdio entry point; it blocks on stdin until the client closes it
    apply_config_block( os.environ )
    mcp.run()
