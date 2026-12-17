"""
Checks that the voice-agent skill still describes the code.

The skill points at real files and names instead of copying them. Each path it cites must exist.
Each code name it uses must still be defined in the file that its list of names gives.

Venue: :7999-eligible. It reads tracked files and nothing else.
"""

import ast
import os
import re

import pytest

import cosa.utils.util as cu

SKILL_DIR = ".claude/skills/agentic-voice-workflow"
PATH_RE   = re.compile( r"(?:src|\.claude)/[\w./-]+" )
CODE_RE   = re.compile( r"`([^`\n]+)`" )
NAME_RE   = re.compile( r"_*[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*" )
# Python's own names, a module, a folder and a keyword argument: shaped like code names, defined in no one file.
NOT_DEFINED_IN_A_FILE = { "ThreadPoolExecutor", "TypeError", "ValueError", "get_running_loop", "run_coroutine_threadsafe", "cosa_interface", "job_id", "node_modules", "to_thread" }


def _read( path ):
    with open( f"{cu.get_project_root()}/{path}", encoding="utf-8" ) as f: return f.read()


def _skill_text():
    """The skill and its page on voice routing, the two parts a builder follows."""
    return _read( f"{SKILL_DIR}/SKILL.md" ) + _read( f"{SKILL_DIR}/references/voice-routing.md" )


def _names_text():
    return _read( f"{SKILL_DIR}/references/names.md" )


def _paths( text ):
    """Every repo path the text cites, with no period left on the end."""
    return sorted( { path.rstrip( "." ) for path in PATH_RE.findall( text ) } )


def _table_rows( table ):
    """The table as { file: ( names, values ) }."""
    rows = { }
    for line in table.splitlines():
        cells = [ cell.strip() for cell in line.strip().strip( "|" ).split( "|" ) ]
        if len( cells ) != 3 or not cells[ 0 ].startswith( "`src/" ): continue
        rows[ cells[ 0 ].strip( "`" ) ] = ( CODE_RE.findall( cells[ 1 ] ), CODE_RE.findall( cells[ 2 ] ) )
    return rows


def _defined_names_and_values( source ):
    """The names a Python source defines, arguments and attributes included, and its strings."""
    names, values = set(), set()
    for node in ast.walk( ast.parse( source ) ):
        if isinstance( node, ( ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef ) ): names.add( node.name )
        elif isinstance( node, ast.Name ) and isinstance( node.ctx, ast.Store ):        names.add( node.id )
        elif isinstance( node, ast.Attribute ) and isinstance( node.ctx, ast.Store ):   names.add( node.attr )
        elif isinstance( node, ast.arg ):                                               names.add( node.arg )
        elif isinstance( node, ast.Constant ) and isinstance( node.value, str ):        values.add( node.value )
    return names, values


def _code_names( body ):
    """
    The code names the body uses in backticks.

    A name counts when it has an underscore or an inner capital, so plain words such as `high` do not.
    """
    found = set()
    for span in CODE_RE.findall( body ):
        if "/" in span or span.startswith( "PYTHONPATH" ) or "…" in span: continue
        for name in NAME_RE.findall( span ):
            if "_" in name or re.search( r"[a-z][A-Z]", name ): found.add( name )
    return found - NOT_DEFINED_IN_A_FILE


def _missing_definitions( rows, read ):
    """The "file: word" pairs for each name or value that its file lacks."""
    missing = [ ]
    for path, wanted in rows.items():
        held = _defined_names_and_values( read( path ) )
        missing += [ f"{path}: {word}" for words, present in zip( wanted, held ) for word in words if word not in present ]
    return missing


def test_every_path_the_skill_cites_exists():
    paths = _paths( _skill_text() + _names_text() )
    assert len( paths ) > 20, f"only {len( paths )} paths were found, so the pattern no longer reads the skill"
    missing = [ path for path in paths if not os.path.exists( f"{cu.get_project_root()}/{path}" ) ]
    assert missing == [ ], f"the skill cites paths that are gone: {missing}"


def test_every_name_and_value_in_the_table_is_in_its_file():
    rows = _table_rows( _names_text() )
    assert len( rows ) > 10, f"only {len( rows )} table rows were read, so the table's shape has changed"
    empty = [ path for path, ( names, values ) in rows.items() if not names and not values ]
    assert empty == [ ], f"a row names nothing: {empty}"
    missing = _missing_definitions( rows, _read )
    assert missing == [ ], f"the skill names things their files no longer define: {missing}"


def test_every_code_name_the_skill_uses_is_in_the_table():
    listed = { word for wanted in _table_rows( _names_text() ).values() for words in wanted for word in words }
    used   = _code_names( _skill_text() )
    assert len( used ) > 20, f"only {len( used )} code names were found, so the pattern no longer reads the skill"
    assert used <= listed, f"add these to the skill's table of names, with their files: {sorted( used - listed )}"


def test_a_renamed_definition_is_reported_with_its_file():
    rows = { "a.py": ( [ "kept", "renamed" ], [ "said", "unsaid" ] ), "b.py": ( [ "Field" ], [ ] ) }
    code = { "a.py": "def kept(): return 'said'\ndef new_name(): return renamed\n", "b.py": "class Box:\n    Field : int = 1\n" }
    assert _missing_definitions( rows, code.get ) == [ "a.py: renamed", "a.py: unsaid" ]


@pytest.mark.parametrize( "body, names", [
    ( "Call `set_dispatch_context` now.",                      { "set_dispatch_context" } ),
    ( "Use `ask_confirmation( default=\"yes\" )` with care.",  { "ask_confirmation" } ),
    ( "Subclass `JobKind`; priority is `high`.",               { "JobKind" } ),
    ( "Read `src/cosa/agents/demo_builder/job.py`.",           set() ),
] )
def test_code_names_are_told_from_plain_words_and_paths( body, names ):
    assert _code_names( body ) == names
