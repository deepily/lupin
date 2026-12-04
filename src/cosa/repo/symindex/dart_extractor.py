"""
Dart extractor: reads the declarations of a Flutter tree with the Dart analyzer.

Implements the extractor contract in extractor_contract for language "dart". The parse is
syntactic only (the analyzer's parseString). It is run by dart_extract.dart inside a scratch
pub project under the repo's data directory. Nothing is written into the tree being indexed,
and no `pub get` runs there.
"""

import json
import os
import shutil
import subprocess
import sys

import cosa.utils.util as cu

from .errors import DependencyMissing
from .extractor_contract import validate_record

ANALYZER_VERSION = "7.7.1"
PIN_ALGORITHM    = f"dart-analyzer-parseString/{ANALYZER_VERSION}"
SCRATCH_NAME     = "dart-scratch"
SCRIPT_REL       = "/src/cosa/repo/symindex/dart_extract.dart"
PUBSPEC          = f"name: dart_symbols\npublish_to: none\nenvironment:\n  sdk: ^3.6.0\ndependencies:\n  analyzer: {ANALYZER_VERSION}\n"
RUN_TIMEOUT      = 600


def sibling_dart():
    """
    Find the Flutter SDK's dart beside the lupin repository, where lupin-mobile keeps it.

    Requires:
        - LUPIN_ROOT names a lupin checkout or one of its worktrees

    Ensures:
        - walks up from the project root and returns the first lupin-mobile/flutter/bin/dart found
          beside an ancestor, which covers the main checkout and any worktree under .claude/worktrees
        - returns None when there is none

    Raises:
        - nothing
    """
    here = os.path.abspath( cu.get_project_root() )
    while here != os.path.dirname( here ):
        candidate = os.path.join( here, "lupin-mobile", "flutter", "bin", "dart" )
        if os.path.exists( candidate ): return candidate
        here = os.path.dirname( here )
    return None


def find_dart( root ):
    """
    Locate the dart executable.

    Requires:
        - root is the index root, a git working-tree root, or None when it is not known

    Ensures:
        - returns the first of: the LUPIN_DART override, root/flutter/bin/dart (only when root
          is given), dart on the search path, the lupin-mobile SDK beside the lupin checkout
        - returns None when none exists

    Raises:
        - nothing
    """
    override = os.environ.get( "LUPIN_DART" )
    if override and os.path.exists( override ): return override
    if root is not None:
        bundled = os.path.join( str( root ), "flutter", "bin", "dart" )
        if os.path.exists( bundled ): return bundled
    return shutil.which( "dart" ) or sibling_dart()


def check_dependencies( root=None ):
    """
    Say whether Dart and the analyzer package are usable, without extracting anything.

    Requires:
        - root is the index root, or None to look only at LUPIN_DART and the search path

    Ensures:
        - returns None when dart is found and the analyzer package is in the pub cache
        - the pub cache is PUB_CACHE, else ~/.pub-cache

    Raises:
        - DependencyMissing with what "dart" when no dart executable is found
        - DependencyMissing with what "analyzer" when the pinned analyzer is not in the pub cache
    """
    if find_dart( root ) is None: raise DependencyMissing( "dart", "no flutter/bin/dart under the index root, no LUPIN_DART, none on the search path" )
    cache = os.environ.get( "PUB_CACHE" ) or os.path.join( os.path.expanduser( "~" ), ".pub-cache" )
    if not os.path.isdir( os.path.join( cache, "hosted", "pub.dev", f"analyzer-{ANALYZER_VERSION}" ) ):
        raise DependencyMissing( "analyzer", f"analyzer-{ANALYZER_VERSION} is not in the pub cache {cache}" )


def _write_if_changed( path, text ):
    """
    Write a text file only when its content differs.

    Requires:
        - the parent directory of path exists

    Ensures:
        - returns True when the file was written, False when it already held text
        - the file is UTF-8

    Raises:
        - OSError when the write fails
    """
    current = None
    if os.path.exists( path ):
        with open( path, encoding="utf-8" ) as handle: current = handle.read()
    if current == text: return False
    with open( path, "w", encoding="utf-8" ) as handle: handle.write( text )
    return True


