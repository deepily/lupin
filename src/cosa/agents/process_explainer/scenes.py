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
import re

import cosa.utils.util as cu
from cosa.agents.podcast_generator.state import VOICE_TYPE_BY_SPEAKER
from cosa.rest.routers._scope_registry import _is_secrets_path_for_scope, _is_whitelisted_in_scope, landed_relative_path, resolve_in_scope
from lupin_mcp.demo_video.compose import MARK_LIKE_RE, split_sentences
from lupin_mcp.demo_video.demo_script import ScriptError

PROCESS_KINDS      = ( "section", "reviewer", "cell", "finding", "card", "person", "group", "blackbox" )
ARCHITECTURE_KINDS = ( "service", "store", "process", "outside" )   # a program, a database, a running activity, and something nobody here runs
KINDS              = PROCESS_KINDS + ARCHITECTURE_KINDS
STATUSES           = ( "built, switched off", "planned" )
NO_DETAIL_KINDS    = ( "group", "person" )   # a group frames others, and a person has a figure beside the label
MOTIONS         = ( "build", "trace", "morph", "still" )
LINE_SPEAKERS   = ( "Maria", "Mr. Radio" )   # the two voices a line may name; a line that names none has the narrator
MAX_LINE_LENGTH = 140   # what fits in the space every chart leaves clear for the caption
_MAX_PAUSE_SECONDS   = 10   # the longest silence a scene may ask for after its last sentence
MAX_KEY_POINT_LENGTH = 60

# Control characters but tabs and line breaks, halves of an emoji, and the two codes that are no character.
# An SVG cannot hold most of them, and half an emoji cannot be written as UTF-8.
_BAD_CHARACTER = re.compile( "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]" )

# What a field may hold: a test, and the words that say what it wants.
_TEXT        = ( lambda value: isinstance( value, str ) and bool( value.strip() ), "must be text, and not blank" )
_NAME        = ( lambda value: _TEXT[ 0 ]( value ) and re.fullmatch( r"[\w -]+", value ) is not None,
                 "must hold only letters, digits, spaces, dashes and underscores, and not be blank" )   # it names files
_TEXTS       = ( lambda value: isinstance( value, list ) and all( _TEXT[ 0 ]( item ) for item in value ), "must be a list of text" )
_SHOWN       = ( lambda value: _TEXTS[ 0 ]( value ) and bool( value ), "must be a list of text with at least one entry" )
_WHOLE       = ( lambda value: type( value ) is int and value >= 1, "must be a whole number, 1 or more" )
_SECONDS     = ( lambda value: type( value ) in ( int, float ) and 0 < value < math.inf, "must be a number above 0" )
_PAUSE       = ( lambda value: type( value ) in ( int, float ) and 0 <= value <= _MAX_PAUSE_SECONDS, f"must be a number from 0 to {_MAX_PAUSE_SECONDS}" )
_KEY_POINT   = ( lambda value: _TEXT[ 0 ]( value ) and len( value ) <= MAX_KEY_POINT_LENGTH and value.splitlines() == [ value ],
                 f"must be one line of text, not blank, of at most {MAX_KEY_POINT_LENGTH} characters" )
_YES_NO      = ( lambda value: isinstance( value, bool ), "must be true or false" )
_OBJECT      = ( lambda value: isinstance( value, dict ), "must be an object" )
_LIST        = ( lambda value: isinstance( value, list ), "must be a list" )
_STATUS      = ( lambda value: value in STATUSES, "must be " + " or ".join( f'"{status}"' for status in STATUSES ) )
_CODE        = ( lambda value: isinstance( value, str ) and re.fullmatch( r"[A-Za-z0-9_-]+:[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*", value ) is not None,
                 "must be a repo, a colon and a dotted name, such as repo:package.module.function" )
_SETTING     = ( lambda value: isinstance( value, dict ) and bool( value ) and all( _TEXT[ 0 ]( key ) and _TEXT[ 0 ]( item ) for key, item in value.items() ),
                 "must be an object of at least one setting, each a key and its value as text" )
