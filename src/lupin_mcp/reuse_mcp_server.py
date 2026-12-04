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
from typing import Optional

from fastmcp import FastMCP

from lupin_mcp.offloaded_tool import offloaded_tool

mcp = FastMCP( name="Lupin Reuse Review" )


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


@mcp.tool
@offloaded_tool
def check_exists( need: str, language: Optional[ str ] = None, root: Optional[ str ] = None, include_tests: bool = False ) -> dict:
    """
    Should this be built? Gives a verdict and the existing symbols that may do it.

    Describe the need in one or two sentences; the answer gives a shortlist, nearest entries and a receipt_id.
    UNCERTAIN_READ_SOURCE has a `cause` and means read their source; NO_MATCH does not make the need distinct.
    The language is mandatory and the search covers it only; a call without one answers LANGUAGE_REQUIRED.

    Args:
        need: what the new code would do
        language: py, ts, dart or all (required; there is no default)
        root: repository root to check; default is the git root of the working directory
        include_tests: also ask the test files (default false); the call then sweeps every record, so it is slower and dearer
    """
    return _reuse_call( "check_exists_impl", root, need, language=language, include_tests=include_tests )


@mcp.tool
@offloaded_tool
def fetch_similar( entry: str, language: Optional[ str ] = None, root: Optional[ str ] = None, include_tests: bool = False ) -> dict:
    """
    What does this symbol resemble? Returns a shortlist of similar symbols and a receipt_id.

    Use it on each new definition in a diff, named by its index id, for example "cosa.rest.task_store_owed.park_reason_is_stale".
    The language is mandatory and never inferred from the entry; without one the call answers LANGUAGE_REQUIRED.
    For a Python entry, same_body lists definitions with matching code once names and docstrings go; null means none compared.

    Args:
        entry: symbol id
        language: py, ts, dart or all (required; there is no default)
        root: repository root; default is the git root of the working directory
        include_tests: also look among the test files (default false), and accept a test definition as the entry
    """
    return _reuse_call( "fetch_similar_impl", root, entry, language=language, include_tests=include_tests )


@mcp.tool
@offloaded_tool
def read_capability( names: list, root: Optional[ str ] = None ) -> dict:
    """
    Read capability pages from the code wiki by slug, with no model call; gives a receipt_id.

    Args:
        names: capability slugs, for example ["task-store"]
        root: repository root; default is the git root of the working directory
    """
    return _reuse_call( "read_capability_impl", root, names )


@mcp.tool
@offloaded_tool
def record_search( receipt_id: Optional[ str ] = None, entry: Optional[ str ] = None, extra_terms: Optional[ list ] = None,
                   language: Optional[ str ] = None, root: Optional[ str ] = None ) -> dict:
    """
    Search the tree for the nearest existing code and record the search. No model call.

    Run it before ruling that new code is distinct. It searches the working tree for three to six terms
    and returns the five nearest definitions and a search_id to cite. Read each candidate's source.
    Give exactly one of receipt_id and entry. An entry has no receipt, so it needs a language: py, ts, dart or all, with no default.

    Args:
        receipt_id: id returned by check_exists or fetch_similar
        entry: symbol id, when there is no receipt
        extra_terms: terms to add to the derived ones, three to six in all
        language: for an entry search only; py, ts, dart or all
        root: repository root; default is the git root of the working directory
    """
    return _reuse_call( "record_search_impl", root, receipt_id, entry, extra_terms, language, module="reuse_search" )


@mcp.tool
@offloaded_tool
def replay( receipt_id: str, root: Optional[ str ] = None ) -> dict:
    """
    Re-check a receipt_id: its stored result, a re-run on the frozen index, and one at HEAD.

    The frozen re-run tests that the receipt's inputs reproduce its result. The HEAD re-run tests
    whether the code or the model still agrees. A damaged or missing input answers with a named
    error and never a verdict.

    Args:
        receipt_id: id returned by another reuse tool
        root: repository root; default is the git root of the working directory
    """
    return _reuse_call( "replay_impl", root, receipt_id )


TOOLS = ( check_exists, fetch_similar, read_capability, record_search, replay )


if __name__ == "__main__":  # pragma: no cover - the stdio entry point; it blocks on stdin until the client closes it
    mcp.run()
