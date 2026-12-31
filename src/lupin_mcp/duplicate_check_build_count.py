"""
Count the duplicate functions in a finished build's client, at saved commits or as is.

It builds the duplicate check's inputs from the frozen configuration and writes one report per version.
The judge does not always answer alike, so each version is judged three times. A pair counts when two passes find it.
The experiment plan and the frozen configuration give no rule for passes that disagree; this one is Cheech's, 31 December 2026.
"""

import argparse
import collections
import io
import json
import pathlib
import subprocess
import sys
import tarfile
import tempfile
import time

from cosa.repo.duplicate_check import cluster, config as cfg_mod, extract, pipeline
from cosa.repo.duplicate_check.proof import proof_cli
from cosa.repo.symindex import model_server_power as msp
from cosa.repo.symindex.candidates import vector_build
from lupin_mcp.duplicate_check_daily import Counting

CLIENT_PATH   = "src/lupin_app/static/ts"
FOLDER        = ( "build-count", )
VECTORS_DIR   = "vectors"
STANDING      = "folder"                                        # the version label when no commit is given
REPORT_NAME   = "duplicate-count-{version}.json"
PASSES        = 3
NEEDED        = 2                                             # the passes that must find a pair for it to count
RULE          = f"each version is judged {PASSES} times; a pair counts when at least {NEEDED} passes find it, and a pair found fewer times is listed as unsettled and not counted"
SERVER_OFF    = "the embedding server is switched off; ask maria before anything switches it on"


def client_files( root ):
    """
    List the client's script and Python files under a version's root.

    Ensures:
        - returns the sorted absolute paths with a suffix the extractor reads; node_modules is left out

    Raises:
        - ValueError when there is none, so an empty version is never counted as free of duplicates
    """
    wanted = extract.PY_SUFFIXES + extract.SCRIPT_SUFFIXES
    found  = sorted( str( p ) for p in pathlib.Path( root ).rglob( "*" ) if p.is_file() and p.suffix in wanted and "node_modules" not in p.parts )
    if not found: raise ValueError( f"no client file under {root}" )
    return found


def export_commit( repo, commit, path, dest ):
    """
    Write one commit's client folder into dest, leaving the repository as it is.

    Requires:
        - repo is a git checkout or bare repository; path is the client folder inside it

    Raises:
        - ValueError when git cannot give that folder at that commit
    """
    done = subprocess.run( [ "git", "-C", str( repo ), "archive", "--format=tar", commit, "--", path ], capture_output=True )
    if done.returncode != 0: raise ValueError( f"git could not give {path} at {commit}: {done.stderr.decode( 'utf-8', 'replace' ).strip()}" )
    with tarfile.open( fileobj=io.BytesIO( done.stdout ) ) as tar: tar.extractall( dest, filter="data" )


def label( records, definition_id ):
    """Return a definition's place as file:line name."""
    d = records[ definition_id ]
    return f"{d[ 'file' ]}:{d[ 'line' ]} {d[ 'name' ]}"


def is_nested( a, b ):
    """Return True when one definition of a pair is a function defined inside the other."""
    return a[ "file" ] == b[ "file" ] and ( a[ "name" ].startswith( b[ "name" ] + ".<locals>." ) or b[ "name" ].startswith( a[ "name" ] + ".<locals>." ) )


def count_version( root, wiring, cfg, clock=time.monotonic ):
    """
    Judge a version's client functions three times and count the pairs two passes find.

    Requires:
        - root holds the version's client files; wiring is judge_all's, with a counting backend as its backend

    Ensures:
        - returns { rule, definitions, judged, below_min, passes, pairs, unsettled, nested_pairs, clusters, surplus, complete }
        - nothing is judged against server code
        - pairs are those found by at least two passes, and clusters and surplus are built from them alone
        - unsettled are those found fewer times, each with its number of passes
        - a pair of a function and a function defined inside it is listed under nested_pairs and counted nowhere else
        - each pass holds pairs_found, judge_calls, seconds and unjudged
        - complete is False when any pass left a function unjudged

    Raises:
        - ValueError from client_files
        - DuplicateCheckError EXTRACT_INCOMPLETE when a file could not be read in full
    """
    found = extract.extract_tree( root, client_files( root ), "new" )
    extract.completeness( found )
    defs    = found[ "definitions" ]
    judged  = [ d for d in defs if d[ "nodes" ] >= cfg[ "min_nodes" ] ]
    records = { d[ "id" ]: d for d in defs }
    seen    = collections.Counter()
    nested  = set()
    passes  = [ ]
    for slot in range( PASSES ):
        backend = wiring[ "backend" ]
        before, started = backend.calls, clock()
        outcome = pipeline.judge_all( judged, defs, cfg, wiring, slot, skip_breaching=True )
        flagged = [ tuple( p ) for p in cluster.join_pairs( outcome[ "verdicts" ] ) ]
        inside  = { p for p in flagged if is_nested( records[ p[ 0 ] ], records[ p[ 1 ] ] ) }
        nested |= inside
        seen.update( p for p in flagged if p not in inside )
        passes.append( { "pairs_found" : len( flagged ) - len( inside ),
                         "judge_calls" : backend.calls - before,
                         "seconds"     : round( clock() - started, 1 ),
                         "unjudged"    : outcome[ "unjudged" ] } )
    settled = sorted( p for p, n in seen.items() if n >= NEEDED )
    groups  = cluster.clusters( list( records ), [ list( p ) for p in settled ] )
    named   = lambda pair: [ label( records, i ) for i in pair ]
    return { "rule"         : RULE,
             "definitions"  : len( defs ),
             "judged"       : len( judged ),
             "below_min"    : len( defs ) - len( judged ),
             "passes"       : passes,
             "pairs"        : [ named( p ) for p in settled ],
             "unsettled"    : [ { "pair": named( p ), "passes": n } for p, n in sorted( seen.items() ) if n < NEEDED ],
             "nested_pairs" : [ named( p ) for p in sorted( nested ) ],
             "clusters"     : cluster.sizes( groups ),
             "surplus"      : cluster.surplus( groups, { i: "new" for i in records } ),
             "complete"     : not any( p[ "unjudged" ] for p in passes ) }


