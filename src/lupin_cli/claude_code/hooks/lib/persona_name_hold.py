"""
A short hold on a re-spun seat's persona name, so its successor can claim it.

A reap frees the name at once, and the allocator cannot know a successor is coming. Another
spawn could then draw the name, and messages sent to it would reach the wrong seat. The reap
writes one hold per re-spun persona. The allocator leaves a held name out of its draws, and
clears the hold when somebody asks for that name.

A hold is one JSON file beside the session bridges, named `name-hold-<slug>.json`, and it
lives 900 seconds. It is separate from the re-spin credit, which the launcher spends before
the successor asks for a name.

Known limit: another manager that asks for a held name by name still gets it.
"""
import json
import time

from pathlib import Path
from typing import List, Optional, Set

from lupin_cli.claude_code.hooks.lib.session_bridge import atomic_write_json
from lupin_mcp.persona_normalization import canonical_persona_key, persona_slug

HOLD_TTL_SECONDS = 900
FILE_PREFIX      = "name-hold-"


def _path_for( folder: Path, persona: str ) -> Path:
    """The hold file for one persona. The slug holds only letters, digits and hyphens."""
    return Path( folder ) / f"{FILE_PREFIX}{persona_slug( persona )}.json"


def write_name_holds( folder: Path, personas: List[ str ], manager_session_id: str, now: Optional[ float ] = None ) -> List[ str ]:
    """
    Hold each persona name for its successor.

    Requires:
        - folder is the sessions folder
        - personas names seats that were actually killed and are coming back

    Ensures:
        - writes one file per persona, replacing an older hold on the same name
        - skips a name with no letters or digits
        - returns the slugs whose file was written, in order
        - never raises on a write that fails
    """
    written = []
    for persona in personas:
        key = canonical_persona_key( persona )
        if not key:
            continue
        record = { "persona": key, "manager_session_id": manager_session_id,
                   "held_ts": time.time() if now is None else now }
        if atomic_write_json( _path_for( folder, key ), record ):
            written.append( persona_slug( key ) )
    return written


def held_name_keys( folder: Path, now: Optional[ float ] = None ) -> Set[ str ]:
    """
    The canonical keys of the names held right now.

    Ensures:
        - includes a name whose hold is 0 to HOLD_TTL_SECONDS old
        - ignores a hold that is expired, unreadable, garbled, dated in the future or dated
          with anything but a number, however large
        - a missing folder holds nothing
        - never raises
    """
    moment = time.time() if now is None else now
    held   = set()
    for path in Path( folder ).glob( f"{FILE_PREFIX}*.json" ):
        try:
            record = json.loads( path.read_text( encoding="utf-8" ) )
            key    = canonical_persona_key( record[ "persona" ] )
            stamp  = record[ "held_ts" ]
        except ( OSError, ValueError, TypeError, KeyError ):
            continue
        if isinstance( stamp, bool ) or not isinstance( stamp, ( int, float ) ):
            continue
        # The stamp is only compared, never subtracted: a huge int would overflow a float.
        if key and moment - HOLD_TTL_SECONDS <= stamp <= moment:
            held.add( key )
    return held


def release_name_hold( folder: Path, persona: str ) -> bool:
    """
    Clear the hold on a name.

    Ensures:
        - returns True when a hold file was removed
        - returns False when there was none or it could not be removed
        - never raises
    """
    try:
        _path_for( folder, persona ).unlink()
    except OSError:
        return False
    return True
