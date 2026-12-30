"""
Unit tests for the vector build: the text, engine and role of each call, and row order.

The client is a fake whose vectors depend on the text, the engine and the role. The provider and
the HTTP getter are fakes too, so nothing here loads a model or opens a socket.
"""
import hashlib

import numpy as np
import pytest

from cosa.repo.symindex.candidates import vector_build as vb
from cosa.repo.symindex.candidates import vector_store as vs
from cosa.repo.symindex.candidates.errors import CandidateError, EMBEDDING_SHAPE, ENGINE_NOT_LOADED, SERVICE_SATURATED

DIM = 4


def vec( content_type, role, text ):
    d = hashlib.sha256( f"{content_type}|{role}|{text}".encode() ).digest()
    return [ d[ i ] / 255.0 for i in range( DIM ) ]


def engines( revision="rev1" ):
    base = { "dtype": "float16", "device": "cuda:0", "dimensions": DIM, "loaded": True, "revision": revision }
    return {
        "code"         : { **base, "model": "code-m",  "query_prefix": "Q:", "document_prefix": "" },
        "prose"        : { **base, "model": "prose-m", "query_prefix": "search_query:", "document_prefix": "search_document:" },
        "device_class" : "RTX 4090, sm_89",
        "libraries"    : { "numpy": "2.4.4" }
    }


class FakeClient:
    def __init__( self, revision="rev1", short=False, ragged=False, wide_for=None ):
        self.revision = revision
        self.short    = short
        self.ragged   = ragged
        self.wide_for = wide_for
        self.calls    = []

    def embed( self, texts, content_type, role ):
        self.calls.append( ( content_type, role, list( texts ) ) )
        out = [ vec( content_type, role, t ) for t in texts ]
        if self.short and len( texts ) > 1: out = out[ :-1 ]
        if self.ragged and len( texts ) > 1: out[ -1 ] = out[ -1 ][ :-1 ]
        if self.wide_for == ( content_type, role ) and texts != [ vb.WARM_TEXT ]: out = [ v + [ 0.0 ] for v in out ]
        return out

    def info( self ):
        return { "engines": engines( self.revision ) }

    def upstream( self ):
        return None


def entry( name, pin, sig="()", doc="", body=None ):
    e = { "id": f"m.{name}", "file": "m.py", "name": name, "sig": sig, "doc": doc, "pin": pin }
    if body is not None: e[ "body" ] = body
    return e


def test_entry_texts_hold_name_path_signature_docstring_and_purpose_only():
    t = vb.entry_texts( entry( "f", "p", sig="(x, y)", doc="Does f.", body="SECRET_BODY_TOKEN" ), "Return f." )
    assert t[ "code" ]   == "m.py::f(x, y)"
    assert t[ "prose" ]  == "f. Return f. Does f."
    assert t[ "concat" ] == "m.py::f(x, y)\nf. Return f. Does f."
    assert all( "SECRET_BODY_TOKEN" not in v for v in t.values() )


def test_entry_texts_without_a_purpose_or_docstring_have_no_gaps():
    t = vb.entry_texts( entry( "f", "p" ), "" )
    assert t[ "prose" ] == "f."


def test_build_embeds_each_matrix_with_the_document_role_and_never_a_body( tmp_path ):
    client  = FakeClient()
    entries = [ entry( "b", "pb", doc="Does b.", body="SECRET_BODY_TOKEN" ), entry( "a", "pa", body="SECRET_BODY_TOKEN" ) ]
    purposes = { "pa": { "pin": "pa", "purpose": "Return a.", "prompt_hash": "ph", "writer_version": "w1" } }
    m = vb.build_vectors( entries, purposes, client, tmp_path / "n", pause_seconds=0, sleep=lambda s: None )

    pairs = [ ( c[ 0 ], c[ 1 ] ) for c in client.calls ]
    assert pairs == [ ( "code", "document" ), ( "prose", "document" ),                  # the warm-up
                      ( "prose", "document" ), ( "code", "document" ), ( "prose", "document" ) ]
    assert all( role == "document" for _, role in pairs )
    assert not any( "SECRET_BODY_TOKEN" in t for c in client.calls for t in c[ 2 ] )
    assert m[ "document_roles" ] == { "prose": [ "prose", "document" ], "code": [ "code", "document" ], "concat": [ "prose", "document" ] }
    assert m[ "query_roles" ][ "concat" ] == [ "prose", "query" ]
    assert m[ "purpose_writers" ] == [ { "prompt_hash": "ph", "writer_version": "w1" } ]
    assert m[ "rows" ] == 2 and m[ "dimension" ] == DIM


