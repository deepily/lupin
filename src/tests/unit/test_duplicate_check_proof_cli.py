"""
Unit tests for duplicate_check.proof.proof_cli: run folder in, spec and wiring out.

The run folder is written by label_prep.prepare, label_prep.save_doc and label_prep.rewrite_record, the labels by the page's own writer.
Only jscpd, the model and the real tree are stood in for.
"""
import json
import pathlib
import shutil
import types

import pytest

from cosa.utils.file_hash import file_sha256
import cosa.utils.util as cu
from cosa.repo.doc_lint import model_transport
from cosa.repo.labelling import errors as lb_errors
from cosa.repo.labelling import packets as pk
from cosa.repo.labelling import pair_labels as pl
from cosa.repo.duplicate_check import config as cfg_mod
from cosa.repo.duplicate_check import extract as ex
from cosa.repo.duplicate_check import judge as jd
from cosa.repo.duplicate_check.proof import label_load as ll
from cosa.repo.duplicate_check.proof import label_prep as lp
from cosa.repo.duplicate_check.proof import proof_cli as pc
from cosa.repo.duplicate_check.proof import proof_run as pr
from tests.unit.test_duplicate_check_proof_label_load import answer, truth_of
from tests.unit.test_duplicate_check_proof_run import Toy, source_of

NO_JSCPD = lambda root, dirs, cfg: { "duplicates": [] }


class CountingJscpd:
    """A jscpd stand-in that reports no clones and remembers every call."""

    def __init__( self ):
        self.calls = []

    def __call__( self, root, dirs, cfg ):
        self.calls.append( ( root, list( dirs ) ) )
        return { "duplicates": [] }


class World:
    """A toy pool written out as a real labelling run folder."""

    def __init__( self, tmp_path, config_sha=None ):
        self.toy     = Toy( tmp_path )
        self.run_dir = tmp_path / "run"
        planted      = self.toy.spec[ "planted" ]
        mono         = { "defs": self.toy.spec[ "monolith_defs" ], "pairs": self.toy.spec[ "monolith_pairs" ], "blob": "blob" }
        for i, p in enumerate( planted ):
            dst = self.run_dir / pc.KEY_DIR / pc.REWRITES_DIR / f"{i:03d}" / p[ "rewrite" ][ "file" ]
            dst.parent.mkdir( parents=True )
            shutil.copyfile( self.toy.root / p[ "rewrite" ][ "file" ], dst )
        lp.save_doc( self.run_dir / pc.KEY_DIR / pc.PLANTED_FILE, { "planted": planted } )
        made         = lp.prepare( planted, mono, [ "rick", "second" ], 3, self.run_dir, config_sha or self.toy.cfg[ "config_sha" ], { "source_commit": "a" * 40, "index_generation": "gen-0123456789" } )
        self.key     = pathlib.Path( made[ "key" ] )
        self.packets = { r: pk.packet_path( self.run_dir / "packets", r ) for r in made[ "packets" ] }

    def label_both( self, flip=() ):
        """Have both reviewers label every item; return ( the two labels paths, the truth )."""
        truth = truth_of( self.toy )
        answer( self.packets, self.key, "rick", truth )
        answer( self.packets, self.key, "second", truth, flip=flip )
        return [ str( pl.labels_path( self.packets[ r ] ) ) for r in ( "rick", "second" ) ], truth

    def parts( self, jscpd=None ):
        """Return what live_parts would, with the toy's wiring."""
        counted = jscpd or CountingJscpd()
        wiring  = { **self.toy.wiring, "structural_pairs": pc.structural_source( self.toy.root, {}, self.toy.cfg, counted ) }
        return { "run": pc.load_run( self.run_dir ), "mono_defs": self.toy.spec[ "monolith_defs" ],
                 "distractors": [ *self.toy.spec[ "distractors" ], *[ p[ "original" ] for p in self.toy.spec[ "planted" ] ] ], "wiring": wiring }


@pytest.fixture
def world( tmp_path ):
    """A fresh run folder under the toy pool's own frozen config."""
    return World( tmp_path )


@pytest.fixture
def venue( world, tmp_path, monkeypatch ):
    """Point main at the toy's frozen config and a temporary project root."""
    monkeypatch.setattr( pc.frozen, "frozen_path", lambda: world.toy.wiring[ "frozen_path" ] )
    monkeypatch.setattr( pc.frozen, "live_config", lambda: world.toy.cfg )
    monkeypatch.setattr( pc.cu, "get_project_root", lambda: str( tmp_path ) )
    monkeypatch.setattr( model_transport, "configure", lambda cli_path=None, cwd=None: None )
    monkeypatch.setattr( model_transport, "cli_version", lambda path: "9.9" )
    return world


def refuse_run( spec, wiring ):
    """A proof_run stand-in that fails the test if main reaches it."""
    raise AssertionError( "proof_run must not be called" )


# ---- load_run, monolith_spec, check_originals, plant_failures, build_spec -------------------------------------------

def test_the_readers_expose_the_commit_and_index_generation_the_run_was_cut_from( world ):
    want = { "source_commit": "a" * 40, "index_generation": "gen-0123456789" }
    assert pc.run_provenance( world.run_dir ) == want
    run = pc.load_run( world.run_dir )
    assert run[ "source_commit" ] == want[ "source_commit" ] and run[ "index_generation" ] == want[ "index_generation" ]


def test_a_run_cut_before_the_commit_was_recorded_loads_with_none_and_has_no_provenance_to_rebuild_from( world ):
    key  = world.run_dir / pc.KEY_DIR / pc.KEY_FILE
    data = json.loads( key.read_text( encoding="utf-8" ) )
    for field in ( "source_commit", "index_generation" ): del data[ field ]
    key.write_text( json.dumps( data ), encoding="utf-8" )
    run = pc.load_run( world.run_dir )
    assert run[ "source_commit" ] is None and run[ "index_generation" ] is None
    with pytest.raises( lb_errors.LabellingError ) as e: pc.run_provenance( world.run_dir )
    assert e.value.code == lb_errors.PROVENANCE_MISSING and str( key ) in e.value.detail


def test_load_run_reads_the_planted_pairs_and_the_key_the_writers_left( world ):
    run = pc.load_run( world.run_dir )
    assert [ p[ "rewrite" ][ "id" ] for p in run[ "planted" ] ] == [ p[ "rewrite" ][ "id" ] for p in world.toy.spec[ "planted" ] ]
    assert ( run[ "seed" ], run[ "monolith_blob" ], run[ "config_sha" ] ) == ( 3, "blob", world.toy.cfg[ "config_sha" ] ) and len( run[ "items" ] ) == 6


def test_monolith_spec_turns_the_keys_monolith_items_into_sorted_pairs_with_their_source( world ):
    run   = pc.load_run( world.run_dir )
    pairs = pc.monolith_spec( run[ "items" ], world.toy.spec[ "monolith_defs" ] )
    want  = sorted( ( { "ids": sorted( p[ "ids" ] ), "source": p[ "source" ] } for p in world.toy.spec[ "monolith_pairs" ] ), key=lambda p: p[ "ids" ] )
    assert pairs == want and { p[ "source" ] for p in pairs } == { "structural", "neighbour", "nominated" }


def test_monolith_spec_names_the_ids_the_pinned_monolith_does_not_define( world ):
    run     = pc.load_run( world.run_dir )
    gone    = world.toy.m[ "m5" ][ "id" ]
    mono    = [ d for d in world.toy.spec[ "monolith_defs" ] if d[ "id" ] != gone ]
    with pytest.raises( ValueError, match=f"the pinned monolith does not define {gone}" ): pc.monolith_spec( run[ "items" ], mono )


def test_check_originals_passes_when_every_original_is_still_in_the_tree_and_names_the_stale_one_when_not( world ):
    planted = world.toy.spec[ "planted" ]
    now     = [ p[ "original" ] for p in planted ]
    assert pc.check_originals( planted, now ) is None
    with pytest.raises( ValueError, match=r"1 planted originals changed since the run was planted: o2\.py#o2" ): pc.check_originals( planted, [ d for d in now if d[ "name" ] != "o2" ] )


def test_plant_failures_counts_only_pairs_both_reviewers_labelled_false( world ):
    planted = world.toy.spec[ "planted" ]
    k       = [ pr.label_key( p[ "rewrite" ][ "id" ], p[ "original" ][ "id" ] ) for p in planted ]
    first   = { k[ 0 ]: False, k[ 1 ]: False, k[ 2 ]: True }
    second  = { k[ 0 ]: False, k[ 1 ]: True }
    assert pc.plant_failures( planted, first, second ) == [ k[ 0 ] ]
    assert pc.plant_failures( planted, { k[ 0 ]: False }, {} ) == []
    assert pc.plant_failures( planted, {}, {} ) == []


