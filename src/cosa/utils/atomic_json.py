"""
Atomic file writers and JSON readers shared by the arbiter and the explainer.

The hook library under `lupin_cli/claude_code/hooks/lib` keeps its own copies, because
a hook must not import `cosa`.
"""

import json
import os
import stat
import uuid
from pathlib import Path

_UNSET = object()


def write_json_atomic( path, data, indent=None, trailing_newline=False, sort_keys=False, fsync=False ) -> None:
    """
    Write `data` to `path` as JSON, replacing the file whole.

    Requires:
        - path is a path-like or string
        - data is JSON-serialisable, or str() of each non-serialisable value is acceptable
        - indent is None for compact JSON, or the spaces per level
        - sort_keys is a bool
        - fsync is a bool

    Ensures:
        - with fsync true the temp file is flushed to disk before the rename, so a crash cannot leave the renamed file empty
        - the file holds exactly `data`, one newline after it when trailing_newline is true
        - with sort_keys true every object's keys are written in sorted order, so equal data gives equal bytes
        - the parent directory is created if absent
        - the write is atomic: a temp file named with a per-writer pid and uuid is
          written, then renamed over the target, so concurrent writers never share a
          temp path and a reader sees the old file or the new one
        - `data` is serialised before any file is opened, and the temp file is removed if
          the write or the rename fails, so a failed write leaves the old file and no stray
          temp file

    Raises:
        - OSError if the target directory cannot be created or written; it is never swallowed
        - TypeError or ValueError if `data` cannot be serialised; the target is untouched
    """
    text = json.dumps( data, default=str, indent=indent, sort_keys=sort_keys ) + ( "\n" if trailing_newline else "" )
    write_bytes_atomic( path, text.encode( "utf-8" ), fsync=fsync )


def write_bytes_atomic( path, content, keep_mode=False, fsync=False ) -> None:
    """
    Replace a file with `content` in one move.

    Requires:
        - path is a path-like or string, and content is bytes
        - keep_mode and fsync are bools
        - with keep_mode true the file at path already exists

    Ensures:
        - the file holds exactly `content`, and a reader sees the old bytes or the new, never half
        - the parent directory is created if absent
        - with keep_mode true the new file has the old file's permission bits; otherwise the umask decides them
        - with fsync true the temp file is flushed to disk before the rename
        - the temp file is named with a per-writer pid and uuid, and is removed if the write or the rename fails

    Raises:
        - OSError if the file cannot be written or moved into place; the old file is untouched
    """
    path = Path( path )
    path.parent.mkdir( parents=True, exist_ok=True )
    tmp  = path.parent / f"{path.name}.{os.getpid()}-{uuid.uuid4().hex}.tmp"
    try:
        if keep_mode: tmp.touch( mode=0o600 )   # never wider than the old file while it is being written
        with open( tmp, "wb" ) as f:
            f.write( content )
            if fsync:
                f.flush()
                os.fsync( f.fileno() )
        if keep_mode: tmp.chmod( stat.S_IMODE( path.stat().st_mode ) )
        tmp.replace( path )
    except BaseException:
        tmp.unlink( missing_ok=True )
        raise


def load_json_section( path, key ) -> dict:
    """
    Read one top-level dict section from a JSON file.

    Requires:
        - path is a path-like or string
        - key is the name of the section

    Ensures:
        - returns the dict stored under `key`
        - returns {} when the file is absent, unreadable, not valid JSON, not a JSON
          object, or holds a non-dict under `key`; it never raises
    """
    try:
        with open( path, "r", encoding="utf-8" ) as fh:
            data = json.load( fh )
        section = data.get( key ) if isinstance( data, dict ) else None
        return section if isinstance( section, dict ) else {}
    except ( OSError, ValueError ):
        return {}


def load_json_dict( path, default=_UNSET ):
    """
    Read a JSON file whose top level is an object.

    Requires:
        - path is a path-like or string

    Ensures:
        - returns the dict in the file
        - returns `default` when the file is absent, unreadable, not valid JSON, or not a
          JSON object; `default` is {} when the caller gives none
        - never raises
    """
    fallback = {} if default is _UNSET else default
    try:
        with open( path, "r", encoding="utf-8" ) as fh:
            data = json.load( fh )
    except ( OSError, ValueError ):
        return fallback
    return data if isinstance( data, dict ) else fallback