_PIN         = ( lambda value: isinstance( value, str ) and re.fullmatch( r"[0-9a-f]{10}", value ) is not None, "must be 10 lowercase hex digits" )
_PINS        = ( lambda value: isinstance( value, dict ) and all( _CODE[ 0 ]( code ) and _PIN[ 0 ]( pin ) for code, pin in value.items() ),
                 "must be an object of code names, each with a pin of 10 lowercase hex digits" )
_FILLED_LIST = ( lambda value: isinstance( value, list ) and bool( value ), "must be a list with at least one entry" )
_KIND        = ( lambda value: value in KINDS, f"must be one of {', '.join( KINDS )}" )
_MOTION      = ( lambda value: value in MOTIONS, f"must be one of {', '.join( MOTIONS )}" )
_SPEAKER     = ( lambda value: isinstance( value, str ) and value.lower() in VOICE_TYPE_BY_SPEAKER,
                 f"must be a podcast voice, one of {', '.join( VOICE_TYPE_BY_SPEAKER )}" )

_LINE_SPEAKER = ( lambda value: value in LINE_SPEAKERS, "must be " + " or ".join( f'"{speaker}"' for speaker in LINE_SPEAKERS ) )

# The fields of each object: those it must have, then those it may have.
_FILE_FIELDS  = ( { "title": _TEXT, "explainer": _TEXT, "target_seconds": _SECONDS, "grid": _OBJECT, "misreadings": _TEXTS, "states": _TEXTS,
                    "elements": _OBJECT, "arrows": _OBJECT, "scenes": _FILLED_LIST },
                  { "speaker": _SPEAKER, "title_card": _OBJECT, "closing_card": _OBJECT, "pins": _PINS } )
_GRID_FIELDS  = ( { "columns": _WHOLE, "rows": _WHOLE }, { "canvas": _OBJECT } )
_CANVAS_FIELDS = ( { "width": _WHOLE, "height": _WHOLE }, { "captions": _YES_NO } )
_CARD_FIELDS  = ( { "heading": _TEXT }, { "lines": _TEXTS } )
_TITLE_FIELDS = ( { "heading": _TEXT }, { "lines": _TEXTS, "topic": _TEXT } )   # a topic sentence gives the video its spoken opening
_PLACE_FIELDS = ( { "column": _WHOLE, "row": _WHOLE, "label": _TEXT, "kind": _KIND }, { "width": _WHOLE, "height": _WHOLE, "splits_from": _TEXT, "detail": _SHOWN, "status": _STATUS, "source": _OBJECT } )
_ARROW_FIELDS = ( { "name": _TEXT, "from": _TEXT, "to": _TEXT }, { "label": _TEXT, "two_way": _YES_NO, "status": _STATUS, "source": _OBJECT } )
_SOURCE_FIELDS = ( {}, { "code": _CODE, "setting": _SETTING, "quote": _TEXT } )
_SCENE_FIELDS = ( { "name": _NAME, "motion": _MOTION, "state": _TEXT, "shows": _SHOWN, "quote": _TEXT, "lines": _FILLED_LIST },
                  { "route": _TEXTS, "scale_note": _YES_NO, "view": _SHOWN, "dot": _YES_NO, "dim": _YES_NO,
                    "pause": _PAUSE, "key_point": _KEY_POINT, "key_point_page": _YES_NO, "key_point_by": _TEXT } )
_LINE_FIELDS  = ( { "text": _TEXT }, { "on": _TEXTS, "written_by": _TEXT, "speaker": _LINE_SPEAKER } )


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
    except ( OSError, ValueError, RecursionError ) as error:
        raise ScriptError( f"cannot read the scene file {path}: {error}" ) from error
    return check_scenes( data, repos )


