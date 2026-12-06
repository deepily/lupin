"""The proof run: judge the pool twice, compare with the labels and the bar, keep the record."""
import json
import os
import pathlib
import random

from cosa.repo.duplicate_check import cluster, errors as err, extract, pipeline
from cosa.repo.duplicate_check import config as cfg_mod
from cosa.repo.duplicate_check.proof import plant, proof_bar

# The passing record 2.json lives under the old names: io/semdup/proof-official-2026.10.31/.
# New runs use io/duplicate-check/.
PROOF_FOLDER = ( "duplicate-check", "proof" )
TRIAL_FOLDER = ( "duplicate-check", "proof-trial" )
LEDGER_FILE  = "proof-ledger.jsonl"
SLOTS        = ( 0, 1 )


def label_key( a, b ):
    """Return the key of an unordered pair of definition ids."""
    return "|".join( sorted( ( a, b ) ) )


def resolve_label( first, second, ruling=None ):
    """
    Settle one pair's label from the two reviewers.

    Requires:
        - first and second are the reviewers' booleans, True for a true duplicate
        - ruling is None, or the boolean call made on a disagreement

    Ensures:
        - returns True only when both say true; returns False when both say false
        - on a disagreement returns the ruling

    Raises:
        - ValueError if the reviewers disagree and no ruling was given
    """
    if first == second: return first
    if ruling is None: raise ValueError( "the two reviewers disagree and no ruling was given" )
    return ruling


def _as_new( d ):
    """Return a definition made over as a new one, with the id that origin gives."""
    return { **d, "origin": "new", "id": extract.definition_id( "new", d[ "file" ], d[ "name" ], d[ "text" ] ) }


def build_pool( spec, seed ):
    """
    Assemble the closed pool the proof judges.

    Requires:
        - spec holds planted ( { original, rewrite, stratum } ), monolith_defs, monolith_pairs ( { ids, source } ) and distractors
        - originals, monolith definitions and distractors are server-origin; rewrites are new-origin

    Ensures:
        - returns { defs, new, canon, sizes }: every definition once, the new ones (the rewrites and one side of each monolith pair, drawn by seed),
          and canon, which maps a pool id back to the id the labels use
        - everything that is not a rewrite or a chosen monolith side is server-origin
        - the same seed and spec give the same pool whatever order the lists arrive in
    """
    rng       = random.Random( seed )
    chosen    = { rng.choice( sorted( p[ "ids" ] ) ) for p in sorted( spec[ "monolith_pairs" ], key=lambda p: sorted( p[ "ids" ] ) ) }
    server    = { d[ "id" ]: d for d in [ *( p[ "original" ] for p in spec[ "planted" ] ), *spec[ "monolith_defs" ], *spec[ "distractors" ] ] }
    canon, new = {}, []
    for p in spec[ "planted" ]:
        new.append( p[ "rewrite" ] )
        canon[ p[ "rewrite" ][ "id" ] ] = p[ "rewrite" ][ "id" ]
    for old_id in sorted( chosen ):
        made = _as_new( server.pop( old_id ) )
        new.append( made )
        canon[ made[ "id" ] ] = old_id
    for i in server: canon[ i ] = i
    defs = sorted( [ *new, *server.values() ], key=lambda d: d[ "id" ] )
    return { "defs": defs, "new": sorted( new, key=lambda d: d[ "id" ] ), "canon": canon,
             "sizes": { "size": len( defs ), "new": len( new ), "server": len( server ), "distractors": len( spec[ "distractors" ] ) } }


def next_number( folder ):
    """Return the number of the next proof record in the folder, counting from 1."""
    taken = [ int( p.stem ) for p in pathlib.Path( folder ).glob( "*.json" ) if p.stem.isdigit() ]
    return max( taken, default=0 ) + 1


def append_ledger( path, entry ):
    """
    Add one line to the proof ledger without touching what is there.

    Requires:
        - entry is a JSON-serialisable dict

    Ensures:
        - the file is opened for append only and the line is on disk before this returns
    """
    with open( path, "a", encoding="utf-8" ) as f:
        f.write( json.dumps( entry, sort_keys=True ) + "\n" )
        f.flush()
        os.fsync( f.fileno() )


