"""
Unit tests for the manual build driver: the job writer, the run and the command line.

The index, the job transport and the embeddings client are fakes. The run is checked end to end
against a real sealed set in a temporary folder.
"""
import configparser
import hashlib
import json
import pathlib
import re
import time

import pytest

from cosa.repo.symindex import candidate_build as cb
from cosa.repo.symindex.candidates import purpose_lines as pl
from cosa.repo.symindex.candidates import vector_store as vs
from cosa.repo.symindex.candidates.errors import CandidateError, STORAGE_KEY_MISSING

import test_candidates_vector_build as tvb
from test_candidates_storage_paths import FakeConfig
from cosa.utils import util as cu


# ── the bounded-job writer ──────────────────────────────────────────────────


class Clock:
    def __init__( self ): self.now = 0.0
    def __call__( self ):   return self.now
    def sleep( self, s ):   self.now += s


def test_writer_sends_ids_and_two_file_names_then_reads_the_response( tmp_path ):
    sent = []

    def submit( payload ):
        sent.append( payload )
        resp = [ p for p in payload[ "args" ][ "prompt" ].split() if "response-" in p ][ 0 ].rstrip( "," ).rstrip( "." )
        pathlib_write( resp, [ { "id": "m.a", "purpose": "Return a." }, { "id": "m.b", "purpose": "Return b." } ] )

    w = cb.BoundedJobWriter( tmp_path / "work", submit )
    assert w( [ "m.a", "m.b" ] ) == { "m.a": "Return a.", "m.b": "Return b." }
    assert sent[ 0 ][ "command" ] == "agent router go to claude code"
    assert sent[ 0 ][ "args" ][ "task_type" ] == "BOUNDED"
    prompt = sent[ 0 ][ "args" ][ "prompt" ]
    assert prompt.startswith( pl.PROMPT_TEXT )
    request = next( tmp_path.glob( "work/request-*.json" ) )
    assert json.loads( request.read_text() ) == { "ids": [ "m.a", "m.b" ] }
    assert str( request ) in prompt


def pathlib_write( path, obj ):
    import pathlib
    pathlib.Path( path ).write_text( json.dumps( obj ), encoding="utf-8" )


def test_writer_removes_a_stale_response_before_it_submits( tmp_path ):
    work = tmp_path / "work"
    work.mkdir()
    ids  = [ "m.a" ]
    import hashlib
    key  = hashlib.sha256( "m.a".encode() ).hexdigest()[ :12 ]
    ( work / f"response-{key}.json" ).write_text( json.dumps( [ { "id": "m.a", "purpose": "STALE." } ] ) )
    seen = {}

    def submit( payload ):
        seen[ "stale_gone" ] = not ( work / f"response-{key}.json" ).exists()
        pathlib_write( work / f"response-{key}.json", [ { "id": "m.a", "purpose": "Fresh." } ] )

    assert cb.BoundedJobWriter( work, submit )( ids ) == { "m.a": "Fresh." }
    assert seen[ "stale_gone" ] is True


def test_writer_waits_by_polling_until_the_file_appears( tmp_path ):
    clock = Clock()
    state = { "n": 0 }

    def submit( payload ): pass

    def sleep( s ):
        clock.sleep( s )
        state[ "n" ] += 1
        if state[ "n" ] == 3:
            import hashlib
            key = hashlib.sha256( b"m.a" ).hexdigest()[ :12 ]
            pathlib_write( tmp_path / "work" / f"response-{key}.json", [ { "id": "m.a", "purpose": "Done." } ] )

    w = cb.BoundedJobWriter( tmp_path / "work", submit, timeout=100, poll=5, sleep=sleep, clock=clock )
    assert w( [ "m.a" ] ) == { "m.a": "Done." }
    assert state[ "n" ] == 3 and clock.now == 15


def test_writer_times_out_when_no_response_comes( tmp_path ):
    clock = Clock()
    w = cb.BoundedJobWriter( tmp_path / "work", lambda p: None, timeout=20, poll=10, sleep=clock.sleep, clock=clock )
    with pytest.raises( TimeoutError, match="no response file" ):
        w( [ "m.a" ] )


def _unparseable_then( tmp_path, good, bad_text, monkeypatch, bad_times=1 ):
    # A submit that writes bad_text bad_times times, then good; returns ( writer, calls, saved texts ).
    import hashlib
    key   = hashlib.sha256( b"m.a" ).hexdigest()[ :12 ]
    calls = []
    saved = []
    monkeypatch.setattr( cb.jor, "save_raw_response", lambda text, label: saved.append( ( label, text ) ) or f"/dump/{len( saved )}.txt" )
    monkeypatch.setattr( cb.sp, "purpose_label", lambda: "configured-purpose" )

    def submit( payload ):
        calls.append( payload )
        path = tmp_path / "work" / f"response-{key}.json"
        if len( calls ) <= bad_times: path.write_text( bad_text, encoding="utf-8" )
        else:                          pathlib_write( path, good )

    return cb.BoundedJobWriter( tmp_path / "work", submit ), calls, saved


BAD_QUOTES = '[ { "id": "m.a", "purpose": "Return the "quoted" value." } ]'


def test_writer_saves_an_unparseable_response_and_asks_once_more( tmp_path, monkeypatch ):
    w, calls, saved = _unparseable_then( tmp_path, [ { "id": "m.a", "purpose": "Return a." } ], BAD_QUOTES, monkeypatch )
    assert w( [ "m.a" ] ) == { "m.a": "Return a." }
    assert len( calls ) == 2 and saved == [ ( "configured-purpose", BAD_QUOTES ) ]


def test_writer_refuses_after_two_unparseable_responses_naming_the_saved_file( tmp_path, monkeypatch ):
    w, calls, saved = _unparseable_then( tmp_path, [], BAD_QUOTES, monkeypatch, bad_times=2 )
    with pytest.raises( ValueError, match=r"not valid JSON after a retry.*saved to /dump/2.txt" ):
        w( [ "m.a" ] )
    assert len( calls ) == 2 and len( saved ) == 2