def check_scenes( data, repos ):
    """
    Check the data of a scene file and return it.

    Requires:
        - data is what json.load returned
        - repos maps each repo's name to its ScopeConfig: build_scope_registry gives it in the server, and a
          caller on the host passes the one repo its scene file is in, with the manifest load_manifest_for_scope
          reads, because without one every folder is served

    Ensures:
        - returns data, unchanged, when every field is as the format wants it and the explainer exists

    Raises:
        - ScriptError listing every problem, one per line; each names the scene, element or field it is in
        - ScriptError listing only the texts with a bad character, when there are any, so no other message repeats one
    """
    problems = _find_bad_characters( data )
    if problems: raise ScriptError( "\n".join( problems ) )
    top      = _read_fields( data, "the scene file", _FILE_FIELDS, problems )
    grid     = _read_fields( top[ "grid" ], "grid", _GRID_FIELDS, problems ) if "grid" in top else {}
    if "canvas" in grid: _read_fields( grid[ "canvas" ], "canvas", _CANVAS_FIELDS, problems )
    for card in ( "title_card", "closing_card" ):
        if card in top: _read_fields( top[ card ], card, _TITLE_FIELDS if card == "title_card" else _CARD_FIELDS, problems )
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
    if "pins" in top: _check_pins( top[ "pins" ], elements, top.get( "arrows" ), problems )

    names, before = set(), None
    for number, entry in enumerate( top.get( "scenes", [] ), start=1 ):
        scene = _check_scene( entry, number, before, places, problems )
        name  = scene.get( "name" )
        if name in names: problems.append( f"scene {number} repeats the name '{name}'" )
        if name is not None: names.add( name )
        before = scene
    if problems: raise ScriptError( "\n".join( problems ) )
    return data


def read_sources( data ):
    """
    List the `source` of every element place and arrow, with where each one is.

    Requires:
        - data is a scene file that passed check_scenes

    Ensures:
        - returns ( where, source ) pairs, elements first and then arrows, in file order
        - where is "element 'a' in state 'now'" or "arrow 1 in state 'now'"
        - a place or an arrow with no `source` adds nothing
    """
    found = []
    for name, entry in data.get( "elements", {} ).items():
        for state, place in entry.items():
            if "source" in place: found.append( ( f"element '{name}' in state '{state}'", place[ "source" ] ) )
    for state, arrows in data.get( "arrows", {} ).items():
        for number, arrow in enumerate( arrows, start=1 ):
            if "source" in arrow: found.append( ( f"arrow {number} in state '{state}'", arrow[ "source" ] ) )
    return found


def list_said( scene ):
    """
    List what a scene says to the viewer: its spoken lines, then the key point it shows.

    Requires:
        - scene is a scene of a file that passed check_scenes

    Ensures:
        - returns the scene's own lines, and after them, when it has a key point, { "text", "key_point": True } with
          its writer as written_by when key_point_by names one
        - the checks number a scene's entries in this order, from 1
    """
    if "key_point" not in scene: return scene[ "lines" ]
    writer = { "written_by": scene[ "key_point_by" ] } if "key_point_by" in scene else {}
    return [ *scene[ "lines" ], { "text": scene[ "key_point" ], "key_point": True, **writer } ]


def find_explainer( explainer, repos ):
    """
    Find the explainer a scene file names.

    Requires:
        - explainer is `<repo>/<path>`, the shape the doc viewer uses
        - repos is as check_scenes takes it

    Ensures:
        - returns the real path of a .md file inside its repo
        - the file is judged by where the path lands, so a link cannot lead to a secret or to another kind of file

    Raises:
        - ScriptError when the repo is not in repos, the path leaves its repo, it lands inside a .git folder, on
          a file the doc viewer would not serve or on one that is not .md, or no file is there
    """
    repo, _, inside = explainer.partition( "/" )
    if repo not in repos:
        raise ScriptError( f"explainer '{explainer}' is in the repo '{repo}', which Lupin does not serve here" )
    try:
        path = resolve_in_scope( repos[ repo ], inside )
    except ValueError as error:
        raise ScriptError( f"explainer '{explainer}' has a path that leaves the repo '{repo}'" ) from error
    landed = landed_relative_path( path, repos[ repo ].root )
    if ".git" in landed.split( "/" ): raise ScriptError( f"explainer '{explainer}' is inside a .git folder" )
    if _is_secrets_path_for_scope( repos[ repo ], landed ): raise ScriptError( f"explainer '{explainer}' is a file the doc viewer refuses to show" )
    if not _is_whitelisted_in_scope( repos[ repo ], landed ): raise ScriptError( f"explainer '{explainer}' is outside the folders the doc viewer serves" )
    if not landed.endswith( ".md" ): raise ScriptError( f"explainer '{explainer}' is not a .md file" )
    if not os.path.isfile( path ): raise ScriptError( f"explainer '{explainer}' does not exist" )
    return path


