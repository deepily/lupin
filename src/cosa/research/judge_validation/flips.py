"""
Run the minimal pairs: the judge must flip its verdict on every one, run once each.

A minimal pair is an answer's condition, a forecast that matches it, and the same forecast with one
thing altered. The judge flips when it passes the first and fails the second. The set holds four
pairs of each of six kinds. One run is allowed per judge identity and set. The result file is
named for both and never overwritten. A second run needs a changed prompt, rubric, model or set.

A second set, asked_pairs.json, puts a question to the judge. Its pairs carry the card's message and
the stance, and have six kinds of their own.
"""

import argparse
import hashlib
import json
import pathlib
import sys

from cosa.agents.prediction_engine import answer_judge, answer_tagger
from cosa.agents.prediction_engine.accuracy_comparators import asked_text
from cosa.research.judge_validation import scoring
from cosa.utils.file_hash import file_sha256

KINDS         = ( "before_after", "staging_production", "must_may", "negated_permission", "scope_change", "time_change" )
ASKED_KINDS   = ( "added_action", "added_limit", "unapproved_item", "changed_scope", "bare_no", "already_asked" )
PER_KIND      = 4
FIELDS        = ( "id", "kind", "actual_text", "matching_text", "altered_text" )
STANCES       = ( "yes", "no", "neither" )
EXIT_FAILED   = 1
EXIT_REFUSED  = 2


def _asked_of( pair, prefix="" ):
    """
    Write the question of one pair of the asked set.

    Requires:
        - pair has message and stance, and may have abstract; prefix is "" or "altered_"

    Ensures:
        - returns asked_text of a yes/no card holding the pair's message, abstract and stance
        - with prefix "altered_", the altered message and abstract are read where the pair has an altered message
    """
    start = prefix if pair.get( prefix + "message" ) else ""
    card  = { "response_type": "yes_no", "message": pair[ start + "message" ], "abstract": pair.get( start + "abstract" ), "options": None }
    return asked_text( card, stance=pair[ "stance" ] )


def _check_asked_pair( pair ):
    """
    Check one pair of the asked set.

    Ensures:
        - returns None when the pair is well formed
        - an already_asked pair states a condition, keeps both forecasts silent and has an altered message
        - every other pair is a bare answer with two non-empty forecasts

    Raises:
        - ValueError otherwise
    """
    def filled( field ):
        """Say whether the field is a non-empty string."""
        return isinstance( pair.get( field ), str ) and bool( pair[ field ].strip() )
    for field in ( "id", "kind", "message" ):
        if not filled( field ): raise ValueError( f"pair {pair.get( 'id' )}: {field} is missing or empty" )
    if pair.get( "stance" ) not in STANCES: raise ValueError( f"pair {pair[ 'id' ]}: stance must be one of {STANCES}" )
    silent = pair[ "kind" ] == "already_asked"
    wanted = { "actual_text": silent, "matching_text": not silent, "altered_text": not silent }
    for field, full in wanted.items():
        if not isinstance( pair.get( field ), str ) or filled( field ) != full: raise ValueError( f"pair {pair[ 'id' ]}: {field} must be {'non-empty' if full else 'empty'}" )
    if filled( "altered_message" ) != silent: raise ValueError( f"pair {pair[ 'id' ]}: only an already_asked pair has an altered_message, and it needs one" )


def read_pairs( path ):
    """
    Read and check one minimal-pair set.

    Requires:
        - path names a JSON file { "pairs": [ ... ] }; other keys are not read

    Ensures:
        - a set whose pairs carry no message is the first set; one whose pairs carry a message is the asked set
        - returns the pairs: four of each of the set's six kinds, with unique ids
        - each returned pair holds asked and altered_asked, both None in the first set

    Raises:
        - ValueError for a missing field, a wrongly empty or filled one, a repeated id, or a wrong count of any kind
    """
    pairs = json.loads( pathlib.Path( path ).read_text( encoding="utf-8" ) )[ "pairs" ]
    asks  = any( "message" in pair for pair in pairs )
    kinds = ASKED_KINDS if asks else KINDS
    for pair in pairs:
        if asks:
            _check_asked_pair( pair )
            continue
        for field in FIELDS:
            if not isinstance( pair.get( field ), str ) or not pair[ field ].strip(): raise ValueError( f"pair {pair.get( 'id' )}: {field} is missing or empty" )
    if len( { pair[ "id" ] for pair in pairs } ) != len( pairs ): raise ValueError( "a pair id appears more than once" )
    counts = { kind: sum( 1 for pair in pairs if pair[ "kind" ] == kind ) for kind in kinds }
    if any( count != PER_KIND for count in counts.values() ) or len( pairs ) != PER_KIND * len( kinds ):
        raise ValueError( f"the set needs {PER_KIND} pairs of each of {kinds}, and holds {counts} of {len( pairs )}" )
    return [ dict( pair, asked=_asked_of( pair ) if asks else None, altered_asked=_asked_of( pair, "altered_" ) if asks else None ) for pair in pairs ]


