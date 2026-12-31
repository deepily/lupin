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


@pytest.mark.parametrize( "failure", [ RuntimeError, KeyboardInterrupt ] )
def test_the_file_stays_after_a_failure_when_a_cleanup_follows( tmp_path, failure ):
    with pytest.raises( failure ):
        with hold.held( str( tmp_path ), "run-1", keep_on_failure=True ): raise failure( "boom" )
    assert os.listdir( tmp_path ) == [ "run-1" ]


def test_the_file_goes_after_a_good_end_even_when_a_cleanup_follows( tmp_path ):
    with hold.held( str( tmp_path ), "run-1", keep_on_failure=True ): pass
    assert os.listdir( tmp_path ) == []


def test_a_file_someone_already_removed_is_not_an_error( tmp_path ):
    with hold.held( str( tmp_path ), "run-1" ) as path: os.remove( path )
    assert os.listdir( tmp_path ) == []


@pytest.mark.parametrize( "keep", [ False, True ] )
def test_a_second_run_is_refused_while_another_holds_and_only_its_own_file_goes( tmp_path, keep ):
    ( tmp_path / "other-run" ).write_text( "" )
    with pytest.raises( err.HarnessError ) as caught:
        with hold.held( str( tmp_path ), "run-1", keep_on_failure=keep ): pytest.fail( "the block ran" )
    assert caught.value.code == err.HOLD_FAILED and "other-run" in caught.value.detail
    assert os.listdir( tmp_path ) == [ "other-run" ]


def test_the_holder_is_the_process_that_wrote_the_file_and_nothing_else_names_one( tmp_path ):
    with hold.held( str( tmp_path ), "run-1" ) as path: assert hold.holder_pid( path ) == os.getpid()
    for name, text in ( ( "a", "by hand\n" ), ( "b", "run run-1 pid 7 since now\n" ), ( "c", "" ) ):
        ( tmp_path / name ).write_text( text )
        assert hold.holder_pid( str( tmp_path / name ) ) is None


def test_a_process_is_the_runs_own_only_when_the_run_id_is_one_of_its_arguments( tmp_path ):
    ( tmp_path / "7" ).mkdir()
    ( tmp_path / "7" / "cmdline" ).write_bytes( b"python\0--run-id\0run-1\0" )
    assert hold.runs_now( 7, "run-1", proc=str( tmp_path ) ) is True
    assert hold.runs_now( 7, "run", proc=str( tmp_path ) ) is False
    assert hold.runs_now( 8, "run-1", proc=str( tmp_path ) ) is False


def test_this_process_is_never_the_run_even_with_its_id_in_the_arguments( tmp_path ):
    ( tmp_path / str( os.getpid() ) ).mkdir()
    ( tmp_path / str( os.getpid() ) / "cmdline" ).write_bytes( b"run-1\0" )
    assert hold.runs_now( os.getpid(), "run-1", proc=str( tmp_path ) ) is False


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
