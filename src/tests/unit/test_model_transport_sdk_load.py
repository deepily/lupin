"""
model_transport loads claude_agent_sdk only on the Claude route.

A host with agy and no SDK, such as the test VM's ~/.venv-lupin-mcp, must still import the module and call agy.

Isolation contract:
    - Each test runs a fresh copy of the module, loaded from its file under another name, so the shared
      module and its state are never touched.
    - A missing SDK is simulated by setting sys.modules["claude_agent_sdk"] to None, undone by monkeypatch.
    - No real agy and no model: agy calls go to FakeAgy, Claude calls to a stand-in query function.
    - No test touches a GPU, the network or a server.
"""
import asyncio
import importlib.util
import sys

import claude_agent_sdk
import pytest

from cosa.repo.doc_lint import model_transport as mt
from test_model_transport_per_repo import FakeAgy


def fresh_copy( monkeypatch, tmp_path, sdk_present ):
    """
    Load a new copy of model_transport from its file.

    Ensures:
        - with sdk_present False, importing claude_agent_sdk raises ImportError for the test's length
        - the copy's agy scratch folder is under tmp_path
    """
    if not sdk_present: monkeypatch.setitem( sys.modules, "claude_agent_sdk", None )
    spec = importlib.util.spec_from_file_location( "model_transport_fresh_copy", mt.__file__ )
    copy = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( copy )
    parent = tmp_path / "agy-scratch"
    parent.mkdir()
    copy.AGY_SCRATCH_PARENT = str( parent )
    return copy


@pytest.fixture
def agy_bin( tmp_path ):
    path = tmp_path / "agy"
    path.write_bytes( b"#!/bin/sh\n" )
    path.chmod( 0o755 )
    return str( path )


def sdk_globals( module ):
    """Ensures: returns the SDK names bound as globals of module."""
    return sorted( name for name in module.SDK_NAMES if name in vars( module ) )


def test_the_agy_route_imports_and_answers_with_no_sdk_installed( monkeypatch, tmp_path, agy_bin ):
    copy = fresh_copy( monkeypatch, tmp_path, sdk_present=False )
    fake = FakeAgy( answer="agy said" )
    copy.configure_agy( agy_bin, runner=fake )
    assert copy.complete_sync( "gemini-flash-next", "the system", "the user" ) == "agy said"
    assert [ c[ "model" ] for c in fake.calls ] == [ "gemini-flash-next" ]
    assert sdk_globals( copy ) == [] and sys.modules[ "claude_agent_sdk" ] is None


def test_the_claude_route_with_no_sdk_installed_raises_import_error( monkeypatch, tmp_path ):
    copy = fresh_copy( monkeypatch, tmp_path, sdk_present=False )
    with pytest.raises( ImportError ):
        copy.complete_sync( "claude-x", "s", "u", query_fn=lambda **kw: None )
    with pytest.raises( ImportError ):
        copy.TextBlock
    assert sdk_globals( copy ) == []


def test_the_claude_route_loads_the_sdk_on_its_first_call( monkeypatch, tmp_path ):
    copy = fresh_copy( monkeypatch, tmp_path, sdk_present=True )
    assert sdk_globals( copy ) == [], "importing the module must not load the SDK"
    seen = []

    async def query_fn( prompt, options ):
        seen.append( type( options ) )
        yield claude_agent_sdk.AssistantMessage( content=[ claude_agent_sdk.TextBlock( text="claude said" ) ], model=options.model )

    assert copy.complete_sync( "claude-x", "s", "u", query_fn=query_fn ) == "claude said"
    assert seen == [ claude_agent_sdk.ClaudeAgentOptions ]
    assert sdk_globals( copy ) == sorted( copy.SDK_NAMES )
    assert copy.sdk_query is claude_agent_sdk.query


def test_reading_an_sdk_name_from_the_module_loads_it_and_keeps_a_patched_one( monkeypatch, tmp_path ):
    copy = fresh_copy( monkeypatch, tmp_path, sdk_present=True )
    patched = object()
    copy.sdk_query = patched
    assert copy.TextBlock is claude_agent_sdk.TextBlock
    assert copy.sdk_query is patched, "a test's stand-in must survive the load"
    assert copy.ResultMessage is claude_agent_sdk.ResultMessage


def test_any_other_missing_name_is_an_attribute_error( monkeypatch, tmp_path ):
    copy = fresh_copy( monkeypatch, tmp_path, sdk_present=True )
    with pytest.raises( AttributeError, match="has no attribute 'no_such_name'" ):
        copy.no_such_name
    assert sdk_globals( copy ) == []
