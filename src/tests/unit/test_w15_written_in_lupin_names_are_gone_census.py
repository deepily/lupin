"""
The written-in Lupin names the second-repo plan lists are gone from the code.

Each check reads the source's syntax tree, so a name in a docstring or a comment does not count.
Each check has a positive control: the same check finds the name in the line as it stood before.
The coupling census prints a report and exits 0, so it cannot stand in for these.

Venue: :7999-eligible. Reads source files only.
"""
import ast
import os

import pytest

import cosa.utils.util as cu


def code_strings( source ):
    """Ensures: returns the source's non-docstring string constants, f-string parts included."""
    tree = ast.parse( source )
    docs = set()
    for node in ast.walk( tree ):
        if isinstance( node, ( ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef ) ) and node.body:
            first = node.body[ 0 ]
            if isinstance( first, ast.Expr ) and isinstance( first.value, ast.Constant ): docs.add( id( first.value ) )
    return [ n.value for n in ast.walk( tree ) if isinstance( n, ast.Constant ) and isinstance( n.value, str ) and id( n ) not in docs ]


def assigned_text( source, name ):
    """Ensures: returns the string a module-level `name = "..."` assigns, or None."""
    for node in ast.parse( source ).body:
        if isinstance( node, ast.Assign ) and any( getattr( t, "id", None ) == name for t in node.targets ) and isinstance( node.value, ast.Constant ):
            return node.value.value
    return None


def constant( name ): return lambda source: assigned_text( source, name ) == "lupin"


def text( part ): return lambda source: any( part in s for s in code_strings( source ) )


def notice_without_repo( source ):
    """Ensures: returns True when a notice's opening f-string formats no `repo` value."""
    for node in ast.walk( ast.parse( source ) ):
        if not isinstance( node, ast.JoinedStr ) or not isinstance( node.values[ 0 ], ast.Constant ): continue
        if not node.values[ 0 ].value.startswith( ( "The duplicate check ", "The daily duplicate check ", "Duplicate check " ) ): continue
        if not any( isinstance( v, ast.FormattedValue ) and getattr( v.value, "id", None ) == "repo" for v in node.values ): return True
    return False


def sender_project( source ):
    """Ensures: returns True when a dict literal sends the string "lupin" as sender_project."""
    for node in ast.walk( ast.parse( source ) ):
        if isinstance( node, ast.Dict ):
            for key, value in zip( node.keys, node.values ):
                if getattr( key, "value", None ) == "sender_project" and getattr( value, "value", None ) == "lupin": return True
    return False


def joined_wiki_path( source ):
    """Ensures: returns True when a function joins "src", "docs", "wiki" onto a root."""
    return any( isinstance( n, ast.Call ) and getattr( n.func, "attr", None ) == "join" and [ getattr( a, "value", None ) for a in n.args[ 1: ] ] == [ "src", "docs", "wiki" ]
                for f in ast.walk( ast.parse( source ) ) if isinstance( f, ast.FunctionDef ) for n in ast.walk( f ) )


# ( file, what is looked for, the check, the line as it stood before the removal )
GONE = [
    ( "lupin_mcp/duplicate_check_filing.py",    "PROJECT = lupin",          constant( "PROJECT" ),        'PROJECT = "lupin"' ),
    ( "lupin_mcp/duplicate_check_filing.py",    "[LUPIN] in a title",       text( "[LUPIN]" ),            'title = f"[LUPIN] Duplicate check {day}"' ),
    ( "cosa/rest/job_service.py",               "MARK_PROJECT = lupin",     constant( "MARK_PROJECT" ),   'MARK_PROJECT = "lupin"' ),
    ( "lupin_mcp/duplicate_check_status.py",    "REPO = lupin",             constant( "REPO" ),           'REPO = "lupin"' ),
    ( "lupin_mcp/duplicate_check_daily.py",     "a notice naming no repo",  notice_without_repo, 'x = f"The duplicate check {mode} run failed"' ),
    ( "lupin_mcp/duplicate_check_daily.py",     "a link with no repo",      text( "/app/duplicate-check)" ), 'link = f"[Open the status page](/app/duplicate-check)\\n\\n"' ),
    ( "lupin_mcp/duplicate_check_daily.py",     "the lupin notice sender",  text( "claude.code@lupin.deepily.ai#duplicate-check-daily" ), 'send( "claude.code@lupin.deepily.ai#duplicate-check-daily" )' ),
    ( "cosa/repo/symindex/librarian_tick.py",   "sender_project lupin",     sender_project,               'post( { "sender_project": "lupin" } )' ),
    ( "cosa/repo/symindex/librarian_tick.py",   "a joined wiki path",       joined_wiki_path,             'def main():\n    return os.path.join( root, "src", "docs", "wiki" )' ),
    ( "cosa/repo/symindex/librarian_tick.py",   "the lupin owner keys",     text( "wiki librarian owner persona" ), 'OWNER_KEY = "wiki librarian owner persona"' ),
]


@pytest.mark.parametrize( "path, what, found, before", GONE, ids=[ f"{p.rsplit( '/', 1 )[ 1 ]}: {w}" for p, w, _, _ in GONE ] )
def test_the_written_in_name_is_gone_and_the_check_finds_it_in_the_old_line( path, what, found, before ):
    assert found( before ), f"the check for {what} cannot find the old line, so it proves nothing"
    with open( os.path.join( cu.get_project_root(), "src", path ), encoding="utf-8" ) as handle: assert not found( handle.read() ), f"{what} is still in {path}"
