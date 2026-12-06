"""
Duplicate detection over Python definitions: an exact structural pass and a near pass.

Exact pass: two functions are clones when their ASTs are equal after docstrings are removed.
Every name, attribute and constant is erased first. Near pass: the pre-order sequence of AST
node types is cut into overlapping shingles. Two functions are reported when the Jaccard
similarity of their shingle sets reaches the threshold. The report holds structural
similarity only. Behaviour that matches under different vocabulary is found by review.
"""
import ast
import collections
import hashlib

from cosa.repo.symindex import dart_extractor
from cosa.repo.symindex.errors import DependencyMissing
from cosa.repo.symindex.js_index import extract_js_shapes
from cosa.repo.symindex.py_index import _walk_scope, module_name, strip_docs

SHINGLE          = 5
SEEDS            = 12             # each definition is compared only with those sharing one of its rarest shingles
DEFAULT_MIN_NODE = 25            # a 3-5 statement helper is 25-40 nodes; below 25 a 5-long shingle set holds under 21 members
DEFAULT_THRESH   = 0.85
LANGUAGES        = ( "python", )   # always read; "javascript" and "typescript" are added when a file of that kind parsed
PY_LANG          = "py"            # the grouping tag of a Python definition; a script definition carries SCRIPT_LANG
SCRIPT_LANG      = "script"        # JavaScript and TypeScript share one node vocabulary, so they may group together
DART_LANG        = "dart"
TS_SUFFIXES      = ( ".ts", ".tsx" )


class _Norm( ast.NodeTransformer ):
    """Erase names and constants so two renamed copies normalise to the same tree."""

    def visit_Name( self, n ):      return ast.copy_location( ast.Name( id="_", ctx=n.ctx ), n )
    def visit_arg( self, n ):       n.arg, n.annotation = "_", None; return n
    def visit_Constant( self, n ):  return ast.copy_location( ast.Constant( 0 ), n )
    def visit_Attribute( self, n ): self.generic_visit( n ); n.attr = "_"; return n


def normalised( node ):
    """
    Return a normalised copy of a function definition, used to compare structure only.

    Ensures:
        - returns a copy of a def with docstrings, names, constants, decorators and its own name erased
    """
    m = _Norm().visit( strip_docs( node ) )
    m.name = "_"; m.decorator_list = []
    return m


def _preorder_types( node ):
    """Ensures: returns the node type names of the tree in pre-order."""
    out = [ type( node ).__name__ ]
    for child in ast.iter_child_nodes( node ): out.extend( _preorder_types( child ) )
    return out


def shingles( node ):
    """
    Return the shingle set of a definition.

    Ensures:
        - returns the set of SHINGLE-long windows over the pre-order node types, each hashed to an int that is stable across processes
    """
    return shingles_of( _preorder_types( normalised( node ) ) )


def _window_hash( window ):
    """
    Return a hash of a window of node type names that is the same in every process.

    Requires:
        - window is a sequence of strings that hold no unit separator character

    Ensures:
        - returns the same int for the same window in every process and on every host, unlike hash() on strings,
          which Python salts afresh for each process
    """
    return int.from_bytes( hashlib.blake2b( "\x1f".join( window ).encode( "utf-8" ), digest_size=8 ).digest(), "big" )


def shingles_of( seq ):
    """
    Return the shingle set of a list of node type names.

    Requires:
        - seq is a list of strings

    Ensures:
        - returns the set of fixed-length windows (the module shingle length), each hashed to an int that is stable across processes, so a
          set stored by one run can be compared with a set built by another
        - a list shorter than one window gives one window holding the whole list
    """
    return { _window_hash( seq[ i:i + SHINGLE ] ) for i in range( max( len( seq ) - SHINGLE + 1, 1 ) ) }


def jaccard( a, b ):
    """
    Return the Jaccard similarity of two shingle sets.

    Requires:
        - a and b are sets, and at least one of them is not empty

    Ensures:
        - returns len( a & b ) / len( a | b ), a float from 0.0 to 1.0, unrounded
        - the same set twice gives 1.0 and two sets with nothing in common give 0.0

    Raises:
        - ZeroDivisionError if both sets are empty
    """
    return len( a & b ) / float( len( a | b ) )


