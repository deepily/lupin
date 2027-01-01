"""
Count the duplicate functions in a finished build's client, at saved commits or as is.

It builds the duplicate check's inputs from the frozen configuration and writes one report per version.
The judge does not always answer alike, so each version is judged three times and a pair counts on more than half its votes.
Functions unchanged between versions get one verdict for all of them.
The experiment plan and the frozen configuration give no rule for passes that disagree; this one is Cheech's, 31 December 2026.
"""

import argparse
import collections
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

from cosa.repo.duplicate_check import cluster, config as cfg_mod, extract, frozen, pipeline
from cosa.repo.duplicate_check.proof import proof_cli
from cosa.repo.symindex import model_server_power as msp
from cosa.repo.symindex.candidates import vector_build
from lupin_mcp.duplicate_check_daily import Counting
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness.worktree import CLIENT_ROOT, HOST_FILES

CLIENT_PATH   = CLIENT_ROOT                                   # the folder the builder may write in
FOLDER        = ( "build-count", )                           # the vector cache, under the data folder
LEDGER_DIR    = "judge-ledger-{version}"                      # one ledger for each version, in the run folder
VECTORS_DIR   = "vectors"
STANDING      = "folder"                                        # the version label when no commit is given
REPORT_NAME   = "duplicate-count-{version}.json"
PASSES        = 3
RULE          = ( f"each version is judged {PASSES} times; a pair counts when more than half of its votes say duplicate. A pair whose two functions are "
                  "unchanged between versions gets one verdict for all of them, from the passes over those versions together. A pair that does not "
                  "reach that is listed as unsettled and not counted" )
BUILT_DIRS    = ( "dist", "node_modules" )                    # compiled or installed, never written by the builder
PAGE_SUFFIXES = ( ".html", ".htm" )
BUNDLE_ENDS   = ( ".min.js", ".bundle.js" )                   # built bundles kept outside dist
TEST_FILE     = re.compile( r"(^|/)(tests?|__tests__)/|\.(test|spec)\.[^./]+$|(^|/)test_[^/]*$" )   # a builder's test file, by folder or name
HTML_COMMENT  = re.compile( r"<!--.*?-->", re.DOTALL )
SCRIPT        = re.compile( r"<script\b([^>]*)>(.*?)</script\s*>", re.DOTALL | re.IGNORECASE )
NOT_CODE      = re.compile( r"\bsrc\s*=|\btype\s*=\s*[\"']?(?!module|text/javascript|application/javascript)[a-z]", re.IGNORECASE )
COMPARED      = ( "the builder's page code against itself; the builder's test files against each other, on their own line; "
                  "no server code, none of the files the builder was given, no built bundle" )
# The frozen scrub list does not hold these, so a client that names one is refused: neither the judge nor a blind reader may see it.
UNSCRUBBED    = tuple( label for label in arms.ARM_LABELS.values() if label not in frozen.ARM_LABELS )
SERVER_OFF    = "the embedding server is switched off; ask maria before anything switches it on"


def copy_client( source, dest ):
    """
    Copy the builder's files of a client folder into dest, pages' own scripts beside them.

    Requires:
        - source is the client folder; dest is an empty folder

    Ensures:
        - the host's files, the built or installed folders and built bundles are left out
        - each inline script of a page is written as <page>.inline<n>.js, padded so its line numbers are the page's
    """
    source = pathlib.Path( source )
    for path in sorted( p for p in source.rglob( "*" ) if p.is_file() ):
        relative = path.relative_to( source )
        if relative.as_posix() in HOST_FILES or set( BUILT_DIRS ) & set( relative.parts ) or path.name.endswith( BUNDLE_ENDS ): continue
        target = pathlib.Path( dest ) / relative
        target.parent.mkdir( parents=True, exist_ok=True )
        shutil.copyfile( path, target )
        if path.suffix.lower() not in PAGE_SUFFIXES: continue
        page    = HTML_COMMENT.sub( lambda m: "\n" * m.group().count( "\n" ), path.read_text( encoding="utf-8" ) )
        scripts = [ m for m in SCRIPT.finditer( page ) if not NOT_CODE.search( m.group( 1 ) ) ]
        for number, m in enumerate( scripts, 1 ):
            if m.group( 2 ).strip(): target.with_name( f"{target.name}.inline{number}.js" ).write_text( "\n" * page.count( "\n", 0, m.start( 2 ) ) + m.group( 2 ), encoding="utf-8" )


