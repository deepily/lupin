"""
check_exists through the candidate stage: the shortlist is asked, a failure is named.

The stage is a stand-in with the client's own interface, so no vector set, embedding call or server is needed.
Jev answers come from the packed fake of test_reuse_pack_route, which refuses any candidate it was not given.
"""
import copy
import json

import pytest

from cosa.repo.symindex.candidates.errors import CandidateError
from lupin_mcp import reuse_pack as rp
from lupin_mcp import reuse_tools as rt
from tests.unit.test_reuse_pack_route import PackedFake, env, no_jev_key, receipt_of   # noqa: F401  (env and no_jev_key are fixtures)
from tests.unit.test_reuse_page_first import HIT
from tests.unit.test_reuse_tools import FEEDS_TEXT

FEEDS_ID, MATH_ID, SERVE_ID = "cosa.feeds.parse_feed", "cosa.mathx.add", "lupin_mcp.tool.serve"
MANIFEST = "a" * 64


class FakeStage:
    """The candidate stage's interface: shortlist() and manifest(), with every call recorded."""

    arm, K = "B1", 128

    def __init__( self, ids=( MATH_ID, FEEDS_ID ), manifest_hash=MANIFEST, error=None, freshness=None ):
        self.ids, self.manifest_hash, self.error, self.freshness, self.calls = list( ids ), manifest_hash, error, freshness, []

    def manifest( self ): return { "manifest_hash": self.manifest_hash }

    def shortlist( self, ranking_text, entries, index_sha, pages, exclude_id=None, cache_only=False, wiki_ids=None, index_manifest=None, K=None, refresh=True ):
        self.calls.append( { "ranking_text": ranking_text, "entries": len( entries ), "exclude_id": exclude_id, "cache_only": cache_only, "wiki_ids": wiki_ids,
                            "index_manifest": index_manifest } )
        if self.error is not None: raise CandidateError( self.error, "stand-in failure" )
        ids = sorted( i for i in self.ids if i != exclude_id )
        out = { "ids": ids, "ranking": ids, "lists": { "code": { "size": len( ids ), "head": ids } }, "manifest_hash": self.manifest_hash,
                "embed_models": { "code": "c-model", "prose": "p-model" }, "arm": self.arm, "K": self.K, "widened": False, "stage_key": "k" * 32,
                "wiki": 0, "wiki_ids": [] if wiki_ids is None else list( wiki_ids ), "ranking_hash": "r" * 64 }
        if self.freshness is not None: out[ "freshness" ] = self.freshness
        return out


def ctx_with( env, fake, stage, size=10 ):
    root, data, out = env
    return rt.ReuseContext( root, data, out_dir=out, transport=fake, sweeper=rp.packed_sweeper( size, shape=rp.SHAPE_WHOLE ), request_shape=rp.SHAPE_WHOLE,
                            pack_size=size, candidate_stage=stage )


def asked_ids( rec ): return sorted( i for q in rec[ "requests" ] for i in q[ "ids" ] )


def test_only_the_shortlist_is_asked_and_the_receipt_counts_what_was_not( env ):
    need  = "read an RSS feed [cand-1]"
    stage = FakeStage()
    fake  = PackedFake( need, { FEEDS_TEXT: HIT } )
    r     = rt.check_exists_impl( need, ctx_with( env, fake, stage ), language="all" )
    rec   = receipt_of( env, r )
    assert ( r[ "status" ], r[ "verdict" ] ) == ( "ok", "REUSE" ) and fake.unexpected == []
    assert rec[ "route" ] == "candidates" and asked_ids( rec ) == sorted( [ FEEDS_ID, MATH_ID ] ) and rec[ "request_shape" ] == rp.SHAPE_WHOLE
    cs = rec[ "candidate_stage" ]
    assert cs[ "entries_total" ] == 3 and cs[ "entries_asked" ] == 2 and cs[ "entries_not_asked" ] == 1
    assert cs[ "entries_asked" ] + cs[ "entries_not_asked" ] == cs[ "entries_total" ] and cs[ "ids" ] == sorted( [ FEEDS_ID, MATH_ID ] )
    assert cs[ "manifest_hash" ] == MANIFEST and cs[ "K" ] == 128 and cs[ "arm" ] == "B1" and cs[ "ranking_text" ] == need and "error" not in cs
    assert rec[ "stats" ][ "stages" ][ 0 ][ "stage" ] == "candidates" and rec[ "stats" ][ "entries" ] == 2


