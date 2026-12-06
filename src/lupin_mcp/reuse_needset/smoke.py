"""
The drafting smoke: a live run that measures and sets no pass bar.

It drafts ten needs unless --total says otherwise.

It takes a test-only kind split and a named commit as arguments and marks every need smoke.
It runs on Lupin or on any registered repo; --langs names the repo's two languages, the first taking --ts-share.
It writes the date, host, commit, seconds per call and failure rate beside the drafts.
A live run goes ahead at any hour.
"""
import argparse
import datetime
import json
import pathlib
import socket
import sys
import threading
import time

from cosa.repo import code_health_settings as chs
from cosa.repo.doc_lint import model_transport
from cosa.repo.symindex import build, dups, paths, spec as sp
from cosa.repo.symindex.candidates import candidate_stage, vector_build, vector_store
from lupin_mcp.reuse_needset import draft, keys, pool, quota, run, strip
from lupin_mcp.reuse_needset import errors as er

TOTAL        = 10
NONE         = 2
SECOND_SYSTEM = "You answer with one JSON object and nothing else."
CALLS_FILE   = "ledger-calls.jsonl"
SMOKE_FILE   = "needset-smoke.json"
SMOKE_FORMAT = "needset-smoke-1"


def parse_args( argv ):
    """
    Read the command line.

    Ensures:
        - the root, out dir, source commit, seed, vector folders and the three matched-kind counts are required
        - the kind split is whatever is passed; no default stands in for the real split
        - partner_floor is None, for no screen, unless the caller names the cosine a seed's nearest candidate must reach
        - total and none default to ten and two; langs defaults to "ts,py"
    """
    ap = argparse.ArgumentParser( description=__doc__ )
    ap.add_argument( "--root",             required=True )
    ap.add_argument( "--out-dir",          required=True )
    ap.add_argument( "--source-commit",    required=True )
    ap.add_argument( "--seed",             required=True, type=int )
    ap.add_argument( "--vectors-dir",      required=True )
    ap.add_argument( "--query-cache-dir",  required=True )
    ap.add_argument( "--near-copy",        required=True, type=int )
    ap.add_argument( "--work-alike",       required=True, type=int )
    ap.add_argument( "--cross-language",   required=True, type=int )
    ap.add_argument( "--ts-share",         type=float, default=0.6, help="the share of the first of --langs" )
    ap.add_argument( "--langs",            default="ts,py", help="the repo's two languages, comma-separated; the first takes --ts-share" )
    ap.add_argument( "--total",            type=int, default=TOTAL )
    ap.add_argument( "--none",             type=int, default=NONE, help="how many of --total are nothing needs" )
    ap.add_argument( "--parallel",         type=int, default=3 )
    ap.add_argument( "--partner-floor",    type=float, default=None )
    ap.add_argument( "--server",           default="max-plan" )
    ap.add_argument( "--set-by",           default="smoke" )
    ap.add_argument( "--cli-path",         default=None )
    ap.add_argument( "--second-model",     default=None, help="a model id; the `reuse need second model` INI key when left out" )
    return resolve_second_models( ap.parse_args( argv ), ( "second_model", ) )


def resolve_second_models( args, names ):
    """
    Fill each named model argument the caller left out with the INI value.

    Requires:
        - names are attributes of args, each a model id or None

    Ensures:
        - each named attribute that is None now holds `reuse need second model` from lupin-app.ini, read now, never a value written in code
        - an attribute that holds a model id is left alone
        - returns args

    Raises:
        - CodeHealthSettingError when an attribute is None and the INI key is blank or absent
    """
    for name in names:
        if vars( args )[ name ] is None: setattr( args, name, chs.model_id( chs.SECOND_MODEL_KEY ) )
    return args


def kind_split( args ):
    """Return the matched-kind split the arguments name."""
    return { "near_copy": args.near_copy, "work_alike": args.work_alike, "cross_language": args.cross_language }


class Timed:
    """Times every model call and counts the ones that raise, by the label of the model."""

    def __init__( self, clock ):
        """Read the time from clock(); calls holds ( label, seconds, failed ) rows."""
        self.clock, self.calls, self.lock = clock, [], threading.Lock()

    def wrap( self, label, ask ):
        """Return ask with each call timed under label; the reply or the error passes through."""
        def timed( *args ):
            """Forward the call, recording its duration and whether it raised."""
            start, failed = self.clock(), True
            try:
                reply  = ask( *args )
                failed = False
                return reply
            finally:
                with self.lock: self.calls.append( ( label, self.clock() - start, failed ) )
        return timed

    def summary( self, label=None ):
        """
        Summarise the calls of one label, or of all.

        Ensures:
            - returns { calls, errors, seconds } where seconds is { mean, min, max } or None with no call
        """
        rows = [ c for c in self.calls if label is None or c[ 0 ] == label ]
        secs = [ c[ 1 ] for c in rows ]
        return { "calls": len( rows ), "errors": sum( 1 for c in rows if c[ 2 ] ), "seconds": { "mean": sum( secs ) / len( secs ), "min": min( secs ), "max": max( secs ) } if secs else None }


