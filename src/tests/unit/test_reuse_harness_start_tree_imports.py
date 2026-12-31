"""No unit test that a start tree keeps imports a module that the start tree removes."""
import ast
import os

from cosa.repo.doc_lint import pool_builder
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import start_tree
from lupin_mcp.reuse_harness import worktree


def test_no_kept_unit_test_imports_a_removed_module():
    root    = os.environ[ "LUPIN_ROOT" ]
    tracked = pool_builder.run_git( root, [ "ls-files", "-z" ] ).decode( "utf-8" ).split( "\0" )[ :-1 ]
    gone    = set( start_tree.removed_paths( tracked, start_tree.CLIENT_PATHS, () ) )
    names   = start_tree.client_names( tracked, worktree.CLIENT_ROOT, worktree.HOST_FILES )
    pattern = start_tree.name_pattern( names )
    for path in tracked:
        if not path.startswith( start_tree.TEST_ROOTS ) or path in gone or not path.endswith( ".py" ): continue
        with open( os.path.join( root, path ), encoding="utf-8" ) as f:
            if start_tree.about_client( path, f.read(), pattern, worktree.CLIENT_ROOT, worktree.HOST_FILES ): gone.add( path )
    python  = [ path for path in tracked if path.startswith( "src/" ) and path.endswith( ".py" ) ]
    dotted  = { path[ 4:-3 ].replace( "/", "." ) for path in gone if path in python }
    stems   = { name.rsplit( ".", 1 )[ -1 ] for name in dotted } - { os.path.basename( path )[ :-3 ] for path in python if path not in gone }
    kept    = [ path for path in python if path.startswith( "src/tests/unit/" ) and path not in gone ]
    assert len( kept ) > 500 and dotted and stems

    broken = []
    for path in kept:
        with open( os.path.join( root, path ), encoding="utf-8" ) as f: module = ast.parse( f.read() )
        for node in module.body:
            if isinstance( node, ast.Import ): names = [ alias.name for alias in node.names ]
            elif isinstance( node, ast.ImportFrom ) and node.module: names = [ node.module ] + [ f"{node.module}.{alias.name}" for alias in node.names ]
            else: continue
            broken += [ f"{path} imports {name}" for name in names if name in dotted or name in stems ]
    assert not broken, "add these to start_tree.CLIENT_TOOL_TESTS: " + "; ".join( broken )


def test_every_named_description_is_a_tracked_file_that_both_arms_remove():
    root    = os.environ[ "LUPIN_ROOT" ]
    tracked = set( pool_builder.run_git( root, [ "ls-files", "-z" ] ).decode( "utf-8" ).split( "\0" )[ :-1 ] )
    named   = start_tree.CLIENT_DESCRIPTIONS
    assert named and not [ path for path in named if path not in tracked ], "a renamed file would stay in the start tree"
    for arm in arms.FIRST_PAIR:
        start = arms.start_of( arm )
        assert set( named ) <= set( start_tree.removed_paths( sorted( tracked ), start[ "remove_paths" ], start[ "start" ][ "spared" ] ) )