@pytest.mark.parametrize( "body", [ { "id": "m.a" }, [ { "id": "m.a" } ], [ "m.a" ] ] )
def test_writer_refuses_a_response_that_is_not_a_list_of_id_purpose_objects( tmp_path, body ):
    import hashlib
    key = hashlib.sha256( b"m.a" ).hexdigest()[ :12 ]
    w = cb.BoundedJobWriter( tmp_path / "work", lambda p: pathlib_write( tmp_path / "work" / f"response-{key}.json", body ) )
    with pytest.raises( ValueError, match="not a list" ):
        w( [ "m.a" ] )


# ── the run ─────────────────────────────────────────────────────────────────


@pytest.fixture
def world( tmp_path, monkeypatch ):
    """A fake index of two public entries, and a data directory inside tmp_path."""
    symbols = [ tvb.entry( "b", "pb", doc="Does b." ), tvb.entry( "a", "pa" ) ]
    for s in symbols: s.update( lang="py", kind="function", line=1, public=True )
    monkeypatch.setattr( cb.sx_build, "ensure", lambda root: "gen" )
    monkeypatch.setattr( cb.sx_build, "read_searchable", lambda gen: symbols )
    monkeypatch.setattr( cb.sx_build, "read_header", lambda gen: { "manifest": { "m.py": [ 1, 2 ] }, "symbols_sha": "sha-1" } )
    monkeypatch.setattr( cb, "data_dir", lambda root: tmp_path / "data" )
    environ = {}
    return { "root": tmp_path / "repo", "data": tmp_path / "data", "environ": environ, "symbols": symbols }


class ConfigFor:
    def get( self, key, default=None, silent=False, return_type="string" ):
        return { "reuse candidate vectors subdir": "vec", "reuse candidate query cache subdir": "qc",
                 "reuse candidate purpose lines subdir": "pl" }.get( key, default )


def answering_writer( calls ):
    def w( ids ):
        calls.append( list( ids ) )
        return { i: f"Return {i}." for i in ids }
    return w


def test_run_writes_lines_builds_the_set_swaps_it_in_and_clears_stale_queries( world, tmp_path, screen_fixture=None ):
    calls, client = [], tvb.FakeClient()
    stale = tmp_path / "data" / "qc"
    stale.mkdir( parents=True )
    ( stale / "old.json" ).write_text( json.dumps( { "manifest_hash": "gone", "vectors": {} } ) )

    report = cb.run( world[ "root" ], answering_writer( calls ), client, config=ConfigFor(), environ={} )

    assert calls == [ [ "m.a", "m.b" ] ] or sorted( calls[ 0 ] ) == [ "m.a", "m.b" ]
    assert report[ "purposes" ][ "written" ] == 2
    assert report[ "rows" ] == 2
    assert report[ "stale_queries_cleared" ] == 1
    live = tmp_path / "data" / "vec"
    s    = vs.load_vectors( live )
    assert s.ids == [ "m.a", "m.b" ] and s.manifest_hash == report[ "manifest_hash" ]
    assert not ( tmp_path / "data" / "vec.new" ).exists()
    rows = pl.load_lines( tmp_path / "data" / "pl" / "purpose.jsonl" )
    assert { r[ "writer_version" ] for r in rows.values() } == { cb.WRITER_VERSION }
    assert any( "Return m.a." in t for c in client.calls for t in c[ 2 ] )     # the stored line reached the embedded text


def test_a_second_run_sends_no_ids_to_the_writer_and_replaces_a_leftover_new_folder( world, tmp_path ):
    calls = []
    cb.run( world[ "root" ], answering_writer( calls ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    leftover = tmp_path / "data" / "vec.new"
    leftover.mkdir()
    ( leftover / "junk" ).write_text( "x" )
    r2 = cb.run( world[ "root" ], answering_writer( calls ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    assert len( calls ) == 1
    assert r2[ "purposes" ][ "kept" ] == 2 and r2[ "purposes" ][ "written" ] == 0
    assert not leftover.exists()


def test_a_run_whose_build_fails_leaves_the_live_set_alone( world, tmp_path ):
    cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    before = vs.load_vectors( tmp_path / "data" / "vec" ).manifest_hash
    with pytest.raises( CandidateError ):
        cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient( revision=None ), config=ConfigFor(), environ={} )
    assert vs.load_vectors( tmp_path / "data" / "vec" ).manifest_hash == before


# ── the command line ────────────────────────────────────────────────────────


def test_main_prints_the_report_and_returns_zero( capsys ):
    seen = {}

    def fake_run( root, writer, client, environ=None, batch_size=25, index=None, out_dir=None ):
        seen.update( root=root, writer=writer, client=client, batch_size=batch_size )
        return { "rows": 3 }

    import cosa.repo.symindex.candidate_build as mod
    orig, mod.run = mod.run, fake_run
    try:
        rc = cb.main( [ "--root", "/repo" ], environ={}, writer_factory=lambda args: "WRITER", client="CLIENT" )
    finally:
        mod.run = orig
    assert rc == 0
    assert json.loads( capsys.readouterr().out ) == { "rows": 3 }
    assert seen == { "root": "/repo", "writer": "WRITER", "client": "CLIENT", "batch_size": 25 }


def test_main_builds_the_default_writer_from_the_test_credentials( monkeypatch, tmp_path, capsys ):
    submitted = []
    monkeypatch.setattr( cb.harness_schedule, "submit", lambda payload, url, email, pw: submitted.append( ( payload, url, email, pw ) ) )
    monkeypatch.setattr( cb, "data_dir", lambda root: tmp_path )
    seen = {}

    def fake_run( root, writer, client, environ=None, batch_size=25, index=None, out_dir=None ):
        seen[ "writer" ] = writer
        writer.submit( { "x": 1 } )
        return { "rows": 0 }

    monkeypatch.setattr( cb, "run", fake_run )
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: tmp_path / "main" )
    monkeypatch.setattr( cb, "default_out_dir", lambda root: root / "src" / "docs" / "index" )
    env = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e@x", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": "pw",
            "LUPIN_REUSE_CANDIDATE_HANDOFF_DIR": str( tmp_path / "main" / "io" / "h" ),
            "LUPIN_REUSE_CANDIDATE_CONTAINER_ROOT": "/var/lupin" }
    assert cb.main( [ "--root", str( tmp_path / "main" ) ], environ=env, client="C" ) == 0
    w = seen[ "writer" ]
    assert isinstance( w, cb.BoundedJobWriter )
    assert w.work_dir == tmp_path / "main" / "io" / "h"
    assert w.index_path == "/var/lupin/src/docs/index/current/symbols.jsonl"
    assert w.to_container( tmp_path / "main" / "io" / "h" / "r.json" ) == "/var/lupin/io/h/r.json"
    assert submitted == [ ( { "x": 1 }, "http://localhost:7999", "e@x", "pw" ) ]


def test_main_uses_the_server_url_variable_and_the_endpoint_client_by_default( monkeypatch, tmp_path ):
    monkeypatch.setattr( cb, "data_dir", lambda root: tmp_path )
    seen = {}
    monkeypatch.setattr( cb, "run", lambda root, writer, client, environ=None, batch_size=25, index=None, out_dir=None: seen.update( client=client ) or { "rows": 0 } )
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: tmp_path )
    monkeypatch.setattr( cb, "default_out_dir", lambda root: root / "src" / "docs" / "index" )
    env = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": "p",
            "LUPIN_APP_SERVER_URL": "http://test:8000", "LUPIN_REUSE_CANDIDATE_HANDOFF_DIR": str( tmp_path / "io" ),
            "LUPIN_REUSE_CANDIDATE_CONTAINER_ROOT": "/var/lupin" }
    assert cb.main( [ "--root", str( tmp_path ) ], environ=env ) == 0
    assert isinstance( seen[ "client" ], cb.vb.EndpointClient )


