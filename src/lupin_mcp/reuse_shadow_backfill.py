"""
Queue a seeded random draw of recent lookups for the reuse shadow audit.

The live sampler queues about 1 lookup in 100, so the random-sample count grows by a few a week.
This command draws from lookups that have already happened instead, so the miss-rate bound can tighten in days.
Rick ruled it on 4 December 2026: 60 lookups from the last 7 days, with a fixed seed and the picks written down.
The plan is src/rnd/v0.2.5/2026.12.04-shadow-audit-weekend-drain-proposal.md, part C.

The population is the check_exists lookups the call log records inside the window.
Each must have a receipt that loads and passes reuse_shadow.audit_inputs, the live sampler's own check.
A lookup already queued or audited is left out.
It is sorted by receipt id, and random.Random( seed ).sample draws from it, so one seed over one population gives one draw.
The draw file records the seed, the window, the whole population and the picks, before anything is queued.
Each pick is queued as a random sample through enqueue_pending, under the same queue cap as the live sampler.
The day's lookup count does not change, because these lookups were counted when they were served.

Exit 0 means the draw ran, 3 that the audit is switched off, and 1 that the call log could not be read.
"""
import argparse
import datetime
import json
import os
import random
import sys
import types

from cosa.repo.symindex import librarian_tick as lt
from cosa.repo.symindex.candidates import shadow_audit as sa
from lupin_mcp import reuse_exit_gate as eg
from lupin_mcp import reuse_ledger
from lupin_mcp import reuse_shadow as rs

DEFAULT_COUNT = 60
DEFAULT_DAYS  = 7
DRAW_PREFIX   = "backfill"
EXIT_OK       = 0
EXIT_FAILED   = 1
EXIT_DISABLED = 3


def lookups_in_window( records, since, until ):
    """
    List the receipt ids of the check_exists lookups the call log dates inside the window.

    Requires:
        - records are call-log records, as reuse_exit_gate.merge_call_logs returns them
        - since and until are aware datetimes

    Ensures:
        - returns the sorted, unique receipt ids of check_exists calls that carry a receipt id and no error
          and whose ts falls from since to until, both included
        - a record whose ts is missing, not text or not ISO-8601 is left out, and so is a naive ts
    """
    ids = set()
    for record in records:
        if record.get( "tool" ) != "check_exists" or not record.get( "receipt_id" ) or record.get( "error" ): continue
        try: when = datetime.datetime.fromisoformat( record[ "ts" ] )
        except ( KeyError, TypeError, ValueError ): continue
        if when.tzinfo is not None and since <= when <= until: ids.add( record[ "receipt_id" ] )
    return sorted( ids )


def audit_population( data_dir, receipt_ids, load ):
    """
    Keep the lookups a backfill may draw, with the inputs the queue needs.

    Requires:
        - receipt_ids is a sorted list of receipt ids
        - load( receipt id ) returns the stored receipt dict, or None when it is missing or damaged

    Ensures:
        - returns ( population, skipped ): population is a list of ( receipt id, audit inputs ) in receipt-id order
        - a lookup is left out, and counted in skipped under its reason, when its receipt does not load ("unreadable"),
          fails reuse_shadow.audit_inputs ("not_a_shortlist_answer"), is already queued or audited ("held"),
          or repeats a lookup an earlier receipt id already holds a place for ("repeat")
    """
    population, seen = [], set()
    skipped = { "unreadable": 0, "not_a_shortlist_answer": 0, "held": 0, "repeat": 0 }
    for rid in receipt_ids:
        receipt = load( rid )
        inputs  = rs.audit_inputs( receipt ) if receipt is not None else None
        if receipt is None: skipped[ "unreadable" ] += 1
        elif inputs is None: skipped[ "not_a_shortlist_answer" ] += 1
        elif sa.is_held( data_dir, inputs[ 0 ], inputs[ 2 ], inputs[ 3 ] ): skipped[ "held" ] += 1
        elif ( inputs[ 0 ], inputs[ 2 ], inputs[ 3 ] ) in seen: skipped[ "repeat" ] += 1
        else:
            seen.add( ( inputs[ 0 ], inputs[ 2 ], inputs[ 3 ] ) )
            population.append( ( rid, inputs ) )
    return population, skipped


def draw( receipt_ids, count, seed ):
    """
    Draw count receipt ids at random, the same way every time for one seed.

    Requires:
        - receipt_ids is a sorted list; count is a positive whole number; seed is a whole number

    Ensures:
        - returns random.Random( seed ).sample of min( count, len( receipt_ids ) ) ids, in the order drawn
    """
    return random.Random( seed ).sample( receipt_ids, min( count, len( receipt_ids ) ) )