def test_build_spec_carries_the_keys_seed_and_the_callers_labels_and_refuses_a_stale_original( world ):
    run    = pc.load_run( world.run_dir )
    mono   = world.toy.spec[ "monolith_defs" ]
    dist   = [ *world.toy.spec[ "distractors" ], *[ p[ "original" ] for p in world.toy.spec[ "planted" ] ] ]
    spec   = pc.build_spec( run, mono, dist, { "a|b": True }, [ "x" ], { "tree_root": "/t" }, [ "u|v" ] )
    assert spec[ "seed" ] == 3 and spec[ "labels" ] == { "a|b": True } and spec[ "plant_failures" ] == [ "x" ] and spec[ "provenance" ] == { "tree_root": "/t" } and spec[ "unsure_pairs" ] == [ "u|v" ] and len( spec[ "monolith_pairs" ] ) == 3
    with pytest.raises( ValueError, match="planted originals changed" ): pc.build_spec( run, mono, world.toy.spec[ "distractors" ], {}, [], {}, [] )


# ---- rewrite_sources, staged_name, stage_pool ---------------------------------------------------------------------

def test_rewrite_sources_finds_the_ith_rewrite_under_its_three_digit_folder( world ):
    found = pc.rewrite_sources( world.run_dir, world.toy.spec[ "planted" ] )
    r2    = world.toy.r[ "r2" ]
    assert found[ r2[ "id" ] ] == ( "001", ( world.run_dir / "key" / "rewrites" / "001" / "r2.py" ).resolve() )


def test_rewrite_sources_names_a_rewrite_whose_file_is_missing( world ):
    ( world.run_dir / "key" / "rewrites" / "002" / "r3.py" ).unlink()
    with pytest.raises( FileNotFoundError, match=world.toy.r[ "r3" ][ "id" ] ): pc.rewrite_sources( world.run_dir, world.toy.spec[ "planted" ] )


def test_staged_name_puts_a_rewrite_under_proof_new_and_anything_else_under_tree( world ):
    rewrites = pc.rewrite_sources( world.run_dir, world.toy.spec[ "planted" ] )
    assert pc.staged_name( world.toy.r[ "r1" ], rewrites ) == "proof-new/000/r1.py"
    assert pc.staged_name( world.toy.o[ "o1" ], rewrites ) == "tree/o1.py"


def test_stage_pool_keeps_a_rewrite_apart_from_its_original_and_copies_each_file_once( tmp_path ):
    root = tmp_path / "repo"
    root.mkdir()
    ( root / "same.py" ).write_text( source_of( "f", [ "MARKA" ], 2 ) + "\n\n" + source_of( "g", [ "MARKB" ], 3 ), encoding="utf-8" )
    defs = ex.extract_tree( root, [ root / "same.py" ], "server" )[ "definitions" ]
    rew  = tmp_path / "rw.py"
    rew.write_text( "REWRITTEN\n", encoding="utf-8" )
    f    = defs[ 0 ]
    new  = { **f, "id": "newid", "origin": "new" }
    tmp, where = pc.stage_pool( root, [ *defs, new ], { "newid": ( "000", rew ) } )
    with tmp:
        base = pathlib.Path( tmp.name )
        assert ( base / "tree" / "same.py" ).read_text( encoding="utf-8" ).startswith( "def f" )
        assert ( base / "proof-new" / "000" / "same.py" ).read_text( encoding="utf-8" ) == "REWRITTEN\n"
        assert where[ ( "proof-new/000/same.py", f[ "line" ], f[ "end_line" ] ) ] == "newid" and where[ ( "tree/same.py", f[ "line" ], f[ "end_line" ] ) ] == f[ "id" ]
        assert len( where ) == 3


# ---- staged_pairs on real duplicates ------------------------------------------------------------------------------

class Dups:
    """Two identical functions: one in the tree, one as a rewrite."""

    def __init__( self, tmp_path, extra="" ):
        self.toy     = Toy( tmp_path )
        self.root    = tmp_path / "repo"
        self.root.mkdir()
        body         = source_of( "twin", [ "MARKA", "MARKB" ], 7 )
        ( self.root / "srv.py" ).write_text( body + extra, encoding="utf-8" )
        self.orig    = [ d for d in ex.extract_tree( self.root, [ self.root / "srv.py" ], "server" )[ "definitions" ] if d[ "name" ] == "twin" ][ 0 ]
        self.rewrite = lp.rewrite_record( { "rewrite_text": body }, self.orig, tmp_path / "run" / "key" / "rewrites", 0 )
        self.planted = [ { "original": self.orig, "rewrite": self.rewrite, "stratum": "fable_planted" } ]
        self.sources = pc.rewrite_sources( tmp_path / "run", self.planted )


def test_staged_pairs_finds_a_real_clone_and_maps_it_back_to_the_pool_ids( tmp_path ):
    d     = Dups( tmp_path )
    jscpd = CountingJscpd()
    pairs = pc.staged_pairs( d.root, [ d.orig, d.rewrite ], d.sources, d.toy.cfg, jscpd )
    assert [ p[ "ids" ] for p in pairs ] == [ sorted( [ d.orig[ "id" ], d.rewrite[ "id" ] ] ) ] and pairs[ 0 ][ "source" ] == "dups"
    assert d.orig[ "id" ] != d.rewrite[ "id" ] and len( jscpd.calls ) == 1 and jscpd.calls[ 0 ][ 1 ] == [ "tree", "proof-new" ]


def test_staged_pairs_drops_a_clone_pair_that_touches_a_definition_the_pool_does_not_hold( tmp_path, monkeypatch ):
    d      = Dups( tmp_path, extra="\n\n" + source_of( "twin_too", [ "MARKA", "MARKB" ], 7 ) )
    merged = []
    real   = pc.structural.clone_pairs
    monkeypatch.setattr( pc.structural, "clone_pairs", lambda *lists: merged.extend( real( *lists ) ) or merged )
    pairs  = pc.staged_pairs( d.root, [ d.orig, d.rewrite ], d.sources, d.toy.cfg, NO_JSCPD )
    assert len( merged ) == 3, "dups found the original, the rewrite and the unheld twin_too as three mutual pairs"
    assert [ p[ "ids" ] for p in pairs ] == [ sorted( [ d.orig[ "id" ], d.rewrite[ "id" ] ] ) ]


def test_staged_pairs_numbers_a_repeated_name_before_the_node_cut_so_a_large_second_twin_still_maps( tmp_path ):
    big    = source_of( "twin", [ "MARKA", "MARKB" ], 7 )
    d      = Dups( tmp_path, extra="" )
    ( d.root / "srv.py" ).write_text( "def twin( x ):\n    return x\n\n\n" + big, encoding="utf-8" )
    orig   = [ x for x in ex.extract_tree( d.root, [ d.root / "srv.py" ], "server" )[ "definitions" ] if x[ "nodes" ] >= d.toy.cfg[ "min_nodes" ] ]
    assert len( orig ) == 1 and orig[ 0 ][ "name" ] == "twin" and orig[ 0 ][ "line" ] > 1
    pairs  = pc.staged_pairs( d.root, [ orig[ 0 ], d.rewrite ], d.sources, d.toy.cfg, NO_JSCPD )
    assert [ p[ "ids" ] for p in pairs ] == [ sorted( [ orig[ 0 ][ "id" ], d.rewrite[ "id" ] ] ) ] and pairs[ 0 ][ "source" ] == "dups"


def test_staged_pairs_numbers_a_repeated_script_name_before_the_node_cut_too( tmp_path ):
    toy    = Toy( tmp_path )
    root   = tmp_path / "repo"
    root.mkdir()
    big    = "function twin( items ) {\n    const tags = [ 'MARKA', 'MARKB' ];\n    const out = [];\n    for ( const item of items ) {\n        out.push( item * 7 );\n    }\n    return out;\n}\n"
    ( root / "util.js" ).write_text( "function twin( x ) {\n    return x;\n}\n\n" + big, encoding="utf-8" )
    orig   = [ x for x in ex.extract_tree( root, [ root / "util.js" ], "server" )[ "definitions" ] if x[ "nodes" ] >= toy.cfg[ "min_nodes" ] ]
    assert len( orig ) == 1 and orig[ 0 ][ "line" ] > 1
    new    = lp.rewrite_record( { "rewrite_text": big }, orig[ 0 ], tmp_path / "run" / "key" / "rewrites", 0 )
    pairs  = pc.staged_pairs( root, [ orig[ 0 ], new ], pc.rewrite_sources( tmp_path / "run", [ { "original": orig[ 0 ], "rewrite": new } ] ), toy.cfg, NO_JSCPD )
    assert [ p[ "ids" ] for p in pairs ] == [ sorted( [ orig[ 0 ][ "id" ], new[ "id" ] ] ) ]


