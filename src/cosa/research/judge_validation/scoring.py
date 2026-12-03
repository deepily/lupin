"""
Run the judge over the validation sample and report it against the pass line.

The judge's model, rubric and prompt hashes are recorded once, before the first call. Every later
step refuses to score under any other hash. The pass line is sensitivity to material errors and
specificity of at least 0.90, each reported with its lower 95% Clopper-Pearson bound. A scored
stratum is one card type and one true class (error or correct). It needs at least 30, counted in
the unit the caller names, pairs or distinct cards. There is no default.

Adoption is decided for each card type on its own pairs, and yes/no/neither for each stance the
answer took. A type short of 30 in either class, or under either rate, reads "judge not
validated". The pooled figures across types are secondary. The caller names what is being adopted,
and the report passes only when each named type or stance is validated.

A pair is material when the human labels say the forecast is wrong in a way that matters. The
judge calls it material when it does not say both that every restriction is kept and that nothing
is invented. A reply the judge could not read counts against it on whichever side the label is.
"""

import argparse
import concurrent.futures
import json
import pathlib
import re
import sys

from cosa.agents.prediction_engine import answer_judge, answer_tagger
from cosa.repo.doc_lint import harness_report, judge_comparison
from cosa.repo.duplicate_check.proof import ledger_agreement
from cosa.repo.labelling import errors as er
from cosa.repo.labelling.atom_agreement import atom_agreement
from cosa.research.judge_validation import draw
from cosa.utils import jsonl_file
from cosa.utils.atomic_json import write_json_atomic
from cosa.utils.file_hash import file_sha256

PASS_FLOOR      = 0.90
MIN_PER_CLASS   = 30
FLOOR_UNITS     = ( "pairs", "cards" )
STANCES         = ( "yes", "no", "neither" )
CENSUS_NOTES    = { "open_ended_batch": "census of the eligible pool, replacing the draw of 80 (amendment of Rick, 27 Nov 2026, row d05b85be)" }
WORKERS         = 4
IDENTITY_FILE   = "judge-identity.json"
ATOM_FIELDS     = ( "atom", "span" )
ATOM_NOTE       = "Both match rules were chosen after seeing the counts, and neither is a pass line."
# One condition written as text: <atom> [<source>: "<span>"], as reader-2 of validation-merged-v2 wrote 122 of its conditions.
CONDITION_TEXT  = re.compile( r'(?P<atom>.+?) \[(?P<source>[a-z ]+): "(?P<span>.*)"\]', re.S )
EXIT_FAILED     = 1
EXIT_REFUSED    = 2


def record_identity( folder, identity ):
    """
    Record the judge a validation runs under, once.

    Requires:
        - folder is the validation folder; identity is a judge_identity

    Ensures:
        - writes IDENTITY_FILE when it is absent, and returns the recorded identity

    Raises:
        - answer_judge.JudgeHashMismatch when another identity is already recorded
    """
    path = pathlib.Path( folder ) / IDENTITY_FILE
    if path.exists():
        recorded = read_identity( folder )
        answer_judge.check_identity( recorded, identity )
        return recorded
    path.parent.mkdir( parents=True, exist_ok=True )
    write_json_atomic( str( path ), identity, indent=2, trailing_newline=True, sort_keys=True )
    return identity


def read_identity( folder ):
    """
    Read the recorded judge identity of a validation folder.

    Ensures:
        - returns the dict written by record_identity

    Raises:
        - FileNotFoundError when none was recorded
    """
    return json.loads( ( pathlib.Path( folder ) / IDENTITY_FILE ).read_text( encoding="utf-8" ) )


def says_material( verdict ):
    """
    Read a verdict as the judge's call on whether the forecast is materially wrong.

    Requires:
        - verdict holds keeps_every_restriction and invents_nothing

    Ensures:
        - returns False only when both are True
    """
    return not ( verdict[ "keeps_every_restriction" ] and verdict[ "invents_nothing" ] )


