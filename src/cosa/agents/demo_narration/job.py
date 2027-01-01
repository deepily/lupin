"""
The demo narration job: speech, captions and the join for one recorded demo video.

It runs in the agentic pool. It voices the folder's narration through the podcast voice code and
times the captions from that audio. It joins both onto the recording with the demo video composer.
It calls no language model. Speech is the one paid step, so only an admin's click queues this job.
"""

import asyncio
from pathlib import Path

from cosa.agents.agentic_job_base import AgenticJobBase
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.utils.agent_notification_dispatcher import set_dispatch_context
from cosa.agents.shared.config_loader import required_non_negative_float, required_positive_int
from cosa.agents.shared.stale_server import describe_failure
from cosa.rest.v2.source_document import resolve_within_root
from lupin_mcp.demo_video.compose import compose

ROW_ACTOR = "demo narration job"


def amend_row( row_id, note, actor=ROW_ACTOR ):
    """
    Append a note to a task-store row.

    Requires:
        - row_id is a full row id; note is non-blank
        - actor names the job that writes, for the ticket's record

    Raises:
        - ValueError when no row has that id
    """
    from cosa.rest.db.repositories.task_repository import amend_in_own_session
    if not amend_in_own_session( row_id, note, actor ):
        raise ValueError( f"no task row {row_id}" )


