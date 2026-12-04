"""
The podcast door of the doc viewer: check a file, then start its podcast on a click.

A signed-in person presses the button in the doc viewer. The server judges the file, spends one claim per
file and content, and builds the job for that person through the existing v2 submit path. A seat asks
for a job through the approved-job door instead (`cosa.rest.routers.approved_jobs`).
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from cosa.rest import approved_jobs
from cosa.rest.approved_jobs import copy_directory
from cosa.rest import podcast_proxy as proxy
from cosa.rest.db.database import get_db
from cosa.rest.db.repositories.podcast_proxy_spent_repository import PodcastProxySpentRepository
from cosa.rest.middleware.api_key_auth import authenticated_account_email, require_api_key_or_jwt
from cosa.rest.routers.v2_ask import get_ask_flow

router = APIRouter( prefix="/api/podcast-proxy", tags=[ "podcast-proxy" ] )


def _refuse( status, code, message ):
    """An HTTP error whose detail is { code, message }, so a client can tell the refusals apart."""
    return HTTPException( status_code=status, detail=proxy.refusal_detail( code, message ) )


def _checked_script_type( value ):
    """Return value when it is None or a known script type; raise ValueError otherwise."""
    if value is not None: proxy.get_profile( value )
    return value


# The 502 sentence the viewer door gives: a person in the viewer holds only a button.
VIEWER_QUEUE_FAILED_TEXT = "The job could not be queued. Nothing was started; press the button again."


def _run_claimed_job( flow, facts, claim_id, copy_id, recipient_id, user_email, queue_failed_text=VIEWER_QUEUE_FAILED_TEXT, script_type=None, languages=None, review=None, length=None ):
    """
    Queue the podcast job for a claim this caller already won, and record it.

    Requires:
        - the spent row for claim_id is held by this caller and committed
        - facts is the dict check_source returned with keep_content=True
        - copy_id names this attempt's copy folder, a fresh id per click
        - queue_failed_text is the 502 sentence
        - script_type, languages, review and length are what the card or the click chose; None leaves the job's default

    Ensures:
        - with INI `podcast proxy dry run` on: nothing is copied or queued and the spent row takes a "dry-run-" job id
        - otherwise writes the copy under copy_id, submits the job for recipient_id, records the job id on claim_id
          and returns { job_id, status, name, queue_position }
        - when the queue refuses: removes only this attempt's copy, releases the claim, and answers 502 queue_failed
    """
    options = { name: value for name, value in ( ( "script_type", script_type ), ( "languages", languages ), ( "review", review ), ( "length", length ) ) if value is not None }
    outcome, failure = approved_jobs.queue_claimed_job( flow, facts, claim_id, copy_id, recipient_id, user_email, approved_jobs.REGISTRY[ "podcast" ],
                                                        options, copy_directory(), open_db=get_db )
    if failure is not None:
        with get_db() as session:
            PodcastProxySpentRepository( session ).release( claim_id )
        print( f"[podcast-proxy] queue failed for card {claim_id}: {failure!r}" )
        raise _refuse( 502, "queue_failed", queue_failed_text )
    return outcome


class ViewerIn( BaseModel ):
    """Body for POST /api/podcast-proxy/from-viewer: the document as `<scope>/<path>`."""
    model_config = ConfigDict( extra="forbid" )

    path        : str = Field( ..., min_length=1, max_length=1024 )
    script_type : Optional[ str ] = None
    languages   : Optional[ Union[ list[ str ], str ] ] = None
    review      : Optional[ str ] = None
    length      : Optional[ str ] = None

    _known_type = field_validator( "script_type" )( lambda value: _checked_script_type( value ) )
    _known_mode = field_validator( "review" )( lambda value: proxy.validate_review( value ) )
    _known_size = field_validator( "length" )( lambda value: proxy.validate_length( value ) )
    _codes      = field_validator( "languages" )( lambda value: proxy.normalize_languages( value ) )


def _signed_in_person( account_email ):
    """Return the caller's login email, or refuse with 403 not_a_person."""
    if account_email is None:
        raise _refuse( 403, "not_a_person", "A podcast from the doc viewer is started by a signed-in person, not by an API key." )
    return account_email