def test_main_reports_a_named_error_and_returns_two( capsys ):
    def factory( args ): raise CandidateError( STORAGE_KEY_MISSING, "no key" )

    assert cb.main( [ "--root", "/repo" ], environ={}, writer_factory=factory, client="C" ) == 2
    assert json.loads( capsys.readouterr().out ) == { "error": "STORAGE_KEY_MISSING", "detail": "no key" }


# ── container paths in the prompt, and the sample mode ──────────────────────


def test_the_prompt_names_the_container_paths_and_the_index( tmp_path ):
    sent = []
    key  = None

    def submit( payload ):
        sent.append( payload )
        import hashlib
        k = hashlib.sha256( b"m.a" ).hexdigest()[ :12 ]
        pathlib_write( tmp_path / "work" / f"response-{k}.json", [ { "id": "m.a", "purpose": "Return a." } ] )

    to_c = lambda p: str( p ).replace( str( tmp_path ), "/var/lupin" )
    w = cb.BoundedJobWriter( tmp_path / "work", submit, to_container=to_c, index_path="/var/lupin/src/docs/index/current/symbols.jsonl" )
    assert w( [ "m.a" ] ) == { "m.a": "Return a." }
    prompt = sent[ 0 ][ "args" ][ "prompt" ]
    assert "/var/lupin/work/request-" in prompt and "/var/lupin/work/response-" in prompt
    assert str( tmp_path ) not in prompt
    assert "/var/lupin/src/docs/index/current/symbols.jsonl" in prompt


def test_sample_purposes_takes_every_kth_entry_into_its_own_store( world, tmp_path, screen_for_sample=None ):
    symbols = world[ "symbols" ]
    for i in range( 6 ): symbols.append( { **tvb.entry( f"z{i}", f"pz{i}" ), "lang": "py", "kind": "function", "line": 1, "public": True } )
    # the index holds m.b, m.a, m.z0..m.z5; sorted that is a, b, z0..z5 (8 entries), count 4 gives step 2.
    # The pins run in the reverse of the id order, so a sort by pin would choose other entries.
    for rank, sym in enumerate( sorted( symbols, key=lambda e: e[ "id" ] ) ): sym[ "pin" ] = f"p{len( symbols ) - rank:02d}"
    calls = []
    report = cb.sample_purposes( world[ "root" ], answering_writer( calls ), tmp_path / "s" / "sample.jsonl", 4, batch_size=2 )
    assert report[ "ids" ] == [ "m.a", "m.z0", "m.z2", "m.z4" ]
    assert calls == [ [ "m.a", "m.z0" ], [ "m.z2", "m.z4" ] ]
    assert report[ "written" ] == 4
    assert not ( tmp_path / "data" / "pl" ).exists()
    again = cb.sample_purposes( world[ "root" ], answering_writer( [] ), tmp_path / "s2" / "sample.jsonl", 4 )
    assert again[ "ids" ] == report[ "ids" ]


def test_sample_purposes_takes_at_most_count_when_the_step_leaves_a_tail( world, tmp_path ):
    symbols = world[ "symbols" ]
    for i in range( 3 ): symbols.append( { **tvb.entry( f"y{i}", f"py{i}" ), "lang": "py", "kind": "function", "line": 1, "public": True } )
    # sorted: a, b, y0, y1, y2 (5 entries), count 3 gives step 1 and the first three
    report = cb.sample_purposes( world[ "root" ], answering_writer( [] ), tmp_path / "t.jsonl", 3 )
    assert report[ "ids" ] == [ "m.a", "m.b", "m.y0" ]


def test_main_sample_mode_writes_the_store_and_builds_nothing( world, tmp_path, capsys ):
    argv = [ "--root", str( world[ "root" ] ), "--sample", "2", "--store", str( tmp_path / "s.jsonl" ), "--batch-size", "1" ]
    calls = []
    assert cb.main( argv, environ={}, writer_factory=lambda a: answering_writer( calls ), client="NOT USED" ) == 0
    out = json.loads( capsys.readouterr().out )
    assert out[ "written" ] == 2 and len( out[ "ids" ] ) == 2
    assert [ len( c ) for c in calls ] == [ 1, 1 ]


