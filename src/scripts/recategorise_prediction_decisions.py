#!/usr/bin/env python3
"""
Re-categorise the stored prediction cases with the whole-word classifier.

Report only by default. It writes nothing unless you pass `--write`.
Run it before turning on `prediction engine whole word classifier enabled`, so stored cases and new asks
carry categories from one rule.

The decision proxy stores its rows in the same table, with engineering categories, so a row it wrote is skipped.
Such a row has no response type, or "proxy" as its answer source.

An open_ended_batch case is skipped. It stores its question texts, while a live ask is categorised from its
message. Re-reading the stored text would give a category no live ask gets.

Usage:
    PYTHONPATH=src python src/scripts/recategorise_prediction_decisions.py             # report only
    PYTHONPATH=src python src/scripts/recategorise_prediction_decisions.py --write     # dump, then rewrite
    ... --write --dump-path /some/file.jsonl                                           # choose the dump file
"""

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

import cosa.utils.util as cu
from cosa.agents.prediction_engine.config import RESPONSE_TYPE_OPEN_ENDED_BATCH
from cosa.agents.prediction_engine.notification_category_classifier import NotificationCategoryClassifier
from cosa.rest.db.vector_store_models import PredictionDecision


def recategorise( session, write=False, dump_path=None ):
    """
    Count the cases the whole-word classifier moves, and write the moves when asked.

    Requires:
        - session is an open SQLAlchemy session
        - dump_path names a file when write is True

    Ensures:
        - returns ( counts, moves ): counts has selected, changes, unchanged and skipped:<reason>, plus dumped on a
          write run; moves maps ( old category, new category ) to a count
        - a decision-proxy row, one with no response_type or answer_source "proxy", is skipped and keeps its category
        - a case with no question, or an open_ended_batch case, is skipped and keeps its category
        - writes only with write True; then dumps each changing row's id and old category to dump_path, flushed to
          disk, before any category is set, and commits once

    Raises:
        - ValueError if write is True and dump_path is None
        - OSError when the dump cannot be written, FileExistsError when dump_path already exists; no category is then changed
    """
    if write and dump_path is None: raise ValueError( "a write run needs a dump_path" )
    classifier            = NotificationCategoryClassifier( whole_word=True )
    rows                  = session.query( PredictionDecision ).all()
    counts, moves, planned = Counter( selected=len( rows ) ), Counter(), []
    for row in rows:
        if not row.response_type or row.answer_source == "proxy":
            counts[ "skipped:proxy_row" ] += 1
            continue
        if row.response_type == RESPONSE_TYPE_OPEN_ENDED_BATCH:
            counts[ "skipped:batch_key" ] += 1
            continue
        if not row.question:
            counts[ "skipped:no_question" ] += 1
            continue
        category, _ = classifier.classify( row.question )
        if category == row.category:
            counts[ "unchanged" ] += 1
            continue
        counts[ "changes" ] += 1
        moves[ ( row.category, category ) ] += 1
        planned.append( ( row, category ) )
    if not write: return counts, moves
    os.makedirs( os.path.dirname( os.path.abspath( dump_path ) ), exist_ok=True )
    with open( dump_path, "x", encoding="utf-8" ) as out:   # "x": an earlier dump is the only record of its old categories
        for row, _ in planned: out.write( json.dumps( { "id": row.id, "category": row.category } ) + "\n" )
        out.flush()
        os.fsync( out.fileno() )
    counts[ "dumped" ] = len( planned )
    for row, category in planned: row.category = category
    session.commit()
    return counts, moves


def main( argv=None, session_factory=None ):
    """
    Run from the command line and print the counts and the category moves.

    Requires:
        - argv is a list of arguments or None; session_factory is a context manager factory or None for the live database

    Ensures:
        - report only unless --write is given; a write run dumps to --dump-path or a stamped file under io/
        - returns 0
    """
    parser = argparse.ArgumentParser( description="Re-categorise stored prediction cases with the whole-word classifier.", allow_abbrev=False )
    parser.add_argument( "--write", action="store_true", help="dump the old categories, then store the new ones; without it nothing is written" )
    parser.add_argument( "--dump-path", default=None, help="the dump file for --write; default io/recategorise-<UTC stamp>.jsonl" )
    args = parser.parse_args( argv )
    if session_factory is None:
        from cosa.rest.db.database import get_db as session_factory
    dump_path = args.dump_path
    if args.write and dump_path is None:
        dump_path = os.path.join( cu.get_project_root(), "io", f"recategorise-{datetime.now( timezone.utc ).strftime( '%Y%m%dT%H%M%SZ' )}.jsonl" )
    with session_factory() as session:
        counts, moves = recategorise( session, write=args.write, dump_path=dump_path )
    print( f"mode: {'WRITE' if args.write else 'report only'}" )
    for key in sorted( counts ): print( f"{key:32} {counts[ key ]}" )
    for ( old, new ), count in sorted( moves.items(), key=lambda item: ( -item[ 1 ], str( item[ 0 ] ) ) ): print( f"{old} -> {new}: {count}" )
    if args.write: print( f"dump file: {dump_path}" )
    return 0


if __name__ == "__main__":
    sys.exit( main() )