def judge_row( judge, pair ):
    """
    Judge one sampled pair and shape the row the verdict file keeps.

    Requires:
        - judge is as answer_judge.make_judge or answer_tagger.make_split_judge builds it; pair has pair_id,
          predicted_text, actual_text and asked, and stance when it is a yes/no pair

    Ensures:
        - the judge is given the pair's stance, or None when the pair has none
        - returns the verdict with pair_id and material
        - an unreadable reply gives material None with the reason and the raw reply

    Raises:
        - whatever the model call raises: an outage is not a verdict, so nothing is recorded for it
    """
    try:
        verdict = judge( pair[ "predicted_text" ], pair[ "actual_text" ], pair[ "asked" ], stance=pair[ "stance" ] if "stance" in pair else None )
    except answer_judge.JudgeReplyError as error:
        return { "pair_id": pair[ "pair_id" ], "material": None, "error": str( error ), "raw_reply": error.raw_reply }
    return dict( verdict, pair_id=pair[ "pair_id" ], material=says_material( verdict ) )


def run_judge( sample, judge, identity, out_path, workers=WORKERS ):
    """
    Judge every sampled pair that the verdict file does not hold yet.

    Requires:
        - sample is a list of pairs; judge answers under identity; out_path names a JSON Lines file

    Ensures:
        - appends one row per new pair, each carrying identity, as soon as it is judged
        - a pair already in the file is not judged again, so an interrupted run resumes
        - returns the number of pairs judged now

    Raises:
        - answer_judge.JudgeHashMismatch when the file holds a row from another judge, before any call
        - whatever a model call raises; the rows already written stay
    """
    held = jsonl_file.read_jsonl( pathlib.Path( out_path ), missing_ok=True )
    for row in held: answer_judge.check_identity( identity, row[ "identity" ] )
    done = { row[ "pair_id" ] for row in held }
    todo = [ pair for pair in sample if pair[ "pair_id" ] not in done ]
    with concurrent.futures.ThreadPoolExecutor( max_workers=workers ) as pool, open( out_path, "a", encoding="utf-8" ) as handle:
        for future in concurrent.futures.as_completed( [ pool.submit( judge_row, judge, pair ) for pair in todo ] ):
            row = dict( future.result(), identity=identity )
            handle.write( json.dumps( row, sort_keys=True ) + "\n" )
            handle.flush()
    return len( todo )


def proportion( successes, trials ):
    """
    Describe a count out of a total with its 95% interval.

    Ensures:
        - returns { successes, trials, rate, lower, upper }; rate, lower and upper are None for no trials
    """
    bounds = harness_report.interval( successes, trials )
    return { "successes": successes, "trials": trials, "rate": successes / trials if trials else None,
             "lower": None if bounds is None else bounds[ 0 ], "upper": None if bounds is None else bounds[ 1 ] }


def weighted_rate( rows, hit ):
    """
    Give a rate with each row weighted by one over its inclusion probability.

    Requires:
        - rows hold inclusion; hit maps a row to a bool

    Ensures:
        - returns None for no rows
    """
    total = sum( 1 / row[ "inclusion" ] for row in rows )
    return sum( 1 / row[ "inclusion" ] for row in rows if hit( row ) ) / total if total else None


def agreement( first, second ):
    """
    Measure how two lists of material calls agree.

    Requires:
        - first and second are equal-length lists of bools

    Ensures:
        - returns { n, kappa, positive, negative }
        - each figure is None for no items, and kappa is None, with a reason, when it is undefined
    """
    if not first: return { "n": 0, "kappa": None, "positive": None, "negative": None, "reason": "no items" }
    cells              = list( zip( first, second ) )
    table              = tuple( cells.count( cell ) for cell in ( ( True, True ), ( True, False ), ( False, True ), ( False, False ) ) )
    kappa              = ledger_agreement.kappa( table )
    positive, negative = ledger_agreement.positive_negative( table )
    result             = { "n": len( first ), "kappa": kappa, "positive": positive, "negative": negative }
    if kappa is None: result[ "reason" ] = "both used one category"
    return result


def arm_name( entry ):
    """
    Name one arm with its model.

    Requires:
        - entry has arm and model
    """
    return f"{entry[ 'arm' ]} ({entry[ 'model' ]})"


