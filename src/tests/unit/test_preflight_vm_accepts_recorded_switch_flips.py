"""
The preflight's drift check lets recorded switch flips through, and nothing else.

A deploy writes recorded flips back into the tracked configuration file. So the VM's tree is dirty after
every deploy that has a flip to keep. These tests commit a small file and flip through the real writer.
They then call the preflight library's function. `docker` and `sudo` are stubs; git and the module are real.
"""
import os
import pathlib
import subprocess
import sys

import pytest

import cosa.rest.cron_job_switches as sw
import cosa.utils.util as cu

ROOT      = pathlib.Path( cu.get_project_root() )
LIB       = ROOT / "src" / "scripts" / "lib" / "preflight-vm-lib.sh"
PREFLIGHT = ROOT / "src" / "scripts" / "preflight-vm.sh"
INI       = "src/conf/lupin-app.ini"
JOB       = "vector-refresh-lupin"
OTHER     = "wiki-librarian-lupin"
SHIPPED   = f"""[default]

[Lupin: Baseline]
switch flips stay in server section = false
cron job {JOB} enabled = false
cron job {OTHER} enabled = false

[Lupin: Testing-GCS]
inherits = Lupin: Baseline
switch flips stay in server section = true
cron job {OTHER} enabled = false
some other setting = 1
"""


def git( repo, *args ):
    """Ensures: runs git in repo and returns its output; a failure raises."""
    return subprocess.run( [ "git", "-C", str( repo ), *args ], check=True, capture_output=True, text=True ).stdout


@pytest.fixture
def repo( tmp_path, monkeypatch ):
    """Ensures: returns a committed checkout that a server on the test VM's block reads."""
    tree = tmp_path / "repo"
    ( tree / "src" / "conf" ).mkdir( parents=True )
    ( tree / INI ).write_text( SHIPPED, encoding="utf-8" )
    git( tree, "init", "-q" )
    git( tree, "add", INI )
    git( tree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "shipped" )
    stubs = tmp_path / "bin"
    stubs.mkdir()
    ( stubs / "sudo" ).write_text( '#!/bin/sh\n[ "$1" = "-n" ] && shift\nexec "$@"\n' )
    ( stubs / "docker" ).write_text( f'#!/bin/sh\nexec "{sys.executable}" -m cosa.rest.cron_job_switches explains-drift\n' )
    for stub in stubs.iterdir(): stub.chmod( 0o755 )
    monkeypatch.setenv( "PATH", f"{stubs}{os.pathsep}{os.environ[ 'PATH' ]}" )
    monkeypatch.setenv( "PYTHONPATH", str( ROOT / "src" ) )
    monkeypatch.setenv( sw.INI_OVERRIDE_ENV, str( tree / INI ) )
    monkeypatch.setenv( "LUPIN_CONFIG_LOCK_DIR", str( tmp_path / "lock" ) )
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", "config_path=/x splainer_path=/y config_block_id=Lupin:+Testing-GCS" )
    return tree


def accepted( tree ):
    """Ensures: returns the library's answer; the command run in process must agree."""
    script = f'. "{LIB}"; pfv_drift_is_switch_flips "$1" "$( git -C "$1" status --porcelain | grep -v "^??" )" app'
    answer = subprocess.run( [ "bash", "-c", script, "bash", str( tree ) ], capture_output=True ).returncode == 0
    if git( tree, "status", "--porcelain", "--untracked-files=no" ) == f" M {INI}\n":      # the record beside the file is untracked
        assert ( sw.main( [ "explains-drift" ], committed=git( tree, "show", f"HEAD:{INI}" ) ) == 0 ) is answer
    return answer


def edit( tree, old, new ):
    """Requires: old occurs once. Ensures: the file holds new in its place."""
    text = ( tree / INI ).read_text()
    assert text.count( old ) == 1
    ( tree / INI ).write_text( text.replace( old, new ) )


