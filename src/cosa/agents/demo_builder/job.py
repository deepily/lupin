"""
The demo builder job: a brief becomes a clarification card, scenes and a demo script.

It runs in the agentic pool on bounded Claude Code with read-only tools. It reads the feature, sends one
clarification card, and saves the kept facets as scenes.json in the demo's own folder. It sends a second
card only when Rick wrote something new into the first. It then tries each scene in the live app (see explore) and
saves the steps that worked, the talk track and the stills beside it. It records no finished video and buys no speech.
"""

from cosa.agents.agentic_job_base import AgenticJobBase
from cosa.agents.demo_builder import card as cards
from cosa.agents.demo_builder import cosa_interface
from cosa.agents.demo_builder import explore
from cosa.agents.demo_builder import folder as demo_folders
from cosa.agents.demo_builder import scenes
from cosa.agents.demo_builder.brief import carry_kept, understand
from cosa.agents.demo_builder.config import load_config
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
from cosa.agents.utils.agent_notification_dispatcher import take_last_ask_answer_source

CANCELLED = "Demo builder cancelled; nothing was saved."


class DemoBuilderJob( AgenticJobBase ):
    """
    Turn a brief into a clarification card, then a scene list, then a demo script.

    Requires:
        - brief is the plain-language brief, spoken or typed
        - user_id, user_email and session_id are the submitting admin's

    Ensures:
        - scenes.json is written in a new folder under io/demo-videos/<release>/
        - script.json, narration.txt, cards.json, exploration.json and stills/ are written beside it once the scenes replay
        - a run that fails or is cancelled before its answers are in makes no folder; after that the scene list is kept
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
            - client is a stand-in with call_with_json_output, or None to build the bounded Claude Code client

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

    def _make_client( self, config ):
        """The stand-in client, or the bounded Claude Code one."""
        if self.client is not None: return self.client
        from cosa.agents.demo_builder.client import DemoBuilderClient
        return DemoBuilderClient( config, debug=self.debug, verbose=self.verbose )

    async def _execute( self ):
        """
        Send the card, save the scene list, then try the scenes out and save the script.

        Ensures:
            - refuses a bad brief, release or card setting before any model call
            - sends one card per round: the first always, a later one only when the answers added something and a round remains
            - what was kept in one round is offered again in the next, even when the model leaves it out
            - writes scenes.json from the last round's kept facets and extras, in a folder made only then
            - then writes the demo script, talk track and stills, as explore.build_script does
            - artifacts hold abstract (the note with the links), and scenes_path and script_path, relative to io/
            - returns a sentence naming the demo, its scene count, its estimated length and how many scenes were left out
            - a cancel is seen before the first model call, after every model call and card, and before every scene; the sentence says what was saved

        Raises:
            - ValueError for a bad brief, release or setting, or when nothing was kept and no round remains
            - PermissionError when the card was answered by anyone but the operator
            - VoiceGateTimeoutError when nobody answers the card
            - RuntimeError when the card's answers cannot be read
            - explore.ExploreError when no scene could be shown; scenes.json stays
        """
        config = self.config or load_config()
        brief  = str( self.brief or "" ).strip()
        if not brief: raise ValueError( "the brief is blank" )
        if len( brief ) > config.max_brief_characters:
            raise ValueError( f"the brief has {len( brief )} characters; the limit is {config.max_brief_characters}" )
        release = demo_folders.checked_release( self.release )
        config.audience_list()
        config.length_list()
        if self._cancel_requested: return CANCELLED

        self._set_chain_identity( cosa_interface )
        client = self._make_client( config )
        await cosa_interface.notify_progress( "Reading the feature for the demo.", priority="low", job_id=self.id_hash )

        previous, kept, added, length = None, [ ], "", None
        round_number = 0
        while True:
            round_number += 1
            understanding = await understand( client, brief, config, previous, kept, added )
            if self._cancel_requested: return CANCELLED
            if previous is not None: understanding = carry_kept( understanding, previous, kept )
            questions, abstract = cards.build_card( understanding, config, round_number, kept, added, length )
            try:
                response = await cosa_interface.present_choices(
                    questions, timeout=config.card_timeout_seconds, abstract=abstract, job_id=self.id_hash, priority="high"
                )
            except VoiceGateTimeoutError:
                if self._cancel_requested: return CANCELLED
                raise
            source = take_last_ask_answer_source()
            if self._cancel_requested: return CANCELLED
            if source in ( "default", "not_operator" ): raise PermissionError( f"the card was not answered by the operator ({source})" )
            answers = cards.read_answers( response[ "answers" ], understanding, config )
            previous, kept, added, length = understanding, answers.kept_facets + answers.kept_extras, answers.added, answers.length_secs
            if not answers.added_something or round_number >= config.max_card_rounds: break
        if not kept: raise ValueError( "nothing was kept, so there is no scene to build" )

        directory  = demo_folders.make_demo_folder( release )
        demo_id    = directory.name
        scene_list = scenes.build_scene_list( demo_id, brief, understanding, answers, round_number )
        path       = scenes.write_scene_list( directory, scene_list )
        relative   = f"demo-videos/{folders.relative_name( directory )}"
        note       = f"Scene list for {demo_id}: {folders.view_link( directory, scenes.SCENES_NAME, 'scenes.json' )}\n\nFor {answers.audience}, {cards.length_label( answers.length_secs )}."
        if added: note += f"\n\nNot acted on: {added}"
        self.artifacts[ "scenes_path" ] = f"{relative}/{path.name}"
        self.artifacts[ "abstract" ]    = note
        await cosa_interface.notify_progress( f"The demo scene list is ready, {len( scene_list[ 'scenes' ] )} scenes. Trying them out now.", priority="low", abstract=note, job_id=self.id_hash )

        summary = await explore.build_script( client, scene_list, directory, self.user_id, config, lambda: self._cancel_requested )
        if summary is None: return f"Demo builder cancelled; only the scene list of {demo_id} was saved."
        left_out = f", {len( summary[ 'dropped' ] )} left out" if summary[ "dropped" ] else ""
        outcome  = f"Demo {demo_id} has a script of {len( summary[ 'scenes' ] )} scenes{left_out}, about {cards.length_label( round( summary[ 'estimated_seconds' ] ) )} long."
        links    = ", ".join( folders.view_link( directory, name, name ) for name in ( explore.SCRIPT_NAME, folders.NARRATION, explore.EXPLORATION_NAME ) )
        note    += f"\n\n{outcome} {links}"
        for entry in summary[ "dropped" ]: note += f"\n\n- Left out: {entry[ 'name' ]}. Why: {entry[ 'reason' ]}."
        for entry in summary[ "refused" ]: note += f"\n\n- Refused step in {entry[ 'scene' ]}: {entry[ 'step' ]}. Why: {entry[ 'reason' ]}."
        self.artifacts[ "script_path" ] = f"{relative}/{explore.SCRIPT_NAME}"
        self.artifacts[ "abstract" ]    = note
        await cosa_interface.notify_progress( "The demo script is ready.", priority="low", abstract=note, job_id=self.id_hash )
        return outcome
