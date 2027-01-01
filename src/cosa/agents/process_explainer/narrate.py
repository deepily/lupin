"""
The narrate run of a process explainer: the preview's chart again, with bought speech.

It is the demo narration job, given an explainer's folder, a function that voices and joins, and the words to measure.
The job takes the folder's claim and keeps the length limit. This module checks the folder again under that claim, so
nothing is bought for words that changed since the click. It voices the scene file's words, draws and joins. It renews
the claim after the checks, after each sentence, after the drawing and after the joining.
"""

import asyncio
import uuid

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.podcast_generator.state import ScriptSegment
from cosa.agents.podcast_generator.tts_client import PodcastTTSClient
from cosa.agents.process_explainer import progress as steps
from cosa.agents.process_explainer import run_folder as runs
from cosa.agents.process_explainer.job import ClaimLost
from cosa.agents.process_explainer.scenes import load_scenes
from cosa.agents.process_explainer.opening import read_opening
from cosa.agents.process_explainer.video import list_sentences, make_video, plan_words
from cosa.agents.process_explainer.voices import NoBuyClient, SavedVoice
from cosa.utils.atomic_json import load_json_dict
from lupin_mcp.demo_video.demo_script import ScriptError

COPY_BACK_COMMAND = "python -m cosa.agents.process_explainer.host_command copy-back {run_id}"
LOST_WORDS        = "Another run took over the folder, so this narration stopped before it bought more speech."


class _CountingVoice:
    """A voice that counts the sentences it served from saved clips and the ones it bought."""

    def __init__( self, voice ):
        """Wrap a SavedVoice, or a stand-in with its generate_segment_audio and unconfirmed."""
        self.voice  = voice
        self.saved  = 0
        self.bought = 0

    @property
    def unconfirmed( self ):
        """The indexes the wrapped voice has not seen completed."""
        return self.voice.unconfirmed

    async def generate_segment_audio( self, segment, index, language="en" ):
        """Return the wrapped voice's result, counting it as saved when it cost no characters."""
        result = await self.voice.generate_segment_audio( segment, index, language )
        if result.success:
            if result.character_count == 0: self.saved += 1
            else:                           self.bought += 1
        return result


def spoken_text( directory, repos=None ):
    """
    The words a narrate run would voice, as narration.txt would hold them.

    Requires:
        - directory is a run folder holding the scene copy

    Ensures:
        - returns the sentences joined by blank lines, as make_video writes narration.txt
        - reads the scene copy, never narration.txt, so a hand-edited narration.txt changes nothing

    Raises:
        - ValueError when the scene copy does not pass load_scenes
    """
    try:
        scenes = load_scenes( directory / runs.SCENES_NAME, runs.served_repos() if repos is None else repos )
    except ScriptError as error:
        raise ValueError( f"The scene file cannot be used: {error}" ) from error
    said = ( read_opening( scenes ) or { "lines": [] } )[ "lines" ]
    return "\n\n".join( [ line[ "text" ] for line in said ] + list_sentences( scenes ) ) + "\n"


def unsaved_speech( scenes, voice=None ):
    """
    Count the sentences a narrate run would have to buy.

    Requires:
        - scenes is a scene file's data, as load_scenes returns it
        - voice is None for a SavedVoice that cannot buy, or a stand-in with its has_saved

    Ensures:
        - returns how many of the sentences make_video would voice have no saved clip; nothing is bought

    Raises:
        - as plan_words raises it
    """
    held  = voice if voice is not None else SavedVoice( NoBuyClient( PodcastTTSClient() ) )
    words = plan_words( scenes )
    return sum( not held.has_saved( ScriptSegment( speaker=speaker, role="expert", text=text ) )   # the segment compose() voices
                for text, speaker in zip( words[ "sentences" ], words[ "speakers" ], strict=True ) )


def can_relisten( directory, run, scenes, repos ):
    """
    Say whether a narrated run can be narrated again for a change of pause, buying nothing.

    Requires:
        - directory, run and scenes are a run's folder, run.json and scene copy; repos is as narration_refusal takes it

    Ensures:
        - True when the folder holds a narrated video, current or not, the run may be narrated, and every sentence's speech is saved
    """
    if not ( directory / folders.NARRATED_NAME ).is_file() or runs.narration_refusal( directory, run, repos ) is not None: return False
    return unsaved_speech( scenes ) == 0


def copy_back_note( directory ):
    """
    Say on the finished card that the changed scene file is not in git, and how to copy it.

    Requires:
        - directory is a run folder

    Ensures:
        - returns "" when the viewer changed neither words nor pins, or they were copied back since
        - otherwise returns a sentence naming the run and the command that copies the scene file back
    """
    run = load_json_dict( directory / runs.RUN_NAME, default=None )
    if run is None or not runs.words_not_copied_back( directory, run ): return ""
    return ( "The viewer changed the scene file (words or pins), and it is not in git yet. Copy it back beside the explainer with: "
             f"{COPY_BACK_COMMAND.format( run_id=run[ 'run_id' ] )}" )


