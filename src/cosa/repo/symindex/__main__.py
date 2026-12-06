"""
Command line for the symbol index:  python -m cosa.repo.symindex <command>

  - build   [--root R] [--out D]            build and publish the index; exit 3 if a tool was missing
  - fresh   [--root R] [--out D]            exit 0 when the published index matches the tree, else 1
  - dups    [--root R] [--min-nodes N] [--threshold T] [--public-only] [--json]   exit 3 when a tool was missing
  - diff    OLD_GEN NEW_GEN [--all]         symbols added, removed or changed between two generations
  - lint    [--root R] [--out D] [--wiki W] wiki findings as JSON lines; exit 1 when any
  - coverage --dirs D... --suffixes S... [--root R] [--exclude-dirs N...] [--exclude-suffixes S...]
             files the index selects against files git tracks; exit 1 on a difference or an empty index
"""
import argparse
import json
import pathlib
import sys

from cosa.repo.doc_lint.cli import tracked_files
from cosa.repo.symindex import build as build_mod
from cosa.repo.symindex.diff import diff_generations
from cosa.repo.symindex.dups import DEFAULT_MIN_NODE, DEFAULT_THRESH, find_duplicates
from cosa.repo.symindex.paths import default_out_dir, wiki_root
from cosa.repo.symindex.spec import SCRIPT_SUFFIXES, all_files, git_toplevel, iter_files, repo_keys, spec_for
from cosa.repo.symindex.wiki_lint import queue


def coverage_gap( spec, dirs, suffixes, exclude_dirs=(), exclude_suffixes=() ):
    """
    Compare the files the index selects with the files git tracks.

    Requires:
        - spec is the IndexSpec of a git working tree
        - dirs and exclude_dirs are posix strings; dirs are relative to spec.root
        - suffixes and exclude_suffixes are file name endings

    Ensures:
        - indexed is every file all_files(spec) lists; it says nothing about whether a file parsed
        - tracked is every git file under one of dirs with one of suffixes, less a file below a folder named in
          exclude_dirs and a file ending in one of exclude_suffixes; the index settings play no part in it
        - returns { indexed, tracked, only_in_index, only_in_git }: two counts and two sorted lists of paths

    Raises:
        - RuntimeError when git cannot list the files
    """
    indexed = { p.relative_to( spec.root ).as_posix() for p in all_files( spec ) }
    under   = tuple( d.rstrip( "/" ) + "/" for d in dirs )
    tracked = { p for p in tracked_files( spec.root, tuple( suffixes ), scoped=False )
                if p.startswith( under ) and not p.endswith( tuple( exclude_suffixes ) ) and not set( p.split( "/" )[ :-1 ] ) & set( exclude_dirs ) }
    return { "indexed": len( indexed ), "tracked": len( tracked ), "only_in_index": sorted( indexed - tracked ), "only_in_git": sorted( tracked - indexed ) }


def _parser():
    """Ensures: returns the argparse parser for every command."""
    ap  = argparse.ArgumentParser( prog="python -m cosa.repo.symindex", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter )
    sub = ap.add_subparsers( dest="cmd", required=True )
    for name in ( "build", "fresh", "dups", "lint" ):
        p = sub.add_parser( name )
        p.add_argument( "--root" )
        if name != "dups": p.add_argument( "--out" )
    sub.choices[ "dups" ].add_argument( "--min-nodes", type=int, default=DEFAULT_MIN_NODE )
    sub.choices[ "dups" ].add_argument( "--threshold", type=float, default=DEFAULT_THRESH )
    sub.choices[ "dups" ].add_argument( "--public-only", action="store_true", help="leave out private and nested definitions" )
    sub.choices[ "dups" ].add_argument( "--json", action="store_true" )
    sub.choices[ "lint" ].add_argument( "--wiki" )
    c = sub.add_parser( "coverage" )
    c.add_argument( "--root" )
    c.add_argument( "--dirs", nargs="+", required=True )
    c.add_argument( "--suffixes", nargs="+", required=True )
    c.add_argument( "--exclude-dirs", nargs="*", default=[] )
    c.add_argument( "--exclude-suffixes", nargs="*", default=[] )
    d = sub.add_parser( "diff" )
    d.add_argument( "old" ); d.add_argument( "new" ); d.add_argument( "--all", action="store_true" )
    return ap


def main( argv=None ):
    """
    Run one command.

    Ensures:
        - returns the process exit code: 0 ok, 1 findings / stale, 3 a build finished with a missing tool
        - coverage returns 0 only when the index selects at least one file and neither side has a file the other lacks
    """
    a = _parser().parse_args( argv )
    if a.cmd == "diff":
        print( json.dumps( diff_generations( a.old, a.new, a.all ), indent=2 ) ); return 0
    root = pathlib.Path( a.root ) if a.root else git_toplevel()
    spec = spec_for( root, *repo_keys( root ) )
    if a.cmd == "coverage":
        gap = coverage_gap( spec, a.dirs, a.suffixes, a.exclude_dirs, a.exclude_suffixes )
        print( json.dumps( gap, indent=2 ) )
        return 0 if gap[ "indexed" ] and not gap[ "only_in_index" ] and not gap[ "only_in_git" ] else 1
    if a.cmd == "build":
        res = build_mod.build( root, a.out ); h = res[ "header" ]
        print( f"symindex: {h[ 'counts' ][ 'symbols' ]} symbols, {h[ 'counts' ][ 'routes' ]} routes -> {res[ 'gen_dir' ]}" )
        if h[ "missing_dependencies" ]:
            print( f"symindex: WARNING missing dependencies: {', '.join( h[ 'missing_dependencies' ] )}", file=sys.stderr ); return 3
        return 0
    if a.cmd == "dups":
        rep = find_duplicates( spec, iter_files( spec, spec.py_roots, { ".py" } ), a.min_nodes, a.threshold,
                               js_files=iter_files( spec, spec.js_roots, set( SCRIPT_SUFFIXES ) ), include_private=not a.public_only )
        if a.json: print( json.dumps( rep, indent=2 ) )
        else:
            for g in rep[ "exact" ]: print( f"EXACT x{len( g )}: " + " == ".join( g ) )
            for n in rep[ "near" ]: print( f"NEAR {n[ 'jaccard' ]}: " + " ~ ".join( n[ "ids" ] ) )
        print( f"symindex: {len( rep[ 'exact' ] )} exact groups, {len( rep[ 'near' ] )} near pairs", file=sys.stderr )
        missing = rep[ "provenance" ][ "missing_dependencies" ]
        if missing:
            print( f"symindex: WARNING missing dependencies: {', '.join( missing )}; the report covers Python only", file=sys.stderr ); return 3
        return 1 if rep[ "exact" ] or rep[ "near" ] else 0
    out   = pathlib.Path( a.out ) if a.out else default_out_dir( root )
    if a.cmd == "fresh": return 0 if build_mod.is_fresh( spec, out ) else 1
    gen   = build_mod.ensure( root, out )
    wiki  = pathlib.Path( a.wiki ) if a.wiki else wiki_root( root )
    items = queue( wiki, gen )
    for item in items: print( json.dumps( item ) )
    return 1 if items else 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