def _find_bad_characters( data ):
    """
    Find every text and name with a control character or half an emoji in it.

    Requires:
        - data is what json.load returned, of any shape and depth

    Ensures:
        - returns one message for each, in the file's order; it says where the text is, counting lists from 1, and
          gives the first such character as a code
    """
    found, waiting = [], [ ( "", "", data ) ]
    while waiting:
        where, name, value = waiting.pop()
        bad = _BAD_CHARACTER.search( name + value if isinstance( value, str ) else name )
        if bad: found.append( f"{where} holds the character U+{ord( bad[ 0 ] ):04X}, which cannot be shown or spoken" )
        entries = value.items() if isinstance( value, dict ) else enumerate( value, start=1 ) if isinstance( value, list ) else ()
        before  = f"{where} > " if where else ""
        waiting += reversed( [ ( before + _BAD_CHARACTER.sub( lambda part: f"[U+{ord( part[ 0 ] ):04X}]", str( key ) ), str( key ), entry ) for key, entry in entries ] )
    return found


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


def _is_architecture( elements ):
    """
    Say whether any element of a file has a place of an architecture kind.

    Requires:
        - elements is the file's object of elements, in any shape

    Ensures:
        - returns True when some place names a kind in ARCHITECTURE_KINDS
        - a place that is not an object, or has no kind, counts for nothing
    """
    return any( isinstance( place, dict ) and place.get( "kind" ) in ARCHITECTURE_KINDS
                for entry in elements.values() if isinstance( entry, dict ) for place in entry.values() )


def _read_source( entry, sound, where, problems ):
    """
    Check where an element's place or an arrow says its claim comes from.

    Requires:
        - entry is the place or arrow as the file holds it, and sound is the dict of fields _read_fields passed for it
        - where names it in a message

    Ensures:
        - adds a message to problems for a source field that is not an object, is empty, has an unknown field, or has a field of the wrong sort
        - adds a message to problems for a status with no setting in its source, and none when the source was already refused as not an object
        - checks the shape of a code name, a setting and a quote, never whether the code or the words exist
    """
    if "source" in sound:
        _read_fields( sound[ "source" ], f"{where} source", _SOURCE_FIELDS, problems )
        if not sound[ "source" ]: problems.append( f"{where}: 'source' holds none of code, setting or quote" )
    refused = isinstance( entry, dict ) and "source" in entry and "source" not in sound
    if "status" in sound and not refused and "setting" not in sound.get( "source", {} ):
        problems.append( f"{where} has a status, so its source needs a setting" )


def _read_places( elements, states, grid, problems ):
    """
    Check where every element stands in each state.

    Requires:
        - elements is the file's object of elements, and grid holds its columns and rows where they are sound

    Ensures:
        - returns { state: { element: ( kind, box, source ) } }; box is ( left, top, right, bottom ) in cells, with
          the right and bottom edges outside it, and source is the element it splits from; each is None when it is
          left out or not sound
        - adds a message to problems for each fault, naming the element and the state
        - in a file where any element has an architecture kind, a place that is not a group and has no source is a fault
    """
    places       = { state: {} for state in states }
    architecture = _is_architecture( elements )
    for name, entry in elements.items():
        if not name.strip(): problems.append( "an element has a blank name" )
        if not isinstance( entry, dict ) or not entry:
            problems.append( f"element '{name}' must be an object with a place in at least one state" )
            continue
        for state, place in entry.items():
            if state not in places:
                problems.append( f"element '{name}' has a place in '{state}', which is not in states" )
                continue
            where  = f"element '{name}' in state '{state}'"
            sound  = _read_fields( place, where, _PLACE_FIELDS, problems )
            _read_source( place, sound, where, problems )
            if architecture and isinstance( place, dict ) and "source" not in place and sound.get( "kind" ) != "group":
                problems.append( f"{where} has no source, and every box of an architecture file needs one" )
            source = sound.get( "splits_from" )
            box    = None
            if "detail" in sound and sound.get( "kind" ) in NO_DETAIL_KINDS: problems.append( f"{where}: a {sound[ 'kind' ]} holds no detail" )
            if source is not None and ( source == name or source not in elements ):
                problems.append( f"{where} splits from '{source}', which is not another element" )
                source = None
            if "column" in sound and "row" in sound:
                box = ( sound[ "column" ], sound[ "row" ], sound[ "column" ] + sound.get( "width", 1 ), sound[ "row" ] + sound.get( "height", 1 ) )
                if box[ 2 ] - 1 > grid.get( "columns", math.inf ) or box[ 3 ] - 1 > grid.get( "rows", math.inf ):
                    problems.append( f"{where} reaches outside the grid" )
            places[ state ][ name ] = ( sound.get( "kind" ), box, source )
    return places


