"""
An explainer's run folder: finding it by run id, its run.json, and what the viewer reads.

A run folder is an ordinary demo video folder, io/demo-videos/<release>/<demo id>/, and the run's id is that demo id.
What makes it an explainer's is SCENES_NAME, the run's own copy of the scene file. run.json says where the copy came
from. It also holds the stage the run is in and why it stopped. The preview job writes both. Every explainer endpoint
reads them through find_run_folder, so one bad id is refused the same way everywhere.
"""

import datetime
import hashlib
import os
import stat
import urllib.parse
from pathlib import Path

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import notes
from cosa.agents.process_explainer import progress
from cosa.agents.process_explainer.architecture_check import pin_architecture
from cosa.agents.process_explainer.code_check import read_code_sources
from cosa.agents.process_explainer.checks import is_accepted, read_checks, may_be_narrated, settle_saved
from cosa.agents.process_explainer.typed import read_typed
from cosa.agents.process_explainer.opening import read_greetings, read_opening
from cosa.agents.process_explainer.scenes import LINE_SPEAKERS, MAX_KEY_POINT_LENGTH, list_said, load_scenes
from cosa.agents.process_explainer.video import PREVIEW_NAME
from cosa.agents.process_explainer.voices import PAUSE_KEY, narrator_of, speakers_of
from cosa.agents.shared.config_loader import required_non_negative_float
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.config.configuration_manager import MissingConfigKeyError
from cosa.utils.file_hash import file_sha256
from lupin_mcp.demo_video.demo_script import ScriptError

SCENES_NAME = folders.SCENES_NAME
RUN_NAME    = "run.json"
NOT_A_RUN   = "There is no process explainer run with that id."

QUEUED      = "queued"     # Redraw saved the words and the new preview job waits for its turn
CHECKING    = "checking"
DRAWING     = "drawing"
NARRATING   = "narrating"  # the narrate run buys speech, draws the narrated video and joins it
RELISTENING = "relistening"   # the narrate run again after a change of pause, with saved speech only
READY       = "ready"
REFUSED     = "refused"
FAILED      = "failed"
CANCELLED   = "cancelled"
DRY_RUN     = "dry run"
INTERRUPTED = "interrupted"   # never written: the view says it for a running stage whose claim is gone
RUNNING     = ( QUEUED, CHECKING, DRAWING, NARRATING, RELISTENING )


class RunNotFound( ValueError ):
    """Raised for every id that names no readable run; its message is always NOT_A_RUN."""

    def __init__( self ):
        super().__init__( NOT_A_RUN )


def served_repos():
    """The repos the doc viewer serves in this process, by name, as load_scenes takes them."""
    from cosa.rest.routers.docs_files import _get_scope_registry
    return _get_scope_registry()


def _is_plain( path, kind ):
    """Say whether path is there, is no link, and is of kind ( stat.S_ISREG or stat.S_ISDIR )."""
    try:
        return kind( path.lstat().st_mode )
    except OSError:
        return False


def find_run_folder( run_id, repos, project_root=None ):
    """
    Turn a run id into its folder, its run.json and its checked scene file.

    Requires:
        - run_id is any value a caller sent; repos is as load_scenes takes it

    Ensures:
        - returns ( directory, run, scenes ) for a demo id whose <release>/<id>/ folder holds a scene copy that
          load_scenes accepts and a run.json naming that id; with two releases, the newer folder
        - reads files and writes none

    Raises:
        - RunNotFound for every other id: not a demo id, no such folder, a link on the way, no scene copy, a scene copy
          or run.json that cannot be read, or one that does not pass. The message never says which
    """
    if not isinstance( run_id, str ) or not folders.is_feature_demo( run_id ): raise RunNotFound()
    root   = folders.demo_root( project_root )
    found  = [ path.parent for path in root.glob( f"*/{run_id}/{SCENES_NAME}" )
               if _is_plain( path.parent.parent, stat.S_ISDIR ) and _is_plain( path.parent, stat.S_ISDIR ) and _is_plain( path, stat.S_ISREG ) ]
    if not found: raise RunNotFound()
    directory = max( found, key=lambda folder: folder.stat().st_mtime )
    run       = load_json_dict( directory / RUN_NAME, default=None )
    if run is None or run.get( "run_id" ) != run_id: raise RunNotFound()
    try:
        scenes = load_scenes( directory / SCENES_NAME, repos )
    except ScriptError as error:
        raise RunNotFound() from error
    return directory, run, scenes


