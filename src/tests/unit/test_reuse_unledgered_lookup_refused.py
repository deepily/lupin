"""
A lookup with no pack size has no spend ledger, so it sends nothing.

On 7 December 2026 a script ran the reuse server in-process without a pack size.
Its lookups spent about 122 million tokens that no ledger run counted.
These tests enter where the script did: the context built from the environment.
"""
import pytest

from cosa.repo.doc_lint import jev_transport
from lupin_mcp import reuse_tools as rt
from tests.unit.test_reuse_tools import make_lupin_repo

NEED  = "read the entries of a feed"
ENTRY = "cosa.feeds.parse_feed"


@pytest.fixture
def script_env( tmp_path, monkeypatch ):
    """Ensures: a key is set, no pack size is, and every send is recorded, not made."""
    root = make_lupin_repo( tmp_path )
    ( tmp_path / "data" ).mkdir()
    for variable in ( rt.PACK_SIZE_VARIABLE, rt.CEILING_VARIABLE, rt.LEDGER_VARIABLE, rt.RUN_NAME_VARIABLE, rt.BUDGET_VARIABLE ):
        monkeypatch.delenv( variable, raising=False )
    monkeypatch.setenv( "LUPIN_REUSE_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setenv( "LUPIN_REUSE_OUT_DIR", str( tmp_path / "out" ) )
    monkeypatch.setenv( jev_transport.KEY_VARIABLE, "test-key" )
    sends = []
    def send_with_meta( *args, **kwargs ):
        sends.append( args )
        raise jev_transport.JevCallError( "recorded, not sent", 500, [] )
    monkeypatch.setattr( rt.jev_transport, "send_with_meta", send_with_meta )
    return root, sends


@pytest.mark.parametrize( "call", [
    lambda ctx: rt.fetch_similar_impl( ENTRY, ctx, language="py" ),
    lambda ctx: rt.check_exists_impl( NEED, ctx, language="py" ),
], ids=[ "fetch_similar", "check_exists" ] )
def test_a_lookup_with_no_pack_size_is_refused_and_sends_nothing( script_env, call ):
    root, sends = script_env
    result = call( rt.context_from_environment( root ) )
    assert result[ "status" ] == "error" and result[ "error" ] == "UNLEDGERED_RUN"
    assert rt.PACK_SIZE_VARIABLE in result[ "detail" ] and rt.CEILING_VARIABLE in result[ "detail" ]
    assert sends == []


def test_the_index_is_still_readable_with_no_pack_size( script_env ):
    # the daily check and the measurement drivers call prepare() for the entries alone
    root, sends = script_env
    ctx = rt.context_from_environment( root )
    flags, entries, _, _ = rt.prepare( ctx )
    assert ENTRY in [ e[ "id" ] for e in entries ] and "KEY_UNREADABLE" not in flags
    assert ctx.transport is None and sends == []


def test_an_answer_already_cached_is_served_with_no_pack_size( script_env ):
    # a cache hit spends nothing, so it is not refused
    root, sends = script_env

    class Answers:
        def post( self, body ): return { "model": body[ "model" ], "answers": {}, "usage": { "input_tokens": 1, "output_tokens": 1 } }

    primed = rt.context_from_environment( root )
    primed.transport = Answers()
    first = rt.check_exists_impl( NEED, primed, language="py" )
    again = rt.check_exists_impl( NEED, rt.context_from_environment( root ), language="py" )
    assert first[ "status" ] == "ok" and again[ "status" ] == "ok"
    assert again[ "receipt_id" ] == first[ "receipt_id" ] and sends == []