def test_rows_are_in_id_order_and_carry_the_right_text_and_engine( tmp_path ):
    entries  = [ entry( "b", "pb", doc="Does b." ), entry( "a", "pa" ) ]
    purposes = { "pa": { "pin": "pa", "purpose": "Return a.", "prompt_hash": "ph", "writer_version": "w1" } }
    m = vb.build_vectors( entries, purposes, FakeClient(), tmp_path / "n", pause_seconds=0, sleep=lambda s: None )
    s = vs.load_vectors( tmp_path / "n" )
    assert s.ids == [ "m.a", "m.b" ]
    f = lambda name: np.asarray( name, dtype="<f4" )
    assert np.array_equal( s.matrices[ "prose" ][ 0 ],  f( vec( "prose", "document", "a. Return a." ) ) )
    assert np.array_equal( s.matrices[ "prose" ][ 1 ],  f( vec( "prose", "document", "b. Does b." ) ) )
    assert np.array_equal( s.matrices[ "code" ][ 1 ],   f( vec( "code", "document", "m.py::b()" ) ) )
    assert np.array_equal( s.matrices[ "concat" ][ 0 ], f( vec( "prose", "document", "m.py::a()\na. Return a." ) ) )
    assert m[ "manifest_hash" ] == s.manifest_hash


def test_an_entry_with_no_stored_line_is_embedded_and_names_no_writer( tmp_path ):
    m = vb.build_vectors( [ entry( "a", "pa" ) ], {}, FakeClient(), tmp_path / "n", pause_seconds=0, sleep=lambda s: None )
    assert m[ "purpose_writers" ] == []


def test_duplicate_ids_are_embedded_once( tmp_path ):
    m = vb.build_vectors( [ entry( "a", "p1" ), entry( "a", "p2" ) ], {}, FakeClient(), tmp_path / "n", pause_seconds=0, sleep=lambda s: None )
    assert m[ "rows" ] == 1


def test_batches_are_one_at_a_time_with_a_pause_between_them( tmp_path ):
    client = FakeClient()
    sleeps = []
    vb.build_vectors( [ entry( f"f{i}", f"p{i}" ) for i in range( 5 ) ], {}, client, tmp_path / "n",
                      batch_size=2, pause_seconds=0.25, sleep=sleeps.append )
    sizes = [ len( c[ 2 ] ) for c in client.calls[ 2: ] ]          # past the two warm-up calls
    assert sizes == [ 2, 2, 1 ] * 3
    assert sleeps == [ 0.25, 0.25 ] * 3                              # between batches, never after the last


@pytest.mark.parametrize( "client_kwargs, detail", [
    ( { "short": True },                              "asked for" ),
    ( { "ragged": True },                             "differ in length" ),
    ( { "wide_for": ( "code", "document" ) },         "columns" )
] )
def test_a_wrong_count_a_ragged_row_or_a_wrong_width_is_an_embedding_shape_error( tmp_path, client_kwargs, detail ):
    with pytest.raises( CandidateError ) as e:
        vb.build_vectors( [ entry( "a", "pa" ), entry( "b", "pb" ) ], {}, FakeClient( **client_kwargs ), tmp_path / "n",
                          pause_seconds=0, sleep=lambda s: None )
    assert e.value.code == EMBEDDING_SHAPE
    assert detail in e.value.detail


