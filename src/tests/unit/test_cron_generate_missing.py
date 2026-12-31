"""
The read-only list of switched-on jobs with no crontab line, and its preflight lines.

A person installs cron lines, so a job added to the registry waits for one with nothing saying so.
The crontab, the switch file and the job registry are all made for each test.
"""
import json
import os
import subprocess

import pytest

import cosa.utils.util as cu
from lupin_mcp import cron_generate as cg

ROOT = cu.get_project_root()
LIB  = f"{ROOT}/src/scripts/lib/preflight-cron-lines-probe.sh"


def _job( name, **extra ):
    return { "job": name, "enabled_key": f"cron job {name} enabled", "title": name, "description": "Does a small thing.", "owner": "cheech",
             "schedule": [ { "cron": "0 10 * * *" } ], "cron_managed": True, "cron_tag": name + "-tag", **extra }


@pytest.fixture
def host( tmp_path, monkeypatch ):
    """A registry of jobs, a switch file and a fake crontab command printing `table`."""
    jobs = [ _job( "here" ), _job( "gone" ), _job( "off" ), _job( "unsaid" ), _job( "held", cron_enabled=False ),
             _job( "timer", schedule=[ { "every_seconds": 60 } ] ),
             _job( "other", repo="builder", repo_root=str( tmp_path ) ), _job( "faraway", repo="builder", repo_root=str( tmp_path / "no" ) ) ]
    conf = tmp_path / "src" / "conf"; conf.mkdir( parents=True )
    ( conf / "job-registry.json" ).write_text( json.dumps( { "schema": "job-registry/1", "defaults": {}, "jobs": jobs } ) )
    ini = tmp_path / "switches.ini"
    ini.write_text( "[default]\n" + "".join( f"cron job {n} enabled = {'false' if n == 'off' else 'true'}\n"
                                             for n in ( "here", "gone", "off", "held", "timer", "other", "faraway" ) ) )
    monkeypatch.setenv( "LUPIN_CRON_SWITCH_INI", str( ini ) )
    table = tmp_path / "table"; table.write_text( "0 10 * * * run here # here-tag\n# 0 10 * * * run gone # gone-tag\n" )
    crontab = tmp_path / "crontab"; crontab.write_text( f'#!/bin/bash\n[ -e "{table}" ] || exit 1\ncat "{table}"\n' ); crontab.chmod( 0o755 )
    return { "root": str( tmp_path ), "cmd": [ str( crontab ) ], "table": table, "tmp": tmp_path }


def _run( host, *flags ):
    said = []
    code = cg.main( [ "--root", host[ "root" ], "--missing", *flags ], environ={}, out=said.append, err=said.append, crontab_cmd=host[ "cmd" ] )
    return code, said


def test_only_a_switched_on_job_of_this_host_with_a_clock_line_and_none_installed_is_named( host ):
    assert _run( host ) == ( 1, [ "missing: gone other" ] )


def test_the_other_repo_form_names_only_jobs_of_another_repo( host ):
    assert _run( host, "--other-repos" ) == ( 1, [ "missing: other" ] )


def test_nothing_missing_exits_zero( host ):
    host[ "table" ].write_text( "".join( f"0 10 * * * run # {n}-tag\n" for n in ( "here", "gone", "other" ) ) )
    assert _run( host ) == ( 0, [ "none" ] )


def test_an_unreadable_crontab_is_unknown_never_none( host ):
    host[ "table" ].unlink()
    assert _run( host ) == ( 2, [ "unknown: the crontab could not be read" ] )


def test_a_bad_registry_is_unknown( host ):
    ( host[ "tmp" ] / "src" / "conf" / "job-registry.json" ).write_text( "{}" )
    code, said = _run( host )
    assert code == 2 and said[ 0 ].startswith( "unknown: " )


HARNESS = '''
set -u
say_ok()   { echo "OK $1"; }
say_warn() { echo "WARN $1"; }
remedy()   { echo "REMEDY $1"; }
. "$1"
probe_cron_lines "$2"
'''


def _dev( tmp_path, body, unlisted="echo none; exit 0\n" ):
    tree = tmp_path / "tree"; python = tree / ".venv" / "bin" / "python"; python.parent.mkdir( parents=True )
    python.write_text( f'#!/bin/bash\ncase "$*" in *--unlisted*) {unlisted.strip()} ;; esac\n' + body ); python.chmod( 0o755 )
    done = subprocess.run( [ "bash", "-c", HARNESS, "x", LIB, str( tree ) ], capture_output=True, text=True, env=dict( os.environ ), timeout=60 )
    assert done.returncode == 0, done.stderr
    return done.stdout, tree


def test_the_dev_preflight_line_names_the_jobs_and_the_install_a_person_runs( tmp_path ):
    out, tree = _dev( tmp_path, 'echo "missing: gone other"; exit 1\n' )
    assert out == ( "WARN switched-on jobs with no crontab line: gone other\n"
                    f"REMEDY a person runs, in the main checkout: cd {tree} && PYTHONPATH=src .venv/bin/python -m lupin_mcp.cron_generate --install\n"
                    "OK every crontab line names a job in the job list\n" )


@pytest.mark.parametrize( "body, start", [
    ( 'echo none; exit 0\n',                          "OK every switched-on job has a crontab line" ),
    ( 'echo "unknown: the crontab could not be read"; exit 2\n', "WARN cannot tell which cron lines are missing: the crontab could not be read" ),
    ( 'echo "Traceback: boom" >&2; exit 1\n',         "WARN cannot tell which cron lines are missing: the check did not answer (exit 1)" ),
] )
def test_the_dev_preflight_never_passes_a_reading_it_did_not_get( tmp_path, body, start ):
    out, _ = _dev( tmp_path, body )
    assert out.startswith( start ), out


def test_the_dev_test_preflight_runs_the_reading():
    text = open( f"{ROOT}/src/scripts/preflight-test-container.sh", encoding="utf-8" ).read()
    assert "lib/preflight-cron-lines-probe.sh" in text
    assert 'probe_cron_lines "$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )/../.." && pwd )"' in text


@pytest.mark.parametrize( "answer, rc, tag, words", [
    ( "none", 0, "pass", "every switched-on job of another repo here has a crontab line" ),
    ( "missing: other second", 1, "fail", "switched-on jobs with no crontab line: other second" ),
    ( "unknown: no", 2, "unknown", "cannot tell which cron lines are missing: no" ),
] )
def test_the_vm_preflight_block_reports_each_answer_as_a_warning( answer, rc, tag, words ):
    text  = open( f"{ROOT}/src/scripts/preflight-vm.sh", encoding="utf-8" ).read()
    block = text[ text.index( "# B18 " ):text.index( "# B19 " ) ]
    stubs = ( f"pfv_missing_cron_lines() {{ [ \"$3\" = --other-repos ] || return 9; printf '%s' '{answer}'; return {rc}; }}\n"
              'report() { printf "%s %s %s | %s\\n" "$1" "$2" "$3" "${4:-}"; }\ncron_py=OK:/venv/bin/python; REPO_ROOT=/srv/lupin\n' )
    done = subprocess.run( [ "bash", "-c", stubs + block ], capture_output=True, text=True, timeout=30 )
    assert done.stdout.startswith( f"{tag} WARN {words}" ) and done.stdout.count( "\n" ) == 1, done.stdout + done.stderr
    if rc == 1: assert "for job in other second; do PYTHONPATH=src /venv/bin/python -m lupin_mcp.cron_generate --only $job --install; done" in done.stdout, done.stdout
