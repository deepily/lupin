"""
The unit runner leaves out its one outside test file when the tree does not have it.

The runner is copied into a scratch tree with a pytest that only records its arguments.
"""
import os
import shutil
import subprocess

import pytest

RUNNER = "src/tests/run-unit-tests.sh"
NAMED  = "src/tests/parity_oracle/test_tier0.py"


@pytest.mark.parametrize( "present", [ True, False ], ids=[ "file-present", "file-absent" ] )
def test_the_named_file_is_passed_only_when_it_exists( tmp_path, present ):
    root = os.environ[ "LUPIN_ROOT" ]
    shutil.copytree( os.path.join( root, "src/scripts/lib" ), tmp_path / "src/scripts/lib" )
    ( tmp_path / "src/tests/unit" ).mkdir( parents=True )
    shutil.copy2( os.path.join( root, RUNNER ), tmp_path / RUNNER )
    recorder = tmp_path / ".venv/bin/pytest"
    recorder.parent.mkdir( parents=True )
    recorder.write_text( '#!/bin/bash\n[ "$1" = "--version" ] && exit 0\nprintf "%s\\n" "$@" > "$SEEN"\n' )
    recorder.chmod( 0o755 )
    if present:
        ( tmp_path / NAMED ).parent.mkdir( parents=True )
        ( tmp_path / NAMED ).write_text( "" )
    env = dict( os.environ, LUPIN_UNIT_SCOPE="off", LUPIN_UNIT_WORKERS="0", LUPIN_COVERAGE="", SEEN=str( tmp_path / "seen" ) )

    done = subprocess.run( [ str( tmp_path / RUNNER ) ], env=env, capture_output=True, text=True, timeout=120 )

    assert done.returncode == 0, done.stderr
    seen = ( tmp_path / "seen" ).read_text().split( "\n" )
    assert "src/tests/unit/" in seen
    assert ( NAMED in seen ) is present
    assert ( f"{NAMED} is not in this tree, so it is left out" in done.stderr ) is not present
    assert "" not in seen[ :-1 ], "an empty argument would name the whole tree"