def test_a_null_revision_after_the_warm_up_stops_the_build_before_any_file( tmp_path ):
    client = FakeClient( revision=None )
    with pytest.raises( CandidateError ) as e:
        vb.build_vectors( [ entry( "a", "pa" ) ], {}, client, tmp_path / "n", pause_seconds=0, sleep=lambda s: None )
    assert e.value.code == ENGINE_NOT_LOADED
    assert len( client.calls ) == 2                                    # the warm-up only
    assert not ( tmp_path / "n" ).exists()


# ── the endpoint client ─────────────────────────────────────────────────────


class FakeProvider:
    def __init__( self ): self.calls = []

    def generate_embeddings_batch( self, texts, content_type="prose", role=None, pin_fastapi=False ):
        self.calls.append( ( list( texts ), content_type, role, pin_fastapi ) )
        return [ [ 1.0 ] for _ in texts ]


def test_embed_always_pins_the_fastapi_router_and_passes_the_role():
    p = FakeProvider()
    out = vb.EndpointClient( provider=p ).embed( [ "a", "b" ], "code", "document" )
    assert out == [ [ 1.0 ], [ 1.0 ] ]
    assert p.calls == [ ( [ "a", "b" ], "code", "document", True ) ]


def test_embed_takes_the_process_provider_when_none_is_given( monkeypatch ):
    p = FakeProvider()
    import cosa.memory.embedding_provider as ep
    monkeypatch.setattr( ep, "get_embedding_provider", lambda: p )
    vb.EndpointClient().embed( [ "a" ], "prose", "query" )
    assert p.calls == [ ( [ "a" ], "prose", "query", True ) ]


class FakeResponse:
    def __init__( self, status=200, body=None ):
        self.status_code = status
        self.text        = "boom"
        self._body       = body if body is not None else {}

    def json( self ): return self._body


@pytest.fixture
def target( monkeypatch ):
    from cosa.memory.embedding_provider import EmbeddingProvider
    seen = {}

    def resolve( pin_fastapi=False ):
        seen[ "pinned" ] = pin_fastapi
        return ( "http://fastapi:7999", "k3y", "/api/embeddings" )

    monkeypatch.setattr( EmbeddingProvider, "_resolve_http_target", staticmethod( resolve ) )
    return seen


def test_info_reads_the_fastapi_info_route_with_the_key_header( target ):
    got = {}

    def get( url, headers, timeout ):
        got.update( url=url, headers=headers )
        return FakeResponse( 200, { "engines": { "code": {} } } )

    assert vb.EndpointClient( get=get ).info() == { "engines": { "code": {} } }
    assert got == { "url": "http://fastapi:7999/api/embeddings/info", "headers": { "X-API-Key": "k3y" } }
    assert target[ "pinned" ] is True


def test_info_with_no_key_is_a_runtime_error( monkeypatch ):
    from cosa.memory.embedding_provider import EmbeddingProvider
    monkeypatch.setattr( EmbeddingProvider, "_resolve_http_target", staticmethod( lambda pin: ( "http://x", None, "/api/embeddings" ) ) )
    with pytest.raises( RuntimeError, match="no API key" ):
        vb.EndpointClient( get=lambda *a, **k: FakeResponse() ).info()


def test_info_that_answers_non_200_is_a_runtime_error( target ):
    with pytest.raises( RuntimeError, match="answered 503" ):
        vb.EndpointClient( get=lambda *a, **k: FakeResponse( 503 ) ).info()


def test_info_uses_requests_get_by_default( target, monkeypatch ):
    import requests
    seen = {}

    def fake_get( url, headers, timeout ):
        seen[ "url" ] = url
        return FakeResponse( 200, { "engines": {} } )

    monkeypatch.setattr( requests, "get", fake_get )
    assert vb.EndpointClient().info() == { "engines": {} }
    assert seen[ "url" ].endswith( "/api/embeddings/info" )


# ── incremental builds: copy the rows whose text did not change ─────────────

import copy

PURPOSE_A = { "pa": { "pin": "pa", "purpose": "Return a.", "prompt_hash": "ph", "writer_version": "w1" } }


def first_build( tmp_path, entries_, name="first" ):
    out = tmp_path / name
    vb.build_vectors( entries_, PURPOSE_A, FakeClient(), out, pause_seconds=0, sleep=lambda s: None )
    return out, vs.load_vectors( out )


