"""
Census: a unit-tier test file that asks for a real Postgres server says so.

The guard refuses an unmarked connection with the driver's own "cannot connect" error, so such a test would skip quietly.
This census finds the files that reach for a server and requires the allows_real_database marker in each.
"""
import os
import re
import subprocess

from cosa.utils.unit_db_guard import is_unit_path

REACHES_FOR_A_SERVER = re.compile( r"\bclone_server_url\(|create_engine\( *(?:auto_migrate\.)?resolve_database_url\(|\bpsycopg2\.connect\(" )
MARKER               = "allows_real_database"
FAKED                = {
    "src/tests/unit/test_template_database_helper.py"  : "builds the server URL and hands it to a fake engine factory",
    "src/tests/unit/test_unit_db_guard.py"             : "plants connections to prove they are refused",
}


def unit_test_files( root ):
    """Ensures: returns the tracked test files of the unit tiers, as paths from the root."""
    listed = subprocess.run( [ "git", "ls-files", "src/*test_*.py" ], cwd=root, capture_output=True, text=True, check=True ).stdout.split()
    return [ path for path in listed if is_unit_path( os.path.join( root, path ) ) and os.path.basename( path ).startswith( "test_" ) ]


def files_reaching_for_a_server( root, paths ):
    """Ensures: returns { path: text } for the files whose text reaches for a real server."""
    found = {}
    for path in paths:
        with open( os.path.join( root, path ), encoding="utf-8" ) as handle: text = handle.read()
        if REACHES_FOR_A_SERVER.search( text ): found[ path ] = text
    return found


def test_every_unit_test_file_that_reaches_for_a_real_server_opts_in():
    root  = os.environ[ "LUPIN_ROOT" ]
    paths = unit_test_files( root )
    assert len( paths ) > 2000, f"the census walked only {len( paths )} files"
    found = files_reaching_for_a_server( root, paths )
    assert len( found ) >= 6, f"the census found only {sorted( found )}"
    unmarked = sorted( path for path, text in found.items() if MARKER not in text and path not in FAKED )
    assert unmarked == [], f"these reach for a real server and would skip quietly; mark them {MARKER} or list them with a reason: {unmarked}"


def test_every_listed_fake_still_reaches_for_a_server():
    root = os.environ[ "LUPIN_ROOT" ]
    here = [ path for path in FAKED if os.path.exists( os.path.join( root, path ) ) ]
    assert sorted( here ) == sorted( FAKED )
    assert sorted( files_reaching_for_a_server( root, FAKED ) ) == sorted( FAKED )
