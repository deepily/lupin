"""
The run register: one row per run, every question it asked, and each bug-fix boundary.

Every seat of a run writes the same file, so each write holds a file lock. A script writes it;
nothing in it is typed by hand.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import contextlib
import fcntl
import os

from cosa.agents.answer_sheet.sheet import append_record
from cosa.utils.jsonl_file import read_jsonl

REGISTER_FILE = "register.jsonl"
LOCK_FILE     = "register.lock"


@contextlib.contextmanager
def _locked( folder ):
    """Hold the folder's register lock for the length of the block."""
    os.makedirs( folder, exist_ok=True )
    with open( os.path.join( folder, LOCK_FILE ), "a", encoding="utf-8" ) as handle:
        fcntl.flock( handle, fcntl.LOCK_EX )
        try: yield
        finally: fcntl.flock( handle, fcntl.LOCK_UN )


def load_register( folder, run_id=None, row_type=None ):
    """
    Return the register's rows in the order written.

    Requires:
        - folder is the sheet folder

    Ensures:
        - returns [] when nothing has been written
        - run_id and row_type, when given, keep only the matching rows
    """
    rows = read_jsonl( os.path.join( folder, REGISTER_FILE ), missing_ok=True )
    return [ row for row in rows
             if ( run_id is None or row.get( "run_id" ) == run_id ) and ( row_type is None or row[ "type" ] == row_type ) ]


def record_ask( folder, run_row, ask_row, now ):
    """
    Append one asked question, writing the run's own row first when it has none.

    Requires:
        - run_row holds run_id and the run's settings; ask_row is a dict for this question
        - now is an ISO-8601 time

    Ensures:
        - the register holds exactly one row of type run for that run_id
        - appends a row of type ask with the run_id and time, and returns it
    """
    with _locked( folder ):
        path = os.path.join( folder, REGISTER_FILE )
        if not load_register( folder, run_row[ "run_id" ], "run" ):
            append_record( path, { **run_row, "type": "run", "recorded_at": now } )
        row = { **ask_row, "type": "ask", "run_id": run_row[ "run_id" ], "recorded_at": now }
        append_record( path, row )
    return row


def record_outcome( folder, run_id, outcome, now ):
    """
    Append the outcome of a run that already has a row.

    Raises:
        - ValueError when the register has no row for that run
    """
    row = { "type": "outcome", "run_id": run_id, "outcome": outcome, "recorded_at": now }
    with _locked( folder ):
        known = bool( load_register( folder, run_id, "run" ) )
        if known: append_record( os.path.join( folder, REGISTER_FILE ), row )
    if not known: raise ValueError( f"the register has no run {run_id!r}" )
    return row


def record_boundary( folder, note, commit, now ):
    """
    Append a boundary row: a bug fix promoted during the campaign.

    Ensures:
        - appends and returns { type: boundary, note, commit, recorded_at }
    """
    with _locked( folder ):
        row = { "type": "boundary", "note": note, "commit": commit, "recorded_at": now }
        append_record( os.path.join( folder, REGISTER_FILE ), row )
    return row
