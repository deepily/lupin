"""
Duplicate check status router: backlog, drain rate, tokens and the projected zero date.

    GET /api/duplicate-check/status       the whole snapshot as JSON
    GET /api/duplicate-check/job-summary  the fleet's job-summary/1 record
    GET /app/duplicate-check              the same numbers as one small page

All three read the run history (runs.jsonl) of the daily duplicate check and nothing else. They hold only counts, so they need no sign-in.
Each takes `?repo=<name>`. A registered repo with a duplicate-check job row answers; any other name is a 404, and no name means Lupin.
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import paths
from cosa.rest import job_registry
from cosa.rest.routers import job_summary
from lupin_mcp import duplicate_check_history as history
from lupin_mcp import duplicate_check_status as status
from lupin_mcp import reuse_ledger_sync

router = APIRouter( tags=[ "duplicate-check" ] )

DAILY_MODULE = "lupin_mcp.duplicate_check_daily"     # a job row that runs this module is a repo's duplicate check


def runs_folder():
    """Ensures: returns the folder holding the check's runs, under the project root."""
    return status.folder_of( cu.get_project_root() )


def installed_crontab():
    """
    Read the installed crontab the way the job cards do.

    Ensures:
        - returns ( text, zone ): the text of crontab -l or the host's fresh snapshot of it, and the host's tzinfo when the text came from the snapshot, else None
        - returns ( None, None ) when neither answers, so the page says its schedule is unknown
    """
    _root, _data, deps = job_summary.live_deps()
    return deps.crontab_text(), deps.host_zone()


def source_of( repo ):
    """
    Name the folder and the job values a request reads.

    Requires:
        - repo is the request's `repo` value, or None
    Ensures:
        - with None, returns ( Lupin's runs folder, {} ), which leaves every job value at its default
        - otherwise returns the repo's runs folder and its cron_tag, job and own_mark, read from its duplicate-check job row
        - own_mark is left at its default for a row with no correlation_key
    Raises:
        - HTTPException 404 for a name that is not registered or has no duplicate-check job row
        - CodeHealthSettingError when the repo's job rows give no one checkout, as reuse_ledger_sync.repo_root does
    """
    if repo is None: return runs_folder(), {}
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    rows   = [ j for j in job_registry.load_registry( cu.get_project_root() )[ "jobs" ]
               if chs.repo_of( j ) == repo and DAILY_MODULE in j.get( "run", {} ).get( "argv", [] ) ]
    if not rows or repo not in paths.registered_repo_names( config ):
        raise HTTPException( status_code=404, detail=f"no duplicate check for the repo {repo!r}" )
    row    = rows[ 0 ]
    values = { "job": row[ "job" ], "cron_tag": row[ "cron_tag" ] }
    if "correlation_key" in row: values[ "own_mark" ] = f"prefix:{row[ 'correlation_key' ]}"
    return status.folder_of( reuse_ledger_sync.repo_root( repo ) ), values


def snapshot_now( repo=None ):
    """
    Work out the snapshot as of now, with the installed schedule.

    Ensures:
        - returns status.snapshot over the repo's run history, given the crontab text from installed_crontab
        - the time is in the zone the crontab's hours are written in, so a host snapshot read in a UTC container still lines up
    """
    folder, values = source_of( repo )
    text, zone     = installed_crontab()
    moment         = job_summary.clock()
    return status.snapshot( folder, moment if zone is None else moment.astimezone( zone ), text, **values )


@router.get( "/api/duplicate-check/status" )
def get_status( repo: str | None = None ):
    """Ensures: returns the repo's status.snapshot as of now, or 404 as source_of says."""
    return snapshot_now( repo )


@router.get( "/api/duplicate-check/job-summary" )
def get_job_summary( repo: str | None = None ):
    """Ensures: returns the repo's job-summary/1 record, or 404 as source_of says."""
    folder, values = source_of( repo )
    values.pop( "cron_tag", None )
    return status.job_summary( history.read_lines( folder ), job_summary.clock(), subdir=status.subdir_of( folder ), **values )


@router.get( "/app/duplicate-check", include_in_schema=False )
def get_page( repo: str | None = None ):
    """
    Serve the repo's status page.

    Ensures:
        - returns text/html that browsers revalidate on each load, or 404 as source_of says
    """
    return HTMLResponse( status.render_html( snapshot_now( repo ) ), headers={ "Cache-Control": "no-cache" } )
