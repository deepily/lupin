"""
A process explainer's preview run: a scene file becomes a checked, silent preview video.

It runs in the agentic pool. It copies the scene file into a new run folder and claims the folder in its own name. It
checks the quotes and has the narration judged, then draws the chart to a silent voice and joins the preview. It buys no
speech. The finished card links the viewer page, where a person reads the lines and their verdicts.
"""

import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from cosa.agents.agentic_job_base import AgenticJobBase
from cosa.agents.demo_builder.explore import spoken_seconds
from cosa.agents.demo_builder.folder import checked_release, make_demo_folder
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.demo_narration.job import CLOSING_KEY, TITLE_KEY
from cosa.agents.podcast_generator.state import strip_prosody_markers
from cosa.agents.process_explainer import architecture_check
from cosa.agents.process_explainer import checks as checking
from cosa.agents.process_explainer import cosa_interface
from cosa.agents.process_explainer import notes
from cosa.agents.process_explainer import progress as steps
from cosa.agents.process_explainer import run_folder as runs
from cosa.agents.process_explainer.draw import draw
from cosa.agents.process_explainer.mermaid import write_mermaid
from cosa.agents.process_explainer.opening import read_opening
from cosa.agents.process_explainer.record import write_stills
from cosa.agents.process_explainer.scenes import load_scenes
from cosa.agents.process_explainer.timing import times_for
from cosa.agents.process_explainer.video import PREVIEW_NAME, make_video
from cosa.agents.process_explainer.voices import PacingVoice, narrator_of, words_per_minute_of
from cosa.agents.shared.config_loader import required_non_negative_float
from cosa.agents.shared.stale_server import describe_failure
from cosa.orchestration.agy.runtime import KNOWN_AGY_VERSIONS
from lupin_mcp.demo_video.demo_script import ScriptError

PROGRESS_SECONDS = 20     # the least time between two progress cards from inside a long step
STILLS_NAME      = "stills"   # the folder inside a run folder that holds the stills the judge was given
STILL_LEAD       = 0.2    # a still is taken this long before its scene ends, when every light has come up
VIEW_PAGE        = "/app/explainers/preview?id={run_id}"
STEP_WORDS       = { checking.STEP_JUDGE: "Asking the judge about the narration.", checking.STEP_RETRY: "The judge was busy; asking again shortly." }


class _Cancelled( Exception ):
    """A cancel was asked for during the checks."""


class ClaimLost( RuntimeError ):
    """Another run holds the folder now, so this run stopped where it was."""


def draw_stills( data, folder, config_mgr=None ):
    """
    Draw one PNG still of each scene, at the times the preview's own voice gives its lines.

    Requires:
        - data is a scene file's data, as load_scenes returns it; folder exists
        - the caller runs it in a thread with no running event loop, as write_stills

    Ensures:
        - returns the paths scene-1.png, scene-2.png and so on, one per scene, taken STILL_LEAD seconds before the scene ends
        - every line is timed at the narrator's rate with no silence, whoever speaks it: a speaker's own rate would move a
          travelling dot, so that only switching a speaker would change a still and send every line back to the judge

    Raises:
        - ScriptError as draw raises it; ComposeError as write_stills raises it
    """
    rate      = words_per_minute_of( narrator_of( data, config_mgr ), config_mgr )
    durations = [ spoken_seconds( strip_prosody_markers( line[ "text" ] ), rate ) for scene in data[ "scenes" ] for line in scene[ "lines" ] ]
    return write_stills( data, times_for( data, durations ), folder, STILL_LEAD )


