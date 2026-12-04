"""
Unit tests for the two helpers that replaced copied bodies.

They are reuse_mcp_server._reuse_call (the five reuse tool wrappers) and
reuse_flip._sweeper_factory (four sweeper builders).
"""

import asyncio
import json
import pathlib
import sys
from unittest.mock import patch

import pytest

import lupin_mcp.cosa_voice_mcp as cvm
from lupin_mcp import reuse_flip as rf
from lupin_mcp import reuse_mcp_server as rms
from lupin_mcp import reuse_pack as rp
from lupin_mcp import reuse_tools as rt


class TestReuseCall:

    def test_it_builds_the_context_for_root_and_calls_the_named_impl_with_args_then_ctx( self ):
        with patch.object( rt, "context_from_environment", return_value="CTX" ) as ctx_fn, \
             patch.object( rt, "replay_impl", return_value={ "ok": 1 } ) as impl:
            assert rms._reuse_call( "replay_impl", "/some/root", "rid" ) == { "ok": 1 }
        ctx_fn.assert_called_once_with( "/some/root" )
        impl.assert_called_once_with( "rid", "CTX" )

    def test_a_failing_context_answers_with_the_unavailable_dict( self ):
        with patch.object( rt, "context_from_environment", side_effect=RuntimeError( "boom" ) ):
            assert rms._reuse_call( "check_exists_impl", None, "need" ) == \
                   { "status": "error", "error": "REUSE_TOOLS_UNAVAILABLE", "detail": "RuntimeError: boom" }

    def test_a_failing_import_answers_with_the_unavailable_dict( self, monkeypatch ):
        import lupin_mcp
        monkeypatch.delattr( lupin_mcp, "reuse_tools" )
        monkeypatch.setitem( sys.modules, "lupin_mcp.reuse_tools", None )
        answer = rms._reuse_call( "check_exists_impl", None, "need" )
        assert answer["error"] == "REUSE_TOOLS_UNAVAILABLE" and answer["detail"].startswith( "ModuleNotFoundError" )

    @pytest.mark.parametrize( "tool, impl, arg_name, arg, given, sent", [
        ( "check_exists",    "check_exists_impl",    "need",       "a need",     { "language": "py" },                          { "language": "py", "include_tests": False } ),
        ( "check_exists",    "check_exists_impl",    "need",       "a need",     { "language": "py", "include_tests": True },   { "language": "py", "include_tests": True } ),
        ( "fetch_similar",   "fetch_similar_impl",   "entry",      "some.entry", { "language": "ts" },                          { "language": "ts", "include_tests": False } ),
        ( "fetch_similar",   "fetch_similar_impl",   "entry",      "some.entry", { "language": "ts", "include_tests": True },   { "language": "ts", "include_tests": True } ),
        ( "read_capability", "read_capability_impl", "names",      [ "page" ],   {},                                            {} ),
        ( "replay",          "replay_impl",          "receipt_id", "abc123",     {},                                            {} ),
    ] )
    def test_each_wrapper_sends_its_own_impl_root_and_first_argument( self, tool, impl, arg_name, arg, given, sent ):
        # the two search wrappers also send the language and include_tests they were given (false when not given), as keywords; the other two take none
        async def run():
            registered = await cvm.mcp.get_tool( tool )
            return await registered.run( { arg_name: arg, "root": "/r", **given } )
        with patch.object( rms, "_reuse_call", return_value={ "answer": tool } ) as call:
            result = asyncio.run( run() )
        assert result.structured_content == { "answer": tool }
        call.assert_called_once_with( impl, "/r", arg, **sent )

    def test_record_search_sends_its_five_arguments_and_the_search_module( self ):
        async def run():
            registered = await rms.mcp.get_tool( "record_search" )
            return await registered.run( { "receipt_id": "r1", "extra_terms": [ "a", "b", "c" ], "root": "/r" } )
        with patch.object( rms, "_reuse_call", return_value={ "answer": "rs" } ) as call:
            result = asyncio.run( run() )
        assert result.structured_content == { "answer": "rs" }
        call.assert_called_once_with( "record_search_impl", "/r", "r1", None, [ "a", "b", "c" ], None, module="reuse_search" )

    def test_a_module_other_than_reuse_tools_is_imported_by_name( self ):
        from lupin_mcp import reuse_search as rsearch
        with patch.object( rt, "context_from_environment", return_value="CTX" ), \
             patch.object( rsearch, "record_search_impl", return_value={ "ok": 2 } ) as impl:
            assert rms._reuse_call( "record_search_impl", "/r", "rid", module="reuse_search" ) == { "ok": 2 }
        impl.assert_called_once_with( "rid", "CTX" )

    def test_both_servers_register_the_same_five_tool_objects( self ):
        # the voice server and the standalone reuse server serve one set of tools, so a seat sees the same answers from either
        async def names( server ):
            return { name: tool for name, tool in ( await server.get_tools() ).items() if name in { t.name for t in rms.TOOLS } }
        alone, voice = asyncio.run( names( rms.mcp ) ), asyncio.run( names( cvm.mcp ) )
        assert sorted( alone ) == [ "check_exists", "fetch_similar", "read_capability", "record_search", "replay" ]
        assert all( voice[ name ] is alone[ name ] for name in alone )