def _functions( spec, paths, scanned, include_private=False, index_ids=False ):
    """
    Yield every function and method in the given Python files.

    Requires:
        - scanned is a list

    Ensures:
        - yields ( id, node ) for every public function and method of the given files, ids as in the index;
          with include_private also the underscore-named ones and the functions nested inside functions
          (id parts joined with <locals>, as the index names them)
        - with index_ids a repeated id of one file is numbered "#2", "#3" in source order, classes counted, as the index numbers it
        - appends to scanned each file that was read and parsed, once, before its definitions are yielded;
          a file that does not parse is skipped and is not appended
    """
    for p in paths:
        try:
            tree = ast.parse( p.read_text( encoding="utf-8" ), str( p ) )
        except ( SyntaxError, UnicodeDecodeError ):
            continue
        scanned.append( p )
        mod, seen = module_name( spec, p ), collections.Counter()
        for parts, node, _ in _walk_scope( tree.body, [], False, include_private ):
            fid = ".".join( x for x in ( mod, *parts ) if x )
            seen[ fid ] += 1
            if index_ids and seen[ fid ] > 1: fid = f"{fid}#{seen[ fid ]}"
            if not isinstance( node, ast.ClassDef ): yield fid, node


def _statement_types( node ):
    """Ensures: returns the types of a definition's top statements, a leading docstring left out."""
    first = node.body[ 0 ]
    doc   = isinstance( first, ast.Expr ) and isinstance( first.value, ast.Constant ) and isinstance( first.value.value, str )
    return tuple( type( s ) for s in node.body[ 1 if doc else 0: ] )


def same_body( spec, entry_id, entry_path, paths, min_nodes=DEFAULT_MIN_NODE ):
    """
    List the Python definitions whose normalised body is the same as one definition's.

    Requires:
        - entry_path is the file that holds entry_id, and paths are the Python files to look in, all under spec.module_base

    Ensures:
        - returns the sorted ids, entry_id left out, whose `normalised` tree equals the entry's: docstrings, names, constants and
          decorators do not count; private and nested functions are compared too
        - returns None when nothing was compared: entry_id is not a function of entry_path, or it holds fewer than min_nodes nodes
        - a file that does not parse is skipped
    """
    node = next( ( n for fid, n in _functions( spec, [ entry_path ], [], include_private=True, index_ids=True ) if fid == entry_id ), None )
    if node is None or sum( 1 for _ in ast.walk( node ) ) < min_nodes: return None
    shape, want = _statement_types( node ), ast.dump( normalised( node ) )
    # normalising copies the tree, so the cheap statement-type test goes first; equal normalised trees always pass it
    return sorted( { fid for fid, other in _functions( spec, paths, [], include_private=True, index_ids=True )
                     if fid != entry_id and _statement_types( other ) == shape and ast.dump( normalised( other ) ) == want } )


def _definitions( spec, paths, js_files, include_private, scanned, js_scanned, missing, js_skipped, dart_files=(), data_root=None ):
    """
    Yield ( id, size, digest, shingles, language tag ) for each definition of each language.

    Requires:
        - scanned, js_scanned, missing and js_skipped are lists; they receive the Python files read, the script files read,
          the names of the tools a script or Dart pass needed and did not find, and the files the parser rejected
        - data_root is the repo's data folder when dart_files is not empty

    Ensures:
        - the Python entries come first, then the script ones, then the Dart ones; a script or Dart id is "<file relative to the root>#<qualified name>"
        - a Dart definition is one extract_dart returns with bodies; with include_private False the private ones are left out
        - node and the compiler are looked up only when script files were handed in
        - with a tool missing no script definition is yielded and its name is appended to missing
    """
    for fid, node in _functions( spec, paths, scanned, include_private ):
        yield fid, sum( 1 for _ in ast.walk( node ) ), hashlib.sha1( ast.dump( normalised( node ) ).encode( "utf-8" ) ).hexdigest(), shingles( node ), PY_LANG
    found = []
    try:
        res = extract_js_shapes( spec.root, js_files, public_only=not include_private )
        js_scanned.extend( res[ "scanned" ] )
        js_skipped.extend( res[ "skipped" ] )
        found.extend( ( d, SCRIPT_LANG ) for d in res[ "defs" ] )
    except DependencyMissing as e:
        missing.append( e.what )
    if dart_files:
        try:
            res = dart_extractor.extract_dart( spec.root, list( dart_files ), data_root, bodies=True )
            js_scanned.extend( a[ "file" ] for a in res[ "scanned" ] )
            js_skipped.extend( res[ "skipped" ] )
            found.extend( ( d, DART_LANG ) for d in res[ "defs" ] if include_private or d[ "public" ] )
        except DependencyMissing as e:
            missing.append( e.what )
    for d, lang in found:
        yield f"{d[ 'file' ]}#{d[ 'name' ]}", len( d[ "kinds" ] ), hashlib.sha1( ",".join( d[ "kinds" ] ).encode( "utf-8" ) ).hexdigest(), shingles_of( d[ "kinds" ] ), lang


