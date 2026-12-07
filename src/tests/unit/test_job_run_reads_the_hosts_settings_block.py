"""
A host's cron jobs read the settings block the host names, not the registry's.

The test VM's server reads [Lupin: Testing-GCS], and its cron jobs read Development.
So a switch turned off for the VM showed off on the panel while cron kept running the job.
These tests run the real job_run, in a process of its own, over a small configuration tree.
"""
import json
import os
import pathlib
import stat
import subprocess
import sys

import pytest

import cosa.rest.job_service as service
import cosa.utils.util as cu
from lupin_mcp import fleet_cap_ini_io as ini_io

SRC     = pathlib.Path( cu.get_project_root() ) / "src"
WRITER  = SRC / "scripts/lib/set-host-config-block.sh"
DEV, VM = "Lupin:+Development", "Lupin:+Testing-GCS"
KEY     = "cron job j enabled"
INI     = f"""[default]

[Lupin: Baseline]
{KEY} = true
reuse review data subdir = reuse-review

[Lupin: Development]
inherits = Lupin: Baseline

[Lupin: Testing-GCS]
inherits = Lupin: Development
{KEY} = false
"""


def args_for( block ):
    """Ensures: returns the configuration arguments naming block."""
    return f"config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id={block}"


@pytest.fixture
def tree( tmp_path ):
    """Ensures: returns a root whose one job is on in the base and off for the VM block."""
    conf = tmp_path / "src/conf"
    conf.mkdir( parents=True )
    ( conf / "lupin-app.ini" ).write_text( INI, encoding="utf-8" )
    ( conf / "lupin-app-splainer.ini" ).write_text( f"[default]\n{KEY} = a switch\ninherits = a parent block\nreuse review data subdir = a folder\n", encoding="utf-8" )
    job = { "job": "j", "enabled_key": KEY, "title": "J", "description": "Does a small thing.", "owner": "john", "summary_path": "{root}/out/j.json",
            "run": { "argv": [ "sh", "-c", 'printf %s "$LUPIN_CONFIG_MGR_CLI_ARGS" > "$LUPIN_ROOT/ran"' ] } }
    registry = { "schema": "job-registry/1", "jobs": [ job ], "defaults": { "run_env": { "LUPIN_ROOT": "{root}", "LUPIN_CONFIG_MGR_CLI_ARGS": args_for( DEV ) } } }
    ( conf / "job-registry.json" ).write_text( json.dumps( registry ), encoding="utf-8" )
    return tmp_path


def run_job( tree, **extra ):
    """Ensures: runs job j as a cron line does, with extra environment; returns the process."""
    env = { "PATH": os.environ[ "PATH" ], "HOME": str( tree ), "LUPIN_ROOT": str( tree ), "PYTHONPATH": str( SRC ), "DEEPILY_DATA_DIR": str( tree / "data" ), **extra }
    return subprocess.run( [ sys.executable, "-m", "lupin_mcp.job_run", "--job", "j", "--from-registry", "--trigger", "cron" ], env=env, cwd=str( tree ), capture_output=True, text=True, timeout=120 )


@pytest.mark.parametrize( "from_the_cron_line", [ {}, { "LUPIN_CONFIG_MGR_CLI_ARGS": args_for( DEV ) } ], ids=[ "line_names_no_block", "line_names_development" ] )
def test_a_job_off_for_the_hosts_block_does_not_run( tree, from_the_cron_line ):
    done = run_job( tree, LUPIN_HOST_CONFIG_BLOCK=VM, **from_the_cron_line )
    assert done.returncode == 0, done.stderr[ -800: ]
    assert "is switched off" in done.stdout
    assert not ( tree / "ran" ).exists()


def test_a_host_that_names_no_block_still_reads_development( tree ):
    done = run_job( tree )
    assert done.returncode == 0, done.stderr[ -800: ]
    assert ( tree / "ran" ).read_text() == args_for( DEV )