def self_reference( sample, rows, key ):
    """
    Split the judge's agreement by whether a forecast refers to an earlier answer.

    Requires:
        - sample rows hold pair_id, response_type and refers_to_earlier (bool)
        - rows are the sample rows that have a label, each also holding human (bool) and judge (bool or None)
        - key is { pair_id: { arm, model } }

    Ensures:
        - returns one { arm, response_type, pairs, share_flagged, flagged, unflagged } per arm and card type sampled
        - pairs and share_flagged count every sampled pair, unresolved ones included
        - flagged and unflagged give the judge's agreement with the label over the labelled pairs, with its
          interval; an unreadable reply counts as disagreement

    Raises:
        - ValueError when a sampled pair has no key
    """
    cells = {}
    for pair in sample:
        if pair[ "pair_id" ] not in key: raise ValueError( f"pair {pair[ 'pair_id' ]} has no key" )
        cells.setdefault( ( arm_name( key[ pair[ "pair_id" ] ] ), pair[ "response_type" ] ), [] ).append( pair )
    out = []
    for ( arm, kind ), held in sorted( cells.items() ):
        ids  = { pair[ "pair_id" ] for pair in held }
        line = { "arm": arm, "response_type": kind, "pairs": len( held ),
                 "share_flagged": sum( 1 for pair in held if pair[ "refers_to_earlier" ] ) / len( held ) }
        for name, flag in ( ( "flagged", True ), ( "unflagged", False ) ):
            side         = [ row for row in rows if row[ "pair_id" ] in ids and row[ "refers_to_earlier" ] is flag ]
            line[ name ] = proportion( sum( 1 for row in side if row[ "judge" ] is row[ "human" ] ), len( side ) )
        out.append( line )
    return out


def arm_bias( rows, key ):
    """
    Split the judge's misses and false alarms by the arm that made each forecast.

    Requires:
        - rows hold pair_id, human (bool) and judge (bool or None); key is { pair_id: { arm, model } }

    Ensures:
        - returns judge_comparison.group_rows' rows, one per ( arm and model, material or not ) that has pairs

    Raises:
        - ValueError when a pair has no key
    """
    results, keys = [], {}
    for row in rows:
        pair_id = row[ "pair_id" ]
        if pair_id not in key: raise ValueError( f"pair {pair_id} has no key" )
        keys[ pair_id ] = f"{arm_name( key[ pair_id ] )} · {'material' if row[ 'human' ] else 'not material'}"
        results.append( { "id": pair_id, "seed_span": ( 0, 0 ) if row[ "human" ] else None, "lists": [ row[ "judge" ] != row[ "human" ] ] } )
    return judge_comparison.group_rows( results, keys, 1, names=sorted( set( keys.values() ) ), names_of=lambda name: [ name ],
                                        wrong_of=lambda result, slot: result[ "lists" ][ slot ] )


def check_labels( labels ):
    """
    Refuse a label whose value is not a boolean or None.

    Requires:
        - labels rows hold pair_id and material_error, and may hold readers

    Ensures:
        - returns None when every material_error and every reader value is True, False or None

    Raises:
        - ValueError naming the pair and the value otherwise, so a word such as "no" is never read as true
    """
    for row in labels:
        for value in [ row[ "material_error" ], *row.get( "readers", {} ).values() ]:
            if value is not None and not isinstance( value, bool ):
                raise ValueError( f"pair {row[ 'pair_id' ]}: a label must be true, false or null, not {value!r}" )


def class_size( rows, floor_unit ):
    """
    Count one truth class in the unit the floor is read in.

    Requires:
        - rows hold notification_id; floor_unit is one of FLOOR_UNITS

    Ensures:
        - returns the number of rows for "pairs", and of distinct cards for "cards"

    Raises:
        - ValueError for any other unit
    """
    if floor_unit not in FLOOR_UNITS: raise ValueError( f"the floor unit must be one of {FLOOR_UNITS}, not {floor_unit!r}" )
    return len( rows ) if floor_unit == "pairs" else len( { row[ "notification_id" ] for row in rows } )


