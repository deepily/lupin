"""
The tools-on probe: its prompt, its options, its reading of a stream and its rulings.

Most streams here are built in the test from the SDK's own message classes. One test group replays the stream captured from a real run of the agent.
"""
import asyncio
import json
import pathlib

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ThinkingBlock, ToolUseBlock

from cosa.repo.doc_lint import model_transport as mt
from lupin_mcp.reuse_needset import agent_probe as ap
from lupin_mcp.reuse_needset import errors as er
from tests.helpers import probe_recapture as rc
from tests.helpers import sdk_stream_capture as cap

SHORTLIST = [ { "id": "pkg.a.f", "file": "pkg/a.py", "p": 0.9, "text": "SECRET SUMMARY" }, { "id": "pkg.b.g", "file": "pkg/b.py", "p": 0.4, "text": "OTHER SUMMARY" } ]
RESULT    = { "shortlist": SHORTLIST, "verdict": "REUSE" }
GOOD      = "RULING pkg.a.f :: DUPLICATE\nRULING pkg.b.g :: DISTINCT it does another job"


def assistant( *blocks ): return AssistantMessage( content=list( blocks ), model="m" )


def done( error=False ): return ResultMessage( subtype="success", duration_ms=1, duration_api_ms=1, is_error=error, num_turns=1, session_id="s", result="r" if error else None )


def read( path, **given ): return ToolUseBlock( id="t", name="Read", input={ "file_path": path, **given } )


def stream_of( *messages_per_call ):
    """Return a query function that plays one list of messages per call and counts the calls."""
    calls = []

    async def query( prompt, options ):
        calls.append( ( prompt, options ) )
        for m in messages_per_call[ len( calls ) - 1 ]: yield m

    query.calls = calls
    return query


def test_the_prompt_names_the_need_and_each_candidate_without_its_summary_text():
    prompt = ap.build_prompt( "Add up numbers.", RESULT )
    assert "Need: Add up numbers." in prompt and '"id": "pkg.a.f"' in prompt and '"id": "pkg.b.g"' in prompt and '"file": "pkg/a.py"' in prompt
    assert "SECRET SUMMARY" not in prompt and "OTHER SUMMARY" not in prompt and "REUSE" not in prompt
    assert prompt.startswith( ap.INSTRUCTION )
    assert prompt.splitlines()[ -2: ] == [ '{"file": "pkg/a.py", "id": "pkg.a.f", "p": 0.9}', '{"file": "pkg/b.py", "id": "pkg.b.g", "p": 0.4}' ]


@pytest.mark.parametrize( "reply, expected", [
    ( GOOD, { "pkg.a.f": "DUPLICATE", "pkg.b.g": "DISTINCT" } ),
    ( "Here you go.\nRULING x.y :: EXTEND\n  RULING z :: DUPLICATE  \nRULING w : DUPLICATE", { "x.y": "EXTEND", "z": "DUPLICATE" } ),
    ( "RULING a :: DUPLICATE\nRULING a :: DUPLICATE", { "a": "DUPLICATE" } ),
    ( "RULING a :: DUPLICATE\nRULING a :: DISTINCT", {} ),
    ( "RULING a :: MAYBE", {} ), ( "", {} ), ( None, {} ) ] )
def test_the_rulings_are_read_one_per_line_and_a_contradiction_reads_as_unruled( reply, expected ):
    assert ap.rulings( reply ) == expected


def test_read_files_collects_only_the_read_calls_of_assistant_messages_in_order():
    transcript = [ assistant( TextBlock( text="looking" ), read( "/t/pkg/a.py" ) ), assistant( ToolUseBlock( id="u", name="Grep", input={ "pattern": "x" } ), read( "/t/pkg/b.py", offset=10, limit=5 ) ), done() ]
    assert ap.read_files( transcript ) == [ { "path": "/t/pkg/a.py", "offset": None, "limit": None }, { "path": "/t/pkg/b.py", "offset": 10, "limit": 5 } ]
    assert ap.read_files( [ done() ] ) == []