def test_staged_pairs_maps_a_class_wrapped_typescript_rewrite_recorded_by_its_member_name( tmp_path ):
    toy    = Toy( tmp_path )
    root   = tmp_path / "repo"
    root.mkdir()
    method = "destroy() {\n    const tags = [ 'MARKA', 'MARKB' ];\n    const out = [];\n    for ( const item of this.items ) {\n        out.push( item * 7 );\n    }\n    return out;\n}\n"
    ( root / "widget.ts" ).write_text( f"class Widget {{\n{method}}}\n", encoding="utf-8" )
    orig   = ex.extract_tree( root, [ root / "widget.ts" ], "server" )[ "definitions" ][ 0 ]
    new    = lp.rewrite_record( { "rewrite_text": method }, orig, tmp_path / "run" / "key" / "rewrites", 0 )
    assert new[ "name" ] == "destroy" and orig[ "name" ] == "Widget.destroy"
    stage, where = pc.stage_pool( root, [ orig, new ], pc.rewrite_sources( tmp_path / "run", [ { "original": orig, "rewrite": new } ] ) )
    with stage:
        staged = ex.extract_tree( stage.name, [ pathlib.Path( stage.name ) / "proof-new" / "000" / "widget.ts" ], "server" )[ "definitions" ]
    assert staged[ 0 ][ "name" ] == "PlantedWrapper.destroy" and new[ "name" ] == "destroy"
    assert where[ ( "proof-new/000/widget.ts", staged[ 0 ][ "line" ], staged[ 0 ][ "end_line" ] ) ] == new[ "id" ]
    pairs = pc.staged_pairs( root, [ orig, new ], pc.rewrite_sources( tmp_path / "run", [ { "original": orig, "rewrite": new } ] ), toy.cfg, NO_JSCPD )
    assert [ p[ "ids" ] for p in pairs ] == [ sorted( [ orig[ "id" ], new[ "id" ] ] ) ]


def test_staged_pairs_refuses_a_pool_definition_the_staged_extraction_cannot_find( tmp_path ):
    d     = Dups( tmp_path )
    moved = { **d.orig, "line": d.orig[ "line" ] + 40 }
    with pytest.raises( ValueError, match=f"1 pool definitions were not found in the staged tree: {moved[ 'id' ]}" ):
        pc.staged_pairs( d.root, [ moved, d.rewrite ], d.sources, d.toy.cfg, NO_JSCPD )


def test_structural_source_stages_once_per_set_of_ids_so_the_second_slot_stages_nothing( tmp_path ):
    d     = Dups( tmp_path )
    jscpd = CountingJscpd()
    pairs = pc.structural_source( d.root, d.sources, d.toy.cfg, jscpd )
    first = pairs( [ d.orig, d.rewrite ] )
    again = pairs( [ d.rewrite, d.orig ] )
    assert again is first and len( jscpd.calls ) == 1
    pairs( [ d.rewrite ] )
    assert len( jscpd.calls ) == 2


# ---- label_state ------------------------------------------------------------------------------------------------

def test_label_state_with_fewer_than_two_files_counts_them_and_owes_the_second_reviewer( world ):
    paths, _ = world.label_both()
    none     = pc.label_state( [], world.key, None )
    one      = pc.label_state( paths[ :1 ], world.key, None )
    assert none[ "labels" ] is None and none[ "failures" ] == [] and "0 given" in none[ "owed" ] and none[ "counts" ] == {}
    assert one[ "labels" ] is None and "1 given" in one[ "owed" ] and one[ "counts" ] == { paths[ 0 ]: 6 }


def test_label_state_with_two_agreeing_files_resolves_the_labels_and_lists_no_failures( world ):
    paths, truth = world.label_both()
    state        = pc.label_state( paths, world.key, None )
    assert state[ "owed" ] is None and state[ "labels" ] == truth and state[ "failures" ] == [] and list( state[ "counts" ].values() ) == [ 6, 6 ]


def test_label_state_with_a_disagreement_and_no_ruling_keeps_the_reason_and_the_failures( world ):
    odd          = world.toy.key( "m1", "m5" )
    paths, _     = world.label_both( flip=( odd, ) )
    state        = pc.label_state( paths, world.key, None )
    assert state[ "labels" ] is None and "1 disagreements have no ruling" in state[ "owed" ] and state[ "failures" ] == []
    assert pc.label_state( paths, world.key, { odd: True } )[ "labels" ][ odd ] is True


def test_label_state_counts_a_planted_pair_both_reviewers_ruled_false_as_a_failure( world ):
    r3o3         = world.toy.key( "r3", "o3" )
    truth        = truth_of( world.toy )
    truth[ r3o3 ] = False
    for r in world.packets: answer( world.packets, world.key, r, truth )
    paths        = [ str( pl.labels_path( world.packets[ r ] ) ) for r in ( "rick", "second" ) ]
    assert pc.label_state( paths, world.key, None )[ "failures" ] == [ r3o3 ]


# ---- live_parts --------------------------------------------------------------------------------------------------

def test_live_parts_wires_the_run_folder_the_pools_and_the_ledger_beside_the_proof_records( world, tmp_path, monkeypatch ):
    seen = {}

    class Tmp:
        def cleanup( self ): seen[ "cleaned" ] = True

    monkeypatch.setattr( pc.cu, "get_project_root", lambda: str( tmp_path / "proj" ) )
    monkeypatch.setattr( pc.chs, "data_dir", lambda root, config=None: tmp_path / "data" / pathlib.Path( root ).name )
    monkeypatch.setattr( pc.frozen, "live_config", lambda: world.toy.cfg )
    monkeypatch.setattr( pc.frozen, "frozen_path", lambda: "frozen.json" )
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda path: "9.9" )
    prep    = lambda root, vectors: seen.update( vectors=vectors ) or { "client": "C", "server_defs": [ world.toy.o[ "o1" ] ], "client_defs": [ world.toy.d[ "d1" ] ] }
    mono    = lambda root, n: seen.update( n=n ) or ( Tmp(), [ world.toy.m[ "m1" ] ] )
    for part in ( "src/cosa", "src/lupin_mcp" ): ( tmp_path / part ).mkdir( parents=True )      # a Lupin layout, which alone has a monolith
    parts   = pc.live_parts( tmp_path, world.run_dir, world.toy.cfg, 2, prep_wiring=prep, monolith=mono, jscpd=NO_JSCPD )
    w       = parts[ "wiring" ]
    assert seen[ "cleaned" ] and seen[ "n" ] == world.toy.cfg[ "min_nodes" ] and seen[ "vectors" ] == world.run_dir / "vectors"
    assert [ d[ "name" ] for d in parts[ "distractors" ] ] == [ "o1", "d1" ] and parts[ "mono_defs" ] == [ world.toy.m[ "m1" ] ]
    assert w[ "client" ] == "C" and w[ "parallel" ] == 2 and w[ "data_dir" ] == str( tmp_path / "data" / tmp_path.name ) and w[ "frozen_path" ] == "frozen.json"
    assert w[ "cache_dir" ] == world.run_dir / "vectors" and w[ "clock" ]() [ 4 ] == "-"
    assert callable( w[ "structural_pairs" ] ) and "ledger" not in w and not ( tmp_path / "proj" ).exists()


def test_proof_ledger_makes_the_proof_folder_and_binds_the_ledger_to_the_binary( tmp_path, monkeypatch ):
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda path: "9.9" )
    backend = jd.MaxPlanBackend()
    pc.proof_ledger( str( tmp_path ), "/bin/claude", backend )
    first   = ( tmp_path.joinpath( *pr.PROOF_FOLDER ) / pc.LEDGER_NAME ).read_text( encoding="utf-8" )
    assert jd.ledger_binding( "claude_cli=/bin/claude|version=9.9", backend ) in first and first.count( "max-plan" ) >= 2


# ---- the proof ledger helper ---------------------------------------------------------------------------------------

def ledger_at( tmp_path, monkeypatch, version, cli="/bin/claude" ):
    """Make the proof ledger as Claude Code `version` would; returns ( backend, ledger path )."""
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda path: version )
    backend = jd.MaxPlanBackend()
    pc.proof_ledger( str( tmp_path ), cli, backend )
    return backend, tmp_path.joinpath( *pr.PROOF_FOLDER ) / pc.LEDGER_NAME