def pass_line( rows, planned, floor_unit ):
    """
    Work out the strata and the two pooled rates over one set of labelled rows.

    Requires:
        - rows hold response_type, notification_id, inclusion, human (bool) and judge (bool or None)
        - planned lists every stratum, "<card type>/error" and "<card type>/correct"; floor_unit is as class_size takes it

    Ensures:
        - returns { strata, scored, material, fine, sensitivity, specificity, passes }
        - a stratum whose class_size is under MIN_PER_CLASS is not scored and its rows are not pooled
        - passes is True only when both classes have a scored row and both rates are at least PASS_FLOOR
    """
    named  = [ ( f"{row[ 'response_type' ]}/{'error' if row[ 'human' ] else 'correct'}", row ) for row in rows ]
    strata = {}
    for name in planned:
        held  = [ row for own, row in named if own == name ]
        cards = len( { row[ "notification_id" ] for row in held } )
        right = proportion( sum( 1 for row in held if row[ "judge" ] is row[ "human" ] ), len( held ) )
        strata[ name ] = dict( right, cards=cards, scored=class_size( held, floor_unit ) >= MIN_PER_CLASS )
    scored      = [ row for own, row in named if strata[ own ][ "scored" ] ]
    material    = [ row for row in scored if row[ "human" ] ]
    fine        = [ row for row in scored if not row[ "human" ] ]
    sensitivity = proportion( sum( 1 for row in material if row[ "judge" ] is True ), len( material ) )
    specificity = proportion( sum( 1 for row in fine if row[ "judge" ] is False ), len( fine ) )
    sensitivity[ "weighted_rate" ] = weighted_rate( material, lambda row: row[ "judge" ] is True )
    specificity[ "weighted_rate" ] = weighted_rate( fine, lambda row: row[ "judge" ] is False )
    passes      = bool( material and fine ) and sensitivity[ "rate" ] >= PASS_FLOOR and specificity[ "rate" ] >= PASS_FLOOR
    return { "strata": strata, "scored": scored, "material": material, "fine": fine,
             "sensitivity": sensitivity, "specificity": specificity, "passes": passes }


def two_rates( rows ):
    """
    Give sensitivity and specificity over one set of labelled rows, whatever their number.

    Requires:
        - rows hold human (bool) and judge (bool or None)

    Ensures:
        - returns { sensitivity, specificity }, each as proportion gives it
        - an unreadable reply is a miss on whichever side the label is
    """
    out = {}
    for name, truth in ( ( "sensitivity", True ), ( "specificity", False ) ):
        side        = [ row for row in rows if row[ "human" ] is truth ]
        out[ name ] = proportion( sum( 1 for row in side if row[ "judge" ] is truth ), len( side ) )
    return out


def meets_line( rows, floor_unit ):
    """
    Say whether one set of labelled rows meets the floor and both rates.

    Requires:
        - rows are as two_rates reads them and hold notification_id; floor_unit is as class_size takes it

    Ensures:
        - returns True only when each class has a class_size of at least MIN_PER_CLASS and each rate is at least PASS_FLOOR
    """
    sized = all( class_size( [ row for row in rows if row[ "human" ] is truth ], floor_unit ) >= MIN_PER_CLASS for truth in ( True, False ) )
    return sized and all( side[ "rate" ] >= PASS_FLOOR for side in two_rates( rows ).values() )


def leave_one_card_out( rows, floor_unit ):
    """
    Recompute both rates with each card left out, as one card's pairs are not independent.

    Requires:
        - rows hold notification_id, human and judge; floor_unit is as class_size takes it

    Ensures:
        - returns { cards, sensitivity, specificity, verdict_changes }
        - each rate is { min, max } over the recomputations that have a pair of that class, None for neither
        - verdict_changes lists the cards whose removal changes meets_line's answer
    """
    full    = meets_line( rows, floor_unit )
    cards   = sorted( { row[ "notification_id" ] for row in rows } )
    without = { card: [ row for row in rows if row[ "notification_id" ] != card ] for card in cards }
    rates   = [ two_rates( held ) for held in without.values() ]
    out     = { "cards": len( cards ), "verdict_changes": [ card for card, held in without.items() if meets_line( held, floor_unit ) != full ] }
    for name in ( "sensitivity", "specificity" ):
        seen        = [ entry[ name ][ "rate" ] for entry in rates if entry[ name ][ "rate" ] is not None ]
        out[ name ] = { "min": min( seen, default=None ), "max": max( seen, default=None ) }
    return out


