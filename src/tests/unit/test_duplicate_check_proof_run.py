"""Unit tests for duplicate_check.proof.proof_run: the toy pool, the record and the ledger."""
import asyncio
import json
import re

import pytest

from cosa.repo.doc_lint import harness_runner as hr
from cosa.repo.duplicate_check import blind as bl
from cosa.repo.duplicate_check import config as cf
from cosa.repo.duplicate_check import errors as err
from cosa.repo.duplicate_check import extract as ex
from cosa.repo.duplicate_check import judge as jd
from cosa.repo.duplicate_check.proof import proof_run as pr

SCRUB = bl.scrub_tokens( [ "ARM-WITH" ] )
MARKS = [ "MARKA", "MARKB", "MARKC", "MARKD", "MARKE", "MARKF", "MARKG", "MARKH", "MARKX", "MARKY", "MARKZ" ]
BLOCK = re.compile( r"<(definition|candidate_c\d+)_([0-9a-f]{8})>\n(.*?)\n</\1_\2>", re.DOTALL )
PROVENANCE = { "labels": { "labels-a.jsonl": "a" * 64, "labels-b.jsonl": "b" * 64 }, "rulings": None, "third_labels": "c" * 64, "tree_root": "/the/tree" }
JSCPD = { "version": "5.3.3", "min_tokens": 50, "min_lines": 5, "max_size": "5mb", "chosen_in": "test" }


class FakeClient:
    """Embed a text as the counts of the marker words in it."""

    def embed( self, texts, content_type, role ):
        return [ [ float( t.count( m ) ) for m in MARKS ] + [ float( len( t ) % 5 ) ] for t in texts ]

    def info( self ):
        return { "engines": { "code": { "revision": "r1" } } }


class FakeBackend:
    """Rule duplicate on a shared marker word; a second-pass definition with flip is distinct."""

    name               = "max-plan"
    server_label       = "max-plan"
    temperature_record = "unsettable:bounded-cc"

    def __init__( self, per_pass=0, flip=None, garbage_after=None, never=False ):
        self.never         = never
        self.per_pass      = per_pass
        self.flip          = flip
        self.garbage_after = garbage_after
        self.calls         = 0

    async def complete( self, model, system_prompt, user_prompt ):
        self.calls += 1
        if self.garbage_after is not None and self.calls > self.garbage_after: return "not json"
        second = self.per_pass and self.calls > self.per_pass
        blocks = { tag: body for tag, _, body in BLOCK.findall( user_prompt ) }
        mine   = set( re.findall( r"MARK[A-Z]", blocks[ "definition" ] ) )
        out    = []
        for tag, body in blocks.items():
            if tag == "definition": continue
            shared = mine & set( re.findall( r"MARK[A-Z]", body ) )
            if self.never or ( second and self.flip in mine ): shared = set()
            verdict, reason = ( "duplicate", f"both carry {sorted( shared )[ 0 ]}" ) if shared else ( "related", "no marker shared" )
            out.append( { "candidate": tag.replace( "candidate_", "" ), "verdict": verdict, "reason": reason } )
        return json.dumps( { "verdicts": out } )


def source_of( name, marks, n ):
    """Return the source of a function that carries the marker words and a number only it has."""
    tags = ", ".join( f'"{m}"' for m in marks )
    return f"def {name}( items ):\n    tags = [ {tags} ]\n    out = []\n    for item in items:\n        out.append( item * {n} )\n    return out\n"