class TestReuseToolDescriptions:

    FIXTURE = pathlib.Path( __file__ ).parent / "fixtures" / "reuse-tool-descriptions.json"

    def test_both_servers_describe_each_tool_word_for_word_as_the_voice_server_did( self ):
        # the fixture was captured from the five docstrings of cosa_voice_mcp.py at 97842174e, before the move
        expected = json.loads( self.FIXTURE.read_text( encoding="utf-8" ) )
        assert sorted( expected ) == [ "check_exists", "fetch_similar", "read_capability", "record_search", "replay" ]
        async def descriptions( server ):
            return { name: ( await server.get_tool( name ) ).description for name in expected }
        assert asyncio.run( descriptions( rms.mcp ) ) == expected
        assert asyncio.run( descriptions( cvm.mcp ) ) == expected

    @pytest.mark.parametrize( "tool, phrase", [
        ( "check_exists",    "never a guess" ),
        ( "check_exists",    "read the nearest entries first" ),
        ( "fetch_similar",   "Read each one. null means nothing was compared." ),
        ( "read_capability", "No model call; returns the page text and a receipt_id." ),
        ( "record_search",   "Run it before ruling that new code is distinct." ),
        ( "replay",          "A damaged or missing input answers with a named" ),
    ] )
    def test_each_description_keeps_a_literal_of_its_guidance( self, tool, phrase ):
        # a literal, so a fixture rewritten together with the module still goes red
        assert phrase in asyncio.run( rms.mcp.get_tool( tool ) ).description


class TestSweeperFactory:

    @pytest.fixture
    def sent( self ):
        with patch.object( rp, "sweep_packed", return_value="SWEPT" ) as sweep:
            yield sweep

    @pytest.mark.parametrize( "builder, key_mode, kind", [
        ( rf.repeat_sweeper,      "stage1", None ),
        ( rf.repeat_pair_sweeper, "stage1", "pair" ),
        ( rf.replay_sweeper,      "replay", None ),
        ( rf.replay_pair_sweeper, "replay", "pair" ),
    ] )
    def test_each_builder_sweeps_in_its_key_mode_and_kind( self, sent, builder, key_mode, kind ):
        sweeper = builder( 4, 5, 3, breaker="B" )
        assert sweeper( "ctx", "need", [ "e" ], frozen=True, template="t", model="m", gaps="g" ) == "SWEPT"
        kwargs = sent.call_args.kwargs
        assert sent.call_args.args == ( "ctx", "need", [ "e" ], 4 )
        assert ( kwargs["workers"], kwargs["key_mode"], kwargs["run_index"], kwargs["breaker"] ) == ( 5, key_mode, 3, "B" )
        assert ( kwargs["template"], kwargs["model"], kwargs["frozen"], kwargs["gaps"] ) == ( "t", "m", True, "g" )
        if kind is None: assert "kind" not in kwargs
        else:            assert kwargs["kind"] == kind

    @pytest.mark.parametrize( "builder", [ rf.repeat_sweeper, rf.repeat_pair_sweeper, rf.replay_sweeper, rf.replay_pair_sweeper ] )
    def test_each_builder_refuses_a_bad_run_index_before_anything_is_sent( self, sent, builder ):
        with pytest.raises( ValueError, match="run_index of 1 or more" ):
            builder( 4, 5, 0 )
        sent.assert_not_called()

    def test_a_shape_is_passed_on_and_checked_with_the_kind_and_a_missing_shape_is_not_passed( self, sent ):
        assert rf.replay_sweeper( 4, 5, 3, shape=rp.SHAPE_WHOLE )( "ctx", "need", [ "e" ] ) == "SWEPT"
        assert sent.call_args.kwargs[ "shape" ] == rp.SHAPE_WHOLE
        rf.replay_sweeper( 4, 5, 3 )( "ctx", "need", [ "e" ] )
        assert "shape" not in sent.call_args.kwargs
        with patch.object( rp, "_check_sweep_args" ) as check:
            rf.replay_sweeper( 4, 5, 1, shape=rp.SHAPE_WHOLE )
            rf.replay_pair_sweeper( 4, 5, 1, shape=rp.SHAPE_WHOLE )
        assert [ c.args for c in check.call_args_list ] == [ ( 4, 5, "replay", 1, "choice", rp.SHAPE_WHOLE ), ( 4, 5, "replay", 1, "pair", rp.SHAPE_WHOLE ) ]
        with pytest.raises( ValueError, match="shape" ): rf.replay_pair_sweeper( 4, 5, 1, shape=rp.SHAPE_WHOLE )

    def test_the_checker_is_given_the_key_mode_and_kind( self ):
        with patch.object( rp, "_check_sweep_args" ) as check:
            rf.replay_pair_sweeper( 4, 5, 1 )
            rf.repeat_sweeper( 4, 5, 1 )
        assert [ c.args for c in check.call_args_list ] == [ ( 4, 5, "replay", 1, "pair" ), ( 4, 5, "stage1", 1 ) ]
