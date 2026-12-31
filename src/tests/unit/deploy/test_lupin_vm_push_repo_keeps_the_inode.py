"""
The push-repo verb of lupin-vm.sh keeps the destination folder's inode.

A container's bind mount holds the folder's inode. On 5 December 2026 push-repo removed the folder and made a
new one. So both test containers on the VM read the old, deleted, empty folder. The host held 19 entries of
planning-is-prompting, and the containers saw 0. The verb now empties the folder in place and extracts into it. gcloud and sudo
are stubs on the path. The ssh stub runs the remote command locally, with /mnt/lupin-data and /tmp mapped onto
scratch folders. Venue: :7999 (unit).

The tests hold the folder open across the push, as a bind mount does, and read through that handle. The inode
number alone cannot tell, because a filesystem may give a freed number to the new folder. With the old script it
did, so only the handle shows what the mount sees.
"""
import os
import subprocess
from pathlib import Path

import pytest

ROOT   = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
SCRIPT = ROOT / "src" / "scripts" / "lupin-vm.sh"

GCLOUD = r'''#!/bin/bash
echo "$*" >> "$STUB_CALLS"
if [ "$1" = "compute" ] && [ "$2" = "scp" ]; then
    dest="${4#*:}"
    if [ -n "${CORRUPT_ARCHIVE:-}" ]; then head -c 40 "$3" > "$FAKE_TMP/${dest#/tmp/}"; exit $?; fi
    cp "$3" "$FAKE_TMP/${dest#/tmp/}"; exit $?
fi
if [ "$1" = "compute" ] && [ "$2" = "ssh" ]; then
    while [ $# -gt 0 ]; do [ "$1" = "--command" ] && { cmd="$2"; break; }; shift; done
    cmd="${cmd//\/tmp\//$FAKE_TMP/}"; cmd="${cmd//\/mnt\/lupin-data/$FAKE_DATA}"
    bash -c "$cmd"; exit $?
fi
exit 0
'''
SUDO = '#!/bin/bash\n[ "$1" = "chown" ] && exit 0\nexec "$@"\n'


def git( repo, *args ):
    subprocess.run( [ "git", "-C", str( repo ), *args ], check=True, capture_output=True, timeout=30 )


@pytest.fixture
def vm( tmp_path ):
    """A repo to push, a fake VM data disk and a runner for the verb."""
    for name, text in ( ( "gcloud", GCLOUD ), ( "sudo", SUDO ) ):
        ( tmp_path / name ).write_text( text ); ( tmp_path / name ).chmod( 0o755 )
    repo = tmp_path / "planning-is-prompting"
    ( repo / "workflow" ).mkdir( parents=True )
    ( repo / "workflow" / "a.md" ).write_text( "one\n" )
    git( repo, "init", "-q" ); git( repo, "add", "." ); git( repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "one" )
    data, fake_tmp = tmp_path / "data", tmp_path / "vmtmp"
    data.mkdir(); fake_tmp.mkdir()
    def run( *dest, corrupt=False ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "STUB_CALLS": str( tmp_path / "calls.log" ),
                "LUPIN_GCP_PROJECT_ID": "proj-x", "FAKE_DATA": str( data ), "FAKE_TMP": str( fake_tmp ) }
        if corrupt: env[ "CORRUPT_ARCHIVE" ] = "1"
        return subprocess.run( [ "bash", str( SCRIPT ), "push-repo", str( repo ), *dest ], capture_output=True, text=True, env=env, timeout=60 )
    run.repo, run.dest, run.fake_tmp, run.data, run.calls = repo, data / "planning-is-prompting", fake_tmp, data, tmp_path / "calls.log"
    return run


def test_a_push_onto_an_existing_folder_keeps_its_inode_and_replaces_its_contents( vm ):
    vm.dest.mkdir()
    ( vm.dest / "stale.md" ).write_text( "gone after the push\n" )
    ( vm.dest / "old" / "deep" ).mkdir( parents=True )
    ( vm.dest / "old" / "deep" / "x.md" ).write_text( "gone too\n" )
    inode = vm.dest.stat().st_ino
    held  = os.open( vm.dest, os.O_RDONLY | os.O_DIRECTORY )
    try:
        done = vm()
        assert done.returncode == 0, done.stderr
        assert os.fstat( held ).st_nlink > 0, "the held folder was removed, so a bind mount would read an empty folder"
        assert sorted( os.listdir( held ) ) == [ "workflow" ], "a reader holding the folder sees the pushed files"
    finally:
        os.close( held )
    assert vm.dest.stat().st_ino == inode
    assert sorted( p.relative_to( vm.dest ).as_posix() for p in vm.dest.rglob( "*" ) ) == [ "workflow", "workflow/a.md" ]
    assert ( vm.dest / "workflow" / "a.md" ).read_text() == "one\n"
    assert list( vm.fake_tmp.iterdir() ) == [ ], "the archive is removed after the extract"


def test_a_second_push_keeps_the_inode_and_lands_the_new_head( vm ):
    assert vm().returncode == 0
    inode = vm.dest.stat().st_ino
    held  = os.open( vm.dest, os.O_RDONLY | os.O_DIRECTORY )
    ( vm.repo / "workflow" / "a.md" ).write_text( "two\n" )
    git( vm.repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "two" )
    try:
        done = vm()
        assert done.returncode == 0, done.stderr
        with open( os.open( "workflow/a.md", os.O_RDONLY, dir_fd=held ) ) as handle: assert handle.read() == "two\n"
    finally:
        os.close( held )
    assert vm.dest.stat().st_ino == inode


