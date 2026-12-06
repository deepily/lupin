"""
Ask the checker about every need of a drawn set and record where its known answer landed.

For each need the checker runs once, through loss_trace.check_need, and the receipt is kept nowhere. The row records
whether a key symbol reached the shortlist and whether the judge accepted it there. Accepted means the judge's choice
for that entry was reuse or extend. Rows append to the output file, so a stopped run resumes where it stopped.

    python -m lupin_mcp.reuse_needset.measure_needs --root <repo> --needs <outcomes .jsonl> --out <rows .jsonl>

The run needs the packed path and the candidate stage on, as the draw does.
"""
import argparse
import json
import pathlib
import sys

from cosa.utils.jsonl_file import read_jsonl
from lupin_mcp import reuse_tools as rt
from lupin_mcp.reuse_needset import loss_trace
from lupin_mcp.reuse_needset.no_name_check import read_needs

ACCEPTED_CHOICES = ( "reuse", "extend" )


def key_outcome( need, receipt ):
    """
    Say where a need's known answer landed in one checker receipt.

    Requires:
        - need holds id, seed and key.symbols; receipt is a candidate-route receipt with verdict and shortlist rows of { id, choice }

    Ensures:
        - returns { id, seed, verdict, asked, reached, accepted, choices }; asked says whether a key symbol was sent to the judge
        - choices maps each key symbol on the shortlist to the judge's choice for it
        - reached is True when any key symbol is on the shortlist; accepted when the choice for one is reuse or extend

    Raises:
        - NeedsetError RECEIPT_FIELD_ABSENT, from loss_trace.asked_ids, when the candidate stage failed, so a failed search is never read as not reached
    """
    asked   = set( loss_trace.asked_ids( receipt ) )
    keys    = set( need[ "key" ][ "symbols" ] )
    choices = { row[ "id" ]: row[ "choice" ] for row in receipt[ "shortlist" ] if row[ "id" ] in keys }
    return { "id": need[ "id" ], "seed": need[ "seed" ], "verdict": receipt[ "verdict" ], "asked": bool( keys & asked ), "reached": bool( choices ),
             "accepted": any( c in ACCEPTED_CHOICES for c in choices.values() ), "choices": choices }


def summarize( rows ):
    """
    Count the measured rows.

    Ensures:
        - returns { needs, reached, accepted, errors }; a row with an error counts under errors only
    """
    good = [ r for r in rows if "error" not in r ]
    return { "needs": len( rows ), "reached": sum( r[ "reached" ] for r in good ), "accepted": sum( r[ "accepted" ] for r in good ),
             "errors": len( rows ) - len( good ) }


def measure( needs, ask, out_path ):
    """
    Measure every need not yet in the output file, appending one row each.

    Requires:
        - ask( need ) returns a checker receipt, or raises

    Ensures:
        - a need whose id already has a row is skipped, so a stopped run resumes
        - a need whose ask raises gets a row { id, seed, error }, and the run goes on
        - returns every row in the output file, the earlier ones included
    """
    out  = pathlib.Path( out_path )
    done = { r[ "id" ] for r in read_jsonl( out, missing_ok=True ) }
    with open( out, "a", encoding="utf-8" ) as f:
        for need in needs:
            if need[ "id" ] in done: continue
            try:
                row = key_outcome( need, ask( need ) )
            except Exception as error:                                       # one failed question is recorded, never fatal
                row = { "id": need[ "id" ], "seed": need[ "seed" ], "error": repr( error ) }
            f.write( json.dumps( row ) + "\n" )
            f.flush()
    return read_jsonl( out )


def main( argv=None, out=sys.stdout, context=rt.context_from_environment, check=loss_trace.check_need ):
    """
    Run the measure from the command line.

    Ensures:
        - measures every need of --needs against the checker of --root, into --out, and prints the summary as JSON
        - returns 0
    """
    ap = argparse.ArgumentParser( description=__doc__ )
    ap.add_argument( "--root", required=True )
    ap.add_argument( "--needs", required=True )
    ap.add_argument( "--out", required=True )
    args = ap.parse_args( argv )
    ctx  = context( args.root )
    rows = measure( read_needs( args.needs ), lambda need: check( need, ctx ), args.out )
    print( json.dumps( summarize( rows ) ), file=out )
    return 0


if __name__ == "__main__":  # pragma: no cover -- process entry point
    sys.exit( main() )
