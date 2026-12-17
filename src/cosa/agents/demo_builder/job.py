"""
The demo builder job, first half: a brief becomes a clarification card and a scene list.

It runs in the agentic pool on bounded Claude Code with read-only tools. It reads the feature, sends one
clarification card, and saves the kept facets as scenes.json in the demo's own folder. It sends a second
card only when Rick wrote something new into the first. It records no video and buys no speech.
"""

from cosa.agents.agentic_job_base import AgenticJobBase
from cosa.agents.demo_builder import card as cards
from cosa.agents.demo_builder import folder as demo_folders
from cosa.agents.demo_builder import scenes
from cosa.agents.demo_builder.brief import understand
from cosa.agents.demo_builder.config import load_config
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.utils.agent_notification_dispatcher import set_dispatch_context


class DemoBuilderJob( AgenticJobBase ):
    """
    Turn a brief into a clarification card, then a scene list.

    Requires:
        - brief is the plain-language brief, spoken or typed
        - user_id, user_email and session_id are the submitting admin's

    Ensures:
        - scenes.json is written in a new folder under io/demo-videos/<release>/
        - the job never asks more than `demo builder max card rounds` cards
    """

    JOB_TYPE   = "demo_builder"
    JOB_PREFIX = "db"

    def __init__( self, brief, user_id, user_email, session_id, release=None, config=None, client=None,
                  debug=False, verbose=False ):
        """
        Build the job.

        Requires:
            - release is a `demo video release` folder name, or None to read it from the INI when the job runs
            - config is a DemoBuilderConfig, or None to read it when the job runs
            - client is a stand-in with ask_json, or None to build the bounded Claude Code client

        Ensures:
            - the job id has the "db" prefix
            - cost_summary is None, so a queue listing can serialize the job
        """
        super().__init__( user_id=user_id, user_email=user_email, session_id=session_id, debug=debug, verbose=verbose )
        self.brief        = brief
        self.release      = release
        self.config       = config
        self.client       = client
        self.cost_summary = None

    @property
    def last_question_asked( self ):
        """Display string for the queue listing."""
        return f"[Demo builder] {str( self.brief )[ :80 ]}"

    def do_all( self ):
        """
        Run the job to completion.

        Ensures:
            - returns the sentence the queue stores
            - raises whatever _execute raises, after the state is marked failed
        """
        return self._run_execute( "DemoBuilderJob", str( self.brief )[ :80 ], "Demo builder failed" )

    def _identify( self ):
        """Point the module's identity at this job and return the interface module."""
        from cosa.agents.demo_builder import cosa_interface
        sender_id                  = f"{cosa_interface._dispatcher.build_sender_id()}#{self.base_id}"
        cosa_interface.SENDER_ID   = sender_id
        cosa_interface.TARGET_USER = self.user_email
        # Per-task identity, because the module globals are shared by every job in the pool.
        set_dispatch_context( sender_id=sender_id, target_user=self.user_email )
        return cosa_interface

    def _make_client( self, config ):
        """The stand-in client, or the bounded Claude Code one."""
        if self.client is not None: return self.client
        from cosa.agents.demo_builder.client import DemoBuilderClient
        return DemoBuilderClient( config, debug=self.debug, verbose=self.verbose )

    async def _execute( self ):
        """
        Send the card, read the answers and save the scene list.

        Ensures:
            - refuses a blank or over-long brief before any model call
            - sends one card per round: the first always, a later one only when the answers added something and a round remains
            - writes scenes.json from the last round's kept facets and extras
            - artifacts hold abstract (the note with the link) and scenes_path, relative to io/
            - returns a sentence naming the demo and its scene count; a cancel before the first call returns a sentence saying nothing was built

        Raises:
            - ValueError for a blank or over-long brief, or when nothing was kept or the length is not one offered
            - VoiceGateTimeoutError when nobody answers the card
        """
        config = self.config or load_config()
        brief  = str( self.brief or "" ).strip()
        if not brief: raise ValueError( "the brief is blank" )
        if len( brief ) > config.max_brief_characters:
            raise ValueError( f"the brief has {len( brief )} characters; the limit is {config.max_brief_characters}" )
        if self._cancel_requested: return "Demo builder cancelled before any model call."

        interface = self._identify()
        client    = self._make_client( config )
        directory = demo_folders.make_demo_folder( self.release or demo_folders.configured_release() )
        demo_id   = directory.name
        await interface.notify_progress( "Reading the feature for the demo.", priority="low", job_id=self.id_hash )

        previous, kept, added = None, None, None
        round_number = 0
        while True:
            round_number += 1
            understanding = await understand( client, brief, config, previous, kept, added )
            questions, abstract = cards.build_card( understanding, config, round_number )
            response = await interface.present_choices(
                questions, timeout=config.card_timeout_seconds, abstract=abstract, job_id=self.id_hash, priority="high"
            )
            answers = cards.read_answers( response[ "answers" ], understanding, config )
            if not answers.added_something or round_number >= config.max_card_rounds: break
            previous, kept, added = understanding, answers.kept_facets + answers.kept_extras, answers.added

        scene_list = scenes.build_scene_list( demo_id, brief, understanding, answers, round_number )
        path       = scenes.write_scene_list( directory, scene_list )
        relative   = f"demo-videos/{folders.relative_name( directory )}/{scenes.SCENES_NAME}"
        note       = f"Scene list for {demo_id}: {folders.view_link( directory, scenes.SCENES_NAME, 'scenes.json' )}"
        self.artifacts[ "scenes_path" ] = relative
        self.artifacts[ "abstract" ]    = note
        await interface.notify_progress( f"The demo scene list is ready, {len( scene_list[ 'scenes' ] )} scenes.", priority="low", abstract=note, job_id=self.id_hash )
        return f"Demo {demo_id} has {len( scene_list[ 'scenes' ] )} scenes, saved in {path.name}."