def test_a_first_push_creates_the_folder( vm ):
    done = vm()
    assert done.returncode == 0, done.stderr
    assert ( vm.dest / "workflow" / "a.md" ).read_text() == "one\n" and "INSTALLED" in done.stdout


@pytest.mark.parametrize( "dest", [ "", ".", "..", "a/b", "/mnt", "../lupin", "a b", "x;rm" ] )
def test_a_destination_that_is_not_one_plain_folder_name_is_refused_before_any_remote_command( vm, dest ):
    """Maya's review: "." names the data root, so a push would empty Lupin's checkout too."""
    ( vm.data / "lupin" ).mkdir()
    ( vm.data / "lupin" / "keep.md" ).write_text( "Lupin's checkout\n" )
    done = vm( dest )
    assert done.returncode != 0 and "is not one plain folder name" in done.stderr and "nothing was sent" in done.stderr
    assert not vm.calls.exists(), "no gcloud call, so no archive was sent and no remote command ran"
    assert ( vm.data / "lupin" / "keep.md" ).read_text() == "Lupin's checkout\n"


def test_a_plain_destination_name_is_used_for_the_folder( vm ):
    done = vm( "pip-copy_2.v1" )
    assert done.returncode == 0, done.stderr
    assert ( vm.data / "pip-copy_2.v1" / "workflow" / "a.md" ).read_text() == "one\n"


# ── a failed extract (Maya's verdict on 9e2fcc9da, item 3) ──────────────────

def test_a_corrupt_archive_fails_the_push_and_leaves_the_existing_copy_as_it_was( vm ):
    """The archive goes to a staging folder first, so a bad one never empties the destination."""
    vm.dest.mkdir()
    ( vm.dest / "kept.md" ).write_text( "the copy before the push\n" )
    inode = vm.dest.stat().st_ino
    held  = os.open( vm.dest, os.O_RDONLY | os.O_DIRECTORY )
    try:
        done = vm( corrupt=True )
        assert done.returncode != 0
        assert "EXTRACT FAILED" in done.stdout and "the existing copy was left as it was" in done.stdout
        assert "INSTALLED" not in done.stdout
        assert sorted( os.listdir( held ) ) == [ "kept.md" ], "a reader holding the folder still sees the old copy"
    finally:
        os.close( held )
    assert vm.dest.stat().st_ino == inode
    assert ( vm.dest / "kept.md" ).read_text() == "the copy before the push\n"
    assert sorted( p.name for p in vm.data.iterdir() ) == [ "planning-is-prompting" ], "no staging folder is left"
    assert list( vm.fake_tmp.iterdir() ) == [ ], "the archive is removed"


def test_a_stale_staging_folder_from_a_killed_run_never_reaches_the_destination( vm ):
    stage = vm.data / ".push-staging-planning-is-prompting"
    stage.mkdir()
    ( stage / "planted.md" ).write_text( "left by a killed run\n" )
    done = vm()
    assert done.returncode == 0, done.stderr
    assert sorted( p.relative_to( vm.dest ).as_posix() for p in vm.dest.rglob( "*" ) ) == [ "workflow", "workflow/a.md" ]
    assert not stage.exists()


def test_the_destination_is_emptied_only_after_the_archive_has_extracted_into_the_staging_folder( vm ):
    """The order is the guard, so it is pinned directly as well as through its effect."""
    assert vm().returncode == 0
    command = next( line for line in vm.calls.read_text().splitlines() if line.startswith( "compute ssh" ) and "tar -xzf" in line )
    extract = command.index( "tar -xzf /tmp/planning-is-prompting.tar.gz -C /mnt/lupin-data/.push-staging-planning-is-prompting" )
    empty   = command.index( "find /mnt/lupin-data/planning-is-prompting -mindepth 1 -delete" )
    assert extract < empty


# ── the source stamp (plan 3, section 7.4.2) ────────────────────────────────

def head_of( repo ):
    return subprocess.run( [ "git", "-C", str( repo ), "rev-parse", "HEAD" ], check=True, capture_output=True, text=True, timeout=30 ).stdout.strip()


def test_a_push_stamps_the_source_commit_beside_the_tree_and_not_inside_it( vm ):
    assert vm().returncode == 0
    stamp = vm.data / "planning-is-prompting.source-ref"
    sha, when, verb = stamp.read_text().split()
    assert sha == head_of( vm.repo ) and verb == "push-repo" and when.endswith( "Z" )
    assert sorted( p.name for p in vm.dest.iterdir() ) == [ "workflow" ]


def test_a_second_push_replaces_the_stamp_with_the_new_commit( vm ):
    assert vm().returncode == 0
    first = head_of( vm.repo )
    ( vm.repo / "workflow" / "a.md" ).write_text( "two\n" )
    git( vm.repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "two" )
    assert vm().returncode == 0
    sha = ( vm.data / "planning-is-prompting.source-ref" ).read_text().split()[ 0 ]
    assert sha == head_of( vm.repo ) != first


def test_a_failed_extract_leaves_the_stamp_of_the_copy_that_stayed( vm ):
    assert vm().returncode == 0
    stamp  = vm.data / "planning-is-prompting.source-ref"
    before = stamp.read_text()
    assert vm( corrupt=True ).returncode != 0
    assert stamp.read_text() == before


def test_a_checkout_with_no_commit_is_refused_before_anything_is_sent( vm ):
    subprocess.run( [ "rm", "-rf", str( vm.repo / ".git" ) ], check=True, timeout=30 )
    git( vm.repo, "init", "-q" )
    done = vm()
    assert done.returncode != 0 and "has no commit at HEAD" in done.stderr
    assert "compute scp" not in vm.calls.read_text() and not vm.dest.exists()
