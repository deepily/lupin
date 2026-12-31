"""Mark one folder as trusted in an account's .claude.json."""

import json
from pathlib import Path

from cosa.utils.atomic_json import load_json_dict, write_bytes_atomic


def trust_tree( home, tree ):
    """
    Mark one tree as trusted in the account's .claude.json, so no trust question stops it.

    Requires:
        - home is the account's home folder and tree the folder a session will start in

    Ensures:
        - the file's entry for tree has hasTrustDialogAccepted true; every other entry and key is kept
        - the file keeps its mode, a new file is readable by the account only, and no copy is wider while it is written

    Raises:
        - ValueError, with the file untouched, when it exists and is not the shape of a .claude.json
        - OSError when the file cannot be written
    """
    path = Path( home ) / ".claude.json"
    kept = path.exists()
    data = load_json_dict( path, None ) if kept else {}
    try:
        data.setdefault( "projects", {} ).setdefault( str( tree ), {} )[ "hasTrustDialogAccepted" ] = True
    except ( AttributeError, TypeError ) as error:
        raise ValueError( f"{path} cannot be read as a claude settings file, so the tree was not trusted" ) from error
    if not kept: path.touch( mode=0o600 )
    write_bytes_atomic( path, json.dumps( data, indent=2 ).encode( "utf-8" ), keep_mode=True )