def test_serialize_keeps_text_and_tool_calls_in_order_and_reply_text_is_the_last_text_message():
    transcript = [ assistant( TextBlock( text="first" ), read( "/t/a.py" ) ), assistant( read( "/t/b.py" ) ), assistant( TextBlock( text="last " ), TextBlock( text="words" ) ), done() ]
    assert ap.serialize( transcript ) == [ { "type": "text", "text": "first" }, { "type": "tool_use", "name": "Read", "input": { "file_path": "/t/a.py" } },
                                           { "type": "tool_use", "name": "Read", "input": { "file_path": "/t/b.py" } }, { "type": "text", "text": "last " }, { "type": "text", "text": "words" } ]
    assert ap.reply_text( transcript ) == "last words" and ap.reply_text( [ done() ] ) == ""


@pytest.mark.parametrize( "offset, limit, expected", [
    ( None, None, True ), ( 1, None, True ), ( 10, None, True ), ( 11, None, False ), ( None, 20, True ), ( None, 19, False ), ( 10, 11, True ), ( 10, 10, False ), ( 5, 100, True ), ( 11, 100, False ) ] )
def test_a_read_covers_a_definition_only_when_its_range_holds_every_line( offset, limit, expected ):
    call = { "path": "/t/pkg/a.py", "offset": offset, "limit": limit }
    assert ap.covers( call, "/t", "pkg/a.py", 10, 20 ) is expected


@pytest.mark.parametrize( "offset, limit, expected", [
    ( None, None, False ), ( 1, None, False ), ( 600, None, False ), ( 601, None, True ), ( 2500, None, True ), ( 2501, None, False ), ( None, 2600, True ), ( None, 2599, False ), ( 2400, 300, True ) ] )
def test_an_unbounded_read_shows_two_thousand_lines_so_a_definition_past_that_is_not_covered( offset, limit, expected ):
    call = { "path": "/t/big.py", "offset": offset, "limit": limit }
    assert ap.covers( call, "/t", "big.py", 2500, 2600 ) is expected
    assert ap.covers( { "path": "/t/big.py", "offset": None, "limit": None }, "/t", "big.py", 1, ap.DEFAULT_LIMIT ) is True
    assert ap.covers( { "path": "/t/big.py", "offset": None, "limit": None }, "/t", "big.py", 1, ap.DEFAULT_LIMIT + 1 ) is False


def test_a_read_of_another_file_or_a_relative_path_is_judged_by_the_file_it_names():
    assert ap.covers( { "path": "/t/pkg/b.py", "offset": None, "limit": None }, "/t", "pkg/a.py", 1, 2 ) is False
    assert ap.covers( { "path": "pkg/a.py", "offset": None, "limit": None }, "/t", "pkg/a.py", 1, 2 ) is True
    assert ap.covers( { "path": "/t/./pkg/../pkg/a.py", "offset": None, "limit": None }, "/t", "pkg/a.py", 1, 2 ) is True


def test_the_options_hold_the_read_tool_only_and_the_isolation_the_transport_gives_every_call():
    options = ap.probe_options( "/t", "stub-opus-a" )
    assert options.tools == [ "Read" ] and options.setting_sources == [] and options.extra_args == dict( mt.ISOLATION_ARGS ) and options.cwd == "/t"
    assert options.permission_mode == mt.PERMISSION_MODE and options.max_turns == ap.MAX_TURNS and options.model == "stub-opus-a" and options.cli_path == mt.CLI_PATH
    assert options.system_prompt == ap.SYSTEM and "strict-mcp-config" in options.extra_args and "disable-slash-commands" in options.extra_args


