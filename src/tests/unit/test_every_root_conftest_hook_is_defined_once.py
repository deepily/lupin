"""
Fail when src/conftest.py defines a name twice.

A second `def pytest_collectstart` silently replaces the first, so one guard's hook stops running with no error.
A clean git merge can produce exactly that.

Venue: :7999-eligible; reads one source file.
"""
import ast
import collections
import os

import cosa.utils.util as cu


def defined_twice( source ):
    """
    Name the module-level functions a source text defines more than once.

    Requires:
        - source is valid Python

    Ensures:
        - looks inside module-level if, try and with blocks too, since those also bind module names
        - returns a sorted list, empty when each name is defined once
    """
    names, pending = collections.Counter(), list( ast.parse( source ).body )
    while pending:
        node = pending.pop()
        if isinstance( node, ( ast.FunctionDef, ast.AsyncFunctionDef ) ): names[ node.name ] += 1
        elif not isinstance( node, ast.ClassDef ): pending.extend( ast.iter_child_nodes( node ) )
    return sorted( name for name, count in names.items() if count > 1 )


def test_every_hook_in_the_root_conftest_is_defined_once():
    with open( os.path.join( cu.get_project_root(), "src", "conftest.py" ), encoding="utf-8" ) as handle: source = handle.read()

    assert "def pytest_collectstart" in source, "read the wrong file, so this would check nothing"
    assert defined_twice( source ) == [ ]


def test_a_second_hook_of_one_name_is_found_even_inside_a_block():
    source = "def pytest_a(): pass\nif True:\n    def pytest_a(): pass\n\nclass K:\n    def pytest_b(): pass\ndef pytest_b(): pass\n"

    assert defined_twice( source ) == [ "pytest_a" ]
