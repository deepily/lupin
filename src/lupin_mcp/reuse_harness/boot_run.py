"""
The shared boot sequence of the run harness's two server checks.

The live check and the host check both cut a run tree and start the run's server.
They seed it, run the boot tests, stop the server and remove the tree.
This module holds that one sequence, with the stops in the same places.
Each check adds its own steps through the three hooks and keeps its own report fields.
"""
from lupin_mcp.reuse_harness import arms


def boot_and_test( spec, ports, check_tree=None, check_server=None, sample_seeded=None ):
    """
    Boot the run's server on its tree, run the boot tests, and clean up.

    Requires:
        - spec passes run.check_spec; ports are the real ports of that run
        - check_tree is None or takes ( path, config ), and runs once the tree is cut and before any server starts
        - check_server is None or takes the server handle, and runs once the server is up and before it is seeded
        - sample_seeded is None or takes the server handle, and runs once the server is seeded and before the tests

    Ensures:
        - the order is: tree, check_tree, server, check_server, seed, sample_seeded, boot tests, stop, remove tree
        - the server is stopped and the tree removed on every exit, the server first
        - returns { handle, outcome, checked, sampled }, where checked and sampled are what the two hooks returned, or None for a hook not given

    Raises:
        - whatever a port or a hook raises, after the cleanup
    """
    config = arms.build_session_config( spec[ "arm" ], spec[ "model_id" ] )
    path   = ports.worktree.create( spec[ "run_id" ], spec[ "server_commit" ], config[ "remove_paths" ], config[ "start" ] )
    try:
        if check_tree is not None: check_tree( path, config )
        handle = ports.server.start( spec[ "run_id" ], path )
        try:
            checked = check_server( handle ) if check_server is not None else None
            ports.server.seed( handle )
            sampled = sample_seeded( handle ) if sample_seeded is not None else None
            outcome = ports.boot_tests.run( handle, path, list( spec[ "test_ids" ] ) )
        finally:
            ports.server.stop( handle )
    finally:
        ports.worktree.remove( path )
    return { "handle" : handle, "outcome" : outcome, "checked" : checked, "sampled" : sampled }