def _check_pins( pins, elements, arrows, problems ):
    """
    Check that every pinned code name is one a source of the file gives.

    Requires:
        - pins is the file's object of pins, whose names and pins passed _PINS
        - elements and arrows are the file's own, in any shape

    Ensures:
        - adds one message to problems for each pinned name that no `code` source of an element or arrow holds
        - a source of the wrong shape names nothing
    """
    places  = [ place for entry in elements.values() if isinstance( entry, dict ) for place in entry.values() ]
    places += [ arrow for entries in ( arrows.values() if isinstance( arrows, dict ) else [] ) if isinstance( entries, list ) for arrow in entries ]
    named   = { place[ "source" ][ "code" ] for place in places if isinstance( place, dict ) and isinstance( place.get( "source" ), dict ) and "code" in place[ "source" ] }
    problems += [ f"pins names '{code}', which no source uses" for code in pins if code not in named ]


def _check_arrows( arrows, places, problems ):
    """
    Check the arrows of every state.

    Requires:
        - arrows is the file's object of arrows, and places is what _read_places returned

    Ensures:
        - adds a message to problems for a state with no list, a bad field, a name used twice in one state, an end
          that has no place in the arrow's state, and an arrow from an element to itself
    """
    sound = _read_fields( arrows, "arrows", ( { state: _LIST for state in places }, {} ), problems )
    for state, entries in sound.items():
        names = set()
        for number, entry in enumerate( entries, start=1 ):
            where = f"arrow {number} in state '{state}'"
            arrow = _read_fields( entry, where, _ARROW_FIELDS, problems )
            _read_source( entry, arrow, where, problems )
            name  = arrow.get( "name" )
            if name in names: problems.append( f"{where} repeats the name '{name}'" )
            if name is not None: names.add( name )
            for end in ( "from", "to" ):
                if end in arrow and arrow[ end ] not in places[ state ]:
                    problems.append( f"{where} goes {end} '{arrow[ end ]}', which is not an element of that state" )
            if "from" in arrow and arrow[ "from" ] == arrow.get( "to" ): problems.append( f"{where} goes from '{arrow[ 'from' ]}' to itself" )


