"""
Say whether one background job is healthy on this host, for the after-deploy check.

The verdict is the jobs page's own: job_service.assess_job over the registry entry and the job's summary.
Run it on the host that runs the job: `python -m lupin_mcp.job_check --job context-tick`.
It prints one line, "<state>: <why>", and exits 0 healthy, 1 not healthy, 2 when it could not tell.
It reads only; it never runs the job, so it sends nobody a notification.
"""
import argparse
import datetime
import os
import sys

from cosa.config.app_timezone import format_app_time
import cosa.rest.job_registry as jr
import cosa.rest.job_service as jsvc
import cosa.utils.util as cu
from cosa.repo.symindex.candidates.errors import CandidateError
from cosa.repo.symindex.paths import data_dir

EXIT_HEALTHY = 0
EXIT_UNWELL  = 1
EXIT_UNKNOWN = 2


def verdict( root, job, now, deps ):
    """
    Assess one registry job and put the answer in a state word and a sentence.

    Requires:
        - root holds src/conf/job-registry.json; now is aware; deps is a LiveDeps or a stand-in with its data folder
    Ensures:
        - returns ( state, text ), state one of job_health.STATE_ORDER
        - a healthy job's text names its last attempt and that attempt's outcome
        - a job the registry does not name is unknown, never healthy
    Raises:
        - ValueError or OSError when the registry is unreadable or invalid
    """
    registry = jr.load_registry( root )
    found    = [ j for j in registry[ "jobs" ] if j[ "job" ] == job ]
    if not found: return "unknown", f"the registry names no job '{job}'"
    entry = jr.with_installed_schedule( jr.effective( found[ 0 ], registry[ "defaults" ], jr.load_overrides( root ) ), deps.crontab_text() )
    got   = jsvc.assess_job( entry, registry[ "defaults" ], { "root": root, "data": deps.data, "now": now, "deps": deps } )
    if got[ "state" ] == "unknown": return "unknown", f"{job}: {got[ 'unknown_reason' ]}"
    if got[ "state" ] == "healthy":
        last = got[ "last_attempt" ]
        return "healthy", f"{job} last ran {format_app_time( last[ 'started_at' ] )} ({last[ 'outcome' ]})"
    return got[ "state" ], f"{job}: " + " ".join( r[ "text" ] for r in got[ "reasons" ] )


def live_deps( root ):
    """
    Build the jobs page's live inputs for this host, settled the way job_run settles them.

    Ensures:
        - the registry's run settings are put in the environment first, because data_dir reads the configuration manager
    Raises:
        - OSError or ValueError for an unreadable registry; CandidateError when there is no configuration to read
    """
    os.environ.update( jsvc.bootstrap_env( jr.load_registry( root ), root, os.environ ) )
    return jsvc.LiveDeps( root, data_dir( root ) )


def main( argv=None, now=None, deps=None ):
    """
    Print one job's verdict and return its exit code.

    Requires:
        - argv holds --job NAME; --root defaults to the project root
    Ensures:
        - prints exactly one line, "<state>: <why>"
        - returns 0 for healthy, 2 for unknown (an unreadable registry or configuration included) and 1 for every other state
    """
    parser = argparse.ArgumentParser( prog="job_check", description="Say whether one background job is healthy on this host." )
    parser.add_argument( "--job", required=True )
    parser.add_argument( "--root", default=None )
    args = parser.parse_args( argv )
    root = args.root or cu.get_project_root()
    try:
        state, text = verdict( root, args.job, now or datetime.datetime.now().astimezone(), deps or live_deps( root ) )
    except ( OSError, ValueError, CandidateError ) as e:
        state, text = "unknown", f"cannot read the job registry or settings: {e}"
    print( f"{state}: {' '.join( text.split() )}" )
    return { "healthy": EXIT_HEALTHY, "unknown": EXIT_UNKNOWN }.get( state, EXIT_UNWELL )


if __name__ == "__main__":
    sys.exit( main() )
