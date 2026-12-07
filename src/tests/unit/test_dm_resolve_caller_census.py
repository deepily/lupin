"""
Every place that can resolve a persona name is listed, so none skips the address rule.

The DM rule runs in front of `_resolve_dm_recipient`, and `match_persona` refuses to guess for "@".
A new caller of either, or of the guesser itself, must be looked at before it is added here.
The population is every tracked Python file under src, tests excluded. References are found by AST,
so a name passed around without being called counts too.
"""

import ast
import functools
import subprocess

import pytest

import cosa.utils.util as cu


NAMES = ( "_resolve_dm_recipient", "match_persona", "disambiguate_via_llm" )


@functools.lru_cache( maxsize=None )
def _references():
    """
    Which tracked non-test files refer to each watched name.

    Ensures:
        - returns ( { name: frozenset of paths under src }, number of files read )
        - a definition or an import line alone is not a reference
    """
    root  = cu.get_project_root()
    files = subprocess.run( [ "git", "-C", root, "ls-files", "src/*.py" ], capture_output=True, text=True, check=True ).stdout.split()
    files = [ f for f in files if "/tests/" not in f ]
    found = { name: set() for name in NAMES }
    for path in files:
        with open( f"{root}/{path}", encoding="utf-8" ) as handle: text = handle.read()
        if not any( name in text for name in NAMES ): continue
        for node in ast.walk( ast.parse( text ) ):
            used = node.id if isinstance( node, ast.Name ) else node.attr if isinstance( node, ast.Attribute ) else None
            if used in found: found[ used ].add( path[ len( "src/" ): ] )
    return { name: frozenset( paths ) for name, paths in found.items() }, len( files )


@pytest.mark.census
@pytest.mark.parametrize( "name, callers", [
    ( "_resolve_dm_recipient", { "cosa/rest/routers/dm.py" } ),
    ( "match_persona",         { "cosa/rest/routers/commons.py", "lupin_mcp/broadcast_handler.py" } ),
    ( "disambiguate_via_llm",  { "lupin_mcp/commons_persona_matcher.py" } ),
] )
def test_every_caller_that_can_resolve_a_name_is_listed( name, callers ):
    found, read = _references()
    assert read > 500, "the sweep read too few files to mean anything"
    assert found[ name ] == callers