def live_wiring( root, cli_path, parallel, client=None ):
    """
    Build judge_all's wiring the way the daily duplicate check does.

    Requires:
        - root is the version's folder, for the clone search

    Ensures:
        - returns ( wiring, cfg ): the frozen configuration verified, the daily check's embedding client and judge backend,
          and a ledger and vector cache of this counter's own under the data folder
        - switches no model server on

    Raises:
        - RuntimeError when the embedding server is switched off or does not answer
    """
    client = client or msp.wrap( vector_build.EndpointClient() )
    try:
        client.info()
    except msp.ServerOff as off:
        raise RuntimeError( SERVER_OFF ) from off
    base    = proof_cli.base_wiring( ".", lambda defs: [ ], parallel, client )
    cfg     = cfg_mod.verify_frozen( base[ "frozen_path" ], base[ "live" ] )
    backend = Counting( base[ "backend" ] )
    ledger  = proof_cli.daily_ledger( base[ "data_dir" ], cli_path, base[ "backend" ], FOLDER )
    wiring  = { **base, "cache_dir": pathlib.Path( base[ "data_dir" ] ).joinpath( *FOLDER, VECTORS_DIR ), "backend": backend, "ledger": ledger,
                "structural_pairs": proof_cli.structural_source( root, { }, cfg ), "redact_tools": True, "same_language_only": False }
    return wiring, cfg


def main( argv, wiring_for=live_wiring, out=print ):
    """
    Count each named version of a run's client and write one report for each.

    Requires:
        - --run-dir is the finished run's folder, where the reports are written
        - --repo and --commit name the saved versions; without --commit the run folder's own client files are counted

    Ensures:
        - writes <run dir>/duplicate-count-<version>.json for each version and prints one line for each version
        - returns 0 when every pass judged every function, 2 when one did not

    Raises:
        - FileExistsError when a version already has its report
    """
    parser = argparse.ArgumentParser( description="Count duplicate functions in a finished build's client." )
    parser.add_argument( "--run-dir", required=True )
    parser.add_argument( "--repo" )
    parser.add_argument( "--commit", action="append", default=[ ] )
    parser.add_argument( "--client-path", default=CLIENT_PATH )
    parser.add_argument( "--parallel", type=int, default=proof_cli.DEFAULT_PARALLEL )
    parser.add_argument( "--cli-path", required=True )
    args = parser.parse_args( argv )
    if args.commit and not args.repo: parser.error( "--commit needs --repo" )
    run_dir = pathlib.Path( args.run_dir )
    code    = 0
    for version in args.commit or [ STANDING ]:
        report_path = run_dir / REPORT_NAME.format( version=version )
        if report_path.exists(): raise FileExistsError( f"{report_path} is already there" )
        with tempfile.TemporaryDirectory( prefix="build-count-" ) as scratch:
            if version != STANDING: export_commit( args.repo, version, args.client_path, scratch )
            root = str( ( pathlib.Path( scratch if version != STANDING else run_dir.resolve() ) / args.client_path ) )
            wiring, cfg = wiring_for( root, args.cli_path, args.parallel )
            report      = { "run_dir": str( run_dir ), "version": version, "config_sha": cfg[ "config_sha" ], "model": cfg[ "model_id" ],
                            "compared": "the client's functions against each other; no server code", **count_version( root, wiring, cfg ) }
        with open( report_path, "x", encoding="utf-8" ) as f: json.dump( report, f, indent=2, sort_keys=True )
        calls, unjudged = sum( p[ "judge_calls" ] for p in report[ "passes" ] ), sum( len( p[ "unjudged" ] ) for p in report[ "passes" ] )
        out( f"{version}: {len( report[ 'pairs' ] )} pairs, surplus {report[ 'surplus' ]}, {len( report[ 'unsettled' ] )} unsettled, {calls} calls, {unjudged} unjudged" )
        if not report[ "complete" ]: code = 2
    return code


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