def test_run_passes_the_batch_size_through( world, tmp_path ):
    world[ "symbols" ].append( { **tvb.entry( "c", "pc" ), "lang": "py", "kind": "function", "line": 1, "public": True } )
    calls = []
    cb.run( world[ "root" ], answering_writer( calls ), tvb.FakeClient(), config=ConfigFor(), environ={}, batch_size=2 )
    assert calls == [ [ "m.b", "m.a" ], [ "m.c" ] ]


def test_main_hands_the_batch_size_to_run( monkeypatch ):
    seen = {}
    monkeypatch.setattr( cb, "run", lambda root, writer, client, environ=None, batch_size=25, index=None, out_dir=None: seen.update( batch_size=batch_size ) or { "rows": 0 } )
    assert cb.main( [ "--root", "/repo", "--batch-size", "7" ], environ={}, writer_factory=lambda a: "W", client="C" ) == 0
    assert seen == { "batch_size": 7 }


# ── refused arguments ───────────────────────────────────────────────────────


@pytest.mark.parametrize( "argv, named", [
    ( [ "--root", "/repo", "--batch-size", "0" ],                            "--batch-size must be 1 or more, got 0" ),
    ( [ "--root", "/repo", "--sample", "-3", "--store", "/s.jsonl" ],        "--sample must be 1 or more" ),
    ( [ "--root", "/repo", "--sample", "5" ],                                "--sample needs --store" ),
] )
def test_main_refuses_a_bad_option_by_name( argv, named, capsys ):
    with pytest.raises( SystemExit ) as e:
        cb.main( argv, environ={}, writer_factory=lambda a: pytest.fail( "the writer must not be built" ), client="C" )
    assert e.value.code == 2
    assert named in capsys.readouterr().err


def test_main_refuses_a_worktree_root_and_names_the_main_checkout( monkeypatch, tmp_path, capsys ):
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: tmp_path / "main" )
    env = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": "p" }
    with pytest.raises( SystemExit ) as e:
        cb.main( [ "--root", str( tmp_path / "wt" ) ], environ=env, client="C" )
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert f"--root {tmp_path / 'wt'} is a worktree" in err and f"Pass --root {tmp_path / 'main'}" in err


# ── build info, the build lock and the extracted job writer ─────────────────


def test_run_writes_the_build_info_into_the_new_set_before_the_swap_and_returns_it( world, tmp_path ):
    from cosa.repo.symindex.candidates import freshness as fr
    report = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={}, built_at="2026-10-15T14:00:00+00:00" )
    info   = fr.read_build_info( tmp_path / "data" / "vec" )
    assert info == { "index_manifest": fr.index_manifest( { "manifest": { "m.py": [ 1, 2 ] } } ), "symbols_sha": "sha-1", "built_at": "2026-10-15T14:00:00+00:00",
                     "unwritten_pins": [], "settled_pins": [] }
    assert report[ "index_manifest" ] == info[ "index_manifest" ] and report[ "built_at" ] == info[ "built_at" ]
    assert vs.load_vectors( tmp_path / "data" / "vec" ).manifest_hash == report[ "manifest_hash" ]


def test_the_build_info_does_not_enter_the_manifest_hash( world, tmp_path ):
    one = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={}, built_at="2026-10-15T14:00:00+00:00" )
    two = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={}, built_at="2026-10-16T09:00:00+00:00" )
    assert one[ "manifest_hash" ] == two[ "manifest_hash" ] and one[ "built_at" ] != two[ "built_at" ]


def test_run_stamps_the_current_utc_time_when_no_time_is_given( world ):
    report = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    assert report[ "built_at" ].endswith( "+00:00" )