def test_a_failed_stage_answers_uncertain_with_call_failed_and_sweeps_nothing( env ):
    need  = "read an RSS feed [cand-fail]"
    fake  = PackedFake( need )
    r     = rt.check_exists_impl( need, ctx_with( env, fake, FakeStage( error="QUERY_VECTOR_MISSING" ) ), language="all" )
    rec   = receipt_of( env, r )
    assert r[ "verdict" ] == "UNCERTAIN_READ_SOURCE" and r[ "cause" ] == "CALL_FAILED" and fake.bodies == []
    assert rec[ "route" ] == "none" and rec[ "candidate_stage" ][ "error" ] == { "code": "QUERY_VECTOR_MISSING", "detail": "stand-in failure" }
    assert rec[ "candidate_stage" ][ "entries_asked" ] == 0 and rec[ "candidate_stage" ][ "entries_not_asked" ] == 3 and rec[ "candidate_stage" ][ "manifest_hash" ] is None


def test_a_failed_stage_receipt_replays_to_its_stored_verdict_and_sends_nothing( env ):
    need  = "read an RSS feed [cand-fail-replay]"
    ctx   = ctx_with( env, PackedFake( need ), FakeStage( error="CANDIDATE_SEARCH_FAILED" ) )
    r     = rt.check_exists_impl( need, ctx, language="all" )
    out   = rt.replay_impl( r[ "receipt_id" ], ctx )
    assert out[ "status" ] == "ok" and out[ "frozen" ][ "verdict" ] == "UNCERTAIN_READ_SOURCE" and out[ "differences" ][ "frozen" ] == []


def test_a_sweep_only_question_never_uses_the_stage_and_asks_every_entry( env ):
    need  = "read an RSS feed [cand-off]"
    stage = FakeStage()
    fake  = PackedFake( need )
    r     = rt.sweep_need_impl( need, None, ctx_with( env, fake, stage ), language="all" )
    rec   = receipt_of( env, r )
    assert r[ "status" ] == "ok" and stage.calls == [] and rec[ "route" ] == "full" and "candidate_stage" not in rec


def test_fetch_similar_goes_through_the_stage_and_asks_the_shortlist_only( env ):
    """fetch_similar takes the check_exists route, not a 200-pack full sweep."""
    stage = FakeStage()
    fake  = PackedFake( "unused" )
    r     = rt.fetch_similar_impl( FEEDS_ID, ctx_with( env, fake, stage ), language="all" )
    rec   = receipt_of( env, r )
    assert r[ "status" ] == "ok" and len( stage.calls ) == 1 and stage.calls[ 0 ][ "exclude_id" ] == FEEDS_ID
    assert rec[ "route" ] == "candidates" and rec[ "candidate_stage" ][ "entries_total" ] == 2 and rec[ "candidate_stage" ][ "entries_asked" ] == 1
    assert asked_ids( rec ) == [ MATH_ID ] and FEEDS_ID not in asked_ids( rec )
    assert ( r[ "entries_total" ], r[ "entries_asked" ], r[ "entries_not_asked" ] ) == ( 2, 1, 1 ) and r[ "uncertain" ] != "BUDGET_SPENT"


def test_fetch_similar_with_a_failed_stage_names_the_stage_error_and_sends_nothing( env ):
    fake = PackedFake( "unused" )
    r    = rt.fetch_similar_impl( FEEDS_ID, ctx_with( env, fake, FakeStage( error="QUERY_VECTOR_MISSING" ) ), language="all" )
    assert r[ "uncertain" ] == "CALL_FAILED" and fake.bodies == [] and receipt_of( env, r )[ "candidate_stage" ][ "error" ][ "code" ] == "QUERY_VECTOR_MISSING"


