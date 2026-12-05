"""
Member text for the need set: stripped names for the drafter, raw bodies for search.

Python members go through the existing need_input step. Script members go through needset_strip.js, one node start per call.
Dart members go through the Dart extractor's body output, one Dart start per call, and are stripped here with the same placeholders.
"""
import ast
import pathlib
import re
import textwrap

from cosa.repo.symindex import dart_extractor, js_index, need_input, paths
from lupin_mcp.reuse_needset import errors as er

STRIP_SCRIPT = pathlib.Path( __file__ ).resolve().with_name( "needset_strip.js" )
MODE_STRIP   = "strip"
MODE_TEXT    = "text"
MODE_SHAPE   = "shape"
MIN_NAME_LEN = 3                                                  # needset_strip.js keeps names this long or longer, so short ones read the same in both
DART_BEFORE  = r"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_][$])"           # a name starts after no identifier character, and after a `$` only when it opens an interpolation
DART_FORMS   = { "constructor": "method", "enum": "class", "mixin": "class", "extension": "class" }   # Dart kinds the need form has no opener for


def module_of( rec ):
    """
    Read the module path out of a record's dotted id.

    Requires:
        - rec has id and name, and the dotted id ends with the name, optionally followed by "#N"

    Ensures:
        - returns the dotted module path, which is the dotted id without the name
    """
    return dotted_id( rec )[ : -( len( rec[ "name" ] ) + 1 ) ]


def src_root_of( root, rec ):
    """
    Find the directory that the module ids of a record are rooted at.

    Requires:
        - rec has id, name and file, and the module path matches the file path

    Ensures:
        - returns the path under root that holds the first module part, or root itself when the module starts at the top
    """
    parts = list( pathlib.PurePosixPath( rec[ "file" ] ).with_suffix( "" ).parts )
    if parts[ -1 ] == "__init__": parts.pop()
    return pathlib.Path( root ).joinpath( *parts[ : len( parts ) - len( module_of( rec ).split( "." ) ) ] )


def dotted_id( rec ):
    """
    Return the dotted id that need_input resolves for a record.

    Requires:
        - rec has id; a Python record that also has lang, file and name may carry an id that is no module path

    Ensures:
        - a record without lang, file and name, or a non-Python one, gets its id minus a "#N" suffix
        - a Python record gets the id its file and name give: the file's module path from src, then the name
    """
    own = rec[ "id" ].split( "#" )[ 0 ]
    if not all( k in rec for k in ( "lang", "file", "name" ) ) or rec[ "lang" ] != "py": return own
    from lupin_mcp.reuse_needset.judge_probe import shaped_id    # local: judge_probe imports this module at load time
    return shaped_id( rec )


def python_text( rec, root ):
    """
    Read a Python member's source as written, decorators and docstring included.

    Requires:
        - rec is a Python index record whose module file exists under root

    Ensures:
        - returns the member's lines, dedented
    Raises:
        - NeedsetError STRIP_FAILED when the member cannot be found
    """
    try:
        path, qualname = need_input.resolve_member( dotted_id( rec ), str( src_root_of( root, rec ) ) )
        source         = pathlib.Path( path ).read_text( encoding="utf-8" )
        node, _        = need_input._find_node( ast.parse( source ), qualname )
    except ( ValueError, OSError, SyntaxError ) as e:
        raise er.NeedsetError( er.STRIP_FAILED, f"{rec[ 'id' ]}: {e}" ) from e
    first = min( [ node.lineno ] + [ d.lineno for d in node.decorator_list ] )
    return textwrap.dedent( "\n".join( source.splitlines()[ first - 1 : node.end_lineno ] ) )


def script_results( root, recs, mode, strict=True ):
    """
    Run needset_strip.js once over script records.

    Requires:
        - recs is a list of script index records with id, file, name and line; mode is strip, text or shape

    Ensures:
        - returns the script's results in the order of recs, a member that was not found as { ok: False } when strict is off
        - an empty list starts no process
    Raises:
        - NeedsetError STRIP_FAILED when a member is not found and strict is set
        - DependencyMissing when node or typescript is absent
    """
    if not recs: return []
    root    = pathlib.Path( root )
    targets = [ { "file": r[ "file" ], "name": r[ "name" ], "line": r[ "line" ], "module_parts": module_of( r ).split( "." ) } for r in recs ]
    files   = sorted( { root / r[ "file" ] for r in recs } )
    out     = js_index._run( root, files, { "mode": mode, "targets": targets }, script=STRIP_SCRIPT )[ "results" ]
    for r, res in zip( recs, out ):
        if strict and not res[ "ok" ]: raise er.NeedsetError( er.STRIP_FAILED, f"{r[ 'id' ]}: {res[ 'error' ]}" )
    return out


def dart_placeholders( rec, declared ):
    """
    Name the placeholder each identifier of a Dart member takes.

    The placeholders are the ones needset_strip.js gives a script member.

    Requires:
        - rec has file and name; declared is the member's parameter and local names in order

    Ensures:
        - returns { name: placeholder }: the member's own name gets `NAME`, a class it sits in `CLASS`, each folder and the file stem `MODULE`,
          and the declared names `ARG1`, `ARG2` and on; a name keeps the first placeholder it is given
        - names shorter than MIN_NAME_LEN are left out
    """
    repl  = {}
    parts = rec[ "name" ].split( "." )
    put   = lambda name, placeholder: repl.setdefault( name, placeholder )
    put( parts[ -1 ], "NAME" )
    if len( parts ) > 1: put( parts[ 0 ], "CLASS" )
    for part in pathlib.PurePosixPath( rec[ "file" ] ).with_suffix( "" ).parts: put( part, "MODULE" )
    for i, name in enumerate( declared ): put( name, f"ARG{i + 1}" )
    return { name: placeholder for name, placeholder in repl.items() if len( name ) >= MIN_NAME_LEN }