class Toy:
    """A small closed pool: originals, rewrites, monolith definitions and distractors."""

    def __init__( self, tmp_path, backend=None, parallel=1 ):
        self.root = tmp_path / "tree"
        self.root.mkdir()
        self.count = 0
        origin = lambda names, kind: { n: self.define( n, marks, kind ) for n, marks in names.items() }
        self.o  = origin( { "o1": [ "MARKA" ], "o2": [ "MARKB" ], "o3": [ "MARKC" ] }, "server" )
        self.r  = origin( { "r1": [ "MARKA" ], "r2": [ "MARKB" ], "r3": [ "MARKX" ] }, "new" )
        self.m  = origin( { "m1": [ "MARKD" ], "m2": [ "MARKD" ], "m3": [ "MARKE" ], "m4": [ "MARKE" ], "m5": [ "MARKF" ] }, "server" )
        self.d  = origin( { "d1": [ "MARKY" ], "d2": [ "MARKZ" ], "d3": [ "MARKA" ] }, "server" )
        backend = backend or FakeBackend()
        cfg     = cf.build_config( "max-plan", "unsettable:bounded-cc", "stub", *jd.prompt_parts(), SCRUB, 4000, JSCPD, min_nodes=10 )
        frozen  = tmp_path / "frozen.json"
        cf.freeze( cfg, str( frozen ) )
        self.cfg    = cfg
        self.wiring = { "frozen_path": str( frozen ), "live": cfg, "client": FakeClient(), "cache_dir": tmp_path / "vectors", "scrub": SCRUB,
                        "structural_pairs": lambda defs: [], "backend": backend,
                        "ledger": hr.Ledger( str( tmp_path / "ledger.jsonl" ), jd.ledger_binding( "cli 1", backend ) ), "parallel": parallel,
                        "data_dir": tmp_path / "data", "clock": lambda: "2026-10-24T20:00:00-04:00" }
        self.spec = {
            "planted"       : [ { "original": self.o[ "o1" ], "rewrite": self.r[ "r1" ], "stratum": "fable_planted" },
                                { "original": self.o[ "o2" ], "rewrite": self.r[ "r2" ], "stratum": "opus_work_alike" },
                                { "original": self.o[ "o3" ], "rewrite": self.r[ "r3" ], "stratum": "opus_work_alike" } ],
            "monolith_defs" : list( self.m.values() ), "distractors": list( self.d.values() ),
            "monolith_pairs": [ { "ids": [ self.m[ "m1" ][ "id" ], self.m[ "m2" ][ "id" ] ], "source": "structural" },
                                { "ids": [ self.m[ "m3" ][ "id" ], self.m[ "m4" ][ "id" ] ], "source": "neighbour" },
                                { "ids": [ self.m[ "m1" ][ "id" ], self.m[ "m5" ][ "id" ] ], "source": "nominated" } ],
            "seed": 3, "plant_failures": [], "labels": {}, "provenance": PROVENANCE, "unsure_pairs": [] }

    def trial_ledger( self ):
        """Point the wiring at a judge ledger inside the trial folder, as the command line does."""
        folder = self.wiring[ "data_dir" ] / "duplicate-check" / "proof-trial"
        folder.mkdir( parents=True )
        self.wiring[ "ledger" ] = hr.Ledger( str( folder / "judge-ledger.jsonl" ), jd.ledger_binding( "cli 1", self.wiring[ "backend" ] ) )

    def define( self, name, marks, origin ):
        """Write one function file and return its definition record."""
        self.count += 1
        path = self.root / f"{name}.py"
        path.write_text( source_of( name, marks, self.count + 1 ), encoding="utf-8" )
        return ex.extract_tree( self.root, [ path ], origin )[ "definitions" ][ 0 ]

    def key( self, a, b ):
        """Return the pair key of two toy definitions named by their keys, from any of the groups."""
        every = { **self.o, **self.r, **self.m, **self.d }
        return pr.label_key( every[ a ][ "id" ], every[ b ][ "id" ] )

    def all_labels( self ):
        """Label every known pair and the one extra flag the toy raises."""
        return { self.key( "r1", "o1" ): True, self.key( "r2", "o2" ): True, self.key( "r3", "o3" ): True, self.key( "m1", "m2" ): True,
                 self.key( "m3", "m4" ): True, self.key( "m1", "m5" ): False, self.key( "r1", "d3" ): False }


# ---- resolve_label ----------------------------------------------------------------------------------------------

def test_a_pair_is_true_only_when_both_reviewers_say_so_and_false_when_both_say_false():
    assert pr.resolve_label( True, True ) is True and pr.resolve_label( False, False ) is False


@pytest.mark.parametrize( "first, second, ruling", [ ( True, False, True ), ( True, False, False ), ( False, True, True ), ( False, True, False ) ] )
def test_a_disagreement_takes_the_ruling_and_refuses_to_guess_without_one(first, second, ruling):
    assert pr.resolve_label( first, second, ruling ) is ruling
    with pytest.raises( ValueError, match="no ruling" ): pr.resolve_label( first, second )


# ---- build_pool -------------------------------------------------------------------------------------------------