def test_make_job_writer_refuses_a_worktree_by_value_error_and_a_missing_credential_by_name( monkeypatch, tmp_path ):
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: tmp_path / "main" )
    with pytest.raises( ValueError, match="is a worktree" ):
        cb.make_job_writer( str( tmp_path / "wt" ), "http://x", {} )
    with pytest.raises( CandidateError ) as e:
        cb.make_job_writer( str( tmp_path / "main" ), "http://x", { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e" } )
    assert e.value.code == "DEPENDENCY_MISSING" and "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" in e.value.detail


def test_the_build_info_is_in_the_new_set_at_the_moment_of_the_swap( world, monkeypatch ):
    seen = {}
    real = cb.vs.swap_in

    def watching( new_dir, live_dir ):
        seen[ "info_in_new_set" ] = ( new_dir / "build-info.json" ).is_file()
        real( new_dir, live_dir )

    monkeypatch.setattr( cb.vs, "swap_in", watching )
    cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    assert seen == { "info_in_new_set": True }


# ── the run lends the live set's vectors to the next build ──────────────────


def test_a_second_run_after_one_changed_docstring_reuses_the_other_rows( world, tmp_path ):
    cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    world[ "symbols" ][ 0 ][ "doc" ] = "Does b differently."
    client = tvb.FakeClient()
    report = cb.run( world[ "root" ], answering_writer( [] ), client, config=ConfigFor(), environ={} )
    assert report[ "vectors" ][ "code" ] == { "reused": 2, "embedded": 0 }
    assert report[ "vectors" ][ "prose" ] == { "reused": 1, "embedded": 1 }
    assert sum( len( c[ 2 ] ) for c in client.calls if c[ 2 ] != [ tvb.vb.WARM_TEXT ] ) == 2
    assert vs.load_vectors( tmp_path / "data" / "vec" ).manifest_hash == report[ "manifest_hash" ]


def test_the_vector_ids_equal_the_ids_the_lookup_uploads_as_the_stage( world, tmp_path ):
    from lupin_mcp import reuse_tools
    leaky = tvb.entry( "leaky", "pl", doc="Mail ops@example.com." )
    leaky.update( lang="py", kind="function", line=1, public=True )
    world[ "symbols" ].append( leaky )

    cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )

    staged = [ e[ "id" ] for e in reuse_tools.sendable( world[ "symbols" ], () )[ 0 ] ]     # the call prepare() makes
    assert "m.leaky" in { e[ "id" ] for e in world[ "symbols" ] } and "m.leaky" not in staged
    assert len( staged ) == 2
    assert vs.load_vectors( tmp_path / "data" / "vec" ).ids == sorted( staged )


def test_unwritten_pins_come_from_the_staged_entries_only( world ):
    leaky = tvb.entry( "leaky", "pl", doc="Mail ops@example.com." )
    leaky.update( lang="py", kind="function", line=1, public=True )
    world[ "symbols" ].append( leaky )

    def skips_a( ids ): return { i: f"Return {i}." for i in ids if i != "m.a" }

    report = cb.run( world[ "root" ], skips_a, tvb.FakeClient(), config=ConfigFor(), environ={} )

    assert sorted( report[ "unwritten_pins" ] ) == [ "pa" ]       # pl is not sendable, so it is neither staged nor owed a line


def test_the_vector_rows_carry_the_blanked_signature_the_stage_holds( world ):
    world[ "symbols" ][ 0 ][ "sig" ] = "(token=\"SECRET_DEFAULT_VALUE\")"
    client = tvb.FakeClient()

    cb.run( world[ "root" ], answering_writer( [] ), client, config=ConfigFor(), environ={} )

    sent = [ t for c in client.calls for t in c[ 2 ] ]
    assert any( "m.py::b(" in t for t in sent )
    assert not any( "SECRET_DEFAULT_VALUE" in t for t in sent )


def test_a_live_set_that_does_not_load_is_rebuilt_in_full_with_no_error( world, tmp_path ):
    cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    ( tmp_path / "data" / "vec" / "row_texts.jsonl" ).write_text( "{bad\n" )
    report = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    assert report[ "vectors" ] == { n: { "reused": 0, "embedded": 2 } for n in vs.MATRICES }
    assert vs.load_vectors( tmp_path / "data" / "vec" ).row_texts is not None


def test_the_first_run_has_no_live_set_to_lend_and_embeds_everything( world ):
    report = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    assert report[ "vectors" ] == { n: { "reused": 0, "embedded": 2 } for n in vs.MATRICES }


@pytest.mark.parametrize( "text", [ "{}", "[]", "null" ] )
def test_a_live_manifest_that_is_not_a_sealed_manifest_is_rebuilt_in_full_with_no_error( world, tmp_path, text ):
    cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    ( tmp_path / "data" / "vec" / "manifest.json" ).write_text( text )
    report = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={} )
    assert report[ "vectors" ] == { n: { "reused": 0, "embedded": 2 } for n in vs.MATRICES }
    assert vs.load_vectors( tmp_path / "data" / "vec" ).row_texts is not None


# ── a tree-local build: --index is read only and --out-dir stays out of the tracked tree ─────────


@pytest.fixture
def main_repo( tmp_path ):
    """A real git repository with a tracked src/ folder and an ignored io/ folder."""
    import subprocess
    main = tmp_path / "main"
    ( main / "src" / "docs" ).mkdir( parents=True )
    ( main / "src" / "docs" / "a.txt" ).write_text( "x" )
    ( main / ".gitignore" ).write_text( "io/\n.claude/worktrees/\n" )
    subprocess.run( [ "git", "init", "-q", str( main ) ], check=True )
    return main


def test_tree_path_refusal_allows_an_ignored_folder_inside_main( main_repo, tmp_path ):
    index = tmp_path / "idx" / "current" / "symbols.jsonl"
    assert cb.tree_path_refusal( index, main_repo / ".claude" / "worktrees" / "seat" / "io" / "out", main_repo ) is None
    assert cb.tree_path_refusal( index, main_repo / "io" / "out", main_repo ) is None


def test_tree_path_refusal_names_a_folder_outside_main_because_the_container_cannot_see_it( main_repo, tmp_path ):
    why = cb.tree_path_refusal( tmp_path / "idx" / "symbols.jsonl", tmp_path / "elsewhere", main_repo )
    assert why is not None and "outside the main checkout" in why and "container mounts" in why


def test_tree_path_refusal_refuses_when_git_cannot_answer( tmp_path ):
    not_a_repo = tmp_path / "plain"
    ( not_a_repo / "io" ).mkdir( parents=True )
    why = cb.tree_path_refusal( tmp_path / "idx" / "symbols.jsonl", not_a_repo / "io", not_a_repo )      # git answers 128 here
    assert why is not None and "tracked tree of the main checkout" in why


@pytest.mark.parametrize( "where", [ "src/docs/out", "src", "." ] )
def test_tree_path_refusal_names_a_tracked_folder_of_main( main_repo, tmp_path, where ):
    why = cb.tree_path_refusal( tmp_path / "idx" / "symbols.jsonl", main_repo / where, main_repo )
    assert why is not None and "tracked tree of the main checkout" in why and "--out-dir" in why


@pytest.mark.parametrize( "out", [ "gen", "gen/sub", "" ] )
def test_tree_path_refusal_names_an_out_dir_that_overlaps_the_index_folder( main_repo, tmp_path, out ):
    gen = tmp_path / "gen"
    why = cb.tree_path_refusal( gen / "symbols.jsonl", gen / out if out != "gen" else gen, main_repo ) if out != "" else cb.tree_path_refusal( gen / "symbols.jsonl", tmp_path, main_repo )
    assert why is not None and "index is read only" in why


def test_main_refuses_an_index_without_an_out_dir_and_the_reverse( capsys ):
    for argv in ( [ "--root", "/r", "--index", "/i/symbols.jsonl" ], [ "--root", "/r", "--out-dir", "/o" ] ):
        with pytest.raises( SystemExit ) as e:
            cb.main( argv, environ={}, writer_factory=lambda a: pytest.fail( "no writer" ), client="C" )
        assert e.value.code == 2
        assert "--index and --out-dir are given together or not at all" in capsys.readouterr().err