def test_a_failed_stage_is_named_in_the_answer_by_this_calls_error_and_never_stored( env ):
    """A second failure reads the first one's receipt, so its error comes from the call."""
    fake  = PackedFake( "unused" )
    first = rt.fetch_similar_impl( FEEDS_ID, ctx_with( env, fake, FakeStage( error="VECTOR_SET_REPLACED" ) ), language="all" )
    again = rt.fetch_similar_impl( FEEDS_ID, ctx_with( env, fake, FakeStage( error="QUERY_VECTOR_MISSING" ) ), language="all" )
    assert first[ "receipt_id" ] == again[ "receipt_id" ]
    assert first[ "notes" ] == [ { "note": rt.CANDIDATE_STAGE_FAILED, "detail": "VECTOR_SET_REPLACED: stand-in failure" } ]
    assert again[ "notes" ] == [ { "note": rt.CANDIDATE_STAGE_FAILED, "detail": "QUERY_VECTOR_MISSING: stand-in failure" } ]
    assert "notes" not in receipt_of( env, again )


def test_a_lookup_that_works_after_a_failed_one_gets_its_own_receipt( env ):
    fake  = PackedFake( "unused" )
    bad   = rt.fetch_similar_impl( FEEDS_ID, ctx_with( env, fake, FakeStage( error="VECTOR_SET_REPLACED" ) ), language="all" )
    good  = rt.fetch_similar_impl( FEEDS_ID, ctx_with( env, fake, FakeStage() ), language="all" )
    assert good[ "receipt_id" ] != bad[ "receipt_id" ] and good[ "entries_asked" ] == 1 and good[ "notes" ] == [] and "error" not in receipt_of( env, good )[ "candidate_stage" ]


def test_a_left_out_entry_goes_to_the_stage_so_it_is_dropped_from_the_shortlist_and_the_asked_set( env ):
    need  = "read an RSS feed [cand-exclude]"
    stage = FakeStage()
    fake  = PackedFake( need )
    r     = rt.run_question( ctx_with( env, fake, stage ), "check_exists", need, need, exclude_id=MATH_ID, language="all" )
    assert stage.calls[ 0 ][ "exclude_id" ] == MATH_ID and stage.calls[ 0 ][ "entries" ] == 3        # the stage holds the whole index
    assert asked_ids( r ) == [ FEEDS_ID ] and r[ "candidate_stage" ][ "entries_total" ] == 2 and r[ "candidate_stage" ][ "entries_asked" ] == 1


def test_the_receipt_id_holds_the_manifest_hash_and_k_so_another_stage_is_another_receipt( env ):
    need = "read an RSS feed [cand-id]"
    a    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage() ), language="all" )
    b    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage( manifest_hash="b" * 64 ) ), language="all" )
    wide = FakeStage()
    wide.K = 512
    c    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), wide ), language="all" )
    assert len( { a[ "receipt_id" ], b[ "receipt_id" ], c[ "receipt_id" ] } ) == 3


def test_a_stored_receipt_whose_manifest_hash_was_edited_no_longer_matches_its_id( env ):
    need = "read an RSS feed [cand-edit]"
    ctx  = ctx_with( env, PackedFake( need ), FakeStage() )
    r    = rt.check_exists_impl( need, ctx, language="all" )
    path = next( ( env[ 1 ] / "receipts" ).glob( f"{r[ 'receipt_id' ]}*.json" ) )
    rec  = json.loads( path.read_text( encoding="utf-8" ) )
    rec[ "candidate_stage" ][ "manifest_hash" ] = "c" * 64
    path.write_text( json.dumps( rec, sort_keys=True ), encoding="utf-8" )
    with pytest.raises( rt.ReuseError, match="RECEIPT_ID_MISMATCH" ): rt.load_receipt( ctx, r[ "receipt_id" ] )