def test_the_pool_holds_every_definition_once_with_the_rewrites_and_one_side_of_each_monolith_pair_as_new(tmp_path):
    toy  = Toy( tmp_path )
    pool = pr.build_pool( toy.spec, 3 )
    new_names = { d[ "name" ] for d in pool[ "new" ] }
    assert { "r1", "r2", "r3" } <= new_names and len( pool[ "new" ] ) >= 5 and all( d[ "origin" ] == "new" for d in pool[ "new" ] )
    assert len( {d[ "id" ] for d in pool[ "defs" ]} ) == len( pool[ "defs" ] ) and pool[ "sizes" ][ "size" ] == 3 + 3 + 5 + 3
    assert all( d[ "origin" ] == "server" for d in pool[ "defs" ] if d[ "name" ] not in new_names )
    assert all( pool[ "canon" ][ d[ "id" ] ] in { x[ "id" ] for x in toy.m.values() } for d in pool[ "new" ] if d[ "name" ].startswith( "m" ) )


def test_the_same_seed_gives_the_same_pool_whatever_the_order_and_another_seed_can_choose_differently(tmp_path):
    toy      = Toy( tmp_path )
    first    = pr.build_pool( toy.spec, 3 )
    shuffled = { **toy.spec, "monolith_pairs": list( reversed( toy.spec[ "monolith_pairs" ] ) ), "monolith_defs": list( reversed( toy.spec[ "monolith_defs" ] ) ),
                 "distractors": list( reversed( toy.spec[ "distractors" ] ) ) }
    assert pr.build_pool( shuffled, 3 ) == first
    assert any( pr.build_pool( toy.spec, s )[ "canon" ] != first[ "canon" ] for s in range( 4, 20 ) )


# ---- the toy run ------------------------------------------------------------------------------------------------

def test_the_toy_run_gives_the_hand_computed_figures_pool_size_and_strata(tmp_path):
    toy    = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "complete" and record[ "proof" ] == 1
    assert record[ "counts" ] == { "true_pairs": 5, "found": 4, "flags": 5, "correct": 4, "both": record[ "counts" ][ "both" ], "agree": record[ "counts" ][ "both" ] }
    assert record[ "bar" ][ "found" ][ "fraction" ] == "4/5" and record[ "bar" ][ "correct" ][ "fraction" ] == "4/5" and record[ "bar" ][ "agreement" ][ "fraction" ] == "1" and record[ "bar" ][ "passed" ] is True
    assert record[ "pool" ][ "size" ] == 14 == record[ "pool" ][ "new" ] + record[ "pool" ][ "server" ] and record[ "pool" ][ "distractors" ] == 3 and 5 <= record[ "pool" ][ "new" ] <= 6
    assert { name: ( s[ "found" ], s[ "true" ] ) for name, s in record[ "strata" ].items() } == { "fable_planted": ( 1, 1 ), "opus_work_alike": ( 1, 2 ),
                                                                                                   "monolith:structural": ( 1, 1 ), "monolith:neighbour": ( 1, 1 ) }
    assert all( s[ "interval" ] is not None for s in record[ "strata" ].values() ) and record[ "found_in_slot_1" ] == 4
    assert record[ "plant_failures" ] == { "count": 0, "of": 3, "rate": 0.0, "pairs": [] }
    assert record[ "dropped_from_pool" ] == { "count": 0, "ids": [] }


def test_a_leaking_server_definition_is_dropped_from_both_passes_and_named_in_the_record_while_the_pool_size_stays_as_built(tmp_path):
    toy  = Toy( tmp_path )
    leak = toy.define( "leak", [ "check_exists" ], "server" )
    toy.spec[ "distractors" ].append( leak )
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "dropped_from_pool" ] == { "count": 1, "ids": [ leak[ "id" ] ] }
    assert record[ "pool" ][ "size" ] == 15 and record[ "pool" ][ "distractors" ] == 4 and record[ "status" ] == "complete"


