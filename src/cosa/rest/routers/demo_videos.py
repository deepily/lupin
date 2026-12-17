"""
The demo video doors: where a video stands, and the Narrate click.

A video is named by its fix row's id, or by its own demo id when it shows a feature.

Reading is open to any caller with a login or an API key. Narrating buys text-to-speech, so it
takes an admin's login and nothing else.
"""

from typing import Annotated, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Path

from cosa.agents.demo_narration import gallery
from cosa.agents.demo_narration import video_folder as folders
from cosa.rest.routers.approved_jobs import _refuse
from cosa.rest.auth_middleware import require_admin
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers.v2_ask import get_ask_flow, vet_parent_id_hash

router = APIRouter( prefix="/api/demo-videos", tags=[ "demo-videos" ] )

COMMAND = "agent router go to demo narration"
VideoId = Annotated[ str, Path( pattern=f"^({folders.ROW_ID_RE.pattern}|{folders.DEMO_ID_RE.pattern})$", description="A full row id, or a feature demo's id" ) ]


@router.get(
    "",
    summary     = "Every demo video",
    description = "Lists each demo video on disk, newest first, with its release, folder name, narrated or silent "
                  "state and links. Auth: X-API-Key or Bearer JWT."
)
def demo_video_list( authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ] ):
    """
    List the demo videos from the files on disk.

    Ensures:
        - returns { videos } as gallery.list_videos gives them
    """
    return { "videos": gallery.list_videos() }


@router.get(
    "/{video_id}",
    summary     = "Where a demo video stands",
    description = "Says whether there is a recording and a narration, and links the silent and narrated videos. "
                  "Auth: X-API-Key or Bearer JWT."
)
def demo_video_status(
    video_id: VideoId,
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ],
):
    """
    Describe a demo video from the files on disk.

    Ensures:
        - returns what video_folder.describe_video returns; an id with no recording is found False, not a 404
    """
    return folders.describe_video( video_id )


@router.post(
    "/{video_id}/narrate",
    summary     = "Narrate a demo video",
    description = "An admin's click queues one narration job, which buys text-to-speech. Auth: Bearer JWT of an admin."
)
def narrate_demo_video(
    video_id: VideoId,
    user: Annotated[ Dict, Depends( require_admin ) ],
    flow = Depends( get_ask_flow ),
    parent_id_hash: Annotated[ Optional[ str ], Body( embed=True, description="id_hash of the monopolize job whose own request this is, "
                                                                               "so the queue does not hold the narration behind it" ) ] = None,
):
    """
    Check the folder and queue its narration.

    Requires:
        - the caller is a signed-in admin

    Ensures:
        - returns { job_id, status, queue_position } for the queued job
        - parent_id_hash reaches the job as vet_parent_id_hash returns it
        - 404 no_video when there is no recording; 409 no_narration, already_narrated or narrating
          when there is nothing to buy; 502 queue_failed when the queue refuses
        - every refusal has the body { detail: { code, message } }
    """
    state = folders.describe_video( video_id )
    if not state[ "found" ]:
        raise _refuse( 404, "no_video", "There is no recorded demo video here." )
    if not state[ "has_narration" ]:
        raise _refuse( 409, "no_narration", "The recording has no narration.txt yet, so there is nothing to voice." )
    if state[ "narrated" ]:
        raise _refuse( 409, "already_narrated", "This video is already narrated; no speech was bought." )
    if state[ "narrating" ]:
        raise _refuse( 409, "narrating", "This video is being narrated now." )

    parent_id_hash, _ = vet_parent_id_hash( parent_id_hash, user, user[ "uid" ], user[ "email" ] )
    session_id = f"demo-narration-{folders.folder_name_of( video_id )}"
    result     = flow.submit(
        command        = COMMAND,
        args           = { "folder": state[ "folder" ], "row_id": None if folders.is_feature_demo( video_id ) else video_id },
        user_id        = user[ "uid" ],
        user_email     = user[ "email" ],
        session_id     = session_id,
        websocket_id   = session_id,
        speak          = False,
        parent_id_hash = parent_id_hash,
    )
    if result.get( "status" ) != "waiting" or not result.get( "job_id" ):
        print( f"[demo-videos] narrate {video_id} not queued: {result.get( 'status' )!r} {result.get( 'error' ) or result.get( 'route_reason' )}" )
        raise _refuse( 502, "queue_failed", "The job could not be queued. Nothing was started; press the button again." )
    return { "job_id": result[ "job_id" ], "status": result[ "status" ], "queue_position": result.get( "queue_position" ) }
