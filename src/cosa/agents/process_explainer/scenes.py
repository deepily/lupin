"""
The scene file of a process explainer video, and the one reader that checks it.

A scene file is JSON. It holds the grid, the states of the chart, the elements and arrows on it, and the
scenes in order with their narration lines. Every field is described in
src/docs/wiki/capabilities/process-explainer.md.

The reader returns the file's own data, unchanged, so a caller can edit it and save it again. A field that was
left out stays out. An element without a width or a height is one cell wide or high.
"""

import itertools
import math
import os

import cosa.utils.util as cu
from cosa.rest.routers._scope_registry import resolve_in_scope
from lupin_mcp.demo_video.compose import split_sentences
from lupin_mcp.demo_video.demo_script import ScriptError

KINDS           = ( "section", "reviewer", "cell", "finding", "card", "person", "group" )
MOTIONS         = ( "build", "trace", "morph", "still" )
MAX_LINE_LENGTH = 140   # what fits in the space every chart leaves clear for the caption

# What a field may hold: a test, and the words that say what it wants.
TEXT        = ( lambda value: isinstance( value, str ) and bool( value.strip() ), "must be text, and not blank" )
TEXTS       = ( lambda value: isinstance( value, list ) and all( TEXT[ 0 ]( item ) for item in value ), "must be a list of text" )
WHOLE       = ( lambda value: type( value ) is int and value >= 1, "must be a whole number, 1 or more" )
SECONDS     = ( lambda value: type( value ) in ( int, float ) and 0 < value < math.inf, "must be a number above 0" )
YES_NO      = ( lambda value: isinstance( value, bool ), "must be true or false" )
OBJECT      = ( lambda value: isinstance( value, dict ), "must be an object" )
LIST        = ( lambda value: isinstance( value, list ), "must be a list" )
FILLED_LIST = ( lambda value: isinstance( value, list ) and bool( value ), "must be a list with at least one entry" )
KIND        = ( lambda value: value in KINDS, f"must be one of {', '.join( KINDS )}" )
MOTION      = ( lambda value: value in MOTIONS, f"must be one of {', '.join( MOTIONS )}" )

# The fields of each object: those it must have, then those it may have.
FILE_FIELDS  = ( { "title": TEXT, "explainer": TEXT, "target_seconds": SECONDS, "grid": OBJECT, "misreadings": TEXTS, "states": TEXTS,
                   "elements": OBJECT, "arrows": OBJECT, "scenes": FILLED_LIST },
                 { "speaker": TEXT, "title_card": OBJECT, "closing_card": OBJECT } )
GRID_FIELDS  = ( { "columns": WHOLE, "rows": WHOLE }, {} )
CARD_FIELDS  = ( { "heading": TEXT }, { "lines": TEXTS } )
PLACE_FIELDS = ( { "column": WHOLE, "row": WHOLE, "label": TEXT, "kind": KIND }, { "width": WHOLE, "height": WHOLE, "splits_from": TEXT } )
ARROW_FIELDS = ( { "name": TEXT, "from": TEXT, "to": TEXT }, { "label": TEXT } )
SCENE_FIELDS = ( { "name": TEXT, "motion": MOTION, "state": TEXT, "shows": TEXTS, "quote": TEXT, "lines": FILLED_LIST },
                 { "route": TEXTS, "scale_note": YES_NO } )
LINE_FIELDS  = ( { "text": TEXT }, { "on": TEXTS } )


def load_scenes( path, repos ):
    """
    Read a scene file and check it.

    Requires:
        - path names the scene file
        - repos is as check_scenes takes it

    Ensures:
        - returns the file's data, unchanged

    Raises:
        - ScriptError when the file cannot be read or is not JSON, or as check_scenes raises it
    """
    try:
        data = cu.get_file_as_json( path )
    except ( OSError, ValueError ) as error:
        raise ScriptError( f"cannot read the scene file {path}: {error}" ) from error
    return check_scenes( data, repos )


