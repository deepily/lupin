#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
File a task row when an untested class of the answer judge can be validated again.

The judge was validated on yes answers only. This check counts what has arrived since then for each
other class. The owner's own answers and the live baseline forecasts are read from the database, in a
read-only transaction. Eligible pairs are built and filtered by the same code the draw used.

Whether a forecast is wrong or right needs a label, which this check does not have. So each class is
an estimate: the labelled count of the validation, plus what arrived times the share that validation
measured. The constants are in src/conf/judge-revalidation.json. A row is filed once for each class.

Run it from the repository root, or through its job-registry entry:

    LUPIN_ROOT="$PWD" PYTHONPATH="$PWD/src" .venv/bin/python src/scripts/judge_revalidation_check.py --dry-run
"""

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import sys
from fractions import Fraction

from sqlalchemy import text

import cosa.utils.util as cu
import arm_forecast_pairs
from cosa.agents.prediction_engine import context_baseline
from cosa.repo.symindex.librarian_tick import LiveStore
from cosa.research.judge_validation import draw, scoring
from cosa.research.preference_replay.cohorts import answer_source_of
from cosa.rest.postgres_models import Notification, PredictionArmForecast
from cosa.utils import hook_link_tick
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.utils.notification_utils import extract_qualifier_comment
from lupin_mcp import job_summary_adapters as jsa

CONFIG_PATH   = "/src/conf/judge-revalidation.json"
STATE_PATH    = "/io/jobs/judge-revalidation/state.json"
JOB           = "judge-revalidation"
LOCK_NAME     = "run.lock"
ROW_PRIORITY  = "P5"      # the store lets a worker file only at P5, and a stamp with no session id reads as a worker
LIVE_ARM      = context_baseline.ARM
FULL_ARM      = arm_forecast_pairs.FULL_BASELINE
ARRIVALS      = ( "no", "neither", "multiple_choice", "open_ended", "open_ended_batch" )
FILER_TOOL    = "judge-revalidation check"
MANAGER       = "cheech"
KEY_PREFIX    = "epic:answer-signal-revalidate-"
EXIT_FAILED   = 1


def load_config( root ):
    """
    Read the committed constants of the estimate.

    Requires:
        - CONFIG_PATH under root holds a JSON object with cutoff and classes

    Ensures:
        - returns the object, with cutoff as an aware datetime

    Raises:
        - OSError when the file cannot be read, ValueError when it is not JSON or the cutoff has no offset
    """
    config = cu.get_file_as_json( root + CONFIG_PATH )
    config[ "cutoff" ] = datetime.datetime.fromisoformat( config[ "cutoff" ] )
    if config[ "cutoff" ].tzinfo is None: raise ValueError( "the cutoff needs an offset" )
    return config


def read_cards( session, cutoff, owner_email ):
    """
    Read the cards the owner answered after the cutoff.

    Requires:
        - session is a database session; cutoff is an aware datetime; owner_email is the owner's account

    Ensures:
        - returns { card id: { response_type, actual_value, options } } for the four judged card types
        - keeps only an answer given by that account in the user interface, with a string value that is neither blank nor cancelled
    """
    kinds = arm_forecast_pairs.CHOICE_TYPES + arm_forecast_pairs.OPEN_TYPES
    cards = {}
    for row in session.query( Notification ).filter( Notification.responded_at > cutoff, Notification.response_type.in_( kinds ) ):
        if answer_source_of( row.response_value, row.response_options ) != "human": continue
        value, who = row.response_value.get( "value" ), row.response_value.get( "answered_by" ) or {}
        if who.get( "account_email" ) != owner_email or not isinstance( value, str ) or value.strip() in ( "", draw.CANCELLED ): continue
        cards[ str( row.id ) ] = { "response_type": row.response_type, "actual_value": value, "options": row.response_options }
    return cards


def read_forecasts( session, cards ):
    """
    Read the live baseline's full-answer forecasts of the choice cards.

    Requires:
        - cards is read_cards's answer

    Ensures:
        - returns [ ( card id, FULL_ARM, forecast ) ] for yes/no and multiple-choice cards only
        - a stored forecast without a qualification block is not a full answer reply and is left out
    """
    wanted = { card_id for card_id, card in cards.items() if card[ "response_type" ] in arm_forecast_pairs.CHOICE_TYPES }
    rows   = session.query( PredictionArmForecast ).filter( PredictionArmForecast.arm == LIVE_ARM )
    return [ ( str( row.notification_id ), FULL_ARM, row.forecast ) for row in rows
             if str( row.notification_id ) in wanted and isinstance( row.forecast, dict ) and "qualification" in row.forecast ]


def eligible_pairs( cards, forecasts ):
    """
    Build the pairs the judge would be asked about, with the draw's own filters.

    Requires:
        - cards is read_cards's answer; forecasts is read_forecasts's

    Ensures:
        - returns the rows of arm_forecast_pairs.make_pairs that draw.eligible keeps
    """
    pairs, key = arm_forecast_pairs.make_pairs( cards, forecasts, { FULL_ARM: "live" } )
    return draw.eligible( pairs, key, { card_id: { "answer": card[ "actual_value" ] } for card_id, card in cards.items() } )[ 0 ]


def class_estimate( spec, number ):
    """
    Estimate one class from what has arrived.

    Requires:
        - spec is one entry of the config's classes; number is its eligible pairs or its new cards, as spec's count says

    Ensures:
        - returns { counted, unit, estimates, fires }
        - each estimate is the labelled count plus number times pairs_per_card (1 when None) times the share, per truth class
        - fires is True when the smallest estimate is at least scoring.MIN_PER_CLASS, compared exactly
    """
    per_card  = Fraction( *spec[ "pairs_per_card" ] ) if spec[ "pairs_per_card" ] else 1
    exact     = { truth: spec[ "labelled" ][ truth ] + number * per_card * Fraction( *share ) for truth, share in spec[ "share" ].items() }
    return { "counted": number, "unit": "eligible pairs" if spec[ "count" ] == "pairs" else "answered cards",
             "estimates": { truth: round( float( value ), 1 ) for truth, value in exact.items() },
             "fires": min( exact.values() ) >= scoring.MIN_PER_CLASS }


def count_classes( classes, cards, pairs ):
    """
    Estimate every class of the config.

    Requires:
        - classes is the config's classes; cards is read_cards's; pairs is eligible_pairs's

    Ensures:
        - returns { class name: class_estimate's answer }
        - a class that counts pairs counts those of its card type, and of its stance when it names one
        - a class that counts cards counts the answered cards of its type
    """
    counts = {}
    for name, spec in classes.items():
        if spec[ "count" ] == "cards": number = sum( 1 for card in cards.values() if card[ "response_type" ] == spec[ "response_type" ] )
        else: number = sum( 1 for pair in pairs if pair[ "response_type" ] == spec[ "response_type" ] and spec[ "stance" ] in ( None, pair.get( "stance" ) ) )
        counts[ name ] = class_estimate( spec, number )
    return counts


def arrival_buckets( cards ):
    """
    Group the cards whose arrival rate is reported.

    Requires:
        - cards is read_cards's answer

    Ensures:
        - returns { name: sorted card ids } for every name the arrival report lists
        - no and neither are the yes/no cards whose answer takes that stance
    """
    buckets = { name: [] for name in ARRIVALS }
    for card_id, card in cards.items():
        kind = card[ "response_type" ]
        name = extract_qualifier_comment( card[ "actual_value" ] )[ 0 ] if kind == "yes_no" else kind
        if name in buckets: buckets[ name ].append( card_id )
    return { name: sorted( ids ) for name, ids in buckets.items() }


def arrivals( buckets, state, cutoff, now ):
    """
    Report how many cards arrived since the last run, and per week since the cutoff.

    Requires:
        - buckets is arrival_buckets's; state is the last run's { last_run, seen } or {}; cutoff and now are aware datetimes

    Ensures:
        - returns { since, new, total, per_week }, since being the last run's time, or the cutoff on a first run
        - new counts the ids the last run had not seen
        - per_week is None when less than a day has passed since the cutoff
    """
    seen  = set( state.get( "seen", [] ) )
    weeks = ( now - cutoff ).total_seconds() / ( 7 * 86400 )
    return { "since"    : state.get( "last_run", cutoff.isoformat() ),
             "new"      : { name: len( set( ids ) - seen ) for name, ids in buckets.items() },
             "total"    : { name: len( ids ) for name, ids in buckets.items() },
             "per_week" : { name: round( len( ids ) / weeks, 1 ) if weeks >= 1 / 7 else None for name, ids in buckets.items() } }


def row_payload( name, result, report ):
    """
    Write the task row that asks for the validation to be run again.

    Requires:
        - name is a class name "<card type>:<class>"; result is class_estimate's; report is the run's report

    Ensures:
        - returns the create payload at ROW_PRIORITY, keyed KEY_PREFIX and the class name
        - the body gives the count, the estimates, the arrivals, the pass line and the floor, and says an estimate is not a label
    """
    kind, which = name.split( ":" )
    figures     = ", ".join( f"{truth} about {value}" for truth, value in sorted( result[ "estimates" ].items() ) )
    body        = "\n".join( [
        f"Class {name} has reached {scoring.MIN_PER_CLASS} pairs by estimate.",
        f"Counted exactly: {result[ 'counted' ]} {result[ 'unit' ]} since {report[ 'cutoff' ]}. Estimated labelled pairs, validation included: {figures}.",
        f"Cards new since {report[ 'arrivals' ][ 'since' ]}: {json.dumps( report[ 'arrivals' ][ 'new' ], sort_keys=True )}. Run date {report[ 'run_at' ]}.",
        f"Re-run the judge validation for {kind} under the same {scoring.PASS_FLOOR:.2f} raw-rate line and the same {scoring.MIN_PER_CLASS}-pair floor per truth class, both fixed before the draw.",
        f"An estimate is not a label: label the pairs before judging, and if a class is under {scoring.MIN_PER_CLASS} after labelling, report judge not validated.",
        "Constants of the estimate: src/conf/judge-revalidation.json.",
    ] )
    return { "item_class": "task", "project": "lupin", "accountable_manager": MANAGER, "priority": ROW_PRIORITY,
             "correlation_key": KEY_PREFIX + name.replace( ":", "-" ).replace( "_", "-" ),
             "title": f"[LUPIN] Answer-signal experiment · Re-run the judge validation for {kind}: {which} reached {scoring.MIN_PER_CLASS} pairs (estimated)",
             "body": body }


class RevalidationStore( LiveStore ):
    """
    The librarian tick's store adapter, filing under this check's own name.

    Requires:
        - the arguments are LiveStore's

    Ensures:
        - a create is filed by the row's manager persona with FILER_TOOL in brackets, under the standing authority
    """

    filer_tool = FILER_TOOL


def file_rows( store, report ):
    """
    File one row for each firing class that has none.

    Requires:
        - store answers query_all( key ) and create( payload ) with ( ok, status, body ); report is the run's report

    Ensures:
        - returns the class names filed now
        - a class whose key already has a row, in any state, is not filed again

    Raises:
        - RuntimeError when the store refuses or cannot answer a call
    """
    filed = []
    for name, result in report[ "classes" ].items():
        if not result[ "fires" ]: continue
        payload          = row_payload( name, result, report )
        ok, status, body = store.query_all( payload[ "correlation_key" ] )
        if not ok: raise RuntimeError( f"could not look for the row of {name}: {status} {body}" )
        if body[ "tasks" ]: continue
        ok, status, body = store.create( payload )
        if not ok: raise RuntimeError( f"could not file the row of {name}: {status} {body}" )
        filed.append( name )
    return filed


def build_report( config, cards, pairs, state, now ):
    """
    Put one run's figures together.

    Requires:
        - config is load_config's; cards, pairs and state are as read; now is an aware datetime

    Ensures:
        - returns { run_at, cutoff, classes, arrivals }
    """
    return { "run_at": now.isoformat( timespec="seconds" ), "cutoff": config[ "cutoff" ].isoformat(),
             "classes": count_classes( config[ "classes" ], cards, pairs ),
             "arrivals": arrivals( arrival_buckets( cards ), state, config[ "cutoff" ], now ) }


def live_store():
    """
    Build the store adapter on the hooks' task-store client.

    Ensures:
        - returns a RevalidationStore over the configured server and the outbound key
    """
    from lupin_cli.claude_code.hooks.lib import task_store_client
    from lupin_cli.claude_code.hooks.lib.task_store_settings import load_task_store_settings
    return RevalidationStore( load_task_store_settings(), task_store_client.read_api_key(), task_store_client )


@contextlib.contextmanager
def live_sessions():
    """
    Open the live database for reading only.

    Ensures:
        - yields a session in a read-only transaction, rolled back on the way out
    """
    from cosa.rest.db.database import get_db
    with get_db() as session:
        session.execute( text( "SET TRANSACTION READ ONLY" ) )
        try: yield session
        finally: session.rollback()


def main( argv=None, sessions=live_sessions, make_store=live_store, environ=None, now=None, out=print ):
    """
    Run the check once.

    Requires:
        - the environment names the configuration and the owner's account is the configured notification recipient

    Ensures:
        - prints the report, files the rows of the firing classes, writes the state file and the job summary, and returns 0
        - --dry-run prints the report and files and writes nothing, and takes no lock
        - while another run holds the lock this one says so, does nothing and returns 0
        - returns EXIT_FAILED when no owner account is configured or the store fails, and leaves the state file as it was
    """
    parser = argparse.ArgumentParser( description="Re-validation trigger of the answer judge." )
    parser.add_argument( "--dry-run", action="store_true", help="count and print; file and write nothing" )
    args    = parser.parse_args( argv )
    environ = os.environ if environ is None else environ
    now     = now or datetime.datetime.now( datetime.timezone.utc )
    root    = cu.get_project_root()
    config  = load_config( root )
    owner   = hook_link_tick._notify_target( environ )
    if not owner:
        out( "judge-revalidation: no owner account is configured, so nothing was counted" )
        return EXIT_FAILED
    folder = os.path.dirname( root + STATE_PATH )
    if not args.dry_run: os.makedirs( folder, exist_ok=True )
    # one run at a time from the first read to the state write, so two runs cannot both find no row and both file one
    with contextlib.nullcontext() if args.dry_run else open( os.path.join( folder, LOCK_NAME ), "a" ) as lock:
        if lock is not None:
            try: fcntl.flock( lock, fcntl.LOCK_EX | fcntl.LOCK_NB )
            except BlockingIOError:
                out( "judge-revalidation: another run holds the lock, so this one exits" )
                return 0
        state = load_json_dict( root + STATE_PATH )
        with sessions() as session:
            cards     = read_cards( session, config[ "cutoff" ], owner )
            forecasts = read_forecasts( session, cards )
        report = build_report( config, cards, eligible_pairs( cards, forecasts ), state, now )
        out( json.dumps( report, indent=2, sort_keys=True ) )
        code = 0
        if not args.dry_run:
            try: filed = file_rows( make_store(), report )
            except RuntimeError as error:
                out( f"judge-revalidation: {error}" )
                code = EXIT_FAILED
            else:
                seen = sorted( one for ids in arrival_buckets( cards ).values() for one in ids )
                write_json_atomic( root + STATE_PATH, { "last_run": report[ "run_at" ], "seen": seen, "report": report, "filed": filed }, indent=2, trailing_newline=True )
                new, weekly = report[ "arrivals" ][ "new" ], report[ "arrivals" ][ "per_week" ]
                figures     = ", ".join( f"{name} {new[ name ]} ({'no weekly rate yet' if weekly[ name ] is None else f'{weekly[ name ]} a week'})" for name in ARRIVALS )
                jsa.report( folder, JOB, now, "clean", environ=environ,
                            evidence=f"new cards since {report[ 'arrivals' ][ 'since' ]}: {figures}; rows filed: {', '.join( filed ) or 'none'}" )
                out( f"judge-revalidation: filed {len( filed )} row(s): {', '.join( filed ) or 'none'}" )
    return code


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit( main() )
