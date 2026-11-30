"""
Every variable spawn_sessions sets on a child crosses the launcher's tmux boundary.

tmux does not pass a parent's environment to a new session, so start-cc-with-tmux.sh must forward each one
with -e. The set is captured from a real spawn_sessions call, not listed here, so a new variable is checked too.
"""
import os
import shlex
import subprocess

import pytest

from lupin_mcp import respin_credit, session_spawner

SCRIPT = os.path.join( os.environ[ "LUPIN_ROOT" ], "src", "scripts", "start-cc-with-tmux.sh" )

# The launcher spends this one itself, before the seat exists, so the seat must not carry it.
SPENT_BY_THE_LAUNCHER = { respin_credit.CREDIT_ENV }


class _Config:
    def get( self, key, default=None ):
        return "quiet"


def _spawn( tmp_path, **kwargs ):
    """Ensures: returns ( launcher env, spawn_sessions result ) for one worker seat."""
    seen = []
    def runner( argv, env=None ):
        seen.append( env )
        return subprocess.CompletedProcess( argv, 0, "", "" )
    result = session_spawner.spawn_sessions( 1, "brief", "mgr-session-id", script_path="x", project=None, runner=runner, session_dir=tmp_path,
                                    dry_run=True, fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config, **kwargs )
    return seen[ 0 ], result


def _spawn_env( tmp_path, **kwargs ):
    """Ensures: returns the env spawn_sessions hands the launcher for one worker seat."""
    return _spawn( tmp_path, **kwargs )[ 0 ]


def _persona_flags( tmp_path, env ):
    """Ensures: returns the words of the PERSONA-ENV line from a launcher dry run under env."""
    done = subprocess.run( [ "bash", SCRIPT, "--dry-run", "--headless", "forward-test" ], capture_output=True, text=True, timeout=30,
                           env={ "PATH": os.environ[ "PATH" ], "LUPIN_ROOT": os.environ[ "LUPIN_ROOT" ], "HOME": str( tmp_path ), **env } )
    assert done.returncode == 0, done.stderr
    [ line ] = [ l for l in done.stdout.splitlines() if l.startswith( "PERSONA-ENV:" ) ]
    return shlex.split( line )


def test_every_variable_the_spawner_sets_is_forwarded_into_the_seat( tmp_path ):
    seed = tmp_path / "memento.md"
    seed.write_text( "# memento" )
    env = _spawn_env( tmp_path, manager_persona="Mr. Radio", persona_preference=[ "maya" ], seed_memento=str( seed ) )
    assert env[ "COSA_VOICE_SEED_MEMENTO" ] == str( seed )
    assert { "COSA_VOICE_SPAWNED_BY_PERSONA", "COSA_VOICE_WORKER_VOICE_MODE", respin_credit.CREDIT_ENV } <= set( env )
    done = subprocess.run( [ "bash", SCRIPT, "--dry-run", "--headless", "forward-test" ], capture_output=True, text=True, timeout=30,
                           env={ "PATH": os.environ[ "PATH" ], "LUPIN_ROOT": os.environ[ "LUPIN_ROOT" ], "HOME": str( tmp_path ), **env } )
    assert done.returncode == 0, done.stderr
    [ line ] = [ l for l in done.stdout.splitlines() if l.startswith( "PERSONA-ENV:" ) ]
    dropped  = sorted( name for name in set( env ) - SPENT_BY_THE_LAUNCHER if f" -e {name}=" not in line )
    assert dropped == [], f"the launcher drops {dropped}: {line}"


def test_a_spawner_with_no_persona_blanks_the_one_it_inherited( tmp_path ):
    # A manager that was itself spawned carries its own parent's persona; the overlay must not hand that on.
    assert _spawn_env( tmp_path )[ "COSA_VOICE_SPAWNED_BY_PERSONA" ] == ""


@pytest.mark.parametrize( "seed", [ None, "", "# a memento blob\nheld merge", "/nowhere/memento.md", "x" * 5000 ] )
def test_a_seed_that_is_not_a_file_blanks_the_seed_variable( tmp_path, seed ):
    assert _spawn_env( tmp_path, seed_memento=seed )[ "COSA_VOICE_SEED_MEMENTO" ] == ""


def test_a_relative_seed_path_reaches_the_seat_as_an_absolute_one( tmp_path, monkeypatch ):
    ( tmp_path / "memento.md" ).write_text( "# memento" )
    monkeypatch.chdir( tmp_path )
    assert _spawn_env( tmp_path, seed_memento=" memento.md " )[ "COSA_VOICE_SEED_MEMENTO" ] == str( tmp_path / "memento.md" )


@pytest.mark.parametrize( "env, sent", [ ( {}, "" ), ( { "COSA_VOICE_SEED_MEMENTO": "" }, "" ),
                                         ( { "COSA_VOICE_SEED_MEMENTO": "/a/m.md" }, "/a/m.md" ) ] )
def test_the_launcher_always_sets_the_seed_variable_even_when_blank( tmp_path, env, sent ):
    # A blank must overwrite whatever the tmux server's global environment holds.
    assert f"COSA_VOICE_SEED_MEMENTO={sent}" in _persona_flags( tmp_path, env )


@pytest.mark.parametrize( "seed, expected", [
    ( "memento.md", True ), ( "/nowhere/memento.md", True ), ( "~/absent.md", True ),
    ( "# a blob\nsee memento.md", False ), ( "held merge, no file", False ), ( None, False ),
] )
def test_the_result_says_whether_the_successor_should_resolve_a_memento( tmp_path, monkeypatch, seed, expected ):
    ( tmp_path / "memento.md" ).write_text( "# memento" )
    monkeypatch.chdir( tmp_path )
    assert _spawn( tmp_path, seed_memento=seed )[ 1 ][ "seed_expects_memento" ] is expected


def test_a_home_relative_seed_is_expanded_and_expected( tmp_path, monkeypatch ):
    monkeypatch.setenv( "HOME", str( tmp_path ) )
    ( tmp_path / "seed.txt" ).write_text( "# memento" )
    env, result = _spawn( tmp_path, seed_memento="~/seed.txt" )
    assert env[ "COSA_VOICE_SEED_MEMENTO" ] == str( tmp_path / "seed.txt" )
    assert result[ "seed_expects_memento" ] is True
