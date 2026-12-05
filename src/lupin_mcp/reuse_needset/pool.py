"""
The seed pool of the diagnostic set: which symbols may seed a need, and in which cell.

A symbol is eligible when it is not test code, is big enough to describe, and has a docstring.
Twin groups come from the structural duplicate finder, through the grouping that already exists.
"""
import ast
import collections
import pathlib
import re

from cosa.repo.symindex import build, dart_extractor, dups, js_index, paths
from cosa.repo.symindex.py_index import _walk_scope
from lupin_mcp import reuse_need_check as nc
from lupin_mcp.reuse_needset import strip

READER            = "read_searchable"
LANG_OF           = { "py": "py", "ts": "ts", "dart": "dart" }
TEST_PARTS        = frozenset( { "tests", "test", "__tests__" } )
NONE_MIN_SYMBOLS  = 3
PARTNER_TOP       = 50
SCREEN_KINDS      = ( "work_alike", "cross_language" )
OTHER_LANG        = { "py": "ts", "ts": "py", "dart": "py" }              # dart has no cross-language cell yet; the entry keeps the lookup total
SUFFIX_RE         = re.compile( r"~(\d+)$" )


def read_pool_symbols( gen ):
    """
    Read the pool's symbols, public and private, and name the reader that supplied them.

    Requires:
        - gen is a built index generation directory written with scopes

    Ensures:
        - returns the records and the name of the reader that supplied them
        - the manifest records the reader, because a draw made from other symbols would differ under the same seed
    """
    return build.read_searchable( gen ), READER


def is_test_path( path ):
    """
    Say whether a repo-relative path is test code.

    Ensures:
        - True for a path with a tests, test or __tests__ directory, a test_ file name, or a .test. or .spec. file name
    """
    p = pathlib.PurePosixPath( path )
    return bool( TEST_PARTS & set( p.parts[ :-1 ] ) ) or p.name.startswith( "test_" ) or ".test." in p.name or ".spec." in p.name


class Measure:
    """One definition's node count and structural shingles."""

    def __init__( self, nodes, shingles ):
        """Hold the node count and the frozenset of shingle hashes."""
        self.nodes    = nodes
        self.shingles = shingles


def nth_record( rows, seen, key ):
    """
    Pick the record for the next script definition of a name in a file.

    Requires:
        - rows are the records of that name sorted by line; seen is a Counter that the caller keeps for one walk

    Ensures:
        - the first definition met takes the first record, the second takes the second, and so on
        - returns None when the file holds more definitions of the name than the index has records
    """
    k = seen[ key ]
    seen[ key ] += 1
    return rows[ k ] if k < len( rows ) else None


