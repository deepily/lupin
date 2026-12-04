"""
The approved-job door never looks up an operator.

The card goes to the recipient the session names. The server must not resolve one from a developer's
environment. This guard reads the syntax tree of every module on the door's path list. It fails on a
call to, or any import of, `resolve_target_user` or `resolve_operator_account`. Importing the name is
refused as well as calling it. `calls_in` sees only a bare name or an attribute call, and an aliased
import would call it under another name.

Named limit: a helper in another module that calls either name on the door's behalf is not seen.
The list also holds the answer-door hook's module and `src/lupin_app/main.py`, which holds the timed start
pass's loop. The pass itself, `run_start_pass`, is in `src/cosa/rest/approved_jobs.py`.
"""

import ast
import pathlib
import shutil

import pytest

import cosa.utils.util as cu
from cosa.repo.labelling.call_sites import calls_in

FORBIDDEN    = ( "resolve_target_user", "resolve_operator_account" )
DOOR_MODULES = ( "src/cosa/rest/approved_jobs.py", "src/cosa/rest/routers/approved_jobs.py",
                 "src/cosa/rest/routers/notifications.py", "src/lupin_app/main.py" )


def operator_lookups( path ):
    """
    Every call to or import of a forbidden name in one module.

    Requires:
        - path is a readable Python file

    Ensures:
        - returns "<path>:<line> call <name>" and "<path>:<line> import <name>" strings, in line order
        - an import counts whatever it is bound as, so `import ... as other` is found

    Raises:
        - SyntaxError when the file does not parse, so a broken module is red, never an empty list
    """
    source   = pathlib.Path( path ).read_text( encoding="utf-8" )
    tree     = ast.parse( source, filename=str( path ) )
    findings = [ ]
    for name in FORBIDDEN:
        findings += [ ( line, f"{path}:{line} call {name}" ) for line in calls_in( source, name ) ]
    for node in ast.walk( tree ):
        if isinstance( node, ( ast.Import, ast.ImportFrom ) ):
            for alias in node.names:
                if alias.name.split( "." )[ -1 ] in FORBIDDEN:
                    findings.append( ( node.lineno, f"{path}:{node.lineno} import {alias.name}" ) )
    return [ text for _, text in sorted( findings ) ]


@pytest.mark.census
def test_every_door_module_exists_parses_and_never_looks_up_an_operator():
    root  = pathlib.Path( cu.get_project_root() )
    found = [ ]
    for rel in DOOR_MODULES:
        path = root / rel
        assert path.is_file(), f"{rel} is on the door's path list but does not exist"
        found += operator_lookups( path )
    assert len( DOOR_MODULES ) == 4
    assert found == [ ], f"the approved-job door must not look up an operator: {found}"


@pytest.fixture
def planted( tmp_path ):
    """A copy of the door's router module that a control can plant a defect in."""
    copy = tmp_path / "approved_jobs.py"
    shutil.copy( pathlib.Path( cu.get_project_root() ) / DOOR_MODULES[ 1 ], copy )
    assert operator_lookups( copy ) == [ ]
    return copy


def test_a_planted_direct_call_is_found( planted ):
    planted.write_text( planted.read_text() + "\n\ndef _leak():\n    return user_service.resolve_operator_account()\n" )
    found = operator_lookups( planted )
    assert len( found ) == 1 and found[ 0 ].endswith( "call resolve_operator_account" )


def test_a_planted_aliased_import_is_found( planted ):
    planted.write_text( "from lupin_cli.notifications.notification_models import resolve_target_user as who\n" + planted.read_text() )
    found = operator_lookups( planted )
    assert found == [ f"{planted}:1 import resolve_target_user" ]


def test_a_planted_module_import_of_the_name_is_found( planted ):
    planted.write_text( "import cosa.rest.user_service.resolve_operator_account\n" + planted.read_text() )
    assert operator_lookups( planted ) == [ f"{planted}:1 import cosa.rest.user_service.resolve_operator_account" ]


def test_a_planted_syntax_error_is_red_not_empty( planted ):
    planted.write_text( planted.read_text() + "\ndef broken(:\n" )
    with pytest.raises( SyntaxError ):
        operator_lookups( planted )


@pytest.mark.parametrize( "rel", DOOR_MODULES )
def test_a_call_planted_in_any_listed_module_is_found( rel, tmp_path ):
    copy = tmp_path / pathlib.Path( rel ).name
    shutil.copy( pathlib.Path( cu.get_project_root() ) / rel, copy )
    assert operator_lookups( copy ) == [ ]
    copy.write_text( copy.read_text() + "\n\ndef _leak():\n    return resolve_target_user()\n" )
    assert [ line.split( " ", 1 )[ 1 ] for line in operator_lookups( copy ) ] == [ "call resolve_target_user" ]
