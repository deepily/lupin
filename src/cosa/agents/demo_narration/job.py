"""
The demo narration job: speech, captions and the join for one recorded demo video.

It runs in the agentic pool. It voices the folder's narration through the podcast voice code and
times the captions from that audio. It joins both onto the recording with the demo video composer.
It calls no language model. Speech is the one paid step, so only an admin's click queues this job.
"""

import asyncio
from datetime import datetime, timezone

from cosa.agents.agentic_job_base import AgenticJobBase
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.utils.agent_notification_dispatcher import set_dispatch_context
from cosa.config.configuration_manager import ConfigurationManager
from lupin_mcp.demo_video.compose import compose

ROW_ACTOR = "demo narration job"


def amend_row( row_id, note ):
    """
    Append a note to a task-store row.

    Requires:
        - row_id is a full row id; note is non-blank

    Raises:
        - ValueError when no row has that id
    """
    import uuid
    from cosa.rest.db.database import get_db
    from cosa.rest.db.repositories.task_repository import TaskRepository
    with get_db() as session:
        repo = TaskRepository( session )
        item = repo.get_by_id_for_update( uuid.UUID( row_id ) )
        if item is None:
            raise ValueError( f"no task row {row_id}" )
        repo.apply_amendment( item=item, note=note, actor=ROW_ACTOR, authority="standing", now=datetime.now( timezone.utc ) )


def confine_file( directory, name ):
    """
    Name a file of a demo video folder, refusing one that leads outside the folder.

    Requires:
        - directory is a resolved demo video folder

    Ensures:
        - returns directory / name, whether or not the file exists

    Raises:
        - ValueError when the name is a link whose target is outside the folder
    """
    path = directory / name
    if not path.resolve().is_relative_to( directory ):
        raise ValueError( f"{name} leads outside its demo video folder" )
    return path


def narration_limit():
    """
    The most characters of narration one job may voice.

    Ensures:
        - returns the INI key `demo narration max characters`, 5000 when it is not set
    """
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return config.get( "demo narration max characters", default=5000, return_type="int" )


class DemoNarrationJob( AgenticJobBase ):
    """
    Narrate one demo video folder and link the result on its row.

    Requires:
        - folder names a directory under io/demo-videos holding video.webm and narration.txt
        - user_id, user_email and session_id are the clicking admin's

    Ensures:
        - narrated.mp4 is written beside the video
        - speech is bought at most once while the folder's narration marker is held
    """

    JOB_TYPE   = "demo_narration"
    JOB_PREFIX = "dn"

    def __init__( self, folder, user_id, user_email, session_id, row_id=None, compose_fn=None, amend_fn=None,
                  debug=False, verbose=False ):
        """
        Build the job.

        Requires:
            - folder is relative to io/demo-videos; row_id is a full row id, or None for a video with no row
            - compose_fn and amend_fn are None, or stand-ins for compose and amend_row

        Ensures:
            - the job id has the "dn" prefix
            - cost_summary is None, so a queue listing can serialize the job
        """
        super().__init__( user_id=user_id, user_email=user_email, session_id=session_id, debug=debug, verbose=verbose )
        self.folder       = folder
        self.row_id       = row_id
        self.compose_fn   = compose_fn
        self.amend_fn     = amend_fn
        self.cost_summary = None

    @property
    def last_question_asked( self ):
        """Display string for the queue listing."""
        return f"[Narrate demo video] {self.folder}"

    def do_all( self ):
        """
        Run the narration to completion.

        Ensures:
            - returns the sentence the queue stores
            - raises whatever _execute raises, after the state is marked failed
        """
        return self._run_execute( "DemoNarrationJob", self.folder, "Narration failed" )

    async def _notify( self, message, priority, abstract=None ):
        """Send one card for this job, under this job's sender and owner."""
        from cosa.agents.demo_narration import cosa_interface
        sender_id                  = f"{cosa_interface._dispatcher.build_sender_id()}#{self.base_id}"
        cosa_interface.SENDER_ID   = sender_id
        cosa_interface.TARGET_USER = self.user_email
        # Per-task identity, because the module globals are shared by every job in the pool.
        set_dispatch_context( sender_id=sender_id, target_user=self.user_email )
        await cosa_interface.notify_progress( message, priority=priority, abstract=abstract, job_id=self.id_hash )

    async def _execute( self ):
        """
        Voice, caption and join the folder's video.

        Ensures:
            - speaks nothing and returns a sentence saying why, when the job was cancelled, the narrated
              video is already current, or another narration of the folder is running
            - otherwise sends a start card, writes narrated.mp4, and sends a low-priority card with its link
            - amends the row with the link when row_id is set; a failed amend is said on the card and does
              not fail the job, because the video exists and its speech is paid for
            - releases the marker however the run ends

        Raises:
            - ValueError when the folder, its video or its narration is missing, or a file in it links outside
            - ValueError when the narration is longer than narration_limit(), after a high-priority card
            - ComposeError when a speech, stitch or ffmpeg step fails, after a high-priority card
        """
        directory = folders.resolve_folder( self.folder )
        names     = ( folders.VIDEO_NAME, folders.NARRATION, folders.TIMELINE, folders.NARRATED_NAME )
        video, narration, timeline, narrated = [ confine_file( directory, name ) for name in names ]
        for needed in ( video, narration ):
            if not needed.is_file():
                raise ValueError( f"{self.folder} has no {needed.name}" )

        if self._cancel_requested: return "Narration cancelled before any speech was bought."
        if folders.is_narrated( directory ): return f"{self.folder} is already narrated; no speech was bought."
        length, limit = len( narration.read_text( encoding="utf-8" ) ), narration_limit()
        if length > limit:
            refusal = f"{self.folder} has {length} characters of narration; the limit is {limit}, so no speech was bought."
            await self._notify( "The demo video narration is too long.", "high", abstract=refusal )
            raise ValueError( refusal )
        if not folders.claim_narration( directory ): return f"{self.folder} is already being narrated; no speech was bought."

        try:
            await self._notify( "Narrating the demo video.", "low" )
            options  = { "timeline_path": timeline } if timeline.is_file() else { }
            try:
                # compose runs its own event loop, so it needs a thread of its own.
                await asyncio.to_thread( self.compose_fn or compose, video, narration, narrated, **options )
            except Exception as failure:
                await self._notify( "The demo video narration failed.", "high", abstract=str( failure ) )
                raise
        finally:
            folders.release_narration( directory )

        link = folders.view_link( directory, folders.NARRATED_NAME, "Narrated video" )
        self.artifacts[ "video_path" ] = str( narrated )
        note = f"Narrated demo video: {link}"
        if self.row_id is not None:
            try:
                ( self.amend_fn or amend_row )( self.row_id, note )
            except Exception as failure:
                print( f"[demo-narration] {self.id_hash} could not amend row {self.row_id}: {failure!r}" )
                note = f"{note}\n\nThe link could not be written on row {self.row_id}: {failure}"
        await self._notify( "The narrated demo video is ready.", "low", abstract=note )
        return f"Narrated demo video written for {self.folder}."