def test_proof_ledger_keeps_its_strict_binding_a_new_version_or_another_binary_is_refused( tmp_path, monkeypatch ):
    backend, _ = ledger_at( tmp_path, monkeypatch, "2.1.317" )
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda p: "2.1.318" )
    with pytest.raises( pc.harness_runner.LedgerBindingError ): pc.proof_ledger( str( tmp_path ), "/bin/claude", backend )
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda p: "2.1.317" )
    with pytest.raises( pc.harness_runner.LedgerBindingError ): pc.proof_ledger( str( tmp_path ), "/new/claude", backend )
    assert pc.proof_ledger( str( tmp_path ), "/bin/claude", backend ).recorded.endswith( "|max-plan|max-plan" )


# ---- daily_ledger (row 395e4bcd) -----------------------------------------------------------------------------------

def daily_at( tmp_path, monkeypatch, version, cli="/bin/claude" ):
    """Make the daily ledger as Claude Code `version` would; returns ( ledger, ledger path )."""
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda path: version )
    ledger = pc.daily_ledger( str( tmp_path ), cli, jd.MaxPlanBackend(), pr.PROOF_FOLDER )
    return ledger, tmp_path.joinpath( *pr.PROOF_FOLDER ) / pc.LEDGER_NAME


def test_daily_ledger_binds_to_the_binary_and_server_not_the_version_and_stamps_each_ruling( tmp_path, monkeypatch ):
    ledger, path = daily_at( tmp_path, monkeypatch, "2.1.317" )
    ledger.put( "k1", { "rulings": [] } )
    lines = [ json.loads( line ) for line in path.read_text( encoding="utf-8" ).splitlines() ]
    assert lines == [ { "binding": "claude_cli=/bin/claude|max-plan|max-plan" }, { "key": "k1", "value": { "rulings": [] }, "cli": "2.1.317" } ]


def test_daily_ledger_after_an_update_keeps_every_ruling_and_appends_a_version_free_binding_to_an_old_one( tmp_path, monkeypatch ):
    _, path = ledger_at( tmp_path, monkeypatch, "2.1.317" )
    held = pc.harness_runner.Ledger( path, binding=pc._ledger_binding( "/bin/claude", jd.MaxPlanBackend() ) )
    held.put( "k1", { "rulings": [ 1 ] } )
    before = path.read_text( encoding="utf-8" )
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda p: "2.1.318" )
    again = pc.daily_ledger( str( tmp_path ), "/bin/claude", jd.MaxPlanBackend(), pr.PROOF_FOLDER )
    assert again.get( "k1" ) == { "rulings": [ 1 ] } and path.read_text( encoding="utf-8" ).startswith( before ), "nothing is rewritten or renamed"
    assert json.loads( path.read_text( encoding="utf-8" ).splitlines()[ -1 ] ) == { "binding": "claude_cli=/bin/claude|max-plan|max-plan" }
    assert [ p.name for p in path.parent.iterdir() ] == [ pc.LEDGER_NAME ]
    again.put( "k2", { "rulings": [] } )
    assert pc.daily_ledger( str( tmp_path ), "/bin/claude", jd.MaxPlanBackend(), pr.PROOF_FOLDER ).entries.keys() == { "k1", "k2" }


def test_daily_ledger_still_refuses_another_binary_and_a_file_of_rulings_with_no_binding( tmp_path, monkeypatch ):
    _, path = daily_at( tmp_path, monkeypatch, "2.1.317" )
    with pytest.raises( pc.harness_runner.LedgerBindingError ): pc.daily_ledger( str( tmp_path ), "/new/claude", jd.MaxPlanBackend(), pr.PROOF_FOLDER )
    path.write_text( json.dumps( { "key": "k", "value": { "rulings": [] } } ) + "\n", encoding="utf-8" )
    with pytest.raises( pc.harness_runner.LedgerBindingError ): pc.daily_ledger( str( tmp_path ), "/bin/claude", jd.MaxPlanBackend(), pr.PROOF_FOLDER )


def agy_daily( tmp_path, monkeypatch, label ):
    """Make the daily ledger as an agy backend with this server label would; returns the ledger."""
    monkeypatch.setattr( pc.model_transport, "cli_version", lambda path: "2.1.339" )
    backend = types.SimpleNamespace( name="agy", server_label=label )
    return pc.daily_ledger( str( tmp_path ), "/bin/claude", backend, pr.PROOF_FOLDER )


def test_daily_ledger_survives_an_agy_update_and_keeps_every_ruling( tmp_path, monkeypatch ):
    agy_daily( tmp_path, monkeypatch, "agy:1.5.25:opus-5.5-medium" ).put( "k1", { "rulings": [ 1 ] } )
    again = agy_daily( tmp_path, monkeypatch, "agy:1.5.26:opus-5.5-medium" )
    assert again.get( "k1" ) == { "rulings": [ 1 ] } and again.recorded == "claude_cli=/bin/claude|agy|agy:1.5.26:opus-5.5-medium"
    assert agy_daily( tmp_path, monkeypatch, "agy:1.5.26:opus-5.5-medium" ).entries.keys() == { "k1" }


def test_daily_ledger_with_rulings_still_refuses_another_agy_model( tmp_path, monkeypatch ):
    agy_daily( tmp_path, monkeypatch, "agy:1.5.26:opus-5.5-medium" ).put( "k1", { "rulings": [] } )
    with pytest.raises( pc.harness_runner.LedgerBindingError ): agy_daily( tmp_path, monkeypatch, "agy:1.5.26:opus-5.5-high" )


def test_daily_ledger_with_no_rulings_takes_a_new_server_on_the_same_binary_and_backend( tmp_path, monkeypatch ):
    agy_daily( tmp_path, monkeypatch, "agy:1.5.26" )       # the test VM's file: one binding line, written before the model was named
    assert agy_daily( tmp_path, monkeypatch, "agy:1.5.26:opus-5.5-medium" ).recorded.endswith( "|agy:1.5.26:opus-5.5-medium" )


# ---- main ---------------------------------------------------------------------------------------------------------

def test_main_check_prints_the_sizes_computes_the_pairs_once_and_never_runs_the_proof( venue, capsys ):
    paths, _ = venue.label_both()
    jscpd    = CountingJscpd()
    made     = []
    def make_parts( *a ): made.append( a ) or None; return venue.parts( jscpd )
    argv     = [ "--run-dir", str( venue.run_dir ), "--check", *[ x for p in paths for x in ( "--labels", p ) ] ]
    rc       = pc.main( argv, make_parts=make_parts, run_proof=refuse_run )
    out      = json.loads( capsys.readouterr().out )
    assert rc == 0 and len( made ) == 1 and len( jscpd.calls ) == 1
    assert out[ "status" ] == "checked" and out[ "planted" ] == 3 and out[ "monolith_pairs" ] == 3 and out[ "owed" ] is None
    assert out[ "plant_failures" ] == 0 and out[ "config_sha" ] == venue.toy.cfg[ "config_sha" ] and out[ "pool" ][ "size" ] == 14


def test_main_check_writes_nothing_not_even_the_proof_folder_or_the_ledger( venue, tmp_path, monkeypatch ):
    data = tmp_path / "data"
    def no_ledger( *a ): raise AssertionError( "--check must not make the ledger" )
    monkeypatch.setattr( pc, "proof_ledger", no_ledger )
    rc   = pc.main( [ "--run-dir", str( venue.run_dir ), "--check" ], make_parts=lambda *a: venue.parts(), run_proof=refuse_run )
    assert rc == 0 and not data.exists()


def test_main_check_without_labels_still_checks_and_reports_what_is_owed( venue, capsys ):
    rc  = pc.main( [ "--run-dir", str( venue.run_dir ), "--check" ], make_parts=lambda *a: venue.parts(), run_proof=refuse_run )
    out = json.loads( capsys.readouterr().out )
    assert rc == 0 and out[ "status" ] == "checked" and "two reviewers' labels files are needed" in out[ "owed" ] and out[ "labels" ] == {}


def test_main_without_two_resolved_label_files_returns_2_and_never_builds_the_parts( venue, capsys ):
    paths, _ = venue.label_both()
    def no_parts( *a ): raise AssertionError( "make_parts must not be called" )
    rc       = pc.main( [ "--run-dir", str( venue.run_dir ), "--labels", paths[ 0 ] ], make_parts=no_parts, run_proof=refuse_run )
    out      = json.loads( capsys.readouterr().out )
    assert rc == 2 and out[ "status" ] == "refused" and "1 given" in out[ "owed" ] and out[ "counts" ] == { paths[ 0 ]: 6 }