def find_duplicates( spec, paths, min_nodes=DEFAULT_MIN_NODE, threshold=DEFAULT_THRESH, js_files=(), include_private=True, dart_files=(), data_root=None ):
    """
    Find exact and near duplicate functions.

    Requires:
        - paths are Python files under spec.root; js_files are JavaScript or TypeScript files under spec.root
        - dart_files are Dart files under spec.root; data_root is the repo's data folder and is needed only with them
        - 0 < threshold <= 1 and min_nodes >= 1
    Ensures:
        - returns { "provenance", "exact", "near" }
        - provenance names the languages the pass read (the module's language tuple, plus "javascript" and "typescript"
          for the script files that parsed, and "dart" for the Dart files read) and files_scanned, the number of files that parsed; files that did not parse are
          in neither, so files_scanned can be below len( paths ) + len( js_files )
        - provenance.files_skipped lists the script files, relative to the root, that the parser rejected and that took no part
        - provenance.missing_dependencies lists the tools a script pass needed and did not find; the report is then Python only
        - with include_private (the default) private and nested definitions take part
        - a definition id that repeats (a getter and its setter, an overload) is numbered: the second is "<id>~2", the third "<id>~3"
        - definitions of different languages (Python, script, Dart) are never grouped together and never paired in the near pass
        - exact is a list of id lists (size >= 2), largest first
        - near is a list of { "ids": [a, b], "jaccard": float } for pairs at or above the
          threshold whose normalised trees are not identical (candidates are pairs sharing a rare shingle), sorted by similarity then ids
        - only definitions with at least min_nodes AST nodes take part
    """
    groups, sets, scanned, js_scanned, missing, js_skipped = collections.defaultdict( list ), {}, [], [], [], []
    ids = collections.Counter()
    for fid, size, digest, shs, lang in _definitions( spec, paths, js_files, include_private, scanned, js_scanned, missing, js_skipped, dart_files, data_root ):
        ids[ fid ] += 1
        if ids[ fid ] > 1: fid = f"{fid}~{ids[ fid ]}"
        if size < min_nodes: continue
        key = ( lang, digest )
        groups[ key ].append( fid )
        sets[ fid ] = ( key, shs )
    exact  = sorted( ( sorted( g ) for g in groups.values() if len( g ) > 1 ), key=lambda g: ( -len( g ), g ) )
    df = collections.Counter( sh for _, ( _, s ) in sets.items() for sh in s )
    index = collections.defaultdict( set )
    for fid, ( _, s ) in sets.items():
        for sh in sorted( s, key=lambda x: ( df[ x ], x ) )[ :SEEDS ]: index[ sh ].add( fid )
    near, seen = [], set()
    for fid, ( key, s ) in sorted( sets.items() ):
        cands = { other for sh in sorted( s, key=lambda x: ( df[ x ], x ) )[ :SEEDS ] for other in index[ sh ] if other > fid }
        for other in cands:
            okey, os_ = sets[ other ]
            if okey == key or okey[ 0 ] != key[ 0 ] or ( fid, other ) in seen: continue
            seen.add( ( fid, other ) )
            jac = jaccard( s, os_ )
            if jac >= threshold: near.append( { "ids": [ fid, other ], "jaccard": round( jac, 4 ) } )
    near.sort( key=lambda d: ( -d[ "jaccard" ], d[ "ids" ] ) )
    prov = { "index_root": str( spec.root ), "min_nodes": min_nodes, "threshold": threshold, "shingle": SHINGLE,
             "languages": list( LANGUAGES ) + [ n for n, here in ( ( "javascript", any( not f.endswith( TS_SUFFIXES + ( ".dart", ) ) for f in js_scanned ) ),
                                                                   ( "typescript", any( f.endswith( TS_SUFFIXES ) for f in js_scanned ) ),
                                                                   ( DART_LANG, any( f.endswith( ".dart" ) for f in js_scanned ) ) ) if here ],
             "files_scanned": len( scanned ) + len( js_scanned ), "include_private": include_private, "files_skipped": js_skipped, "missing_dependencies": missing,
             "considered": len( sets ), "kind": "structural only: exact clones and near pass; not an evaluation set by itself" }
    return { "provenance": prov, "exact": exact, "near": near }