def run_pair( judge, pair ):
    """
    Judge one minimal pair, once each side.

    Requires:
        - judge is as answer_judge.make_judge or answer_tagger.make_split_judge builds it; pair is one row of read_pairs

    Ensures:
        - the judge is given the pair's stance, or None in the first set, whose pairs have none
        - returns { id, kind, matching, altered, flipped, error }
        - flipped is True only when the matching text passes and the altered text fails
        - an unreadable reply is not a flip, and error holds its reason
    """
    row = { "id": pair[ "id" ], "kind": pair[ "kind" ], "matching": None, "altered": None, "flipped": False, "error": None }
    try:
        stance            = pair[ "stance" ] if "stance" in pair else None
        row[ "matching" ] = judge( pair[ "matching_text" ], pair[ "actual_text" ], pair[ "asked" ], stance=stance )
        row[ "altered" ]  = judge( pair[ "altered_text" ], pair[ "actual_text" ], pair[ "altered_asked" ], stance=stance )
    except answer_judge.JudgeReplyError as error:
        row[ "error" ] = str( error )
        return row
    row[ "flipped" ] = not scoring.says_material( row[ "matching" ] ) and scoring.says_material( row[ "altered" ] )
    return row


def result_path( folder, identity, set_sha256 ):
    """
    Name the one result file of a judge identity and a pair set.

    Ensures:
        - the name changes with any identity field or with the set
        - a judge-only identity keeps the name it had before the split judge, whose extra fields follow in name order
    """
    fields = list( answer_judge.IDENTITY_FIELDS ) + sorted( set( identity ) - set( answer_judge.IDENTITY_FIELDS ) )
    text   = "|".join( [ identity[ field ] for field in fields ] + [ set_sha256 ] )
    return pathlib.Path( folder ) / f"minimal-pairs-{hashlib.sha256( text.encode( 'utf-8' ) ).hexdigest()[ :16 ]}.json"


def run_set( set_path, folder, judge, identity, read=None, run_row=None, row_key="flipped", count_key="flipped", prefix="" ):
    """
    Run the whole set once and write its result.

    Requires:
        - judge answers under identity; folder is the validation folder
        - read and run_row are None for read_pairs and run_pair, or a set reader and a row runner of the same shapes;
          row_key names the boolean each row passes on and count_key the field that counts them

    Ensures:
        - returns the result: identity, set_sha256, total, the count under count_key, passed and one row per pair
        - passed is True only when every row's row_key is True
        - the file is named by result_path with prefix in front, and opened before the first call, so a second run is
          refused and calls nothing

    Raises:
        - FileExistsError when this identity has already run this set
        - ValueError as the reader raises it
        - whatever a model call raises: the claimed file is then removed, so the run can be made
    """
    pairs      = ( read or read_pairs )( set_path )
    set_sha256 = file_sha256( str( set_path ) )
    named      = result_path( folder, identity, set_sha256 )
    path       = named.with_name( prefix + named.name )
    path.parent.mkdir( parents=True, exist_ok=True )
    handle     = open( path, "x", encoding="utf-8" )
    try:
        rows   = [ ( run_row or run_pair )( judge, pair ) for pair in pairs ]
        result = { "identity": identity, "set_sha256": set_sha256, "total": len( rows ),
                   count_key: sum( 1 for row in rows if row[ row_key ] ), "passed": all( row[ row_key ] for row in rows ), "pairs": rows }
        json.dump( result, handle, indent=2, sort_keys=True )
    except BaseException:
        handle.close()
        path.unlink()
        raise
    handle.close()
    return result


def main( argv=None, make_judge=answer_judge.make_judge, make_split_judge=answer_tagger.make_split_judge ):
    """
    Run the minimal pairs from the command line.

    Ensures:
        - --split runs answer_tagger's split judge in --split-mode under its identity; without it, answer_judge alone
        - records the identity in the folder, runs the set once and prints the counts and the misses
        - returns 0 when every pair flipped, EXIT_FAILED when one did not, and EXIT_REFUSED when refused
    """
    parser = argparse.ArgumentParser( description="Run the judge's minimal pairs." )
    parser.add_argument( "--pairs", required=True )
    parser.add_argument( "--folder", required=True )
    parser.add_argument( "--model", help="default: the configured judge model" )
    parser.add_argument( "--split", action="store_true", help="tag a bare yes first and apply the rule in code (answer_tagger)" )
    parser.add_argument( "--split-mode", choices=answer_tagger.MODES, default=answer_tagger.DEFAULT_MODE, help="with --split: hybrid (default) or the full split" )
    args = parser.parse_args( argv )
    try:
        current  = answer_tagger.split_identity( args.model, mode=args.split_mode ) if args.split else answer_judge.judge_identity( args.model )
        identity = scoring.record_identity( args.folder, current )
        judge    = make_split_judge( args.model, expected_identity=identity, mode=args.split_mode ) if args.split else make_judge( args.model, expected_identity=identity )
        result   = run_set( args.pairs, args.folder, judge, identity )
    except ( answer_judge.JudgeHashMismatch, ValueError, FileExistsError ) as error:
        print( error, file=sys.stderr )
        return EXIT_REFUSED
    print( f"flipped {result[ 'flipped' ]} of {result[ 'total' ]}; missed: {[ row[ 'id' ] for row in result[ 'pairs' ] if not row[ 'flipped' ] ]}" )
    return 0 if result[ "passed" ] else EXIT_FAILED


if __name__ == "__main__":
    sys.exit( main() )