def test_the_prompt_version_changes_with_the_instruction_the_tools_and_the_turn_limit( monkeypatch ):
    base = ap.prompt_version()
    assert base.startswith( "needset-probe-" ) and ap.prompt_version() == base
    for name, value in ( ( "INSTRUCTION", ap.INSTRUCTION + "!" ), ( "SYSTEM", ap.SYSTEM + "!" ), ( "TOOLS", [ "Read", "Grep" ] ), ( "MAX_TURNS", ap.MAX_TURNS + 1 ) ):
        with monkeypatch.context() as m:
            m.setattr( ap, name, value )
            assert ap.prompt_version() != base, name


def test_a_readable_reply_returns_the_rulings_the_reads_and_the_transcript():
    query = stream_of( [ assistant( read( "/t/pkg/a.py" ) ), assistant( TextBlock( text=GOOD ) ), done() ] )
    out   = asyncio.run( ap.run_probe( "Add up numbers.", RESULT, "/t", "stub-opus-a", query_fn=query ) )
    assert out[ "rulings" ] == { "pkg.a.f": "DUPLICATE", "pkg.b.g": "DISTINCT" } and out[ "reply" ] == GOOD
    assert out[ "reads" ] == [ { "path": "/t/pkg/a.py", "offset": None, "limit": None } ] and out[ "transcript" ][ 0 ][ "type" ] == "tool_use" and len( query.calls ) == 1
    assert query.calls[ 0 ][ 0 ] == ap.build_prompt( "Add up numbers.", RESULT ) and query.calls[ 0 ][ 1 ].tools == [ "Read" ]


def test_an_unreadable_reply_is_asked_once_more_with_the_same_prompt_and_then_refused():
    query = stream_of( [ assistant( TextBlock( text="no idea" ) ), done() ], [ assistant( TextBlock( text=GOOD ) ), done() ] )
    out   = asyncio.run( ap.run_probe( "n", RESULT, "/t", "m", query_fn=query ) )
    assert out[ "rulings" ] and len( query.calls ) == 2 and query.calls[ 0 ][ 0 ] == query.calls[ 1 ][ 0 ]
    query = stream_of( [ assistant( TextBlock( text="no" ) ), done() ], [ done() ] )
    with pytest.raises( er.NeedsetError ) as e: asyncio.run( ap.run_probe( "n", RESULT, "/t", "m", query_fn=query ) )
    assert e.value.code == er.PROBE_UNREADABLE and "'n'" in e.value.detail and len( query.calls ) == 2


def test_an_error_result_raises_a_runtime_error_and_a_stream_with_no_result_is_a_stream_ended_error():
    with pytest.raises( RuntimeError ): asyncio.run( ap.run_probe( "n", RESULT, "/t", "m", query_fn=stream_of( [ done( error=True ) ] ) ) )
    with pytest.raises( ap.StreamEnded, match="no result message" ): asyncio.run( ap._stream( "p", None, stream_of( [ assistant( TextBlock( text=GOOD ) ) ] ) ) )
    assert issubclass( ap.StreamEnded, RuntimeError )


NO_RESULT = [ assistant( TextBlock( text=GOOD ) ) ]
GOOD_RUN  = [ assistant( TextBlock( text=GOOD ) ), done() ]


def test_a_stream_that_ends_with_no_result_is_asked_again_and_a_later_stream_answers():
    query = stream_of( NO_RESULT, NO_RESULT, GOOD_RUN )
    out   = asyncio.run( ap.run_probe( "n", RESULT, "/t", "m", query_fn=query ) )
    assert out[ "rulings" ] and len( query.calls ) == 3 and len( { c[ 0 ] for c in query.calls } ) == 1, "the same prompt each time"


def test_streams_that_all_end_with_no_result_give_a_named_refusal_after_the_bounded_attempts():
    query = stream_of( *[ NO_RESULT ] * ap.STREAM_ATTEMPTS )
    with pytest.raises( er.NeedsetError ) as e: asyncio.run( ap.run_probe( "n", RESULT, "/t", "m", query_fn=query ) )
    assert e.value.code == er.PROBE_STREAM_ENDED and "no result message" in e.value.detail and "'n'" in e.value.detail and len( query.calls ) == ap.STREAM_ATTEMPTS