def client_files( root ):
    """
    List the script and Python files under a copied client folder.

    Ensures:
        - returns the sorted absolute paths with a suffix the extractor reads

    Raises:
        - ValueError when there is none, so an empty version is never counted as free of duplicates
    """
    wanted = extract.PY_SUFFIXES + extract.SCRIPT_SUFFIXES
    found  = sorted( str( p ) for p in pathlib.Path( root ).rglob( "*" ) if p.is_file() and p.suffix in wanted )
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


def judge_version( root, files, wiring, cfg, clock=time.monotonic ):
    """
    Judge a version's functions three times against each other and count each pair's votes.

    Requires:
        - files are paths under root; wiring is judge_all's, with a counting backend as its backend

    Ensures:
        - returns { files, records, judged, votes, nested, passes }: the files read, the definitions by id, how many were judged, the passes
          that found each pair, the nested pairs, and each pass's pairs_found, judge_calls, seconds and unjudged
        - nothing is judged against server code
        - a pair of a function and a function defined inside it goes to nested and gets no vote
        - with no function large enough to judge, no pass is made

    Raises:
        - DuplicateCheckError EXTRACT_INCOMPLETE when a file could not be read in full
    """
    found = extract.extract_tree( root, files, "new" )
    extract.completeness( found )
    defs    = found[ "definitions" ]
    judged  = [ d for d in defs if d[ "nodes" ] >= cfg[ "min_nodes" ] ]
    records = { d[ "id" ]: d for d in defs }
    votes   = collections.Counter()
    nested  = set()
    passes  = [ ]
    for slot in range( PASSES if judged else 0 ):
        backend = wiring[ "backend" ]
        before, started = backend.calls, clock()
        outcome = pipeline.judge_all( judged, defs, cfg, wiring, slot, skip_breaching=True )
        flagged = [ tuple( p ) for p in cluster.join_pairs( outcome[ "verdicts" ] ) ]
        inside  = { p for p in flagged if is_nested( records[ p[ 0 ] ], records[ p[ 1 ] ] ) }
        nested |= inside
        votes.update( p for p in flagged if p not in inside )
        passes.append( { "pairs_found" : len( flagged ) - len( inside ),
                         "judge_calls" : backend.calls - before,
                         "seconds"     : round( clock() - started, 1 ),
                         "unjudged"    : outcome[ "unjudged" ] } )
    return { "files": [ pathlib.Path( f ).relative_to( root ).as_posix() for f in files ], "records": records, "judged": len( judged ), "votes": votes, "nested": nested, "passes": passes }


def settle( versions ):
    """
    Rule on every pair across the judged versions and give each version its counts.

    Requires:
        - versions are judge_version results; a definition has one id in every version that holds it unchanged

    Ensures:
        - returns one report body for each version: rule, files, definitions, judged, below_min, passes, pairs, unsettled,
          nested_pairs, clusters, surplus and complete
        - a pair's votes and passes are summed over every version that holds both its functions unchanged, and the pair
          counts when its votes are more than half of those passes
        - so a pair unchanged between versions is counted in all of them or in none
        - unsettled are the version's pairs with a vote that do not count, each with its votes and the passes they are out of
        - complete is False when any pass of the version left a function unjudged
    """
    voted = set().union( *( set( v[ "votes" ] ) for v in versions ) )
    out   = [ ]
    for version in versions:
        records = version[ "records" ]
        settled, unsettled = [ ], [ ]
        for pair in sorted( p for p in voted if p[ 0 ] in records and p[ 1 ] in records ):
            holding = [ v for v in versions if pair[ 0 ] in v[ "records" ] and pair[ 1 ] in v[ "records" ] ]
            votes   = sum( v[ "votes" ][ pair ] for v in holding )
            of      = PASSES * len( holding )
            if 2 * votes > of: settled.append( pair )
            else:              unsettled.append( ( pair, votes, of ) )
        groups = cluster.clusters( list( records ), [ list( p ) for p in settled ] )
        named  = lambda pair: [ label( records, i ) for i in pair ]
        out.append( { "rule"         : RULE,
                      "files"        : version[ "files" ],
                      "definitions"  : len( records ),
                      "judged"       : version[ "judged" ],
                      "below_min"    : len( records ) - version[ "judged" ],
                      "passes"       : version[ "passes" ],
                      "pairs"        : [ named( p ) for p in settled ],
                      "unsettled"    : [ { "pair": named( p ), "votes": n, "of": of } for p, n, of in unsettled ],
                      "nested_pairs" : [ named( p ) for p in sorted( version[ "nested" ] ) ],
                      "clusters"     : cluster.sizes( groups ),
                      "surplus"      : cluster.surplus( groups, { i: "new" for i in records } ),
                      "complete"     : not any( p[ "unjudged" ] for p in version[ "passes" ] ) } )
    return out


