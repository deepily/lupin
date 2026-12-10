"""
The workbench sync job: what it skips, what it runs on the VM, and what it records.

The VM script is run for real in bash against throwaway git checkouts and a real bundle. `sudo` and
`chown` are stand-ins on the search path, since the test has no uid 1001. Venue: :7999-eligible. No VM, no gcloud,
no network and no server.
"""
import datetime
import json
import os
import pathlib
import subprocess

import pytest

from lupin_mcp import daily_test_promotion as dtp
from lupin_mcp import job_run
from lupin_mcp import vm_access
from lupin_mcp import workbench_sync as ws

NOW = datetime.datetime( 2026, 12, 9, 22, 0, tzinfo=datetime.timezone.utc )


def git( cwd, *args ):
    return subprocess.run( [ "git", "-C", str( cwd ), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args ], capture_output=True, text=True, check=True ).stdout.strip()


def commit( repo, name, text ):
    path = pathlib.Path( repo ) / name
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( text )
    git( repo, "add", "--", name )
    git( repo, "commit", "-q", "-m", name )
    return git( repo, "rev-parse", "HEAD" )


# ── the VM script, run for real ───────────────────────────────────────────────

@pytest.fixture
def vm( tmp_path, monkeypatch ):
    """A dev repo, a workbench clone of it, a platform INI and stand-ins for sudo and chown."""
    dev = tmp_path / "dev"
    dev.mkdir()
    git( dev, "init", "-q", "-b", "wip" )
    commit( dev, ".gitignore", "__pycache__/\nsrc/docs/index/\nio/\n" )
    first = commit( dev, "src/conf/lupin-app.ini", f"{ws.HANDOFF_KEY} = io/handoff\n" )
    work  = tmp_path / ws.NAME
    subprocess.run( [ "git", "clone", "-q", str( dev ), str( work ) ], check=True )
    platform = tmp_path / "lupin"
    ( platform / "src" / "conf" ).mkdir( parents=True )
    ( platform / "src" / "conf" / "lupin-app.ini" ).write_text( f"external repo {ws.NAME} model transport = agy\n" )
    tools = tmp_path / "tools"
    tools.mkdir()
    log = tmp_path / "sudo.log"
    ( tools / "sudo" ).write_text( f'#!/bin/bash\necho "$@" >> {log}\nif [ "$1" = install ]; then mkdir -p "${{@: -1}}"; exit; fi\nif [ "$1" = chgrp ]; then exit 0; fi\nexec "$@"\n' )
    ( tools / "chown" ).write_text( f'#!/bin/bash\nfor a in "$@"; do echo "chown $a" >> {log}; done\n' )
    for tool in tools.iterdir(): tool.chmod( 0o755 )
    bundle = tmp_path / "wip.bundle"
    monkeypatch.setattr( ws, "WORKBENCH", str( work ) )
    monkeypatch.setattr( ws, "PLATFORM", str( platform ) )
    monkeypatch.setattr( ws, "BUNDLE", str( bundle ) )

    def land( name, text ):
        sha = commit( dev, name, text )
        git( dev, "update-ref", ws.SYNC_REF, sha )
        git( dev, "bundle", "create", str( bundle ), ws.SYNC_REF )
        return sha

    def update():
        env = dict( os.environ, PATH=f"{tools}:{os.environ[ 'PATH' ]}" )
        return subprocess.run( [ "bash", "-c", ws.update_command() ], capture_output=True, text=True, env=env )

    return type( "Vm", (), { "dev": dev, "work": work, "platform": platform, "log": log, "first": first, "land": staticmethod( land ), "update": staticmethod( update ) } )


def test_the_script_fast_forwards_the_workbench_and_leaves_the_refresh_folders_writable( vm ):
    sha = vm.land( "src/new.py", "x = 1\n" )
    ( vm.work / "src" / "__pycache__" ).mkdir()
    done = vm.update()
    assert done.returncode == 0, done.stderr
    assert git( vm.work, "rev-parse", "HEAD" ) == sha
    assert not ( vm.work / "src" / "__pycache__" ).exists()
    assert ( vm.work / "src" / "docs" / "index" ).is_dir() and ( vm.work / "io" / "handoff" ).is_dir()
    log = vm.log.read_text()
    assert "chown ./src/new.py" in log and "chown 1001:1001" in log
    assert f"install -d -m 2775 -o 1001 -g {os.getgid()} io/handoff" in log


