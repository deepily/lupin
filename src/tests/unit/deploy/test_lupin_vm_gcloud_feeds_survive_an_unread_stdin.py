"""
lupin-vm.sh feeds gcloud from a here-string or a file, never from a pipe.

Under `set -euo pipefail` a pipe's writer dies of SIGPIPE when gcloud exits without reading. The script then
stops a step that succeeded. A test stub that never reads stdin made a deploy test flaky that way. The race is
rare when the value is short. A value longer than the pipe's buffer makes it certain: the writer blocks, the
reader exits, and the writer is killed. So every test below sends PIPE_FILLER bytes to a stub that never reads.
The old pipes fail each of them on every run.
"""
import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.unit.deploy.test_vm_kernel_settings_check import KERNEL_CHECKER, kernel  # noqa: F401  (kernel is a fixture)
from tests.unit.deploy.test_vm_test_server_overlay import vm  # noqa: F401  (vm is a fixture)

ROOT         = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
SCRIPT       = ROOT / "src" / "scripts" / "lupin-vm.sh"
PIPE_FILLER  = 70000   # bytes; Linux's default pipe buffer is 65536
TEMP_PREFIX  = "lupin-kernel-check."

# Logs its arguments and the file its stdin is open on, answers a secret read with STUB_VALUE, and leaves without
# reading stdin. An ssh call prints STUB_SSH_SAYS and exits STUB_SSH_RC.
GCLOUD = r'''#!/bin/bash
echo "$*" >> "$STUB_CALLS"
if [ "$1" = "secrets" ]; then printf '%s\n' "$STUB_VALUE"; exit 0; fi
if [ "$1 $2" = "compute ssh" ]; then
    readlink "/proc/$$/fd/0" >> "$STUB_FD0"
    printf '%s' "${STUB_SSH_SAYS:-}"
    exit "${STUB_SSH_RC:-0}"
fi
exit 0
'''


@pytest.fixture
def run( tmp_path ):
    """Run lupin-vm.sh with the non-reading gcloud stub and a private TMPDIR."""
    ( tmp_path / "gcloud" ).write_text( GCLOUD )
    ( tmp_path / "gcloud" ).chmod( 0o755 )
    tmp = tmp_path / "tmp"
    tmp.mkdir()

    def go( *args, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "TMPDIR": str( tmp ),
                "LUPIN_GCP_PROJECT_ID": "proj-x", "STUB_CALLS": str( tmp_path / "calls.log" ),
                "STUB_FD0": str( tmp_path / "fd0.log" ), "STUB_VALUE": "a" * PIPE_FILLER, **extra }
        done = subprocess.run( [ "bash", str( SCRIPT ), *args ], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL )
        fd0  = tmp_path / "fd0.log"
        return done, ( fd0.read_text().splitlines() if fd0.exists() else [] )
    go.tmp = tmp
    return go


@pytest.mark.parametrize( "verb, env", [
    ( [ "push-dev-email" ],              { "LUPIN_VM_DEV_EMAIL": "a" * PIPE_FILLER + "@example.com" } ),
    ( [ "push-test-login" ],             {} ),
    ( [ "push-test-mock-login", "vm" ],  {} ),
    ( [ "push-jev-key" ],                { "JEV_API_TOASTER": "a" * PIPE_FILLER } ),
    ( [ "push-test-server-secrets" ],    {} ),
] )
def test_a_verb_that_sends_a_value_on_stdin_succeeds_when_gcloud_leaves_without_reading_it( run, verb, env ):
    done, fd0 = run( *verb, **env )
    assert done.returncode == 0, done.stderr
    assert len( fd0 ) == 1, "the verb never reached its ssh call, so this proves nothing"


def test_the_kernel_check_reads_gclouds_answer_when_gcloud_leaves_without_reading_the_archive( run ):
    done, fd0 = run( "kernel-settings-check", STUB_SSH_SAYS="0 faults in x\n" )
    out = done.stdout + done.stderr
    assert done.returncode == 0 and "[OK]    the kernel's settings check found no fault in HEAD" in out, out
    assert len( fd0 ) == 1 and Path( fd0[ 0 ] ).name.startswith( TEMP_PREFIX ), fd0


def _left_behind( tmp ):
    return [ p.name for p in tmp.iterdir() if p.name.startswith( TEMP_PREFIX ) ]


@pytest.mark.parametrize( "case, says, rc, exit_code", [
    ( "clean",        "0 faults in x\n",                        "0",   0 ),
    ( "fault",        "fault: missing or blank: k\n1 faults in x\n", "1", 1 ),
    ( "ssh-fails",    "",                                       "255", 3 ),
] )
def test_the_archives_temporary_file_is_fed_to_gcloud_then_removed_however_the_check_ends( run, case, says, rc, exit_code ):
    done, fd0 = run( "kernel-settings-check", STUB_SSH_SAYS=says, STUB_SSH_RC=rc )
    assert done.returncode == exit_code, done.stdout + done.stderr
    assert len( fd0 ) == 1 and Path( fd0[ 0 ] ).parent == run.tmp, "gcloud's stdin was not the temporary file"
    assert _left_behind( run.tmp ) == []


def test_a_failed_archive_is_not_sent_its_code_is_kept_and_its_file_is_removed( run ):
    done, fd0 = run( "kernel-settings-check", "no-such-ref-d3945885" )
    out = done.stdout + done.stderr
    assert done.returncode == 3 and fd0 == [], out
    assert "did NOT run, or gave no fault count (exit 128)" in out
    assert _left_behind( run.tmp ) == []


def test_a_deploy_the_kernel_checker_stops_leaves_no_temporary_file( vm, kernel, tmp_path ):
    tmp = tmp_path / "deploy-tmp"
    tmp.mkdir()
    done, _ = vm( SCRIPT, "deploy", fake_kc_rc="1", stub_remote_only=KERNEL_CHECKER, tmpdir=str( tmp ), **kernel[ "env" ] )
    assert done.returncode != 0 and "PRE-deploy kernel settings check FAILED" in done.stdout + done.stderr
    assert _left_behind( tmp ) == []


def _logical_lines( text ):
    """The script's lines with backslash continuations joined."""
    return re.sub( r"\\\n", " ", text ).splitlines()


def test_every_gcloud_ssh_that_is_fed_stdin_takes_it_from_a_here_string_or_a_file_never_a_pipe():
    lines = [ l for l in _logical_lines( SCRIPT.read_text() ) if not l.lstrip().startswith( "#" ) ]
    # A pipe, not the `||` of an or-list.
    piped = [ l.strip() for l in lines if re.search( r"(?<!\|)\|(?!\|)\s*gcloud\b", l ) ]
    assert piped == [], piped
    fed = [ l for l in lines if "gcloud compute ssh" in l and re.search( r"(<<<|<\s*\"\$ka_tmp\")", l ) ]
    # The six feeds of row d3945885: dev email, test login, mock login, jev key, test-server secrets, kernel archive.
    assert len( fed ) == 6, [ l.strip()[ :80 ] for l in fed ]
