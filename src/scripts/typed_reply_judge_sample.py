#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
Feed the typed-reply question pairs to the answer judge, and count its verdicts.

It calls no model. "sample" writes the judge's sample.jsonl from the saved pairs and their cards.
The judging is judge_validation.scoring's own run step. "summary" counts the verdicts it wrote.

    cd <tree> && export PYTHONPATH="$PWD/src"

    .venv/bin/python src/scripts/typed_reply_judge_sample.py sample \
        --pairs <question-pairs.jsonl> --archive <archive-copy.sqlite> --folder <new folder>
    python -m cosa.research.judge_validation.scoring run --folder <folder> --split
    .venv/bin/python src/scripts/typed_reply_judge_sample.py summary --folder <folder>
"""

import argparse
import json
import os
import sqlite3
import sys
import uuid

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

import cosa.research.preference_replay.scratch_db  # noqa: F401  registers the SQLite hooks for JSONB and Vector
from cosa.agents.prediction_engine.accuracy_comparators import asked_text
from cosa.research.preference_replay.archive_replay import locked_sessions, read_jsonl
from cosa.rest.postgres_models import Notification
from lupin_mcp.reuse_needset.report_rollup import share

SAMPLE_NAME   = "sample.jsonl"
VERDICTS_NAME = "verdicts.jsonl"


def judge_pairs( pairs, factory ):
    """
    Shape the saved pairs as the rows the judge reads.

    Requires:
        - pairs are rows of typed_reply_score's question-pairs file, each with id, field, actual and predicted
        - factory is a context-managed session factory over an archive holding those cards

    Ensures:
        - returns one { pair_id, notification_id, field_key, predicted_text, actual_text, asked } per pair, in order
        - asked is asked_text of the card for the pair's field, so the judge sees what validation showed it
        - no row carries a stance, so the split judge sends every pair to the judge, not the tagger

    Raises:
        - ValueError when a card is not in the archive
    """
    rows = []
    for pair in pairs:
        with factory() as session:
            found = session.get( Notification, uuid.UUID( pair[ "id" ] ) )
            card  = None if found is None else { "response_type": found.response_type, "message": found.message, "abstract": found.abstract, "options": found.response_options }
        if card is None: raise ValueError( f"card {pair[ 'id' ]} is not in the archive" )
        rows.append( { "pair_id": f"{pair[ 'id' ]}:{pair[ 'field' ]}", "notification_id": pair[ "id" ], "field_key": pair[ "field" ],
                       "predicted_text": pair[ "predicted" ], "actual_text": pair[ "actual" ], "asked": asked_text( card, pair[ "field" ] ) } )
    return rows


def summarise( sample, verdicts ):
    """
    Count the judge's verdicts over the sample.

    Requires:
        - sample is judge_pairs' result; verdicts are the judge's rows, each with pair_id and material

    Ensures:
        - returns { pairs, hits, unreadable, keeps_every_restriction, invents_nothing }
        - a hit is a verdict with material False; an unreadable verdict is counted apart and is never a hit

    Raises:
        - ValueError when the verdicts are not exactly one per sampled pair
    """
    if sorted( row[ "pair_id" ] for row in verdicts ) != sorted( row[ "pair_id" ] for row in sample ):
        raise ValueError( f"{len( verdicts )} verdicts do not match the {len( sample )} sampled pairs one for one" )
    read = [ row for row in verdicts if row[ "material" ] is not None ]
    return { "pairs": len( sample ), "hits": sum( 1 for row in read if not row[ "material" ] ), "unreadable": len( verdicts ) - len( read ),
             "keeps_every_restriction" : sum( 1 for row in read if row[ "keeps_every_restriction" ] ),
             "invents_nothing"         : sum( 1 for row in read if row[ "invents_nothing" ] ) }


def main( argv=None, out=print ):
    """
    Write the judge's sample, or count its verdicts, from the command line.

    Requires:
        - argv is a list of arguments or None; "sample" needs --pairs and --archive

    Ensures:
        - "sample" opens the archive read-only, writes SAMPLE_NAME in --folder and returns 0
        - "summary" prints each count of summarise with its 95% Wilson interval, labelled provisional, and returns 0

    Raises:
        - FileExistsError if the folder holds a sample already
        - ValueError for "sample" without its two inputs, and as judge_pairs and summarise do
    """
    parser = argparse.ArgumentParser( description="Judge sample for the typed-reply question pairs" )
    parser.add_argument( "step", choices=( "sample", "summary" ) )
    parser.add_argument( "--folder", required=True )
    parser.add_argument( "--pairs" )
    parser.add_argument( "--archive" )
    args   = parser.parse_args( argv )
    target = os.path.join( args.folder, SAMPLE_NAME )
    if args.step == "summary":
        got = summarise( read_jsonl( target ), read_jsonl( os.path.join( args.folder, VERDICTS_NAME ) ) )
        out( "provisional: the judge is not validated for typed free-text replies" )
        for name in ( "hits", "keeps_every_restriction", "invents_nothing" ): out( f"{name}: {share( got[ name ], got[ 'pairs' ] )}" )
        out( f"unreadable: {got[ 'unreadable' ]}" )
        return 0
    if args.pairs is None or args.archive is None: raise ValueError( "sample needs --pairs and --archive" )
    engine = create_engine( "sqlite://", creator=lambda: sqlite3.connect( f"file:{os.path.abspath( args.archive )}?mode=ro", uri=True, check_same_thread=False ), poolclass=StaticPool )
    rows   = judge_pairs( read_jsonl( args.pairs ), locked_sessions( engine ) )
    engine.dispose()
    os.makedirs( args.folder, exist_ok=True )
    with open( target, "x", encoding="utf-8" ) as handle:
        for row in rows: handle.write( json.dumps( row ) + "\n" )
    out( f"{len( rows )} pairs written to {target}" )
    return 0


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is what the tests drive
    sys.exit( main() )
