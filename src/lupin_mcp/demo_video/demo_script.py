"""
Read and check a demo script: a JSON file of named steps that a replay clicks through.

A script is an object with a title, an optional venue and a list of steps. A step reads like
`{ "name": "open the panel", "action": "click", "selector": "#task-panel-toggle" }`.

Each step has a name, an action, and the fields its action needs:

- goto: url, a path on the venue that starts with a single slash
- click: selector
- fill: selector and value
- wait_for: selector

"venue" is optional and names the server the demo runs on. The runner's own flag wins over it.

The action deny-list lives here. A replay must never approve, delete, submit, send, pay or speak. It must
never reach the API's write doors either. So a step is denied when its selector holds a denied word, or when
its address is under /api/. Long words match anywhere in the lower-cased text, so "btn-Submit" and "payment" are
both refused. Short words such as "run" match only as a word of their own, so "trunk" is not refused and "runBtn" is.
A seeded demo account on the test server may write, so for it only ALWAYS_DENIED is refused. A false refusal costs a rewritten selector, or the step when the control itself shows the word. A miss costs a real action.
"""

import posixpath
import re
import urllib.parse

import cosa.utils.util as cu

ACTION_FIELDS = {
    "goto"     : ( "url", ),
    "click"    : ( "selector", ),
    "fill"     : ( "selector", "value" ),
    "wait_for" : ( "selector", ),
}
DENIED_WORDS  = ( "approve", "delete", "submit", "send", "pay", "speak", "remove", "trash", "deactivate", "confirm", "publish", "purchase",
                  "checkout" )
# Found inside too many harmless words, so each of these counts only when it stands alone.
DENIED_WHOLE  = ( "yes", "ok", "post", "reply", "buy", "accept", "grant", "reset", "run", "start", "kill", "cancel", "play", "listen", "voice",
                  "audio", "tts", "reload", "reinit", "restart", "resume", "archive", "reject", "stop", "clear" )
# Refused for a seeded demo account too, so a demo never shows a dead speech or payment control. The runner's write guard
# turns the purchase itself away.
ALWAYS_DENIED = ( "speak", "pay", "purchase", "checkout", "buy", "play", "listen", "voice", "audio", "tts" )
CAMEL_RE      = re.compile( r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])" )
WORD_RE       = re.compile( r"[a-z0-9]+" )
API_PREFIX    = "/api/"
VENUES        = ( "7999", "8000" )


class ScriptError( Exception ):
    """A demo script that cannot be read or does not pass its checks."""


def denied_word( *texts, seeded=False ):
    """
    Say which denied word a piece of text holds.

    Requires:
        - texts are strings, or None for a field the element does not have
        - seeded says the demo runs as a seeded account on the test server

    Ensures:
        - returns the first word of DENIED_WORDS found in any text, matched in lower case anywhere in it
        - else the first word of DENIED_WHOLE that stands alone in a text; a capital letter or punctuation starts a new word
        - looks only for the words in ALWAYS_DENIED when seeded
        - returns None when none is found
    """
    for text in texts:
        lowered = ( text or "" ).lower()
        alone   = set( WORD_RE.findall( CAMEL_RE.sub( " ", text or "" ).lower() ) )
        for word in DENIED_WORDS:
            if word in lowered and ( not seeded or word in ALWAYS_DENIED ): return word
        for word in DENIED_WHOLE:
            if word in alone and ( not seeded or word in ALWAYS_DENIED ): return word
    return None


