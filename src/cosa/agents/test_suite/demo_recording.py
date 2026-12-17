"""
Record a silent demo video of the E2E test that proves a P0 or P1 UI fix.

A submit asks by naming the task row in env_vars. The job reads that row's priority from the
task store itself, then records
into a throwaway folder under io/playwright-output. It then copies the one video and its
action timeline to io/demo-videos/<release>/<row8>/. The seat adds narration.txt there.
"""

import json
import os
import re
import shutil
from dataclasses import dataclass

from cosa.agents.demo_narration.video_folder import write_title
from lupin_cli.claude_code.hooks.lib import task_store_client
from lupin_mcp.demo_video.cards import CARDS_NAME, non_negative_seconds
from lupin_mcp.demo_video.timeline import CLICK_PAUSE_ENV, CLICK_PAUSE_SECONDS, TIMELINE_ENV, TIMELINE_NAME

ENV_PREFIX       = "LUPIN_TEST_DEMO_"
ROW_ENV          = "LUPIN_TEST_DEMO_VIDEO_ROW"
RECORDED_PRIORITIES = ( "P0", "P1" )
RECORDED_SUITES  = ( "e2e", "e2e_a", "e2e_b", "pytest_direct" )

ENABLED_KEY      = "demo video record enabled"
RELEASE_KEY      = "demo video release"
TAIL_KEY         = "demo video tail seconds"
PAUSE_KEY        = "demo video click pause seconds"
STORE_URL_KEY    = "demo video task store url"
STORE_TIMEOUT    = 5.0

CAPTURE_ROOT     = "io/playwright-output"
TARGET_ROOT      = "io/demo-videos"
VIDEO_NAME       = "video.webm"
NARRATION_NAME   = "narration.txt"

