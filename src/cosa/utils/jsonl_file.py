"""
Read a JSON Lines file whole, and append one record to it.

The doc-lint tools, the reuse need-set and the duplicate-check filer each read a spool or
ledger file this way. The reader lives here once, so they agree on blank lines, on a missing
file and on a line that is not JSON.
"""

import json
import os


def append_jsonl( path, record ):
    """
    Append one record as a JSON line, creating the file and its folder when absent.

    Requires:
        - path is a writable file path
        - record is JSON-serialisable

    Ensures:
        - the file gains exactly one line, ending in a newline, written in one call
        - lines already in the file are left as they were
    """
    os.makedirs( os.path.dirname( path ) or ".", exist_ok=True )
    line = json.dumps( record, ensure_ascii=False ) + "\n"
    with open( path, "a", encoding="utf-8" ) as handle:
        handle.write( line )


def read_jsonl( path, missing_ok=False ):
    """
    Return the records of a JSON Lines file, skipping blank lines.

    Requires:
        - path is a str or path-like naming the file
        - missing_ok is a bool

    Ensures:
        - returns the parsed value of every non-blank line, in file order
        - returns [] for a missing file when missing_ok is True
        - splits lines on the newline character only, so a raw U+2028 inside a string stays in its record

    Raises:
        - FileNotFoundError for a missing file when missing_ok is False
        - json.JSONDecodeError for a non-blank line that is not JSON
    """
    try:
        with open( path, encoding="utf-8" ) as f:
            return [ json.loads( line ) for line in f if line.strip() ]
    except FileNotFoundError:
        if missing_ok: return []
        raise