def _check_scene( entry, number, before, places, problems ):
    """
    Check one scene against the chart and the scene before it.

    Requires:
        - before is the sound fields of the scene before this one, or None when this one is first
        - places is what _read_places returned

    Ensures:
        - returns the scene's sound fields
        - adds a message to problems for each fault, naming the scene
    """
    named = isinstance( entry, dict ) and _NAME[ 0 ]( entry.get( "name" ) )
    where = f"scene '{entry[ 'name' ]}'" if named else f"scene {number}"
    scene = _read_fields( entry, where, _SCENE_FIELDS, problems )
    state = scene.get( "state" )
    shows = scene.get( "shows", [] )
    if state is not None and state not in places: problems.append( f"{where} is in the state '{state}', which is not in states" )

    _check_motion( scene, where, before, places, problems )
    if "motion" in scene and scene[ "motion" ] != "trace" and "dot" in scene:
        problems.append( f"{where} has a dot, which only a trace may have" )
    if "motion" in scene and scene[ "motion" ] != "trace" and "route" in entry:
        problems.append( f"{where} has a route, which only a trace may have" )
    if scene.get( "motion" ) == "trace" and not entry.get( "route" ): problems.append( f"{where} is a trace, so it needs a route" )
    problems += [ f"{where} has '{name}' in its route but not in its shows" for name in scene.get( "route", [] ) if name not in shows ]
    problems += [ f"{where} has '{name}' in its view but not in its shows" for name in scene.get( "view", [] ) if name not in shows ]

    if state in places:
        here      = places[ state ]
        problems += [ f"{where} shows '{name}', which is not an element of the state '{state}'" for name in shows if name not in here ]
        solid     = [ ( name, *here[ name ][ :2 ] ) for name in dict.fromkeys( shows ) if name in here and here[ name ][ 1 ] is not None ]
        for ( one, kind, box ), ( two, other_kind, other ) in itertools.combinations( solid, 2 ):
            overlap = box[ 0 ] < other[ 2 ] and other[ 0 ] < box[ 2 ] and box[ 1 ] < other[ 3 ] and other[ 1 ] < box[ 3 ]
            if overlap and not { kind, other_kind } & { "group", None }: problems.append( f"{where} shows '{one}' and '{two}' in the same place" )

    for count, line in enumerate( scene.get( "lines", [] ), start=1 ):
        _check_line( line, f"{where}, line {count}", shows, problems )
    return scene


def _check_motion( scene, where, before, places, problems ):
    """
    Check a build or a morph against the scene before it.

    Requires:
        - scene is the scene's sound fields, and where names it in a message
        - before and places are as _check_scene takes them

    Ensures:
        - adds a message to problems for a morph that does not change the state, a build that does, and an element
          the scene brings in that splits from one with no place in the state the scene starts in
        - says nothing that depends on the scene before when that scene's own state or shows is not sound
    """
    motion, state = scene.get( "motion" ), scene.get( "state" )
    left          = before.get( "state" ) if before is not None else None
    if motion == "morph" and len( places ) == 1:
        problems.append( f"{where} is a morph, which needs two states, and the file has one" )
    elif motion == "morph" and ( before is None or left in places and left == state ):
        problems.append( f"{where} is a morph, so the scene before it must be in the other state" )
    elif motion == "build" and left in places and state in places and left != state:
        problems.append( f"{where} is a build, so it must be in the same state as the scene before it" )
    elif motion in ( "build", "morph" ) and state in places and ( before is None or "shows" in before ):
        start   = state if motion == "build" else left
        earlier = before[ "shows" ] if before is not None else []
        for name in dict.fromkeys( scene.get( "shows", [] ) ):
            source = places[ state ][ name ][ 2 ] if name in places[ state ] and name not in earlier else None
            if source is not None and start in places and source not in places[ start ]:
                problems.append( f"{where} brings in '{name}', which splits from '{source}', and '{source}' has no place in the state '{start}'" )


def _check_line( entry, where, shows, problems ):
    """
    Check one line of narration.

    Requires:
        - where names the scene and the line, and shows is the scene's list of elements

    Ensures:
        - adds a message to problems for a bad field, a text that is too long, holds more than one sentence or has a
          time mark the composer would voice or refuse, and an element that is not in shows
        - what one sentence is, is what the composer voices as one clip
    """
    line = _read_fields( entry, where, _LINE_FIELDS, problems )
    text = line.get( "text", "" )
    if len( text ) > MAX_LINE_LENGTH: problems.append( f"{where} is {len( text )} characters long, and the most is {MAX_LINE_LENGTH}" )
    if len( split_sentences( text ) ) > 1: problems.append( f"{where} holds more than one sentence" )
    if MARK_LIKE_RE.search( text ): problems.append( f"{where} holds a mark such as [at ...], which would be read aloud" )
    problems += [ f"{where} has '{name}' in its on list but not in the scene's shows" for name in line.get( "on", [] ) if name not in shows ]