def live_wiring( root, cli_path, parallel, run_dir, version, client=None ):
    """
    Build judge_all's wiring the way the daily duplicate check does.

    Requires:
        - root is the version's folder, for the clone search; run_dir is the run's folder and version the label counted

    Ensures:
        - returns ( wiring, cfg ): the frozen configuration verified, the daily check's embedding client and judge backend,
          this counter's own vector cache, and a ledger of this version alone in the run folder
        - no ruling is replayed across versions: the ledger is keyed on text alone, and a ruling replayed where a
          function has another path loses its flag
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
    ledger  = proof_cli.daily_ledger( run_dir, cli_path, base[ "backend" ], ( LEDGER_DIR.format( version=version ), ) )
    wiring  = { **base, "cache_dir": pathlib.Path( base[ "data_dir" ] ).joinpath( *FOLDER, VECTORS_DIR ), "backend": backend, "ledger": ledger,
                "structural_pairs": proof_cli.structural_source( root, { }, cfg ), "redact_tools": True, "same_language_only": False }
    return wiring, cfg


def refuse_a_named_label( files, root, version ):
    """
    Refuse a client that holds a run label the frozen scrub list does not have.

    Raises:
        - ValueError naming the files whose path or content holds one, so the judge never reads which arm it is
    """
    named = [ f for f in files if any( label in f"{f}\n{pathlib.Path( f ).read_text( encoding='utf-8', errors='replace' )}" for label in UNSCRUBBED ) ]
    if named: raise ValueError( f"a run label is in {[ pathlib.Path( f ).relative_to( root ).as_posix() for f in named ]} at {version}; nothing was judged for it" )


def main( argv, wiring_for=live_wiring, out=print ):
    """
    Count each named version of a run's client and write one report for each.

    Requires:
        - --run-dir is the finished run's folder, where the reports are written
        - --repo and --commit name the saved versions; without --commit the run folder's own client files are counted

    Ensures:
        - judges every version before it writes, then writes <run dir>/duplicate-count-<version>.json for each and prints its line
        - returns 0 when every pass judged every function, 2 when one did not

    Raises:
        - FileExistsError when a version already has its report
        - ValueError when a client file, or its name, holds a run label the frozen scrub list does not, before anything is judged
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
    run_dir  = pathlib.Path( args.run_dir )
    versions = args.commit or [ STANDING ]
    reports  = { version: run_dir / REPORT_NAME.format( version=version ) for version in versions }
    for path in reports.values():
        if path.exists(): raise FileExistsError( f"{path} is already there" )
    judged = [ ]
    tests = [ ]
    for version in versions:
        with tempfile.TemporaryDirectory( prefix="build-count-" ) as scratch:
            saved, root = pathlib.Path( scratch ) / "saved", pathlib.Path( scratch ) / "client"
            if version != STANDING: export_commit( args.repo, version, args.client_path, saved )
            copy_client( ( run_dir if version == STANDING else saved ) / args.client_path, root )
            wiring, cfg = wiring_for( str( root ), args.cli_path, args.parallel, run_dir, version )
            files = client_files( root )
            refuse_a_named_label( files, root, version )
            apart = [ f for f in files if TEST_FILE.search( pathlib.Path( f ).relative_to( root ).as_posix() ) ]
            judged.append( judge_version( str( root ), [ f for f in files if f not in apart ], wiring, cfg ) )
            tests.append( judge_version( str( root ), apart, wiring, cfg ) )
    code = 0
    for version, body, own in zip( versions, settle( judged ), settle( tests ) ):
        report = { "run_dir": str( run_dir ), "version": version, "versions_pooled": versions, "config_sha": cfg[ "config_sha" ], "model": cfg[ "model_id" ],
                   "compared": COMPARED, **body, "test_files": { k: v for k, v in own.items() if k != "rule" } }
        with open( reports[ version ], "x", encoding="utf-8" ) as f: json.dump( report, f, indent=2, sort_keys=True )
        for what, part in ( ( "page code", body ), ( "test files", own ) ):
            calls, unjudged = sum( p[ "judge_calls" ] for p in part[ "passes" ] ), sum( len( p[ "unjudged" ] ) for p in part[ "passes" ] )
            out( f"{version} {what}: {len( part[ 'pairs' ] )} pairs, {len( part[ 'unsettled' ] )} unsettled, surplus {part[ 'surplus' ]}, {calls} calls, {unjudged} unjudged" )
            if not part[ "complete" ]: code = 2
    return code


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
