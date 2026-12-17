"""
The process explainer doors: what the viewer page reads of one preview run.

A run is named by its own demo id. Every door here takes an admin's login, because the viewer is where a person edits
words and later buys their speech. A run id that names no readable run gets one answer, whatever was wrong with it.
"""

from typing import Annotated, Dict

from fastapi import APIRouter, Depends, Query

from cosa.agents.process_explainer import run_folder as runs
from cosa.rest.auth_middleware import require_admin
from cosa.rest.routers.approved_jobs import _refuse

router = APIRouter( prefix="/api/explainers", tags=[ "explainers" ] )


def explainer_run(
    user: Annotated[ Dict, Depends( require_admin ) ],
    run_id: Annotated[ str, Query( alias="id", description="The run's id, which is its demo id" ) ],
):
    """
    Find the run a request names, after the login is known to be an admin's.

    Requires:
        - require_admin has already refused anyone but an admin, before any file is read

    Ensures:
        - returns ( directory, run, scenes, repos ) as find_run_folder gives them, with the repos it used
        - every bad id answers 404 not_found with one body, the same for each

    Raises:
        - HTTPException 404 for an id that names no readable run
    """
    repos = runs.served_repos()
    try:
        return ( *runs.find_run_folder( run_id, repos ), repos )
    except runs.RunNotFound:
        raise _refuse( 404, "not_found", runs.NOT_A_RUN )


@router.get(
    "/preview",
    summary     = "What a process explainer run holds",
    description = "The scenes, the narration lines with their check verdicts, the run's stage and the preview's address. "
                  "Reads files and changes none. Auth: Bearer JWT of an admin."
)
def explainer_preview( found: Annotated[ tuple, Depends( explainer_run ) ] ):
    """
    Describe one run from the files on disk.

    Ensures:
        - returns what run_folder.describe_run returns
    """
    directory, run, scenes, repos = found
    return runs.describe_run( directory, run, scenes, repos )
