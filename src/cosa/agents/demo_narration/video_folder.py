"""
The demo video folder on disk: where it is, what it holds and who is narrating it.

One folder holds one demo video, at io/demo-videos/<release>/<name>/. A fix's folder is named by
the first eight characters of its row id. It holds `video.webm`, the seat's `narration.txt`, an
optional `timeline.json` and, once narrated, `narrated.mp4`. A feature demo uses any folder name.

A marker file beside the video says a narration is running, so two clicks buy speech once.
"""

import fcntl
import os
import re
import stat
import time
import urllib.parse
from pathlib import Path

import cosa.utils.util as cu

DEMO_DIR      = "io/demo-videos"
VIDEO_NAME    = "video.webm"
NARRATION     = "narration.txt"
TIMELINE      = "timeline.json"
NARRATED_NAME = "narrated.mp4"
MARKER_NAME   = ".narrating"
LOCK_NAME     = ".narrating.lock"

# A marker older than this was left by a job that never finished, such as one cut off by a bounce.
MARKER_STALE_SECONDS = 900

ROW_ID_RE = re.compile( r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" )


def demo_root( project_root=None ):
    """
    The folder that holds every demo video.

    Ensures:
        - returns <project root>/io/demo-videos, resolved
    """
    return ( Path( project_root or cu.get_project_root() ) / DEMO_DIR ).resolve()


def resolve_folder( folder, project_root=None ):
    """
    Turn a folder named relative to io/demo-videos into a path confined there.

    Requires:
        - folder is the text a caller sent

    Ensures:
        - returns the resolved directory

    Raises:
        - ValueError when folder is not a non-blank string, leaves io/demo-videos, or is not a directory
    """
    if not isinstance( folder, str ) or not folder.strip():
        raise ValueError( "folder must name a directory under io/demo-videos" )
    root     = demo_root( project_root )
    resolved = ( root / folder ).resolve()
    if resolved == root or not resolved.is_relative_to( root ):
        raise ValueError( f"folder must be under io/demo-videos, got {folder!r}" )
    if not resolved.is_dir():
        raise ValueError( f"no demo video folder {folder!r}" )
    return resolved


def relative_name( directory, project_root=None ):
    """
    Name a demo video folder relative to io/demo-videos.

    Requires:
        - directory is a path under io/demo-videos

    Ensures:
        - returns the relative path with forward slashes
    """
    return Path( directory ).resolve().relative_to( demo_root( project_root ) ).as_posix()


def find_row_folder( row_id, project_root=None ):
    """
    Find the folder holding a row's recording, across releases.

    Requires:
        - row_id is a full lowercase hyphenated row id

    Ensures:
        - returns the <release>/<first eight characters> directory holding video.webm
        - with more than one release, the one whose video is newest
        - returns None when no release holds a recording for the row

    Raises:
        - ValueError when row_id is not a full row id, so nothing else reaches a path
    """
    if ROW_ID_RE.fullmatch( row_id ) is None:
        raise ValueError( f"not a full row id: {row_id!r}" )
    videos = list( demo_root( project_root ).glob( f"*/{row_id[ :8 ]}/{VIDEO_NAME}" ) )
    if not videos: return None
    return max( videos, key=lambda video: video.stat().st_mtime ).parent


def is_narrated( directory ):
    """
    Whether narrated.mp4 is current.

    Ensures:
        - True only when narrated.mp4 exists and is no older than the video, narration and timeline that are there
        - a re-recorded video, a rewritten narration or a newer timeline makes it False, so it can be bought again
    """
    directory = Path( directory )
    narrated  = directory / NARRATED_NAME
    if not narrated.is_file(): return False
    made   = narrated.stat().st_mtime
    inputs = [ directory / VIDEO_NAME, directory / NARRATION, directory / TIMELINE ]
    return all( path.stat().st_mtime <= made for path in inputs if path.is_file() )


def is_narrating( directory, now=None ):
    """
    Whether a narration of this folder is running.

    Ensures:
        - True when the marker is a file, not a link, and is younger than MARKER_STALE_SECONDS
    """
    marker = Path( directory ) / MARKER_NAME
    try:
        found = marker.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK( found.st_mode ): return False
    made = found.st_mtime
    return ( now if now is not None else time.time() ) - made < MARKER_STALE_SECONDS


def claim_narration( directory ):
    """
    Claim the folder for one narration.

    Ensures:
        - returns True and writes the marker when no narration is running
        - a stale marker is replaced
        - returns False, writing nothing, when a live marker is there
        - of callers claiming at the same moment exactly one gets True, because the check and the write
          happen under one file lock
        - nothing outside the folder is written: a linked marker is replaced, never followed

    Raises:
        - OSError when the lock file is a link
    """
    directory = Path( directory )
    marker    = directory / MARKER_NAME
    with os.fdopen( os.open( directory / LOCK_NAME, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o644 ), "w" ) as lock:
        fcntl.flock( lock, fcntl.LOCK_EX )
        won = not is_narrating( directory )
        if won:
            marker.unlink( missing_ok=True )
            os.close( os.open( marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644 ) )
    return won


def release_narration( directory ):
    """Remove the narration marker; a folder without one is left as it is."""
    ( Path( directory ) / MARKER_NAME ).unlink( missing_ok=True )


def view_link( directory, name, label, project_root=None ):
    """
    A doc viewer markdown link to a file in a demo video folder.

    Requires:
        - directory is under io/demo-videos

    Ensures:
        - returns "[label](/app/docs?path=lupin/io/demo-videos/<folder>/<name>)" with the path quoted
    """
    path = f"lupin/{DEMO_DIR}/{relative_name( directory, project_root )}/{name}"
    return f"[{label}](/app/docs?path={urllib.parse.quote( path )})"


def narrate_link( row_id ):
    """The markdown link that opens the Narrate page for a row."""
    return f"[Narrate ▶](/app/tasks/narrate?row={row_id})"


def describe_row( row_id, project_root=None ):
    """
    Say where a row's demo video stands.

    Requires:
        - row_id is a full lowercase hyphenated row id

    Ensures:
        - returns { found, folder, has_narration, narrated, narrating, video_link, narrated_link }
        - with no recording, found is False, the flags are False and folder and both links are None
        - narrated_link is None until narrated.mp4 is current

    Raises:
        - ValueError when row_id is not a full row id
    """
    directory = find_row_folder( row_id, project_root )
    if directory is None:
        return { "found": False, "folder": None, "has_narration": False, "narrated": False,
                 "narrating": False, "video_link": None, "narrated_link": None }
    narrated = is_narrated( directory )
    return {
        "found"         : True,
        "folder"        : relative_name( directory, project_root ),
        "has_narration" : ( directory / NARRATION ).is_file(),
        "narrated"      : narrated,
        "narrating"     : is_narrating( directory ),
        "video_link"    : view_link( directory, VIDEO_NAME, "Silent video", project_root ),
        "narrated_link" : view_link( directory, NARRATED_NAME, "Narrated video", project_root ) if narrated else None,
    }