def test_a_second_pass_that_changes_two_flags_lowers_agreement_to_fifty_eight_of_sixty_and_slot_one_finds_one_fewer(tmp_path):
    toy = Toy( tmp_path, backend=FakeBackend( flip="MARKA" ) )
    toy.wiring[ "backend" ].per_pass = len( pr.build_pool( toy.spec, 3 )[ "new" ] )
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "counts" ][ "both" ] == 60 and record[ "counts" ][ "agree" ] == 58 and record[ "bar" ][ "agreement" ][ "fraction" ] == "29/30"
    assert record[ "found_in_slot_1" ] == 3 and record[ "counts" ][ "found" ] == 4 and record[ "bar" ][ "passed" ] is True
    assert record[ "strata" ][ "fable_planted" ][ "found" ] == 1


def test_a_true_pair_the_checker_never_flags_drops_found_below_the_bar_and_the_run_fails(tmp_path):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = { **toy.all_labels(), toy.key( "m1", "m5" ): True }
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "counts" ][ "true_pairs" ] == 6 and record[ "bar" ][ "found" ][ "fraction" ] == "2/3" and record[ "bar" ][ "passed" ] is False
    assert record[ "bar" ][ "correct" ][ "passes" ] is True and record[ "strata" ][ "monolith:nominated" ] == { "found": 0, "true": 1, "value": 0.0, "interval": record[ "strata" ][ "monolith:nominated" ][ "interval" ] }


# ---- statuses, plant failures and the kept record ---------------------------------------------------------------

def test_a_run_owing_labels_names_the_pairs_and_keeps_its_record_with_no_bar(tmp_path):
    toy    = Toy( tmp_path )
    toy.spec[ "labels" ] = { toy.key( "r1", "o1" ): True }
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "labels_pending" and "bar" not in record and "counts" not in record
    assert toy.key( "r1", "d3" ) in record[ "owed" ] and toy.key( "r3", "o3" ) in record[ "owed" ] and toy.key( "r1", "o1" ) not in record[ "owed" ]
    assert record[ "owed" ] == sorted( record[ "owed" ] )
    line = json.loads( ( tmp_path / "data" / "duplicate-check" / "proof" / pr.LEDGER_FILE ).read_text( encoding="utf-8" ).splitlines()[ 0 ] )
    assert line[ "status" ] == "labels_pending" and line[ "passed" ] is None


def test_a_definition_the_judge_could_not_read_makes_the_run_incomplete_and_it_is_still_kept(tmp_path):
    toy    = Toy( tmp_path, backend=FakeBackend( garbage_after=0 ) )
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "incomplete" and len( record[ "unjudged" ][ 0 ] ) == record[ "pool" ][ "new" ] and "bar" not in record
    assert ( tmp_path / "data" / "duplicate-check" / "proof" / "1.json" ).is_file()


def test_a_definition_unreadable_only_in_the_second_pass_still_makes_the_run_incomplete(tmp_path):
    toy       = Toy( tmp_path )
    new_count = len( pr.build_pool( toy.spec, 3 )[ "new" ] )
    toy.wiring[ "backend" ].garbage_after = new_count
    toy.spec[ "labels" ] = toy.all_labels()
    record    = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "unjudged" ][ 0 ] == [] and len( record[ "unjudged" ][ 1 ] ) == new_count
    assert record[ "status" ] == "incomplete" and "bar" not in record


def test_a_checker_that_raises_no_flag_is_recorded_as_no_flags_and_not_as_a_pass(tmp_path):
    toy    = Toy( tmp_path, backend=FakeBackend( never=True ) )
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "no_flags" and record[ "bar" ] is None and "no flag" in record[ "detail" ] and record[ "counts" ][ "flags" ] == 0
    line = json.loads( ( tmp_path / "data" / "duplicate-check" / "proof" / pr.LEDGER_FILE ).read_text( encoding="utf-8" ).splitlines()[ 0 ] )
    assert line[ "status" ] == "no_flags" and line[ "passed" ] is None


def test_a_run_with_no_pair_labelled_true_is_recorded_as_no_true_pairs_with_both_files_written(tmp_path):
    toy    = Toy( tmp_path )
    toy.spec[ "labels" ] = { k: False for k in toy.all_labels() }
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "no_true_pairs" and record[ "bar" ] is None and record[ "counts" ][ "true_pairs" ] == 0 and record[ "counts" ][ "flags" ] > 0
    folder = tmp_path / "data" / "duplicate-check" / "proof"
    line   = json.loads( ( folder / pr.LEDGER_FILE ).read_text( encoding="utf-8" ).splitlines()[ 0 ] )
    assert ( folder / "1.json" ).is_file() and line[ "status" ] == "no_true_pairs" and line[ "passed" ] is None