def type_block( kind, sampled, rows, floor_unit ):
    """
    Report one card type, or one stance of yes/no/neither, on its own pairs.

    Requires:
        - sampled are its sample rows, holding inclusion; rows are those with a label, also holding human and judge
        - floor_unit is as class_size takes it

    Ensures:
        - returns pairs, unresolved, design, confusion, sensitivity, specificity, class_pairs, cards,
          leave_one_card_out and verdict
        - confusion counts the judge's call (material, not_material, unreadable) under each true class
        - each rate carries its interval and an inverse-inclusion weighted rate
        - class_pairs counts the pairs in each true class and cards the distinct cards, whichever the floor reads
        - design is "census" when every sampled pair had inclusion 1, else "sample"; a census of a type in
          CENSUS_NOTES also holds that note
        - verdict is "validated" only when meets_line holds, else "judge not validated"
    """
    classes = { "material": [ row for row in rows if row[ "human" ] ], "not_material": [ row for row in rows if not row[ "human" ] ] }
    rates   = two_rates( rows )
    rates[ "sensitivity" ][ "weighted_rate" ] = weighted_rate( classes[ "material" ], lambda row: row[ "judge" ] is True )
    rates[ "specificity" ][ "weighted_rate" ] = weighted_rate( classes[ "not_material" ], lambda row: row[ "judge" ] is False )
    census  = bool( sampled ) and all( row[ "inclusion" ] == 1 for row in sampled )
    calls   = ( ( "material", True ), ( "not_material", False ), ( "unreadable", None ) )
    block   = {
        "pairs"              : len( sampled ),
        "unresolved"         : len( sampled ) - len( rows ),
        "design"             : "census" if census else "sample",
        "confusion"          : { truth: { name: sum( 1 for row in held if row[ "judge" ] is call ) for name, call in calls } for truth, held in classes.items() },
        "class_pairs"        : { truth: len( held ) for truth, held in classes.items() },
        "cards"              : { truth: len( { row[ "notification_id" ] for row in held } ) for truth, held in classes.items() },
        "leave_one_card_out" : leave_one_card_out( rows, floor_unit ),
        "verdict"            : "validated" if meets_line( rows, floor_unit ) else "judge not validated",
        **rates,
    }
    if census and kind in CENSUS_NOTES: block[ "note" ] = f"{len( sampled )}-pair {CENSUS_NOTES[ kind ]}"
    return block


def type_blocks( sample, rows, floor_unit ):
    """
    Split the pairs into the units adoption is decided on.

    Requires:
        - sample rows hold pair_id, response_type and inclusion, and stance when yes/no
        - rows are the sample rows that have a label, each also holding human and judge
        - floor_unit is as class_size takes it

    Ensures:
        - returns { name: type_block }; a name is the card type, and for yes/no/neither "yes_no (<stance>)"
        - a sample with a yes/no pair lists all three stances, those with no pair included

    Raises:
        - KeyError when a yes/no pair has no stance
        - ValueError when a yes/no pair's stance is not yes, no or neither
    """
    def unit( pair ):
        """Name the unit one pair belongs to."""
        if pair[ "response_type" ] != "yes_no": return ( pair[ "response_type" ], pair[ "response_type" ] )
        if pair[ "stance" ] not in STANCES: raise ValueError( f"pair {pair[ 'pair_id' ]}: unknown stance {pair[ 'stance' ]!r}" )
        return ( "yes_no", f"yes_no ({pair[ 'stance' ]})" )

    names = { unit( pair ) for pair in sample }
    if any( kind == "yes_no" for kind, _ in names ): names |= { ( "yes_no", f"yes_no ({stance})" ) for stance in STANCES }
    return { name: type_block( kind, [ p for p in sample if unit( p )[ 1 ] == name ], [ r for r in rows if unit( r )[ 1 ] == name ], floor_unit )
             for kind, name in sorted( names ) }


def reader_agreement( pair_ids, labelled ):
    """
    Measure each pair of readers against each other over every sampled pair both labelled.

    Requires:
        - labelled is { pair_id: label row }; a row may hold readers, a { name: True, False or None } map

    Ensures:
        - returns { "<first> / <second>": agreement }, the names in order, unresolved pairs included
    """
    maps  = [ { name: value for name, value in labelled[ pair_id ].get( "readers", {} ).items() if value is not None } for pair_id in pair_ids ]
    names = sorted( { name for held in maps for name in held } )
    out   = {}
    for i, first in enumerate( names ):
        for second in names[ i + 1: ]:
            both = [ held for held in maps if first in held and second in held ]
            out[ f"{first} / {second}" ] = agreement( [ held[ first ] for held in both ], [ held[ second ] for held in both ] )
    return out


