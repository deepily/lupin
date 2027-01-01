"""
The server's record of what each person typed in the explainer viewer.

A scene file can claim any name in `written_by` or `key_point_by`. The Submit door records
what was really typed. A checker trusts a name only when this record holds the same text under
the same person.
"""
import json

from cosa.agents.demo_narration import video_folder as folders

RECORD_NAME = "typed-sentences.jsonl"


def record_typed( entries, project_root=None ):
    """
    Add typed sentences to the record, one line of JSON each.

    Requires:
        - entries is a list of ( text, person ) pairs of non-empty strings

    Ensures:
        - each pair is appended to the record under the demo videos folder; nothing already there is changed
        - an empty list writes nothing

    Raises:
        - OSError when the record cannot be written
    """
    if not entries: return
    root = folders.demo_root( project_root )
    root.mkdir( parents=True, exist_ok=True )
    with open( root / RECORD_NAME, "a", encoding="utf-8" ) as f:
        f.write( "".join( json.dumps( { "text": text, "by": person } ) + "\n" for text, person in entries ) )


def read_typed( project_root=None ):
    """
    Give the recorded ( text, person ) pairs.

    Ensures:
        - returns a set, empty when there is no record or it cannot be read
        - a line that is not a recorded pair is passed over, so nothing is trusted on its strength
    """
    try:
        rows = ( folders.demo_root( project_root ) / RECORD_NAME ).read_text( encoding="utf-8" ).split( "\n" )
    except ( OSError, UnicodeDecodeError ):
        return set()
    found = set()
    for row in rows:
        try:
            entry = json.loads( row )
            found.add( ( str( entry[ "text" ] ), str( entry[ "by" ] ) ) )
        except ( ValueError, KeyError, TypeError ):
            continue
    return found