def test_a_run_with_no_pair_judged_in_both_passes_is_recorded_as_no_common_pairs(tmp_path, monkeypatch):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    real = pr.proof_bar.agreement
    monkeypatch.setattr( pr.proof_bar, "agreement", lambda a, b: { **real( a, b ), "pairs_in_both": 0, "flag_agree": 0 } )
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "no_common_pairs" and record[ "bar" ] is None and ( tmp_path / "data" / "duplicate-check" / "proof" / "1.json" ).is_file()


def test_a_planted_pair_both_reviewers_ruled_not_equivalent_leaves_every_denominator_and_is_counted(tmp_path):
    toy    = Toy( tmp_path )
    failed = toy.key( "r1", "o1" )
    toy.spec[ "plant_failures" ] = [ failed ]
    toy.spec[ "labels" ] = { k: v for k, v in toy.all_labels().items() if k != failed }
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "counts" ][ "true_pairs" ] == 4 and record[ "counts" ][ "found" ] == 3 and record[ "counts" ][ "flags" ] == 4 and record[ "counts" ][ "correct" ] == 3
    assert record[ "plant_failures" ] == { "count": 1, "of": 3, "rate": 1 / 3, "pairs": [ failed ] } and failed not in record.get( "owed", [] )
    assert record[ "bar" ][ "passed" ] is False


def test_every_run_is_kept_numbered_in_order_and_the_ledger_only_ever_grows(tmp_path):
    toy    = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    first  = pr.proof_run( toy.spec, toy.wiring )
    folder = tmp_path / "data" / "duplicate-check" / "proof"
    ledger = folder / pr.LEDGER_FILE
    before = ledger.read_bytes()
    second = pr.proof_run( toy.spec, toy.wiring )
    after  = ledger.read_bytes()
    assert ( first[ "proof" ], second[ "proof" ] ) == ( 1, 2 ) and after.startswith( before ) and len( after.splitlines() ) == 2
    assert [ p.name for p in sorted( folder.glob( "*.json" ) ) ] == [ "1.json", "2.json" ]
    lines = [ json.loads( l ) for l in after.decode( "utf-8" ).splitlines() ]
    assert [ l[ "proof" ] for l in lines ] == [ 1, 2 ] and {l[ "config_sha" ] for l in lines} == { toy.cfg[ "config_sha" ] } and lines[ 0 ][ "passed" ] is True
    assert json.loads( ( folder / "1.json" ).read_text( encoding="utf-8" ) ) == json.loads( json.dumps( first, sort_keys=True ) )


def test_a_live_configuration_that_differs_from_the_frozen_one_stops_the_run_before_any_record(tmp_path):
    toy = Toy( tmp_path )
    toy.wiring[ "live" ] = { **toy.cfg, "body_chars": 1 }
    with pytest.raises( err.DuplicateCheckError ) as caught: pr.proof_run( toy.spec, toy.wiring )
    assert caught.value.code == err.CONFIG_DRIFT and not ( tmp_path / "data" ).exists()


def test_a_label_is_read_as_given_so_a_flag_labelled_false_counts_against_correct_only(tmp_path):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = { **toy.all_labels(), toy.key( "r1", "d3" ): True }
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "counts" ][ "correct" ] == 5 and record[ "counts" ][ "true_pairs" ] == 5 and record[ "counts" ][ "found" ] == 4


def test_the_next_number_counts_from_one_and_ignores_files_that_are_not_numbered_records(tmp_path):
    assert pr.next_number( tmp_path ) == 1
    ( tmp_path / "1.json" ).write_text( "{}", encoding="utf-8" )
    ( tmp_path / "7.json" ).write_text( "{}", encoding="utf-8" )
    ( tmp_path / "notes.json" ).write_text( "{}", encoding="utf-8" )
    assert pr.next_number( tmp_path ) == 8


def test_append_ledger_adds_a_line_and_never_rewrites_the_ones_before_it(tmp_path):
    path = tmp_path / "l.jsonl"
    pr.append_ledger( path, { "n": 1 } )
    first = path.read_bytes()
    pr.append_ledger( path, { "n": 2 } )
    assert path.read_bytes().startswith( first ) and [ json.loads( l )[ "n" ] for l in path.read_text( encoding="utf-8" ).splitlines() ] == [ 1, 2 ]


