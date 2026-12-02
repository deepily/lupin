"""
Check the split judge's tags: the tagger sanity pairs, and counts of its runs.

pairs: each pair of a tagger set names the tags expected on its matching and its altered side. The
split judge tags both sides once, and the set passes when every side carries its expected adds and
changes_work. One run is allowed per judge identity and set, as in flips.

report: counts only, over the verdict files of scoring run --split on one sample. It counts routes,
right forecasts passed and wrong ones caught. It counts tag 1 against a blind reference, on all its
items and again without the excluded ones. It counts tag 2 against the settled labels, and the
calls that differ between runs.
"""

import argparse
import collections
import json
import pathlib
import sys

from cosa.agents.prediction_engine import answer_judge, answer_tagger
from cosa.research.judge_validation import flips, scoring
from cosa.utils import jsonl_file
from cosa.utils.file_hash import file_sha256

TAG_FIELDS   = ( "adds", "changes_work" )
SIDES        = ( "matching", "altered" )
EXIT_FAILED  = 1
EXIT_REFUSED = 2


def read_tag_pairs( path ):
    """
    Read and check one tagger sanity set.

    Requires:
        - path names a JSON file { "pairs": [ ... ] }; each pair has id, kind, message, stance, actual_text,
          matching_text, altered_text, expected_matching and expected_altered, and may have abstract

    Ensures:
        - returns the pairs, each with asked written by flips._asked_of
        - every expected value names adds and changes_work, from the split judge's tag sets

    Raises:
        - ValueError for a missing field, a repeated id or an expected value outside the tag sets
    """
    pairs = json.loads( pathlib.Path( path ).read_text( encoding="utf-8" ) )[ "pairs" ]
    for pair in pairs:
        for field in ( "id", "kind", "message", "stance", "actual_text", "matching_text", "altered_text" ):
            if not isinstance( pair.get( field ), str ): raise ValueError( f"pair {pair.get( 'id' )}: {field} is missing" )
        for side in SIDES:
            want = pair.get( f"expected_{side}" )
            if not isinstance( want, dict ) or set( want ) != set( TAG_FIELDS ) or want[ "adds" ] not in answer_tagger.ADDS \
               or want[ "changes_work" ] not in answer_tagger.CHANGES_WORK + ( None, ):
                raise ValueError( f"pair {pair[ 'id' ]}: expected_{side} must name adds and changes_work from the tag sets" )
    if len( { pair[ "id" ] for pair in pairs } ) != len( pairs ): raise ValueError( "a pair id appears more than once" )
    return [ dict( pair, asked=flips._asked_of( pair ) ) for pair in pairs ]


def run_tag_pair( judge, pair ):
    """
    Tag both sides of one pair, once each.

    Requires:
        - judge is as answer_tagger.make_split_judge builds it; pair is one row of read_tag_pairs

    Ensures:
        - returns { id, kind, matching, altered, passed, error }; each side is { adds, changes_work, route }
        - passed is True only when both sides carry their expected tags
        - an unreadable reply does not pass, and error holds its reason
    """
    row = { "id": pair[ "id" ], "kind": pair[ "kind" ], "matching": None, "altered": None, "passed": False, "error": None }
    try:
        for side in SIDES:
            verdict     = judge( pair[ f"{side}_text" ], pair[ "actual_text" ], pair[ "asked" ], stance=pair[ "stance" ] )
            row[ side ] = { "adds": verdict[ "adds" ], "changes_work": verdict[ "changes_work" ], "route": verdict[ "route" ] }
    except answer_judge.JudgeReplyError as error:
        row[ "error" ] = str( error )
        return row
    row[ "passed" ] = all( { field: row[ side ][ field ] for field in TAG_FIELDS } == pair[ f"expected_{side}" ] for side in SIDES )
    return row