def test_a_job_that_runs_is_handed_the_hosts_block( tree ):
    path = tree / "src/conf/lupin-app.ini"
    path.write_text( path.read_text().replace( f"{KEY} = false", f"{KEY} = true" ), encoding="utf-8" )
    done = run_job( tree, LUPIN_HOST_CONFIG_BLOCK=VM, LUPIN_CONFIG_MGR_CLI_ARGS=args_for( DEV ) )
    assert done.returncode == 0, done.stderr[ -800: ]
    assert ( tree / "ran" ).read_text() == args_for( VM )


@pytest.mark.parametrize( "values, environ", [
    ( { "LUPIN_CONFIG_MGR_CLI_ARGS": args_for( DEV ) }, {} ),
    ( { "LUPIN_CONFIG_MGR_CLI_ARGS": args_for( DEV ) }, { "LUPIN_HOST_CONFIG_BLOCK": "  " } ),
    ( { "LUPIN_ROOT": "/x" },                           { "LUPIN_HOST_CONFIG_BLOCK": VM } ),
] )
def test_nothing_changes_without_both_a_host_block_and_arguments( values, environ ):
    assert service.on_host_block( values, environ ) is values


def test_the_writer_edits_the_vm_line_and_development_still_reads_the_base( tree, monkeypatch ):
    path = str( tree / "src/conf/lupin-app.ini" )
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", args_for( DEV ) )
    assert ini_io.read_value_from_disk( path, KEY ) == "true"
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", args_for( VM ) )
    assert ini_io.read_value_from_disk( path, KEY ) == "false"
    ini_io.write_bool_to_disk( path, KEY, True )
    text = pathlib.Path( path ).read_text()
    base, vm = text.split( "[Lupin: Testing-GCS]" )
    assert f"{KEY} = true" in base and f"{KEY} = true" in vm and f"{KEY} = false" not in text


def write_block( compose, env_file ):
    """Ensures: runs the host block writer and returns the process."""
    return subprocess.run( [ "bash", str( WRITER ), str( compose ), str( env_file ) ], capture_output=True, text=True, timeout=30 )


@pytest.mark.parametrize( "before", [ None, "export A=1\n. \"$HOME/.lupin/jev.env\"", "export LUPIN_HOST_CONFIG_BLOCK=Old\nexport A=1\n" ], ids=[ "absent", "no_last_newline", "old_block" ] )
def test_the_writer_names_the_compose_block_once_and_keeps_every_other_line( tmp_path, before ):
    compose, env_file = tmp_path / "compose.yml", tmp_path / "home/cron.env"
    compose.write_text( f'      LUPIN_CONFIG_MGR_CLI_ARGS: "{args_for( VM )}"\n', encoding="utf-8" )
    if before is not None:
        env_file.parent.mkdir()
        env_file.write_text( before, encoding="utf-8" )
    for _ in range( 2 ):
        done = write_block( compose, env_file )
        assert done.returncode == 0, done.stderr
    kept = [ line for line in ( before or "" ).splitlines() if "LUPIN_HOST_CONFIG_BLOCK" not in line ]
    assert env_file.read_text().splitlines() == [ *kept, f"export LUPIN_HOST_CONFIG_BLOCK={VM}" ]
    assert stat.S_IMODE( env_file.stat().st_mode ) == 0o600


@pytest.mark.parametrize( "text", [ "services: {}\n", f"a: config_block_id={VM}\nb: config_block_id={DEV}\n", "a: config_block_id=$(rm)\n" ], ids=[ "none", "two", "unusable" ] )
def test_the_writer_writes_nothing_when_the_block_is_not_clear( tmp_path, text ):
    compose, env_file = tmp_path / "compose.yml", tmp_path / "cron.env"
    compose.write_text( text, encoding="utf-8" )
    done = write_block( compose, env_file )
    assert done.returncode == 2 and "nothing written" in done.stderr
    assert not env_file.exists()


def test_the_cloud_compose_file_names_one_block_and_the_deploy_hands_it_to_the_writer( tmp_path ):
    root = SRC.parent
    done = write_block( root / "docker-compose.cloud-gpu.yml", tmp_path / "cron.env" )
    assert done.returncode == 0, done.stderr
    assert ( tmp_path / "cron.env" ).read_text() == f"export LUPIN_HOST_CONFIG_BLOCK={VM}\n"
    deploy = ( SRC / "scripts/lupin-vm.sh" ).read_text( encoding="utf-8" )
    assert "bash src/scripts/lib/set-host-config-block.sh $COMPOSE_FILE ||" in deploy