def dart_strip( rec, body ):
    """
    Strip the names out of one Dart member's text.

    Requires:
        - body is the Dart extractor's body entry for rec: text and declared

    Ensures:
        - returns { forbidden, replaced, text } with the shape needset_strip.js gives: forbidden is longest first, then in name order
        - a name is replaced only as a whole identifier, so a longer name that contains it is untouched
        - a name right after an interpolation `$` is replaced, as in '$event'; one after `a$` is part of a longer name
    """
    repl      = dart_placeholders( rec, body[ "declared" ] )
    forbidden = sorted( repl, key=lambda name: ( -len( name ), name ) )
    if not forbidden: return { "forbidden": forbidden, "replaced": {}, "text": body[ "text" ] }
    pattern   = re.compile( DART_BEFORE + r"(" + "|".join( re.escape( name ) for name in forbidden ) + r")(?![A-Za-z0-9_$])" )
    return { "forbidden": forbidden, "replaced": repl, "text": pattern.sub( lambda m: repl[ m.group( 0 ) ], body[ "text" ] ) }


def dart_results( root, recs, mode, strict=True, extract_dart=None ):
    """
    Read Dart members through the Dart extractor, in the result shape script_results gives.

    Requires:
        - recs is a list of Dart index records with id, kind, file, name and line; mode is strip, text or shape
        - extract_dart is None for dart_extractor.extract_dart, or a stand-in with its arguments and bodies answer

    Ensures:
        - returns one result per record in order: { ok, kind, text } for text, { ok, kind, kinds } for shape and { ok, kind, text, forbidden, replaced } for strip
        - a strip result's kind is the need form the drafter writes: a constructor is a method, and an enum, mixin or extension a class (DART_FORMS)
        - a member is found by its file, name and line; one with no body entry, such as a class, is { ok: False } when strict is off
        - an empty list starts no Dart process
    Raises:
        - NeedsetError STRIP_FAILED when a member is not found and strict is set
    """
    if not recs: return []
    root  = pathlib.Path( root )
    files = sorted( { root / r[ "file" ] for r in recs } )
    found = { ( d[ "file" ], d[ "name" ], d[ "line" ] ): d for d in ( extract_dart or dart_extractor.extract_dart )( root, files, paths.data_dir( root ), bodies=True )[ "defs" ] }
    out   = []
    for r in recs:
        body = found.get( ( r[ "file" ], r[ "name" ], r[ "line" ] ) )
        if body is None:
            if strict: raise er.NeedsetError( er.STRIP_FAILED, f"{r[ 'id' ]}: no Dart body at {r[ 'file' ]}:{r[ 'line' ]}" )
            out.append( { "ok": False, "error": f"no Dart body at {r[ 'file' ]}:{r[ 'line' ]}" } )
        elif mode == MODE_TEXT: out.append( { "ok": True, "kind": r[ "kind" ], "text": body[ "text" ] } )
        elif mode == MODE_SHAPE: out.append( { "ok": True, "kind": r[ "kind" ], "kinds": body[ "kinds" ] } )
        else: out.append( { "ok": True, "kind": DART_FORMS.get( r[ "kind" ], r[ "kind" ] ), **dart_strip( r, body ) } )
    return out


def strip_members( recs, root ):
    """
    Strip the names out of members.

    Requires:
        - recs are index records of the py, ts or dart language

    Ensures:
        - returns { id: { "kind", "text", "forbidden" } } where text holds none of the names in forbidden
        - all script records share one node start, and all Dart records one Dart start
    Raises:
        - NeedsetError STRIP_FAILED when a member cannot be found
    """
    out, scripts, darts = {}, [ r for r in recs if r[ "lang" ] == "ts" ], [ r for r in recs if r[ "lang" ] == "dart" ]
    for r in recs:
        if r[ "lang" ] != "py": continue
        try:
            got = need_input.build_input( dotted_id( r ), str( src_root_of( root, r ) ) )
        except ( ValueError, OSError, SyntaxError ) as e:
            raise er.NeedsetError( er.STRIP_FAILED, f"{r[ 'id' ]}: {e}" ) from e
        out[ r[ "id" ] ] = { "kind": got.kind, "text": got.text, "forbidden": got.forbidden }
    for r, res in [ *zip( scripts, script_results( root, scripts, MODE_STRIP ) ), *zip( darts, dart_results( root, darts, MODE_STRIP ) ) ]:
        out[ r[ "id" ] ] = { "kind": res[ "kind" ], "text": res[ "text" ], "forbidden": res[ "forbidden" ] }
    return out


def strip_member( rec, root ):
    """Strip one member; see strip_members."""
    return strip_members( [ rec ], root )[ rec[ "id" ] ]


def bodies_for( recs, root ):
    """
    Read members' source as written.

    Ensures:
        - returns { id: text }, Python by the need_input lookup, script members through one node start and Dart members through one Dart start
    Raises:
        - NeedsetError STRIP_FAILED when a member cannot be found
    """
    scripts = [ r for r in recs if r[ "lang" ] == "ts" ]
    darts   = [ r for r in recs if r[ "lang" ] == "dart" ]
    out     = { r[ "id" ]: python_text( r, root ) for r in recs if r[ "lang" ] == "py" }
    for r, res in [ *zip( scripts, script_results( root, scripts, MODE_TEXT ) ), *zip( darts, dart_results( root, darts, MODE_TEXT ) ) ]: out[ r[ "id" ] ] = res[ "text" ]
    return out
