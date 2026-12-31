"""
The workbench sync job: what it skips, what it runs on the VM, and what it records.

The VM script is run for real in bash against throwaway git checkouts and a real bundle. The platform copy
is a git repository too, and every run of the script is checked to leave all of it as it was. `sudo` and
`chown` are stand-ins on the search path, since the test has no uid 1001. Venue: :7999-eligible. No VM, no gcloud,
no network and no server.
"""
import datetime
import json
import os
import pathlib
import subprocess
import types

import pytest

from cosa.rest import cron_job_switches as switches
from cosa.rest import job_registry as jr
from cosa.rest import job_service
from lupin_mcp import cron_generate
from lupin_mcp import daily_test_promotion as dtp
from lupin_mcp import job_run
from lupin_mcp import job_summary as js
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
    subprocess.run( [ "git", "clone", "-q", str( dev ), str( platform ) ], check=True )
    commit( platform, "src/conf/lupin-app.ini", f"external repo {ws.NAME} model transport = agy\n" )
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

    return type( "Vm", (), { "dev": dev, "work": work, "platform": platform, "log": log, "bundle": bundle, "first": first, "land": staticmethod( land ), "update": staticmethod( update ) } )


def snapshot( repo ):
    """Every file under a checkout, .git included, with its bytes and write time."""
    return { str( path.relative_to( repo ) ): ( path.read_bytes(), path.stat().st_mtime_ns ) for path in sorted( pathlib.Path( repo ).rglob( "*" ) ) if path.is_file() }


def given_back( log ):
    """True when the .git ownership hand-back follows the last sudo call that ran git."""
    lines = log.read_text().splitlines()
    last_git = max( i for i, line in enumerate( lines ) if line.startswith( "git " ) )
    return f"chown -R {ws.OWNER_UID} .git" in lines[ last_git + 1: ]


def test_the_script_fast_forwards_the_workbench_and_leaves_the_refresh_folders_writable( vm ):
    sha = vm.land( "src/new.py", "x = 1\n" )
    ( vm.work / "src" / "__pycache__" ).mkdir()
    done = vm.update()
    assert done.returncode == 0, done.stderr
    assert git( vm.work, "rev-parse", "HEAD" ) == sha
    assert not ( vm.work / "src" / "__pycache__" ).exists()
    assert ( vm.work / "src" / "docs" / "index" ).is_dir() and ( vm.work / "io" / "handoff" ).is_dir()
    log = vm.log.read_text()
    assert "chown ./src/new.py" in log and "chown 1001:1001" in log and given_back( vm.log )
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
    assert given_back( vm.log )


def test_a_commit_of_its_own_that_the_branch_lacks_stops_the_fast_forward( vm ):
    own = commit( vm.work, "src/kernel.py", "k = 1\n" )
    vm.land( "src/new.py", "x = 1\n" )
    assert vm.update().returncode == 12
    assert git( vm.work, "rev-parse", "HEAD" ) == own
    assert given_back( vm.log )


def test_a_workbench_ahead_of_the_tip_is_refused( vm ):
    tip_sha = vm.land( "src/new.py", "x = 1\n" )
    assert vm.update().returncode == 0
    own = commit( vm.work, "src/kernel.py", "k = 1\n" )
    assert git( vm.work, "rev-parse", "HEAD~1" ) == tip_sha
    done = vm.update()
    assert done.returncode == 12, done.stderr
    assert git( vm.work, "rev-parse", "HEAD" ) == own
    assert given_back( vm.log )


def test_an_untracked_file_in_the_way_fails_the_fast_forward_and_gives_git_back( vm ):
    vm.land( "src/new.py", "x = 1\n" )
    ( vm.work / "src" / "new.py" ).write_text( "mine\n" )
    done = vm.update()
    assert done.returncode == 14, done.stderr
    assert git( vm.work, "rev-parse", "HEAD" ) == vm.first
    assert ( vm.work / "src" / "new.py" ).read_text() == "mine\n"
    assert given_back( vm.log )


@pytest.mark.parametrize( "case, code", [ ( "clean", 0 ), ( "dirty", 11 ), ( "diverged", 12 ) ] )
def test_no_run_of_the_script_writes_the_platform_copy( vm, case, code ):
    if case == "diverged": commit( vm.work, "src/kernel.py", "k = 1\n" )
    if case == "dirty": ( vm.work / ".gitignore" ).write_text( "mine\n" )
    vm.land( "src/new.py", "x = 1\n" )
    before = snapshot( vm.platform )
    assert vm.update().returncode == code
    assert snapshot( vm.platform ) == before