def index_parts( root, index_dir, context=chs.repo_context ):
    """
    Build the index of a tree and everything the run reads from it.

    Requires:
        - root is a repository root, Lupin's or a registered repo's, and index_dir a folder to publish the index in
        - context( root ) is chs.repo_context, or a stand-in that raises CodeHealthSettingError for a repo that is not registered

    Ensures:
        - returns ( by_id, kept, measures, twins, bodies ) with by_id holding every searchable record
        - twin ids are the index's own ids, which carry no prefix in the lupin tree and the "<repo>:" prefix in any other
        - the duplicate finder reads the repo's Dart files too, so a Dart seed can have twins
    Raises:
        - NeedsetError NOT_LUPIN_TREE when root is neither the lupin tree nor a registered repo
    """
    root    = pathlib.Path( root )
    lupin   = build.is_lupin_tree( root )
    if not lupin:
        try: context( root )
        except chs.CodeHealthSettingError as e: raise er.NeedsetError( er.NOT_LUPIN_TREE, f"{root}: neither the lupin tree nor a registered repo: {e}" ) from e
    built   = build.build( root, index_dir )
    records, _reader = pool.read_pool_symbols( built[ "gen_dir" ] )
    measures = pool.measure( root, records )
    kept, _dropped = pool.eligible( records, measures )
    config, name = sp.repo_keys( root )
    spec    = sp.spec_for( root, config, name )
    found   = dups.find_duplicates( spec, sp.iter_files( spec, spec.py_roots, { ".py" } ), js_files=sp.iter_files( spec, spec.js_roots, set( sp.SCRIPT_SUFFIXES ) ),
                                    dart_files=sp.iter_files( spec, spec.dart_roots, { ".dart" } ), data_root=paths.data_dir( root ) )
    twins   = pool.twin_map( found, "" if lupin else f"{name}:" )
    return { r[ "id" ]: r for r in records }, kept, measures, twins, strip.bodies_for( kept, root )


def candidate_parts( vectors_dir, cache_dir, client, records ):
    """
    Load the live vector set and build the word stage and the query embedder.

    Requires:
        - vectors_dir holds a sealed vector set; client has embed( texts, content_type, role ) and info()

    Ensures:
        - returns ( vectors, stage, embed ) where embed( text ) is the concat query vector of that text
    """
    vectors = vector_store.load_vectors( vectors_dir )
    stage   = candidate_stage.build_stage( records )
    embed   = lambda text: vector_store.query_vectors( text, client, cache_dir, vectors.manifest )[ "concat" ]
    return vectors, stage, embed


def assemble_env( args, ask, second_ask, client, set_at, timed ):
    """
    Put the index, the candidate parts and the model calls into a run.Env.

    Requires:
        - ask( system, user ) and second_ask( system, user ) return reply text; client is an embeddings client
        - timed is a Timed, and both models are called through it, under the labels draft and second

    Ensures:
        - the env is a smoke env, with its two ledgers under args.out_dir
        - the seed pool is the eligible symbols that have a row in the vector set, and the counts are kept in env.extras
        - a symbol newer than the vector set is left out, so the smoke measures; the real draw needs a fresh vector set
    """
    root, out = pathlib.Path( args.root ), pathlib.Path( args.out_dir )
    by_id, kept, measures, twins, bodies = index_parts( root, out / "index" )
    vectors, stage, embed = candidate_parts( args.vectors_dir, args.query_cache_dir, client, list( by_id.values() ) )
    rows    = set( vectors.ids )
    pooled  = [ r for r in kept if r[ "id" ] in rows ]
    extras  = { "vector_coverage": { "eligible": len( kept ), "with_a_vector_row": len( pooled ), "vector_set_ids": len( rows ), "stage_ids": len( stage.ids ) } }
    book    = draft.SharedLedger( draft.make_ledger( out / "ledger-draft.jsonl", args.cli_path, args.server ) )
    second  = draft.SharedLedger( draft.make_ledger( out / "ledger-second.jsonl", args.cli_path, args.server ) )
    second_timed = timed.wrap( "second", second_ask )
    describe = lambda i: f"{by_id[ i ][ 'sig' ]} — {by_id[ i ][ 'doc' ]}"
    none_fn = draft.make_none_drafter( stage, vectors, embed, describe, lambda prompt: second_timed( SECOND_SYSTEM, prompt ), second, args.second_model )
    ctx     = keys.KeyContext( pooled, measures, bodies, args.seed, vectors )
    return run.Env( by_id, pooled, ctx, twins, lambda rec: strip.strip_member( rec, root ), timed.wrap( "draft", ask ), book, draft.drafter_model(), args.server, args.source_commit,
                    args.seed, kind_split( args ), args.set_by, set_at, none_draft_fn=none_fn, parallel=args.parallel, smoke=True, extras=extras,
                    calls_log=draft.SharedCallLog( out / CALLS_FILE ), screen_floor=args.partner_floor )


