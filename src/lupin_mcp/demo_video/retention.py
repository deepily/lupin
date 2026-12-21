"""
Delete old silent demo videos, and keep the narrated and the PR-listed ones.

A demo video folder is io/demo-videos/<release>/<name>/ and holds video.webm, or for a process explainer
its scene copy. The sweep reads each such folder and sorts it into one tier:

- narrated: the folder holds narrated.mp4. It is always kept.
- listed: the folder holds a file named pr-listed. It is always kept.
- held: a process explainer's folder with words not copied back, notes nobody answered, or a run working in it. It is always kept.
- recent: some file in the folder changed within the age limit. It is kept for now.
- expired: none of the above. The whole folder is deleted.

The pr-listed marker is written by whatever lists a video in a PR to main, at
io/demo-videos/<release>/<name>/pr-listed. It holds one ISO-8601 time. The sweep checks only that
the file exists, so its contents do not matter here.

Age is the newest modification time of any file in the folder. A new recording, a rewritten
narration or a narration running now therefore keeps the folder. A folder with neither video.webm nor a scene copy,
and a symbolic link, are never touched.

The limit is the INI key `demo video silent retention days`. The run is a dry run unless --apply
is given. The sweep refuses to run when the key is missing, not a whole number or below 1. It also refuses
when io/demo-videos is a symbolic link or resolves outside the project root.

The same run clears the saved speech of the process explainer, io/process-explainer/clips. A clip goes once
no video has used it for CLIP_DAYS days. That folder is refused on its own when a link leads it elsewhere.

Usage:
    python -m lupin_mcp.demo_video.retention [--apply]
"""

import argparse
import contextlib
import io
import shutil
import sys
import time
from pathlib import Path

import cosa.utils.util as cu
from cosa.agents.demo_narration.gallery import PR_LISTED_NAME                       # the PR list writes it
from cosa.agents.demo_narration.video_folder import DEMO_DIR, NARRATED_NAME, SCENES_NAME, VIDEO_NAME, is_narrating   # the folder layout
from cosa.agents.process_explainer import notes as chart_notes
from cosa.agents.process_explainer import run_folder as explainer_runs
from cosa.utils.atomic_json import load_json_dict
from cosa.agents.process_explainer import CLIPS_DIR                                 # voices.py saves there
from cosa.config.configuration_manager import ConfigurationManager, MissingConfigKeyError

AGE_KEY        = "demo video silent retention days"
SECONDS_A_DAY  = 86400
CLIP_DAYS      = 90
CLIP_SUFFIXES  = ( ".pcm", ".part" )   # a clip, and one a killed run left half written
TIERS          = ( "narrated", "listed", "held", "recent", "expired" )


def video_folders( root ):
    """
    Find the demo video folders under the demo video root.

    Requires:
        - root is a Path to io/demo-videos

    Ensures:
        - returns the <release>/<name> folders holding video.webm or an explainer's scene copy, sorted
        - skips symbolic links at either level, so nothing outside root is ever reached
        - returns [] when root does not exist
    """
    if not root.is_dir(): return []
    releases = [ path for path in root.iterdir() if path.is_dir() and not path.is_symlink() ]
    folders  = [ path for release in releases for path in release.iterdir() if path.is_dir() and not path.is_symlink() ]
    return sorted( path for path in folders if ( path / VIDEO_NAME ).is_file() or ( path / SCENES_NAME ).is_file() )


def is_held( folder ):
    """
    Say whether a process explainer's folder is kept for its own sake, whatever its age.

    Requires:
        - folder is a Path to a demo video folder

    Ensures:
        - True when a run holds the folder, nobody answered the notes sent about it, or its edited words were not copied back
        - False for every folder with no scene copy, and for one with none of those
    """
    if not ( folder / SCENES_NAME ).is_file(): return False
    run = load_json_dict( folder / explainer_runs.RUN_NAME, default=None )
    return is_narrating( folder ) or chart_notes.is_unanswered( chart_notes.read_notes( folder ) ) or ( run is not None and explainer_runs.words_not_copied_back( folder, run ) )


def tier_of( folder, max_age_days, now ):
    """
    Say which retention tier a demo video folder is in.

    Requires:
        - folder is a Path holding video.webm or an explainer's scene copy
        - max_age_days is a positive whole number; now is a POSIX time

    Ensures:
        - returns "narrated" or "listed" for a folder holding narrated.mp4 or pr-listed, whatever its age
        - else "held" for a folder is_held says is held
        - else "recent" when the newest file is no older than max_age_days, otherwise "expired"
    """
    if ( folder / NARRATED_NAME ).exists(): return "narrated"
    if ( folder / PR_LISTED_NAME ).exists(): return "listed"
    if is_held( folder ): return "held"
    newest = max( path.lstat().st_mtime for path in folder.rglob( "*" ) if not path.is_dir() )
    return "recent" if now - newest <= max_age_days * SECONDS_A_DAY else "expired"