@pytest.mark.parametrize( "job", [ JOB, OTHER ] )      # JOB gains a line in the server's section, OTHER has its line replaced
def test_a_recorded_flip_is_accepted( repo, job ):
    sw.write_switch( job, True, "rick@example.invalid" )
    assert git( repo, "status", "--porcelain" ).startswith( f" M {INI}" )
    assert accepted( repo )


def test_a_flip_and_its_reversal_are_accepted( repo ):
    sw.write_switch( JOB, True, "rick@example.invalid" )
    sw.write_switch( JOB, False, "rick@example.invalid" )
    assert accepted( repo )


@pytest.mark.parametrize( "old, new", [
    ( "some other setting = 1", "some other setting = 2" ),                                          # another setting
    ( "some other setting = 1", "some other setting = 1\nanother = 3" ),                             # an added setting
    ( f"[Lupin: Testing-GCS]", "# note\n[Lupin: Testing-GCS]" ),                                     # a comment
    ( f"cron job {OTHER} enabled = true", f"cron job {OTHER} enabled = false\ncron job {OTHER} enabled = true" ),   # the key twice
    ( f"false\ncron job {OTHER} enabled = false\n\n[", f"false\ncron job {OTHER} enabled = true\n\n[" ),           # the shared section
] )
def test_anything_beside_the_recorded_flip_blocks( repo, old, new ):
    sw.write_switch( OTHER, True, "rick@example.invalid" )
    edit( repo, old, new )
    assert not accepted( repo )


def test_a_switch_line_that_disagrees_with_the_record_blocks( repo ):
    sw.write_switch( JOB, True, "rick@example.invalid" )
    edit( repo, f"cron job {OTHER} enabled = false\nsome", f"cron job {OTHER} enabled = true\nsome" )
    assert not accepted( repo )


def test_a_recorded_switch_whose_line_says_something_else_blocks( repo ):
    sw.write_switch( JOB, True, "rick@example.invalid" )
    sw.write_switch( OTHER, True, "rick@example.invalid" )
    edit( repo, f"cron job {OTHER} enabled = true", f"cron job {OTHER} enabled = yes" )      # recorded on, line changed to neither git's value nor the record's
    assert not accepted( repo )


def test_a_recorded_line_that_was_removed_blocks( repo ):
    sw.write_switch( OTHER, True, "rick@example.invalid" )
    edit( repo, f"cron job {OTHER} enabled = true\n", "" )
    assert not accepted( repo )


def test_a_flip_nobody_recorded_blocks( repo ):
    edit( repo, f"cron job {OTHER} enabled = false\nsome", f"cron job {OTHER} enabled = true\nsome" )
    assert not accepted( repo )


def test_a_server_without_its_own_section_blocks( repo, monkeypatch ):
    sw.write_switch( OTHER, True, "rick@example.invalid" )
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", "config_path=/x splainer_path=/y config_block_id=Lupin:+Baseline" )
    assert not accepted( repo )


def test_a_second_dirty_file_blocks( repo ):
    ( repo / "other.txt" ).write_text( "a\n" )
    git( repo, "add", "other.txt" )
    git( repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "other" )
    sw.write_switch( OTHER, True, "rick@example.invalid" )
    ( repo / "other.txt" ).write_text( "b\n" )
    assert not accepted( repo )


def test_a_mode_change_alone_blocks( repo ):
    sw.write_switch( OTHER, True, "rick@example.invalid" )
    ( repo / INI ).write_text( SHIPPED )
    ( repo / INI ).chmod( 0o755 )
    assert not accepted( repo )


def test_an_unreadable_committed_file_blocks( repo ):
    sw.write_switch( OTHER, True, "rick@example.invalid" )
    script = f'. "{LIB}"; pfv_drift_is_switch_flips "$1/nowhere" " M {INI}" app'
    assert subprocess.run( [ "bash", "-c", script, "bash", str( repo ) ], capture_output=True ).returncode != 0


def test_the_preflight_asks_before_it_reports_drift():
    text = PREFLIGHT.read_text()
    call = 'pfv_drift_is_switch_flips "$pair" "$dirty" "$CONTAINER"'
    assert text.count( call ) == 1 and text.index( call ) < text.index( "has TRACKED drift" )
