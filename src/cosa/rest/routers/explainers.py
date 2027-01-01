"""
The process explainer doors: a preview run's view, its Submit and Redraw, and Accept.

A run is named by its own demo id. Every door here takes an admin's login, because the viewer is where a person edits
words and later buys their speech. A run id that names no readable run gets one answer, whatever was wrong with it.
"""

import asyncio
from typing import Annotated, Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import checks as checking
from cosa.agents.process_explainer import edits as editing
from cosa.agents.process_explainer import narrate as narrating
from cosa.agents.process_explainer import notes as chart_notes
from cosa.agents.process_explainer import player
from cosa.agents.process_explainer import progress as steps
from cosa.agents.process_explainer import run_folder as runs
from cosa.agents.process_explainer import typed
from cosa.agents.process_explainer.voices import narrator_of
from cosa.rest import agentic_job_factory as factory
from cosa.rest.auth_middleware import require_admin
from cosa.rest.routers.approved_jobs import _refuse
from cosa.rest.routers.v2_ask import get_ask_flow
from cosa.config.configuration_manager import ConfigurationManager
from cosa.utils.file_hash import file_sha256
from lupin_cli.claude_code.hooks.lib.session_bridge import canonical_persona_key, find_active_voice_persona_sessions, find_session_by_id
from lupin_mcp.demo_video.demo_script import ScriptError

router  = APIRouter( prefix="/api/explainers", tags=[ "explainers" ] )
COMMAND = "agent router go to process explainer"
NARRATE_COMMAND = "agent router go to demo narration"   # the narrate run is the demo narration job, given this run's folder

# How long a redraw's claim stays live while its job waits in the queue, on top of the ordinary stale age. A job that
# runs renews it at once. A job removed from the queue before it ran leaves the run held until this runs out; the
# refusal names that job meanwhile.
QUEUE_WAIT_SECONDS = steps.QUEUE_WAIT_SECONDS


PICKUP_KEY        = "process explainer pickup persona"   # the seat told when a Submit leaves something for Claude
PICKUP_SESSION_ID = "explainer-viewer"
PICKUP_PERSONA    = "explainer viewer"


def tell_the_seat( run_id, notes_sent, additions ):
    """
    Send the pickup seat a direct message about what a Submit left for Claude.

    Requires:
        - the caller is not on the server's event loop
        - notes_sent says whether chart notes were saved, and additions counts the sentences asked into the document

    Ensures:
        - returns True once the message is stored and queued for the seat, which is not proof it was read
        - returns False, never raising, when no seat is configured or live, or the send fails; the reason is printed
    """
    try:
        wanted = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ).get( PICKUP_KEY, default="" ).strip()
        if not wanted: return False
        key   = canonical_persona_key( wanted )
        found = [ session_id for _, session_id, persona in find_active_voice_persona_sessions() if canonical_persona_key( persona.get( "name" ) ) == key ]
        if not found:
            print( f"[explainers] nobody told about run {run_id}: no live session of {wanted}" )
            return False
        bridge = find_session_by_id( found[ 0 ], check_pid=False )
        from cosa.rest.routers import dm
        from cosa.rest.routers.notifications import get_notification_queue
        what = ( [ "notes about its charts (notes.json)" ] if notes_sent else [] ) + ( [ f"{additions} sentences to add to the document (additions.json)" ] if additions else [] )
        text = f"Rick pressed Submit on explainer run {run_id} and left {' and '.join( what )}. Please pick it up with the process explainer skill."
        body = dm.DmSendRequest( sender_session_id=PICKUP_SESSION_ID, sender_persona=PICKUP_PERSONA, sender_project="lupin", recipient_session_id=found[ 0 ], body=text )
        asyncio.run( dm._run_dm_send( body, bridge[ "user_id" ], get_notification_queue() ) )
    except Exception as failure:   # the words are already saved, so no failure here may fail the Submit
        print( f"[explainers] nobody told about run {run_id}: {failure!r}" )
        return False
    return True