def test_a_frozen_replay_rebuilds_the_shortlist_from_the_cache_and_reads_only_cached_answers( env ):
    need  = "read an RSS feed [cand-replay]"
    stage = FakeStage()
    ctx   = ctx_with( env, PackedFake( need, { FEEDS_TEXT: HIT } ), stage )
    r     = rt.check_exists_impl( need, ctx, language="all" )
    out   = rt.replay_impl( r[ "receipt_id" ], ctx )
    assert out[ "status" ] == "ok" and out[ "differences" ] == { "frozen": [], "head": [] } and out[ "frozen" ][ "verdict" ] == "REUSE"
    replayed = [ c for c in stage.calls if c[ "cache_only" ] ]
    assert len( replayed ) == 1 and replayed[ 0 ][ "ranking_text" ] == need and replayed[ 0 ][ "wiki_ids" ] == []


def test_a_replay_names_a_replaced_vector_set_before_anything_is_read( env ):
    need  = "read an RSS feed [cand-replaced]"
    stage = FakeStage()
    ctx   = ctx_with( env, PackedFake( need ), stage )
    r     = rt.check_exists_impl( need, ctx, language="all" )
    stage.manifest_hash = "d" * 64
    out   = rt.replay_impl( r[ "receipt_id" ], ctx )
    assert out[ "status" ] == "error" and out[ "error" ] == "VECTOR_SET_REPLACED"


def test_a_replay_names_changed_candidates_and_a_lost_query_vector( env ):
    need  = "read an RSS feed [cand-changed]"
    stage = FakeStage()
    ctx   = ctx_with( env, PackedFake( need ), stage )
    r     = rt.check_exists_impl( need, ctx, language="all" )
    stage.ids = [ MATH_ID, SERVE_ID ]
    assert rt.replay_impl( r[ "receipt_id" ], ctx )[ "error" ] == "CANDIDATES_CHANGED"
    stage.ids, stage.error = [ MATH_ID, FEEDS_ID ], "QUERY_VECTOR_MISSING"
    out = rt.replay_impl( r[ "receipt_id" ], ctx )
    assert out[ "error" ] == "CANDIDATE_STAGE_FAILED" and "QUERY_VECTOR_MISSING" in out[ "detail" ]


def test_a_replay_on_a_context_with_no_stage_is_a_named_error( env ):
    need = "read an RSS feed [cand-nostage]"
    ctx  = ctx_with( env, PackedFake( need ), FakeStage() )
    r    = rt.check_exists_impl( need, ctx, language="all" )
    bare = copy.copy( ctx )
    bare.candidate_stage = None
    assert rt.replay_impl( r[ "receipt_id" ], bare )[ "error" ] == "CANDIDATE_STAGE_UNAVAILABLE"


def test_a_recorded_pack_that_is_not_a_cut_of_the_recorded_ids_is_refused( env ):
    need = "read an RSS feed [cand-packs]"
    ctx  = ctx_with( env, PackedFake( need ), FakeStage(), size=1 )
    r    = rt.check_exists_impl( need, ctx, language="all" )
    path = next( ( env[ 1 ] / "receipts" ).glob( f"{r[ 'receipt_id' ]}*.json" ) )
    rec  = json.loads( path.read_text( encoding="utf-8" ) )
    assert [ q[ "ids" ] for q in rec[ "requests" ] ] == [ [ FEEDS_ID ], [ MATH_ID ] ]
    rec[ "requests" ][ 0 ][ "ids" ] = [ FEEDS_ID, MATH_ID ]
    path.write_text( json.dumps( rec, sort_keys=True ), encoding="utf-8" )
    assert rt.replay_impl( r[ "receipt_id" ], ctx )[ "error" ] == "PACKS_CHANGED"


