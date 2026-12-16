"""
The boundary file: what each freeze point added or replaced, written by script.

Nobody types this file. It is rebuilt whole from the sheet and the freeze points each time,
so it cannot drift from them.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import json
import os

from cosa.agents.answer_sheet.freeze import load_freezes
from cosa.agents.answer_sheet.sheet import load_entries

BOUNDARY_FILE = "boundary.json"


def _value( entry ):
    """Return the short value a reader compares: the kind, and the action when the kind has one."""
    return { "kind" : entry[ "kind" ], "action" : entry[ "action" ] }


def boundary_rows( entries, freezes ):
    """
    Return one row per freeze point: hash, date, judge change, entries added and replaced.

    Requires:
        - entries and freezes are as load_entries and load_freezes return them

    Ensures:
        - an entry counts in the window ( previous cut, this cut ]
        - a replacing entry is listed under replaced, with the old and the new value
        - every other entry in the window is listed under added
    """
    by_id    = { entry[ "entry_id" ] : entry for entry in entries }
    rows     = []
    previous = { "upto_seq" : 0, "judge" : None }
    for record in freezes:
        window   = entries[ previous[ "upto_seq" ] : record[ "upto_seq" ] ]
        added    = [ entry[ "entry_id" ] for entry in window if entry[ "replaces" ] is None ]
        replaced = [ { "entry_id" : entry[ "entry_id" ], "decision_id" : entry[ "decision_id" ], "replaces" : entry[ "replaces" ],
                       "old" : _value( by_id[ entry[ "replaces" ] ] ), "new" : _value( entry ) }
                     for entry in window if entry[ "replaces" ] is not None ]
        rows.append( { "name" : record[ "name" ], "hash" : record[ "hash" ], "cut_at" : record[ "cut_at" ],
                       "judge_changed" : record[ "judge" ] != previous[ "judge" ], "added" : added, "replaced" : replaced } )
        previous = record
    return rows


def write_boundary( folder ):
    """
    Rebuild the boundary file from the folder's sheet and freeze points, and return its path.

    Ensures:
        - the file holds { "freeze_points" : boundary_rows( ... ) } as indented json
        - a previous boundary file is replaced whole
    """
    path = os.path.join( folder, BOUNDARY_FILE )
    rows = boundary_rows( load_entries( folder ), load_freezes( folder ) )
    with open( path, "w", encoding="utf-8" ) as handle:
        json.dump( { "freeze_points" : rows }, handle, indent=2, ensure_ascii=False )
        handle.write( "\n" )
    return path
