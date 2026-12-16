"""Unit tests of the hold file a harness run keeps on the test VM."""
import os
import re

import pytest

from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import hold

ROOT = os.environ.get( "LUPIN_ROOT", os.getcwd() )


def test_the_file_is_there_while_the_block_runs_and_gone_after( tmp_path ):
    folder = tmp_path / "reuse-experiment" / "HOLD.d"
    with hold.held( str( folder ), "run-1" ) as path:
        assert path == str( folder / "run-1" )
        assert re.fullmatch( rf"run run-1 pid {os.getpid()} since \S+\+00:00\n", ( folder / "run-1" ).read_text() )
    assert os.listdir( folder ) == []


def test_the_file_is_removed_when_the_block_raises( tmp_path ):
    with pytest.raises( RuntimeError ):
        with hold.held( str( tmp_path ), "run-1" ): raise RuntimeError( "boom" )
    assert os.listdir( tmp_path ) == []


def test_a_file_someone_already_removed_is_not_an_error_and_others_are_left( tmp_path ):
    ( tmp_path / "other-run" ).write_text( "" )
    with hold.held( str( tmp_path ), "run-1" ) as path: os.remove( path )
    assert os.listdir( tmp_path ) == [ "other-run" ]


def test_no_folder_holds_nothing():
    with hold.held( None, "run-1" ) as path: assert path is None


def test_a_file_of_the_same_run_id_is_refused_and_left_as_it_is( tmp_path ):
    ( tmp_path / "run-1" ).write_text( "another process\n" )
    with pytest.raises( err.HarnessError ) as caught:
        with hold.held( str( tmp_path ), "run-1" ): pytest.fail( "the block ran" )
    assert caught.value.code == err.HOLD_FAILED and str( tmp_path / "run-1" ) in caught.value.detail
    assert ( tmp_path / "run-1" ).read_text() == "another process\n"


def test_a_folder_that_cannot_be_made_is_refused( tmp_path ):
    ( tmp_path / "file" ).write_text( "" )
    with pytest.raises( err.HarnessError ) as caught:
        with hold.held( str( tmp_path / "file" / "HOLD.d" ), "run-1" ): pytest.fail( "the block ran" )
    assert caught.value.code == err.HOLD_FAILED


def test_the_script_looks_in_the_folder_the_harness_names():
    with open( os.path.join( ROOT, "src", "scripts", "lupin-vm.sh" ), encoding="utf-8" ) as f:
        assert f'VM_HOLD_DIR="${{LUPIN_VM_HOLD_DIR:-{hold.VM_FOLDER}}}"' in f.read()