@pytest.mark.parametrize( "route", [ "pages", "pages_then_full" ] )
def test_a_receipt_of_the_retired_page_route_stays_readable_and_replays_to_route_retired( env, route ):
    need = "read an RSS feed [cand-retired]"
    ctx  = ctx_with( env, PackedFake( need ), FakeStage() )
    r    = rt.check_exists_impl( need, ctx, language="all" )
    path = next( ( env[ 1 ] / "receipts" ).glob( f"{r[ 'receipt_id' ]}*.json" ) )
    rec  = json.loads( path.read_text( encoding="utf-8" ) )
    rec[ "route" ] = route                                                                    # the route is not in the id, so the receipt still loads
    path.write_text( json.dumps( rec, sort_keys=True ), encoding="utf-8" )
    assert rt.load_receipt( ctx, r[ "receipt_id" ] )[ "route" ] == route
    out = rt.replay_impl( r[ "receipt_id" ], ctx )
    assert out[ "status" ] == "error" and out[ "error" ] == "ROUTE_RETIRED" and route in out[ "detail" ]


def test_the_environment_builds_the_candidate_stage_and_a_missing_storage_key_is_named( monkeypatch, env ):
    monkeypatch.setenv( "LUPIN_REUSE_DATA_DIR", str( env[ 1 ] ) ); monkeypatch.setenv( "LUPIN_REUSE_OUT_DIR", str( env[ 2 ] ) )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_PACK_SIZE", "50" ); monkeypatch.setenv( "LUPIN_REUSE_JEV_TOKEN_CEILING", "1000" ); monkeypatch.setenv( "LUPIN_REUSE_JEV_RUN_NAME", "cand-env" )
    monkeypatch.setenv( "LUPIN_REUSE_CANDIDATE_VECTORS_DIR", "/vec" ); monkeypatch.setenv( "LUPIN_REUSE_CANDIDATE_QUERY_CACHE_DIR", "/qc" )
    monkeypatch.setenv( "LUPIN_REUSE_CANDIDATE_PURPOSE_DIR", "/pp" )
    stage = rt.context_from_environment( env[ 0 ] ).candidate_stage
    assert stage.vectors_dir == "/vec" and stage.query_cache_dir == "/qc" and str( stage.purposes_path ) == "/pp/purpose.jsonl" and stage.arm == "B1" and stage.K == 128
    monkeypatch.setenv( "LUPIN_REUSE_CANDIDATE_ARM", "B2w" )
    assert rt.context_from_environment( env[ 0 ] ).candidate_stage.arm == "B2w"                # the arm key reaches the stage, so the default is not hard-wired
    monkeypatch.setenv( "LUPIN_REUSE_CANDIDATE_ARM", "B9" )
    with pytest.raises( ValueError, match="arm must be one of" ): rt.context_from_environment( env[ 0 ] )
    monkeypatch.delenv( "LUPIN_REUSE_CANDIDATE_ARM" )
    monkeypatch.setenv( "LUPIN_REUSE_CANDIDATE_VECTORS_DIR", "relative" )
    with pytest.raises( rt.ReuseError, match="CANDIDATE_STAGE_UNCONFIGURED" ): rt.context_from_environment( env[ 0 ] )


def test_the_caller_sees_how_many_entries_were_not_asked_and_a_full_sweep_says_none( env ):
    need = "read an RSS feed [cand-public]"
    r    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage() ), language="all" )
    assert r[ "verdict" ] == "UNCERTAIN_READ_SOURCE" and ( r[ "entries_total" ], r[ "entries_asked" ], r[ "entries_not_asked" ] ) == ( 3, 2, 1 )
    full = rt.sweep_need_impl( need, None, ctx_with( env, PackedFake( need ), FakeStage() ), language="all" )
    assert ( full[ "entries_total" ], full[ "entries_asked" ], full[ "entries_not_asked" ] ) == ( None, None, None )