def test_the_jobs_own_bundle_carries_the_tip_into_the_workbench_and_nowhere_else( vm ):
    sha    = commit( vm.dev, "src/new.py", "x = 1\n" )
    before = snapshot( vm.platform )
    calls  = []

    def runner( argv, **kwargs ):
        calls.append( argv )
        if argv[ 1 ] == "push-file":
            pathlib.Path( argv[ 3 ] ).write_bytes( pathlib.Path( argv[ 2 ] ).read_bytes() )
            return Done()
        done = vm.update()
        return Done( done.returncode, done.stdout, done.stderr )

    assert ws.push_and_update( vm.dev, sha, "lupin-vm.sh", {}, runner ) is None
    assert git( vm.work, "rev-parse", "HEAD" ) == sha
    assert snapshot( vm.platform ) == before
    assert calls == [
        [ "lupin-vm.sh", "push-file", str( vm.dev / "io" / "jobs" / ws.JOB / vm.bundle.name ), str( vm.bundle ) ],
        [ "lupin-vm.sh", "run", ws.update_command() ],
    ]


def test_the_bundle_is_the_jobs_own_file_on_the_vm():
    assert ws.BUNDLE == "/mnt/lupin-data/lupin-workbench.bundle"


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


def test_the_refresh_finds_agy_in_the_login_users_bin_from_a_bare_ssh_shell( tmp_path, monkeypatch ):
    agy    = tmp_path / "home" / ".local" / "bin" / "agy"
    script = tmp_path / "platform" / "src" / "scripts" / "reuse-vector-refresh.sh"
    for path, body in ( ( agy, "#!/bin/sh\n" ), ( script, "#!/usr/bin/env bash\ncommand -v agy\n" ) ):
        path.parent.mkdir( parents=True )
        path.write_text( body )
        path.chmod( 0o755 )
    monkeypatch.setattr( ws, "PLATFORM", str( tmp_path / "platform" ) )
    done = subprocess.run( [ "/bin/bash", "-c", ws.refresh_command() ], env={ "HOME": str( tmp_path / "home" ), "PATH": "/usr/bin:/bin" }, capture_output=True, text=True )
    assert ( done.returncode, done.stdout.strip() ) == ( 0, str( agy ) )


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
    assert wrapper.calls == [ "vm-status", "push-file", "update", "refresh" ]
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


def test_another_run_of_this_job_holding_the_lock_puts_the_run_off( root ):
    wrapper = Wrapper()
    with job_run.job_lock( str( root / "io" / "jobs" / ws.JOB / "job-summary.json" ), "run.lock" ) as held:
        assert held
        code, summary, state = run( root, wrapper )
    assert ( code, wrapper.calls, summary[ "outcome" ], state ) == ( 0, [ "vm-status" ], "carried", None )


def test_a_running_test_promotion_does_not_hold_the_sync_up( root ):
    wrapper = Wrapper()
    with job_run.job_lock( str( root / "io" / "jobs" / dtp.JOB / "job-summary.json" ), "run.lock" ) as held:
        assert held
        _, summary, _ = run( root, wrapper )
    assert ( summary[ "outcome" ], wrapper.calls ) == ( "clean", [ "vm-status", "push-file", "update", "refresh" ] )


@pytest.mark.parametrize( "failing, stage, calls", [
    ( "push_file",   "push-file",   [ "vm-status", "push-file" ] ),
    ( "update",      "update",      [ "vm-status", "push-file", "update" ] ),
    ( "refresh",     "refresh",     [ "vm-status", "push-file", "update", "refresh" ] ),
] )
def test_a_failed_step_stops_the_run_and_records_no_sha( root, failing, stage, calls ):
    wrapper = Wrapper( **{ failing: Done( code=2, err="boom" ) } )
    code, summary, state = run( root, wrapper )
    assert ( code, summary[ "stage" ], wrapper.calls, state ) == ( 1, stage, calls, None )
    assert "boom" in summary[ "evidence" ]


def test_the_reason_on_stdout_survives_a_stderr_full_of_ssh_warnings( root ):
    noise = "\n".join( f"WARNING {n}" for n in range( ws.TAIL_LINES + 4 ) )
    _, summary, _ = run( root, Wrapper( refresh=Done( code=2, out='{"error": "DEPENDENCY_MISSING"}\n', err=noise ) ) )
    assert "DEPENDENCY_MISSING" in summary[ "evidence" ] and f"WARNING {ws.TAIL_LINES + 3}" in summary[ "evidence" ] and "WARNING 0" not in summary[ "evidence" ]


def test_a_dirty_workbench_is_named_in_the_evidence( root ):
    _, summary, _ = run( root, Wrapper( update=Done( code=11, out="M x.py" ) ) )
    assert summary[ "evidence" ].startswith( ws.UPDATE_FAILURES[ 11 ] )