def test_main_real_run_without_claude_cli_path_returns_2_before_building_anything( venue, capsys ):
    paths, _ = venue.label_both()
    def no_parts( *a ): raise AssertionError( "make_parts must not be called" )
    rc       = pc.main( [ "--run-dir", str( venue.run_dir ), *[ x for p in paths for x in ( "--labels", p ) ] ], make_parts=no_parts, run_proof=refuse_run )
    out      = json.loads( capsys.readouterr().out )
    assert rc == 2 and out[ "status" ] == "refused" and "--claude-cli-path" in out[ "owed" ]


def test_main_refuses_an_unresolved_disagreement_without_a_ruling_and_takes_it_with_one( venue, tmp_path, capsys ):
    odd      = venue.toy.key( "m1", "m5" )
    paths, _ = venue.label_both( flip=( odd, ) )
    argv     = [ "--run-dir", str( venue.run_dir ), *[ x for p in paths for x in ( "--labels", p ) ] ]
    ruled    = tmp_path / "rulings.json"
    ruled.write_text( json.dumps( { odd: True } ), encoding="utf-8" )
    ran      = []
    def run_proof( spec, wiring ): ran.append( spec ); return { "status": "complete" }
    assert pc.main( argv, make_parts=lambda *a: venue.parts(), run_proof=refuse_run ) == 2
    assert "disagreements have no ruling" in json.loads( capsys.readouterr().out )[ "owed" ]
    assert pc.main( [ *argv, "--rulings", str( ruled ), "--claude-cli-path", "/bin/claude" ], make_parts=lambda *a: venue.parts(), run_proof=run_proof ) == 0
    assert len( ran ) == 1 and ran[ 0 ][ "labels" ][ odd ] is True and json.loads( capsys.readouterr().out ) == { "status": "complete" }
    assert ran[ 0 ][ "provenance" ] == ll.fingerprints( paths, str( ruled ), None, venue.key, cu.get_project_root() ) and ran[ 0 ][ "provenance" ][ "rulings" ] is not None


def test_main_runs_the_proof_once_with_the_resolved_labels_when_both_reviewers_agree( venue, capsys ):
    paths, truth = venue.label_both()
    ran          = []
    def run_proof( spec, wiring ): ran.append( ( spec, wiring ) ); return { "status": "complete", "counts": {} }
    rc           = pc.main( [ "--run-dir", str( venue.run_dir ), "--claude-cli-path", "/bin/claude", *[ x for p in paths for x in ( "--labels", p ) ] ], make_parts=lambda *a: venue.parts(), run_proof=run_proof )
    assert rc == 0 and len( ran ) == 1 and ran[ 0 ][ 0 ][ "labels" ] == truth and ran[ 0 ][ 0 ][ "seed" ] == 3
    assert ran[ 0 ][ 1 ][ "ledger" ] is not venue.toy.wiring[ "ledger" ] and ( venue.toy.wiring[ "data_dir" ].joinpath( *pr.PROOF_FOLDER ) / pc.LEDGER_NAME ).is_file()
    assert json.loads( capsys.readouterr().out )[ "status" ] == "complete"


def test_main_refuses_to_run_when_a_labels_file_changes_while_the_proof_is_being_prepared( venue ):
    paths, _ = venue.label_both()
    item     = pl.load_items( venue.packets[ "rick" ] )[ 0 ][ "item_id" ]
    def parts_then_edit( *a ):
        pl.save_label( venue.packets[ "rick" ], item, not pl.same_job_labels( paths[ 0 ] )[ item ], clock=lambda: "2026-10-31T10:00:00-04:00" )
        return venue.parts()
    with pytest.raises( ValueError, match="changed while the proof was being prepared" ):
        pc.main( [ "--run-dir", str( venue.run_dir ), "--claude-cli-path", "/bin/claude", *[ x for p in paths for x in ( "--labels", p ) ] ], make_parts=parts_then_edit, run_proof=refuse_run )


def check_argv( venue, rulings=None ):
    """Return the --check command line over both reviewers' labels, plus any rulings file."""
    paths, _ = venue.label_both( flip=( venue.toy.key( "m1", "m5" ), ) )
    argv     = [ "--run-dir", str( venue.run_dir ), "--check", *[ x for p in paths for x in ( "--labels", p ) ] ]
    return paths, ( argv if rulings is None else [ *argv, "--rulings", str( rulings ) ] )


def test_check_refuses_when_the_answer_key_changes_while_the_parts_are_built( venue, tmp_path ):
    ruled = tmp_path / "rulings.json"
    ruled.write_text( json.dumps( { venue.toy.key( "m1", "m5" ): True } ), encoding="utf-8" )
    _, argv = check_argv( venue, ruled )
    def parts_then_edit_key( *a ):
        venue.key.write_text( venue.key.read_text( encoding="utf-8" ) + " ", encoding="utf-8" )
        return venue.parts()
    with pytest.raises( ValueError, match="changed while the proof was being prepared" ): pc.main( argv, make_parts=parts_then_edit_key, run_proof=refuse_run )


def test_check_refuses_when_the_rulings_file_changes_while_the_parts_are_built( venue, tmp_path ):
    ruled = tmp_path / "rulings.json"
    ruled.write_text( json.dumps( { venue.toy.key( "m1", "m5" ): True } ), encoding="utf-8" )
    _, argv = check_argv( venue, ruled )
    def parts_then_edit_rulings( *a ):
        ruled.write_text( json.dumps( { venue.toy.key( "m1", "m5" ): True } ) + " ", encoding="utf-8" )
        return venue.parts()
    with pytest.raises( ValueError, match="changed while the proof was being prepared" ): pc.main( argv, make_parts=parts_then_edit_rulings, run_proof=refuse_run )


def test_check_refuses_when_a_labels_file_changes_while_the_labels_are_read( venue, tmp_path, monkeypatch ):
    ruled = tmp_path / "rulings.json"
    ruled.write_text( json.dumps( { venue.toy.key( "m1", "m5" ): True } ), encoding="utf-8" )
    paths, argv = check_argv( venue, ruled )
    item        = pl.load_items( venue.packets[ "rick" ] )[ 0 ][ "item_id" ]
    real        = pc.label_state
    def read_then_edit( *a, **k ):
        state = real( *a, **k )
        pl.save_label( venue.packets[ "rick" ], item, not pl.same_job_labels( paths[ 0 ] )[ item ], clock=lambda: "2026-10-31T10:00:00-04:00" )
        return state
    monkeypatch.setattr( pc, "label_state", read_then_edit )
    with pytest.raises( ValueError, match="changed while the proof was being prepared" ): pc.main( argv, make_parts=lambda *a: venue.parts(), run_proof=refuse_run )


def test_check_with_nothing_changing_prints_its_json_and_returns_0( venue, tmp_path, capsys ):
    ruled = tmp_path / "rulings.json"
    ruled.write_text( json.dumps( { venue.toy.key( "m1", "m5" ): True } ), encoding="utf-8" )
    _, argv = check_argv( venue, ruled )
    assert pc.main( argv, make_parts=lambda *a: venue.parts(), run_proof=refuse_run ) == 0
    assert json.loads( capsys.readouterr().out )[ "status" ] == "checked"


def test_main_refuses_a_run_folder_planted_under_another_config_sha( tmp_path, monkeypatch, capsys ):
    other = World( tmp_path, config_sha="not-the-frozen-sha" )
    monkeypatch.setattr( pc.frozen, "frozen_path", lambda: other.toy.wiring[ "frozen_path" ] )
    monkeypatch.setattr( pc.frozen, "live_config", lambda: other.toy.cfg )
    monkeypatch.setattr( model_transport, "configure", lambda cli_path=None, cwd=None: None )
    def no_parts( *a ): raise AssertionError( "make_parts must not be called" )
    assert pc.main( [ "--run-dir", str( other.run_dir ), "--check" ], make_parts=no_parts, run_proof=refuse_run ) == 2
    seen = capsys.readouterr()
    lines = seen.err.strip().splitlines()
    assert seen.out == "" and len( lines ) == 1, lines
    live = other.toy.cfg
    assert f"planted under config not-the-froz" in lines[ 0 ] and f"the current config is {live[ 'config_sha' ][ :12 ]} ({live[ 'model_id' ]})" in lines[ 0 ]
    assert "no frozen file for it" in lines[ 0 ] and "plant a proof under the current config" in lines[ 0 ]


