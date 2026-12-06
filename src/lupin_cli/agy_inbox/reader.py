#!/usr/bin/env python3
"""
Read the AGY inbox: print entries newer than the last-read mark, then move the mark.

AGY runs this about every two minutes. Each entry is printed as one JSON line on stdout,
so the caller can parse it. With nothing new it prints nothing and exits 0.

Run:
    PYTHONPATH=$LUPIN_ROOT/src python -m lupin_cli.agy_inbox.reader [--inbox PATH] [--mark PATH] [--peek]
"""

import argparse
import json
import os
import sys

from lupin_cli.agy_inbox import DEFAULT_INBOX_PATH, DEFAULT_MARK_PATH


def read_mark( mark_path ):
    """
    Return the saved last-read time stamp.

    Requires:
        - mark_path is a file path, present or not

    Ensures:
        - returns the stripped file content, or None when the file is absent or blank
    """
    try:
        with open( mark_path, encoding="utf-8" ) as handle:
            value = handle.read().strip()
    except FileNotFoundError:
        return None
    return value or None


def write_mark( mark_path, value ):
    """
    Save the last-read time stamp atomically.

    Requires:
        - value is a non-empty ISO-8601 string

    Ensures:
        - mark_path holds value; a crash mid-write leaves the old mark, never half of one
    """
    os.makedirs( os.path.dirname( mark_path ) or ".", exist_ok=True )
    temp_path = f"{mark_path}.tmp"
    with open( temp_path, "w", encoding="utf-8" ) as handle:
        handle.write( value + "\n" )
    os.replace( temp_path, mark_path )


def new_entries( inbox_path, mark ):
    """
    Return the inbox entries received after the mark, oldest first.

    Requires:
        - inbox_path is a file path, present or not
        - mark is an ISO-8601 string in the listener's format, or None for "everything"

    Ensures:
        - a missing inbox returns []
        - a trailing line with no newline is skipped: the listener may still be writing it,
          and it is picked up on the next read
        - a line that does not parse is reported on stderr and skipped
        - entries compare on received_at; the listener's fixed-width UTC format makes
          string order equal time order
    """
    try:
        with open( inbox_path, encoding="utf-8" ) as handle:
            lines = handle.readlines()
    except FileNotFoundError:
        return []
    entries = []
    for number, line in enumerate( lines, start=1 ):
        if not line.endswith( "\n" ): continue
        try:
            entry = json.loads( line )
            received_at = entry[ "received_at" ]
        except ( json.JSONDecodeError, KeyError, TypeError ) as e:
            print( f"agy-inbox: skipping line {number}: {e!r}", file=sys.stderr )
            continue
        if mark is None or received_at > mark: entries.append( entry )
    return entries


def main( argv=None ):
    """
    Print new entries as JSON lines and move the mark past the newest one.

    Requires:
        - argv is an argument list, or None for sys.argv

    Ensures:
        - with --peek the mark is never moved
        - otherwise the mark moves to the newest printed received_at (the maximum, not the
          last line), only after printing
        - returns 0
    """
    parser = argparse.ArgumentParser( description="Print AGY-inbox entries newer than the last-read mark." )
    parser.add_argument( "--inbox", default=DEFAULT_INBOX_PATH, help=f"Inbox file (default: {DEFAULT_INBOX_PATH})" )
    parser.add_argument( "--mark", default=DEFAULT_MARK_PATH, help=f"Last-read mark file (default: {DEFAULT_MARK_PATH})" )
    parser.add_argument( "--peek", action="store_true", help="Print new entries without moving the mark" )
    args = parser.parse_args( argv )

    entries = new_entries( args.inbox, read_mark( args.mark ) )
    for entry in entries:
        print( json.dumps( entry, ensure_ascii=False ) )
    sys.stdout.flush()
    if entries and not args.peek:
        write_mark( args.mark, max( entry[ "received_at" ] for entry in entries ) )
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point; main() is tested directly
    raise SystemExit( main() )