NARRATOR_NOT_RECORDED = "The narrator of this preview was not recorded, so narrating uses the voice set now."


def start_run( directory, job_id, source, content, answers, dry_run ):
    """
    Write a new run's run.json, then its copy of the scene file.

    Requires:
        - directory is a new demo folder that the job has claimed
        - source is the scene file's `<repo>/<path>`; content is its bytes, exactly as they are to be checked and drawn
        - answers is the id of the run whose notes this one answers, or None

    Ensures:
        - run.json holds run_id, job_id, dry_run, source, source_sha256 (of content), answers, stage checking,
          stopped_because None, copied_back_sha256 None, started_at and work_started_at in UTC, and a waiting progress
        - SCENES_NAME holds content byte for byte, and is written after run.json, so a folder with a scene copy always has one
        - returns the path of the copy

    Raises:
        - FileExistsError when the folder already holds a scene copy; OSError when a file cannot be written
    """
    directory = Path( directory )
    run       = { "run_id": directory.name, "job_id": job_id, "dry_run": dry_run, "source": source,
                  "source_sha256": hashlib.sha256( content ).hexdigest(), "answers": answers, "stage": CHECKING, "stopped_because": None, "checks_pending": False,
                  "copied_back_sha256": None, "started_at": progress.stamp_now(), **progress.queue_work( progress.PREVIEW ) }
    write_json_atomic( directory / RUN_NAME, run, indent=2, trailing_newline=True )
    copy = directory / SCENES_NAME
    with os.fdopen( os.open( copy, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644 ), "wb" ) as handle:
        handle.write( content )
    return copy


def update_run( directory, **changes ):
    """
    Change fields of run.json and return what it holds now.

    Requires:
        - the caller holds the folder's claim, so no other writer changes run.json meanwhile

    Raises:
        - ValueError when run.json is missing or is not an object
    """
    path = Path( directory ) / RUN_NAME
    run  = load_json_dict( path, default=None )
    if run is None: raise ValueError( f"{path} is missing or is not a JSON object" )
    run.update( changes )
    write_json_atomic( path, run, indent=2, trailing_newline=True )
    return run


def save_words( directory, data, job_id, queued=True ):
    """
    Save edited words as the run's scene copy, and mark the run as waiting for its new job.

    Requires:
        - directory is what find_run_folder returned, and the caller holds its claim in job_id's name
        - data is the scene file's data with the new words, as edits.apply_edits or apply_submission returned it
        - queued is False when no new preview job follows

    Ensures:
        - the scene copy holds data as JSON, replaced whole
        - run.json says no times, title time or length of the preview or the narrated video, because the old times belong
          to the old words; every other field, the source's hash included, stays
        - when queued, it also says job_id, stage queued, no reason to stop and no lost claim, work_started_at now, a
          waiting progress, and changed_sentences, the count of sentences that the saved words did not hold
        - when the scenes' names or their order change, the stills and Mermaid texts are removed, because they are
          numbered by scene
        - run.json says edited True once any save has changed the words, and keeps saying so until the words are copied back
        - returns what run.json holds now

    Raises:
        - OSError when a file cannot be written; ValueError as update_run raises it
    """
    copy    = Path( directory ) / SCENES_NAME
    held    = load_json_dict( copy, default=None )
    changed = held != data
    if held is not None: settle_saved( copy, held, directory )
    if held is not None and [ scene[ "name" ] for scene in held[ "scenes" ] ] != [ scene[ "name" ] for scene in data[ "scenes" ] ]:
        for pattern in ( "scene-*.svg", "scene-*.mmd" ):
            for stale in Path( directory ).glob( pattern ): stale.unlink()
    edited  = bool( load_json_dict( Path( directory ) / RUN_NAME, default={ } ).get( "edited" ) ) or changed
    write_json_atomic( copy, data, indent=2, trailing_newline=True )
    job = {}
    if queued:
        job = { "job_id": job_id, "stage": QUEUED, "stopped_because": None, "claim_lost": None, "checks_pending": False, **progress.queue_work( progress.PREVIEW ),
                "changed_sentences": 0 if held is None else progress.count_changed_sentences( held, data ) }
    return update_run( directory, **job, times=None, title_seconds=None, seconds=None, narrated_times=None, narrated_title_seconds=None, edited=edited )