def run_tag_set( set_path, folder, judge, identity ):
    """
    Run the whole tagger set once and write its result.

    Ensures:
        - returns { identity, set_sha256, total, passed_pairs, passed, pairs }; passed is True only when every pair passed
        - the result file, named as flips names it, is opened before the first call, so a second run is refused

    Raises:
        - FileExistsError when this identity has already run this set
        - ValueError as read_tag_pairs raises it
        - whatever a model call raises: the claimed file is then removed
    """
    pairs      = read_tag_pairs( set_path )
    set_sha256 = file_sha256( str( set_path ) )
    named      = flips.result_path( folder, identity, set_sha256 )
    path       = named.with_name( "tagger-" + named.name )
    path.parent.mkdir( parents=True, exist_ok=True )
    handle     = open( path, "x", encoding="utf-8" )
    try:
        rows   = [ run_tag_pair( judge, pair ) for pair in pairs ]
        result = { "identity": identity, "set_sha256": set_sha256, "total": len( rows ),
                   "passed_pairs": sum( 1 for row in rows if row[ "passed" ] ), "passed": all( row[ "passed" ] for row in rows ), "pairs": rows }
        json.dump( result, handle, indent=2, sort_keys=True )
    except BaseException:
        handle.close()
        path.unlink()
        raise
    handle.close()
    return result


def tag1_counts( verdicts, reference, exclude ):
    """
    Count tag 1 of one run against the blind reference.

    Requires:
        - verdicts maps pair_id to a verdict row; reference maps pair_id to its adds; exclude is a set of pair ids

    Ensures:
        - returns { n, agree, confusion }, over reference items not in exclude
        - a reference item with no tag in the run (not routed to the tagger, unreadable or absent) counts under "untagged"
        - confusion keys read "<reference> -> <run>"
    """
    items     = [ pair_id for pair_id in sorted( reference ) if pair_id not in exclude ]
    got       = { pair_id: ( verdicts[ pair_id ].get( "adds" ) if pair_id in verdicts else None ) or "untagged" for pair_id in items }
    confusion = collections.Counter( f"{reference[ pair_id ]} -> {got[ pair_id ]}" for pair_id in items )
    return { "n": len( items ), "agree": sum( 1 for pair_id in items if got[ pair_id ] == reference[ pair_id ] ), "confusion": dict( sorted( confusion.items() ) ) }


def run_counts( verdicts, labels, reference, exclude ):
    """
    Count one run.

    Requires:
        - verdicts maps pair_id to a verdict row; labels maps pair_id to material_error (True, False or None)

    Ensures:
        - returns routes, adds, right_passed and wrong_caught as [ count, of ], unreadable, tag1 on all reference
          items and tag1 without the excluded ones, and tag2
        - tag2 counts the reference items tagged condition in both the reference and the run whose label is True or
          False; it agrees when changes_work yes matches a label of True
    """
    fine, wrong = [ p for p, label in labels.items() if label is False ], [ p for p, label in labels.items() if label is True ]
    call        = lambda pair_id: verdicts[ pair_id ][ "material" ] if pair_id in verdicts else None
    tag2_items  = [ p for p in sorted( reference ) if reference[ p ] == "condition" and p in verdicts and verdicts[ p ].get( "adds" ) == "condition" and labels.get( p ) is not None ]
    return {
        "routes"         : dict( sorted( collections.Counter( row.get( "route", "unreadable" ) for row in verdicts.values() ).items() ) ),
        "adds"           : dict( sorted( collections.Counter( str( row.get( "adds" ) ) for row in verdicts.values() ).items() ) ),
        "right_passed"   : [ sum( 1 for p in fine if call( p ) is False ), len( fine ) ],
        "wrong_caught"   : [ sum( 1 for p in wrong if call( p ) is True ), len( wrong ) ],
        "unreadable"     : sum( 1 for row in verdicts.values() if row[ "material" ] is None ),
        "tag1_all"       : tag1_counts( verdicts, reference, set() ),
        "tag1_without"   : tag1_counts( verdicts, reference, exclude ),
        "tag2"           : { "n": len( tag2_items ), "agree": sum( 1 for p in tag2_items if ( verdicts[ p ][ "changes_work" ] == "yes" ) == labels[ p ] ) },
    }