def backfill( data_dir, records, now, count, days, seed, load, max_pending=None, dry_run=False ):
    """
    Draw a backfill, write the draw file, and queue the picks as random samples.

    Requires:
        - now is an aware datetime; count and days are positive whole numbers; seed is a whole number
        - load is as audit_population takes it; max_pending is the queue cap, or None for none

    Ensures:
        - returns a summary: seed, count, days, since, until, population, skipped, picked, queued, queue_full and draw_file
        - the window is the days days ending at now
        - unless dry_run, the draw file shadow-audit/backfill-<now>-seed<seed>.json is written before any pick is queued,
          holding the seed, the window, every population receipt id and the picks in drawn order
        - unless dry_run, each pick is queued with enqueue_pending as a random sample (known_miss False), queued_on now's date;
          a pick the queue cap refuses is counted in queue_full and is not retried
        - dry_run writes nothing and queues nothing, and its draw_file is None
        - the day's lookup count is not touched
    """
    since              = now - datetime.timedelta( days=days )
    population, skip   = audit_population( data_dir, lookups_in_window( records, since, now ), load )
    inputs             = dict( population )
    picks              = draw( [ rid for rid, _ in population ], count, seed )
    summary            = { "seed": seed, "count": count, "days": days, "since": since.isoformat(), "until": now.isoformat(),
                           "population": len( population ), "skipped": skip, "picked": len( picks ), "queued": 0, "queue_full": 0, "draw_file": None }
    if dry_run: return summary
    folder = os.path.join( str( data_dir ), "shadow-audit" )
    os.makedirs( folder, exist_ok=True )
    path   = os.path.join( folder, f"{DRAW_PREFIX}-{now.strftime( '%Y%m%dT%H%M%S' )}-seed{seed}.json" )
    record = { **{ key: summary[ key ] for key in ( "seed", "count", "days", "since", "until", "skipped" ) },
               "population_ids": [ rid for rid, _ in population ], "picks": picks }
    with open( path, "x", encoding="utf-8" ) as handle: handle.write( json.dumps( record, indent=1, sort_keys=True ) + "\n" )
    summary[ "draw_file" ] = path
    today = now.date().isoformat()
    for rid in picks:
        key = sa.enqueue_pending( data_dir, *inputs[ rid ], today, max_pending=max_pending )
        summary[ "queued" if key is not None else "queue_full" ] += 1
    return summary


def receipt_loader( data_dir ):
    """
    Build the receipt loader a live backfill uses.

    Ensures:
        - returns a function ( receipt id ) giving reuse_tools.load_receipt's checked receipt, or None when that raises ReuseError
    """
    from lupin_mcp import reuse_tools
    ctx = types.SimpleNamespace( data=data_dir )

    def load( rid ):
        """Ensures: returns the checked receipt, or None for a missing or damaged one."""
        try: return reuse_tools.load_receipt( ctx, rid )
        except reuse_tools.ReuseError: return None

    return load


def main( argv=None, environ=None, now=None, out=None, err=None, reader=None, load=None ):
    """
    Run the command line.

    Requires:
        - argv is a list of arguments, or None for sys.argv; --seed is required

    Ensures:
        - with the audit switched off (reuse shadow audit enabled not true), prints one JSON line and returns EXIT_DISABLED before reading anything
        - a call-log folder that is missing returns EXIT_FAILED with the reason on err
        - otherwise runs backfill over the repository's data folder under the live queue cap, prints its summary as JSON and returns EXIT_OK
        - --count and --days default to 60 and 7, as Rick ruled; --dry-run draws and prints without writing or queueing
    """
    environ = os.environ if environ is None else environ
    now     = now or datetime.datetime.now( datetime.timezone.utc )
    out     = sys.stdout if out is None else out
    err     = sys.stderr if err is None else err
    parser  = argparse.ArgumentParser( prog="python -m lupin_mcp.reuse_shadow_backfill", description=__doc__.split( "\n\n" )[ 0 ] )
    parser.add_argument( "--seed", type=int, required=True )
    parser.add_argument( "--count", type=int, default=DEFAULT_COUNT )
    parser.add_argument( "--days", type=int, default=DEFAULT_DAYS )
    parser.add_argument( "--dry-run", action="store_true" )
    parser.add_argument( "--root" )
    args    = parser.parse_args( argv )
    if args.count < 1 or args.days < 1: parser.error( "--count and --days must be positive" )
    if not lt.read_enabled( reader=reader, key=rs.ENABLED_KEY ):
        print( json.dumps( { "ran": False, "reason": "switched off" }, sort_keys=True ), file=out )
        return EXIT_DISABLED
    root    = args.root or environ.get( "LUPIN_ROOT" ) or os.getcwd()
    from lupin_mcp import reuse_tools
    data    = reuse_tools.data_dir( root )
    log_dir = os.path.join( str( data ), "call-log" )
    if not os.path.isdir( log_dir ):
        print( f"reuse-shadow-backfill: no call log at {log_dir}", file=err )
        return EXIT_FAILED
    records, _bad = eg.merge_call_logs( log_dir )
    summary = backfill( data, records, now, args.count, args.days, args.seed, load or receipt_loader( data ),
                        max_pending=rs.pending_cap( reuse_ledger.ledger_path( root ) ), dry_run=args.dry_run )
    print( json.dumps( summary, sort_keys=True ), file=out )
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