def measure( root, records, extract_dart=None ):
    """
    Count nodes and take structural shingles for the definitions of an index.

    Requires:
        - root is the index root and records are index records with id, lang, kind, file, name and line
        - extract_dart is None for dart_extractor.extract_dart, or a stand-in with the same arguments and bodies answer

    Ensures:
        - returns { record id: Measure } for every record found in its source
        - Python records are measured from the AST, script records from the compiler's node kinds, as the duplicate finder does
        - a script class, which the duplicate finder skips, is measured the way a Python class is: its whole node tree
        - a Python record is matched to its definition by file, name and line, so a definition the index lacks cannot lend its measure to another
        - a script record is matched by order among the definitions of one name in its file, because the compiler's shapes carry no line
        - a Dart record is measured from the Dart extractor's body node kinds, matched the same way; a Dart class has no body entry and stays unmeasured
        - a record whose source cannot be found is absent from the result
    """
    root, out = pathlib.Path( root ), {}
    py_rows   = { ( r[ "file" ], r[ "name" ], r[ "line" ] ): r for r in records if r[ "file" ].endswith( ".py" ) }
    by_file   = collections.defaultdict( lambda: collections.defaultdict( list ) )
    for r in sorted( records, key=lambda r: r[ "line" ] ): by_file[ r[ "file" ] ][ r[ "name" ] ].append( r )
    for rel in sorted( { r[ "file" ] for r in records if r[ "file" ].endswith( ".py" ) } ):
        try:
            tree = ast.parse( ( root / rel ).read_text( encoding="utf-8" ), rel )
        except ( SyntaxError, UnicodeDecodeError, OSError ):
            continue
        for parts, node, _ in _walk_scope( tree.body, [], False, True ):
            rec = py_rows.get( ( rel, ".".join( parts ), node.lineno ) )
            if rec is not None: out[ rec[ "id" ] ] = Measure( sum( 1 for _ in ast.walk( node ) ), frozenset( dups.shingles( node ) ) )
    script_files = [ root / rel for rel in sorted( by_file ) if not rel.endswith( ( ".py", ".dart" ) ) ]
    dart_files   = [ root / rel for rel in sorted( by_file ) if rel.endswith( ".dart" ) ]
    if script_files:
        seen = collections.Counter()
        for d in js_index.extract_js_shapes( root, script_files )[ "defs" ]:
            rec = nth_record( by_file[ d[ "file" ] ][ d[ "name" ] ], seen, ( d[ "file" ], d[ "name" ] ) )
            if rec is not None: out[ rec[ "id" ] ] = Measure( len( d[ "kinds" ] ), frozenset( dups.shingles_of( d[ "kinds" ] ) ) )
    if dart_files:
        seen = collections.Counter()
        for d in ( extract_dart or dart_extractor.extract_dart )( root, dart_files, paths.data_dir( root ), bodies=True )[ "defs" ]:
            rec = nth_record( by_file[ d[ "file" ] ][ d[ "name" ] ], seen, ( d[ "file" ], d[ "name" ] ) )
            if rec is not None: out[ rec[ "id" ] ] = Measure( len( d[ "kinds" ] ), frozenset( dups.shingles_of( d[ "kinds" ] ) ) )
    classes = [ r for r in records if r[ "lang" ] == "ts" and r[ "kind" ] == "class" ]
    for r, res in zip( classes, strip.script_results( root, classes, strip.MODE_SHAPE, strict=False ) ):
        if res[ "ok" ]: out[ r[ "id" ] ] = Measure( len( res[ "kinds" ] ), frozenset( dups.shingles_of( res[ "kinds" ] ) ) )
    return out


def eligible( records, measures, min_nodes=dups.DEFAULT_MIN_NODE ):
    """
    Keep the records that may seed a need, and count why the others were dropped.

    Requires:
        - records are index records; measures comes from measure()

    Ensures:
        - returns ( kept, dropped ) with kept sorted by id and dropped mapping each reason to a count
        - a record is dropped, under the first reason that applies, as: other_language (not py, ts or dart), test, unmeasured (no source found),
          small (fewer than min_nodes nodes) or no_docstring (an empty doc)
    """
    kept, dropped = [], collections.Counter()
    for r in sorted( records, key=lambda r: r[ "id" ] ):
        if r[ "lang" ] not in LANG_OF: dropped[ "other_language" ] += 1
        elif is_test_path( r[ "file" ] ): dropped[ "test" ] += 1
        elif r[ "id" ] not in measures: dropped[ "unmeasured" ] += 1
        elif measures[ r[ "id" ] ].nodes < min_nodes: dropped[ "small" ] += 1
        elif not r[ "doc" ]: dropped[ "no_docstring" ] += 1
        else: kept.append( r )
    return kept, dict( dropped )


def index_id( dups_id, prefix="" ):
    """
    Map an id of the duplicate finder to the id the index gives the same definition.

    Requires:
        - dups_id is "module.name" for Python or "file#name" for a script file, with "~N" for the Nth repeat

    Ensures:
        - a script id becomes its file stem with dots for slashes, a dot and the name
        - a "~N" repeat suffix becomes the index's "#N"
        - prefix is put in front, for a tree that is not the lupin tree
    """
    m    = SUFFIX_RE.search( dups_id )
    base = SUFFIX_RE.sub( "", dups_id )
    if "#" in base:
        file, name = base.split( "#", 1 )
        base = pathlib.PurePosixPath( file ).with_suffix( "" ).as_posix().replace( "/", "." ) + "." + name
    return prefix + base + ( f"#{m.group( 1 )}" if m else "" )


def dups_manifest( result, prefix="" ):
    """
    Turn the duplicate finder's output into the manifest shape that twin_groups reads.

    Requires:
        - result is the dict dups.find_duplicates returns: exact as lists of ids, near as { ids, jaccard }

    Ensures:
        - returns { "exact": [ { "members": [ { "id" } ] } ], "near": [ ... ] } with every id mapped to the index's id
    """
    def members( ids ): return { "members": [ { "id": index_id( i, prefix ) } for i in ids ] }
    return { "exact": [ members( ids ) for ids in result[ "exact" ] ], "near": [ members( pair[ "ids" ] ) for pair in result[ "near" ] ] }