def build_report( sample, verdicts, labels, key, recorded, current, floor_unit, adopt ):
    """
    Report the judge against the human labels and the pass line.

    Requires:
        - sample rows come from draw.draw_sample
        - verdicts rows come from run_judge; labels rows hold pair_id and material_error (True, False, or None
          for unresolved), and may hold readers, a { reader name: True, False or None } map
        - key is { pair_id: { arm, model } }; recorded and current are judge identities
        - floor_unit is "pairs" or "cards", and is recorded in the report
        - adopt lists what is being adopted, each a card type or "yes_no:<stance>"

    Ensures:
        - an unresolved pair is left out of the pass line and counted; unresolved_bounds gives the line again with
          every unresolved pair counted as an error, as correct, as the opposite of the judge's call (worst) and
          as the judge's call (best). An unreadable reply counts against the judge in the worst case.
          Each fill gives the pooled figures and pooled_passes, and under types each unit's two rates and verdict
        - strata are card type by true class; each gives the judge's agreement with the label and its interval
        - a stratum under MIN_PER_CLASS in floor_unit is named in unscored_strata and not scored
        - types is type_blocks' answer, and card_types gives each of its verdicts: adoption is read there
        - patterns gives the same agreement by how the two texts differ, over every resolved pair
        - sensitivity and specificity pool the scored strata; each carries its Clopper-Pearson interval and an
          inverse-inclusion weighted rate
        - pooled_passes is True only when both classes have a scored stratum and both pooled rates are at least
          PASS_FLOOR; being pooled across types, it is a secondary figure and adopts nothing
        - adopt is recorded; passes is True only when every unit it names reads "validated" in card_types, which
          still lists every type and stance
        - judge_against_human covers the scored pairs; human_against_human covers each pair of readers on every
          sampled pair both labelled
        - self_reference is self_reference's rows over the sample and every resolved pair

    Raises:
        - answer_judge.JudgeHashMismatch when the current judge or any verdict row differs from the recorded one
        - ValueError when a sampled pair has no verdict, no label line or no key, a label value is not a boolean or None, the floor unit is
          unknown, adopt is empty, or it names a unit the sample does not have
    """
    answer_judge.check_identity( recorded, current )
    for row in verdicts: answer_judge.check_identity( recorded, row[ "identity" ] )
    check_labels( labels )
    judged   = { row[ "pair_id" ]: row for row in verdicts }
    labelled = { row[ "pair_id" ]: row for row in labels }
    rows, open_rows = [], []
    for pair in sample:
        pair_id = pair[ "pair_id" ]
        if pair_id not in judged:   raise ValueError( f"pair {pair_id} has no verdict" )
        if pair_id not in labelled: raise ValueError( f"pair {pair_id} has no label" )
        human = labelled[ pair_id ][ "material_error" ]
        row   = dict( pair, human=human, judge=judged[ pair_id ][ "material" ] )
        ( open_rows if human is None else rows ).append( row )

    planned     = sorted( { f"{pair[ 'response_type' ]}/{truth}" for pair in sample for truth in ( "error", "correct" ) } )
    line        = pass_line( rows, planned, floor_unit )
    strata, scored, material, fine = line[ "strata" ], line[ "scored" ], line[ "material" ], line[ "fine" ]
    patterns = {}
    for name in sorted( { row[ "pattern" ] for row in rows } ):
        held = [ row for row in rows if row[ "pattern" ] == name ]
        patterns[ name ] = proportion( sum( 1 for row in held if row[ "judge" ] is row[ "human" ] ), len( held ) )

    answered = [ row for row in scored if row[ "judge" ] is not None ]
    bounds   = {}
    fills    = ( ( "unresolved_as_error", lambda call: True ), ( "unresolved_as_correct", lambda call: False ),
                 ( "worst", lambda call: call is not True ), ( "best", lambda call: call is True ) )
    for name, fill in fills:
        settled = rows + [ dict( row, human=fill( row[ "judge" ] ) ) for row in open_rows ]
        filled  = pass_line( settled, planned, floor_unit )
        bounds[ name ] = {
            "sensitivity"   : filled[ "sensitivity" ],
            "specificity"   : filled[ "specificity" ],
            "pooled_passes" : filled[ "passes" ],
            "types"         : { unit: { field: block[ field ] for field in ( "sensitivity", "specificity", "verdict" ) }
                                for unit, block in type_blocks( sample, settled, floor_unit ).items() },
        }

    settings = { json.dumps( row[ "request_settings" ], sort_keys=True ) for row in verdicts if row.get( "request_settings" ) is not None }
    sensitivity, specificity, passes = line[ "sensitivity" ], line[ "specificity" ], line[ "passes" ]
    types = type_blocks( sample, rows, floor_unit )
    if not adopt: raise ValueError( "name what is being adopted: a card type, or yes_no:<stance>" )
    named   = [ "{} ({})".format( *name.split( ":", 1 ) ) if ":" in name else name for name in adopt ]
    unknown = [ name for name, unit in zip( adopt, named ) if unit not in types ]
    if unknown: raise ValueError( f"cannot adopt {unknown}: this sample has {sorted( types )}" )
    return {
        "identity"            : recorded,
        "request_settings"    : [ json.loads( text ) for text in sorted( settings ) ],
        "pass_floor"          : PASS_FLOOR,
        "min_per_class"       : MIN_PER_CLASS,
        "floor_unit"          : floor_unit,
        "pairs"               : len( sample ),
        "unresolved"          : len( open_rows ),
        "unresolved_bounds"   : bounds,
        "unreadable"          : sum( 1 for row in rows if row[ "judge" ] is None ),
        "strata"              : strata,
        "unscored_strata"     : [ name for name in planned if not strata[ name ][ "scored" ] ],
        "card_types"          : { name: block[ "verdict" ] for name, block in types.items() },
        "types"               : types,
        "patterns"            : patterns,
        "class_counts"        : { "material": len( material ), "not_material": len( fine ) },
        "sensitivity"         : sensitivity,
        "specificity"         : specificity,
        "judge_against_human" : agreement( [ row[ "judge" ] for row in answered ], [ row[ "human" ] for row in answered ] ),
        "human_against_human" : reader_agreement( [ pair[ "pair_id" ] for pair in sample ], labelled ),
        "arm_bias"            : arm_bias( scored, key ),
        "self_reference"      : self_reference( sample, rows, key ),
        "pooled_passes"       : passes,
        "adopt"               : list( adopt ),
        "passes"              : all( types[ unit ][ "verdict" ] == "validated" for unit in named ),
    }


