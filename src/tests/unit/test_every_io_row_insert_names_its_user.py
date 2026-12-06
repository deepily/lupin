"""
Every production insert into input_and_output says who the row is for.

A cleanup check counts rows owned by test accounts, so a path that leaves the user out hides its rows from it.
The table's two arguments default to None, so a forgotten one raises nothing; this walk is what notices.

Venue: :7999 (unit, reads source with ast).
"""
import ast
import os

import cosa.utils.util as cu

SRC = os.path.join( cu.get_project_root(), "src" )

# the call name -> the keyword arguments each call of it must pass
REQUIRED = {
    "insert_io_row"     : ( "user_id", ),
    "insert_stt_io_row" : ( "user", ),
}
# the storage leaf is handed a whole row dict, and the dict keys are checked by the memory layer's own tests
ROW_SPLAT_FILE = os.path.join( "cosa", "memory", "input_and_output_table.py" )


def _production_files():
    for top in ( "cosa", "lupin_app", "lupin_cli", "lupin_mcp", "scripts" ):
        for folder, dirs, names in os.walk( os.path.join( SRC, top ) ):
            dirs[ : ] = [ d for d in dirs if d not in ( "tests", ".venv", "node_modules", "__pycache__" ) ]
            for name in names:
                if name.endswith( ".py" ): yield os.path.join( folder, name )


def _calls():
    for path in _production_files():
        with open( path, encoding="utf-8" ) as handle: source = handle.read()
        if "insert_io_row" not in source and "insert_stt_io_row" not in source: continue
        for node in ast.walk( ast.parse( source ) ):
            if not isinstance( node, ast.Call ): continue
            name = getattr( node.func, "attr", getattr( node.func, "id", None ) )
            if name in REQUIRED: yield os.path.relpath( path, SRC ), name, node


def test_every_production_insert_names_its_user():
    calls   = list( _calls() )
    assert len( calls ) >= 17, f"the walk found only {len( calls )} calls, too few to trust"
    missing = []
    for path, name, node in calls:
        passed = { k.arg for k in node.keywords }
        if None in passed and path == ROW_SPLAT_FILE: continue
        absent = [ a for a in REQUIRED[ name ] if a not in passed ]
        if absent: missing.append( f"{path}:{node.lineno} {name} lacks {', '.join( absent )}" )
    assert missing == [], "\n".join( missing )


def test_only_the_storage_leaf_passes_a_whole_row():
    splats = [ path for path, _, node in _calls() if any( k.arg is None for k in node.keywords ) ]
    assert splats == [ ROW_SPLAT_FILE ]