def sweep( root, max_age_days, apply, now ):
    """
    Sort every demo video folder into its tier and delete the expired ones.

    Requires:
        - root is a Path to io/demo-videos
        - now is a POSIX time

    Ensures:
        - returns ( counts, removed, failed ): counts has one number per tier
        - removed names each expired folder, relative to root, that was deleted
        - with apply False nothing is deleted, and removed names what would be
        - failed holds ( name, reason ) for a folder that could not be read or deleted; the others are still swept

    Raises:
        - ValueError when max_age_days is below 1, since that would delete every silent video
    """
    if max_age_days < 1: raise ValueError( f"{AGE_KEY} must be at least 1, got {max_age_days}" )
    counts  = dict.fromkeys( TIERS, 0 )
    removed = []
    failed  = []
    for folder in video_folders( root ):
        name = folder.relative_to( root ).as_posix()
        try:
            tier = tier_of( folder, max_age_days, now )
            counts[ tier ] += 1
            if tier != "expired": continue
            if apply: shutil.rmtree( folder )
        except OSError as error:
            failed.append( ( name, str( error ) ) )
            continue
        removed.append( name )
    return counts, removed, failed


def sweep_clips( folder, apply, now ):
    """
    Delete the saved speech clips that no video has used for CLIP_DAYS days.

    Requires:
        - folder is a Path to io/process-explainer/clips; now is a POSIX time

    Ensures:
        - returns ( kept, removed, failed ): a count, the removed file names, and ( name, reason ) pairs
        - a clip's modification time is its last use, because the voice that reads it sets it
        - half-written files left by a killed run go at the same age
        - with apply False nothing is deleted, and removed names what would be
        - returns ( 0, [], [] ) when folder does not exist; other files, folders and links in it are never touched
    """
    kept, removed, failed = 0, [], []
    if not folder.is_dir(): return kept, removed, failed
    for path in sorted( path for path in folder.iterdir() if path.suffix in CLIP_SUFFIXES and path.is_file() and not path.is_symlink() ):
        try:
            if now - path.stat().st_mtime <= CLIP_DAYS * SECONDS_A_DAY:
                kept += 1
                continue
            if apply: path.unlink()
        except OSError as error:
            failed.append( ( path.name, str( error ) ) )
            continue
        removed.append( path.name )
    return kept, removed, failed


def main( argv=None, config=None, root=None, now=None ):
    """
    Run one sweep and print what it removed.

    Requires:
        - config is a ConfigurationManager, or None to build one from LUPIN_CONFIG_MGR_CLI_ARGS
        - root is the Lupin root, or None for the running checkout

    Ensures:
        - prints one line per expired folder, one per failure, then the tier counts, then one line for the saved clips
        - deletes only with --apply
        - returns 0, or 1 when any folder or clip could not be swept
        - returns 1 and leaves the clips alone when their folder resolves to anything but its own place in the project
        - returns 1 with one refusal line, deleting nothing, when the age key is missing or not a
          whole number of at least 1, or io/demo-videos is a symbolic link or resolves outside the project root
    """
    parser = argparse.ArgumentParser( prog="python -m lupin_mcp.demo_video.retention", description="Delete old silent demo videos." )
    parser.add_argument( "--apply", action="store_true", help="delete; without it the run only lists" )
    args = parser.parse_args( argv )
    if config is None:
        with contextlib.redirect_stdout( io.StringIO() ):   # the manager prints a startup banner that would fill the job log
            config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", silent=True, mute_splainer=True )
    project = Path( root or cu.get_project_root() )
    videos  = project / DEMO_DIR
    if videos.is_symlink() or not videos.resolve().is_relative_to( project.resolve() ):
        print( f"demo video sweep refused: {videos} is a symbolic link or leads outside {project}", file=sys.stderr )
        return 1
    try:
        days = config.get_required( AGE_KEY, silent=True, return_type="int" )
    except ( MissingConfigKeyError, ValueError ) as error:
        print( f"demo video sweep refused: the INI key '{AGE_KEY}' must hold a whole number of days: {error}", file=sys.stderr )
        return 1
    if days < 1:
        print( f"demo video sweep refused: the INI key {AGE_KEY} must be at least 1, got {days}", file=sys.stderr )
        return 1
    counts, removed, failed = sweep( videos, days, args.apply, time.time() if now is None else now )
    verb = "removed" if args.apply else "would remove"
    for name in removed: print( f"{verb} {DEMO_DIR}/{name}" )
    for name, reason in failed: print( f"failed {DEMO_DIR}/{name}: {reason}", file=sys.stderr )
    tally = ", ".join( f"{tier} {counts[ tier ]}" for tier in TIERS )
    print( f"demo video sweep ({'apply' if args.apply else 'dry run'}, {days} days): {tally}; {verb} {len( removed )}, failed {len( failed )}" )

    clips = project / CLIPS_DIR
    if clips.resolve() != project.resolve() / CLIPS_DIR:
        print( f"speech clip sweep refused: {clips} leads to {clips.resolve()}", file=sys.stderr )
        return 1
    kept, old, stuck = sweep_clips( clips, args.apply, time.time() if now is None else now )
    for name, reason in stuck: print( f"failed {CLIPS_DIR}/{name}: {reason}", file=sys.stderr )
    print( f"speech clips ({CLIP_DAYS} days without use): kept {kept}, {verb} {len( old )}, failed {len( stuck )}" )
    return 1 if failed or stuck else 0


if __name__ == "__main__":  # pragma: no cover  # process entry; main() is tested directly
    sys.exit( main() )