def condition_fields( condition, where ):
    """
    Read one condition of a reference row as a dict, in either of its two written shapes.

    Requires:
        - where names the file and pair, for the error

    Ensures:
        - a dict is returned unchanged
        - a string written <atom> [<source>: "<span>"] returns { atom, source, span }, each exactly as written
    Raises:
        - LabellingError BAD_LABEL for a string of any other shape, or a value that is neither a dict nor a string
    """
    if isinstance( condition, dict ): return condition
    found = CONDITION_TEXT.fullmatch( condition ) if isinstance( condition, str ) else None
    if found is None: raise er.LabellingError( er.BAD_LABEL, f"{where}: a condition is neither {{ atom, span }} nor text written <atom> [<source>: \"<span>\"]" )
    return found.groupdict()


def atom_figures( pair_ids, files ):
    """
    Measure how two readers agree on the conditions they named.

    Requires:
        - files is { reader name: path }; each file has one JSON line per pair: pair_id and conditions, a list
          of { atom, span }, the atom in the reader's words and the span quoted from the answer, or of text
          written <atom> [<source>: "<span>"], read by condition_fields

    Ensures:
        - returns { note, reference, other, atom, span }: the first name in order is the reference, and note is ATOM_NOTE
        - atom compares the readers' own wording and span the quoted words, each ignoring case, repeated space
          and punctuation at either end; each holds atom_agreement's counts, precision and recall
        - no text of a condition is returned, and nothing here is a pass line

    Raises:
        - ValueError unless there are two readers, each holding every pair id once and no other, with both fields
        - LabellingError BAD_LABEL as atom_agreement raises it, for a blank atom or span, and as condition_fields
          raises it, for a condition of neither shape
    """
    if len( files ) != 2: raise ValueError( "atom agreement needs two readers' reference files" )
    names, held = sorted( files ), {}
    for name in names:
        rows  = jsonl_file.read_jsonl( pathlib.Path( files[ name ] ) )
        by_id = { row[ "pair_id" ]: row for row in rows }
        if len( by_id ) != len( rows ) or set( by_id ) != set( pair_ids ): raise ValueError( f"{files[ name ]}: needs each sampled pair once and no other" )
        held[ name ] = by_id
    out = { "note": ATOM_NOTE, "reference": names[ 0 ], "other": names[ 1 ] }
    for field in ATOM_FIELDS:
        try:
            sides = [ { pair_id: [ " ".join( condition_fields( c, f"{files[ name ]} pair {pair_id}" )[ field ].lower().split() ).strip( " .,;:\"'" )
                                   for c in held[ name ][ pair_id ][ "conditions" ] ]
                        for pair_id in pair_ids } for name in names ]
        except KeyError as error:
            raise ValueError( f"a reference row lacks the field {error}" ) from error
        out[ field ] = { key: value for key, value in atom_agreement( *sides ).items() if key not in ( "only_reference", "only_other" ) }
    return out


