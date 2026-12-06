"""
Branch coverage of the Dart extractor script, measured with the Dart VM.

The script runs under the VM service with pause-on-exit and branch collection on, in a scratch
project that pins the coverage package. The production pubspec does not change. A line or
branch no fixture reaches is listed here by its source text, with the reason.

Venue: :7999-eligible. Every file is written under the test's temporary folder; no model call.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.repo.symindex import dart_extractor as de
from tests.unit.test_dart_extractor import FIXTURE, PRIVATE_OWNERS, dart                    # noqa: F401 - fixture
from tests.unit.test_duplicate_check_dart import CONTAINERS, JUDGED, LEFT_OUT

COVERAGE_VERSION = "1.15.1"
TIMEOUT          = 600

# Shapes the other fixtures do not hold.
EXTRAS = {
    "calls"      : "void many() {\n" + "".join( f"  c{i}();\n" for i in range( 55 ) ) + "}\n",
    "literals"   : "double d() { final s = 'a'; return 1.5; }\n",
    "declared"   : "class C extends B { C( this.v, super.w, void cb( int x ), { int y = 0 } ) { for ( final i in [] ) {} try {} catch ( e, s ) {} var ( p, q ) = ( 1, 2 ); int inner( int z ) => z; final k = () => 1; } int v; }\n",
    "created"    : "void f() { new List.filled( 1, 0 ); const Duration(); }\n",
    "docs"       : "/**\n *\n * Second line says it.\n */\nvoid a() {}\n///\nvoid b() {}\n/** */\nvoid c() {}\n",
    "annotated"  : "class C {\n  @override\n  @deprecated\n  String toString() {\n    return 'x';\n  }\n}\n",
    "top level"  : "int get g => 1;\nset s( int v ) {}\n",
    "extensions" : "extension on List<int> { int get n => 1; }\n",
    "local"      : "void outer() { void inner() {} inner(); }\n",
    "generics"   : "T same<T>( T v ) => v;\n",
    "param doc"  : "int documented() {\n  int inner( /// A doc comment on a parameter inside a body.\n  int z ) => z;\n  return inner( 1 );\n}\n",
}


def fixture_sources():
    """Ensures: returns one source per fixture file, from here and the other Dart tests."""
    return [ FIXTURE, PRIVATE_OWNERS, JUDGED, *LEFT_OUT.values(), *( text for text, _ in CONTAINERS.values() ), *EXTRAS.values() ]


def run_under_coverage( dart, project, request, out ):
    """
    Run the script once under the VM service and write what the VM covered.

    Requires:
        - project holds bin/dart_extract.dart and resolved packages; request is the script's stdin object

    Ensures:
        - writes the VM's coverage JSON, branches included, to out
        - returns the script's own JSON answer
    """
    vm = subprocess.Popen( [ dart, "--pause-isolates-on-exit", "--disable-service-auth-codes", "--enable-vm-service=0", "--branch-coverage", "bin/dart_extract.dart" ],
                           cwd=project, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True )
    try:
        vm.stdin.write( json.dumps( request ) + "\n" )
        vm.stdin.close()
        url  = re.search( r"http://\S+", vm.stdout.readline() ).group( 0 )
        done = subprocess.run( [ dart, "run", "coverage:collect_coverage", "--uri", url, "--resume-isolates", "--wait-paused", "--branch-coverage", "-o", str( out ) ],
                               cwd=project, capture_output=True, text=True, timeout=TIMEOUT )
        assert done.returncode == 0, done.stderr[ -600: ]
        answer = [ line for line in vm.stdout.read().splitlines() if line.startswith( "{" ) ]
        assert vm.wait( TIMEOUT ) == 0 and answer
        return json.loads( answer[ -1 ] )
    finally:
        if vm.poll() is None: vm.kill()


def hits_of( lcov, script ):
    """Ensures: returns { ( kind, line, block, branch ): hit count } for one script."""
    hits, mine = {}, False
    for row in lcov.splitlines():
        tag, _, value = row.partition( ":" )
        if tag == "SF": mine = value.endswith( f"/bin/{script}" )
        if not mine or tag not in ( "DA", "BRDA" ): continue
        *where, count = value.split( "," )
        hits[ ( tag, *where ) ] = 0 if count == "-" else int( count )
    return hits


@pytest.fixture( scope="module" )
def measured( dart, tmp_path_factory ):
    """Ensures: returns ( hits of both runs summed, the script's lines, both answers )."""
    base    = tmp_path_factory.mktemp( "dartcov" )
    project = base / "project"
    ( project / "bin" ).mkdir( parents=True )
    ( project / "pubspec.yaml" ).write_text( de.PUBSPEC + f"  coverage: {COVERAGE_VERSION}\n", encoding="utf-8" )
    shutil.copyfile( cu.get_project_root() + de.SCRIPT_REL, project / "bin" / "dart_extract.dart" )
    for flags in ( [ "--offline" ], [] ):
        got = subprocess.run( [ dart, "pub", "get", *flags ], cwd=project, capture_output=True, text=True, timeout=TIMEOUT )
        if got.returncode == 0: break
    assert got.returncode == 0, got.stderr[ -600: ]
    root = base / "app"
    ( root / "lib" ).mkdir( parents=True )
    files = []
    for i, text in enumerate( fixture_sources() ):
        files.append( root / "lib" / f"f{i}.dart" )
        files[ -1 ].write_text( text, encoding="utf-8" )
    outside = base / "outside.dart"
    outside.write_text( "int out() => 1;\n", encoding="utf-8" )
    broken = root / "lib" / "broken.dart"
    broken.write_text( "int broken( {\n", encoding="utf-8" )
    names = [ str( f ) for f in [ *files, outside, broken, root / "lib" / "gone.dart" ] ]
    answers, total = [], {}
    for i, request in enumerate( ( { "root": str( root ), "files": names, "bodies": True }, { "root": f"{root}/", "files": names } ) ):
        raw, lcov = base / f"cov{i}.json", base / f"cov{i}.info"
        answers.append( run_under_coverage( dart, project, request, raw ) )
        done = subprocess.run( [ dart, "run", "coverage:format_coverage", "--lcov", "--in", str( raw ), "--out", str( lcov ), "--report-on", "bin",
                                 "--packages", ".dart_tool/package_config.json" ], cwd=project, capture_output=True, text=True, timeout=TIMEOUT )
        assert done.returncode == 0, done.stderr[ -600: ]
        for key, count in hits_of( lcov.read_text( encoding="utf-8" ), "dart_extract.dart" ).items():
            total[ key ] = total.get( key, 0 ) + count
    source = ( project / "bin" / "dart_extract.dart" ).read_text( encoding="utf-8" ).split( "\n" )
    return total, source, answers


def unreached( total, source ):
    """Ensures: returns the sorted ( kind, line text ) of everything no run reached."""
    return sorted( { ( key[ 0 ], source[ int( key[ 1 ] ) - 1 ].strip() ) for key, count in total.items() if count == 0 } )


def test_the_report_holds_lines_and_branches_and_the_runs_read_the_fixtures( measured ):
    total, _, ( with_bodies, without ) = measured
    assert sum( 1 for key in total if key[ 0 ] == "DA" ) > 100 and sum( 1 for key in total if key[ 0 ] == "BRDA" ) > 40
    assert with_bodies[ "defs" ] and without[ "records" ] and "lib/broken.dart" in with_bodies[ "parse_errors" ]


# ( DA or BRDA, the line's source text ) : why no fixture reaches it
UNREACHED = {}


def test_no_line_or_branch_of_the_extractor_script_is_unreached_without_a_listed_reason( measured ):
    total, source, _ = measured
    assert unreached( total, source ) == sorted( UNREACHED ), json.dumps( unreached( total, source ), indent=1 )


def test_the_report_reader_keeps_only_the_named_script_and_reads_a_dash_as_never_taken():
    lcov = "SF:/p/bin/other.dart\nDA:1,3\nend_of_record\nSF:/p/bin/dart_extract.dart\nDA:2,0\nBRDA:2,0,1,-\nBRDA:3,0,0,4\nLF:1\n"
    assert hits_of( lcov, "dart_extract.dart" ) == { ( "DA", "2" ): 0, ( "BRDA", "2", "0", "1" ): 0, ( "BRDA", "3", "0", "0" ): 4 }