def test_a_replay_reads_the_cached_answer_a_resent_pack_left_out( env ):
    """Pocholo's probe at the replay door: the frozen run reads the answer the live run kept."""
    need = "read an RSS feed [cand-cached-gap]"
    small = FakeStage( ids=[ MATH_ID, FEEDS_ID ] )
    small.K = 64                                                                              # another K, so the second lookup gets a receipt of its own
    rt.check_exists_impl( need, ctx_with( env, PackedFake( need, { FEEDS_TEXT: HIT } ), small ), language="all" )          # warm: the feeds and math answers are cached
    resent = ctx_with( env, PackedFake( need, { FEEDS_TEXT: HIT }, omit=[ FEEDS_TEXT ] ), FakeStage( ids=[ MATH_ID, FEEDS_ID, SERVE_ID ] ) )
    r      = rt.check_exists_impl( need, resent, language="all" )                                             # the serve entry is new, so the whole pack goes again, without feeds
    assert r[ "verdict" ] == "REUSE" and receipt_of( env, r )[ "stats" ][ "failed_attempts" ] == []
    out = rt.replay_impl( r[ "receipt_id" ], resent )
    assert out[ "status" ] == "ok" and out[ "frozen" ][ "verdict" ] == "REUSE" and out[ "differences" ][ "frozen" ] == []


def test_two_lookups_that_differ_only_in_their_shortlist_get_different_receipt_ids( env ):
    need = "read an RSS feed [cand-ids]"
    a    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage( ids=[ MATH_ID, FEEDS_ID ] ) ), language="all" )
    b    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage( ids=[ MATH_ID, FEEDS_ID, SERVE_ID ] ) ), language="all" )
    assert a[ "receipt_id" ] != b[ "receipt_id" ] and receipt_of( env, a )[ "candidate_stage" ][ "ids" ] != receipt_of( env, b )[ "candidate_stage" ][ "ids" ]
    again = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage( ids=[ FEEDS_ID, MATH_ID ] ) ), language="all" )
    assert again[ "receipt_id" ] == a[ "receipt_id" ]                                          # the same shortlist in another order is the same receipt


def test_two_lookups_with_shortlists_of_one_size_and_different_ids_get_different_receipt_ids( env ):
    need = "read an RSS feed [cand-ids-same-size]"
    a    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage( ids=[ MATH_ID, FEEDS_ID ] ) ), language="all" )
    b    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need ), FakeStage( ids=[ MATH_ID, SERVE_ID ] ) ), language="all" )
    assert len( receipt_of( env, a )[ "candidate_stage" ][ "ids" ] ) == len( receipt_of( env, b )[ "candidate_stage" ][ "ids" ] ) == 2
    assert a[ "receipt_id" ] != b[ "receipt_id" ]                                              # a count-only hash would give the same id here


def _stored( env, r, edit ):
    """Ensures: returns the stored receipt dict, edited by `edit`, and the path it was read from."""
    path = next( ( env[ 1 ] / "receipts" ).glob( f"{r[ 'receipt_id' ]}*.json" ) )
    rec  = json.loads( path.read_text( encoding="utf-8" ) )
    edit( rec )
    return rec, path


def test_a_candidate_receipt_made_before_the_ids_hash_is_refused_by_name_and_not_loaded( env ):
    need = "read an RSS feed [cand-old-id]"
    ctx  = ctx_with( env, PackedFake( need ), FakeStage() )
    r    = rt.check_exists_impl( need, ctx, language="all" )
    rec, path = _stored( env, r, lambda rec: None )
    old = rt.receipt_id( rec[ "tool" ], rec[ "query" ], rec[ "index_sha" ], rec[ "model" ], rec[ "policy" ], rec[ "prompt_template_hash" ], rec[ "causes" ],
                         rec[ "tool_version" ], rec[ "request_shape" ], False, None, None,
                         { "manifest_hash": rec[ "candidate_stage" ][ "manifest_hash" ], "K": rec[ "candidate_stage" ][ "K" ] } )     # the id before the ids hash
    rec[ "id" ] = old
    ( path.parent / f"{old}.json" ).write_text( json.dumps( rec, sort_keys=True ), encoding="utf-8" )
    with pytest.raises( rt.ReuseError, match="RECEIPT_ID_MISMATCH" ): rt.load_receipt( ctx, old )
    assert rt.replay_impl( old, ctx )[ "error" ] == "RECEIPT_ID_MISMATCH"