def live_build_env( args, set_at, timed ):
    """
    Build the env with the real drafter, the real second model and the real embeddings client.

    Requires:
        - args.cli_path is None (the SDK's own binary) or the path of an executable file

    Ensures:
        - model_transport is configured with args.cli_path before either model call is made, so the binary the ledgers name is the binary that runs

    Raises:
        - ValueError if args.cli_path is given and is not an executable file
    """
    model_transport.configure( cli_path=args.cli_path )
    return assemble_env( args, draft.drafter_call(), draft.drafter_call( args.second_model ), vector_build.EndpointClient(), set_at, timed )


def smoke_report( args, timed, result, started, finished, host, extras ):
    """
    Summarise one smoke run as measurements.

    Ensures:
        - returns the date, host, source commit, split, languages, seed, extras, and the calls of both models: totals, errors, seconds per call and the same for each model
        - failure_rate is the failed seeds over the seeds tried, with failed seeds listed by reason
        - says in a note that it is a measurement and not a pass bar
    """
    cells  = result[ "cells" ]
    failed = [ f for c in cells for f in c[ "failed" ] ]
    tried  = sum( len( c[ "accepted" ] ) for c in cells ) + len( failed )
    total  = timed.summary()
    reasons = {}
    for f in failed: reasons[ f[ "reason" ] ] = reasons.get( f[ "reason" ], 0 ) + 1
    return { "format": SMOKE_FORMAT, "smoke": True, "date": finished.isoformat(), "host": host, "source_commit": args.source_commit, "seed": args.seed,
             "kind_split": kind_split( args ), "ts_share": args.ts_share, "langs": args.langs, "needs": len( result[ "needs" ] ), "model_calls": total[ "calls" ], "call_errors": total[ "errors" ],
             "seconds_per_call": total[ "seconds" ], "by_model": { label: timed.summary( label ) for label in ( "draft", "second" ) },
             "seeds_tried": tried, "seeds_failed": len( failed ), "failure_rate": len( failed ) / tried if tried else None, "failed_by_reason": reasons,
             "elapsed_seconds": ( finished - started ).total_seconds(), "extras": extras, "note": "a measurement, not a pass bar" }


def main( argv=None, build_env=None, now=None, clock=time.monotonic, host=None ):
    """
    Run the smoke: draft --total needs, ten by default, and measure.

    Requires:
        - build_env( args, set_at, timed ) returns a run.Env whose model calls go through timed.wrap; None means the live env
        - now is a function returning an aware datetime, None for the system clock

    Ensures:
        - returns the smoke report, also written as needset-smoke.json beside the plan, drafts and draft report
        - every need carries smoke true, and the calls of the drafter and the second model are timed apart
        - a live run goes ahead at any hour; no clock check is made

    Raises:
        - NeedsetError KIND_SPLIT_UNSET or QUOTA_INVALID from the split, the counts or the languages the arguments name
    """
    args  = parse_args( argv )
    now   = ( lambda: datetime.datetime.now( datetime.timezone.utc ) ) if now is None else now
    live  = build_env is None
    start = now()
    table = quota.plan_quota( args.total, args.total - args.none, args.none, args.ts_share, kind_split( args ), tuple( args.langs.split( "," ) ) )
    pathlib.Path( args.out_dir ).mkdir( parents=True, exist_ok=True )
    timed = Timed( clock )
    env   = ( live_build_env if live else build_env )( args, start.isoformat(), timed )
    env.smoke = True
    result = run.run_needset( env, table, args.out_dir )
    report = smoke_report( args, timed, result, start, now(), socket.gethostname() if host is None else host, env.extras )
    ( pathlib.Path( args.out_dir ) / SMOKE_FILE ).write_text( json.dumps( report, sort_keys=True, indent=4 ) + "\n", encoding="utf-8" )
    return report


if __name__ == "__main__":
    print( json.dumps( main(), indent=4 ) )
    sys.exit( 0 )