def bar_without_unsure( counts, true, flagged, labels, unsure ):
    """
    Work out the second bar, without the pairs a reviewer marked unsure.

    It is reported beside the first bar and gates nothing.

    Requires:
        - counts is the bar's counts; true is the pair keys labelled true; flagged the pair keys slot 0 flagged
        - labels is { pair key: bool }; unsure is the list of pair keys either reviewer marked unsure

    Ensures:
        - returns { unsure_pairs, dropped: { true_pairs, flags }, bar }: dropped counts the unsure pairs taken out of each denominator
        - bar is evaluate_bar's result over the counts without those pairs, or None when a denominator is left empty
        - agreement is the full run's, because a flag agreeing between two passes does not depend on a label
    """
    out      = set( unsure )
    kept     = [ k for k in true if k not in out ]
    scored   = [ k for k in flagged if k in labels and k not in out ]
    second   = { **counts, "true_pairs": len( kept ), "found": len( set( kept ) & set( flagged ) ), "flags": len( scored ), "correct": sum( 1 for k in scored if labels[ k ] ) }
    dropped  = { "true_pairs": len( true ) - len( kept ), "flags": counts[ "flags" ] - len( scored ) }
    bar      = proof_bar.evaluate_bar( second ) if second[ "true_pairs" ] >= 1 and second[ "flags" ] >= 1 else None
    return { "unsure_pairs": len( out ), "dropped": dropped, "bar": bar }


def _flags( outcome, canon ):
    """Return the set of pair keys one pass flagged, in the ids the labels use."""
    return { label_key( canon[ a ], canon[ b ] ) for a, b in cluster.join_pairs( outcome[ "verdicts" ] ) }