@router.get(
    "/from-viewer/check",
    summary     = "Can the doc viewer offer a podcast for this file?",
    description = "Runs the same judgement the start does (viewer read check, size, credential, extension) without keeping "
                  "the content. Auth: Bearer JWT of a signed-in person."
)
def check_a_viewer_file(
    path: Annotated[ str, Query( min_length=1, max_length=1024 ) ],
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
    account_email: Annotated[ str | None, Depends( authenticated_account_email ) ] = None,
):
    """
    Say whether a podcast can be made of this file.

    The page shows its button only for a file that can.

    Requires:
        - the caller is a signed-in person (403 not_a_person otherwise)

    Ensures:
        - returns { ok: True, name, size } for a file the door would accept
        - 400 with the door's code (bad_path, not_found, viewer_refused, wrong_kind, too_large, credential, unreadable) otherwise
        - nothing is queued, claimed or written
    """
    _signed_in_person( account_email )
    try:
        facts = proxy.check_source( path )
    except proxy.DoorRefusal as refusal:
        raise _refuse( 400, refusal.code, refusal.message )
    return { "ok": True, "name": facts[ "name" ], "size": facts[ "size" ] }


@router.post(
    "/from-viewer",
    summary     = "Start a podcast of a document the signed-in person is viewing",
    description = "The click, confirmed in the page, is the yes. The server judges the file as the start door does, claims "
                  "one job per person, file and bytes inside the card max age, and queues the job for the caller. "
                  "Auth: Bearer JWT of a signed-in person."
)
def start_a_podcast_from_viewer(
    payload: ViewerIn,
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
    flow = Depends( get_ask_flow ),
    account_email: Annotated[ str | None, Depends( authenticated_account_email ) ] = None,
):
    """
    Judge the file, claim the click, queue the job.

    Requires:
        - the caller is a signed-in person (403 not_a_person otherwise)

    Ensures:
        - every refusal has the body { detail: { code, message } }
        - 400 with the door's code when the check refuses the file
        - 409 spent, with job_id beside the code, when this person already started this file's bytes inside the max age
        - 409 claimed_no_job when that earlier click claimed and recorded no job yet
        - the claim is on a derived id, so another person, an edited file, or a click after the max age is its own job
        - the copy folder is named for this click alone, so a failed second attempt cannot remove the first job's copy
        - otherwise returns { job_id, status, name, queue_position, size } for a job built for the caller
    """
    email = _signed_in_person( account_email )
    try:
        facts = proxy.check_source( payload.path, keep_content=True )
    except proxy.DoorRefusal as refusal:
        raise _refuse( 400, refusal.code, refusal.message )

    scope_path = f"{facts[ 'scope' ]}/{facts[ 'rel' ]}"
    chosen     = [ payload.script_type or "", ",".join( payload.languages or [] ), payload.review or "" ]
    # Length is added only when chosen, so a claim made before it existed keeps its id.
    if payload.length: chosen.append( payload.length )
    variant    = ":".join( chosen ) if any( chosen ) else ""
    claim_id   = proxy.viewer_claim_id( authenticated_user_id, scope_path, facts[ "sha256" ], variant )
    cutoff     = datetime.now( timezone.utc ) - timedelta( seconds=proxy.max_age_seconds() )
    with get_db() as session:
        spent_rows = PodcastProxySpentRepository( session )
        won        = spent_rows.claim_after_window( claim_id, f"{proxy.VIEWER_STARTED_BY}{authenticated_user_id}", scope_path, facts[ "sha256" ], cutoff )
        earlier    = None if won else spent_rows.get( claim_id )
        earlier_job = earlier.job_id if earlier is not None else None
    if not won and earlier_job is None:
        raise _refuse( 409, "claimed_no_job", "A start of this file is under way, or one did not finish. Wait a moment, then look again." )
    if not won:
        raise HTTPException( status_code=409, detail={ **proxy.refusal_detail( "spent", "A podcast of this file was already started, and one click starts one job." ), "job_id": earlier_job } )

    outcome = _run_claimed_job( flow, facts, claim_id=claim_id, copy_id=uuid.uuid4(), recipient_id=authenticated_user_id, user_email=email,
                                queue_failed_text=VIEWER_QUEUE_FAILED_TEXT, script_type=payload.script_type, languages=payload.languages, review=payload.review, length=payload.length )
    return { **outcome, "size": facts[ "size" ] }
