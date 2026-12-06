"""
The decorator that runs a blocking MCP tool handler off the event loop.

It lived in cosa_voice_mcp.py until the reuse tools moved to their own server
(reuse_mcp_server.py), which needs it without importing the voice server.
"""

import functools

import anyio


def offloaded_tool( fn ):
    """
    Register a blocking sync handler as an async tool that runs in a worker thread.

    FastMCP runs a sync tool on the event loop, so one long call stops a stdio server reading any other.
    An async def whose body still blocks changes nothing; the to_thread call is what frees the loop.
    Apply it to handlers that can wait for a person; the caller waits as long as before.

    Requires:
        - fn is a synchronous callable, never a coroutine function

    Ensures:
        - returns a coroutine function with fn's __doc__, __name__ and signature, so the tool schema is unchanged
        - awaiting it runs fn in a worker thread and returns fn's return value
        - exceptions raised by fn reach the awaiting caller unchanged
        - the wrapper carries `.sync`, the original callable, for in-process callers already on a thread
        - cancellation is as before: to_thread.run_sync is not cancellable, so an abandoned ask runs to its own timeout
    """
    @functools.wraps( fn )
    async def _async( *args, **kwargs ):
        return await anyio.to_thread.run_sync( functools.partial( fn, *args, **kwargs ) )

    # Explicit escape hatch, not an attribute-fishing fallback: an in-process caller
    # already on a thread (self_respin_core._default_ask) needs the sync callable and
    # must fail loudly if this helper ever stops providing it.
    _async.sync = fn
    return _async