def words_not_copied_back( directory, run ):
    """
    Say whether the viewer edited the run's words and they are still not copied back.

    Requires:
        - directory and run are what find_run_folder returned

    Ensures:
        - True when run.json says the words were edited and the scene copy is not the one the host command copied back
        - False for a run never edited, or whose present copy was copied back
    """
    return run.get( "edited" ) is True and file_sha256( Path( directory ) / SCENES_NAME ) != run.get( "copied_back_sha256" )


def pin_approved( directory, repos, config=None ):
    """
    Write the pins of the run's drawing, at the Narrate click that approves it.

    Requires:
        - directory is what find_run_folder returned, and the caller holds its claim
        - repos and config are as pin_architecture takes them

    Ensures:
        - a drawing with no code source is left alone
        - otherwise the scene copy gains `pins`, and run.json says edited True so they are copied back with the words
        - the scene copy keeps its file times, so a video already narrated from it stays current: pins change no word or picture
        - returns True when the scene copy changed, False when it did not

    Raises:
        - ValueError and ScriptError as pin_architecture raises them, with nothing written
    """
    copy = Path( directory ) / SCENES_NAME
    if not read_code_sources( load_scenes( copy, repos ) ): return False
    before, times = file_sha256( copy ), copy.stat()
    pin_architecture( copy, repos, str( directory ), config )
    os.utime( copy, ns=( times.st_atime_ns, times.st_mtime_ns ) )
    if file_sha256( copy ) == before: return False
    update_run( directory, edited=True )
    return True