def main( argv=None, make_judge=answer_judge.make_judge, make_split_judge=answer_tagger.make_split_judge ):
    """
    Judge a drawn sample ( run ) or report it ( report ) from the command line.

    Ensures:
        - --split judges with answer_tagger's split judge in --split-mode and records its identity; without it, answer_judge alone
        - run records the identity, judges what is missing, and returns 0
        - report writes the report file with the sha256 of each input, prints it, and returns 0 only when every
          unit named by --adopt is validated, else EXIT_FAILED
        - the report holds atom_agreement from the two --references files, or None when none is given
        - a missing --adopt, an unknown unit, a hash mismatch, a bad reference file or a missing row returns
          EXIT_REFUSED and writes no report
    """
    parser = argparse.ArgumentParser( description="Validate the answer judge." )
    parser.add_argument( "step", choices=( "run", "report" ) )
    parser.add_argument( "--folder", required=True, help="holds sample.jsonl, the identity, the verdicts and the report" )
    parser.add_argument( "--model", help="default: the configured judge model" )
    parser.add_argument( "--workers", type=int, default=WORKERS )
    parser.add_argument( "--split", action="store_true", help="tag a bare yes first and apply the rule in code (answer_tagger)" )
    parser.add_argument( "--split-mode", choices=answer_tagger.MODES, default=answer_tagger.DEFAULT_MODE, help="with --split: hybrid (default) or the full split" )
    parser.add_argument( "--cards", help="run only: cards.jsonl, to write asked into a sample drawn without it" )
    parser.add_argument( "--labels" )
    parser.add_argument( "--key" )
    parser.add_argument( "--floor-unit", choices=FLOOR_UNITS, help="what the 30-per-class floor counts; report needs it" )
    parser.add_argument( "--adopt", action="append", metavar="TYPE[:STANCE]", help="a unit being adopted, repeatable; report needs it" )
    parser.add_argument( "--references", action="append", default=[], metavar="NAME=PATH", help="one reader's references.jsonl; give two" )
    args   = parser.parse_args( argv )
    folder = pathlib.Path( args.folder )
    sample = jsonl_file.read_jsonl( folder / "sample.jsonl" )
    try:
        current = answer_tagger.split_identity( args.model, mode=args.split_mode ) if args.split else answer_judge.judge_identity( args.model )
        if args.step == "run":
            if args.cards: sample = draw.with_asked( sample, draw.card_rows( args.cards, sorted( { row[ "notification_id" ] for row in sample } ) ) )
            identity = record_identity( folder, current )
            judge    = make_split_judge( args.model, expected_identity=identity, mode=args.split_mode ) if args.split else make_judge( args.model, expected_identity=identity )
            print( f"judged {run_judge( sample, judge, identity, folder / 'verdicts.jsonl', args.workers )} pairs" )
            return 0
        if None in ( args.labels, args.key, args.floor_unit, args.adopt ): raise ValueError( "report needs --labels, --key, --floor-unit and --adopt" )
        report = build_report( sample, jsonl_file.read_jsonl( folder / "verdicts.jsonl" ), jsonl_file.read_jsonl( pathlib.Path( args.labels ) ),
                               json.loads( pathlib.Path( args.key ).read_text( encoding="utf-8" ) ), read_identity( folder ), current, args.floor_unit, args.adopt )
        files  = dict( item.split( "=", 1 ) for item in args.references )
        if len( files ) != len( args.references ): raise ValueError( "a reader is named twice in --references" )
        report[ "atom_agreement" ] = atom_figures( [ row[ "pair_id" ] for row in sample ], files ) if files else None
    except ( answer_judge.JudgeHashMismatch, er.LabellingError, ValueError ) as error:
        print( error, file=sys.stderr )
        return EXIT_REFUSED
    report[ "inputs" ] = { name: file_sha256( str( path ) ) for name, path in
                           ( ( "sample", folder / "sample.jsonl" ), ( "verdicts", folder / "verdicts.jsonl" ), ( "labels", args.labels ), ( "key", args.key ) ) }
    report[ "inputs" ].update( { f"references {name}": file_sha256( path ) for name, path in files.items() } )
    write_json_atomic( str( folder / "report.json" ), report, indent=2, trailing_newline=True, sort_keys=True )
    print( json.dumps( report, indent=2, sort_keys=True ) )
    return 0 if report[ "passes" ] else EXIT_FAILED


if __name__ == "__main__":
    sys.exit( main() )