ROW_ID_RE        = re.compile( r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" )
RELEASE_RE       = re.compile( r"[A-Za-z0-9][A-Za-z0-9._-]*" )


@dataclass( frozen=True )
class DemoRecordingPlan:
    """Where one job's recording goes and what it is for."""

    row_id       : str
    priority     : str
    tail_seconds : float
    capture_dir  : str
    target_dir   : str
    click_pause_seconds : float = CLICK_PAUSE_SECONDS
    row_title    : str = ""


def read_row( store_url, row_id, project_root ):
    """
    Read a row from the task store.

    Requires:
        - row_id is a full UUID, project_root holds the hook-writer key file

    Ensures:
        - returns ( row, None ), or ( None, reason ) when the store could not be read
        - never raises, so an unreachable store only means no recording
    """
    settings = { "api_base_url": store_url, "timeout_seconds": STORE_TIMEOUT }
    try:
        ok, status, body = task_store_client.get_task(
            settings, task_store_client.read_api_key( { "LUPIN_ROOT": project_root } ), row_id )
    except ValueError as error:
        return None, f"the task store address is unusable: {error}"
    if not ok: return None, f"the task store could not be read ({status}: {body.get( 'error', body.get( 'detail' ) )})"
    return body, None


def plan_recording( env_vars, config_mgr, job_id, project_root ):
    """
    Decide whether this job records a demo video.

    Requires:
        - env_vars is the job's filtered env_vars dict
        - config_mgr reads the demo video keys, job_id is the job's id_hash

    Ensures:
        - returns ( None, None ) when no row was named
        - returns ( None, reason ) when a row was named but nothing is to be recorded
        - returns ( None, reason ) when the click pause setting is not a number of at least 0, before any test runs
        - returns ( plan, None ) when the switch is on, the row id is a full UUID and the priority is P0 or P1
    """
    row_id = env_vars.get( ROW_ENV )
    if not row_id: return None, None
    if not config_mgr.get( ENABLED_KEY, default=False, return_type="boolean" ):
        return None, f"'{ENABLED_KEY}' is off on this server"
    if not ROW_ID_RE.fullmatch( row_id ):
        return None, f"{ROW_ENV} must be the row's full id, got {row_id!r}"
    row, problem = read_row( config_mgr.get( STORE_URL_KEY, default="" ), row_id, project_root )
    if problem: return None, problem
    priority = row.get( "priority" )
    if priority not in RECORDED_PRIORITIES:
        return None, f"only P0 and P1 fixes are recorded; this row is {priority!r}"
    release = config_mgr.get( RELEASE_KEY, default="" )
    if not RELEASE_RE.fullmatch( release ):
        return None, f"'{RELEASE_KEY}' is not a folder name: {release!r}"
    try:
        pause = non_negative_seconds( config_mgr.get( PAUSE_KEY, default=CLICK_PAUSE_SECONDS, return_type="float" ), f"'{PAUSE_KEY}'" )
    except ValueError as error:
        return None, str( error )
    return DemoRecordingPlan(
        row_id       = row_id,
        priority     = priority,
        tail_seconds = config_mgr.get( TAIL_KEY, default=1.5, return_type="float" ),
        click_pause_seconds = pause,
        row_title    = row.get( "title" ) or "",
        capture_dir  = os.path.join( project_root, CAPTURE_ROOT, "demo-" + re.sub( r"[^A-Za-z0-9-]", "-", job_id ) ),
        target_dir   = os.path.join( project_root, TARGET_ROOT, release, row_id[ :8 ] ),
    ), None


def suite_args( plan, suite_type ):
    """
    Give the pytest flags that make one suite record.

    Ensures:
        - returns video flags for a suite that can run browser tests while a plan exists, else an empty list
    """
    if plan is None or suite_type not in RECORDED_SUITES: return []
    return [ "--video", "on", "--output", plan.capture_dir ]


def suite_env( plan, suite_type ):
    """
    Give the environment that makes the E2E conftest time the actions.

    Ensures:
        - returns the timeline switch and the pause before each click for a recording suite, else an empty dict
    """
    return { TIMELINE_ENV: "1", CLICK_PAUSE_ENV: repr( plan.click_pause_seconds ) } if suite_args( plan, suite_type ) else {}


def collect_recording( plan, exit_code, job_id, recorded_at ):
    """
    Copy the recorded test's video and timeline to the row's demo folder.

    Requires:
        - exit_code is the recording suite's exit code and recorded_at an ISO-8601 string

    Ensures:
        - returns ( True, message ) after writing video.webm and timeline.json into plan.target_dir
        - returns ( False, reason ) and leaves the folder as it was when the suite failed, or when the
          number of tests with both a video and a timeline is not exactly one
        - an existing narration.txt or cards.json is never touched
        - the row's short title is saved by write_title, and a new cards.json holds it with the priority as its title card
        - a title or card that cannot be written is named in the message, and the video is still kept
        - the capture folder is removed whatever the outcome
    """
    try:
        if exit_code != 0:
            return False, f"the suite exited {exit_code}, so nothing proves the fix and no video was kept"
        found = []
        if os.path.isdir( plan.capture_dir ):
            for entry in sorted( os.scandir( plan.capture_dir ), key=lambda item: item.name ):
                video    = os.path.join( entry.path, VIDEO_NAME )
                timeline = os.path.join( entry.path, TIMELINE_NAME )
                if os.path.isfile( video ) and os.path.isfile( timeline ):
                    found.append( ( video, timeline ) )
        if len( found ) != 1:
            return False, f"{len( found )} tests were recorded; narrow the run with -k to the one test that proves the fix"

        video, timeline = found[ 0 ]
        with open( timeline, encoding="utf-8" ) as handle:
            data = json.load( handle )
        data = {
            "version"      : 1,
            "row_id"       : plan.row_id,
            "priority"     : plan.priority,
            "job_id"       : job_id,
            "recorded_at"  : recorded_at,
            "video"        : VIDEO_NAME,
            "tail_seconds" : plan.tail_seconds,
            **data,
        }
        os.makedirs( plan.target_dir, exist_ok=True )
        shutil.copyfile( video, os.path.join( plan.target_dir, VIDEO_NAME ) )
        with open( os.path.join( plan.target_dir, TIMELINE_NAME ), "w", encoding="utf-8" ) as handle:
            json.dump( data, handle, indent=2 )
        message = f"recorded {data[ 'test' ]}"
        try:
            title = write_title( plan.target_dir, plan.row_title )
            cards = os.path.join( plan.target_dir, CARDS_NAME )
            if title and not os.path.lexists( cards ):
                with open( cards, "w", encoding="utf-8" ) as handle:
                    json.dump( { "title": { "heading": title, "lines": [ plan.priority ] } }, handle, indent=2 )
        except OSError as error:
            message += f"; its title card could not be saved: {error}"
        return True, message
    finally:
        shutil.rmtree( plan.capture_dir, ignore_errors=True )


def ready_card( plan, project_root ):
    """
    Build the low-priority card that says a silent video is ready.

    Ensures:
        - returns ( message, abstract ); the abstract names the folder and carries the Narrate link
    """
    folder   = os.path.relpath( plan.target_dir, project_root )
    abstract = (
        f"Folder: `{folder}`\n\n"
        f"The fixing seat adds `{NARRATION_NAME}` there.\n\n"
        f"[Narrate ▶](/app/tasks/narrate?row={plan.row_id})"
    )
    return f"A silent demo video is ready for row {plan.row_id[ :8 ]}.", abstract