@pytest.mark.parametrize( "host, expected", [ ( {}, DEV ), ( { "LUPIN_HOST_CONFIG_BLOCK": VM }, VM ) ], ids=[ "no_host_block", "vm_host" ] )
def test_run_now_builds_its_command_on_the_hosts_block( tree, host, expected ):
    registry = json.loads( ( tree / "src/conf/job-registry.json" ).read_text() )
    _, env   = service.run_command( registry, registry[ "jobs" ][ 0 ], str( tree ), str( tree / "data" ), "hand", base_env={ **host } )
    assert env[ "LUPIN_CONFIG_MGR_CLI_ARGS" ] == args_for( expected )


@pytest.mark.parametrize( "host, expected", [ ( {}, DEV ), ( { "LUPIN_HOST_CONFIG_BLOCK": VM }, VM ) ], ids=[ "no_host_block", "vm_host" ] )
def test_the_settings_loaded_before_the_switch_is_read_are_on_the_hosts_block( tree, host, expected ):
    registry = json.loads( ( tree / "src/conf/job-registry.json" ).read_text() )
    assert service.bootstrap_env( registry, str( tree ), environ=host )[ "LUPIN_CONFIG_MGR_CLI_ARGS" ] == args_for( expected )


def test_a_job_command_runs_under_the_interpreter_that_runs_job_run( tree ):
    # The test VM's checkout .venv is the arbiter venv, which lacks requests. cron-job.sh starts job_run with
    # a python that has it, so {python} in a job's command and environment must be that python.
    wrong = tree / ".venv/bin/python"
    wrong.parent.mkdir( parents=True )
    wrong.write_text( "#!/bin/sh\necho \"ModuleNotFoundError: No module named 'requests'\" >&2\nexit 1\n", encoding="utf-8" )
    wrong.chmod( 0o755 )
    path     = tree / "src/conf/job-registry.json"
    registry = json.loads( path.read_text() )
    registry[ "jobs" ][ 0 ][ "run" ] = { "argv": [ "{python}", "-c", "import os, sys; open( 'ran', 'w' ).write( sys.executable + chr( 10 ) + os.environ[ 'JOB_PYTHON' ] )" ],
                                         "env": { "JOB_PYTHON": "{python}" } }
    path.write_text( json.dumps( registry ), encoding="utf-8" )
    done = run_job( tree )
    assert done.returncode == 0, done.stdout[ -800: ] + done.stderr[ -800: ]
    assert ( tree / "ran" ).read_text().split( "\n" ) == [ sys.executable, sys.executable ]


def test_every_registry_job_that_uses_python_gets_the_chosen_interpreter( tmp_path, monkeypatch ):
    # Some jobs name {python} in their command and some pass it to a shell wrapper in the environment.
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path ) )
    registry = json.loads( ( SRC / "conf/job-registry.json" ).read_text( encoding="utf-8" ) )
    in_argv, in_env = [], []
    for ent in registry[ "jobs" ]:
        run   = ent.get( "run" ) or {}
        slots = [ i for i, word in enumerate( run.get( "argv", [] ) ) if word == "{python}" ]
        names = [ name for name, value in run.get( "env", {} ).items() if value == "{python}" ]
        if not slots and not names: continue
        argv, env = service.run_command( registry, ent, str( SRC.parent ), tmp_path / "a/b", "cron", base_env={}, python="/chosen/python" )
        assert [ argv[ i ] for i in slots ] == [ "/chosen/python" ] * len( slots ), ent[ "job" ]
        assert [ env[ name ] for name in names ] == [ "/chosen/python" ] * len( names ), ent[ "job" ]
        assert not [ word for word in [ *argv, *env.values() ] if word.endswith( ".venv/bin/python" ) ], ent[ "job" ]
        if slots: in_argv.append( ent[ "job" ] )
        if names: in_env.append( ent[ "job" ] )
    assert len( in_argv ) >= 14 and len( in_env ) >= 6, ( in_argv, in_env )
