"""
Assert that no need in a drawn set names its target symbol.

The draft step already rejects a sentence that copies the seed's names. This is an independent check of the
final set. It reads each need's text and the symbols its key names. It fails any need whose text holds one of
those names as a whole word, case ignored. A planted control need, one that does name its target, must be caught
first, so a check that can find nothing never passes.

    python -m lupin_mcp.reuse_needset.no_name_check --needs <needs or outcomes .jsonl>

Exit 0 when no need names its target, 1 naming each need that does, 2 when it could not check.
"""
import argparse
import json
import sys

from cosa.repo.symindex.need_writer import name_hits
from cosa.utils.jsonl_file import read_jsonl

EXIT_CLEAN     = 0
EXIT_NAMED     = 1
EXIT_UNCHECKED = 2
CONTROL_ID     = "control-names-its-target"


def symbol_name( symbol_id ):
    """
    Give the plain name of a symbol from its id.

    Ensures:
        - drops a repo prefix such as `lupin-mobile:` and a duplicate suffix such as `#2`, then returns the last dotted part
    """
    bare = symbol_id.split( ":", 1 )[ -1 ].split( "#", 1 )[ 0 ]
    return bare.rsplit( ".", 1 )[ -1 ]


def target_names( need ):
    """
    List the names a need must not hold.

    Requires:
        - need has seed and key.symbols, as a final need row has

    Ensures:
        - returns the plain names of the seed and every key symbol, lower case, without repeats, in first-seen order
    """
    names = [ symbol_name( i ).lower() for i in [ need[ "seed" ], *need[ "key" ][ "symbols" ] ] ]
    return list( dict.fromkeys( n for n in names if n ) )


def named( need ):
    """
    List the target names a need's text holds.

    Ensures:
        - returns the target names found as whole words, case ignored; [] when there are none
    """
    return name_hits( target_names( need ), need[ "need" ].lower() )


def read_needs( path ):
    """
    Read the needs out of a needs file or an outcomes file.

    Requires:
        - path names a JSON Lines file; a row is a need, or { seed, need } where need is a need or None

    Ensures:
        - returns the needs in file order, through jsonl_file.read_jsonl, skipping outcome rows whose need is None

    Raises:
        - OSError when the file cannot be read; ValueError when a line is not JSON
    """
    needs = []
    for row in read_jsonl( path ):
        if isinstance( row.get( "need" ), dict ): row = row[ "need" ]
        if isinstance( row.get( "need" ), str ): needs.append( row )
    return needs


def control_need( need ):
    """
    Build the planted control need.

    Ensures:
        - returns a copy of the need, with id CONTROL_ID, whose text ends by naming its seed
    """
    return { **need, "id": CONTROL_ID, "need": f"{need[ 'need' ]} It is called {symbol_name( need[ 'seed' ] )}." }


def check( needs ):
    """
    Check every need, after proving the check can catch one.

    Ensures:
        - returns ( EXIT_UNCHECKED, message ) when there are no needs, or the planted control is not caught
        - otherwise returns ( EXIT_NAMED, rows ) with one { id, seed, names } per need that names a target, or ( EXIT_CLEAN, count checked )
    """
    if not needs: return EXIT_UNCHECKED, "no needs to check"
    if not named( control_need( needs[ 0 ] ) ): return EXIT_UNCHECKED, "the planted control was not caught, so a clean answer would prove nothing"
    rows = [ { "id": n[ "id" ], "seed": n[ "seed" ], "names": named( n ) } for n in needs if named( n ) ]
    return ( EXIT_NAMED, rows ) if rows else ( EXIT_CLEAN, len( needs ) )


def main( argv=None, out=sys.stdout ):
    """
    Run the check from the command line.

    Ensures:
        - prints one line per offending need, or a line giving the count checked, and returns the exit code of check
        - returns EXIT_UNCHECKED, printing why, when the file cannot be read
    """
    ap = argparse.ArgumentParser( description=__doc__ )
    ap.add_argument( "--needs", required=True )
    args = ap.parse_args( argv )
    try:
        needs = read_needs( args.needs )
    except ( OSError, ValueError ) as error:
        print( f"could not read {args.needs}: {error}", file=out )
        return EXIT_UNCHECKED
    code, got = check( needs )
    if code == EXIT_NAMED:
        for row in got: print( f"NAMED {row[ 'id' ]} (seed {row[ 'seed' ]}): {', '.join( row[ 'names' ] )}", file=out )
    elif code == EXIT_CLEAN:
        print( f"control caught; {got} needs checked, none names its target", file=out )
    else:
        print( f"NOT CHECKED: {got}", file=out )
    return code


if __name__ == "__main__":  # pragma: no cover -- process entry point
    sys.exit( main() )