def proof_run( spec, wiring, trial=False ):
    """
    Run the proof once and keep its record, whatever the result.

    A trial run takes one reviewer's labels, to preview the figures and list the flags outside the labelled pairs.

    Requires:
        - spec is as build_pool needs, plus seed, labels ( { pair key: bool } ), plant_failures ( pair keys both reviewers ruled not equivalent ), provenance and unsure_pairs
        - spec may add excluded ( { pair key: { reason, leanings } } ), the unresolved pairs left out
        - wiring is as pipeline.judge_all needs, plus frozen_path, live, data_dir and clock ( a callable giving the time as text )

    Ensures:
        - verifies the frozen configuration, judges the pool in slot 0 and slot 1 with the same configuration, and writes <data>/duplicate-check/proof/<n>.json once
        - the record and the ledger line carry spec[ "provenance" ], the fingerprints of the label files used and the tree root the run is made from
        - a complete record also carries bar_without_unsure, the bar again without the pairs in spec[ "unsure_pairs" ], with the dropped counts; it gates nothing
        - appends one line to proof-ledger.jsonl with the config_sha and the status, for a pass and for every other result alike
        - status is "complete" with the bar figures, "incomplete" when a definition is unjudged, "labels_pending" with the pairs the reviewers still owe,
          "no_true_pairs" when no pair is labelled true, "no_common_pairs" when no pair is judged in both passes, or "no_flags" when the checker raised none
        - found, correct and the strata come from slot 0; agreement compares the two slots; slot 1's found count is reported beside slot 0's
        - with Dart originals the record also holds dart_kinds ( planted, plant_failures, surviving per judged kind ) and the kinds with no surviving plant
        - a planted pair in plant_failures is left out of every denominator and counted, with its rate
        - an excluded pair is left out of every denominator, flagged or not, is never owed a label, and the record's excluded holds the count and the map
        - the record carries the pool sizes as built, before any drop, and the count and ids of the server definitions left out of the candidate pool
          for carrying a scrub token
        - with trial: the record and the ledger line go to <data>/duplicate-check/proof-trial and are marked trial, so they never
          take a proof number or a ledger line of the proof; pairs owed a label do not stop it, they are listed as owed and left out of
          the counts

    Raises:
        - DuplicateCheckError LEDGER_OUTSIDE_TRIAL if trial and the judge ledger in wiring is not under <data>/duplicate-check/proof-trial; nothing is judged or written
        - DuplicateCheckError CONFIG_DRIFT if the live configuration is not the frozen one
    """
    if trial:
        allowed = pathlib.Path( wiring[ "data_dir" ] ).joinpath( *TRIAL_FOLDER ).resolve()
        ledger  = pathlib.Path( wiring[ "ledger" ].path ).resolve()
        if not ledger.is_relative_to( allowed ):
            raise err.DuplicateCheckError( err.LEDGER_OUTSIDE_TRIAL, f"a trial run may only write its judge ledger under {allowed}, and the ledger given is {ledger}" )
    cfg      = cfg_mod.verify_frozen( wiring[ "frozen_path" ], wiring[ "live" ] )
    pool     = build_pool( spec, spec[ "seed" ] )
    passes   = [ pipeline.judge_all( pool[ "new" ], pool[ "defs" ], cfg, wiring, slot ) for slot in SLOTS ]
    folder   = pathlib.Path( wiring[ "data_dir" ] ).joinpath( *( TRIAL_FOLDER if trial else PROOF_FOLDER ) )
    folder.mkdir( parents=True, exist_ok=True )
    failures = set( spec[ "plant_failures" ] )
    excluded = spec.get( "excluded", {} )
    left_out = failures | set( excluded )
    known    = {}
    for p in spec[ "planted" ]: known[ label_key( p[ "rewrite" ][ "id" ], p[ "original" ][ "id" ] ) ] = p[ "stratum" ]
    for p in spec[ "monolith_pairs" ]: known[ label_key( *p[ "ids" ] ) ] = f"monolith:{p[ 'source' ]}"
    known    = { k: stratum for k, stratum in known.items() if k not in left_out }
    flags    = [ _flags( outcome, pool[ "canon" ] ) - left_out for outcome in passes ]
    labels   = { k: v for k, v in spec[ "labels" ].items() if k not in excluded }
    record   = { "config_sha": cfg[ "config_sha" ], "provenance": spec[ "provenance" ], "pool": pool[ "sizes" ], "plant_failures": { "count": len( failures ), "of": len( spec[ "planted" ] ),
                 "rate": len( failures ) / len( spec[ "planted" ] ) if spec[ "planted" ] else None, "pairs": sorted( failures ) },
                 "unjudged": [ outcome[ "unjudged" ] for outcome in passes ], "dropped_from_pool": passes[ 0 ][ "dropped" ] }
    if excluded: record[ "excluded" ] = { "count": len( excluded ), "pairs": excluded }
    originals = [ ( p[ "original" ], label_key( p[ "rewrite" ][ "id" ], p[ "original" ][ "id" ] ) ) for p in spec[ "planted" ] ]
    if any( o[ "lang" ] == "dart" for o, _ in originals ):
        table = plant.dart_kind_report( { "planted": [ o for o, _ in originals ], "plant_failures": [ o for o, k in originals if k in failures ],
                                          "surviving": [ o for o, k in originals if k not in left_out ] } )
        record.update( dart_kinds=table, dart_kinds_without_a_surviving_plant=[ kind for kind, row in table.items() if not row[ "surviving" ] ] )
    owed     = sorted( ( set( known ) | flags[ 0 ] ) - set( labels ) )
    scored   = flags[ 0 ] & set( labels )
    if trial: record.update( trial=True, owed=owed )
    true     = sorted( k for k in known if labels.get( k ) is True )
    record[ "agreement" ] = proof_bar.agreement( passes[ 0 ][ "verdicts" ], passes[ 1 ][ "verdicts" ] )
    if any( record[ "unjudged" ] ):
        record[ "status" ] = "incomplete"
    elif owed and not trial:
        record.update( status="labels_pending", owed=owed )
    else:
        counts = { "true_pairs": len( true ), "found": len( set( true ) & flags[ 0 ] ), "flags": len( scored ), "correct": sum( 1 for k in scored if labels[ k ] ),
                   "both": record[ "agreement" ][ "pairs_in_both" ], "agree": record[ "agreement" ][ "flag_agree" ] }
        record.update( counts=counts, found_in_slot_1=len( set( true ) & flags[ 1 ] ),
                       strata=proof_bar.stratum_rates( [ { "stratum": known[ k ], "found": k in flags[ 0 ] } for k in true ] ) )
        if counts[ "true_pairs" ] < 1:
            record.update( status="no_true_pairs", bar=None )
        elif counts[ "both" ] < 1:
            record.update( status="no_common_pairs", bar=None )
        else:
            try:
                record.update( status="complete", bar=proof_bar.evaluate_bar( counts ) )
                record[ "bar_without_unsure" ] = bar_without_unsure( counts, true, flags[ 0 ], labels, [ k for k in spec[ "unsure_pairs" ] if k not in excluded ] )
            except err.DuplicateCheckError as e:
                if e.code != err.NO_FLAGS: raise
                record.update( status="no_flags", bar=None, detail=e.detail )
    number = next_number( folder )
    record[ "proof" ] = number
    with open( folder / f"{number}.json", "x", encoding="utf-8" ) as f: json.dump( record, f, indent=2, sort_keys=True )
    passed = record[ "bar" ][ "passed" ] if record[ "status" ] == "complete" else None
    append_ledger( folder / LEDGER_FILE, { "proof": number, "config_sha": cfg[ "config_sha" ], "provenance": spec[ "provenance" ], "status": record[ "status" ], "passed": passed, "time": wiring[ "clock" ](),
                                           **( { "trial": True } if trial else {} ) } )
    return record
