"""
The demo video folder on disk: where it is, what it holds and who is narrating it.

One folder holds one demo video, at io/demo-videos/<release>/<name>/. A fix's folder is named by
the first eight characters of its row id. It holds `video.webm`, the seat's `narration.txt`, an
optional `timeline.json` and, once narrated, `narrated.mp4`. A feature demo's folder is named by its
whole demo id. A folder with any other name is listed, but has no Narrate link.

A marker file beside the video says a run holds the folder, so two clicks buy speech once. It holds
the job id of the run that claimed it, and only that run may renew or remove it.
"""

import contextlib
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
CARDS         = "cards.json"
NARRATED_NAME = "narrated.mp4"
SCENES_NAME   = "explainer.scenes.json"   # a process explainer's scene copy; only an explainer's run folder holds one
NEEDS         = ( VIDEO_NAME, NARRATION )   # the files an ordinary demo video must hold before it can be narrated
MARKER_NAME   = ".narrating"
LOCK_NAME     = ".narrating.lock"
TITLE_NAME    = "title.txt"
TITLE_MAX     = 70

# A marker older than this was left by a job that never finished, such as one cut off by a bounce.
MARKER_STALE_SECONDS = 900

ROW_ID_RE  = re.compile( r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" )
DEMO_ID_RE = re.compile( r"demo-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{4}" )   # what demo_replay.make_demo_id makes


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


def is_feature_demo( name ):
    """Say whether a folder's name, or a video id, is a feature demo's id."""
    return DEMO_ID_RE.fullmatch( name ) is not None


def folder_name_of( video_id ):
    """
    Name the folder a video id stands for.

    Requires:
        - video_id is a full lowercase hyphenated row id, or a feature demo's id

    Ensures:
        - returns a row id's first eight characters, or the demo id itself

    Raises:
        - ValueError when video_id is neither, so nothing else reaches a path
    """
    if is_feature_demo( video_id ): return video_id
    if ROW_ID_RE.fullmatch( video_id ) is None:
        raise ValueError( f"not a full row id or a demo id: {video_id!r}" )
    return video_id[ :8 ]


def find_video_folder( video_id, project_root=None ):
    """
    Find the folder holding a recording, across releases.

    Requires:
        - video_id is a full lowercase hyphenated row id, or a feature demo's id

    Ensures:
        - returns the <release>/<folder_name_of( video_id )> directory holding video.webm
        - with more than one release, the one whose video is newest
        - returns None when no release holds that recording

    Raises:
        - ValueError when video_id is neither kind of id
    """
    videos = list( demo_root( project_root ).glob( f"*/{folder_name_of( video_id )}/{VIDEO_NAME}" ) )
    if not videos: return None
    return max( videos, key=lambda video: video.stat().st_mtime ).parent


def is_narrated( directory ):
    """
    Whether narrated.mp4 is current.

    Ensures:
        - True only when narrated.mp4 exists and is no older than the video, narration, timeline, cards file and scene copy that are there
        - a re-recorded video, a rewritten narration, a newer timeline or cards file, or words edited in an explainer's scene copy, makes it False, so it can be bought again
    """
    directory = Path( directory )
    narrated  = directory / NARRATED_NAME
    if not narrated.is_file(): return False
    made   = narrated.stat().st_mtime
    inputs = [ directory / VIDEO_NAME, directory / NARRATION, directory / TIMELINE, directory / CARDS, directory / SCENES_NAME ]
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


@contextlib.contextmanager
def _folder_lock( directory ):
    """
    Hold the folder's claim lock for the length of a with block.

    Raises:
        - OSError when the lock file is a link
    """
    with os.fdopen( os.open( Path( directory ) / LOCK_NAME, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o644 ), "w" ) as lock:
        fcntl.flock( lock, fcntl.LOCK_EX )
        yield


def _read_marker_bytes( marker ):
    """
    The first 1024 bytes of a claim marker, exactly as written.

    Requires:
        - marker is a path-like or string

    Ensures:
        - returns the raw bytes, unstripped and undecoded
        - returns None when the marker cannot be opened, is a link, or is not a regular file
    """
    try:
        descriptor = os.open( marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK )
    except OSError:
        return None
    if not stat.S_ISREG( os.fstat( descriptor ).st_mode ):
        os.close( descriptor )
        return None
    with os.fdopen( descriptor, "rb" ) as handle:
        return handle.read( 1024 )


def _holds_claim( directory, owner ):
    """
    Say whether the marker is a file, not a link, whose text is owner.

    Requires:
        - the caller holds the folder lock
        - owner is a non-blank string, as _checked_owner returns it, so an empty marker is never anyone's own

    Ensures:
        - a marker that cannot be read counts as another run's
    """
    raw = _read_marker_bytes( Path( directory ) / MARKER_NAME )
    return raw is not None and raw == owner.encode( "utf-8" )


def _checked_owner( owner ):
    """Return owner when it is a non-blank one-line string; raise ValueError otherwise."""
    if not isinstance( owner, str ) or not owner.strip() or "\n" in owner or len( owner.encode( "utf-8" ) ) > 1000:
        raise ValueError( f"a claim needs its owner's job id, got {owner!r}" )
    return owner


def claim_narration( directory, owner, wait_seconds=0 ):
    """
    Claim the folder for one run, in the name of owner.

    Requires:
        - owner is the claiming job's id
        - wait_seconds is 0, or how long a job claimed for while it is still queued may wait before it starts

    Ensures:
        - returns True and writes the marker, holding owner, when no claim is live
        - a stale marker is replaced
        - returns False, writing nothing, when a live marker is there, whoever holds it
        - of callers claiming at the same moment exactly one gets True, because the check and the write
          happen under one file lock
        - nothing outside the folder is written: a linked marker is replaced, never followed
        - with wait_seconds, the marker's time is set that far ahead, so the claim stays live for the wait plus the
          ordinary stale age; the owner's first renew_narration brings it back to the ordinary age

    Raises:
        - OSError when the lock file is a link
        - ValueError when owner is blank or holds a line break
    """
    owner  = _checked_owner( owner )
    marker = Path( directory ) / MARKER_NAME
    with _folder_lock( directory ):
        won = not is_narrating( directory )
        if won:
            marker.unlink( missing_ok=True )
            with os.fdopen( os.open( marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644 ), "w", encoding="utf-8" ) as handle:
                handle.write( owner )
            if wait_seconds:
                ahead = time.time() + wait_seconds
                os.utime( marker, ( ahead, ahead ), follow_symlinks=False )
    return won


def renew_narration( directory, owner ):
    """
    Keep owner's claim from going stale, while owner still holds it.

    Ensures:
        - returns True and moves the marker's time to now when the marker holds owner, also a stale one nobody took
        - returns False, changing nothing, when the marker is gone, holds another id or is empty

    Raises:
        - OSError when the lock file is a link
        - ValueError as claim_narration raises it
    """
    owner = _checked_owner( owner )
    with _folder_lock( directory ):
        held = _holds_claim( directory, owner )
        if held: os.utime( Path( directory ) / MARKER_NAME, follow_symlinks=False )
    return held


def claim_holder( directory ):
    """
    Say who holds the folder's live claim, so a refusal can name the run that is busy.

    Ensures:
        - returns None when is_narrating says no claim is live
        - otherwise returns the marker's text, stripped: a job id, or "" for an empty marker or one that cannot be read
        - with no marker at all it returns None at once and creates nothing, not even the lock file
        - otherwise reads under the folder lock, so a claim being written is read whole, and writes nothing else

    Raises:
        - OSError when the lock file is a link
    """
    marker = Path( directory ) / MARKER_NAME
    if not os.path.lexists( marker ): return None
    with _folder_lock( directory ):
        holder = _read_live_marker( marker ) if is_narrating( directory ) else None
    return holder


def _read_live_marker( marker ):
    """
    The text of a live claim marker, stripped.

    Ensures:
        - returns "" when the marker cannot be opened, is a link, or is not a regular file
    """
    raw = _read_marker_bytes( marker )
    return "" if raw is None else raw.decode( "utf-8", errors="replace" ).strip()


def release_narration( directory, owner ):
    """
    Remove owner's claim; another run's claim, an empty marker or none is left as it is.

    Raises:
        - OSError when the lock file is a link
        - ValueError as claim_narration raises it
    """
    owner = _checked_owner( owner )
    with _folder_lock( directory ):
        if _holds_claim( directory, owner ): ( Path( directory ) / MARKER_NAME ).unlink()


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


def short_title( full_title ):
    """
    Cut a row's title to the short form a gallery entry and a title card show.

    Requires:
        - full_title is a string

    Ensures:
        - drops leading bracketed tags, collapses whitespace, and keeps at most TITLE_MAX characters,
          cutting at a word and ending in an ellipsis when it had to cut
        - returns "" when nothing is left
    """
    text = re.sub( r"^(\s*\[[^\]]*\])+", "", full_title )
    text = " ".join( text.split() )
    if len( text ) <= TITLE_MAX: return text
    cut = text[ :TITLE_MAX - 1 ]
    if " " in cut: cut = cut.rsplit( " ", 1 )[ 0 ]
    return cut.rstrip( " ,;:-" ) + "…"


def write_title( directory, full_title ):
    """
    Save a video's short title in its folder, so every reader shows the same text.

    Requires:
        - directory is the video's folder; full_title is the fix row's title or a feature demo's title

    Ensures:
        - writes title.txt holding short_title( full_title ) and returns that text
        - title.txt carries the video's modification time, so saving a title never makes a folder look newer to the retention sweep
        - writes nothing and returns "" when the short title is empty

    Raises:
        - OSError when title.txt is a link (it is never written through) or cannot be written
    """
    title = short_title( full_title )
    if not title: return title
    directory = Path( directory )
    path      = directory / TITLE_NAME
    descriptor = os.open( path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644 )
    with os.fdopen( descriptor, "w", encoding="utf-8" ) as handle:
        handle.write( title + "\n" )
    for name in ( VIDEO_NAME, NARRATED_NAME ):
        if ( directory / name ).is_file():
            stamp = ( directory / name ).stat().st_mtime
            os.utime( path, ( stamp, stamp ) )
            break
    return title


def read_title( directory, row_id=None, fetch_title=None ):
    """
    A video's short title: title.txt, else the row's store title, else the folder name.

    Requires:
        - fetch_title is None or a callable taking row_id and returning the row's full title or None

    Ensures:
        - returns the short form of the text in title.txt when it is not blank; a title.txt that is a link, is not a regular
          file (a named pipe would hang the read), is not valid UTF-8 or cannot be read counts as absent
        - otherwise, with row_id and fetch_title, returns the short form of what fetch_title gives and saves it
          in title.txt so the next read makes no store call
        - a fetch that raises, gives nothing or gives a blank title falls through; never raises
        - returns the folder's name when no title is found
    """
    directory = Path( directory )
    path = directory / TITLE_NAME
    try:
        saved = "" if path.is_symlink() or not path.is_file() else short_title( path.read_text( encoding="utf-8" ) )
    except ( OSError, ValueError ):
        saved = ""
    if saved: return saved
    if row_id and fetch_title:
        try:
            fetched = fetch_title( row_id )
        except Exception:                            # a store that is down must not break the gallery
            fetched = None
        title = short_title( fetched ) if isinstance( fetched, str ) else ""
        if title:
            try:
                write_title( directory, title )
            except OSError:
                pass                                 # a read-only folder just means no saved copy
            return title
    return directory.name


def narrate_link( video_id ):
    """The markdown link that opens the Narrate page for a row's video or a feature demo."""
    return f"[Narrate ▶](/app/tasks/narrate?{'demo' if is_feature_demo( video_id ) else 'row'}={video_id})"


def describe_video( video_id, project_root=None ):
    """
    Say where a demo video stands.

    Requires:
        - video_id is a full lowercase hyphenated row id, or a feature demo's id

    Ensures:
        - returns { found, folder, has_narration, narrated, narrating, video_link, narrated_link }
        - with no recording, found is False, the flags are False and folder and both links are None
        - narrated_link is None until narrated.mp4 is current

    Raises:
        - ValueError when video_id is neither kind of id
    """
    directory = find_video_folder( video_id, project_root )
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