def embedded_texts( client ):
    """The texts the fake client was asked to embed, warm-ups left out."""
    return [ t for ( _, _, texts ) in client.calls for t in texts if t != vb.WARM_TEXT ]


def rebuild( tmp_path, entries_, reuse, name="second", client=None ):
    client = client or FakeClient()
    stats  = {}
    out    = tmp_path / name
    m = vb.build_vectors( entries_, PURPOSE_A, client, out, pause_seconds=0, sleep=lambda s: None, reuse=reuse, stats=stats )
    return m, out, client, stats


def base_entries():
    return [ entry( "b", "pb", doc="Does b." ), entry( "a", "pa" ) ]


def test_an_unchanged_tree_embeds_nothing_and_writes_the_same_set( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    m, out2, client, stats = rebuild( tmp_path, base_entries(), live )
    assert embedded_texts( client ) == []
    assert stats == { n: { "reused": 2, "embedded": 0 } for n in vs.MATRICES }
    assert m[ "manifest_hash" ] == vs.load_vectors( out1 ).manifest_hash


def test_a_changed_docstring_embeds_only_the_prose_and_concat_rows_of_that_entry_and_equals_a_full_build( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    changed    = [ entry( "b", "pb", doc="Does b differently." ), entry( "a", "pa" ) ]
    m, out2, client, stats = rebuild( tmp_path, changed, live )
    assert stats[ "code" ] == { "reused": 2, "embedded": 0 }
    assert stats[ "prose" ] == { "reused": 1, "embedded": 1 } and stats[ "concat" ] == { "reused": 1, "embedded": 1 }
    assert sorted( embedded_texts( client ) ) == sorted( [ "b. Does b differently.", "m.py::b()\nb. Does b differently." ] )
    full_dir = tmp_path / "full"
    full     = vb.build_vectors( changed, PURPOSE_A, FakeClient(), full_dir, pause_seconds=0, sleep=lambda s: None )
    assert m[ "manifest_hash" ] == full[ "manifest_hash" ]
    for name in vs.MATRICES:
        assert ( out2 / vs.MATRIX_FILES[ name ] ).read_bytes() == ( full_dir / vs.MATRIX_FILES[ name ] ).read_bytes()


def test_a_new_entry_in_front_shifts_every_row_and_only_the_new_one_is_embedded( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    grown      = base_entries() + [ entry( "0first", "p0" ) ]
    m, out2, client, stats = rebuild( tmp_path, grown, live )
    assert stats == { n: { "reused": 2, "embedded": 1 } for n in vs.MATRICES }
    full_dir = tmp_path / "full"
    vb.build_vectors( grown, PURPOSE_A, FakeClient(), full_dir, pause_seconds=0, sleep=lambda s: None )
    for name in vs.MATRICES:
        assert ( out2 / vs.MATRIX_FILES[ name ] ).read_bytes() == ( full_dir / vs.MATRIX_FILES[ name ] ).read_bytes()


def test_a_removed_entry_is_dropped_and_nothing_is_embedded( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    m, out2, client, stats = rebuild( tmp_path, base_entries()[ :1 ], live )
    assert m[ "rows" ] == 1 and embedded_texts( client ) == []
    assert vs.load_vectors( out2 ).ids == [ "m.b" ]


def test_a_new_purpose_line_for_a_reused_entry_changes_its_text_and_is_embedded( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    purposes = { **PURPOSE_A, "pb": { "pin": "pb", "purpose": "Return b.", "prompt_hash": "ph", "writer_version": "w1" } }
    client, stats = FakeClient(), {}
    vb.build_vectors( base_entries(), purposes, client, tmp_path / "second", pause_seconds=0, sleep=lambda s: None, reuse=live, stats=stats )
    assert stats[ "code" ][ "embedded" ] == 0 and stats[ "prose" ] == { "reused": 1, "embedded": 1 }


def mutate_live( live, **changes ):
    """A copy of the live set whose manifest differs; the matrices and sidecar are the live ones."""
    manifest = copy.deepcopy( live.manifest )
    for key, value in changes.items():
        if key.startswith( "engines." ): manifest[ "engines" ][ key.split( "." )[ 1 ] ] = value
        else: manifest[ key ] = value
    return vs.VectorSet( manifest, live.ids, live.matrices, live.row_texts )


@pytest.mark.parametrize( "change, clause", [
    ( { "engines.code":  { **engines()[ "code" ],  "revision": "OLD" } },              "engines.code" ),
    ( { "engines.prose": { **engines()[ "prose" ], "revision": "OLD" } },              "engines.prose" ),
    ( { "device_class": "other gpu" },                                                 "device_class" ),
    ( { "libraries": { "numpy": "1.0" } },                                             "libraries" ),
    ( { "document_roles": { "prose": [ "prose", "query" ], "code": [ "code", "document" ], "concat": [ "prose", "document" ] } }, "document_roles" ),
] )
def test_each_reuse_guard_clause_alone_forces_a_full_embed_and_is_named( tmp_path, change, clause ):
    out1, live = first_build( tmp_path, base_entries() )
    stale      = mutate_live( live, **change )
    assert vb.reuse_mismatches( stale.manifest, FakeClient().info() ) == [ clause ]
    m, out2, client, stats = rebuild( tmp_path, base_entries(), stale )
    assert stats == { n: { "reused": 0, "embedded": 2 } for n in vs.MATRICES }
    assert len( embedded_texts( client ) ) == 6


def test_the_guard_passes_for_the_set_a_build_just_wrote( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    assert vb.reuse_mismatches( live.manifest, FakeClient().info() ) == []


def test_a_live_set_without_row_texts_is_never_reused( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    bare = vs.VectorSet( live.manifest, live.ids, live.matrices, None )
    m, out2, client, stats = rebuild( tmp_path, base_entries(), bare )
    assert stats == { n: { "reused": 0, "embedded": 2 } for n in vs.MATRICES }


def test_reused_rows_of_one_length_and_new_rows_of_another_are_a_named_shape_error( tmp_path ):
    out1, live = first_build( tmp_path, base_entries() )
    changed    = [ entry( "b", "pb", doc="Does b differently." ), entry( "a", "pa" ) ]
    with pytest.raises( CandidateError ) as e:
        rebuild( tmp_path, changed, live, client=FakeClient( wide_for=( "prose", "document" ) ) )
    assert e.value.code == EMBEDDING_SHAPE and "mixes" in e.value.detail


def test_a_build_without_reuse_still_writes_the_sidecar_and_reports_every_row_embedded( tmp_path ):
    m, out, client, stats = rebuild( tmp_path, base_entries(), None )
    assert ( out / vs.ROW_TEXTS_FILE ).is_file() and vs.ROW_TEXTS_FILE in m[ "files" ]
    assert stats == { n: { "reused": 0, "embedded": 2 } for n in vs.MATRICES }


@pytest.mark.parametrize( "drop", [ "engines", "device_class", "libraries", "document_roles" ] )
def test_a_live_manifest_missing_a_guard_field_is_a_named_mismatch_and_a_full_embed( tmp_path, drop ):
    out1, live = first_build( tmp_path, base_entries() )
    manifest   = { k: v for k, v in copy.deepcopy( live.manifest ).items() if k != drop }
    stale      = vs.VectorSet( manifest, live.ids, live.matrices, live.row_texts )
    assert vb.reuse_mismatches( manifest, FakeClient().info() ) == [ "manifest" ]
    m, out2, client, stats = rebuild( tmp_path, base_entries(), stale )
    assert stats == { n: { "reused": 0, "embedded": 2 } for n in vs.MATRICES }


@pytest.mark.parametrize( "field, value", [ ( "document_roles", [ 1 ] ), ( "engines", 5 ), ( "document_roles", { "prose": 7 } ) ] )
def test_a_guard_field_of_the_wrong_shape_is_a_named_mismatch( tmp_path, field, value ):
    out1, live = first_build( tmp_path, base_entries() )
    manifest   = { **copy.deepcopy( live.manifest ), field: value }
    assert vb.reuse_mismatches( manifest, FakeClient().info() ) == [ "manifest" ]


def test_the_default_batch_is_small_enough_for_the_model_servers_code_engine():
    """Pin the batch ceiling the code engine was measured to hold."""
    import inspect
    assert vb.BATCH_SIZE == 16
    assert inspect.signature( vb.build_vectors ).parameters[ "batch_size" ].default == vb.BATCH_SIZE


class SizeClient:
    """Answers one two-number vector per text and records each batch's lengths."""

    def __init__( self ): self.batches = []

    def embed( self, texts, content_type, role ):
        assert texts, "an empty batch was sent"
        assert len( self.batches ) < 100, "the batching did not advance"
        self.batches.append( [ len( t ) for t in texts ] )
        return [ [ float( len( t ) ), 0.0 ] for t in texts ]


def test_embed_all_is_the_public_name_and_the_old_private_name_is_the_same_function():
    assert vb._embed_all is vb.embed_all
    assert vb.embed_all.__name__ == "embed_all"


def test_a_batch_stops_before_rows_times_the_longest_text_passes_the_character_budget():
    texts  = [ "a" * 1000, "a" * 1000, "b" * 12000, "c" * 1000, "c" * 1000 ]
    client = SizeClient()
    out    = vb._embed_all( client, texts, "code", "document", 16, 0, lambda s: None )
    assert client.batches == [ [ 1000, 1000 ], [ 12000, 1000 ], [ 1000 ] ]
    assert [ v[ 0 ] for v in out ] == [ float( len( t ) ) for t in texts ]            # order and count kept


def test_a_text_longer_than_the_budget_is_sent_alone_and_the_next_text_starts_a_new_batch():
    texts  = [ "x" * ( vb.CHAR_BUDGET + 1 ), "y" ]
    client = SizeClient()
    vb._embed_all( client, texts, "code", "document", 16, 0, lambda s: None )
    assert client.batches == [ [ vb.CHAR_BUDGET + 1 ], [ 1 ] ]


def test_the_count_limit_still_applies_when_every_text_is_short():
    client = SizeClient()
    vb._embed_all( client, [ "z" ] * 5, "code", "document", 2, 0, lambda s: None )
    assert client.batches == [ [ 1, 1 ], [ 1, 1 ], [ 1 ] ]


def test_the_budget_is_pinned_below_the_measured_failure():
    """16 rows with a 3,857-character text is 61,712 and failed; 44,960 passed."""
    assert vb.CHAR_BUDGET <= 44960


def test_a_batch_that_lands_exactly_on_the_budget_is_kept_whole():
    half   = vb.CHAR_BUDGET // 2
    client = SizeClient()
    vb._embed_all( client, [ "a" * half, "b" * half, "c" * half ], "code", "document", 16, 0, lambda s: None )
    assert client.batches == [ [ half, half ], [ half ] ]


class RefusingClient:
    """Refuses any batch of more than limit texts, as a crowded GPU does, else answers."""

    def __init__( self, limit ):
        self.limit, self.batches = limit, []

    def embed( self, texts, content_type, role ):
        self.batches.append( len( texts ) )
        if len( texts ) > self.limit: raise RuntimeError( "HTTP 500: Internal Server Error" )
        return [ [ float( len( t ) ), 0.0 ] for t in texts ]


def test_a_refused_batch_is_retried_in_halves_down_to_what_the_server_takes_and_order_is_kept():
    texts, naps = [ "t" * n for n in range( 1, 9 ) ], []
    client = RefusingClient( 2 )
    out    = vb.embed_all( client, texts, "code", "document", 8, 0.5, naps.append )
    assert [ v[ 0 ] for v in out ] == [ float( n ) for n in range( 1, 9 ) ]
    assert client.batches == [ 8, 4, 2, 2, 4, 2, 2 ], "8 refused, then 4 refused, 2 and 2 taken, then 4 refused, 2 and 2 taken"
    assert naps.count( 0.5 ) == 6, "a pause before each half"


def test_a_single_text_the_server_refuses_raises_the_client_error_after_one_try():
    client = RefusingClient( 0 )
    with pytest.raises( RuntimeError, match="HTTP 500" ):
        vb.embed_all( client, [ "only" ], "code", "document", 8, 0, lambda s: None )
    assert client.batches == [ 1 ]


def test_a_batch_the_server_takes_is_not_split():
    client = RefusingClient( 8 )
    vb.embed_all( client, [ "a", "b", "c" ], "code", "document", 8, 0, lambda s: None )
    assert client.batches == [ 3 ]


def test_a_pass_stops_with_service_saturated_once_the_refusals_pass_the_limit_and_the_message_names_the_service():
    client = RefusingClient( 0 )                  # refuses every call, a batch of one included
    with pytest.raises( CandidateError ) as caught:
        vb.embed_all( client, [ "t" * n for n in range( 1, 9 ) ], "code", "document", 8, 0, lambda s: None, refusal_limit=3 )
    message = str( caught.value )
    assert caught.value.code == SERVICE_SATURATED and client.batches == [ 8, 4, 2, 1 ], "the fourth refusal passes the limit of three, so no fifth call is made"
    assert "embeddings service" in message and "FastAPI embeddings route" in message and "refused 4 calls" in message and "limit of 3" in message and "RuntimeError" in message
    assert "free" not in message.lower() and "GPU memory" not in message and "CUDA" not in message
    assert isinstance( caught.value.__cause__, RuntimeError ), "the client's own error stays on the chain"


def test_a_service_that_refuses_every_call_ends_the_pass_with_service_saturated_at_the_first_single_text_even_under_the_limit():
    client = RefusingClient( 0 )
    with pytest.raises( CandidateError ) as caught:
        vb.embed_all( client, [ "t" * n for n in range( 1, 17 ) ], "code", "document", 16, 0, lambda s: None, refusal_limit=32 )
    assert caught.value.code == SERVICE_SATURATED and client.batches == [ 16, 8, 4, 2, 1 ], "five refusals, well under 32"
    assert "refused 5 calls" in str( caught.value ) and "HTTP 500" not in str( caught.value ) and isinstance( caught.value.__cause__, RuntimeError )


def test_the_refused_server_text_is_kept_off_the_message_because_it_may_speak_of_hardware():
    class Cuda:
        def embed( self, texts, content_type, role ): raise RuntimeError( "HTTP 500: CUDA out of memory, free GPU memory" )
    with pytest.raises( CandidateError ) as caught:
        vb.embed_all( Cuda(), [ "a" ], "code", "document", 8, 0, lambda s: None, refusal_limit=0 )
    assert "CUDA" not in str( caught.value ) and "GPU memory" not in str( caught.value ) and "CUDA" in str( caught.value.__cause__ )


def test_refusals_at_or_under_the_limit_do_not_stop_the_pass():
    client = RefusingClient( 2 )                  # eight texts: refusals at 8 and 4, then 4 again, three in all
    out    = vb.embed_all( client, [ "t" * n for n in range( 1, 9 ) ], "code", "document", 8, 0, lambda s: None, refusal_limit=3 )
    assert len( out ) == 8 and client.batches == [ 8, 4, 2, 2, 4, 2, 2 ]


def test_without_a_limit_the_pass_keeps_halving_and_raises_what_the_client_raised():
    client = RefusingClient( 0 )
    with pytest.raises( RuntimeError, match="HTTP 500" ):
        vb.embed_all( client, [ "a", "b", "c", "d" ], "code", "document", 8, 0, lambda s: None )
    assert client.batches == [ 4, 2, 1 ], "no count, no saturation error: the single text raises the client's error"


def test_the_count_is_shared_across_batches_of_one_pass():
    class RefusesEveryFirstCall:
        def __init__( self ): self.n = 0
        def embed( self, texts, content_type, role ):
            self.n += 1
            if len( texts ) > 1: raise RuntimeError( "HTTP 500" )
            return [ [ 1.0, 0.0 ] for _ in texts ]
    with pytest.raises( CandidateError ) as caught:
        vb.embed_all( RefusesEveryFirstCall(), [ "a", "b", "c", "d", "e", "f" ], "code", "document", 2, 0, lambda s: None, refusal_limit=2 )
    assert caught.value.code == SERVICE_SATURATED and "refused 3 calls" in str( caught.value ), "one refusal per batch of two, three batches"


class UnreachableError( Exception ):
    """A refusal that is not a RuntimeError, like the embedding provider's unreachable error."""


def test_a_refusal_that_is_not_a_runtime_error_is_also_retried_in_halves():
    class Client:
        def __init__( self ): self.batches = []
        def embed( self, texts, content_type, role ):
            self.batches.append( len( texts ) )
            if len( texts ) > 1: raise UnreachableError( "HTTP batch fallback unreachable after 3 attempts" )
            return [ [ 1.0, 0.0 ] for _ in texts ]
    client = Client()
    out    = vb.embed_all( client, [ "a", "b", "c", "d" ], "code", "document", 8, 0, lambda s: None )
    assert len( out ) == 4 and client.batches == [ 4, 2, 1, 1, 2, 1, 1 ]


def test_on_batch_gets_each_batch_with_its_start_and_vectors_once_its_halves_are_in():
    seen, client = [], RefusingClient( 2 )
    vb.embed_all( client, [ "a", "bb", "ccc", "dddd", "eeeee" ], "code", "document", 4, 0, lambda s: None, on_batch=lambda start, vectors: seen.append( ( start, [ v[ 0 ] for v in vectors ] ) ) )
    assert seen == [ ( 0, [ 1.0, 2.0, 3.0, 4.0 ] ), ( 4, [ 5.0 ] ) ], "the refused batch of four reaches on_batch whole, once its halves are in"


def test_a_crash_on_a_later_batch_leaves_the_earlier_batches_already_handed_to_on_batch():
    class DiesOnThird:
        def __init__( self ): self.n = 0
        def embed( self, texts, content_type, role ):
            self.n += 1
            if self.n >= 3: raise ConnectionError( "model server gone" )          # gone for good, so the halves fail too
            return [ [ float( len( t ) ), 0.0 ] for t in texts ]
    seen = []
    with pytest.raises( ConnectionError ):
        vb.embed_all( DiesOnThird(), [ "a", "b", "c", "d", "e", "f" ], "code", "document", 2, 0, lambda s: None, on_batch=lambda start, vectors: seen.append( start ) )
    assert seen == [ 0, 2 ]


def test_a_short_reply_raises_before_its_batch_reaches_on_batch_so_nothing_is_cached_under_the_wrong_texts():
    class ShortOnSecond:
        def __init__( self ): self.n = 0
        def embed( self, texts, content_type, role ):
            self.n += 1
            out = [ [ float( len( t ) ), 0.0 ] for t in texts ]
            return out[ :-1 ] if self.n == 2 else out                               # the second batch comes back one vector short
    seen = []
    with pytest.raises( CandidateError ) as caught:
        vb.embed_all( ShortOnSecond(), [ "a", "bb", "ccc", "dddd" ], "code", "document", 2, 0, lambda s: None, on_batch=lambda start, vectors: seen.append( start ) )
    assert caught.value.code == EMBEDDING_SHAPE and "asked for 2 vectors and got 1" in str( caught.value )
    assert seen == [ 0 ], "only the whole first batch was handed on; the short one never was"


def test_a_long_reply_raises_too_so_an_extra_vector_never_shifts_the_rest_onto_the_wrong_texts():
    class LongReply:
        def embed( self, texts, content_type, role ):
            return [ [ float( len( t ) ), 0.0 ] for t in texts ] + [ [ 9.0, 9.0 ] ]   # one vector more than asked for
    seen = []
    with pytest.raises( CandidateError ) as caught:
        vb.embed_all( LongReply(), [ "a", "bb" ], "code", "document", 2, 0, lambda s: None, on_batch=lambda start, vectors: seen.append( start ) )
    assert caught.value.code == EMBEDDING_SHAPE and "asked for 2 vectors and got 3" in str( caught.value ) and seen == []