def check_scenes( data, repos ):
    """
    Check the data of a scene file and return it.

    Requires:
        - data is what json.load returned
        - repos maps each repo's name to its ScopeConfig: build_scope_registry gives it in the server, and a
          caller on the host passes the one repo its scene file is in

    Ensures:
        - returns data, unchanged, when every field is as the format wants it and the explainer exists

    Raises:
        - ScriptError listing every problem, one per line; each names the scene, element or field it is in
    """
    problems = []
    top      = _read_fields( data, "the scene file", FILE_FIELDS, problems )
    grid     = _read_fields( top[ "grid" ], "grid", GRID_FIELDS, problems ) if "grid" in top else {}
    for card in ( "title_card", "closing_card" ):
        if card in top: _read_fields( top[ card ], card, CARD_FIELDS, problems )
    if "explainer" in top:
        try:
            find_explainer( top[ "explainer" ], repos )
        except ScriptError as error:
            problems.append( str( error ) )

    states = top.get( "states" )
    if states is not None and ( len( states ) not in ( 1, 2 ) or len( set( states ) ) != len( states ) ):
        problems.append( "states must hold one name, or two different names" )
    elements = top.get( "elements", {} )
    if not states:
        # With no usable list, the states are the ones the elements name, so one fault is not reported as many.
        states = list( dict.fromkeys( state for entry in elements.values() if isinstance( entry, dict ) for state in entry ) )
    places = _read_places( elements, states, grid, problems )
    if "arrows" in top: _check_arrows( top[ "arrows" ], places, problems )

    names, before = set(), None
    for number, entry in enumerate( top.get( "scenes", [] ), start=1 ):
        scene = _check_scene( entry, number, before, places, problems )
        name  = scene.get( "name" )
        if name in names: problems.append( f"scene {number} repeats the name '{name}'" )
        if name is not None: names.add( name )
        before = scene.get( "state" )
    if problems: raise ScriptError( "\n".join( problems ) )
    return data


def find_explainer( explainer, repos ):
    """
    Find the explainer a scene file names.

    Requires:
        - explainer is `<repo>/<path>`, the shape the doc viewer uses
        - repos is as check_scenes takes it

    Ensures:
        - returns the file's real path, inside its repo

    Raises:
        - ScriptError when the repo is not in repos, the path leaves its repo, or no file is there
    """
    repo, _, inside = explainer.partition( "/" )
    if repo not in repos:
        raise ScriptError( f"explainer '{explainer}' is in the repo '{repo}', which Lupin does not serve here" )
    try:
        path = resolve_in_scope( repos[ repo ], inside )
    except ValueError as error:
        raise ScriptError( f"explainer '{explainer}' has a path that leaves the repo '{repo}'" ) from error
    if not os.path.isfile( path ): raise ScriptError( f"explainer '{explainer}' does not exist" )
    return path


def _read_fields( entry, where, fields, problems ):
    """
    Check an object's field names and the sort of value each one holds.

    Requires:
        - where names the object in a message
        - fields is a pair of dicts, the required fields and the optional ones, each name with its test and its words

    Ensures:
        - returns a dict of the fields that passed, so a later check never meets a value of the wrong sort
        - adds one message to problems for each missing, unknown or wrong field
    """
    if not isinstance( entry, dict ):
        problems.append( f"{where} must be an object" )
        return {}
    required, optional = fields
    known = { **required, **optional }
    sound = {}
    problems += [ f"{where} is missing the field '{name}'" for name in required if name not in entry ]
    for name, value in entry.items():
        if name not in known:
            problems.append( f"{where} has an unknown field '{name}'" )
        elif not known[ name ][ 0 ]( value ):
            problems.append( f"{where}: '{name}' {known[ name ][ 1 ]}" )
        else:
            sound[ name ] = value
    return sound


def _read_places( elements, states, grid, problems ):
    """
    Check where every element stands in each state.

    Requires:
        - elements is the file's object of elements, and grid holds its columns and rows where they are sound

    Ensures:
        - returns { state: { element: ( kind, box ) } }; box is ( left, top, right, bottom ) in cells, with the
          right and bottom edges outside it, or None when the place is not sound
        - adds a message to problems for each fault, naming the element and the state
    """
    places = { state: {} for state in states }
    for name, entry in elements.items():
        if not isinstance( entry, dict ) or not entry:
            problems.append( f"element '{name}' must be an object with a place in at least one state" )
            continue
        for state, place in entry.items():
            if state not in places:
                problems.append( f"element '{name}' has a place in '{state}', which is not in states" )
                continue
            where  = f"element '{name}' in state '{state}'"
            sound  = _read_fields( place, where, PLACE_FIELDS, problems )
            source = sound.get( "splits_from" )
            box    = None
            if source is not None and ( source == name or source not in elements ):
                problems.append( f"{where} splits from '{source}', which is not another element" )
            if "column" in sound and "row" in sound:
                box = ( sound[ "column" ], sound[ "row" ], sound[ "column" ] + sound.get( "width", 1 ), sound[ "row" ] + sound.get( "height", 1 ) )
                if box[ 2 ] - 1 > grid.get( "columns", math.inf ) or box[ 3 ] - 1 > grid.get( "rows", math.inf ):
                    problems.append( f"{where} reaches outside the grid" )
            places[ state ][ name ] = ( sound.get( "kind" ), box )
    return places