def step_denial( step, seeded=False ):
    """
    Say why a step is refused before the browser is opened, or None when it may run.

    Requires:
        - step is a dict that passed validate_script
        - seeded is as denied_word takes it

    Ensures:
        - a goto to an address under /api/ is refused as a write door, also when dots, escapes, tabs or backslashes hide the path
        - a click or fill whose selector holds a denied word is refused, naming the word
        - a wait_for is never refused: it only watches
        - returns a one-line reason, or None
    """
    action = step[ "action" ]
    if action == "goto":
        # A browser drops tabs and line breaks from an address before it reads it.
        path = urllib.parse.unquote( re.split( r"[?#]", re.sub( r"[\t\r\n]", "", step[ "url" ] ) )[ 0 ] ).replace( "\\", "/" )
        if f"{posixpath.normpath( path )}/".startswith( API_PREFIX ): return f"goto {step[ 'url' ]} reaches the API, which a replay must not"
        return None
    if action in ( "click", "fill" ):
        word = denied_word( step[ "selector" ], seeded=seeded )
        if word is not None: return f"{action} {step[ 'selector' ]} names a control that may {word}"
    return None


def validate_script( data ):
    """
    Check a script's shape and return it.

    Requires:
        - data is what json.load returned

    Ensures:
        - returns data unchanged when it has a non-empty title, an optional venue of 7999 or 8000, and at least one step
        - each step has a unique non-empty name, a known action and the fields that action needs and no others, all non-empty strings,
          except that a fill value may be empty
        - a goto url starts with one slash and not two, so it cannot leave the venue

    Raises:
        - ScriptError listing every problem found, one per line
    """
    problems = []
    if not isinstance( data, dict ):
        raise ScriptError( "the script must be a JSON object" )
    title = data.get( "title" )
    if not isinstance( title, str ) or not title.strip(): problems.append( "title must be a non-empty string" )
    if "venue" in data and data[ "venue" ] not in VENUES: problems.append( f"venue must be one of {', '.join( VENUES )}" )
    steps = data.get( "steps" )
    if not isinstance( steps, list ) or not steps:
        problems.append( "steps must be a non-empty list" )
        steps = []
    seen = set()
    for number, step in enumerate( steps, start=1 ):
        label = f"step {number}"
        if not isinstance( step, dict ):
            problems.append( f"{label} must be an object" )
            continue
        name = step.get( "name" )
        if not isinstance( name, str ) or not name.strip():
            problems.append( f"{label} needs a non-empty name" )
        elif name in seen:
            problems.append( f"{label} repeats the name '{name}'" )
        else:
            seen.add( name )
        action = step.get( "action" )
        if action not in ACTION_FIELDS:
            problems.append( f"{label} action must be one of {', '.join( ACTION_FIELDS )}" )
            continue
        wanted = ACTION_FIELDS[ action ]
        extra  = sorted( set( step ) - set( wanted ) - { "name", "action" } )
        if extra: problems.append( f"{label} has fields a {action} does not use: {', '.join( extra )}" )
        for field in wanted:
            value = step.get( field )
            may_be_empty = action == "fill" and field == "value"
            if not isinstance( value, str ) or ( not value.strip() and not may_be_empty ):
                problems.append( f"{label} {field} must be {'a string' if may_be_empty else 'a non-empty string'}" )
        if action == "goto" and isinstance( step.get( "url" ), str ) and re.match( r"^/(?!/)", step[ "url" ] ) is None:
            problems.append( f"{label} url must be a path on the venue, starting with one slash" )
    if problems: raise ScriptError( "\n".join( problems ) )
    return data


def load_script( path ):
    """
    Read a script file and check it.

    Requires:
        - path names a JSON file

    Ensures:
        - returns the checked script

    Raises:
        - ScriptError when the file cannot be read, is not JSON, or fails validate_script
    """
    try:
        data = cu.get_file_as_json( path )
    except ( OSError, ValueError ) as error:
        raise ScriptError( f"cannot read the script {path}: {error}" ) from error
    return validate_script( data )


def denied_steps( script, seeded=False ):
    """
    List every step a replay would refuse, without opening a browser.

    Requires:
        - script passed validate_script
        - seeded is as denied_word takes it

    Ensures:
        - returns ( step name, reason ) pairs in script order; empty when every step may run
    """
    return [ ( step[ "name" ], reason ) for step in script[ "steps" ] if ( reason := step_denial( step, seeded ) ) is not None ]