def test_the_script_does_not_take_the_index_folder_back_from_the_login_user( vm ):
    ( vm.work / "src" / "docs" / "index" ).mkdir( parents=True )
    ( vm.work / "src" / "docs" / "index" / "gen.json" ).write_text( "{}" )
    vm.land( "src/new.py", "x = 1\n" )
    assert vm.update().returncode == 0
    assert "chown ./src/new.py" in vm.log.read_text()
    assert "gen.json" not in vm.log.read_text()


def test_uncommitted_edits_stop_the_script_before_anything_moves( vm ):
    vm.land( "src/new.py", "x = 1\n" )
    ( vm.work / ".gitignore" ).write_text( "mine\n" )
    done = vm.update()
    assert done.returncode == 11
    assert git( vm.work, "rev-parse", "HEAD" ) == vm.first
    assert ( vm.work / ".gitignore" ).read_text() == "mine\n"


def test_a_commit_of_its_own_that_the_branch_lacks_stops_the_fast_forward( vm ):
    own = commit( vm.work, "src/kernel.py", "k = 1\n" )
    vm.land( "src/new.py", "x = 1\n" )
    assert vm.update().returncode == 12
    assert git( vm.work, "rev-parse", "HEAD" ) == own


def test_a_platform_copy_without_the_repo_keys_stops_the_script( vm ):
    vm.land( "src/new.py", "x = 1\n" )
    ( vm.platform / "src" / "conf" / "lupin-app.ini" ).write_text( "external repo lupin model transport =\n" )
    assert vm.update().returncode == 13
    assert git( vm.work, "rev-parse", "HEAD" ) == vm.first


def test_a_missing_workbench_stops_the_script( vm, monkeypatch, tmp_path ):
    monkeypatch.setattr( ws, "WORKBENCH", str( tmp_path / "absent" ) )
    assert vm.update().returncode == 10


def test_settings_without_a_hand_off_folder_fail_the_script( vm ):
    vm.land( "src/conf/lupin-app.ini", "other = 1\n" )
    done = vm.update()
    assert done.returncode == 1 and "hand-off" in done.stdout


def test_the_refresh_command_runs_the_platform_script_against_the_workbench_copy():
    command = ws.refresh_command()
    assert command.endswith( "/mnt/lupin-data/lupin/src/scripts/reuse-vector-refresh.sh --force" )
    for part in ( "REUSE_VECTOR_REFRESH_ROOT=/mnt/lupin-data/lupin-workbench", "DEEPILY_DATA_DIR=/mnt/lupin-data/projects-data",
                  "GIT_CONFIG_VALUE_0=/mnt/lupin-data/lupin-workbench" ):
        assert part in command


# ── the run ───────────────────────────────────────────────────────────────────

class Done:
    def __init__( self, code=0, out="", err="" ):
        self.returncode, self.stdout, self.stderr = code, out, err


class Wrapper:
    """Stand-in for subprocess.run over lupin-vm.sh: answers by call kind and records the order."""

    def __init__( self, **answers ):
        self.answers = answers
        self.calls   = []

    def __call__( self, argv, **kwargs ):
        verb = argv[ 1 ]
        if verb == "run": verb = "refresh" if "reuse-vector-refresh.sh" in argv[ 2 ] else "update"
        self.calls.append( verb )
        answer = self.answers.get( verb.replace( "-", "_" ), Done( out="status: RUNNING\n" if verb == "vm-status" else "" ) )
        if isinstance( answer, Exception ): raise answer
        return answer


@pytest.fixture
def root( tmp_path, monkeypatch ):
    """A checkout on branch wip with one commit, and a VM that reads as running."""
    repo = tmp_path / "main"
    repo.mkdir()
    git( repo, "init", "-q", "-b", "wip" )
    commit( repo, ".gitignore", "io/\n" )
    monkeypatch.setattr( vm_access, "vm_env", lambda environ, root=None: ( "lupin-vm.sh", {} ) )
    monkeypatch.setattr( vm_access, "parse_vm_state", lambda code, out: out.split()[ -1 ] if code == 0 and out else None )
    return repo


def run( root, wrapper, branch=ws.dtp.BRANCH_CURRENT ):
    code    = ws.run( root, NOW, "cron", branch, {}, wrapper )
    folder  = root / "io" / "jobs" / ws.JOB
    summary = json.loads( ( folder / "job-summary.json" ).read_text() )[ "last_attempt" ]
    state   = folder / "state.json"
    return code, summary, json.loads( state.read_text() ) if state.exists() else None


def tip( root ):
    return git( root, "rev-parse", "HEAD" )


def test_a_landing_is_pushed_updated_and_indexed_in_that_order( root ):
    wrapper = Wrapper()
    code, summary, state = run( root, wrapper )
    assert wrapper.calls == [ "vm-status", "push-bundle", "update", "refresh" ]
    assert ( code, summary[ "outcome" ], state[ "synced_sha" ] ) == ( 0, "clean", tip( root ) )
    assert git( root, "rev-parse", ws.SYNC_REF ) == tip( root )


