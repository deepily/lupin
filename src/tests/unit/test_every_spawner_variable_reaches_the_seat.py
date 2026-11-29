"""
Every variable spawn_sessions sets on a child crosses the launcher's tmux boundary.

tmux does not pass a parent's environment to a new session, so start-cc-with-tmux.sh must forward each one
with -e. The set is captured from a real spawn_sessions call, not listed here, so a new variable is checked too.
"""
import os
import subprocess

from lupin_mcp import respin_credit, session_spawner

SCRIPT = os.path.join( os.environ[ "LUPIN_ROOT" ], "src", "scripts", "start-cc-with-tmux.sh" )

# The launcher spends this one itself, before the seat exists, so the seat must not carry it.
SPENT_BY_THE_LAUNCHER = { respin_credit.CREDIT_ENV }


class _Config:
    def get( self, key, default=None ):
        return "quiet"


def _spawn_env( tmp_path, **kwargs ):
    """Ensures: returns the env spawn_sessions hands the launcher for one worker seat."""
    seen = []
    def runner( argv, env=None ):
        seen.append( env )
        return subprocess.CompletedProcess( argv, 0, "", "" )
    session_spawner.spawn_sessions( 1, "brief", "mgr-session-id", script_path="x", project=None, runner=runner, session_dir=tmp_path,
                                    dry_run=True, fleet_gate_fn=lambda count, **extra: None, voice_config_fn=_Config, **kwargs )
    return seen[ 0 ]


def test_every_variable_the_spawner_sets_is_forwarded_into_the_seat( tmp_path ):
    env = _spawn_env( tmp_path, manager_persona="Mr. Radio", persona_preference=[ "maya" ], seed_memento="memento.md" )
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
