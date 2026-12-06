#!/usr/bin/env python3
"""
Arbiter host-venv import gate: fails a deploy instead of a running thread.

Checks every module the arbiter imports at runtime, in the venv that will run it, before the service starts.
An import failure gives a non-zero exit and the exact remedy.

Notes:
    Why this exists:
    - The standalone arbiter's `fleet-arbiter-loop` thread once died on its first tick with `ModuleNotFoundError: No module named 'sqlalchemy'`.
    - It stayed dead for two days, and nothing caught it.
    - `systemctl status` said active (running), because the process was fine.
    - `/health` returned 200 {"status":"ok"}, because the endpoint knew nothing of threads.
    - Provisioning verified only `/health`.
    - So the only symptom was an empty Fleet Status panel three hops downstream.
    - That was the third instance of one class: the light host venv drifting behind the arbiter's import graph.
    - The venv is `src/scripts/requirements-arbiter.txt`, labelled "CLOSED + FROZEN".
    - `pyyaml` was added after a live `ModuleNotFoundError('yaml')` on the same VM.
    - A frozen list plus a comment asking people to keep it current is not a control, so this script is the control.

    What it checks:
    - The follow-through watcher is checked only when `follow through escalation enabled` is true.
    - This mirrors the runtime gate in `fleet_arbiter_loop.make_follow_through_watcher_factory`.
    - With the flag off the arbiter must not import the DB layer at all.
    - The script asserts that stays true by not requiring those packages.

    Usage:
    - <arbiter-venv>/bin/python src/scripts/check-arbiter-venv.py
    - <arbiter-venv>/bin/python src/scripts/check-arbiter-venv.py --json

    Exit codes: 0 means every required module imports, 1 means at least one is missing or broken.
"""
import argparse
import importlib
import json
import os
import sys


# The arbiter's runtime import graph. Ordered roughly boot-first so the earliest
# failure is the most informative one reported.
ALWAYS_REQUIRED = [
    "fastapi",
    "uvicorn",
    "pydantic",
    "yaml",                                        # added 2026-07-22 (live failure)
    "pytz",
    "lupin_arbiter_app.app",
    "lupin_arbiter_app.fleet_arbiter_loop",
    "lupin_arbiter_app.health_watcher",
    "lupin_arbiter_app.job_alert_watcher",
    "cosa.rest.job_service",                       # the job alert watcher reads the job summary in-process; stdlib and the Lupin tree only
    "cosa.rest.cron_job_switches",                  # imported lazily by the job alert watcher to skip switched-off jobs (row df7cfc99); stdlib and the Lupin tree only
    "cosa.repo.symindex.paths",
    "lupin_arbiter_app.context_pressure_writer",
    "lupin_mcp.cron_switch_read",                  # each arbiter loop checks its scheduled-job switch every tick (row c38a49bd)
    "lupin_mcp.job_summary",                       # the switch writes a failed summary when its key is unreadable
    "cosa.utils.util",                             # cron_switch_read.for_job imports these three when a loop is built (Tiberius's review)
    "lupin_mcp.fleet_size_cap",
    "lupin_cli.claude_code.hooks.lib.heartbeat_hold",
    "cosa.config.configuration_manager",
    "cosa.agents.heartbeat_arbiter.arbiter_job",
    "cosa.agents.heartbeat_arbiter.turn_age_watchdog",
    "cosa.agents.heartbeat_arbiter.self_respin_observer",   # added 2026-08-16 (row 275cb0b9: SelfRespinObserverLoop wired into app.py; stdlib-only at module scope, so ALWAYS-safe regardless of its enable flag)
    # added 2026-09-14 (row 033538f6): the worktree janitor is now wired on :8001. Both are
    # imported LAZILY inside the factory, only when `arbiter worktree janitor enabled`, so no
    # module-level import above would ever exercise them. stdlib + cosa.utils.util only, so
    # ALWAYS-safe to require.
    "cosa.agents.shared.worktree_reaper",
    "cosa.agents.shared.worktree_refusal_ledger",
]

# Required ONLY when `follow through escalation enabled` is true. This is the
# sqlalchemy/pgvector/psycopg2 closure that killed the loop on 2026-08-08.
REQUIRED_WHEN_FOLLOW_THROUGH_ENABLED = [
    "sqlalchemy",
    "pgvector",
    "psycopg2",
    "cosa.rest.follow_through_escalation_watcher",
]

REMEDY = (
    "install it into the ARBITER venv and re-run this check:\n"
    "    <arbiter-venv>/bin/python -m pip install -r src/scripts/requirements-arbiter.txt\n"
    "  then add the missing package to src/scripts/requirements-arbiter.txt so the next\n"
    "  provision carries it (that file is the deploy contract, not a comment)."
)


def follow_through_enabled():
    """
    Read the escalation flag the same way the runtime gate does.

    Ensures:
        - returns a bool
        - a config that cannot be loaded degrades to True (check more, not less) —
          an unreadable config must never quietly shrink the required set
    """
    try:
        from cosa.config.configuration_manager import ConfigurationManager
        cfg = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        return bool( cfg.get( "follow through escalation enabled", default=False, return_type="boolean" ) )
    except Exception:
        return True


def check_modules( names ):
    """
    Import each name, collecting failures.

    Ensures:
        - returns a list of ( module_name, error_string ) for every failure
        - never raises; an unexpected error is reported as a failure, not propagated
    """
    failures = [ ]
    for name in names:
        try:
            importlib.import_module( name )
        except Exception as e:
            failures.append( ( name, f"{type( e ).__name__}: {e}" ) )
    return failures


def main( argv=None ):
    parser = argparse.ArgumentParser( description="Verify the arbiter host venv can import everything it runs." )
    parser.add_argument( "--json", action="store_true", help="machine-readable output" )
    args = parser.parse_args( argv )

    enabled  = follow_through_enabled()
    required = list( ALWAYS_REQUIRED )
    if enabled:
        required += REQUIRED_WHEN_FOLLOW_THROUGH_ENABLED

    failures = check_modules( required )
    result   = {
        "interpreter"              : sys.executable,
        "lupin_root"               : os.environ.get( "LUPIN_ROOT", "<unset>" ),
        "follow_through_enabled"   : enabled,
        "modules_checked"          : len( required ),
        "failures"                 : [ { "module": m, "error": e } for m, e in failures ],
        "ok"                       : not failures,
    }

    if args.json:
        print( json.dumps( result, indent=2 ) )
    else:
        print( f"arbiter venv check — interpreter: {sys.executable}" )
        print( f"  follow through escalation enabled = {enabled} "
               f"({'DB closure required' if enabled else 'DB closure NOT required'})" )
        print( f"  modules checked: {len( required )}" )
        if failures:
            print( f"  FAILED: {len( failures )}" )
            for m, e in failures:
                print( f"    - {m}: {e}" )
            print( f"\n{REMEDY}" )
        else:
            print( "  OK — every module the arbiter imports at runtime is importable here." )

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit( main() )