def note_job_ended( directory, failure ):
    """
    Clear the waiting step of a narration job that ended before it voiced anything.

    Requires:
        - directory is the run's folder, and failure is what ended the job, or None

    Ensures:
        - a run.json still saying waiting loses its progress, and gains stopped_because when there is a failure
        - nothing is written while a job holds the folder, or when the narration itself already recorded a step
    """
    run = load_json_dict( directory / runs.RUN_NAME, default=None )
    if run is None or folders.is_narrating( directory ): return
    if ( run.get( "progress" ) or {} ).get( "step" ) != steps.WAITING: return
    because = {} if failure is None else { "stopped_because": f"the narration failed: {failure}" }
    runs.update_run( directory, progress=None, **because )


def make_compose( job, directory, voice=None, make=None, repos=None, saved_only=False ):
    """
    Build the compose function that an explainer's narration job runs.

    Requires:
        - job is the DemoNarrationJob that holds the folder's claim by the time the function runs
        - directory is the run's folder; voice is None for a SavedVoice over the paid client, or a stand-in
        - saved_only is True for a change of pause: the default voice then cannot buy, and the stage reads relistening
        - make is None for make_video, read when the function runs, or a stand-in; repos is None for the served repos

    Ensures:
        - the function checks the run again, buying nothing when it may not be narrated now
        - it records itself in run.json as the run's job while it works, and restores the stage ready at the end
        - a run with no narrator in run.json is narrated, and the card says it was not recorded
        - a finished video's own sentence times go to run.json as narrated_times and narrated_title_seconds
        - the claim is renewed after the checks, after each sentence, after the drawing and after the joining
        - a run whose claim another took stops before the next sentence, notes that in run.json and leaves the other claim
        - each step is also written to run.json's progress in the card's words, and cleared when the function ends
        - progress goes on the job's card at low priority; the voicing lines share one progress group and the drawing's lines another, so each updates one line in place
        - the drawing's line carries a percentage

    Raises (from the function):
        - ValueError when the run may not be narrated now, or its scene file does not pass
        - ClaimLost when the folder's claim is no longer the job's
        - RuntimeError when the narration was cancelled
    """
    def compose_explainer( video, narration, narrated, **options ):
        """Check, voice, draw and join under the job's claim; the arguments are the demo job's."""
        served = runs.served_repos() if repos is None else repos
        owner  = job.id_hash

        voicing = f"pg-{uuid.uuid4().hex[ :8 ]}"
        drawing = f"pg-{uuid.uuid4().hex[ :8 ]}"

        kind = steps.RELISTEN if saved_only else steps.NARRATION

        def record( step, message, n=None, of=None ):
            runs.update_run( directory, progress=steps.describe_step( kind, step, message, n, of ) )

        def tell( message, group=None ):
            asyncio.run_coroutine_threadsafe( job._notify( message, "low", progress_group_id=group ), job.loop ).result()

        def hold():
            if folders.renew_narration( directory, owner ): return
            runs.record_claim_lost( directory, owner, LOST_WORDS )
            raise ClaimLost( LOST_WORDS )

        run = load_json_dict( directory / runs.RUN_NAME, default=None )
        if run is None: raise ValueError( runs.NOT_A_RUN )
        try:
            scenes = load_scenes( directory / runs.SCENES_NAME, served )
        except ScriptError as error:
            raise ValueError( f"The scene file cannot be used: {error}" ) from error
        refusal = runs.narration_refusal( directory, run, served )
        if refusal is not None: raise ValueError( refusal )
        hold()
        if run.get( "narrator" ) is None: tell( runs.NARRATOR_NOT_RECORDED )
        runs.update_run( directory, job_id=owner, stage=runs.RELISTENING if saved_only else runs.NARRATING, stopped_because=None, claim_lost=None )
        client   = NoBuyClient( PodcastTTSClient() ) if saved_only and voice is None else None
        counting = _CountingVoice( voice if voice is not None else SavedVoice( client or PodcastTTSClient() ) )
        record( steps.SPEECH, "Making the speech." )

        def on_voiced( sentence, count ):
            hold()
            message = f"Voiced sentence {sentence} of {count}; {counting.saved} came from saved clips."
            record( steps.SPEECH, message, sentence, count )
            tell( message, voicing )

        def on_progress( done, scene_count, frame, frames ):
            hold()
            message = f"{done} of {scene_count} scenes drawn, {round( 100 * frame / frames )} percent." + ( " The joining follows." if done == scene_count else "" )
            record( steps.DRAWING, message, done, scene_count )
            tell( message, drawing )

        def on_joining():
            hold()
            record( steps.JOINING, steps.JOINING_WORDS )

        def should_stop():
            if job._cancel_requested: return True
            hold()
            return False

        try:
            made = ( make or make_video )( scenes, counting, narrated, on_voiced, on_progress, should_stop, on_joining=on_joining )
            if made is None: raise RuntimeError( "The narration was cancelled. Speech already bought is saved, so a new run buys nothing for it." )
        except ClaimLost:
            raise
        except BaseException as failure:
            if folders.renew_narration( directory, owner ): runs.update_run( directory, stage=runs.READY, progress=None, stopped_because=f"the narration failed: {failure}" )
            raise
        # The narrated video is timed to the bought speech, so its sentences start at other moments than the preview's.
        runs.update_run( directory, stage=runs.READY, progress=None, stopped_because=None, narrated_times=made[ "times" ], narrated_title_seconds=made[ "title_seconds" ] )
        return made

    return compose_explainer
