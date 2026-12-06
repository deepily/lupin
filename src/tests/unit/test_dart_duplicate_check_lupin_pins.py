"""
Pins of Lupin behaviour, read before Dart entered the duplicate check.

Each value below was read from the tree before the first Dart edit. A change here means Lupin
behaves differently, which the plan step for Dart says it must not.
"""
import hashlib
import json
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.repo.duplicate_check import extract, frozen, structural
from cosa.repo.duplicate_check.proof import label_prep
from cosa.repo.symindex import dart_extractor as de
from cosa.repo.symindex import spec as sp
from lupin_mcp import duplicate_check_daily as daily
from tests.unit.test_dart_extractor import FIXTURE, dart, mobile                    # noqa: F401 - fixtures

CONFIG_SHA        = "8bc06d8d4d194db603b2765a71ba1e241499397c9aa3d76a2d9950ef451a69c1"
DART_RECORDS_SHA  = "2889e83f486160dc0a00a82867469afc6b10b324da39d57ac724d5e8fda244ba"   # the records without end_line or start_line, as first read
DART_END_LINE_SHA = "18974d94b88bd7f814e95bd49d45355bc6e57c507bd17a8780fed838283a7165"   # with end_line, added on purpose for record_search (row 2c96ef9e)
DART_FULL_SHA     = "d186bad919d0db6cd428e8078ce33e4974de6653768e04093ab2cc2099eafe8a"   # with start_line too, so a doc comment is in the span (row e6df4053)
LUPIN_EXTRACT_SHA = "536068d992872c5214c9823f485f064af33f5539b92ed96216061d47668c0ec5"

PY_SOURCE = "class Box:\n    def twice( self, n ):\n        total = n * 2\n        return max( total, 0 )\n"
TS_SOURCE = "export function twice( n: number ): number {\n    const total = n * 2;\n    return Math.max( total, 0 );\n}\n"
OLD_KEYS  = ( "definitions", "skipped_python", "skipped_script", "script_accounts", "repeated_ids" )


def _sha( value ):
    return hashlib.sha256( json.dumps( value, sort_keys=True ).encode( "utf-8" ) ).hexdigest()


def test_the_frozen_configuration_sha_is_unchanged():
    assert frozen.live_config()[ "config_sha" ] == CONFIG_SHA


def test_the_index_records_of_a_dart_fixture_are_byte_identical( mobile ):
    records = de.extract_dart( mobile.root, [ mobile.file ], mobile.data )
    assert _sha( records ) == DART_FULL_SHA
    assert _sha( [ { key: value for key, value in r.items() if key != "start_line" } for r in records ] ) == DART_END_LINE_SHA   # start_line is the latest change
    assert _sha( [ { key: value for key, value in r.items() if key not in ( "start_line", "end_line" ) } for r in records ] ) == DART_RECORDS_SHA   # and the two spans the only ones


def test_the_extraction_of_a_python_and_script_tree_is_unchanged( tmp_path ):
    ( tmp_path / "m.py" ).write_text( PY_SOURCE, encoding="utf-8" )
    ( tmp_path / "m.ts" ).write_text( TS_SOURCE, encoding="utf-8" )
    report = extract.extract_tree( tmp_path, [ tmp_path / "m.py", tmp_path / "m.ts" ], "new" )
    assert _sha( { key: report[ key ] for key in OLD_KEYS } ) == LUPIN_EXTRACT_SHA


def test_the_jscpd_command_of_a_python_and_script_run_names_typescript_and_javascript_only( tmp_path, monkeypatch ):
    seen = []
    def run( cmd, **kwargs ):
        seen.append( cmd )
        if cmd[ -1 ] == "--version": return subprocess.CompletedProcess( cmd, 0, "jscpd 5.3.3", "" )
        out = cmd[ cmd.index( "--output" ) + 1 ]
        with open( out + "/jscpd-report.json", "w", encoding="utf-8" ) as handle: handle.write( '{"duplicates": []}' )
        return subprocess.CompletedProcess( cmd, 0, "", "" )
    monkeypatch.setattr( structural, "_jscpd_script", lambda: ( "node", "jscpd" ) )
    monkeypatch.setattr( structural.subprocess, "run", run )
    structural.run_jscpd( tmp_path, [ "client" ], frozen.live_config() )
    scan = seen[ 1 ]
    assert scan[ :10 ] == [ "node", "jscpd", "--min-tokens", "50", "--min-lines", "5", "--max-size", "5mb", "--format", "typescript,javascript" ]
    assert scan[ 10:13 ] == [ "--reporters", "json", "--output" ] and scan[ 14: ] == [ "." ]


def test_lupin_tracks_no_mocks_dart_file_so_a_new_skip_suffix_leaves_its_index_as_it_was():
    listed = subprocess.run( [ "git", "-C", cu.get_project_root(), "ls-files", "*.dart" ], capture_output=True, text=True, check=True ).stdout.split()
    assert listed == [ "src/cosa/repo/symindex/dart_extract.dart" ]


def test_lupins_own_spec_indexes_no_dart():
    assert sp.spec_for( cu.get_project_root() ).dart_roots == ()


def _git( root, *args ):
    return subprocess.run( [ "git", "-C", str( root ), *args ], capture_output=True, text=True, check=True ).stdout.strip()


def test_a_window_that_touches_a_dart_file_yields_no_dart_and_needs_no_dart_sdk( tmp_path, monkeypatch ):
    monkeypatch.setattr( de, "find_dart", lambda root: pytest.fail( "Lupin must not look for dart" ) )
    root = tmp_path / "repo"
    root.mkdir()
    _git( root, "init", "-q" )
    _git( root, "config", "user.email", "t@t" )
    _git( root, "config", "user.name", "t" )
    _git( root, "commit", "-q", "--allow-empty", "-m", "start" )
    start = _git( root, "rev-parse", "HEAD" )
    ( root / "dart_extract.dart" ).write_text( FIXTURE, encoding="utf-8" )
    ( root / "m.py" ).write_text( PY_SOURCE, encoding="utf-8" )
    _git( root, "add", "dart_extract.dart", "m.py" )
    _git( root, "commit", "-q", "-m", "add" )
    window = { "start": start, "end": _git( root, "rev-parse", "HEAD" ), "commits": [ _git( root, "rev-parse", "HEAD" ) ] }
    assert daily.changed_files( root, window ) == [ "m.py" ]


def test_lupins_pool_is_its_package_python_and_its_client_folder_and_nothing_else( tmp_path ):
    root  = tmp_path / "repo"
    files = { "src/cosa/a.py": PY_SOURCE, "src/lupin_mcp/b.py": PY_SOURCE.replace( "Box", "Crate" ), "other/c.py": PY_SOURCE,
              f"{label_prep.CLIENT_DIR}/widget.js": TS_SOURCE, "src/scripts/tool.js": TS_SOURCE, "src/cosa/repo/symindex/x.dart": FIXTURE }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir( parents=True, exist_ok=True )
        path.write_text( text, encoding="utf-8" )
    _git( root, "init", "-q" )
    _git( root, "add", "-A" )
    got = label_prep.tree_definitions( root )
    assert sorted( { d[ "file" ] for d in got[ "server_defs" ] } ) == [ "src/cosa/a.py", "src/lupin_mcp/b.py" ]
    assert sorted( { d[ "file" ] for d in got[ "client_defs" ] } ) == [ f"{label_prep.CLIENT_DIR}/widget.js" ]