class SceneWords( BaseModel ):
    """One scene's boxes as the page holds them: its name, and one text per line shown."""

    model_config = ConfigDict( extra="forbid" )

    name  : str             = Field( ..., min_length=1, max_length=200 )
    boxes : List[ str ]     = Field( ..., max_length=200 )


class RedrawIn( BaseModel ):
    """
    Body for POST /api/explainers/redraw.

    `scenes_sha256` is the hash the page read with the words, so words saved since are never overwritten. `scenes` holds
    every scene in order with its boxes.
    """

    model_config = ConfigDict( extra="forbid" )

    scenes_sha256 : str                 = Field( ..., min_length=64, max_length=64 )
    scenes        : List[ SceneWords ]  = Field( ..., min_length=1, max_length=200 )


class SubmittedScene( BaseModel ):
    """One scene's tab as the page holds it: its boxes, its settings and its note."""

    model_config = ConfigDict( extra="forbid" )

    name           : str             = Field( ..., min_length=1, max_length=200 )
    boxes          : List[ str ]     = Field( ..., max_length=200 )
    speakers       : Optional[ List[ str ] ] = Field( None, max_length=200 )
    sources        : Optional[ List[ Optional[ int ] ] ] = Field( None, max_length=200 )
    pause          : Optional[ float ] = Field( ..., allow_inf_nan=False )
    key_point      : str             = Field( ..., max_length=2000 )
    key_point_page : bool            = Field( ... )
    note           : str             = Field( ..., max_length=2000 )


class SubmittedTitleCard( BaseModel ):
    """The opening tab as the page holds it: the title card and its topic sentence."""

    model_config = ConfigDict( extra="forbid" )

    heading : str         = Field( ..., max_length=200 )
    lines   : List[ str ] = Field( ..., max_length=20 )
    topic   : str         = Field( ..., max_length=2000 )


class Addition( BaseModel ):
    """One sentence to add to the document: its scene and its box, counted from 1."""

    model_config = ConfigDict( extra="forbid" )

    scene : str = Field( ..., min_length=1, max_length=200 )
    box   : int = Field( ..., ge=1 )


class SubmitIn( BaseModel ):
    """
    Body for POST /api/explainers/submit.

    `scenes_sha256` is the hash the page read. Every scene it showed is in `scenes`, in the new order, or in `dropped`.
    """

    model_config = ConfigDict( extra="forbid" )

    scenes_sha256   : str                    = Field( ..., min_length=64, max_length=64 )
    scenes          : List[ SubmittedScene ] = Field( ..., min_length=1, max_length=200 )
    dropped         : List[ str ]            = Field( default_factory=list, max_length=200 )
    add_to_document : List[ Addition ]       = Field( default_factory=list, max_length=200 )
    title_card      : Optional[ SubmittedTitleCard ] = Field( None )


class FramesIn( SubmitIn ):
    """Body for POST /api/explainers/frames: what Submit would send, and the scene to show."""

    scene : str = Field( ..., min_length=1, max_length=200 )


class AcceptIn( BaseModel ):
    """
    Body for POST /api/explainers/accept: one judged line, exactly as the page showed it.

    `line` counts from 1 inside its scene. `rests_on`, `fault` and `reason` are the line's own, from the view.
    """

    model_config = ConfigDict( extra="forbid" )

    scene    : str             = Field( ..., min_length=1, max_length=200 )
    line     : int             = Field( ..., ge=1 )
    rests_on : str             = Field( ..., min_length=1, max_length=200 )
    fault    : Optional[ str ] = Field( None, max_length=2000 )
    reason   : Optional[ str ] = Field( None, max_length=20000 )


class SceneNote( BaseModel ):
    """One scene's note about its chart: the scene's name and what is wrong with the picture."""

    model_config = ConfigDict( extra="forbid" )

    scene : str = Field( ..., min_length=1, max_length=200 )
    text  : str = Field( ..., max_length=2000 )


