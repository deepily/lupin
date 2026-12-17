"""The scene list a demo's clarification rounds produce, saved as scenes.json."""

import json
import os
from pathlib import Path

SCENES_NAME = "scenes.json"


def build_scene_list( demo_id, brief, understanding, answers, rounds ):
    """
    Build the scene list.

    Requires:
        - understanding is the last round's, and answers are the choices made on its card
        - rounds is how many cards were sent

    Ensures:
        - returns a dict with the demo id, brief, audience, length target, rounds, the free text left unused and one scene per kept facet then per kept extra
        - each scene has its number from 1, name, what it shows and whether it was a facet or an extra
    """
    shows  = { item.name: item.shows for item in understanding.facets + understanding.extras }
    scenes = [ { "number": 0, "name": name, "shows": shows[ name ], "kind": "facet" } for name in answers.kept_facets ]
    scenes += [ { "number": 0, "name": name, "shows": shows[ name ], "kind": "extra" } for name in answers.kept_extras ]
    for number, scene in enumerate( scenes, start=1 ): scene[ "number" ] = number
    return {
        "demo_id"       : demo_id,
        "brief"         : brief,
        "summary"       : understanding.summary,
        "audience"      : answers.audience,
        "length_seconds": answers.length_secs,
        "rounds"        : rounds,
        "notes"         : answers.added,
        "scenes"        : scenes,
    }


def write_scene_list( directory, scene_list ):
    """
    Save the scene list beside the demo.

    Requires:
        - directory is the demo's folder

    Ensures:
        - writes scenes.json there, whole or not at all
        - returns the path

    Raises:
        - OSError when the file cannot be written
    """
    target  = Path( directory ) / SCENES_NAME
    partial = target.with_name( SCENES_NAME + ".part" )
    partial.write_text( json.dumps( scene_list, indent=2 ) + "\n", encoding="utf-8" )
    os.replace( partial, target )
    return target