def test_a_run_planted_under_the_same_config_but_another_model_is_refused_and_names_both_models( tmp_path, monkeypatch, capsys ):
    """Guard: a difference in model_id alone is never accepted, though both frozen files verify."""
    world  = World( tmp_path )
    live   = world.toy.cfg
    folder = pathlib.Path( world.toy.wiring[ "frozen_path" ] ).parent
    older  = { **live, "model_id": "claude-older-model" }
    older[ "config_sha" ] = cfg_mod.config_sha( older )
    assert older[ "config_sha" ] != live[ "config_sha" ] and { k for k in live if live[ k ] != older[ k ] } == { "model_id", "config_sha" }
    ( folder / "semdup-frozen-older.json" ).write_text( json.dumps( older ), encoding="utf-8" )
    run = world.key.parent.parent
    key = json.loads( world.key.read_text( encoding="utf-8" ) )
    key[ "config_sha" ] = older[ "config_sha" ]
    world.key.write_text( json.dumps( key ), encoding="utf-8" )
    monkeypatch.setattr( pc.frozen, "frozen_path", lambda: world.toy.wiring[ "frozen_path" ] )
    monkeypatch.setattr( pc.frozen, "live_config", lambda: live )
    monkeypatch.setattr( model_transport, "configure", lambda cli_path=None, cwd=None: None )
    def no_parts( *a ): raise AssertionError( "make_parts must not be called: a model-only difference was accepted" )
    assert pc.main( [ "--run-dir", str( run ), "--check" ], make_parts=no_parts, run_proof=refuse_run ) == 2
    line = capsys.readouterr().err.strip()
    assert f"planted under config {older[ 'config_sha' ][ :12 ]} (claude-older-model)" in line and f"current config is {live[ 'config_sha' ][ :12 ]} ({live[ 'model_id' ]})" in line


def test_reuse_fixtures_flag_accepts_a_run_planted_under_another_config_and_records_which( tmp_path, monkeypatch, capsys ):
    """The flag accepts a foreign-planted run and records the config that planted it."""
    other = World( tmp_path, config_sha="not-the-frozen-sha" )
    monkeypatch.setattr( pc.frozen, "frozen_path", lambda: other.toy.wiring[ "frozen_path" ] )
    monkeypatch.setattr( pc.frozen, "live_config", lambda: other.toy.cfg )
    monkeypatch.setattr( pc.cu, "get_project_root", lambda: str( tmp_path ) )
    monkeypatch.setattr( model_transport, "configure", lambda cli_path=None, cwd=None: None )
    monkeypatch.setattr( model_transport, "cli_version", lambda path: "9.9" )
    paths, _ = other.label_both()
    argv     = [ "--run-dir", str( other.run_dir ), *[ x for p in paths for x in ( "--labels", p ) ], "--claude-cli-path", "/bin/claude" ]
    ran      = []
    def run_proof( spec, wiring ): ran.append( spec ); return { "status": "complete" }
    assert pc.main( [ *argv, "--reuse-fixtures-from-other-judge" ], make_parts=lambda *a: other.parts(), run_proof=run_proof ) == 0
    assert capsys.readouterr().err == "" and len( ran ) == 1
    assert ran[ 0 ][ "provenance" ][ "fixtures_planted_under_config" ] == "not-the-frozen-sha"
    assert pc.main( argv, make_parts=no_parts, run_proof=run_proof ) == 2 and "planted under config not-the-froz" in capsys.readouterr().err and len( ran ) == 1


# ---- the third rater ---------------------------------------------------------------------------------------------

def no_parts( *a ):
    """A make_parts stand-in that fails the test if main reaches it."""
    raise AssertionError( "make_parts must not be called" )


def test_main_export_third_writes_the_disputed_items_packet_and_stops_before_the_parts( venue, capsys ):
    odd      = venue.toy.key( "m1", "m5" )
    paths, _ = venue.label_both( flip=( odd, ) )
    rc       = pc.main( [ "--run-dir", str( venue.run_dir ), "--export-third", "third", *[ x for p in paths for x in ( "--labels", p ) ] ], make_parts=no_parts, run_proof=refuse_run )
    out      = json.loads( capsys.readouterr().out )
    held     = [ json.loads( l )[ "item_id" ] for l in pk.packet_path( venue.run_dir / pc.PACKETS_DIR, "third" ).read_text().splitlines() ]
    assert rc == 0 and out == { "status": "exported", "packet": str( pk.packet_path( venue.run_dir / pc.PACKETS_DIR, "third" ) ), "items": 1 }
    assert held == ll.disputed_items( *paths )


def test_main_export_third_needs_both_reviewers_labels( venue ):
    paths, _ = venue.label_both()
    with pytest.raises( ValueError, match="--export-third needs both reviewers' --labels files" ):
        pc.main( [ "--run-dir", str( venue.run_dir ), "--export-third", "third", "--labels", paths[ 0 ] ], make_parts=no_parts, run_proof=refuse_run )


def test_main_takes_the_third_raters_majority_on_a_dispute( venue, capsys ):
    odd      = venue.toy.key( "m1", "m5" )
    paths, _ = venue.label_both( flip=( odd, ) )
    labels   = [ x for p in paths for x in ( "--labels", p ) ]
    pc.main( [ "--run-dir", str( venue.run_dir ), "--export-third", "third", *labels ], make_parts=no_parts, run_proof=refuse_run )
    packet   = pk.packet_path( venue.run_dir / pc.PACKETS_DIR, "third" )
    item     = json.loads( packet.read_text().splitlines()[ 0 ] )[ "item_id" ]
    pl.save_label( packet, item, False, clock=lambda: "2026-10-30T10:00:00-04:00" )
    capsys.readouterr()
    ran      = []
    def run_proof( spec, wiring ): ran.append( spec ); return { "status": "complete" }
    argv     = [ "--run-dir", str( venue.run_dir ), "--claude-cli-path", "/bin/claude", "--third-labels", str( pl.labels_path( packet ) ), *labels ]
    assert pc.main( argv, make_parts=lambda *a: venue.parts(), run_proof=run_proof ) == 0
    assert len( ran ) == 1 and ran[ 0 ][ "labels" ][ odd ] is False
    third    = str( pl.labels_path( packet ) )
    assert ran[ 0 ][ "provenance" ] == ll.fingerprints( paths, None, third, venue.key, cu.get_project_root() ) and ran[ 0 ][ "provenance" ][ "third_labels" ] == file_sha256( third )


# ---- the trial run --------------------------------------------------------------------------------------------

def test_trial_state_takes_exactly_one_file_and_names_the_planted_pairs_it_labels_false( world ):
    r3o3  = world.toy.key( "r3", "o3" )
    truth = { **truth_of( world.toy ), r3o3: False }
    answer( world.packets, world.key, "rick", truth )
    path  = str( pl.labels_path( world.packets[ "rick" ] ) )
    state = pc.trial_state( [ path ], world.key )
    assert state == { "counts": { path: 6 }, "labels": truth, "failures": [ r3o3 ], "owed": None }
    for given in ( [], [ path, path ] ):
        none = pc.trial_state( given, world.key )
        assert none[ "labels" ] is None and f"exactly one labels file, {len( given )} given" in none[ "owed" ]


def test_main_trial_runs_on_one_file_with_its_own_ledger_and_marks_the_call( venue, capsys ):
    paths, truth = venue.label_both()
    item         = pl.load_items( venue.packets[ "rick" ] )[ 0 ][ "item_id" ]
    pl.save_label( venue.packets[ "rick" ], item, pl.same_job_labels( paths[ 0 ] )[ item ], True, "not sure", clock=lambda: "2026-10-31T10:00:00-04:00" )
    ran          = []
    def run_proof( spec, wiring, trial=False ): ran.append( ( spec, trial ) ); return { "status": "complete", "trial": trial }
    argv         = [ "--run-dir", str( venue.run_dir ), "--trial", "--claude-cli-path", "/bin/claude", "--labels", paths[ 0 ] ]
    assert pc.main( argv, make_parts=lambda *a: venue.parts(), run_proof=run_proof ) == 0
    data         = venue.toy.wiring[ "data_dir" ]
    assert ran == [ ( ran[ 0 ][ 0 ], True ) ] and ran[ 0 ][ 0 ][ "labels" ] == truth
    spec         = ran[ 0 ][ 0 ]
    assert spec[ "provenance" ] == ll.fingerprints( [ paths[ 0 ] ], None, None, venue.key, cu.get_project_root() ) and len( spec[ "unsure_pairs" ] ) == 1 and spec[ "unsure_pairs" ] == ll.unsure_pair_keys( [ paths[ 0 ] ], venue.key )
    assert ( data.joinpath( *pr.TRIAL_FOLDER ) / pc.LEDGER_NAME ).is_file() and not data.joinpath( *pr.PROOF_FOLDER ).exists()
    assert json.loads( capsys.readouterr().out ) == { "status": "complete", "trial": True }