def prepare_scratch( dart, data_root, runner=subprocess.run ):
    """
    Create or refresh the scratch pub project that holds the extractor script.

    Requires:
        - dart is the path of a dart executable
        - data_root is the repo's own data directory, never the tree being indexed

    Ensures:
        - returns the scratch directory, with pubspec.yaml, bin/dart_extract.dart and resolved packages
        - the directory is under LUPIN_DART_SCRATCH_DIR when that is set, else under data_root;
          the test container sets it because the repo's data folder is read-only there
        - `pub get` runs offline first and online only when the offline run fails
        - an unchanged project with resolved packages skips `pub get`

    Raises:
        - DependencyMissing when the analyzer package cannot be resolved
        - OSError when the project files cannot be written
    """
    scratch = os.path.join( os.environ.get( "LUPIN_DART_SCRATCH_DIR" ) or str( data_root ), SCRATCH_NAME )
    os.makedirs( os.path.join( scratch, "bin" ), exist_ok=True )
    with open( cu.get_project_root() + SCRIPT_REL, encoding="utf-8" ) as handle: script = handle.read()
    changed  = _write_if_changed( os.path.join( scratch, "pubspec.yaml" ), PUBSPEC )
    changed |= _write_if_changed( os.path.join( scratch, "bin", "dart_extract.dart" ), script )
    if not changed and os.path.exists( os.path.join( scratch, ".dart_tool", "package_config.json" ) ): return scratch
    for flags in ( [ "--offline" ], [] ):
        res = runner( [ dart, "pub", "get", *flags ], cwd=scratch, capture_output=True, text=True, encoding="utf-8", timeout=RUN_TIMEOUT )
        if res.returncode == 0: return scratch
    raise DependencyMissing( f"analyzer {ANALYZER_VERSION} for dart", res.stderr.strip()[ :200 ] )


def extract_dart( root, files, data_root, runner=subprocess.run, warnings=None, unparsed=None, bodies=False ):
    """
    Return Dart declaration records, or the judged definitions with their bodies.

    Requires:
        - root is the index root; nothing under it is written
        - files are absolute .dart paths taken from the index spec; this function never globs
        - data_root is the repo's own data directory
        - warnings is a list to append to, or None to print to stderr
        - unparsed is a list to append to, or None

    Ensures:
        - returns [] for no files, without looking for dart
        - each record has lang "dart", passes validate_record and has an end_line, the last line of the declaration;
          record_search gives a hit only to a definition whose span holds it
        - each record also has a start_line, the first line of its /// comment or annotations, or its line when it has
          neither; the span runs from start_line to end_line, so a hit on a doc comment stays with its definition
        - a file with parse errors yields no records, and one warning naming the file and its
          error count, because error recovery can put a declaration in the wrong scope
        - each such file's root-relative path is also appended to unparsed, so the index header can
          list it and a reader of the header sees what was skipped, not only a reader of stderr
        - typedefs, top-level variables and constants are not indexed; the contract has no kind for them
        - with bodies the return is { "defs", "scanned", "skipped" } instead, and without it the return is what it always was
        - defs holds the functions, methods, constructors, getters, setters and operators that have a block or expression body, each a record
          with end_line, text, calls, declared, kinds and nodes, which is the length of kinds; containers, bodiless, abstract and redirecting
          members, closures and local functions are not in it
        - scanned holds { file, function_like_total, anonymous_walked } for each file read, and skipped the files not read or with parse errors

    Raises:
        - DependencyMissing when dart or the analyzer package is not available
        - RuntimeError carrying the analyzer script's stderr when the script fails
        - ValueError for a record that fails validate_record or has no end_line
    """
    if not files: return { "defs": [], "scanned": [], "skipped": [] } if bodies else []
    dart = find_dart( root )
    if dart is None: raise DependencyMissing( "dart", "no flutter/bin/dart under the index root, no LUPIN_DART, none on the search path" )
    scratch = prepare_scratch( dart, data_root, runner )
    request = { "root": str( root ), "files": [ str( f ) for f in files ] }
    if bodies: request[ "bodies" ] = True
    payload = json.dumps( request ) + "\n"
    res = runner( [ dart, "run", "bin/dart_extract.dart" ], cwd=scratch, input=payload, capture_output=True, text=True, encoding="utf-8", timeout=RUN_TIMEOUT )
    if res.returncode != 0: raise RuntimeError( f"dart_extract.dart failed (exit {res.returncode}): {res.stderr.strip()[ :500 ]}" )
    parsed  = json.loads( res.stdout )
    records = parsed[ "defs" if bodies else "records" ]
    for name, count in sorted( parsed[ "parse_errors" ].items() ):
        message = f"{name}: {count} parse errors, file skipped"
        if unparsed is not None: unparsed.append( name )
        if warnings is None: print( f"[symindex] WARNING: {message}", file=sys.stderr )
        else: warnings.append( message )
    for rec in records:
        rec[ "lang" ] = "dart"
        if bodies: rec[ "nodes" ] = len( rec[ "kinds" ] )
        validate_record( rec )
        if "end_line" not in rec: raise ValueError( f"{rec[ 'file' ]}: {rec[ 'name' ]} has no end_line; record_search drops every hit in a file whose records have none" )
    if bodies: return { "defs": records, "scanned": parsed[ "scanned" ], "skipped": parsed[ "skipped" ] }
    return records