def test_main_refuses_an_out_dir_in_the_tracked_tree_and_builds_nothing( monkeypatch, main_repo, tmp_path, capsys ):
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: main_repo )
    with pytest.raises( SystemExit ) as e:
        cb.main( [ "--root", str( main_repo / ".claude" / "worktrees" / "s" ), "--index", str( tmp_path / "i" / "symbols.jsonl" ),
                   "--out-dir", str( main_repo / "src" / "docs" / "out" ) ], environ={}, writer_factory=lambda a: pytest.fail( "no writer" ), client="C" )
    assert e.value.code == 2
    assert "tracked tree of the main checkout" in capsys.readouterr().err
    assert not ( main_repo / "src" / "docs" / "out" ).exists()


def test_main_builds_from_a_worktree_root_with_index_and_out_dir( monkeypatch, main_repo, tmp_path ):
    wt   = main_repo / ".claude" / "worktrees" / "seat"
    out  = wt / "io" / "build"
    idx  = wt / "src" / "docs" / "index" / "current" / "symbols.jsonl"
    seen = {}
    monkeypatch.setattr( cb.harness_schedule, "submit", lambda *a: None )
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: main_repo )

    def fake_run( root, writer, client, environ=None, batch_size=25, index=None, out_dir=None ):
        seen.update( writer=writer, index=index, out_dir=out_dir )
        return { "rows": 0 }

    monkeypatch.setattr( cb, "run", fake_run )
    env = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": "p",
            "LUPIN_REUSE_CANDIDATE_CONTAINER_ROOT": "/var/lupin", "LUPIN_REUSE_CANDIDATE_HANDOFF_DIR": "/shared/handoff" }
    assert cb.main( [ "--root", str( wt ), "--index", str( idx ), "--out-dir", str( out ) ], environ=env, client="C" ) == 0
    w = seen[ "writer" ]
    assert seen[ "index" ] == str( idx ) and seen[ "out_dir" ] == str( out )
    assert w.work_dir == out / "handoff"                                    # not the shared env override
    assert w.index_path == "/var/lupin/.claude/worktrees/seat/src/docs/index/current/symbols.jsonl"


def test_main_sample_mode_reads_the_named_index( monkeypatch, main_repo, tmp_path ):
    seen = {}
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: main_repo )
    monkeypatch.setattr( cb, "sample_purposes", lambda root, writer, store, count, batch_size=25, index=None: seen.update( index=index ) or { "ids": [] } )
    out = main_repo / "io" / "out"
    assert cb.main( [ "--root", str( tmp_path ), "--index", str( tmp_path / "i" / "symbols.jsonl" ), "--out-dir", str( out ),
                      "--sample", "2", "--store", str( out / "p.jsonl" ) ], environ={}, writer_factory=lambda a: "W", client="C" ) == 0
    assert seen[ "index" ] == str( tmp_path / "i" / "symbols.jsonl" )


def test_run_reads_the_named_index_writes_only_under_out_dir_and_ignores_storage_overrides( world, tmp_path, monkeypatch ):
    read = []
    monkeypatch.setattr( cb.sx_build, "ensure", lambda root: pytest.fail( "the index must not be ensured or built" ) )
    monkeypatch.setattr( cb.sx_build, "read_searchable", lambda gen: read.append( gen ) or world[ "symbols" ] )
    monkeypatch.setattr( cb, "data_dir", lambda root: pytest.fail( "the shared data dir must not be used" ) )
    out = tmp_path / "out"
    idx = tmp_path / "gen" / "symbols.jsonl"
    env = { "LUPIN_REUSE_CANDIDATE_VECTORS_DIR": str( tmp_path / "shared" / "vec" ),
            "LUPIN_REUSE_CANDIDATE_PURPOSE_DIR": str( tmp_path / "shared" / "pl" ),
            "LUPIN_REUSE_CANDIDATE_QUERY_CACHE_DIR": str( tmp_path / "shared" / "qc" ) }

    report = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ=env, index=idx, out_dir=out )

    assert read == [ tmp_path / "gen" ] and report[ "rows" ] == 2
    assert vs.load_vectors( out / "vec" ).ids == [ "m.a", "m.b" ]
    assert ( out / "pl" / "purpose.jsonl" ).is_file()
    assert not ( tmp_path / "shared" ).exists()
    assert list( ( tmp_path / "gen" ).glob( "*" ) ) == []                  # nothing written beside the index


def test_sample_purposes_reads_the_named_index( world, tmp_path, monkeypatch ):
    read = []
    monkeypatch.setattr( cb.sx_build, "ensure", lambda root: pytest.fail( "no ensure" ) )
    monkeypatch.setattr( cb.sx_build, "read_searchable", lambda gen: read.append( gen ) or world[ "symbols" ] )
    report = cb.sample_purposes( world[ "root" ], answering_writer( [] ), tmp_path / "s.jsonl", 2, index=tmp_path / "g" / "symbols.jsonl" )
    assert read == [ tmp_path / "g" ] and len( report[ "ids" ] ) == 2


# ── skip_if_current: the info is read again once the lock is held ──


def test_skip_if_current_returns_without_work_when_the_live_set_names_this_index( world, tmp_path ):
    first = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={}, built_at="2026-10-18T00:00:00+00:00" )
    calls, client = [], tvb.FakeClient()
    again = cb.run( world[ "root" ], answering_writer( calls ), client, config=ConfigFor(), environ={}, skip_if_current=True )
    assert again == { "skipped": "current", "index_manifest": first[ "index_manifest" ], "built_at": "2026-10-18T00:00:00+00:00" }
    assert calls == [] and client.calls == []
    assert vs.load_vectors( tmp_path / "data" / "vec" ).manifest_hash == first[ "manifest_hash" ]