def test_an_unchanged_tip_makes_no_vm_call( root ):
    run( root, Wrapper() )
    wrapper = Wrapper()
    code, summary, _ = run( root, wrapper )
    assert ( code, wrapper.calls, summary[ "outcome" ] ) == ( 0, [], "clean" )


def test_a_suspended_vm_is_skipped_and_never_started( root ):
    wrapper = Wrapper( vm_status=Done( out="status: SUSPENDED" ) )
    code, summary, state = run( root, wrapper )
    assert ( code, wrapper.calls, summary[ "outcome" ], state ) == ( 0, [ "vm-status" ], "skipped", None )


def test_an_unreadable_vm_state_fails( root ):
    code, summary, _ = run( root, Wrapper( vm_status=Done( code=1 ) ) )
    assert ( code, summary[ "outcome" ], summary[ "stage" ] ) == ( 1, "failed", "vm-status" )


def test_no_gcp_project_fails( root, monkeypatch ):
    def refuse( environ, root=None ): raise vm_access.VmAccessError( "no project" )
    monkeypatch.setattr( vm_access, "vm_env", refuse )
    code, summary, _ = run( root, Wrapper() )
    assert ( code, summary[ "stage" ], summary[ "evidence" ] ) == ( 1, "vm-access", "no project" )


def test_a_branch_that_does_not_exist_fails_without_a_vm_call( root ):
    wrapper = Wrapper()
    code, summary, _ = run( root, wrapper, branch="nope" )
    assert ( code, wrapper.calls, summary[ "stage" ] ) == ( 1, [], "pick-branch" )


def test_a_promotion_holding_its_lock_puts_the_run_off( root ):
    wrapper = Wrapper()
    with job_run.job_lock( str( root / "io" / "jobs" / dtp.JOB / "job-summary.json" ), "run.lock" ) as held:
        assert held
        code, summary, state = run( root, wrapper )
    assert ( code, wrapper.calls, summary[ "outcome" ], state ) == ( 0, [ "vm-status" ], "carried", None )


@pytest.mark.parametrize( "failing, stage, calls", [
    ( "push_bundle", "push-bundle", [ "vm-status", "push-bundle" ] ),
    ( "update",      "update",      [ "vm-status", "push-bundle", "update" ] ),
    ( "refresh",     "refresh",     [ "vm-status", "push-bundle", "update", "refresh" ] ),
] )
def test_a_failed_step_stops_the_run_and_records_no_sha( root, failing, stage, calls ):
    wrapper = Wrapper( **{ failing: Done( code=2, err="boom" ) } )
    code, summary, state = run( root, wrapper )
    assert ( code, summary[ "stage" ], wrapper.calls, state ) == ( 1, stage, calls, None )
    assert "boom" in summary[ "evidence" ]


def test_a_dirty_workbench_is_named_in_the_evidence( root ):
    _, summary, _ = run( root, Wrapper( update=Done( code=11, out="M x.py" ) ) )
    assert summary[ "evidence" ].startswith( ws.UPDATE_FAILURES[ 11 ] )


def test_a_held_index_build_lock_puts_the_run_off( root ):
    code, summary, state = run( root, Wrapper( refresh=Done( code=ws.LOCK_HELD_EXIT ) ) )
    assert ( code, summary[ "outcome" ], state ) == ( 0, "carried", None )


def test_a_call_that_times_out_reads_as_a_failure( root ):
    _, summary, _ = run( root, Wrapper( push_bundle=subprocess.TimeoutExpired( "lupin-vm.sh", 900 ) ) )
    assert summary[ "evidence" ].startswith( "exit 127" )


def test_main_takes_the_root_and_trigger_from_its_arguments( root, capsys ):
    code = ws.main( [ "--trigger", "reboot" ], environ={ "LUPIN_ROOT": str( root ) }, runner=Wrapper(), now=NOW )
    assert code == 0 and "workbench-sync: clean" in capsys.readouterr().out
    summary = json.loads( ( root / "io" / "jobs" / ws.JOB / "job-summary.json" ).read_text() )
    assert summary[ "last_attempt" ][ "trigger" ] == "boot"


def test_main_defaults_to_the_project_root_and_the_clock( root, monkeypatch ):
    monkeypatch.setattr( ws.cu, "get_project_root", lambda: str( root ) )
    assert ws.main( [], environ={}, runner=Wrapper() ) == 0
    assert ( root / "io" / "jobs" / ws.JOB / "state.json" ).exists()