def check_with_stills( scene_path, repos, folder, stills_folder, check, on_stills=None, **options ):
    """
    Draw the stills, check the scene file with them, then check a drawing of code or settings.

    Requires:
        - scene_path names the scene file and repos is as load_scenes takes it
        - folder is the checks' folder and stills_folder is an existing folder for the stills
        - check is called as checks.check_explainer is, and takes options as further keywords

    Ensures:
        - on_stills, when given, gets the stills' paths before the check starts
        - returns the architecture check's result when the drawing has one, else the check's

    Raises:
        - ChecksFailed when either check stops
        - ScriptError, ComposeError or ValueError when the scene file or a still cannot be used
    """
    stills = [ str( path ) for path in draw_stills( load_scenes( scene_path, repos ), stills_folder ) ]
    if on_stills is not None: on_stills( stills )
    result = check( scene_path, repos, str( folder ), stills=stills, **options )
    return architecture_check.check_architecture( scene_path, repos, str( folder ) ) or result


def page_link( run_id ):
    """The markdown link to a run's viewer page."""
    return f"[Open the preview]({VIEW_PAGE.format( run_id=run_id )})"


def _stand_in_judge( count ):
    """
    A stand-in for subprocess.run that answers like agy, passing every one of count lines.

    Ensures:
        - asked for its version, it gives the newest version agy is known by
        - asked anything else, it gives a successful result whose answer rules every line "ok"
    """
    def run( argv, **options ):
        if argv[ 1: ] == [ "--version" ]: return subprocess.CompletedProcess( argv, 0, KNOWN_AGY_VERSIONS[ -1 ] + "\n", "" )
        answer = { "lines": [ { "id": number, "verdict": "ok", "reason": "a dry run's stand-in judge passes every line" } for number in range( 1, count + 1 ) ] }
        result = { "conversation_id": "dry-run", "status": "SUCCESS", "response": json.dumps( answer ), "duration_seconds": 0, "num_turns": 1, "usage": {} }
        stdout = '{"event":"init","init":{"permission_mode":"strict"}}\n' + json.dumps( { "event": "result", "result": result } ) + "\n"
        return subprocess.CompletedProcess( argv, 0, stdout, "" )
    return run


