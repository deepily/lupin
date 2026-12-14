"""
No module under cosa.utils imports lupin_mcp. The dependency runs the other way.
"""
import ast
import os

import pytest

import cosa.utils.util as cu

UTILS_DIR = os.path.join( cu.get_project_root(), "src", "cosa", "utils" )
FORBIDDEN = "lupin_mcp"


def _lupin_mcp_imports( source ):
    """
    Return the line numbers of source that import lupin_mcp.

    Requires:
        - source is Python source text

    Ensures:
        - counts `import` and `from` statements at any depth, so one inside a function body counts
        - counts `importlib.import_module` and `__import__` of a literal module name
        - a docstring, a comment or an argv string that only names lupin_mcp does not count
    """
    lines = []
    for node in ast.walk( ast.parse( source ) ):
        names = []
        if isinstance( node, ast.Import ): names = [ a.name for a in node.names ]
        elif isinstance( node, ast.ImportFrom ): names = [ node.module or "" ]
        elif isinstance( node, ast.Call ) and node.args and isinstance( node.args[ 0 ], ast.Constant ):
            if getattr( node.func, "attr", getattr( node.func, "id", "" ) ) in ( "import_module", "__import__" ): names = [ str( node.args[ 0 ].value ) ]
        if any( n.split( "." )[ 0 ] == FORBIDDEN for n in names ): lines.append( node.lineno )
    return sorted( lines )


def test_no_cosa_utils_module_imports_lupin_mcp():
    paths = sorted( os.path.join( d, f ) for d, _, files in os.walk( UTILS_DIR ) for f in files if f.endswith( ".py" ) )
    assert os.path.join( UTILS_DIR, "polling.py" ) in paths and len( paths ) > 20
    found = {}
    for path in paths:
        with open( path, encoding="utf-8" ) as handle: lines = _lupin_mcp_imports( handle.read() )
        if lines: found[ os.path.relpath( path, UTILS_DIR ) ] = lines
    assert not found, f"cosa.utils must not import {FORBIDDEN}. Move the code into cosa.utils or pass it in: {found}"


@pytest.mark.parametrize( "source", [
    "import lupin_mcp",
    "import os, lupin_mcp.commons_store as cs",
    "from lupin_mcp.reuse_harness.commands import run_command",
    "def f():\n    from lupin_mcp import reuse_tools",
    "importlib.import_module( 'lupin_mcp.job_summary' )",
    "__import__( 'lupin_mcp' )",
] )
def test_the_scan_sees_each_way_of_importing_it( source ):
    assert len( _lupin_mcp_imports( source ) ) == 1


@pytest.mark.parametrize( "source", [
    '"""Reuses lupin_mcp.reuse_harness."""',
    "argv = [ python, '-m', 'lupin_mcp.cron_switch_read' ]",
    "from cosa.utils.polling import poll_until",
    "from . import util",
    "import_module( name )",
    "print( 'lupin_mcp' )",
] )
def test_the_scan_ignores_a_name_that_imports_nothing( source ):
    assert _lupin_mcp_imports( source ) == []