def test_skip_if_current_still_builds_when_the_index_moved_or_there_is_no_set( world, monkeypatch ):
    built = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={}, skip_if_current=True )
    assert "skipped" not in built and built[ "rows" ] == 2                                  # no live set yet
    monkeypatch.setattr( cb.sx_build, "read_header", lambda gen: { "manifest": { "m.py": [ 9, 9 ] }, "symbols_sha": "sha-2" } )
    moved = cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={}, skip_if_current=True )
    assert "skipped" not in moved and moved[ "index_manifest" ] != built[ "index_manifest" ]


def test_the_check_runs_inside_the_lock_so_a_build_that_finished_meanwhile_is_not_repeated( world, monkeypatch, tmp_path ):
    from cosa.repo.symindex.candidates import freshness as fr
    cb.run( world[ "root" ], answering_writer( [] ), tvb.FakeClient(), config=ConfigFor(), environ={}, built_at="2026-10-17T00:00:00+00:00" )
    newer  = { "manifest": { "m.py": [ 9, 9 ] }, "symbols_sha": "sha-2" }
    monkeypatch.setattr( cb.sx_build, "read_header", lambda gen: newer )                   # the caller sees an index the set is behind
    real   = fr.refresh_lock
    import contextlib
    @contextlib.contextmanager
    def peer_finishes_first( path ):
        with real( path ):
            fr.write_build_info( tmp_path / "data" / "vec", newer, "2026-10-18T00:00:00+00:00" )     # another build lands before this one holds the lock
            yield
    monkeypatch.setattr( cb.fr, "refresh_lock", peer_finishes_first )
    calls = []
    got   = cb.run( world[ "root" ], answering_writer( calls ), tvb.FakeClient(), config=ConfigFor(), environ={}, skip_if_current=True )
    assert got[ "skipped" ] == "current" and got[ "built_at" ] == "2026-10-18T00:00:00+00:00" and calls == []


def test_run_refuses_a_purposes_mode_that_is_neither_write_nor_skip( tmp_path ):
    with pytest.raises( ValueError, match="purposes must be 'write' or 'skip', got 'both'" ):
        cb.run( tmp_path, writer=None, client=None, purposes="both" )


def test_a_job_that_is_bad_every_time_is_asked_exactly_twice( tmp_path, monkeypatch ):
    # The submit stops the test at the sixth call, so a loop that ran past two attempts fails here and never hangs.
    w, calls, saved = _unparseable_then( tmp_path, [], BAD_QUOTES, monkeypatch, bad_times=10**6 )
    inner = w.submit

    def capped( payload ):
        if len( calls ) >= 5: raise AssertionError( "the retry loop ran past 5 submits" )
        inner( payload )

    w.submit = capped
    with pytest.raises( ValueError, match="not valid JSON after a retry" ):
        w( [ "m.a" ] )
    assert len( calls ) == 2 and len( saved ) == 2


# ── no more than ten jobs an hour (plan W2-3 sizing) ────────────────────────


class WallClock:
    """A wall clock that only the writer's sleep moves."""

    def __init__( self, start=1000.0 ): self.now, self.slept = start, []
    def __call__( self ): return self.now
    def sleep( self, seconds ): self.slept.append( seconds ); self.now += seconds


def counted_writer( work, wall, submitted, **extra ):
    """A writer whose job answers at once and records the wall time of each submit."""
    def submit( payload ):
        submitted.append( wall.now )
        name = re.search( r"response-[0-9a-f]+\.json", payload[ "args" ][ "prompt" ] ).group( 0 )
        pathlib_write( work / name, [] )
    return cb.BoundedJobWriter( work, submit, sleep=wall.sleep, wall=wall, **{ "jobs_per_hour": 10, **extra } )


def test_the_eleventh_job_in_an_hour_waits_until_the_first_is_an_hour_old( tmp_path ):
    wall, submitted = WallClock(), []
    writer = counted_writer( tmp_path / "work", wall, submitted )
    for n in range( 10 ):
        writer( [ f"m.f{n}" ] )
        wall.now += 60
    assert wall.slept == [] and len( submitted ) == 10
    writer( [ "m.late" ] )
    assert wall.slept == [ 3000.0 ] and submitted[ -1 ] == 1000.0 + 3600


def test_the_hourly_cap_holds_across_a_restart_of_the_writer( tmp_path ):
    wall, submitted = WallClock(), []
    for n in range( 11 ):
        counted_writer( tmp_path / "work", wall, submitted )( [ f"m.f{n}" ] )      # a new writer each time: only the file remembers
    assert wall.slept == [ 3600.0 ] and len( submitted ) == 11


@pytest.mark.parametrize( "text", [ "{not json", "[ 99999999 ]" ] )
def test_an_unreadable_log_or_a_time_in_the_future_holds_nothing_back( tmp_path, text ):
    work = tmp_path / "work"
    work.mkdir()
    ( work / cb.SUBMIT_LOG ).write_text( text )
    wall, submitted = WallClock(), []
    counted_writer( work, wall, submitted, jobs_per_hour=1 )( [ "m.a" ] )
    assert wall.slept == [] and json.loads( ( work / cb.SUBMIT_LOG ).read_text() ) == [ 1000.0 ]


def test_the_shipped_settings_cap_the_mobile_app_at_ten_an_hour_and_leave_lupin_uncapped():
    ini = configparser.ConfigParser( interpolation=None, strict=False )
    ini.read( cu.get_project_root() + "/src/conf/lupin-app.ini", encoding="utf-8" )
    shipped = { key: value for section in ini.sections() for key, value in ini.items( section ) }
    assert shipped[ "external repo lupin-mobile purpose jobs per hour" ] == "10"
    assert shipped[ "external repo lupin purpose jobs per hour" ] == ""