def build_tag_report( runs, labels, reference, exclude ):
    """
    Count every run and the calls that differ between runs.

    Requires:
        - runs is a list of { pair_id: verdict row }, one per run, at least one

    Ensures:
        - returns { runs, differ, exclude }; runs holds run_counts per run, in the order given
        - differ counts, over the pairs every run holds, those whose material call, adds or changes_work is not the same in all runs
    """
    shared = set.intersection( *[ set( run ) for run in runs ] )
    differ = { field: sum( 1 for p in shared if len( { json.dumps( run[ p ].get( field ) ) for run in runs } ) > 1 ) for field in ( "material", "adds", "changes_work" ) }
    return { "runs": [ run_counts( run, labels, reference, exclude ) for run in runs ], "differ": dict( differ, of=len( shared ) ), "exclude": sorted( exclude ) }


def main( argv=None, make_split_judge=answer_tagger.make_split_judge ):
    """
    Run the tagger pairs ( pairs ) or count split-judge runs ( report ) from the command line.

    Ensures:
        - pairs records the split identity in the folder, runs the set once, prints the counts and the misses,
          and returns 0 when every pair passed, EXIT_FAILED when one did not, EXIT_REFUSED when refused
        - report prints the counts as JSON and returns 0; a verdict file under another identity than the first
          returns EXIT_REFUSED
    """
    parser = argparse.ArgumentParser( description="Check the split judge's tags." )
    parser.add_argument( "step", choices=( "pairs", "report" ) )
    parser.add_argument( "--pairs", help="pairs: the tagger set" )
    parser.add_argument( "--folder", help="pairs: the validation folder" )
    parser.add_argument( "--model", help="pairs: default the configured judge model" )
    parser.add_argument( "--verdicts", action="append", default=[], help="report: one run's verdicts.jsonl; repeatable" )
    parser.add_argument( "--labels", help="report: labels-final.jsonl" )
    parser.add_argument( "--reference", help="report: the blind tag 1 reference, JSON Lines of pair_id and adds" )
    parser.add_argument( "--exclude", action="append", default=[], help="report: a reference pair id to leave out of tag1_without; repeatable" )
    args = parser.parse_args( argv )
    try:
        if args.step == "pairs":
            if None in ( args.pairs, args.folder ): raise ValueError( "pairs needs --pairs and --folder" )
            identity = scoring.record_identity( args.folder, answer_tagger.split_identity( args.model ) )
            result   = run_tag_set( args.pairs, args.folder, make_split_judge( args.model, expected_identity=identity ), identity )
            print( f"passed {result[ 'passed_pairs' ]} of {result[ 'total' ]}; missed: {[ row[ 'id' ] for row in result[ 'pairs' ] if not row[ 'passed' ] ]}" )
            return 0 if result[ "passed" ] else EXIT_FAILED
        if not args.verdicts or None in ( args.labels, args.reference ): raise ValueError( "report needs --verdicts, --labels and --reference" )
        runs = [ { row[ "pair_id" ]: row for row in jsonl_file.read_jsonl( pathlib.Path( path ) ) } for path in args.verdicts ]
        first = next( iter( runs[ 0 ].values() ) )[ "identity" ]
        for run in runs:
            for row in run.values(): answer_judge.check_identity( first, row[ "identity" ] )
        labels    = { row[ "pair_id" ]: row[ "material_error" ] for row in jsonl_file.read_jsonl( pathlib.Path( args.labels ) ) }
        reference = { row[ "pair_id" ]: row[ "adds" ] for row in jsonl_file.read_jsonl( pathlib.Path( args.reference ) ) }
    except ( answer_judge.JudgeHashMismatch, ValueError, FileExistsError ) as error:
        print( error, file=sys.stderr )
        return EXIT_REFUSED
    print( json.dumps( build_tag_report( runs, labels, reference, set( args.exclude ) ), indent=2, sort_keys=True ) )
    return 0


if __name__ == "__main__":
    sys.exit( main() )