def twin_map( result, prefix="" ):
    """
    Map each definition to the other members of its twin group.

    Ensures:
        - returns the answer of reuse_need_check.twin_groups over dups_manifest( result ): { id: sorted other members }
    """
    return nc.twin_groups( dups_manifest( result, prefix ) )


def partner_screen( kept, measures, vectors, floor, lookalike, matrix, top=PARTNER_TOP ):
    """
    Keep the seeds that have a plausible partner, by the stored vectors alone.

    Requires:
        - kept comes from eligible(); measures from measure(); vectors has ids and matrices, as vector_store.load_vectors returns
        - floor is a cosine from -1 to 1; lookalike is the shingle overlap at which keys.unlike drops a candidate; matrix names a matrix in vectors

    Ensures:
        - returns { ( kind, lang ): sorted ids } for work_alike and cross_language, with no model call and no embedding
        - the languages are py and ts, and any other language a kept seed has
        - a seed passes when its nearest candidate has a cosine of at least floor; the candidate is the nearest of the top neighbours that keys.unlike would keep, in the language the cell asks about
        - a seed with no row in vectors, and a seed with no kept candidate among its top neighbours, does not pass
    """
    import numpy as np
    mat     = np.asarray( vectors.matrices[ matrix ], dtype=np.float32 )
    norms   = np.linalg.norm( mat, axis=1, keepdims=True )
    unit    = mat / np.where( norms > 0, norms, 1.0 )
    row_of  = { i: n for n, i in enumerate( vectors.ids ) }
    langs   = sorted( { LANG_OF[ r[ "lang" ] ] for r in kept } | { "py", "ts" } )
    by_lang = { lang: [ r[ "id" ] for r in kept if LANG_OF[ r[ "lang" ] ] == lang and r[ "id" ] in row_of ] for lang in langs }
    passed  = { ( kind, lang ): [] for kind in SCREEN_KINDS for lang in langs }
    for kind in SCREEN_KINDS:
        for lang in langs:
            target  = lang if kind == "work_alike" else OTHER_LANG[ lang ]
            cands   = by_lang[ target ]
            if not cands: continue
            block   = unit[ [ row_of[ i ] for i in cands ] ]
            for seed in by_lang[ lang ]:
                sims  = block @ unit[ row_of[ seed ] ]
                order = np.argsort( -sims, kind="stable" )[ :top + 1 ]
                for k in order:
                    other = cands[ k ]
                    if other == seed or dups.jaccard( measures[ seed ].shingles, measures[ other ].shingles ) >= lookalike: continue
                    if sims[ k ] >= floor: passed[ ( kind, lang ) ].append( seed )
                    break
    return { cell: sorted( ids ) for cell, ids in passed.items() }


def cell_pool( kept, twins, all_ids, screen=None ):
    """
    Build the ( kind, language ) pool that the census and the draw read.

    Requires:
        - kept comes from eligible(); twins from twin_map(); all_ids is the set of every id in the index
        - screen is None or partner_screen() output

    Ensures:
        - near_copy: kept seeds with at least one twin that is in the index
        - work_alike and cross_language: every kept seed of that language, or with screen only those the screen passed for that cell
        - nothing: the files that hold at least NONE_MIN_SYMBOLS kept symbols of that language
        - keys of the result are ( kind, lang ) and values are sorted id lists
    """
    passing = None if screen is None else { cell: set( ids ) for cell, ids in screen.items() }
    pool    = collections.defaultdict( list )
    per_file = collections.defaultdict( list )
    for r in kept:
        lang = LANG_OF[ r[ "lang" ] ]
        mine = twins[ r[ "id" ] ] if r[ "id" ] in twins else []
        if any( t in all_ids for t in mine ): pool[ ( "near_copy", lang ) ].append( r[ "id" ] )
        for kind in SCREEN_KINDS:
            if passing is None or r[ "id" ] in passing[ ( kind, lang ) ]: pool[ ( kind, lang ) ].append( r[ "id" ] )
        per_file[ ( lang, r[ "file" ] ) ].append( r[ "id" ] )
    for ( lang, file ), ids in per_file.items():
        if len( ids ) >= NONE_MIN_SYMBOLS: pool[ ( "nothing", lang ) ].append( file )
    return { cell: sorted( ids ) for cell, ids in pool.items() }