class RelistenIn( BaseModel ):
    """
    Body for POST /api/explainers/relisten: changed pauses only.

    `pauses` maps a scene's name to its new pause in seconds, or null for the default. A scene left out keeps its pause.
    """

    model_config = ConfigDict( extra="forbid" )

    scenes_sha256 : str                                                          = Field( ..., min_length=64, max_length=64 )
    pauses        : Dict[ str, Optional[ Annotated[ float, Field( allow_inf_nan=False ) ] ] ] = Field( ..., max_length=200 )


class NotesIn( BaseModel ):
    """
    Body for POST /api/explainers/notes.

    It holds every scene's note, with "" for a scene with nothing to say.
    """

    model_config = ConfigDict( extra="forbid" )

    notes : List[ SceneNote ] = Field( ..., min_length=1, max_length=200 )


def busy_refusal( holder, again="Redraw" ):
    """
    The 409 for a folder another run holds, naming that run.

    Requires:
        - holder is what claim_holder returned for a live claim: a job id, or "" when the marker names nobody
        - again is the name of the button to press once the other job has finished

    Ensures:
        - returns an HTTPException whose detail is { code: busy, message, holder }
    """
    who     = f"Job {holder}" if holder else "Another job"
    message = f"{who} is working on this run now, so nothing was changed. Wait until it finishes, then press {again} again."
    return HTTPException( status_code=409, detail={ "code": "busy", "message": message, "holder": holder } )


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
        - returns what run_folder.describe_run returns, and can_relisten as narrate.can_relisten says
    """
    directory, run, scenes, repos = found
    return { **runs.describe_run( directory, run, scenes, repos ), "can_relisten": narrating.can_relisten( directory, run, scenes, repos ) }


@router.post(
    "/redraw",
    summary     = "Save edited words and draw the preview again",
    description = "Saves the viewer's boxes as the run's narration lines, then queues a new preview job for the same run, "
                  "which checks and draws again. Refused, with no file changed, while another job holds the run. "
                  "Auth: Bearer JWT of an admin."
)
def redraw_explainer(
    found: Annotated[ tuple, Depends( explainer_run ) ],
    body: RedrawIn,
    user: Annotated[ Dict, Depends( require_admin ) ],
    flow = Depends( get_ask_flow ),
):
    """
    Save the words of one run and queue its new preview job, which holds the run from now.

    Requires:
        - explainer_run has refused a non-admin and every bad id, before the body is read

    Ensures:
        - returns { job_id, status, queue_position } for the queued job
        - 409 busy, naming the holder, when another job holds the run's claim; 409 changed when the scene copy is not
          the one the page read, or the boxes do not match its lines; 422 words_refused with refusals, a list of
          { scene, box, message }, when a box cannot be saved; 403 refused when the job cannot be built for this login
        - every refusal above changes no file
        - the claim is taken in the job's name before the words are written, so a second Redraw is refused from then on;
          it stays live for QUEUE_WAIT_SECONDS while the job waits in the queue
        - 502 queue_failed when the queue does not take the job: the words stay saved, the run says it failed, and the
          claim is released, so Redraw can be pressed again
    """
    directory, run, scenes, repos = found
    holder = folders.claim_holder( directory )
    if holder is not None: raise busy_refusal( holder )
    if file_sha256( directory / runs.SCENES_NAME ) != body.scenes_sha256: raise _refuse( 409, "changed", editing.NOT_AS_SHOWN )
    try:
        edited = editing.apply_edits( scenes, [ scene.model_dump() for scene in body.scenes ], repos )
    except editing.EditsRefused as refused:
        message = "Some words could not be saved. The reason is beside each box; nothing was changed."
        raise HTTPException( status_code=422, detail={ "code": "words_refused", "message": message, "refusals": refused.refusals } )
    except ValueError as error:
        raise _refuse( 409, "changed", str( error ) )
    return _queue_preview( directory, run, edited, user, flow, button="Redraw" )


def _queue_preview( directory, run, edited, user, flow, button, words=() ):
    """
    Save a run's edited words and queue its new preview job, which holds the run from now.

    Requires:
        - directory and run are what find_run_folder returned, and no job holds the run
        - edited is the scene file's data to save, and button is the name of the button the person pressed
        - words is what the person typed, as edits.list_typed gives it; it is recorded only once the claim is taken

    Ensures:
        - returns { job_id, status, queue_position } for the queued job
        - 403 refused when the job cannot be built for this login, and 409 busy when another request took the claim first
        - the claim is taken in the job's name before the words are written, so a second request is refused from then on;
          it stays live for QUEUE_WAIT_SECONDS while the job waits in the queue
        - 502 queue_failed when the queue does not take the job: the words stay saved, the run says it failed, and the
          claim is released, so the button can be pressed again
    """
    session_id = f"process-explainer-{run[ 'run_id' ]}"
    try:
        job = factory.create_agentic_job( COMMAND, { "redraw": run[ "run_id" ] }, user[ "uid" ], user[ "email" ], session_id )
    except factory.SubmitRefused as refusal:
        raise _refuse( 403, "refused", str( refusal ) )
    if not folders.claim_narration( directory, job.claim, wait_seconds=QUEUE_WAIT_SECONDS ): raise busy_refusal( folders.claim_holder( directory ) or "", again=button )
    try:
        typed.record_typed( words )
        runs.save_words( directory, edited, job.claim )
    except BaseException:
        folders.release_narration( directory, job.claim )
        raise
    result = flow.submit( job=job, user_id=user[ "uid" ], user_email=user[ "email" ], session_id=session_id, websocket_id=session_id, speak=False )
    if result.get( "status" ) != "waiting" or not result.get( "job_id" ):
        print( f"[explainers] redraw {run[ 'run_id' ]} not queued: {result.get( 'status' )!r} {result.get( 'error' )}" )
        runs.update_run( directory, stage=runs.FAILED, stopped_because="the redraw could not be queued" )
        folders.release_narration( directory, job.claim )
        raise _refuse( 502, "queue_failed", f"Your words were saved, but the redraw could not be queued. Press {button} again." )
    return { "job_id": result[ "job_id" ], "status": result[ "status" ], "queue_position": result.get( "queue_position" ) }


def _read_additions( body ):
    """
    Give the sentences a submit wants added to the document, as { scene, text }.

    Requires:
        - body is a SubmitIn

    Raises:
        - ValueError( NOT_AS_SHOWN ) when an entry names a scene that was not sent, or a box that is not there or is empty
    """
    boxes = { scene.name: scene.boxes for scene in body.scenes }
    found = []
    for entry in body.add_to_document:
        shown = boxes.get( entry.scene, [] )
        if entry.box > len( shown ) or not shown[ entry.box - 1 ].strip(): raise ValueError( editing.NOT_AS_SHOWN )
        found.append( { "scene": entry.scene, "text": " ".join( shown[ entry.box - 1 ].split() ) } )
    return found


@router.post(
    "/submit",
    summary     = "Save every scene's order, words, settings and note at once",
    description = "Saves the scenes in the order sent, without the dropped ones, and queues a new preview of the same run. "
                  "With a chart note, the edits are saved and no preview starts until Claude has answered. Sentences to add to "
                  "the document go to Claude beside the preview. "
                  "Refused, with no file changed, while another job holds the run. Auth: Bearer JWT of an admin."
)
def submit_explainer(
    found: Annotated[ tuple, Depends( explainer_run ) ],
    body: SubmitIn,
    user: Annotated[ Dict, Depends( require_admin ) ],
    flow = Depends( get_ask_flow ),
):
    """
    Save one submit of the viewer.

    Requires:
        - explainer_run has refused a non-admin and every bad id, before the body is read

    Ensures:
        - with a note, returns { job_id: None, status: "notes_sent", queue_position: None, told_claude } after saving the
          edits, when there are any, and notes.json with the notes and any additions
        - otherwise returns { job_id, status, queue_position } for a new preview job, also with no edit when the run has
          no preview of its saved words or sentences are asked into the document
        - additions beside a preview are saved in additions.json and reported as told_claude; they are also saved, and the
          seat told, when the queue does not take the job
        - told_claude says whether tell_the_seat sent its message, which never fails the Submit
        - 409 busy, changed as Redraw gives them; 409 notes_sent when notes were already sent for this run; 409
          nothing_to_send for no edit, note or addition over a current preview; 422 words_refused with refusals
        - every refusal above changes no file
        - the words a person typed are marked with the login's email, never with a value from the body
    """
    directory, run, scenes, repos = found
    holder = folders.claim_holder( directory )
    if holder is not None: raise busy_refusal( holder, again="Submit" )
    if file_sha256( directory / runs.SCENES_NAME ) != body.scenes_sha256: raise _refuse( 409, "changed", editing.NOT_AS_SHOWN )
    if chart_notes.read_chart_notes( directory ) is not None:
        raise _refuse( 409, "notes_sent", "Notes were already sent for this run, so nothing was saved. Wait for the new preview they bring." )
    edited = _apply_page( scenes, body, user, repos )
    try:
        additions = _read_additions( body )
    except ValueError as error:
        raise _refuse( 409, "changed", str( error ) )
    words = editing.list_typed( scenes, edited, user[ "email" ] )
    texts = { scene.name: scene.note.strip() for scene in body.scenes }
    if not any( texts.values() ):
        if edited == scenes and run.get( "times" ) and not run.get( "checks_pending" ) and not additions: raise _refuse( 409, "nothing_to_send", "Nothing has changed since this preview was drawn." )
        if not additions: return _queue_preview( directory, run, edited, user, flow, button="Submit", words=words )
        return _queue_with_additions( directory, run, edited, user, flow, words, additions )
    owner = f"submit-{uuid4().hex[ :8 ]}"
    if not folders.claim_narration( directory, owner ): raise busy_refusal( folders.claim_holder( directory ) or "", again="Submit" )
    try:
        typed.record_typed( words )
        if edited != scenes: runs.save_words( directory, edited, owner, queued=False )
        chart_notes.save_notes( directory, [ scene[ "name" ] for scene in edited[ "scenes" ] ], texts, additions )
    finally:
        folders.release_narration( directory, owner )
    return { "job_id": None, "status": "notes_sent", "queue_position": None, "told_claude": tell_the_seat( run[ "run_id" ], True, len( additions ) ) }


def _queue_with_additions( directory, run, edited, user, flow, words, additions ):
    """
    Queue the preview of a Submit with sentences for the document, and hand those to Claude.

    Requires:
        - as _queue_preview, with additions as _read_additions gives them, not empty

    Ensures:
        - returns _queue_preview's answer with told_claude added
        - the additions are saved and the seat told also when the words were saved but the queue did not take the job

    Raises:
        - HTTPException as _queue_preview raises it; for every code but queue_failed nothing was written
    """
    def hand_over():
        chart_notes.save_additions( directory, additions )
        return tell_the_seat( run[ "run_id" ], False, len( additions ) )
    try:
        reply = _queue_preview( directory, run, edited, user, flow, button="Submit", words=words )
    except HTTPException as refusal:
        if refusal.detail[ "code" ] == "queue_failed": hand_over()
        raise
    return { **reply, "told_claude": hand_over() }


@router.post(
    "/frames",
    summary     = "Draw one scene as the page holds it now",
    description = "Applies the page's unsaved edits as Submit would, and answers with the drawings and captions of one scene. "
                  "It saves nothing, buys no speech and asks no judge. Auth: Bearer JWT of an admin."
)
def draw_explainer_frames(
    found: Annotated[ tuple, Depends( explainer_run ) ],
    body: FramesIn,
    user: Annotated[ Dict, Depends( require_admin ) ],
):
    """
    Draw one scene of a run with the page's unsaved edits in it.

    Requires:
        - explainer_run has refused a non-admin and every bad id, before the body is read

    Ensures:
        - returns what player.show_scene returns for the edited file
        - 409 changed as Submit gives it; 422 words_refused with refusals, also for a chart that cannot be drawn;
          409 changed for a scene the edited file lacks
        - changes no file and queues nothing; the body's notes and additions are not read
    """
    directory, _, scenes, repos = found
    if file_sha256( directory / runs.SCENES_NAME ) != body.scenes_sha256: raise _refuse( 409, "changed", editing.NOT_AS_SHOWN )
    edited = _apply_page( scenes, body, user, repos )
    if body.scene not in [ scene[ "name" ] for scene in edited[ "scenes" ] ]: raise _refuse( 409, "changed", editing.NOT_AS_SHOWN )
    try:
        return player.show_scene( edited, body.scene )
    except ScriptError as error:
        refusals = [ { "scene": body.scene, "box": None, "message": str( error ) } ]
        raise HTTPException( status_code=422, detail={ "code": "words_refused", "message": "The scene cannot be drawn with these changes.", "refusals": refusals } )


def _apply_page( scenes, body, user, repos ):
    """
    Put the page's unsaved state into a copy of the scene file.

    Requires:
        - scenes is the run's scene file, body a SubmitIn and user the admin's login

    Ensures:
        - returns the edited data; nothing is written

    Raises:
        - HTTPException 422 words_refused with refusals, or 409 changed
    """
    try:
        return editing.apply_submission( scenes, [ scene.model_dump() for scene in body.scenes ], body.dropped, user[ "email" ], repos, narrator_of( scenes ),
                                         body.title_card.model_dump() if body.title_card else None )
    except editing.EditsRefused as refused:
        message = "Some changes could not be saved. The reason is beside each one; nothing was changed."
        raise HTTPException( status_code=422, detail={ "code": "words_refused", "message": message, "refusals": refused.refusals } )
    except ValueError as error:
        raise _refuse( 409, "changed", str( error ) )


@router.post(
    "/relisten",
    summary     = "Narrate a run again with new pauses, buying nothing",
    description = "Saves changed pauses and queues the narration job again with saved speech only. It refuses when any sentence "
                  "would have to be bought. Auth: Bearer JWT of an admin."
)
def relisten_explainer(
    found: Annotated[ tuple, Depends( explainer_run ) ],
    body: RelistenIn,
    user: Annotated[ Dict, Depends( require_admin ) ],
    flow = Depends( get_ask_flow ),
):
    """
    Queue the narration of a narrated run again, after a change of pause.

    Requires:
        - explainer_run has refused a non-admin and every bad id, before the body is read

    Ensures:
        - returns { job_id, status, queue_position } for a queued job that cannot buy speech
        - the pauses are saved in the run's scene copy before the job is queued; the run's times are cleared
        - 409 busy, changed as Submit gives them; 409 not_narratable for a run not narrated yet or not narratable now;
          409 nothing_to_send when the pauses are the saved ones and the video is current; 409 would_buy when a sentence's
          speech is not saved; 422 words_refused for a pause the scene file refuses; 403 refused
        - every refusal above changes no file
        - 502 queue_failed when the queue does not take the job: the pauses stay saved and the run says it failed
    """
    directory, run, scenes, repos = found
    holder = folders.claim_holder( directory )
    if holder is not None: raise busy_refusal( holder, again="Re-listen" )
    if file_sha256( directory / runs.SCENES_NAME ) != body.scenes_sha256: raise _refuse( 409, "changed", editing.NOT_AS_SHOWN )
    if not ( directory / folders.NARRATED_NAME ).is_file(): raise _refuse( 409, "not_narratable", "This run has not been narrated yet, so press Narrate." )
    refusal = runs.narration_refusal( directory, run, repos )
    if refusal is not None: raise _refuse( 409, "not_narratable", refusal )
    try:
        edited = editing.apply_pauses( scenes, body.pauses, repos )
    except editing.EditsRefused as refused:
        message = "The pauses could not be saved; nothing was changed."
        raise HTTPException( status_code=422, detail={ "code": "words_refused", "message": message, "refusals": refused.refusals } )
    except ValueError as error:
        raise _refuse( 409, "changed", str( error ) )
    if edited == scenes and folders.is_narrated( directory ): raise _refuse( 409, "nothing_to_send", "No pause has changed since this video was narrated." )
    unsaved = narrating.unsaved_speech( edited )
    if unsaved: raise _refuse( 409, "would_buy", f"{unsaved} sentences have no saved speech, so nothing was changed. Press Narrate to buy them." )
    session_id = f"process-explainer-narrate-{run[ 'run_id' ]}"
    try:
        job = factory.create_agentic_job( NARRATE_COMMAND, { "folder": folders.relative_name( directory ), "explainer": run[ "run_id" ], "saved_only": True },
                                          user[ "uid" ], user[ "email" ], session_id )
    except factory.SubmitRefused as refused:
        raise _refuse( 403, "refused", str( refused ) )
    if not folders.claim_narration( directory, job.id_hash ): raise busy_refusal( folders.claim_holder( directory ) or "", again="Re-listen" )
    try:
        runs.save_words( directory, edited, job.id_hash, queued=False )   # the stage stays ready until the job starts
        runs.update_run( directory, stopped_because=None, **steps.queue_work( steps.RELISTEN ) )
    finally:
        folders.release_narration( directory, job.id_hash )
    result = flow.submit( job=job, user_id=user[ "uid" ], user_email=user[ "email" ], session_id=session_id, websocket_id=session_id, speak=False )
    if result.get( "status" ) != "waiting" or not result.get( "job_id" ):
        print( f"[explainers] relisten {run[ 'run_id' ]} not queued: {result.get( 'status' )!r} {result.get( 'error' )}" )
        runs.update_run( directory, stage=runs.FAILED, stopped_because="the new narration could not be queued", progress=None )
        raise _refuse( 502, "queue_failed", "The pauses were saved, but the narration could not be queued. Press Hear the new pause again." )
    return { "job_id": result[ "job_id" ], "status": result[ "status" ], "queue_position": result.get( "queue_position" ) }


@router.post(
    "/accept",
    summary     = "Accept one sentence the judge refused or could not check",
    description = "Records, under the signed-in admin's own name, that they accept one line exactly as the page showed it. "
                  "A false quote can never be accepted. Auth: Bearer JWT of an admin."
)
def accept_explainer_line(
    found: Annotated[ tuple, Depends( explainer_run ) ],
    body: AcceptIn,
    user: Annotated[ Dict, Depends( require_admin ) ],
):
    """
    Accept one line through checks.accept_line, in the caller's name.

    Ensures:
        - returns { scene, line, acceptance } with the acceptance as checks.json now holds it: { by, at, rests_on, fault }
        - the person is the login's email, never a value from the body
        - 409 not_accepted with accept_line's reason, as a sentence, when it refuses; nothing is written then
    """
    directory, _, _, repos = found
    try:
        saved = checking.accept_line( directory / runs.SCENES_NAME, repos, directory, body.scene, body.line, rests_on=body.rests_on,
                                      fault=body.fault, reason=body.reason, person=user[ "email" ] )
    except ( ValueError, ScriptError ) as error:
        reason = str( error )
        raise _refuse( 409, "not_accepted", f"{reason[ :1 ].upper()}{reason[ 1: ]}." )
    line = next( entry for entry in saved[ "lines" ] if ( entry[ "scene" ], entry[ "line" ] ) == ( body.scene, body.line ) )
    return { "scene": body.scene, "line": body.line, "acceptance": line[ "acceptance" ] }


@router.post(
    "/notes",
    summary     = "Send notes about the charts",
    description = "Saves one note per scene in the run's folder as notes.json. The skill's session reads them, changes the charts "
                  "and starts a new preview run that answers them. Sending notes ends this run's chance to be narrated. "
                  "Auth: Bearer JWT of an admin."
)
def send_chart_notes(
    found: Annotated[ tuple, Depends( explainer_run ) ],
    body: NotesIn,
    user: Annotated[ Dict, Depends( require_admin ) ],
):
    """
    Save the chart notes of one run.

    Requires:
        - explainer_run has refused a non-admin and every bad id, before the body is read

    Ensures:
        - returns { sent_at, notes, answered_by: None } as notes.json now holds it
        - 409 notes_refused with the reason when a note names a scene the run lacks, every note is empty, or a new run
          has already answered the earlier notes; nothing is written then
    """
    directory, _, scenes, _ = found
    names = [ scene[ "name" ] for scene in scenes[ "scenes" ] ]
    try:
        return chart_notes.save_notes( directory, names, { note.scene: note.text for note in body.notes } )
    except chart_notes.NotesRefused as refused:
        raise _refuse( 409, "notes_refused", str( refused ) )


@router.post(
    "/narrate",
    summary     = "Narrate a checked explainer preview",
    description = "Queues the narration job for this run. It buys speech, so it needs an admin's click, a run whose words passed "
                  "their checks as they stand now, and no notes sent. Auth: Bearer JWT of an admin."
)
def narrate_explainer(
    found: Annotated[ tuple, Depends( explainer_run ) ],
    user: Annotated[ Dict, Depends( require_admin ) ],
    flow = Depends( get_ask_flow ),
):
    """
    Queue the narration of one run.

    Requires:
        - explainer_run has refused a non-admin and every bad id, before anything else is read

    Ensures:
        - returns { job_id, status, queue_position } for the queued job
        - 409 busy, naming the holder, while another job holds the run; 409 not_narratable with the reason when the run may
          not be narrated now; 409 already_narrated when narrated.mp4 is current; 403 refused when the job cannot be built
        - this click approves the drawing, so a drawing of code gets its pins written before the job is queued
        - 409 not_pinned, with the reason, when the drawing cannot be pinned; nothing is queued
        - every refusal above buys nothing and changes no file
        - 502 queue_failed when the queue does not take the job
        - the job checks the run again under its own claim, so words changed between this click and its start buy nothing
    """
    directory, run, _, repos = found
    holder = folders.claim_holder( directory )
    if holder is not None: raise busy_refusal( holder, again="Narrate" )
    refusal = runs.narration_refusal( directory, run, repos )
    if refusal is not None: raise _refuse( 409, "not_narratable", refusal )
    if folders.is_narrated( directory ): raise _refuse( 409, "already_narrated", "This video is already narrated; no speech was bought." )
    session_id = f"process-explainer-narrate-{run[ 'run_id' ]}"
    try:
        job = factory.create_agentic_job( NARRATE_COMMAND, { "folder": folders.relative_name( directory ), "explainer": run[ "run_id" ] },
                                          user[ "uid" ], user[ "email" ], session_id )
    except factory.SubmitRefused as refused:
        raise _refuse( 403, "refused", str( refused ) )
    if not folders.claim_narration( directory, job.id_hash ): raise busy_refusal( folders.claim_holder( directory ) or "", again="Narrate" )
    try:
        runs.pin_approved( directory, repos )
        runs.update_run( directory, stopped_because=None, **steps.queue_work( steps.NARRATION ) )
    except ( ValueError, ScriptError ) as error:
        raise _refuse( 409, "not_pinned", f"The drawing could not be pinned, so nothing was narrated or bought. {error}" )
    finally:
        folders.release_narration( directory, job.id_hash )
    result = flow.submit( job=job, user_id=user[ "uid" ], user_email=user[ "email" ], session_id=session_id, websocket_id=session_id, speak=False )
    if result.get( "status" ) != "waiting" or not result.get( "job_id" ):
        print( f"[explainers] narrate {run[ 'run_id' ]} not queued: {result.get( 'status' )!r} {result.get( 'error' )}" )
        runs.update_run( directory, progress=None )
        raise _refuse( 502, "queue_failed", "The narration could not be queued. Nothing was bought; press Narrate again." )
    return { "job_id": result[ "job_id" ], "status": result[ "status" ], "queue_position": result.get( "queue_position" ) }