def test_every_attempt_is_charged_to_the_call_cap_the_stream_ends_included( monkeypatch ):
    charged = []
    monkeypatch.setattr( ap.call_cap, "charge_attempt", lambda model: charged.append( model ) )
    with pytest.raises( er.NeedsetError ): asyncio.run( ap.run_probe( "n", RESULT, "/t", "m", query_fn=stream_of( *[ NO_RESULT ] * ap.STREAM_ATTEMPTS ) ) )
    assert charged == [ "m" ] * ap.STREAM_ATTEMPTS


def test_an_unreadable_reply_and_a_stream_with_no_result_are_counted_apart():
    query = stream_of( [ assistant( TextBlock( text="no idea" ) ), done() ], NO_RESULT, GOOD_RUN )
    assert asyncio.run( ap.run_probe( "n", RESULT, "/t", "m", query_fn=query ) )[ "rulings" ] and len( query.calls ) == 3


CAPTURE_PATH = pathlib.Path( __file__ ).resolve().parent.parent / "fixtures" / "reuse_needset" / "probe-capture.json"


def captured():
    """Return the capture document and its messages rebuilt as SDK messages."""
    doc = json.loads( CAPTURE_PATH.read_text( encoding="utf-8" ) )
    return doc, cap.decode( doc[ "messages" ] )


def as_captured( encoded, fixture ):
    """
    Drop the empty fields a newer agent SDK added since the capture.

    Ensures:
        - a key the fixture lacks is dropped only when its value is None; any other difference stays
    """
    if isinstance( encoded, list ) and isinstance( fixture, list ) and len( encoded ) == len( fixture ):
        return [ as_captured( e, f ) for e, f in zip( encoded, fixture ) ]
    if isinstance( encoded, dict ) and isinstance( fixture, dict ):
        return { k: as_captured( v, fixture.get( k ) ) for k, v in encoded.items() if k in fixture or v is not None }
    return encoded


def test_the_capture_comparison_forgives_only_a_new_empty_field():
    old = [ { "a": 1 } ]
    assert as_captured( [ { "a": 1, "new": None } ], old ) == old
    assert as_captured( [ { "a": 1, "new": 0 } ], old ) != old and as_captured( [ { "a": None } ], old ) != old
    assert as_captured( [ { "a": 1 }, { "a": 1 } ], old ) != old


def replay( messages ):
    """Return a query function that plays the captured messages once."""
    async def query( prompt, options ):
        for m in messages: yield m

    return query


def test_the_capture_is_one_real_read_only_run_in_the_order_the_cli_sent_it():
    doc, messages = captured()
    assert [ type( m ).__name__ for m in messages ] == [ "SystemMessage", "AssistantMessage", "UserMessage", "AssistantMessage", "ResultMessage" ]
    assert messages[ 0 ].data[ "tools" ] == [ "Read" ] and messages[ 0 ].data[ "model" ] == doc[ "model" ] and doc[ "root" ] == "/root"


def test_the_capture_was_made_with_the_prompt_the_probe_sends_now():
    doc, _ = captured()
    assert doc[ "prompt_version" ] == ap.prompt_version(), "the probe's instruction, tools or turn limit changed: capture the stream again"
    assert doc[ "need" ] in ap.build_prompt( doc[ "need" ], doc[ "result" ] )


def test_the_real_stream_gives_one_ruling_per_candidate_and_one_whole_file_read():
    doc, messages = captured()
    out = asyncio.run( ap.run_probe( doc[ "need" ], doc[ "result" ], doc[ "root" ], doc[ "model" ], query_fn=replay( messages ) ) )
    ids = [ s[ "id" ] for s in doc[ "result" ][ "shortlist" ] ]
    assert out[ "rulings" ] == dict( zip( ids, ( "DUPLICATE", "DISTINCT" ) ) ) and len( ids ) == 2   # verdicts copied from the fixture's recorded RULING lines, in shortlist order
    assert out[ "reads" ] == [ { "path": doc[ "result" ][ "shortlist" ][ 0 ][ "file" ], "offset": None, "limit": None } ] == ap.read_files( messages )
    assert [ t[ "type" ] for t in out[ "transcript" ] ][ 0 ] == "tool_use" and out[ "reply" ] == ap.reply_text( messages ) and out[ "reply" ].startswith( "RULING lupin_mcp" )