def test_main_trial_with_two_files_is_refused_before_the_parts( venue, capsys ):
    paths, _ = venue.label_both()
    rc       = pc.main( [ "--run-dir", str( venue.run_dir ), "--trial", *[ x for p in paths for x in ( "--labels", p ) ] ], make_parts=no_parts, run_proof=refuse_run )
    assert rc == 2 and "exactly one labels file, 2 given" in json.loads( capsys.readouterr().out )[ "owed" ]


@pytest.mark.parametrize( "flag", [ "--rulings", "--third-labels" ] )
def test_main_trial_refuses_a_rulings_or_third_labels_file( venue, flag ):
    paths, _ = venue.label_both()
    with pytest.raises( ValueError, match="--trial takes one reviewer's labels only" ):
        pc.main( [ "--run-dir", str( venue.run_dir ), "--trial", "--labels", paths[ 0 ], flag, paths[ 1 ] ], make_parts=no_parts, run_proof=refuse_run )


def test_main_stdout_is_the_json_alone_when_the_parts_print_a_banner( venue, capsys ):
    def noisy( *a ):
        print( "=== configuration banner ===" )
        return venue.parts()
    assert pc.main( [ "--run-dir", str( venue.run_dir ), "--check" ], make_parts=noisy, run_proof=refuse_run ) == 0
    seen = capsys.readouterr()
    assert json.loads( seen.out )[ "status" ] == "checked" and "configuration banner" in seen.err and "banner" not in seen.out


# ---- the supplement: labels for pairs outside the key, in files of their own ----------------------------------------

def supplemented( world, tmp_path ):
    """Label both packets and a two-pair supplement; return ( paths, argv, pair keys )."""
    from tests.unit.test_duplicate_check_proof_label_load import make_supplement
    paths, _      = world.label_both()
    supp, by_pair = make_supplement( world.toy, tmp_path, [ True, False ], [ True, False ] )
    argv          = [ "--supplement-key", str( supp[ "key" ] ), *[ x for p in supp[ "labels" ] for x in ( "--supplement-labels", str( p ) ) ] ]
    return paths, supp, argv, list( by_pair )


def test_read_supplement_is_none_without_arguments_and_the_key_with_two_files_otherwise( world ):
    assert pc.read_supplement( None, [] ) is None
    assert pc.read_supplement( "k.json", [ "a", "b" ] ) == { "key": "k.json", "labels": [ "a", "b" ] }


@pytest.mark.parametrize( "key, labels", [ ( "k.json", [] ), ( "k.json", [ "a" ] ), ( None, [ "a", "b" ] ) ] )
def test_read_supplement_refuses_a_key_without_two_files_and_two_files_without_a_key( key, labels ):
    with pytest.raises( ValueError, match="go together" ): pc.read_supplement( key, labels )


def test_read_supplement_refuses_an_trial_run():
    with pytest.raises( ValueError, match="--trial takes one reviewer's labels only" ): pc.read_supplement( "k.json", [ "a", "b" ], trial=True )


def test_label_state_with_a_supplement_resolves_its_pairs_too_and_counts_its_files( world, tmp_path ):
    paths, supp, _, keys = supplemented( world, tmp_path )
    state                = pc.label_state( paths, world.key, None, supplement=supp )
    assert state[ "owed" ] is None and state[ "labels" ][ keys[ 0 ] ] is True and state[ "labels" ][ keys[ 1 ] ] is False
    assert list( state[ "counts" ].values() ) == [ 6, 6, 2, 2 ] and len( state[ "labels" ] ) == 8
    assert pc.label_state( paths, world.key, None )[ "counts" ] == dict( list( state[ "counts" ].items() )[ :2 ] )


def test_main_check_with_a_supplement_reads_it_and_changes_none_of_the_frozen_files( venue, tmp_path, capsys ):
    paths, supp, argv, keys = supplemented( venue, tmp_path )
    frozen_before           = [ pathlib.Path( p ).read_bytes() for p in paths ] + [ pathlib.Path( venue.key ).read_bytes() ]
    rc                      = pc.main( [ "--run-dir", str( venue.run_dir ), "--check", *[ x for p in paths for x in ( "--labels", p ) ], *argv ], make_parts=lambda *a: venue.parts(), run_proof=refuse_run )
    out                     = json.loads( capsys.readouterr().out )
    assert rc == 0 and out[ "owed" ] is None and sorted( out[ "labels" ].values() ) == [ 2, 2, 6, 6 ]
    assert frozen_before == [ pathlib.Path( p ).read_bytes() for p in paths ] + [ pathlib.Path( venue.key ).read_bytes() ]


def test_main_runs_the_proof_with_the_supplement_labels_provenance_and_unsure_pairs( venue, tmp_path, capsys ):
    paths, supp, argv, keys = supplemented( venue, tmp_path )
    item                    = next( iter( ll.key_rows( supp[ "key" ] ) ) )
    pl.save_label( pk.packet_path( supp[ "labels"][ 0 ].parent, "rick-supp" ), item, True, True, "hmm", clock=lambda: "2026-10-31T19:00:00-04:00" )
    ran                     = []
    def run_proof( spec, wiring ): ran.append( spec ); return { "status": "complete" }
    rc                      = pc.main( [ "--run-dir", str( venue.run_dir ), "--claude-cli-path", "/bin/claude", *[ x for p in paths for x in ( "--labels", p ) ], *argv ], make_parts=lambda *a: venue.parts(), run_proof=run_proof )
    spec                    = ran[ 0 ]
    assert rc == 0 and set( keys ) <= set( spec[ "labels" ] ) and len( spec[ "labels" ] ) == 8
    assert spec[ "provenance" ] == ll.fingerprints( paths, None, None, venue.key, cu.get_project_root(), supp ) and "supplement" in spec[ "provenance" ]
    assert spec[ "unsure_pairs" ] == ll.unsure_pair_keys( paths, venue.key, supp ) and len( spec[ "unsure_pairs" ] ) == 1


def test_main_refuses_a_supplement_with_an_trial_run( venue, tmp_path ):
    paths, supp, argv, keys = supplemented( venue, tmp_path )
    with pytest.raises( ValueError, match="--trial takes one reviewer's labels only" ):
        pc.main( [ "--run-dir", str( venue.run_dir ), "--trial", "--labels", paths[ 0 ], *argv ], make_parts=lambda *a: venue.parts(), run_proof=refuse_run )


def split_supplemented( world, tmp_path ):
    """Like supplemented, but the reviewers split on a pair and a third file settles it."""
    from tests.unit.test_duplicate_check_proof_label_load import make_supplement, supp_third
    paths, _      = world.label_both()
    supp, by_pair = make_supplement( world.toy, tmp_path, [ True, False ], [ False, False ] )
    split         = list( by_pair )[ 0 ]
    supp[ "third" ] = supp_third( supp, by_pair, split, True )
    argv          = [ "--supplement-key", str( supp[ "key" ] ), *[ x for p in supp[ "labels" ] for x in ( "--supplement-labels", str( p ) ) ], "--supplement-third", str( supp[ "third" ] ) ]
    return paths, supp, argv, split


def test_read_supplement_carries_a_third_file_only_when_given():
    assert pc.read_supplement( "k.json", [ "a", "b" ], third="t.jsonl" ) == { "key": "k.json", "labels": [ "a", "b" ], "third": "t.jsonl" }
    with pytest.raises( ValueError, match="go together" ): pc.read_supplement( None, [], third="t.jsonl" )


def test_label_state_settles_a_supplement_dispute_from_its_third_file_and_counts_that_file( world, tmp_path ):
    paths, supp, _, split = split_supplemented( world, tmp_path )
    state                 = pc.label_state( paths, world.key, None, supplement=supp )
    assert state[ "owed" ] is None and state[ "labels" ][ split ] is True
    assert state[ "counts" ][ str( supp[ "third" ] ) ] == 1


def test_main_runs_the_proof_with_the_supplement_third_file_in_the_provenance( venue, tmp_path ):
    paths, supp, argv, split = split_supplemented( venue, tmp_path )
    ran                      = []
    def run_proof( spec, wiring ): ran.append( spec ); return { "status": "complete" }
    rc                       = pc.main( [ "--run-dir", str( venue.run_dir ), "--claude-cli-path", "/bin/claude", *[ x for p in paths for x in ( "--labels", p ) ], *argv ], make_parts=lambda *a: venue.parts(), run_proof=run_proof )
    assert rc == 0 and ran[ 0 ][ "labels" ][ split ] is True
    assert ran[ 0 ][ "provenance" ][ "supplement" ][ "third_labels" ] == ll.fingerprints( paths, None, None, venue.key, cu.get_project_root(), supp )[ "supplement" ][ "third_labels" ]