def test_a_bar_error_other_than_no_flags_is_not_swallowed_into_a_record(tmp_path, monkeypatch):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    def boom( counts ): raise err.DuplicateCheckError( err.RUN_INCOMPLETE, "unexpected" )
    monkeypatch.setattr( pr.proof_bar, "evaluate_bar", boom )
    with pytest.raises( err.DuplicateCheckError ) as caught: pr.proof_run( toy.spec, toy.wiring )
    assert caught.value.code == err.RUN_INCOMPLETE and list( ( tmp_path / "data" / "duplicate-check" / "proof" ).glob( "*.json" ) ) == []


def test_a_proof_with_no_planted_pairs_reports_no_plant_failure_rate_and_still_judges_the_monolith(tmp_path):
    toy = Toy( tmp_path )
    toy.spec[ "planted" ] = []
    toy.spec[ "labels" ] = { toy.key( "m1", "m2" ): True, toy.key( "m3", "m4" ): True, toy.key( "m1", "m5" ): False }
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "plant_failures" ] == { "count": 0, "of": 0, "rate": None, "pairs": [] } and record[ "pool" ][ "size" ] == 8
    assert record[ "status" ] == "complete" and record[ "counts" ][ "true_pairs" ] == 2 and record[ "counts" ][ "found" ] == 2 and record[ "counts" ][ "flags" ] == 2


# ---- the trial run -------------------------------------------------------------------------------------------

def test_an_trial_run_scores_the_labelled_pairs_lists_the_extra_flag_as_owed_and_keeps_out_of_the_proof_folder(tmp_path):
    toy    = Toy( tmp_path )
    extra  = toy.key( "r1", "d3" )
    toy.spec[ "labels" ] = { k: v for k, v in toy.all_labels().items() if k != extra }
    toy.trial_ledger()
    record = pr.proof_run( toy.spec, toy.wiring, trial=True )
    assert record[ "trial" ] is True and record[ "owed" ] == [ extra ] and record[ "status" ] == "complete"
    assert record[ "counts" ][ "flags" ] == 4 and record[ "counts" ][ "correct" ] == 4 and record[ "counts" ][ "found" ] == 4
    folder = tmp_path / "data" / "duplicate-check" / "proof-trial"
    line   = json.loads( ( folder / pr.LEDGER_FILE ).read_text( encoding="utf-8" ).splitlines()[ 0 ] )
    assert ( folder / "1.json" ).is_file() and line[ "trial" ] is True and not ( tmp_path / "data" / "duplicate-check" / "proof" ).exists()


def test_an_official_run_after_an_trial_one_is_still_proof_one_and_its_ledger_line_is_not_marked(tmp_path):
    toy    = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    official = toy.wiring[ "ledger" ]
    toy.trial_ledger()
    pr.proof_run( toy.spec, toy.wiring, trial=True )
    toy.wiring[ "ledger" ] = official
    record = pr.proof_run( toy.spec, toy.wiring )
    line   = json.loads( ( tmp_path / "data" / "duplicate-check" / "proof" / pr.LEDGER_FILE ).read_text( encoding="utf-8" ).splitlines()[ 0 ] )
    assert record[ "proof" ] == 1 and "trial" not in record and "trial" not in line and "owed" not in record


def test_an_trial_run_whose_judge_ledger_is_outside_the_trial_folder_is_refused_before_any_judge_call_or_write(tmp_path):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    official = tmp_path / "data" / "duplicate-check" / "proof" / "judge-ledger.jsonl"
    official.parent.mkdir( parents=True )
    toy.wiring[ "ledger" ] = hr.Ledger( str( official ), jd.ledger_binding( "cli 1", toy.wiring[ "backend" ] ) )
    before = official.read_bytes()
    with pytest.raises( err.DuplicateCheckError ) as caught: pr.proof_run( toy.spec, toy.wiring, trial=True )
    assert caught.value.code == err.LEDGER_OUTSIDE_TRIAL and str( official.resolve() ) in caught.value.detail and "proof-trial" in caught.value.detail
    assert official.read_bytes() == before and not ( tmp_path / "data" / "duplicate-check" / "proof-trial" ).exists() and toy.wiring[ "backend" ].calls == 0


