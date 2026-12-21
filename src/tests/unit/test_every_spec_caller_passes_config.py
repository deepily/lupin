"""
Census of the symbol index's spec callers: each passes configuration and repo name.

A caller that leaves them out reads no `external repo <name> index *` key and silently detects.
A call of `build` or `ensure` with no spec is covered by build.py's own calls, which this census reads.

Venue: :7999-eligible. Reads tracked source only.
"""
import ast
import subprocess

import cosa.utils.util as cu

SPEC_MODULE = "cosa.repo.symindex.spec"
NAMES       = ( "spec_for", "tests_spec" )
# Detection on purpose: the proof and labelling tools run over scratch copies.
ALLOWED     = { "src/cosa/repo/duplicate_check/proof/label_prep.py": 1,
                "src/cosa/repo/duplicate_check/proof/plant.py": 1, "src/cosa/repo/duplicate_check/proof/proof_cli.py": 1 }
PASSING     = { "src/cosa/agents/process_explainer/code_check.py": 1, "src/cosa/repo/duplicate_check/extract.py": 1, "src/cosa/repo/duplicate_check/proof/label_prep.py": 2,
                "src/cosa/repo/symindex/__main__.py": 1, "src/cosa/repo/symindex/build.py": 2, "src/lupin_mcp/reuse_merge_gate.py": 1,
                "src/lupin_mcp/reuse_needset/smoke.py": 1, "src/lupin_mcp/reuse_outcome.py": 1, "src/lupin_mcp/reuse_search.py": 1,
                "src/lupin_mcp/reuse_tools.py": 3 }


def spec_calls( source ):
    """
    List the calls a module makes to the spec module's spec_for and tests_spec.

    Ensures:
        - returns the ast.Call nodes whose function was imported from SPEC_MODULE, by name or through a module alias
        - a function of the same name from another module is not listed
    """
    tree    = ast.parse( source )
    direct  = set()
    modules = set()
    for node in ast.walk( tree ):
        if not isinstance( node, ast.ImportFrom ): continue
        for alias in node.names:
            if node.module == SPEC_MODULE and alias.name in NAMES: direct.add( alias.asname or alias.name )
            if f"{node.module}.{alias.name}" == SPEC_MODULE: modules.add( alias.asname or alias.name )
    found = []
    for node in ast.walk( tree ):
        if not isinstance( node, ast.Call ): continue
        f = node.func
        if isinstance( f, ast.Name ) and f.id in direct: found.append( node )
        if isinstance( f, ast.Attribute ) and f.attr in NAMES and isinstance( f.value, ast.Name ) and f.value.id in modules: found.append( node )
    return found


def passes( call ):
    """Ensures: True when the call unpacks repo_keys, or gives both a configuration and a name."""
    for arg in call.args:
        if isinstance( arg, ast.Starred ) and isinstance( arg.value, ast.Call ):
            f = arg.value.func
            if getattr( f, "id", None ) == "repo_keys" or getattr( f, "attr", None ) == "repo_keys": return True
    return len( call.args ) + len( [ k for k in call.keywords if k.arg in ( "config", "name" ) ] ) >= 3 and not any( isinstance( a, ast.Starred ) for a in call.args )


def census():
    """Ensures: returns ( { path: bare calls }, { path: keyed calls } ) over non-test source."""
    root  = cu.get_project_root()
    files = subprocess.run( [ "git", "ls-files", "--cached", "--others", "--exclude-standard", "src" ], cwd=root, capture_output=True, text=True, check=True ).stdout.split()
    bare, keyed = {}, {}
    for rel in files:
        if not rel.endswith( ".py" ) or "/tests/" in rel or "/.venv/" in rel or rel == "src/cosa/repo/symindex/spec.py": continue
        with open( f"{root}/{rel}", encoding="utf-8" ) as handle: source = handle.read()
        for call in spec_calls( source ):
            into = keyed if passes( call ) else bare
            into[ rel ] = into.get( rel, 0 ) + 1
    return bare, keyed


def test_every_spec_caller_passes_config():
    bare, keyed = census()
    assert keyed == PASSING
    assert bare == ALLOWED


def test_the_census_sees_a_bare_call_a_keyed_call_and_ignores_a_namesake():
    source = ( "from cosa.repo.symindex.spec import spec_for, tests_spec as ts\nfrom cosa.repo.symindex import spec as sp\n"
               "spec_for( r )\nts( r, c )\nsp.spec_for( r, *sp.repo_keys( r ) )\nts( r, config=c, name=n )\nspec_for( r, c, n )\nspec_for( r, *other( r ) )\n" )
    assert [ passes( c ) for c in sorted( spec_calls( source ), key=lambda c: c.lineno ) ] == [ False, False, True, True, True, False ]
    assert spec_calls( "from lupin_mcp.reuse_stage2_run import spec_for\nspec_for( 1, 2 )\n" ) == []
