"""
Every demo video on disk, for the gallery page and for the list a PR to main carries.

The folder layout and the links are video_folder's. A release's PR list leaves a `pr-listed` file in each
folder it names, which the retention sweep reads as "keep". The links point at this host, so they do not
work anywhere else until the videos are published.

Usage:  python -m cosa.agents.demo_narration.gallery --release <name> [--base-url URL] [--dry-run]
"""

import argparse
import datetime
import json
import time

import cosa.utils.util as cu
from lupin_cli.claude_code.hooks.lib import task_store_client
from cosa.agents.demo_narration import video_folder as folders

PR_LISTED_NAME   = "pr-listed"      # one ISO time; the retention sweep keeps a folder that holds it
DEFAULT_BASE_URL = "http://localhost:7999"
STORE_URL_KEY    = "demo video task store url"
STORE_TIMEOUT    = 5.0
STORE_BUDGET     = 10.0     # seconds of store reading one page load may spend in all; after it, titles fall back to the folder name


def store_title( row_id, project_root=None ):
    """
    A fix row's full title from the task store, for videos recorded before titles were saved.

    Requires:
        - row_id is a full row id

    Ensures:
        - returns the row's title, or None when the store cannot be reached or read
        - never raises
    """
    try:
        from cosa.config.configuration_manager import ConfigurationManager
        settings = { "api_base_url": ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ).get( STORE_URL_KEY, default="" ),
                     "timeout_seconds": STORE_TIMEOUT }
        key = task_store_client.read_api_key( { "LUPIN_ROOT": project_root or cu.get_project_root() } )
        ok, _status, body = task_store_client.get_task( settings, key, row_id )
        return body.get( "title" ) if ok else None
    except Exception:
        return None


def row_id_of( directory ):
    """
    The full ticket id of a video folder, from the timeline its recording wrote.

    Ensures:
        - returns timeline.json's row_id when it is a full row id that starts with the folder's name
        - returns None otherwise, so a hand-made folder gets no ticket link
    """
    try:
        row_id = json.loads( ( directory / folders.TIMELINE ).read_text() )[ "row_id" ]
        if folders.ROW_ID_RE.fullmatch( row_id ) and row_id[ :8 ] == directory.name: return row_id
    except ( OSError, ValueError, KeyError, TypeError ):
        pass
    return None


def list_videos( project_root=None, fetch_title=None, clock=time.monotonic ):
    """
    Every demo video, newest first.

    Ensures:
        - returns one { release, name, feature_demo, explainer, out_of_date, title, narrated, narrating, recorded_at, video_link, narrated_link,
          viewer_link, row_link, narrate_link } for each <release>/<name> folder that holds video.webm or narrated.mp4
        - a process explainer's folder, which also holds its scene copy, is tagged explainer and links its viewer. It has no narrate_link,
          so the page offers no microphone. A folder holding only a preview is not listed
        - out_of_date is True when narrated.mp4 exists but an input is newer, such as words edited after the narration
        - newest is by the recording's mtime, or the narrated file's where there is no recording
        - a folder that resolves outside io/demo-videos is left out
        - title is video_folder.read_title's: title.txt, else the row's store title through fetch_title( row_id ) (default: store_title), else the folder name
        - no store lookup starts after STORE_BUDGET seconds have passed, so the page can overrun it by one lookup's timeout; later untitled videos show their folder name
        - returns [] when there is no demo video folder
    """
    found = []
    if fetch_title is None: fetch_title = lambda row_id: store_title( row_id, project_root )
    started, fetch = clock(), fetch_title
    fetch_title    = lambda row_id: fetch( row_id ) if clock() - started < STORE_BUDGET else None
    for path in folders.demo_root( project_root ).glob( "*/*" ):
        try:
            directory = folders.resolve_folder( f"{path.parent.name}/{path.name}", project_root )
        except ValueError:
            continue
        video, narrated = directory / folders.VIDEO_NAME, directory / folders.NARRATED_NAME
        if not ( video.is_file() or narrated.is_file() ): continue
        made    = ( video if video.is_file() else narrated ).stat().st_mtime
        current = folders.is_narrated( directory )
        viewer  = ( directory / folders.SCENES_NAME ).is_file()
        row_id  = row_id_of( directory )
        is_demo = folders.is_feature_demo( path.name )
        found.append( ( made, {
            "release"       : path.parent.name,
            "name"          : path.name,
            "feature_demo"  : is_demo,
            "explainer"     : viewer,
            "out_of_date"   : narrated.is_file() and not current,
            "title"         : folders.read_title( directory, row_id, fetch_title ),
            "narrated"      : current,
            "narrating"     : folders.is_narrating( directory ),
            "recorded_at"   : datetime.datetime.fromtimestamp( made, datetime.timezone.utc ).isoformat(),
            "video_link"    : folders.view_link( directory, folders.VIDEO_NAME, "Silent", project_root ) if video.is_file() else None,
            "narrated_link" : folders.view_link( directory, folders.NARRATED_NAME, "Narrated", project_root ) if current else None,
            "viewer_link"   : f"[Viewer](/app/explainers/preview?id={path.name})" if viewer else None,
            "row_link"      : f"[{path.name}](/app/tasks/view?row={row_id})" if row_id else None,
            "narrate_link"  : folders.narrate_link( path.name if is_demo else row_id ) if not viewer and ( is_demo or row_id ) else None,
        } ) )
    return [ entry for _made, entry in sorted( found, key=lambda pair: pair[ 0 ], reverse=True ) ]