def test_an_trial_run_whose_judge_ledger_is_in_the_trial_folder_is_accepted(tmp_path):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    toy.trial_ledger()
    assert pr.proof_run( toy.spec, toy.wiring, trial=True )[ "trial" ] is True


def test_an_official_run_is_not_held_to_the_trial_folder_whatever_its_judge_ledger(tmp_path):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "proof" ] == 1 and "trial" not in record


# ---- R3: the fingerprints, and W10: the second bar --------------------------------------------------------------

def test_every_record_and_ledger_line_carries_the_label_fingerprints_and_the_tree_root(tmp_path):
    toy    = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    record = pr.proof_run( toy.spec, toy.wiring )
    line   = json.loads( ( tmp_path / "data" / "duplicate-check" / "proof" / pr.LEDGER_FILE ).read_text( encoding="utf-8" ).splitlines()[ 0 ] )
    assert record[ "provenance" ] == PROVENANCE and line[ "provenance" ] == PROVENANCE
    assert line[ "provenance" ][ "labels" ][ "labels-a.jsonl" ] == "a" * 64 and line[ "provenance" ][ "tree_root" ] == "/the/tree"


def test_a_run_that_stops_early_and_an_trial_run_carry_the_fingerprints_too(tmp_path):
    ( tmp_path / "one" ).mkdir()
    owing = Toy( tmp_path / "one" )
    owing.spec[ "labels" ] = { owing.key( "r1", "o1" ): True }
    assert pr.proof_run( owing.spec, owing.wiring )[ "provenance" ] == PROVENANCE
    ( tmp_path / "two" ).mkdir()
    other = Toy( tmp_path / "two" )
    other.trial_ledger()
    other.spec[ "labels" ] = other.all_labels()
    record = pr.proof_run( other.spec, other.wiring, trial=True )
    line   = json.loads( ( other.wiring[ "data_dir" ] / "duplicate-check" / "proof-trial" / pr.LEDGER_FILE ).read_text( encoding="utf-8" ).splitlines()[ 0 ] )
    assert record[ "provenance" ] == PROVENANCE and line[ "provenance" ] == PROVENANCE and line[ "trial" ] is True


def second_bar( tmp_path, unsure, labels=None ):
    """Run the toy with these pairs marked unsure and return ( the record, the toy )."""
    tmp_path.mkdir( parents=True, exist_ok=True )
    toy = Toy( tmp_path )
    toy.spec[ "labels" ]       = labels or toy.all_labels()
    toy.spec[ "unsure_pairs" ] = [ toy.key( *pair ) for pair in unsure ]
    return pr.proof_run( toy.spec, toy.wiring ), toy


def test_with_no_unsure_pair_the_second_bar_equals_the_first_and_drops_nothing(tmp_path):
    record, _ = second_bar( tmp_path, [] )
    second    = record[ "bar_without_unsure" ]
    assert second[ "bar" ] == record[ "bar" ] and second[ "dropped" ] == { "true_pairs": 0, "flags": 0 } and second[ "unsure_pairs" ] == 0


def test_an_unsure_wrong_flag_leaves_the_correct_denominator_and_lifts_correct_from_four_of_five_to_four_of_four(tmp_path):
    record, _ = second_bar( tmp_path, [ ( "r1", "d3" ) ] )
    second    = record[ "bar_without_unsure" ]
    assert second[ "dropped" ] == { "true_pairs": 0, "flags": 1 } and second[ "bar" ][ "correct" ][ "fraction" ] == "1" and second[ "bar" ][ "found" ][ "fraction" ] == "4/5"
    assert record[ "bar" ][ "correct" ][ "fraction" ] == "4/5" and record[ "counts" ][ "flags" ] == 5


def test_an_unsure_unfound_true_pair_leaves_the_found_denominator_and_lifts_found_from_four_of_five_to_four_of_four(tmp_path):
    record, _ = second_bar( tmp_path, [ ( "r3", "o3" ) ] )
    second    = record[ "bar_without_unsure" ]
    assert second[ "dropped" ] == { "true_pairs": 1, "flags": 0 } and second[ "bar" ][ "found" ][ "fraction" ] == "1" and second[ "bar" ][ "correct" ][ "fraction" ] == "4/5"
    assert record[ "bar" ][ "found" ][ "fraction" ] == "4/5" and record[ "counts" ][ "true_pairs" ] == 5