@pytest.mark.parametrize( "name, values, expected", [
    ( "lupin",        { "external repo lupin purpose jobs per hour": "", "external repo lupin-mobile purpose jobs per hour": "10" }, None ),
    ( "lupin-mobile", { "external repo lupin-mobile purpose jobs per hour": "10" },                                                10 ),
] )
def test_the_live_writer_takes_its_cap_from_its_own_repos_setting( monkeypatch, tmp_path, name, values, expected ):
    root = tmp_path / name
    root.mkdir()
    monkeypatch.setattr( cb.sp, "main_checkout", lambda path: pathlib.Path( path ) )
    monkeypatch.setattr( cb.sp, "build_config", lambda: FakeConfig( values ) )
    monkeypatch.setattr( cb.sp, "container_path", lambda path, home, **kw: str( path ) )
    monkeypatch.setattr( cb.sp, "registered_checkout", lambda path: None )
    monkeypatch.setattr( cb, "default_out_dir", lambda path: tmp_path / "index" )
    monkeypatch.setattr( cb.sp, "handoff_dir", lambda path, **kw: tmp_path / "handoff" )
    environ = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": "p" }
    assert cb.make_job_writer( str( root ), "http://s", environ ).jobs_per_hour == expected


def test_an_uncapped_writer_takes_no_slot_waits_for_nothing_and_records_nothing( tmp_path ):
    wall, submitted = WallClock(), []
    writer = counted_writer( tmp_path / "work", wall, submitted, jobs_per_hour=None )
    for n in range( 25 ): writer( [ f"m.f{n}" ] )
    assert len( submitted ) == 25 and wall.slept == [] and not ( tmp_path / "work" / cb.SUBMIT_LOG ).exists()
    assert cb.BoundedJobWriter( "w", None ).jobs_per_hour is None


def test_the_second_ask_after_an_unreadable_reply_waits_for_its_own_slot( tmp_path, monkeypatch ):
    monkeypatch.setattr( cb.jor, "save_raw_response", lambda text, label: "/dump/1.txt" )
    monkeypatch.setattr( cb.sp, "purpose_label", lambda: "configured-purpose" )
    wall, submitted = WallClock(), []

    def submit( payload ):
        submitted.append( wall.now )
        name = re.search( r"response-[0-9a-f]+\.json", payload[ "args" ][ "prompt" ] ).group( 0 )
        ( tmp_path / "work" / name ).write_text( BAD_QUOTES if len( submitted ) == 1 else "[]", encoding="utf-8" )

    cb.BoundedJobWriter( tmp_path / "work", submit, sleep=wall.sleep, wall=wall, jobs_per_hour=1 )( [ "m.a" ] )
    assert wall.slept == [ 3600.0 ] and submitted == [ 1000.0, 4600.0 ]


def test_a_job_that_waited_for_its_slot_still_gets_its_whole_timeout( tmp_path ):
    wall, polls = WallClock(), []                 # one clock for both: the hour's wait also passes on the timeout's clock
    work = tmp_path / "work"
    work.mkdir()
    ( work / cb.SUBMIT_LOG ).write_text( json.dumps( [ wall.now ] ), encoding="utf-8" )
    response = work / f"response-{hashlib.sha256( b'm.a' ).hexdigest()[ :12 ]}.json"

    def sleep( seconds ):
        wall.sleep( seconds )
        if seconds == 10:
            polls.append( seconds )
            if len( polls ) == 2: pathlib_write( response, [] )

    writer = cb.BoundedJobWriter( work, lambda payload: None, sleep=sleep, wall=wall, clock=wall, jobs_per_hour=1, timeout=100, poll=10 )
    assert writer( [ "m.a" ] ) == {} and wall.slept == [ 3600.0, 10, 10 ]


def test_the_hourly_cap_counts_by_the_wall_clock_because_its_times_are_read_by_other_processes():
    assert cb.BoundedJobWriter( "w", None ).wall is time.time


MOBILE_RATE = { "external repo lupin-mobile purpose jobs per hour": "10" }


def stubbed_writer( monkeypatch, tmp_path, values, main_name, root_name=None, checkout=None, **build ):
    """Ensures: returns the live writer of repo main_name, with git and settings stubbed."""
    main = tmp_path / main_name
    root = tmp_path / ( root_name or main_name )
    root.mkdir( exist_ok=True )
    monkeypatch.setattr( cb.sp, "main_checkout", lambda path: main )
    monkeypatch.setattr( cb.sp, "build_config", lambda: FakeConfig( values ) )
    monkeypatch.setattr( cb.sp, "container_path", lambda path, home, **kw: str( path ) )
    monkeypatch.setattr( cb.sp, "registered_checkout", lambda path: checkout )
    monkeypatch.setattr( cb.sp, "handoff_dir", lambda path, **kw: tmp_path / "handoff" )
    monkeypatch.setattr( cb.du, "get_project_root", lambda: str( tmp_path / "lupin" ) )
    monkeypatch.setattr( cb, "default_out_dir", lambda path: tmp_path / "index" )
    environ = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": "p" }
    return cb.make_job_writer( str( root ), "http://s", environ, **build )


def test_the_second_repo_writer_the_mobile_job_uses_is_capped( monkeypatch, tmp_path ):
    writer = stubbed_writer( monkeypatch, tmp_path, MOBILE_RATE, "lupin-mobile", checkout="/var/external-projects/lupin-mobile" )
    assert writer.checkout == "/var/external-projects/lupin-mobile" and writer.jobs_per_hour == 10


def test_a_tree_local_build_of_a_capped_repo_is_capped_even_from_a_worktree( monkeypatch, tmp_path ):
    writer = stubbed_writer( monkeypatch, tmp_path, MOBILE_RATE, "lupin-mobile", root_name="seat-tree",
                             index=tmp_path / "symbols.jsonl", out_dir=tmp_path / "out" )
    assert writer.work_dir == tmp_path / "out" / "handoff" and writer.jobs_per_hour == 10


@pytest.mark.parametrize( "value", [ "0", "-1", "ten" ] )
def test_a_cap_that_is_not_a_positive_whole_number_is_refused_and_never_read_as_no_cap( monkeypatch, tmp_path, value ):
    with pytest.raises( ValueError, match="external repo lupin-mobile purpose jobs per hour" ):
        stubbed_writer( monkeypatch, tmp_path, { "external repo lupin-mobile purpose jobs per hour": value }, "lupin-mobile" )