def test_a_held_index_build_lock_puts_the_run_off( root ):
    code, summary, state = run( root, Wrapper( refresh=Done( code=ws.LOCK_HELD_EXIT ) ) )
    assert ( code, summary[ "outcome" ], state ) == ( 0, "carried", None )


def test_a_call_that_times_out_reads_as_a_failure( root ):
    _, summary, _ = run( root, Wrapper( push_file=subprocess.TimeoutExpired( "lupin-vm.sh", 900 ) ) )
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


# ── the shipped registry entry: Run now only (row 603954f4) ──────────────────

REPO = pathlib.Path( __file__ ).resolve().parents[ 3 ]


def test_the_sync_job_runs_only_on_run_now( tmp_path, monkeypatch ):
    registry = jr.load_registry( REPO )
    entry    = next( job for job in registry[ "jobs" ] if job[ "job" ] == ws.JOB )
    root     = tmp_path
    ( root / "src" / "conf" ).mkdir( parents=True )
    ( root / jr.REGISTRY_FILE ).write_text( json.dumps( { "schema": "job-registry/1", "defaults": registry[ "defaults" ], "jobs": [ entry ] } ) )

    # no crontab line can be written for it, and a switched-on job with none is not named missing
    monkeypatch.setattr( cron_generate.cjs, "read_enabled", lambda job: True )
    assert ws.JOB not in [ job[ "job" ] for job in cron_generate.managed_jobs( registry ) ]
    assert cron_generate.missing_jobs( { "jobs": [ entry ] }, "" ) == []
    assert jr.unlisted_crontab_jobs( registry, f"* * * * * {REPO}/src/scripts/cron-job.sh {ws.JOB} cron" ) == []

    # the switch still works on the page
    row = switches.build_row( entry, {} )
    assert ( row[ "honoured" ], row[ "enabled" ], row[ "reads" ], row[ "schedule" ] ) == ( True, True, "run", "not scheduled" )
    assert "only when someone presses Run now" in row[ "description" ]

    # a last run a month old is neither silent nor missed, and Run now is offered
    now  = datetime.datetime( 2026, 12, 30, 12, 0, tzinfo=datetime.timezone.utc )
    when = ( now - datetime.timedelta( days=30 ) ).isoformat()
    path = jr.resolve_path( entry[ "summary_path" ], root, tmp_path )
    js.write_summary( path, ws.JOB, { "started_at": when, "finished_at": when, "trigger": "hand", "outcome": "clean" } )
    deps = types.SimpleNamespace( boot_time=lambda: now - datetime.timedelta( days=40 ), crontab_text=lambda: "", host_zone=lambda: None,
                                  lock_held=lambda p: False, unit_state=lambda u, h=None: None, store_counts=lambda *a, **k: None )
    got  = job_service.build_response( root, tmp_path, now, deps )[ "jobs" ][ 0 ]
    assert ( got[ "state" ], got[ "unscheduled" ], got[ "runnable" ], got[ "reasons" ] ) == ( "healthy", True, True, [] )
    assert [ item[ "outcome" ] for item in got[ "strip" ] ] == [ "clean" ]
    assert got[ "schedule" ][ "entries" ] == [] and got[ "schedule" ][ "last_due" ] is None and not got[ "schedule_unverified" ]


@pytest.mark.parametrize( "switch,ran", [ ( "true", True ), ( "false", False ) ] )
def test_a_run_now_request_reaches_the_command_only_with_the_switch_on( tmp_path, monkeypatch, switch, ran ):
    registry = jr.load_registry( REPO )
    entry    = next( job for job in registry[ "jobs" ] if job[ "job" ] == ws.JOB )
    ( tmp_path / "src" / "conf" ).mkdir( parents=True )
    ( tmp_path / jr.REGISTRY_FILE ).write_text( json.dumps( { "schema": "job-registry/1", "defaults": registry[ "defaults" ], "jobs": [ entry ] } ) )
    monkeypatch.setattr( job_run.hs, "refresh_best_effort", lambda environ=None: None )
    commands = []

    def stand_in( command, **kwargs ):
        commands.append( command )
        return types.SimpleNamespace( returncode=0, stdout="", stderr="" )

    # this is what the host watcher starts for a Run now press: cron-job.sh <job> hand
    config = types.SimpleNamespace( get_required=lambda key: switch )
    code   = job_run.main( [ "--job", ws.JOB, "--from-registry", "--trigger", "hand" ], { "LUPIN_ROOT": str( tmp_path ) }, stand_in, config=config )
    assert code == 0 and bool( commands ) is ran
    if ran: assert commands[ 0 ][ 1: ] == [ "-m", "lupin_mcp.workbench_sync", "--trigger", "hand" ]
