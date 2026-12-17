"""The plain message for a job that meets newer code than its server, on real stale imports."""

import importlib
import sys

import pytest

from cosa.agents.shared import stale_server
from cosa.agents.shared.stale_server import describe_failure


@pytest.fixture
def stale( tmp_path, monkeypatch ):
    """Load a module, rewrite its file, and return what importing a name from it raises."""
    monkeypatch.syspath_prepend( str( tmp_path ) )
    path = tmp_path / "stale_probe_module.py"

    def build( after, name="fresh" ):
        path.write_text( "old = 1\n", encoding="utf-8" )
        importlib.invalidate_caches()
        importlib.import_module( "stale_probe_module" )
        if after is None: path.unlink()
        else: path.write_bytes( after )
        with pytest.raises( ImportError ) as caught: exec( f"from stale_probe_module import {name}", {} )
        return caught.value

    yield build
    sys.modules.pop( "stale_probe_module", None )


@pytest.mark.parametrize( "source", [ b"def fresh(): pass\n", b"async def fresh(): pass\n", b"old = 1\nclass fresh( object ): pass\n", b"fresh = 2\n", b"fresh: int = 2\n" ] )
def test_a_name_the_file_has_and_the_server_has_not_asks_for_a_restart( stale, source ):
    assert describe_failure( stale( source ) ) == (
        "Restart the server, then try again: it is running older code than the files on disk. stale_probe_module now has fresh." )


@pytest.mark.parametrize( "source", [ b"old = 1\n", b"def fresher(): pass\n", b"    fresh = 2\n", b"use( fresh )\n", b"class Other:\n    def fresh( self ): pass\n", b"\xff\xfe", None ] )
def test_a_name_the_file_does_not_have_keeps_pythons_own_message( stale, source ):
    error = stale( source )
    assert describe_failure( error ) == str( error ) and "cannot import name" in str( error )


@pytest.mark.parametrize( "error", [ ValueError( "bad" ), ImportError( "No module named x" ), RuntimeError( f"cannot import name 'describe_failure' from 'x' ({stale_server.__file__})" ),
    ImportError( "cannot import name 'x' from 'x' (a\0b)" ), ImportError( "cannot import name 'x' from 'x' (\ud800)" ) ], ids=( "value", "missing-module", "not-an-import", "null-byte", "surrogate" ) )
def test_any_other_failure_keeps_its_own_words( error ):
    assert describe_failure( error ) == str( error )