def test_an_unsure_found_true_pair_leaves_both_found_and_correct_and_a_pair_outside_both_drops_nothing(tmp_path):
    record, _ = second_bar( tmp_path, [ ( "r1", "o1" ), ( "m1", "m5" ) ] )
    second    = record[ "bar_without_unsure" ]
    assert second[ "dropped" ] == { "true_pairs": 1, "flags": 1 } and second[ "unsure_pairs" ] == 2
    assert ( second[ "bar" ][ "found" ][ "successes" ], second[ "bar" ][ "found" ][ "trials" ] ) == ( 3, 4 )
    assert ( second[ "bar" ][ "correct" ][ "successes" ], second[ "bar" ][ "correct" ][ "trials" ] ) == ( 3, 4 )


def test_the_second_bar_gates_nothing_so_the_first_bar_and_status_are_as_if_no_pair_were_unsure(tmp_path):
    plain, _  = second_bar( tmp_path / "p", [] )
    marked, _ = second_bar( tmp_path / "m", [ ( "r1", "d3" ), ( "r3", "o3" ) ] )
    assert marked[ "bar" ] == plain[ "bar" ] and marked[ "status" ] == plain[ "status" ] == "complete" and marked[ "counts" ] == plain[ "counts" ]


def test_the_second_bar_is_empty_when_every_true_pair_or_every_flag_is_unsure(tmp_path):
    all_true, toy = second_bar( tmp_path / "t", [ ( "r1", "o1" ), ( "r2", "o2" ), ( "r3", "o3" ), ( "m1", "m2" ), ( "m3", "m4" ) ] )
    assert all_true[ "bar_without_unsure" ][ "bar" ] is None and all_true[ "bar_without_unsure" ][ "dropped" ][ "true_pairs" ] == 5
    all_flags, _ = second_bar( tmp_path / "f", [ ( "r1", "o1" ), ( "r2", "o2" ), ( "m1", "m2" ), ( "m3", "m4" ), ( "r1", "d3" ) ] )
    assert all_flags[ "bar_without_unsure" ][ "bar" ] is None and all_flags[ "bar_without_unsure" ][ "dropped" ][ "flags" ] == 5


def test_a_record_with_no_bar_has_no_second_bar(tmp_path):
    toy = Toy( tmp_path )
    toy.spec[ "labels" ] = { k: False for k in toy.all_labels() }
    record = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "no_true_pairs" and "bar_without_unsure" not in record


def test_an_excluded_pair_leaves_every_denominator_and_is_recorded(tmp_path):
    toy             = Toy( tmp_path )
    toy.spec[ "labels" ] = toy.all_labels()
    whole           = pr.proof_run( toy.spec, toy.wiring )
    out             = toy.key( "r1", "o1" )
    entry           = { "reason": "excluded: unresolved, a test ruling", "leanings": { "a": True, "b": False } }
    toy.spec.update( excluded={ out: entry }, unsure_pairs=[ out ] )
    record          = pr.proof_run( toy.spec, toy.wiring )
    assert record[ "status" ] == "complete" and record[ "excluded" ] == { "count": 1, "pairs": { out: entry } }
    assert record[ "counts" ][ "true_pairs" ] == whole[ "counts" ][ "true_pairs" ] - 1 and record[ "counts" ][ "flags" ] == whole[ "counts" ][ "flags" ] - 1
    assert record[ "bar_without_unsure" ][ "unsure_pairs" ] == 0 and "excluded" not in whole


def test_an_excluded_pair_is_not_owed_a_label_and_one_left_in_without_a_label_is(tmp_path):
    toy    = Toy( tmp_path )
    out    = toy.key( "r1", "d3" )
    toy.spec[ "labels" ] = { k: v for k, v in toy.all_labels().items() if k != out }
    owing  = pr.proof_run( toy.spec, toy.wiring )
    assert owing[ "status" ] == "labels_pending" and owing[ "owed" ] == [ out ]
    toy.spec[ "excluded" ] = { out: { "reason": "r", "leanings": {} } }
    assert pr.proof_run( toy.spec, toy.wiring )[ "status" ] == "complete"