def record_claim_lost( directory, job_id, because ):
    """
    Note in run.json that job_id lost the folder's claim, under the folder's lock.

    Requires:
        - job_id is the id of the job that started the run and has just found its claim gone

    Ensures:
        - while run.json still names job_id, it gains claim_lost: { job_id, at, because }; at is UTC
        - the stage and every other field are left alone, since they belong to whoever holds the claim
        - returns True when the note was written, False when run.json is missing or names another job

    Raises:
        - OSError when the lock or run.json cannot be written
    """
    path = Path( directory ) / RUN_NAME
    with folders._folder_lock( directory ):
        run  = load_json_dict( path, default=None )
        ours = run is not None and run.get( "job_id" ) == job_id
        if ours:
            run[ "claim_lost" ] = { "job_id": job_id, "because": because,
                                    "at": datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" ) }
            write_json_atomic( path, run, indent=2, trailing_newline=True )
    return ours


def _current_checks( directory, repos ):
    """The checks of the scene copy as it is now, or None when there are none to read."""
    try:
        return read_checks( Path( directory ) / SCENES_NAME, repos, directory )
    except ScriptError:
        return None


def narration_refusal( directory, run, repos ):
    """
    Say why a run may not be narrated, or None when it may.

    Requires:
        - directory and run are what find_run_folder returned

    Ensures:
        - a dry run is always refused, whatever checks.json says
        - otherwise refuses unless read_checks, read now, passes may_be_narrated
        - refuses when run.json names the preview's narrator and narrator_of now gives another, or cannot say
        - a run.json with no narrator is not refused for that
    """
    if run.get( "dry_run" ) is not False: return "This run was a dry run, so it can never be narrated. Start a preview run."
    if notes.read_chart_notes( directory ) is not None: return "Notes were sent about this run's charts, so it cannot be narrated. A new preview run answers them."
    if not may_be_narrated( _current_checks( directory, repos ) ):
        return "The narration has not passed its checks as it stands now, so it cannot be narrated."
    return _narrator_refusal( directory, run )


def _narrator_refusal( directory, run ):
    """Say that the voice has changed since the preview was timed, or None when it has not."""
    timed = run.get( "narrator" )
    if timed is None: return None
    try:
        now = narrator_of( load_json_dict( Path( directory ) / SCENES_NAME, default={ } ) )
    except ( MissingConfigKeyError, ValueError ) as error:
        return f"The preview was timed for {timed}, and who would narrate now cannot be worked out: {error}"
    if now.lower() == timed.lower(): return None
    return f"The preview was timed for {timed}, and narrating now would use {now}. Start a new preview run and narrate that one."


def docs_file_address( directory, name, project_root=None ):
    """The address at which the doc viewer's file door serves one file of a run folder."""
    path = f"lupin/{folders.DEMO_DIR}/{folders.relative_name( directory, project_root )}/{name}"
    return f"/api/docs/file?path={urllib.parse.quote( path )}"


def _show_verdict( verdict, said, proven ):
    """
    Give what the viewer page shows of the check of one thing a scene says.

    Requires:
        - verdict is its entry of checks.json, or {} with no current check; said is its entry of list_said
        - proven is the record of typed sentences

    Ensures:
        - returns { written_by, result, fault, reason, acceptance, rests_on, accepted }; written_by only when the record
          holds the words under that name
    """
    writer = said.get( "written_by" )
    return { "written_by": writer if ( said[ "text" ], writer ) in proven else None,
             **{ key: verdict.get( key ) for key in ( "result", "fault", "reason", "acceptance", "rests_on" ) },
             "accepted": is_accepted( verdict ) if verdict else False }


def describe_run( directory, run, scenes, repos, project_root=None ):
    """
    Everything the viewer page shows of one run, from the files on disk.

    Requires:
        - directory, run and scenes are what find_run_folder returned; repos is the same mapping

    Ensures:
        - returns { notes, run_id, folder, title, explainer, source, dry_run, answers, stage, stopped_because, busy, checks,
          may_narrate, why_not, narrator_note, narrated, narrated_video, claim_lost, target_seconds, seconds, video, scenes_sha256, scenes, speakers, title_card,
          intro, greetings, working, progress, elapsed_seconds, work_started, changed_sentences, checks_unfinished }
        - checks_unfinished is True when the picture was drawn first and no job is left to end its checks
        - the four fields of the work are as progress.read_work gives them; changed_sentences is run.json's, or None
        - title_card is the file's { heading, lines, topic } with topic None when it has none, or None with no card
        - intro is the series screen's title, subtitle, hosts and two lines, or None for a file with no topic sentence
        - greetings are the two fixed lines, given whether or not the file has a topic sentence
        - notes is None until chart notes were sent; sentences asked into the document alone do not count. Then { sent_at, texts (a text per scene name), answered_by (the run id of
          the new preview that answers them, or None), claude_working (unanswered, and the waiting command looked within
          a minute) }
        - claim_lost is run.json's note { job_id, at, because } of a job that lost the folder's claim, or None
        - scenes_sha256 is the hash of the scene copy, which Redraw sends back so words saved since are not overwritten
        - stage is run.json's, except interrupted for a running stage whose claim is no longer live
        - checks is None when there is no current check; otherwise its result, cause, detail and quotes
        - default_pause is the INI pause of a scene that says none, and key_point_limit the longest key point
        - each scene gives name, motion, quote, pause (None when left out), key_point ("" when none), key_point_page,
          still (an address or None) and lines; each line gives number, text, on,
          result, fault, reason, acceptance, accepted, rests_on, written_by, speaker, start, end, narrated_start and narrated_end.
        - each scene's key_point_check is None with no key point, else its number for the Accept door, and result, fault,
          reason, acceptance, accepted, rests_on and written_by, as a line has them
        - speakers are the names a line may be given; a line's speaker is who speakers_of says, never None
          accepted is what is_accepted says of it.
          A line's result and its reasons are None with no current check, and its times are None before the preview is
          drawn or after Redraw saved new words. Times count from the video's start. start and end belong to the
          preview; narrated_start and narrated_end belong to narrated.mp4, and are None when its job recorded none
        - video is the preview's address, or None when there is no preview.mp4
        - narrated is what is_narrated says of the folder, and narrated_video is narrated.mp4's address or None
        - narrator_note is NARRATOR_NOT_RECORDED for an unnarrated preview whose run.json names no narrator, or None
    """
    directory = Path( directory )
    checks    = _current_checks( directory, repos )
    judged    = { ( line[ "scene" ], line[ "line" ] ): line for line in checks[ "lines" ] } if checks else {}
    times     = run.get( "times" )
    offset    = run.get( "title_seconds" ) or 0
    voiced    = run.get( "narrated_times" )
    lead      = run.get( "narrated_title_seconds" ) or 0
    busy      = folders.is_narrating( directory )
    proven    = read_typed( project_root )
    stage     = INTERRUPTED if run.get( "stage" ) in RUNNING and not busy else run.get( "stage" )
    shown     = []
    speaking  = iter( speakers_of( scenes ) )
    opening   = read_opening( scenes )
    for index, scene in enumerate( scenes[ "scenes" ] ):
        lines = []
        for number, line in enumerate( scene[ "lines" ], start=1 ):
            verdict = judged.get( ( scene[ "name" ], number ), {} )
            span    = times[ index ][ "lines" ][ number - 1 ] if times else None
            heard   = voiced[ index ][ "lines" ][ number - 1 ] if voiced else None
            lines.append( { "number": number, "text": line[ "text" ], "on": line.get( "on", [] ), "speaker": next( speaking ), **_show_verdict( verdict, line, proven ),
                            "start": span[ "start" ] + offset if span else None, "end": span[ "end" ] + offset if span else None,
                            "narrated_start": heard[ "start" ] + lead if heard else None, "narrated_end": heard[ "end" ] + lead if heard else None } )
        point = None
        if "key_point" in scene:
            number = len( scene[ "lines" ] ) + 1
            point  = { "number": number, **_show_verdict( judged.get( ( scene[ "name" ], number ), {} ), list_said( scene )[ -1 ], proven ) }
        still = f"scene-{index + 1}.svg"
        shown.append( { "name": scene[ "name" ], "motion": scene[ "motion" ], "quote": scene[ "quote" ], "pause": scene.get( "pause" ),
                        "key_point": scene.get( "key_point", "" ), "key_point_page": scene.get( "key_point_page", False ), "key_point_check": point,
                        "still": docs_file_address( directory, still, project_root ) if ( directory / still ).is_file() else None, "lines": lines } )
    refusal = narration_refusal( directory, run, repos )
    held    = notes.read_chart_notes( directory )
    return {
        "notes"           : { "sent_at": held[ "sent_at" ], "texts": held[ "notes" ], "answered_by": held[ "answered_by" ],
                              "add_to_document": held.get( "add_to_document", [] ),
                              "claude_working": notes.is_unanswered( held ) and notes.claude_is_working( directory ) } if held is not None else None,
        "run_id"          : run[ "run_id" ],
        "folder"          : folders.relative_name( directory, project_root ),
        "title"           : scenes[ "title" ],
        "explainer"       : scenes[ "explainer" ],
        "source"          : run.get( "source" ),
        "dry_run"         : run.get( "dry_run" ),
        "answers"         : run.get( "answers" ),
        "stage"           : stage,
        "stopped_because" : run.get( "stopped_because" ),
        "busy"            : busy,
        **progress.read_work( run, busy ),
        "changed_sentences" : run.get( "changed_sentences" ),
        "checks_pending"  : bool( run.get( "checks_pending" ) ) and busy,
        "checks_unfinished" : bool( run.get( "checks_pending" ) ) and not busy,
        "checks"          : { key: checks[ key ] for key in ( "result", "cause", "detail", "quotes" ) } if checks else None,
        "may_narrate"     : refusal is None,
        "why_not"         : refusal,
        "narrator_note"   : NARRATOR_NOT_RECORDED if run.get( "narrator" ) is None and ( directory / PREVIEW_NAME ).is_file() and not folders.is_narrated( directory ) else None,
        "narrated"        : folders.is_narrated( directory ),
        # A narration made again has the same name, so the file's time gives it a new address.
        "narrated_video"  : f"{docs_file_address( directory, folders.NARRATED_NAME, project_root )}&v={( directory / folders.NARRATED_NAME ).stat().st_mtime_ns}" if ( directory / folders.NARRATED_NAME ).is_file() else None,
        "target_seconds"  : scenes[ "target_seconds" ],
        "seconds"         : run.get( "seconds" ),
        "default_pause"   : required_non_negative_float( PAUSE_KEY ),
        "key_point_limit" : MAX_KEY_POINT_LENGTH,
        "video"           : docs_file_address( directory, PREVIEW_NAME, project_root ) if ( directory / PREVIEW_NAME ).is_file() else None,
        "claim_lost"      : run.get( "claim_lost" ),
        "scenes_sha256"   : file_sha256( directory / SCENES_NAME ),
        "scenes"          : shown,
        "speakers"        : list( LINE_SPEAKERS ),
        "title_card"      : { "topic": None, "lines": [], **scenes[ "title_card" ] } if "title_card" in scenes else None,
        "intro"           : { **{ key: opening[ key ] for key in ( "title", "subtitle", "hosts" ) }, "lines": opening[ "greetings" ] } if opening else None,
        "greetings"       : read_greetings(),
    }