class ProcessExplainerJob( AgenticJobBase ):
    """
    Check a scene file and draw its silent preview in a run folder of its own.

    Requires:
        - scene_path is a readable scene file: the request card's copy, or a file in a served repo
        - source is that scene file's `<repo>/<path>` in its repo, which the run records for the copy back
        - user_id, user_email and session_id are an admin's

    Ensures:
        - a new folder under io/demo-videos/<release>/ holds the scene copy, run.json, checks.json and, once drawn,
          preview.mp4 with drawn.mp4, narration.txt, cards.json, title.txt and a still and Mermaid text per scene
        - it never holds video.webm, so the ordinary Narrate door finds no recording there
        - the folder is claimed in this job's id while the run works, and released however the run ends
    """

    JOB_TYPE   = "process_explainer"
    JOB_PREFIX = "px"

    def __init__( self, scene_path, source, user_id, user_email, session_id, answers=None, dry_run=False, release=None,
                  check_fn=None, video_fn=None, redraw=None, claim=None, debug=False, verbose=False ):
        """
        Build the job.

        Requires:
            - answers is the id of the run whose notes this one answers, or None
            - dry_run True checks the quotes, has a stand-in judge pass every line and draws nothing
            - release is a `demo video release` folder name, or None to read it from the INI when the job runs
            - check_fn and video_fn are None, or stand-ins for check_explainer and make_video
            - redraw is None for a new run, or the id of the run whose folder this job checks and draws again; the
              viewer's Redraw saved its words and holds its claim in claim's name before the job was queued
            - claim is None, or the owner's id written in the folder's claim marker; None means the job's own id

        Ensures:
            - the job id has the "px" prefix
            - cost_summary is None, so a queue listing can serialize the job
        """
        super().__init__( user_id=user_id, user_email=user_email, session_id=session_id, debug=debug, verbose=verbose )
        self.scene_path   = scene_path
        self.source       = source
        self.answers      = answers
        self.dry_run      = dry_run
        self.release      = release
        self.check_fn     = check_fn or checking.check_explainer
        self.video_fn     = video_fn or make_video
        self.redraw       = redraw
        self.claim        = claim
        self.cost_summary = None
        self._directory   = None
        self._loop        = None
        self._told_at     = 0.0
        self._early       = False
        self._drawing     = False
        self._writing     = threading.Lock()   # the checks and the drawing report from two threads

    @property
    def last_question_asked( self ):
        """Display string for the queue listing."""
        kind = "redraw" if self.redraw is not None else "dry run" if self.dry_run else "preview"
        return f"[Process explainer {kind}] {self.source}"

    @property
    def owner( self ):
        """The id this run's claim marker holds: the claim given, or the job's own id."""
        return self.claim if self.claim is not None else self.id_hash

    def do_all( self ):
        """
        Run the preview to completion.

        Ensures:
            - returns the sentence the queue stores
            - raises whatever _execute raises, after the state is marked failed
        """
        return self._run_execute( "ProcessExplainerJob", str( self.source ), "The explainer preview failed" )

    def _record( self, step, message, n=None, of=None ):
        """Write the step into run.json, in the card's words, while this run holds the folder."""
        with self._writing:
            if folders.renew_narration( self._directory, self.owner ):
                runs.update_run( self._directory, progress=steps.describe_step( steps.PREVIEW, step, message, n, of, self._early ) )

    async def _say( self, message, step ):
        """Record the step and put one progress line on this job's card, unspoken."""
        self._record( step, message )
        await self._send( message )

    async def _send( self, message ):
        """Put one progress line on this job's card, unspoken."""
        self._told_at = time.monotonic()
        await cosa_interface.notify_progress( message, priority="low", job_id=self.id_hash )

    def _tell( self, message ):
        """
        Put a progress line on the card from inside a step's thread.

        Ensures:
            - sends nothing when the last line went less than PROGRESS_SECONDS ago
            - waits for the message to be handed over, on the job's own event loop, so it carries this job's identity
        """
        if time.monotonic() - self._told_at < PROGRESS_SECONDS: return
        asyncio.run_coroutine_threadsafe( self._send( message ), self._loop ).result()

    def _answer_notes( self, repos, run_id ):
        """
        Write run_id into the notes of the run this one answers, so that run's viewer links here.

        Requires:
            - self.answers is the id of the run being answered, or None

        Ensures:
            - with no run answered, or one that can no longer be found, nothing is written
            - otherwise the old run's unanswered notes.json gains answered_by run_id
        """
        if self.answers is None: return
        try:
            older = runs.find_run_folder( self.answers, repos )[ 0 ]
        except runs.RunNotFound:
            return
        notes.mark_answered( older, run_id )

    def _hold( self ):
        """
        Renew this run's claim on its folder.

        Raises:
            - ClaimLost when the folder's marker no longer holds this job's id
        """
        if not folders.renew_narration( self._directory, self.owner ):
            raise ClaimLost( "Another run took over the folder, so this run stopped where it was." )

    def _on_step( self, step ):
        """The checks' callback: keep the claim, see a cancel, and say which part of the check runs."""
        if self._cancel_requested: raise _Cancelled()
        self._hold()
        if not self._drawing: self._record( steps.CHECKING, STEP_WORDS[ step ] )   # beside a drawing, the drawing's step stays
        self._tell( STEP_WORDS[ step ] )

    def _on_voiced( self, sentence, count ):
        """The voicing's callback: keep the claim and say how far the timing is."""
        self._hold()
        message = f"Timing sentence {sentence} of {count}."
        self._record( steps.TIMING, message, sentence, count )
        self._tell( message )

    def _on_progress( self, done, scenes, frame, frames ):
        """The drawing's callback: keep the claim and say how many scenes are drawn."""
        self._hold()
        message = f"{done} of {scenes} scenes drawn."
        self._record( steps.DRAWING, message, done, scenes )
        self._tell( message + ( " The joining follows." if done == scenes else "" ) )

    def _on_joining( self ):
        """The join's callback: keep the claim and record that the video is being joined."""
        self._hold()
        self._record( steps.JOINING, steps.JOINING_WORDS )

    def _should_stop( self ):
        """Say whether to stop the voicing or drawing; otherwise renew the claim, as before joining."""
        if self._cancel_requested: return True
        self._hold()
        return False

    def _set_stage( self, stage, because=None, **more ):
        """
        Record the run's stage in run.json, only while this run still holds the folder.

        Ensures:
            - the recorded step is cleared unless the run is drawing, or its checks are still running
        """
        if stage != runs.DRAWING and not more.get( "checks_pending" ): more[ "progress" ] = None
        with self._writing:
            if folders.renew_narration( self._directory, self.owner ): runs.update_run( self._directory, stage=stage, stopped_because=because, **more )

    def _check( self, copy, repos ):
        """
        Run the checks, with the real judge, or for a dry run with the stand-in judge.

        Ensures:
            - a dry run checks in a scratch folder
            - a dry run leaves no checks.json in the run folder, so its result can never be read as a real one
            - a real check gives the judge one still of each scene, drawn into a stills folder inside the run folder
            - a drawing of code or settings is also checked by architecture_check, and its refusal is raised as the checks' own
        """
        if not self.dry_run:
            stills_folder = self._directory / STILLS_NAME
            stills_folder.mkdir( exist_ok=True )
            return check_with_stills( copy, repos, self._directory, stills_folder, self.check_fn, on_step=self._on_step )
        count = len( checking.read_checked_files( copy, repos )[ 3 ] )
        with tempfile.TemporaryDirectory( prefix="explainer-dry-run-" ) as scratch:
            return self.check_fn( copy, repos, scratch, agy_bin=sys.executable, runner=_stand_in_judge( count ), sleep=lambda seconds: None, on_step=self._on_step )

    async def _draw_checked( self, judging, early, scenes, link, run_id ):
        """
        Draw the preview after the checks, or beside them when only typed words changed.

        Requires:
            - judging is the running _check, and early is what may_draw_first answered

        Ensures:
            - returns the sentence the run ends with, the stage recorded
            - when early, run.json says checks_pending until the checks have ended, and the stage is ready once drawn

        Raises:
            - RuntimeError when the judge could not check the narration; ComposeError or ScriptError when the drawing fails
        """
        if not early:
            ended = await self._settle_check( judging, scenes, link, run_id, drawn=False )
            if ended is not None: return ended
        self._hold()
        if self.dry_run:
            self._set_stage( runs.DRY_RUN, "a dry run draws nothing" )
            self.artifacts[ "abstract" ] = f"{link}\n\nDry run: the quotes were checked, a stand-in judge passed every line, and nothing was drawn. This run can never be narrated."
            return f"The dry run of {scenes[ 'title' ]} walked the whole path. Nothing was drawn."
        if self._cancel_requested:
            self._set_stage( runs.CANCELLED, "cancelled after the checks" )
            return f"The explainer preview was cancelled after the checks. Run {run_id} keeps the checks; nothing was drawn."
        self._early = self._drawing = early
        self._set_stage( runs.DRAWING, checks_pending=early )
        narrator = narrator_of( scenes )   # the voice the preview is about to be timed for
        await self._say( "Only typed words changed, so the preview is drawn while the checks run." if early else "The checks passed. Drawing the preview.", steps.TIMING )
        made = await asyncio.to_thread( self.video_fn, scenes, PacingVoice(), self._directory / PREVIEW_NAME, self._on_voiced, self._on_progress, self._should_stop,
                                        on_joining=self._on_joining )
        self._drawing = False
        if made is None:
            self._set_stage( runs.CANCELLED, "cancelled during the drawing", checks_pending=False )
            return f"The explainer preview was cancelled during the drawing. Run {run_id} keeps the {'scene file' if early else 'checks'}; no preview was made."
        self._write_charts( scenes, made[ "times" ] )
        title_seconds = required_non_negative_float( TITLE_KEY ) if scenes.get( "title_card" ) and not read_opening( scenes ) else 0.0   # an opening is in the times
        closing       = required_non_negative_float( CLOSING_KEY ) if scenes.get( "closing_card" ) else 0.0
        seconds       = round( title_seconds + made[ "times" ][ -1 ][ "end" ] + closing, 2 )
        folders.write_title( self._directory, scenes[ "title" ] )
        self._set_stage( runs.READY, times=made[ "times" ], title_seconds=title_seconds, seconds=seconds, narrator=narrator, checks_pending=early )
        if early:
            await self._say( "The preview can be watched. The checks are still running.", steps.CHECKING )
            ended = await self._settle_check( judging, scenes, link, run_id, drawn=True )
            if ended is not None: return ended
            self._set_stage( runs.READY, checks_pending=False )
        self.artifacts[ "video_path" ] = f"{folders.DEMO_DIR.removeprefix( 'io/' )}/{folders.relative_name( self._directory )}/{PREVIEW_NAME}"
        self.artifacts[ "abstract" ]   = f"{link}\n\nThe preview runs {seconds:.0f} seconds; the target is {scenes[ 'target_seconds' ]}. Run {run_id}, from {self.source}."
        return f"The preview of {scenes[ 'title' ]} is ready. It runs {seconds:.0f} seconds, in {len( scenes[ 'scenes' ] )} scenes."

    async def _settle_check( self, judging, scenes, link, run_id, drawn ):
        """
        Wait for the checks, and end the run when they stop it.

        Requires:
            - judging is the running _check, and drawn says whether a preview was already written

        Ensures:
            - returns None when the checks passed, else the sentence the run ends with, the stage recorded

        Raises:
            - RuntimeError when the judge could not check the narration
        """
        kept = "the preview already drawn cannot be narrated" if drawn else "nothing was drawn"
        try:
            await judging
        except _Cancelled:
            self._set_stage( runs.CANCELLED, "cancelled during the checks", checks_pending=False )
            return f"The explainer preview was cancelled during the checks. Run {run_id} keeps the scene file; {kept}."
        except checking.ChecksFailed as failure:
            faults = str( failure )
            if failure.checks[ "result" ] == checking.REFUSED:
                self._set_stage( runs.REFUSED, faults, checks_pending=False )
                self.artifacts[ "abstract" ] = f"{link}\n\nThe checks refused the narration, so {kept}.\n\n{faults}"
                return f"The preview of {scenes[ 'title' ]} was refused by its checks, so {kept}. The faults are on the card."
            raise RuntimeError( f"The judge could not check the narration, so {kept}. {faults}" ) from failure
        return None

    def _write_charts( self, scenes, times ):
        """Write each scene's still, as SVG, and its Mermaid text beside the preview."""
        for number, ( time_of, text ) in enumerate( zip( times, write_mermaid( scenes ), strict=True ), start=1 ):
            moment = max( time_of[ "start" ], time_of[ "end" ] - STILL_LEAD )
            ( self._directory / f"scene-{number}.svg" ).write_text( draw( scenes, times, moment ), encoding="utf-8" )
            ( self._directory / f"scene-{number}.mmd" ).write_text( text, encoding="utf-8" )

    def _redraw_folder( self, repos ):
        """
        Find the run this redraw is for, and make sure the claim Redraw took is still this job's.

        Ensures:
            - returns the run's folder, holding its claim, renewed

        Raises:
            - ValueError when the run no longer exists or its scene copy no longer passes
            - ClaimLost when the folder's claim is not in this job's owner's name: another run took it, or nobody
              pressed Redraw for this job. run.json then notes the lost claim, if it still names this job's owner
        """
        try:
            directory = runs.find_run_folder( self.redraw, repos )[ 0 ]
        except runs.RunNotFound as error:
            self.artifacts[ "abstract" ] = f"Run {self.redraw} cannot be redrawn: {error}"
            raise ValueError( f"Run {self.redraw} cannot be redrawn: {error}" ) from error
        if not folders.renew_narration( directory, self.owner ):
            lost = f"Run {self.redraw} is not held for this redraw any more, so nothing was checked or drawn. Press Redraw again."
            runs.record_claim_lost( directory, self.owner, lost )
            raise ClaimLost( lost )
        return directory

    def _give_back( self, stage, because ):
        """
        Record why a redraw stopped before its checks, and give its run back.

        Releasing the claim lets Redraw be pressed again.

        Requires:
            - self._directory is the redraw's run folder, held in self.owner's name

        Ensures:
            - run.json gets stage and because while the claim is still this job's; the claim is then released
        """
        self._set_stage( stage, because )
        folders.release_narration( self._directory, self.owner )

    async def _execute( self ):
        """
        Copy, claim, check and draw one preview.

        Ensures:
            - a scene file that cannot be read or does not pass is refused before any folder is made
            - a redraw uses its run's folder and scene copy, after _redraw_folder found the claim still its own; when that
              copy cannot be used, or the redraw is cancelled before its checks, it gives the run back through _give_back
            - a cancel before the copy makes nothing; one later keeps the folder, records the stage cancelled and says what was kept
            - a refused check returns a sentence naming the faults and draws nothing; run.json says refused
            - a dry run returns a sentence saying so, after the checks; run.json says dry run and nothing is drawn
            - otherwise writes the preview and the charts, records the stage ready with the times, and returns a sentence with its length
            - artifacts hold abstract, which links the viewer page from the moment the folder exists
            - progress goes on the job's card at low priority; the queue speaks the ending
            - the claim is renewed in every callback of the checks, the voicing and the drawing, and released however the run ends

        Raises:
            - ValueError for a scene file that cannot be used, and for a bad release
            - RuntimeError when the judge could not check the narration; nothing is drawn
            - ClaimLost when another run took the folder; ComposeError or ScriptError when the drawing fails
        """
        self._set_chain_identity( cosa_interface )
        self._loop = asyncio.get_running_loop()
        repos = runs.served_repos()
        if self.redraw is not None: self._directory = self._redraw_folder( repos )
        if self._cancel_requested:
            if self._directory is not None: self._give_back( runs.CANCELLED, "cancelled before the checks" )
            return "The explainer preview was cancelled before anything was made."
        try:
            content = Path( self.scene_path ).read_bytes()
            load_scenes( self.scene_path, repos )
        except ( OSError, ScriptError ) as error:
            self.artifacts[ "abstract" ] = f"The scene file {self.source} cannot be used, so nothing was made.\n\n{error}"
            if self._directory is not None: self._give_back( runs.FAILED, f"the scene file cannot be used: {error}" )
            raise ValueError( f"The scene file cannot be used: {error}" ) from error
        if self.redraw is None:
            self._directory = make_demo_folder( checked_release( self.release ) )
            if not folders.claim_narration( self._directory, self.owner ): raise ClaimLost( f"The new folder {self._directory.name} was claimed by another run." )
        run_id = self._directory.name
        link   = page_link( run_id )
        self.artifacts[ "abstract" ] = f"{link}\n\nRun {run_id}, from {self.source}."
        try:
            if self.redraw is None:
                copy = runs.start_run( self._directory, self.id_hash, self.source, content, self.answers, self.dry_run )
                self._answer_notes( repos, run_id )
            else:
                runs.update_run( self._directory, job_id=self.id_hash, stage=runs.CHECKING )
                copy = self._directory / runs.SCENES_NAME
            scenes = load_scenes( copy, repos )
            await self._say( "Checking the quotes and the narration of the explainer.", steps.CHECKING )
            early = not self.dry_run and checking.may_draw_first( copy, repos, self._directory )
            judging = asyncio.ensure_future( asyncio.to_thread( self._check, copy, repos ) )
            try:
                return await self._draw_checked( judging, early, scenes, link, run_id )
            finally:
                if not judging.done(): await asyncio.wait( [ judging ] )   # no check may write into a folder given back
                judging.exception()
        except Exception as failure:
            if isinstance( failure, ClaimLost ): runs.record_claim_lost( self._directory, self.id_hash, str( failure ) )
            self._set_stage( runs.FAILED, describe_failure( failure ) )
            self.artifacts[ "abstract" ] = f"{link}\n\nThe preview run failed: {describe_failure( failure )}"
            raise
        finally:
            folders.release_narration( self._directory, self.owner )