def _on_host( markdown, base_url ):
    """Put the host in front of a markdown link's path."""
    return markdown.replace( "](", f"]({base_url.rstrip( '/' )}", 1 )


def pr_list( release, base_url, project_root, now, mark=True ):
    """
    The markdown section a PR to main carries for one release's videos.

    Requires:
        - release is a folder name under io/demo-videos; base_url is the host the links point at; now is aware

    Ensures:
        - returns a "## Demo videos" section with one line for each of the release's videos, newest first, linking
          the narrated video when it is current and the recording otherwise, then the ticket when known, and saying the links are dead elsewhere
        - with mark, writes PR_LISTED_NAME holding now into each listed folder that has none
        - a release with no videos gives a section saying so and naming the releases that have some
    """
    from lupin_mcp.reuse_tools import write_once                 # here, so the server does not load it to list videos

    every  = list_videos( project_root, fetch_title=lambda row_id: None )      # the list ignores titles, so it asks no store
    videos = [ video for video in every if video[ "release" ] == release ]
    if not videos:
        others = ", ".join( sorted( { video[ "release" ] for video in every } ) ) or "none"
        return f"## Demo videos\n\nNo demo videos for release {release}. Releases with videos: {others}.\n"
    lines = [ "## Demo videos", "", "Not published yet: these links do not work outside the dev host.", "" ]
    for video in videos:
        link = video[ "narrated_link" ] or video[ "video_link" ] or video[ "viewer_link" ]
        line = f"- `{video[ 'name' ]}` ({'narrated' if video[ 'narrated' ] else 'silent'}): {_on_host( link, base_url )}"
        if video[ "row_link" ]: line += f" · {_on_host( '[ticket](' + video[ 'row_link' ].split( '](', 1 )[ 1 ], base_url )}"
        lines.append( line )
        if mark: write_once( folders.demo_root( project_root ) / release / video[ "name" ] / PR_LISTED_NAME, f"{now.isoformat()}\n".encode() )
    return "\n".join( lines ) + "\n"


def main( argv=None ):
    """
    Print one release's PR list.

    Ensures:
        - prints what pr_list returns for the project root and returns 0; --dry-run writes no marker
    """
    parser = argparse.ArgumentParser( description="Print the demo video list for a PR to main." )
    parser.add_argument( "--release", required=True, help="the release folder under io/demo-videos" )
    parser.add_argument( "--base-url", default=DEFAULT_BASE_URL, help="the host the links point at" )
    parser.add_argument( "--dry-run", action="store_true", help="print the list and write no pr-listed file" )
    args = parser.parse_args( argv )
    now  = datetime.datetime.now( datetime.timezone.utc )
    print( pr_list( args.release, args.base_url, cu.get_project_root(), now, mark=not args.dry_run ), end="" )
    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit( main() )