def test_a_candidate_stage_block_with_no_ids_is_a_named_corrupt_receipt_not_a_crash( env ):
    need = "read an RSS feed [cand-no-ids]"
    ctx  = ctx_with( env, PackedFake( need ), FakeStage() )
    r    = rt.check_exists_impl( need, ctx, language="all" )
    rec, path = _stored( env, r, lambda rec: rec[ "candidate_stage" ].pop( "ids" ) )
    path.write_text( json.dumps( rec, sort_keys=True ), encoding="utf-8" )
    with pytest.raises( rt.ReuseError, match="RECEIPT_CORRUPT" ): rt.load_receipt( ctx, r[ "receipt_id" ] )
    assert rt.replay_impl( r[ "receipt_id" ], ctx )[ "error" ] == "RECEIPT_CORRUPT"


# ── freshen on demand: what the receipt says ──

STALE = { "state": "stale", "error": "RuntimeError: no", "ids_lost": 2, "note": "answered from a stale set, 2 ids lost" }


def test_the_stage_is_asked_with_the_index_manifest_of_the_ensured_index( env ):
    need  = "read an RSS feed [cand-manifest]"
    stage = FakeStage()
    rt.check_exists_impl( need, ctx_with( env, PackedFake( need, { FEEDS_TEXT: HIT } ), stage ), language="all" )
    got = stage.calls[ 0 ][ "index_manifest" ]
    assert isinstance( got, str ) and len( got ) == 64


@pytest.mark.parametrize( "fresh", [ STALE, { "state": "refreshed" } ] )
def test_a_stale_or_refreshed_stage_is_stamped_on_the_receipt( env, fresh ):
    need = "read an RSS feed [cand-stamp]"
    r    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need, { FEEDS_TEXT: HIT } ), FakeStage( freshness=fresh ) ), language="all" )
    assert receipt_of( env, r )[ "candidate_stage" ][ "freshness" ] == fresh


@pytest.mark.parametrize( "fresh", [ None, { "state": "fresh" }, { "state": "unchecked" } ] )
def test_a_fresh_or_unchecked_stage_adds_no_key_to_the_receipt( env, fresh ):
    need = "read an RSS feed [cand-nokey]"
    r    = rt.check_exists_impl( need, ctx_with( env, PackedFake( need, { FEEDS_TEXT: HIT } ), FakeStage( freshness=fresh ) ), language="all" )
    assert "freshness" not in receipt_of( env, r )[ "candidate_stage" ]


def test_a_stale_stamp_does_not_move_the_receipt_id_or_break_replay( env ):
    need = "read an RSS feed [cand-stamp-replay]"
    ctx  = ctx_with( env, PackedFake( need, { FEEDS_TEXT: HIT } ), FakeStage( freshness=STALE ) )
    r    = rt.check_exists_impl( need, ctx, language="all" )
    assert rt.replay_impl( r[ "receipt_id" ], ctx )[ "status" ] == "ok"


def test_the_stage_from_the_environment_refreshes_through_the_incremental_build_with_the_stages_own_inputs( monkeypatch, env ):
    for key, value in ( ( "LUPIN_REUSE_DATA_DIR", env[ 1 ] ), ( "LUPIN_REUSE_OUT_DIR", env[ 2 ] ), ( "LUPIN_REUSE_JEV_PACK_SIZE", "50" ), ( "LUPIN_REUSE_JEV_TOKEN_CEILING", "1000" ),
                        ( "LUPIN_REUSE_JEV_RUN_NAME", "cand-refresh" ), ( "LUPIN_REUSE_CANDIDATE_VECTORS_DIR", "/vec" ), ( "LUPIN_REUSE_CANDIDATE_QUERY_CACHE_DIR", "/qc" ),
                        ( "LUPIN_REUSE_CANDIDATE_PURPOSE_DIR", "/pp" ) ):
        monkeypatch.setenv( key, str( value ) )
    from cosa.repo.symindex import candidate_build as cb
    seen = {}
    monkeypatch.setattr( cb, "make_job_writer", lambda *a, **k: pytest.fail( "the run-time refresher built the job writer" ) )
    monkeypatch.setattr( cb, "run", lambda root, writer, client, environ=None, skip_if_current=False, purposes="write": seen.update( run=( root, writer, type( client ).__name__, environ, skip_if_current, purposes ) ) or { "rows": 1 } )
    stage = rt.context_from_environment( env[ 0 ] ).candidate_stage
    assert stage._refresher() == { "rows": 1 }
    assert seen[ "run" ][ :3 ] == ( env[ 0 ], None, "EndpointClient" ) and seen[ "run" ][ 4:] == ( True, "skip" )       # no writer, and no purpose lines written