def _check_arrows( arrows, places, problems ):
    """
    Check the arrows of every state.

    Requires:
        - arrows is the file's object of arrows, and places is what _read_places returned

    Ensures:
        - adds a message to problems for a state with no list, a bad field, a name used twice in one state, and an
          end that has no place in the arrow's state
    """
    sound = _read_fields( arrows, "arrows", ( { state: LIST for state in places }, {} ), problems )
    for state, entries in sound.items():
        names = set()
        for number, entry in enumerate( entries, start=1 ):
            where = f"arrow {number} in state '{state}'"
            arrow = _read_fields( entry, where, ARROW_FIELDS, problems )
            name  = arrow.get( "name" )
            if name in names: problems.append( f"{where} repeats the name '{name}'" )
            if name is not None: names.add( name )
            for end in ( "from", "to" ):
                if end in arrow and arrow[ end ] not in places[ state ]:
                    problems.append( f"{where} goes {end} '{arrow[ end ]}', which is not an element of that state" )


def _check_scene( entry, number, before, places, problems ):
    """
    Check one scene against the chart and the scene before it.

    Requires:
        - before is the state of the scene before this one, or None when there is none or it is not sound
        - places is what _read_places returned

    Ensures:
        - returns the scene's sound fields
        - adds a message to problems for each fault, naming the scene
    """
    named = isinstance( entry, dict ) and TEXT[ 0 ]( entry.get( "name" ) )
    where = f"scene '{entry[ 'name' ]}'" if named else f"scene {number}"
    scene = _read_fields( entry, where, SCENE_FIELDS, problems )
    state = scene.get( "state" )
    shows = scene.get( "shows", [] )
    if state is not None and state not in places: problems.append( f"{where} is in the state '{state}', which is not in states" )

    if scene.get( "motion" ) == "morph":
        if len( places ) < 2:
            problems.append( f"{where} is a morph, which needs two states, and the file has one" )
        elif before is None or before == state:
            problems.append( f"{where} is a morph, so the scene before it must be in the other state" )
    if "motion" in scene and scene[ "motion" ] != "trace" and "route" in entry:
        problems.append( f"{where} has a route, which only a trace may have" )
    if scene.get( "motion" ) == "trace" and not entry.get( "route" ): problems.append( f"{where} is a trace, so it needs a route" )
    problems += [ f"{where} has '{name}' in its route but not in its shows" for name in scene.get( "route", [] ) if name not in shows ]

    if state in places:
        here      = places[ state ]
        problems += [ f"{where} shows '{name}', which is not an element of the state '{state}'" for name in shows if name not in here ]
        solid     = [ ( name, *here[ name ] ) for name in dict.fromkeys( shows ) if name in here and here[ name ][ 1 ] is not None ]
        for ( one, kind, box ), ( two, other_kind, other ) in itertools.combinations( solid, 2 ):
            overlap = box[ 0 ] < other[ 2 ] and other[ 0 ] < box[ 2 ] and box[ 1 ] < other[ 3 ] and other[ 1 ] < box[ 3 ]
            if overlap and not { kind, other_kind } & { "group", None }: problems.append( f"{where} shows '{one}' and '{two}' in the same place" )

    for count, line in enumerate( scene.get( "lines", [] ), start=1 ):
        _check_line( line, f"{where}, line {count}", shows, problems )
    return scene


def _check_line( entry, where, shows, problems ):
    """
    Check one line of narration.

    Requires:
        - where names the scene and the line, and shows is the scene's list of elements

    Ensures:
        - adds a message to problems for a bad field, a text that is too long or holds more than one sentence, and
          an element that is not in shows
        - what one sentence is, is what the composer voices as one clip
    """
    line = _read_fields( entry, where, LINE_FIELDS, problems )
    text = line.get( "text", "" )
    if len( text ) > MAX_LINE_LENGTH: problems.append( f"{where} is {len( text )} characters long, and the most is {MAX_LINE_LENGTH}" )
    if len( split_sentences( text ) ) > 1: problems.append( f"{where} holds more than one sentence" )
    problems += [ f"{where} has '{name}' in its on list but not in the scene's shows" for name in line.get( "on", [] ) if name not in shows ]