TITLE_KEY   = "demo video title card seconds"
CLOSING_KEY = "demo video closing card seconds"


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
                  needs=None, spoken_fn=None, note_fn=None, ended_fn=None, debug=False, verbose=False ):
        """
        Build the job.

        Requires:
            - folder is relative to io/demo-videos; row_id is a full row id, or None for a video with no row
            - compose_fn and amend_fn are None, or stand-ins for compose and amend_row
            - needs is None, meaning video.webm and narration.txt, or the names of the files the folder must hold before
              the job starts; an explainer has no video.webm, so it names its scene file
            - spoken_fn is None, or takes the folder's path and returns the words that will be voiced, for the length limit
            - note_fn is None, or takes the folder's path and returns text for the finished card, or ""
            - ended_fn is None, or takes what ended the job, an exception or None, once the run is over

        Ensures:
            - the job id has the "dn" prefix
            - cost_summary is None, so a queue listing can serialize the job
        """
        super().__init__( user_id=user_id, user_email=user_email, session_id=session_id, debug=debug, verbose=verbose )
        self.folder       = folder
        self.row_id       = row_id
        self.compose_fn   = compose_fn
        self.amend_fn     = amend_fn
        self.needs        = folders.NEEDS if needs is None else tuple( needs )
        self.spoken_fn    = spoken_fn
        self.note_fn      = note_fn
        self.ended_fn     = ended_fn
        self.loop         = None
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

    async def _notify( self, message, priority, abstract=None, progress_group_id=None ):
        """
        Send one card for this job, under this job's sender and owner.

        Ensures:
            - cards that share a progress_group_id update one line in place; None adds no keyword
        """
        from cosa.agents.demo_narration import cosa_interface
        sender_id                  = f"{cosa_interface._dispatcher.build_sender_id()}#{self.base_id}"
        cosa_interface.SENDER_ID   = sender_id
        cosa_interface.TARGET_USER = self.user_email
        # Per-task identity, because the module globals are shared by every job in the pool.
        set_dispatch_context( sender_id=sender_id, target_user=self.user_email )
        grouped = {} if progress_group_id is None else { "progress_group_id": progress_group_id }
        await cosa_interface.notify_progress( message, priority=priority, abstract=abstract, job_id=self.id_hash, **grouped )

    async def _execute( self ):
        """
        Run the narration, then tell ended_fn how it ended.

        Ensures:
            - returns what _narrate returns, and raises what it raises
            - ended_fn, when given, is called once with None, or with the exception on its way out
        """
        failure = None
        try:
            return await self._narrate()
        except Exception as raised:
            failure = raised
            raise
        finally:
            if self.ended_fn is not None: self.ended_fn( failure )

    async def _narrate( self ):
        """
        Voice, caption and join the folder's video.

        Ensures:
            - speaks nothing and returns a sentence saying why, when the job was cancelled, the narrated
              video is already current, or another narration of the folder is running
            - otherwise sends a start card, writes narrated.mp4, and sends a low-priority card with its link
            - artifacts hold abstract (the note with the link) and, relative to io/, video_path and report_path
            - amends the row with the link when row_id is set; a failed amend is said on the card and does
              not fail the job, because the video exists and its speech is paid for
            - releases the marker however the run ends

        Raises:
            - ValueError when the folder, its video or its narration is missing, or a file in it links outside
            - ValueError when the narration is longer than `demo narration max characters`, after a high-priority card
            - ComposeError when a speech, stitch or ffmpeg step fails, after a high-priority card
        """
        directory = folders.resolve_folder( self.folder )
        names     = ( folders.VIDEO_NAME, folders.NARRATION, folders.TIMELINE, folders.NARRATED_NAME, folders.CARDS )
        wanted    = names + tuple( name for name in self.needs if name not in names )
        found     = [ resolve_within_root( str( directory ), name ) for name in wanted ]
        for _, error in found:
            if error is not None: raise ValueError( f"{self.folder}: {error}" )
        paths = { name: Path( path ) for name, ( path, _ ) in zip( wanted, found ) }
        video, narration, timeline, narrated, cards = [ paths[ name ] for name in names ]
        for name in self.needs:
            if not paths[ name ].is_file():
                raise ValueError( f"{self.folder} has no {name}" )
        self.loop = asyncio.get_running_loop()

        if self._cancel_requested: return "Narration cancelled before any speech was bought."
        spoken        = narration.read_text( encoding="utf-8" ) if self.spoken_fn is None else self.spoken_fn( directory )
        length, limit = len( spoken ), required_positive_int( "demo narration max characters" )
        if length > limit:
            refusal = f"{self.folder} has {length} characters of narration; the limit is {limit}, so no speech was bought."
            await self._notify( "The demo video narration is too long.", "high", abstract=refusal )
            raise ValueError( refusal )
        if not folders.claim_narration( directory, self.id_hash ): return f"{self.folder} is already being narrated; no speech was bought."

        try:
            # Checked under the claim, so a run that finished a moment ago is not bought twice.
            if folders.is_narrated( directory ):
                return f"{self.folder} is already narrated; no speech was bought."
            await self._notify( "Narrating the demo video.", "low" )
            options  = { "timeline_path": timeline } if timeline.is_file() else { }
            if cards.is_file():
                # Read now, so an INI edit needs no restart. A video already narrated is not built again for it.
                options.update( cards_path=cards, title_seconds=required_non_negative_float( TITLE_KEY ), closing_seconds=required_non_negative_float( CLOSING_KEY ) )
            try:
                # compose runs its own event loop, so it needs a thread of its own.
                await asyncio.to_thread( self.compose_fn or compose, video, narration, narrated, **options )
            except Exception as failure:
                await self._notify( "The demo video narration failed.", "high", abstract=describe_failure( failure ) )
                raise
        finally:
            folders.release_narration( directory, self.id_hash )

        link = folders.view_link( directory, folders.NARRATED_NAME, "Narrated video" )
        # Relative to io/, the form the done card's link and the io file door take.
        narrated_rel = f"{folders.DEMO_DIR.removeprefix( 'io/' )}/{folders.relative_name( directory )}/{folders.NARRATED_NAME}"
        self.artifacts[ "video_path" ]  = narrated_rel
        self.artifacts[ "report_path" ] = narrated_rel
        note = f"Narrated demo video: {link}"
        extra = "" if self.note_fn is None else self.note_fn( directory )
        if extra: note = f"{note}\n\n{extra}"
        if self.row_id is not None:
            try:
                ( self.amend_fn or amend_row )( self.row_id, note )
            except Exception as failure:
                print( f"[demo-narration] {self.id_hash} could not amend row {self.row_id}: {failure!r}" )
                note = f"{note}\n\nThe video is ready. Only its link on row {self.row_id} could not be written: {describe_failure( failure )}"
        # The queue reads this for the done card; the card sent below is only a progress message.
        self.artifacts[ "abstract" ] = note
        await self._notify( "The narrated demo video is ready.", "low", abstract=note )
        return f"Narrated demo video written for {self.folder}."
