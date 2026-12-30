"""
The read-only list of job names on crontab lines that the registry does not list.

The two lines below are the test VM's own, read on 30 December 2026. The preflight lines are tested too.
"""
import os
import subprocess

import pytest

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from lupin_mcp import cron_generate as cg

ROOT = cu.get_project_root()
LIB  = f"{ROOT}/src/scripts/lib/preflight-cron-lines-probe.sh"

VM_LINES = (
    "47 10 * * * /mnt/lupin-data/lupin/src/scripts/cron-job.sh vector-refresh cron >> /mnt/lupin-data/projects-data/lupin/reuse-review/refresh/refresh.log 2>&1 # reuse-vector-refresh\n"
    "@reboot sleep 240 && /mnt/lupin-data/lupin/src/scripts/cron-job.sh vector-refresh boot >> /mnt/lupin-data/projects-data/lupin/reuse-review/refresh/refresh.log 2>&1 # reuse-vector-refresh\n"
)
REGISTRY = { "jobs": [ { "job": "vector-refresh-lupin" }, { "job": "duplicate-check-lupin", "former_names": [ "duplicate-check" ] } ] }


def test_the_vms_two_lines_are_found_against_the_shipped_registry():
    assert jr.unlisted_crontab_jobs( jr.load_registry( ROOT ), VM_LINES ) == [ "vector-refresh" ]


@pytest.mark.parametrize( "line, names", [
    ( "0 1 * * * /r/src/scripts/cron-job.sh vector-refresh-lupin cron # t",   [] ),
    ( "0 1 * * * /r/src/scripts/cron-job.sh duplicate-check cron # t",        [] ),
    ( "0 1 * * * '/a b/src/scripts/cron-job.sh' gone cron --root '/x' # t",   [ "gone" ] ),
    ( "0 1 * * * cron-job.sh \"gone\" boot",                                  [ "gone" ] ),
    ( "  # 0 1 * * * /r/src/scripts/cron-job.sh gone cron",                   [] ),
    ( "0 1 * * * /r/src/scripts/cron-job.sh --which-python",                  [] ),
    ( "0 1 * * * /r/my-cron-job.sh gone",                                     [] ),
    ( "0 1 * * * /r/reuse-vector-refresh.sh >> /l/cron-job.sh.log 2>&1 # t",  [] ),
] )
def test_one_line_names_only_the_job_it_hands_the_entry_script( line, names ):
    assert jr.unlisted_crontab_jobs( REGISTRY, line ) == names


def test_each_name_is_reported_once_in_crontab_order():
    text = "x cron-job.sh zed cron\nx cron-job.sh abc cron\nx cron-job.sh zed boot\n"
    assert jr.unlisted_crontab_jobs( REGISTRY, text ) == [ "zed", "abc" ]


def _run( tmp_path, table ):
    crontab = tmp_path / "crontab"; ( tmp_path / "table" ).write_text( table )
    crontab.write_text( f'#!/bin/bash\ncat "{tmp_path / "table"}"\n' ); crontab.chmod( 0o755 )
    said = []
    code = cg.main( [ "--root", ROOT, "--unlisted" ], environ={}, out=said.append, err=said.append, crontab_cmd=[ str( crontab ) ] )
    return code, said


def test_the_command_names_the_vms_job_and_exits_one( tmp_path ):
    assert _run( tmp_path, VM_LINES ) == ( 1, [ "unlisted: vector-refresh" ] )


def test_the_command_exits_zero_when_every_line_is_listed( tmp_path ):
    assert _run( tmp_path, VM_LINES.replace( "vector-refresh cron", "vector-refresh-lupin cron" ).replace( "vector-refresh boot", "vector-refresh-lupin boot" ) ) == ( 0, [ "none" ] )


HARNESS = '''
set -u
say_ok()   { echo "OK $1"; }
say_warn() { echo "WARN $1"; }
remedy()   { echo "REMEDY $1"; }
. "$1"
probe_cron_lines "$2"
'''


@pytest.mark.parametrize( "body, lines", [
    ( 'echo "unlisted: vector-refresh"; exit 1', [ "WARN crontab lines name jobs that are not in the job list: vector-refresh",
                                                   "REMEDY a person removes or renames those lines: crontab -e" ] ),
    ( 'echo "unknown: no"; exit 2',              [ "WARN cannot tell whether crontab lines name listed jobs: no" ] ),
    ( 'echo "unlisted: x"; exit 0',              [ "WARN cannot tell whether crontab lines name listed jobs: the check did not answer (exit 0)" ] ),
] )
def test_the_dev_preflight_reports_each_answer( tmp_path, body, lines ):
    python = tmp_path / ".venv" / "bin" / "python"; python.parent.mkdir( parents=True )
    python.write_text( f'#!/bin/bash\ncase "$*" in *--unlisted*) {body} ;; esac\necho none\n' ); python.chmod( 0o755 )
    done = subprocess.run( [ "bash", "-c", HARNESS, "x", LIB, str( tmp_path ) ], capture_output=True, text=True, env=dict( os.environ ), timeout=60 )
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[ 1: ] == lines


@pytest.mark.parametrize( "answer, rc, tag, words", [
    ( "none", 0, "pass", "every crontab line names a job in the job list" ),
    ( "unlisted: vector-refresh", 1, "fail", "crontab lines name jobs that are not in the job list, so they do nothing: vector-refresh" ),
    ( "unknown: no", 2, "unknown", "cannot tell whether crontab lines name listed jobs: no" ),
] )
def test_the_vm_preflight_block_reports_each_answer_as_a_warning( answer, rc, tag, words ):
    text  = open( f"{ROOT}/src/scripts/preflight-vm.sh", encoding="utf-8" ).read()
    start = text.index( "# B20 " )
    block = text[ start:text.index( "\nfi\n", start ) + 4 ]
    stubs = ( f"pfv_unlisted_cron_lines() {{ printf '%s' '{answer}'; return {rc}; }}\n"
              'report() { printf "%s %s %s | %s\\n" "$1" "$2" "$3" "${4:-}"; }\ncron_py=OK:/venv/bin/python; REPO_ROOT=/srv/lupin\n' )
    done = subprocess.run( [ "bash", "-c", stubs + block ], capture_output=True, text=True, timeout=30 )
    assert done.stdout.startswith( f"{tag} WARN {words}" ) and done.stdout.count( "\n" ) == 1, done.stdout + done.stderr