def test_the_run_time_refresher_needs_no_job_credentials_so_a_lookup_never_waits_for_purpose_lines( monkeypatch, env, tmp_path ):
    """With no job credentials set the refresher still runs, as it writes no purpose lines."""
    for key, value in ( ( "LUPIN_REUSE_DATA_DIR", env[ 1 ] ), ( "LUPIN_REUSE_OUT_DIR", env[ 2 ] ), ( "LUPIN_REUSE_JEV_PACK_SIZE", "50" ), ( "LUPIN_REUSE_JEV_TOKEN_CEILING", "1000" ),
                        ( "LUPIN_REUSE_JEV_RUN_NAME", "cand-nocred" ), ( "LUPIN_REUSE_CANDIDATE_VECTORS_DIR", str( tmp_path / "vec" ) ), ( "LUPIN_REUSE_CANDIDATE_QUERY_CACHE_DIR", "/qc" ),
                        ( "LUPIN_REUSE_CANDIDATE_PURPOSE_DIR", "/pp" ) ):
        monkeypatch.setenv( key, str( value ) )
    monkeypatch.delenv( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL", raising=False )
    monkeypatch.delenv( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD", raising=False )
    from cosa.repo.symindex import candidate_build as cb
    monkeypatch.setattr( cb, "run", lambda root, writer, client, environ=None, skip_if_current=False, purposes="write": { "rows": 7, "writer": writer, "purposes": purposes } )
    stage = rt.context_from_environment( env[ 0 ] ).candidate_stage
    assert stage.freshen( "0" * 64 ) == { "state": "refreshed" }                              # the set has no build info, so it counts as behind and the refresher runs


class HeldStage( FakeStage ):
    """A stage keyed on the entry count, as the resident search is; a replay never uploads."""

    held = None

    def shortlist( self, ranking_text, entries, index_sha, pages, exclude_id=None, cache_only=False, wiki_ids=None, index_manifest=None ):
        if self.held is None: self.held = set()
        key = ( index_sha, len( entries ) )
        if cache_only and key not in self.held: raise CandidateError( "CANDIDATE_SEARCH_FAILED", "STAGE_UNKNOWN: no stage under this key" )
        self.held.add( key )
        return super().shortlist( ranking_text, entries, index_sha, pages, exclude_id=exclude_id, cache_only=cache_only, wiki_ids=wiki_ids, index_manifest=index_manifest )


def test_a_fetch_similar_replay_keys_the_stage_on_every_entry_and_still_leaves_the_queried_one_out( env ):
    stage = HeldStage()
    ctx   = ctx_with( env, PackedFake( FEEDS_TEXT ), stage )
    r     = rt.fetch_similar_impl( FEEDS_ID, ctx, language="all" )
    out   = rt.replay_impl( r[ "receipt_id" ], ctx )
    assert out[ "status" ] == "ok", out
    assert out[ "differences" ] == { "frozen": [], "head": [] }
    live, frozen = stage.calls[ 0 ], next( c for c in stage.calls if c[ "cache_only" ] )
    assert ( frozen[ "entries" ], frozen[ "exclude_id" ] ) == ( live[ "entries" ], live[ "exclude_id" ] ) == ( 3, FEEDS_ID )
