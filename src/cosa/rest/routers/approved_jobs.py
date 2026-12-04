"""
The approved-job door: a session asks, and the card's recipient answers.

A session names a job kind, a document and the account its notifications go to. The server judges
the file, validates the options against the kind's registry entry, writes the yes/no card itself and
pushes it to that account. The ask returns at once. Nothing a session sends can start the job: the
recipient's own yes does, on the server. The card door reads where a card stands.

The doc viewer's two doors live here too. There the signed-in person's click is the yes, so no card
is made. The click is judged, claimed once per person, file, bytes and choices, and queued as them.
Their old `/api/podcast-proxy/from-viewer` URLs stay as aliases for the phone app.
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from cosa.rest import approved_jobs as jobs
from cosa.rest import podcast_proxy as proxy
from cosa.rest import task_promotion_gate as promotion_gate
from cosa.rest import task_store_rules as rules
from cosa.rest import user_service
from cosa.rest.db.database import get_db
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.db.repositories.podcast_proxy_spent_repository import PodcastProxySpentRepository
from cosa.rest.middleware.api_key_auth import authenticated_account_email, require_api_key_or_jwt
from cosa.rest.routers.notifications import get_notification_queue, get_websocket_manager
from cosa.rest.routers import podcast_proxy as podcast_router
from cosa.rest.routers.podcast_proxy import _refuse
from cosa.rest.routers.v2_ask import get_ask_flow
from lupin_cli.claude_code.hooks.lib.session_bridge import find_session_by_id, get_voice_persona

router = APIRouter( prefix="/api/approved-jobs", tags=[ "approved-jobs" ] )


class AskJobIn( BaseModel ):
    """
    Body for POST /api/approved-jobs/ask.

    `kind` names a registry entry. `path` is the document as `<scope>/<path within scope>`. `recipient`
    is the email address the session's notifications already go to. `actor` is the caller's persona and
    session id; only the id is used. `options` holds the kind's choices, checked against its registry entry.
    """

    model_config = ConfigDict( extra="forbid" )

    kind      : str = Field( ..., min_length=1, max_length=64 )
    path      : str = Field( ..., min_length=1, max_length=1024 )
    recipient : str = Field( ..., min_length=3, max_length=320 )
    actor     : str = Field( ..., min_length=1, max_length=255 )
    options   : Optional[ dict[ str, Any ] ] = None


@router.post(
    "/ask",
    summary     = "Propose a job of a document; the recipient's yes starts it",
    description = "A session names a job kind, a document as <scope>/<path> and the account its notifications go to. "
                  "The server judges the file, checks the options against the kind's registry entry, writes the yes/no card "
                  "itself and pushes it to that account. It returns the card id at once; the session never starts the job. "
                  "One waiting card per kind, file and content. Auth: X-API-Key or Bearer JWT."
)
def ask_for_a_job(
    payload: AskJobIn,
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
    notification_queue = Depends( get_notification_queue ),
    ws_manager = Depends( get_websocket_manager ),
):
    """
    Judge the request, make the card, push it, and return at once.

    Requires:
        - payload.actor ends with the caller's session id
        - payload.path names a file the doc viewer would serve and the job can read

    Ensures:
        - every refusal has the body { detail: { code, message } }
        - 400 bad_actor when the actor carries no session id; 400 unknown_kind, unknown_option or bad_option from the registry;
          400 with the file door's code when the check refuses the file
        - 404 no_recipient when no active account has the recipient address. The lookup returns None on a database fault too,
          so an outage also answers 404 and writes no card
        - 409 waiting_card, with card_id beside the code, while a card of this kind for this file and these bytes waits
        - otherwise inserts one card addressed to the recipient, whose payload is approved_card_payload( ... ), whose default
          answer is yes after the ask timeout, and returns { card_id, expires_at }
        - never looks up an operator: the recipient is the address the session sent
        - the card is pushed only after the insert has committed; a failed push still returns the card id
    """
    session_id = rules.session_id_from_created_by( payload.actor )
    if session_id is None:
        raise _refuse( 400, "bad_actor", "The actor must end with the caller's session id, so the card can say who asks." )
    try:
        options = jobs.validated_options( payload.kind, payload.options )
    except proxy.StartRefusal as refusal:
        raise _refuse( refusal.status, refusal.code, refusal.message )
    kind = jobs.job_kind( payload.kind )
    try:
        facts = proxy.check_source( payload.path )
    except proxy.DoorRefusal as refusal:
        raise _refuse( 400, refusal.code, refusal.message )

    recipient = user_service.get_user_by_email( payload.recipient )
    if recipient is None or recipient.get( "is_active" ) is not True:
        raise _refuse( 404, "no_recipient", "No active account has the recipient address, so no card can be sent." )

    persona     = get_voice_persona( session_id )
    seat        = find_session_by_id( session_id, check_pid=False ) or { }
    asker       = proxy.asker_label( session_id, persona.get( "name" ) if persona is not None else None )
    ask_payload = jobs.approved_card_payload( facts, asker, proxy.binding_id( session_id, seat ), kind, options )
    question, abstract = jobs.approved_card_text( ask_payload, recipient )
    now         = datetime.now( timezone.utc )
    with get_db() as session:
        cards   = NotificationRepository( session )
        waiting = cards.find_live_podcast_card( jobs.APPROVED_CARD_KIND, ask_payload[ "scope_path" ], facts[ "sha256" ], now, job_kind=kind.name )
        if waiting is not None:
            raise HTTPException( status_code=409, detail={ **proxy.refusal_detail( "waiting_card", f"A {kind.name} card for this file is already waiting for an answer: {waiting.id}. Use it, or let it expire." ), "card_id": str( waiting.id ) } )
        sender_id  = seat.get( "sender_id" ) or promotion_gate.promotion_ask_sender_id( session_id )
        expires_at = now + timedelta( seconds=proxy.ASK_TIMEOUT_SECONDS )
        card = cards.create_notification(
            sender_id          = sender_id,
            sender_persona     = persona.get( "name" ) if persona is not None else None,
            sender_icon        = persona.get( "icon" ) if persona is not None else None,
            recipient_id       = uuid.UUID( str( recipient[ "id" ] ) ),
            message            = question,
            type               = "custom",
            priority           = "high",
            title              = kind.title,
            abstract           = abstract,
            response_requested = True,
            response_type      = "yes_no",
            response_default   = proxy.RESPONSE_DEFAULT,
            timeout_seconds    = proxy.ASK_TIMEOUT_SECONDS,
            expires_at         = expires_at,
            payload            = ask_payload,
        )
        card_id      = str( card.id )
        recipient_id = str( card.recipient_id )
        connected    = ws_manager.is_user_connected( recipient_id )
        cards.update_state( card.id, "delivered" if connected else "created" )
    try:
        notification_queue.push_notification(
            message            = question,
            type               = "custom",
            priority           = "high",
            source             = "claude_code",
            user_id            = recipient_id,
            id                 = card_id,
            title              = kind.title,
            response_requested = True,
            response_type      = "yes_no",
            response_default   = proxy.RESPONSE_DEFAULT,
            timeout_seconds    = proxy.ASK_TIMEOUT_SECONDS,
            human_only         = True,
            sender_id          = sender_id,
            voice_persona      = persona,
            sender_persona     = persona.get( "name" ) if persona is not None else None,
            sender_icon        = persona.get( "icon" ) if persona is not None else None,
            abstract           = abstract,
            payload            = ask_payload,
        )
    except Exception as e:
        # The card is saved, so the session still gets its id; the recipient can find it in history.
        print( f"[approved-jobs] card {card_id} saved but the push failed: {type( e ).__name__}: {e}" )
    return { "card_id": card_id, "expires_at": expires_at.isoformat() }


@router.get(
    "/card/{card_id}",
    summary     = "Where an approved-job card stands",
    description = "A session that holds only a card id reads the job kind and the file it was made for. "
                  "It also reads the state word and, when refused, the code. Auth: X-API-Key or Bearer JWT."
)
def approved_job_card_status(
    card_id: uuid.UUID,
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
):
    """
    Describe one approved-job card from what the server stored.

    Ensures:
        - 404 no_card when the id names no card, or a card this door did not write
        - otherwise returns { card_id, job_kind, scope_path, name, size, sha256, asked_by_session, state, code, expires_at, spent, job_id }
        - state and code come from approved_card_state; spent and job_id from the spent record, None and False before any start
        - every value comes from the stored payload, the stored answer and the spent record
    """
    with get_db() as session:
        card = NotificationRepository( session ).get_by_id( card_id )
        if card is None or not jobs.approved_payload_shape_ok( card.payload ):
            raise _refuse( 404, "no_card", "No approved-job card has that id." )
        stored      = dict( card.payload )
        spent       = PodcastProxySpentRepository( session ).get( card_id )
        state, code = jobs.approved_card_state( card, datetime.now( timezone.utc ), spent=spent, max_age=proxy.max_age_seconds() )
        expires     = card.expires_at.isoformat() if card.expires_at is not None else None
        job_id      = spent.job_id if spent is not None else None
    return { "card_id": str( card_id ), "job_kind": stored[ "job_kind" ], "scope_path": stored[ "scope_path" ], "name": stored[ "name" ],
             "size": stored[ "size" ], "sha256": stored[ "sha256" ], "asked_by_session": stored[ "asked_by_session" ],
             "state": state, "code": code, "expires_at": expires, "spent": spent is not None, "job_id": job_id }


# The only job kind the viewer's button offers today.
VIEWER_KIND = "podcast"

# The 502 sentence the viewer door gives. A person in the viewer holds only a button, so a retry is a new click.
VIEWER_QUEUE_FAILED_TEXT = "The job could not be queued. Nothing was started; press the button again."


class ViewerJobIn( BaseModel ):
    """
    Body for POST /api/approved-jobs/from-viewer: the document and the click's choices.

    `path` is the document as `<scope>/<path>`. The choices are the podcast registry entry's options.
    They are typed as any value, because the registry checks them. So a bad value is a 400 bad_option,
    like the ask door's, and not a 422 from this model.
    """

    model_config = ConfigDict( extra="forbid" )

    path        : str = Field( ..., min_length=1, max_length=1024 )
    script_type : Any = None
    languages   : Any = None
    review      : Any = None
    length      : Any = None


def _signed_in_person( account_email ):
    """
    Return the caller's login email, or refuse.

    Ensures:
        - returns account_email when the caller signed in as a person
        - raises the 403 not_a_person refusal when the caller used an API key, which carries no account
    """
    if account_email is None:
        raise _refuse( 403, "not_a_person", "A podcast from the doc viewer is started by a signed-in person, not by an API key." )
    return account_email


def viewer_variant( options ):
    """
    The part of a viewer claim id that the click's choices decide.

    Requires:
        - options is what validated_options returned, so languages is already a list of codes or absent

    Ensures:
        - returns "" when nothing was chosen, so a click with no choice keeps the original three-value claim id
        - otherwise joins script type, the languages as one comma string, and review with ":", and adds length only when chosen,
          so a claim made before length existed keeps its id
        - a list of languages and the same languages sent as a comma string give the same variant
    """
    chosen = [ options.get( "script_type" ) or "", ",".join( options.get( "languages" ) or [ ] ), options.get( "review" ) or "" ]
    if options.get( "length" ): chosen.append( options[ "length" ] )
    return ":".join( chosen ) if any( chosen ) else ""


def _queue_viewer_click( flow, facts, claim_id, user_id, user_email, options ):
    """
    Queue the viewer's job for a claim this click already won, and record it.

    Requires:
        - the spent row for claim_id is held by this click and committed
        - facts is the dict check_source returned with keep_content=True; options holds no None value

    Ensures:
        - returns { job_id, status, name, queue_position } once queue_claimed_job recorded the job
        - the copy folder is named for this click alone, so a failed second attempt cannot remove the first job's copy
        - when the queue refuses: releases the claim and answers 502 queue_failed, so pressing the button again works
    """
    outcome, failure = jobs.queue_claimed_job( flow, facts, claim_id, uuid.uuid4(), user_id, user_email, jobs.REGISTRY[ VIEWER_KIND ],
                                               options, jobs.copy_directory(), open_db=get_db )
    if failure is not None:
        with get_db() as session:
            PodcastProxySpentRepository( session ).release( claim_id )
        print( f"[approved-jobs] viewer queue failed for claim {claim_id}: {failure!r}" )
        raise _refuse( 502, "queue_failed", VIEWER_QUEUE_FAILED_TEXT )
    return outcome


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
    description = "The click, confirmed in the page, is the yes. The server checks the choices against the podcast registry "
                  "entry and judges the file as the ask door does. It claims one job per person, file, bytes and choices "
                  "inside the card max age, and queues the job for the caller. Auth: Bearer JWT of a signed-in person."
)
def start_a_job_from_viewer(
    payload: ViewerJobIn,
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
    flow = Depends( get_ask_flow ),
    account_email: Annotated[ str | None, Depends( authenticated_account_email ) ] = None,
):
    """
    Check the choices, judge the file, claim the click, queue the job.

    Requires:
        - the caller is a signed-in person (403 not_a_person otherwise)

    Ensures:
        - every refusal has the body { detail: { code, message } }
        - 400 unknown_option or bad_option from the registry, before the file is read or anything is claimed
        - 400 with the door's code when the check refuses the file
        - 409 spent, with job_id beside the code, when this person already started this file's bytes with these choices inside the max age
        - 409 claimed_no_job when that earlier click claimed and recorded no job yet
        - the claim is on a derived id, so another person, an edited file, other choices, or a click after the max age is its own job
        - otherwise returns { job_id, status, name, queue_position, size } for a job built for the caller
    """
    email = _signed_in_person( account_email )
    try:
        options = jobs.validated_options( VIEWER_KIND, payload.model_dump( exclude={ "path" } ) )
    except proxy.StartRefusal as refusal:
        raise _refuse( refusal.status, refusal.code, refusal.message )
    try:
        facts = proxy.check_source( payload.path, keep_content=True )
    except proxy.DoorRefusal as refusal:
        raise _refuse( 400, refusal.code, refusal.message )

    scope_path = f"{facts[ 'scope' ]}/{facts[ 'rel' ]}"
    claim_id   = proxy.viewer_claim_id( authenticated_user_id, scope_path, facts[ "sha256" ], viewer_variant( options ) )
    cutoff     = datetime.now( timezone.utc ) - timedelta( seconds=proxy.max_age_seconds() )
    with get_db() as session:
        spent_rows  = PodcastProxySpentRepository( session )
        won         = spent_rows.claim_after_window( claim_id, f"{proxy.VIEWER_STARTED_BY}{authenticated_user_id}", scope_path, facts[ "sha256" ], cutoff )
        earlier     = None if won else spent_rows.get( claim_id )
        earlier_job = earlier.job_id if earlier is not None else None
    if not won and earlier_job is None:
        raise _refuse( 409, "claimed_no_job", "A start of this file is under way, or one did not finish. Wait a moment, then look again." )
    if not won:
        raise HTTPException( status_code=409, detail={ **proxy.refusal_detail( "spent", "A podcast of this file was already started, and one click starts one job." ), "job_id": earlier_job } )

    outcome = _queue_viewer_click( flow, facts, claim_id, authenticated_user_id, email, options )
    return { **outcome, "size": facts[ "size" ] }


# The phone app still calls the old URLs, so each door also answers there, out of the schema.
# They are registered onto the podcast-proxy router from here, so that module never imports this one.
podcast_router.router.get( "/from-viewer/check", include_in_schema=False )( check_a_viewer_file )
podcast_router.router.post( "/from-viewer", include_in_schema=False )( start_a_job_from_viewer )