def test_staged_pairs_survives_two_identical_script_definitions_in_one_file_the_4_nov_daily_check_failure( tmp_path ):
    """The real file at 8277bb7ee holds one arrow twice; dups numbers both, extraction keeps one."""
    toy    = Toy( tmp_path )
    root   = tmp_path / "repo"
    ( root / "src" ).mkdir( parents=True )
    real   = pathlib.Path( __file__ ).parent / "fixtures" / "duplicate_check" / "task_status_filter.test.ts.txt"
    ( root / "src" / "task_status_filter.test.ts" ).write_text( real.read_text( encoding="utf-8" ), encoding="utf-8" )
    report = ex.extract_tree( root, [ root / "src" / "task_status_filter.test.ts" ], "server" )
    assert [ r[ "name" ] for r in report[ "repeated_ids" ] ] == [ "owners" ], "the fixture must still hold the repeated definition"
    pool   = [ d for d in report[ "definitions" ] if d[ "nodes" ] >= toy.cfg[ "min_nodes" ] ]
    assert pool
    pairs  = pc.staged_pairs( root, pool, {}, toy.cfg, NO_JSCPD )
    assert isinstance( pairs, list )


# ---- exclusions: an unresolved pair left out by name, and recorded -----------------------------------------------

RULING = "excluded: unresolved, a test ruling"


def unresolved( world, tmp_path ):
    """Label a run whose supplement holds one unsettled disagreement; return what it needs."""
    from tests.unit.test_duplicate_check_proof_label_load import make_supplement
    paths, _      = world.label_both()
    supp, by_pair = make_supplement( world.toy, tmp_path, [ True, True ], [ True, False ] )
    argv          = [ "--run-dir", str( world.run_dir ), "--claude-cli-path", "/bin/claude", *[ x for p in paths for x in ( "--labels", p ) ],
                      "--supplement-key", str( supp[ "key" ] ), *[ x for p in supp[ "labels" ] for x in ( "--supplement-labels", str( p ) ) ] ]
    first, second = ( ll.pair_key_labels( p, supp[ "key" ] ) for p in supp[ "labels" ] )
    [ disputed ]  = [ k for k in first if first[ k ] != second[ k ] ]
    return paths, argv, disputed, supp


def exclusions_file( tmp_path, key ):
    path = tmp_path / "exclusions.json"
    path.write_text( json.dumps( { key: RULING } ) )
    return str( path )


def test_an_unresolved_pair_that_is_not_excluded_still_refuses( venue, tmp_path, capsys ):
    _, argv, disputed, _ = unresolved( venue, tmp_path )
    assert pc.main( argv, make_parts=no_parts, run_proof=refuse_run ) == 2
    assert disputed in json.loads( capsys.readouterr().out )[ "owed" ]


def test_label_state_leaves_an_excluded_pair_out_and_records_every_raters_leaning( world, tmp_path ):
    paths, _, disputed, supp = unresolved( world, tmp_path )
    state = pc.label_state( paths, world.key, None, supplement=supp, exclusions={ disputed: RULING } )
    assert state[ "owed" ] is None and disputed not in state[ "labels" ]
    row = state[ "excluded" ][ disputed ]
    assert row[ "reason" ] == RULING
    assert row[ "leanings" ] == { str( p ): ll.pair_key_labels( p, supp[ "key" ] )[ disputed ] for p in supp[ "labels" ] }
    assert sorted( row[ "leanings" ].values() ) == [ False, True ]


def test_only_an_unresolved_pair_can_be_excluded( world, tmp_path ):
    paths, _, disputed, supp = unresolved( world, tmp_path )
    agreed = next( k for k in ll.pair_key_labels( supp[ "labels" ][ 0 ], supp[ "key" ] ) if k != disputed )
    state  = pc.label_state( paths, world.key, None, supplement=supp, exclusions={ disputed: RULING, agreed: RULING } )
    assert state[ "labels" ] is None and "only an unresolved disagreement" in state[ "owed" ] and agreed in state[ "owed" ]


def test_main_hands_the_exclusion_to_the_proof_and_fingerprints_its_file( venue, tmp_path, capsys ):
    _, argv, disputed, _ = unresolved( venue, tmp_path )
    path, ran = exclusions_file( tmp_path, disputed ), []
    parts     = lambda root, run_dir, cfg, parallel: venue.parts()
    def run_proof( spec, wiring ): ran.append( spec ); return { "status": "complete" }
    assert pc.main( [ *argv, "--exclusions", path ], make_parts=parts, run_proof=run_proof ) == 0
    assert list( ran[ 0 ][ "excluded" ] ) == [ disputed ] and disputed not in ran[ 0 ][ "labels" ]
    assert ran[ 0 ][ "provenance" ][ "exclusions" ] == file_sha256( path )


def test_main_refuses_when_the_exclusions_file_changes_while_the_parts_are_built( venue, tmp_path ):
    _, argv, disputed, _ = unresolved( venue, tmp_path )
    path                 = exclusions_file( tmp_path, disputed )
    def parts_then_edit( *a ):
        pathlib.Path( path ).write_text( json.dumps( { disputed: "another reason" } ) )
        return venue.parts()
    with pytest.raises( ValueError, match="changed while the proof was being prepared" ):
        pc.main( [ *argv, "--exclusions", path ], make_parts=parts_then_edit, run_proof=refuse_run )


def test_a_trial_run_takes_no_exclusions( venue, tmp_path ):
    paths, _ = venue.label_both()
    with pytest.raises( ValueError, match="--exclusions do not apply" ):
        pc.main( [ "--run-dir", str( venue.run_dir ), "--trial", "--labels", paths[ 0 ], "--exclusions", str( tmp_path / "none.json" ) ], make_parts=no_parts, run_proof=refuse_run )


def third_reading( folder, item, same, unsure ):
    """Export a third rater's packet of one disputed item and label it; return the labels file."""
    packet = pk.export_subset_packet( folder, [ item ], "third-reader", 3 )
    pl.save_label( packet, item, same, unsure, clock=lambda: "2026-10-30T10:00:00-04:00" )
    return pl.labels_path( packet )


def test_a_disagreement_a_ruling_settles_cannot_be_excluded( world, tmp_path ):
    paths, _, disputed, supp = unresolved( world, tmp_path )
    state = pc.label_state( paths, world.key, { disputed: True }, supplement=supp, exclusions={ disputed: RULING } )
    assert state[ "labels" ] is None and "only an unresolved disagreement" in state[ "owed" ]


def test_a_disagreement_the_third_raters_majority_settles_cannot_be_excluded( world, tmp_path ):
    paths, _, disputed, supp = unresolved( world, tmp_path )
    [ item ]       = ll.disputed_items( *supp[ "labels" ] )
    supp[ "third" ] = third_reading( supp[ "labels" ][ 0 ].parent, item, True, False )
    state          = pc.label_state( paths, world.key, None, supplement=supp, exclusions={ disputed: RULING } )
    assert state[ "labels" ] is None and "only an unresolved disagreement" in state[ "owed" ]


def test_an_excluded_supplement_pair_records_the_supplements_third_rater_too( world, tmp_path ):
    paths, _, disputed, supp = unresolved( world, tmp_path )
    [ item ]        = ll.disputed_items( *supp[ "labels" ] )
    supp[ "third" ] = third_reading( supp[ "labels" ][ 0 ].parent, item, True, True )
    state           = pc.label_state( paths, world.key, None, supplement=supp, exclusions={ disputed: RULING } )
    assert set( state[ "excluded" ][ disputed ][ "leanings" ] ) == { str( p ) for p in [ *supp[ "labels" ], supp[ "third" ] ] }


def test_an_excluded_pair_of_the_runs_own_key_records_both_raters_and_the_third( world ):
    odd      = world.toy.key( "m1", "m5" )
    paths, _ = world.label_both( flip=( odd, ) )
    [ item ] = ll.disputed_items( *paths )
    third    = third_reading( world.run_dir / pc.PACKETS_DIR, item, False, True )
    state    = pc.label_state( paths, world.key, None, third, exclusions={ odd: RULING } )
    assert state[ "owed" ] is None and odd not in state[ "labels" ]
    assert set( state[ "excluded" ][ odd ][ "leanings" ] ) == { *paths, str( third ) }