def test_a_relative_read_from_the_real_stream_covers_a_definition_in_the_file_it_names():
    doc, messages = captured()
    read = ap.read_files( messages )[ 0 ]
    assert ap.covers( read, doc[ "root" ], "src/lupin_mcp/reuse_needset/smoke.py", 36, 50 ) is True
    assert ap.covers( read, doc[ "root" ], "src/lupin_mcp/reuse_needset/draft.py", 1, 2 ) is False


def test_encode_and_decode_round_trip_the_real_stream_and_a_hand_built_one():
    doc, messages = captured()
    assert as_captured( cap.encode( messages ), doc[ "messages" ] ) == doc[ "messages" ] and cap.decode( cap.encode( messages ) ) == messages
    built = [ assistant( TextBlock( text="t" ), read( "/t/a.py", limit=3 ) ), done() ]
    assert cap.decode( cap.encode( built ) ) == built and cap.decode( { "a": [ 1, "x" ] } ) == { "a": [ 1, "x" ] } and cap.encode( 5 ) == 5


def test_the_recapture_writes_the_fixture_shape_from_a_stream_with_paths_scrubbed_and_billing_dropped(tmp_path):
    doc, messages = captured()
    class RateLimitEvent: pass
    noisy = [ messages[ 0 ], RateLimitEvent(), assistant( ThinkingBlock( thinking="t", signature="SIGBLOB" ) ), *messages[ 1: ] ]

    async def query( prompt, options ):
        for m in noisy: yield m

    out  = tmp_path / "f.json"
    made = rc.main( [ str( out ), "/some/tree", doc[ "model" ] ], "/home/me", query_fn=query )
    assert made == json.loads( out.read_text() ) and made[ "root" ] == "/root" and made[ "prompt_version" ] == ap.prompt_version()
    assert [ m[ "_class" ] for m in made[ "messages" ] ] == [ m[ "_class" ] for m in doc[ "messages" ] ]
    assert "SIGBLOB" not in out.read_text() and made[ "stripped" ] == doc[ "stripped" ] and as_captured( made[ "messages" ], doc[ "messages" ] ) == doc[ "messages" ]
    assert rc.scrub( "/some/tree/a /home/me/b", "/some/tree", "/home/me" ) == "/root/a /home/user/b" and rc.keep( assistant( TextBlock( text="x" ) ) ) and rc.keep( done() )
    assert not rc.keep( assistant( ThinkingBlock( thinking="t", signature="s" ) ) ) and rc.keep( assistant() )


def test_the_recapture_scrubs_paths_inside_message_text_and_keeps_a_thinking_message_that_also_calls_a_tool( tmp_path ):
    stream = [ assistant( TextBlock( text="read /home/me/tree/a.py then /home/me/notes" ) ), assistant( ThinkingBlock( thinking="t", signature="s" ), read( "x.py" ) ),
               assistant( TextBlock( text=GOOD ) ), done() ]

    async def query( prompt, options ):
        for m in stream: yield m

    made = rc.main( [ str( tmp_path / "f.json" ), "/home/me/tree", "m" ], "/home/me", query_fn=query )
    text = json.dumps( made[ "messages" ] )
    assert "/root/a.py then /home/user/notes" in text and "/home/me" not in text
    assert [ [ b[ "_class" ] for b in m.get( "content", [] ) ] for m in made[ "messages" ] ] == [ [ "TextBlock" ], [ "ThinkingBlock", "ToolUseBlock" ], [ "TextBlock" ], [] ]
