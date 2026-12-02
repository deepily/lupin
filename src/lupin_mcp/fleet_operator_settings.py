#!/usr/bin/env python3
"""
The operator's fleet settings, kept outside the deployed configuration file.

On the test VM every deploy brought back a fleet cap of 1 and skeleton crew on. The fleet panel
wrote into `src/conf/lupin-app.ini`, and a deploy resets that file to dev's copy.

So the panel also writes its value to a small JSON file in the flow-ratio folder. On the VM that
folder lives outside the checkout and is bind-mounted into the server container. Neither a deploy
nor a container recreate touches it.

How the two halves differ:

    - The writer is gated. It writes the file only when the loaded configuration block sets
      `cc session fleet operator settings persist = true`. Only the VM's block sets it, so the
      dev host never creates the file.
    - The readers are not gated. A value in the file wins over the INI wherever the file exists,
      so a host-side process on the VM honours it whatever block it loaded.

The INI value stays the default: a fresh VM has no file and reads the shipped 1 and true.
"""
import datetime
import json
import os
import sys

from typing import Any, Dict, Optional

from cosa.utils import atomic_json
from lupin_mcp import config_write_lock, fleet_cap_ini_io


PERSIST_KEY          = "cc session fleet operator settings persist"
SETTINGS_FILE_ENV    = "LUPIN_FLEET_OPERATOR_SETTINGS_FILE"
SKELETON_INI_ENV     = "LUPIN_SKELETON_CREW_INI"
SETTINGS_FILENAME    = "fleet-operator-settings.json"
CAP_FIELD            = "fleet_size_cap"
SKELETON_FIELD       = "skeleton_crew_enabled"
LOG_TAG              = "[FLEET-OPERATOR-SETTINGS]"


def settings_path() -> str:
    """
    The file that holds the operator's values.

    Ensures:
        - returns the value of LUPIN_FLEET_OPERATOR_SETTINGS_FILE when it is set and not empty
        - otherwise, when LUPIN_SKELETON_CREW_INI is set, returns that path plus
          `.operator.json`. A test server that flips a copy of the configuration file
          therefore never reads or writes the real operator file beside it
        - otherwise returns `fleet-operator-settings.json` in the write lock's folder, which
          is the flow-ratio folder outside the source tree
    """
    explicit = os.environ.get( SETTINGS_FILE_ENV )
    if explicit: return explicit
    skeleton_copy = os.environ.get( SKELETON_INI_ENV )
    if skeleton_copy: return f"{skeleton_copy}.operator.json"
    return os.path.join( config_write_lock.lock_dir(), SETTINGS_FILENAME )


def _say( detail: str ) -> None:
    """Print one tagged line to stderr and never fail because printing did."""
    try:
        print( f"{LOG_TAG} {detail}", file=sys.stderr, flush=True )
    except Exception:  # pragma: no cover - a closed stderr must not stop a spawn gate
        pass


def persistence_enabled( ini_path: str ) -> bool:
    """
    Whether the loaded configuration block asks for operator values to be kept in the file.

    Requires:
        - ini_path names the configuration file the writer edits

    Ensures:
        - True only when the key reads as the text true in the block this process loaded
        - False when the key is absent, defined ambiguously, not true, or the file is unreadable
        - never raises
    """
    raw = fleet_cap_ini_io.read_value_from_disk( ini_path, PERSIST_KEY )
    return raw is not None and raw.strip().lower() == "true"


def _load( quiet: bool = False ) -> Dict[ str, Any ]:
    """
    The file's contents as a dict.

    Ensures:
        - returns {} when the file is missing
        - returns {} when it is unreadable, is not JSON, or is not an object, and prints a tagged
          line then unless quiet is true
        - never raises
    """
    path = settings_path()
    if not os.path.exists( path ): return {}
    try:
        with open( path, "r", encoding="utf-8" ) as handle:
            record = json.load( handle )
    except ( OSError, ValueError ) as error:
        if not quiet: _say( f"could not read {path} ({type( error ).__name__}: {error}); using the configuration file." )
        return {}
    if not isinstance( record, dict ):
        if not quiet: _say( f"{path} does not hold a JSON object; using the configuration file." )
        return {}
    return record


def read_cap() -> Optional[ int ]:
    """
    The fleet cap the operator set, or None when the file does not answer.

    Ensures:
        - returns the stored cap when it is an integer of at least 1. A JSON boolean is not a cap
        - returns None when the file or the field is missing
        - returns None, with a tagged line, when the field holds anything else
        - never raises
    """
    record = _load()
    if CAP_FIELD not in record: return None
    value = record[ CAP_FIELD ]
    if isinstance( value, int ) and not isinstance( value, bool ) and value >= 1: return value
    _say( f"`{CAP_FIELD}` holds {value!r}, which is not a whole number of at least 1; using the configuration file." )
    return None


def read_skeleton( quiet: bool = False ) -> Optional[ bool ]:
    """
    The skeleton crew switch the operator set, or None when the file does not answer.

    Ensures:
        - returns the stored value when it is a JSON boolean
        - returns None when the file or the field is missing
        - returns None when the field holds anything else, with a tagged line unless quiet is true.
          The Stop hook asks quietly
        - never raises
    """
    record = _load( quiet )
    if SKELETON_FIELD not in record: return None
    value = record[ SKELETON_FIELD ]
    if isinstance( value, bool ): return value
    if not quiet: _say( f"`{SKELETON_FIELD}` holds {value!r}, which is not true or false; using the configuration file." )
    return None


def write_value( ini_path: str, field: str, value: Any, set_by: str,
                 now: Optional[ datetime.datetime ] = None ) -> bool:
    """
    Keep an operator's value in the file, when this process's block asks for it.

    Requires:
        - ini_path names the configuration file the caller has just written
        - field is CAP_FIELD with an int, or SKELETON_FIELD with a bool
        - set_by names the administrator

    Ensures:
        - returns False and writes nothing when persistence_enabled( ini_path ) is false
        - otherwise sets the field, `<field>_set_by` and `<field>_since`, keeps every other
          field, replaces the file atomically under the configuration write lock, and returns True
        - a file that cannot be parsed is replaced by one holding only this write

    Raises:
        - ValueError for an unknown field, or a value of the wrong type
        - OSError when the folder or the file cannot be written
    """
    if field == CAP_FIELD:
        if not isinstance( value, int ) or isinstance( value, bool ) or value < 1:
            raise ValueError( f"`{CAP_FIELD}` must be a whole number of at least 1, not {value!r}" )
    elif field == SKELETON_FIELD:
        if not isinstance( value, bool ):
            raise ValueError( f"`{SKELETON_FIELD}` must be true or false, not {value!r}" )
    else:
        raise ValueError( f"unknown field {field!r}; expected {CAP_FIELD!r} or {SKELETON_FIELD!r}" )
    if not persistence_enabled( ini_path ): return False
    moment = now if now is not None else datetime.datetime.now( datetime.timezone.utc )
    with config_write_lock.write_lock():
        record = _load()
        record[ field ]               = value
        record[ f"{field}_set_by" ]   = set_by
        record[ f"{field}_since" ]    = moment.astimezone().isoformat()
        atomic_json.write_json_atomic( settings_path(), record, indent=2, trailing_newline=True, fsync=True )
    return True
