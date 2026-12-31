"""
Publish chosen narrated videos to a public folder on the user's own Google Drive.

A person names each video. Nothing is published without --apply, and --apply refuses while
`video publish to google drive` is off. Anyone with the link can read the folder; only the owner can
write. A second publish replaces the same Drive file, so its link does not change. Takedown deletes
the Drive copy for good, never the local video.

The Drive ids of the folder and of each video are saved in RECORD_REL_PATH. Takedown and close work
from those ids, so a renamed or trashed folder is still found, and both read the result back.

A documentation page asks for a link with a line holding `<!-- public-video: <release>/<name> -->`.
Publishing writes the link on the next line and takedown removes it. Commit the changed pages.

Usage:  python -m cosa.agents.demo_narration.publish publish <release/name> ... [--as <release/name>] [--apply]
        python -m cosa.agents.demo_narration.publish takedown <release/name> ... [--apply]
        python -m cosa.agents.demo_narration.publish close [--apply]

Guide: src/docs/agents/video-publishing-google-drive.md
"""

import argparse
import re
from pathlib import Path
from types import SimpleNamespace

import cosa.utils.util as cu
from cosa.agents.demo_narration import video_folder as folders
from cosa.utils.atomic_json import load_json_dict, write_json_atomic

VIDEO_MIME_TYPE    = "video/mp4"
ENABLED_KEY        = "video publish to google drive"
FOLDER_KEY         = "video drive folder name"
DEFAULT_FOLDER     = "Lupin Public Videos"
TOKEN_KEY          = "podcast drive token path"
DEFAULT_TOKEN_PATH = "/src/conf/keys/google-drive-oauth-token.json"
PODCAST_FOLDER_KEY = "podcast drive folder name"
DEFAULT_PODCASTS   = "Lupin AF Mobile/Podcasts"
RECORD_REL_PATH    = "/src/conf/keys/google-drive-video-ids.json"
FILE_LINK          = "https://drive.google.com/file/d/{file_id}/view"
DOCS_DIR           = "src/docs"
LINK_PREFIX        = "▶ [Watch the video]("
KEY_RE             = re.compile( r"[A-Za-z0-9_-][A-Za-z0-9._-]*/[A-Za-z0-9_-][A-Za-z0-9._-]*" )


class PublishRefused( Exception ):
    """A video, key or setting that must not be published; nothing was sent to Drive."""


def load_settings( config_mgr=None ):
    """
    Read the publishing settings from the INI.

    Ensures:
        - returns { enabled, folder, token_path, podcast_folder }; publishing is off when the key is missing

    Raises:
        - whatever the configuration manager raises
    """
    if config_mgr is None:
        from cosa.config.configuration_manager import ConfigurationManager
        config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return {
        "enabled"        : config_mgr.get( ENABLED_KEY, default=False, return_type="boolean" ),
        "folder"         : config_mgr.get( FOLDER_KEY, default=DEFAULT_FOLDER ),
        "token_path"     : config_mgr.get( TOKEN_KEY, default=DEFAULT_TOKEN_PATH ),
        "podcast_folder" : config_mgr.get( PODCAST_FOLDER_KEY, default=DEFAULT_PODCASTS ),
    }


def check_folder_name( folder, podcast_folder ):
    """
    Refuse a public folder that could expose anything but videos.

    Requires:
        - folder and podcast_folder are folder paths from the INI

    Ensures:
        - returns the folder name, trimmed

    Raises:
        - PublishRefused when folder is empty, has more than one level, or is the podcasts' top folder
    """
    from cosa.utils.drive_publisher import DrivePublisher
    name = folder.strip()
    if not name or "/" in name:
        raise PublishRefused( f"'{FOLDER_KEY}' must name one folder at the top of Drive, got {folder!r}" )
    if name.casefold() in [ level.casefold() for level in DrivePublisher._split_levels( podcast_folder )[ :1 ] ]:
        raise PublishRefused( f"'{FOLDER_KEY}' is the podcasts' folder {name!r}; a public permission there would expose them" )
    return name


def check_key( key ):
    """
    Accept a video key, <release>/<name>.

    Ensures:
        - returns key

    Raises:
        - PublishRefused when key is not two plain path parts
    """
    if KEY_RE.fullmatch( key ) is None:
        raise PublishRefused( f"name a video as <release>/<folder>, got {key!r}" )
    return key


def drive_name( key ):
    """The Drive file name of a video key, the same on every publish."""
    return key.replace( "/", "--" ) + ".mp4"


def video_entry( key, project_root ):
    """
    Describe one video that may be published.

    Requires:
        - key is <release>/<name> under io/demo-videos

    Ensures:
        - returns { key, path, size, title } for a current narrated.mp4

    Raises:
        - PublishRefused when the folder is missing, a narration is running, or narrated.mp4 is absent, a link or out of date
    """
    check_key( key )
    try:
        directory = folders.resolve_folder( key, project_root )
    except ValueError as e:
        raise PublishRefused( f"{key}: {e}" ) from e
    video = directory / folders.NARRATED_NAME
    if video.is_symlink() or not folders.is_narrated( directory ):
        raise PublishRefused( f"{key}: no current {folders.NARRATED_NAME}; only a finished, narrated video is published" )
    if folders.is_narrating( directory ):
        raise PublishRefused( f"{key}: a narration is running" )
    return { "key": key, "path": video, "size": video.stat().st_size, "title": folders.read_title( directory ) }


def marker_for( key ):
    """The comment a documentation page holds to ask for a video's link."""
    return f"<!-- public-video: {key} -->"


def set_video_link( text, key, url ):
    """
    Write or remove a video's link under its marker lines.

    Requires:
        - url is the public link, or None to remove the link

    Ensures:
        - the line after each marker line is the link line when url is given
        - an earlier link line there is replaced, or removed when url is None
        - every other line is unchanged; a marker quoted inside a longer line is not a marker line
    """
    lines, out, index = text.split( "\n" ), [], 0
    while index < len( lines ):
        line = lines[ index ]
        out.append( line )
        index += 1
        if line.strip() != marker_for( key ): continue
        if index < len( lines ) and lines[ index ].startswith( LINK_PREFIX ): index += 1
        if url is not None: out.append( f"{LINK_PREFIX}{url})" )
    return "\n".join( out )


def pages_asking_for( key, project_root ):
    """
    The documentation pages under src/docs that hold the video's marker line.

    Ensures:
        - returns them sorted
    """
    marker = marker_for( key )
    return [ page for page in sorted( ( Path( project_root ) / DOCS_DIR ).rglob( "*.md" ) )
             if marker in ( line.strip() for line in page.read_text( encoding="utf-8" ).split( "\n" ) ) ]


def write_links( key, url, project_root ):
    """
    Put the link in, or take it out of, every page that asks for this video.

    Ensures:
        - returns the pages whose text changed
    """
    changed = []
    for page in pages_asking_for( key, project_root ):
        before = page.read_text( encoding="utf-8" )
        after  = set_video_link( before, key, url )
        if after == before: continue
        page.write_text( after, encoding="utf-8" )
        changed.append( page )
    return changed


def read_record( project_root ):
    """
    Read the saved Drive ids.

    Ensures:
        - returns { "folders": [ id ], "videos": { drive name: { file_id, folder_id, link } } }, empty when there is no file

    Raises:
        - PublishRefused when the file is there and unreadable, so its ids are never overwritten
    """
    path  = Path( project_root + RECORD_REL_PATH )
    saved = load_json_dict( path, default=None )
    if saved is None and path.exists(): raise PublishRefused( f"the saved Drive ids in {path} cannot be read" )
    return { "folders": [], "videos": {}, **( saved or {} ) }


def write_record( project_root, record ):
    """Save the Drive ids, replacing the file whole."""
    write_json_atomic( project_root + RECORD_REL_PATH, record, indent=2 )


def publish_video( publisher, folder_id, entry, key, project_root, record ):
    """
    Upload one video under key's Drive name, replacing that file when it exists.

    Requires:
        - entry came from video_entry; folder_id is the public folder's id; record came from read_record

    Ensures:
        - the saved file id is reused while that file is live, even after its folder was renamed
        - the file's ids and link are saved before any page is written
        - returns { link, replaced, pages }; pages are the documentation pages rewritten

    Raises:
        - DrivePublishError on a Drive failure
    """
    name  = drive_name( key )
    saved = record[ "videos" ].get( name )
    if saved and publisher.file_state( saved[ "file_id" ] ) == "live":
        existing, folder_id = saved[ "file_id" ], saved[ "folder_id" ]
    else:
        existing = publisher.find_file( name, folder_id )
    uploaded = publisher.upload( str( entry[ "path" ] ), VIDEO_MIME_TYPE, folder_id, name=name, file_id=existing, description=entry[ "title" ] )
    record[ "videos" ][ name ] = { "file_id": uploaded[ "file_id" ], "folder_id": folder_id, "link": uploaded[ "web_view_link" ] }
    write_record( project_root, record )
    pages = write_links( key, uploaded[ "web_view_link" ], project_root )
    return { "link": uploaded[ "web_view_link" ], "replaced": existing is not None, "pages": pages }


def _plan_publish( args, settings, project_root ):
    """
    Check every key before anything is sent, and print what would go public.

    Ensures:
        - returns [ ( entry, target key ) ]; a video is published under --as when that is given

    Raises:
        - PublishRefused when any one video or key is refused, or --as is given with several videos
    """
    if args.as_key and len( args.keys ) != 1: raise PublishRefused( "--as takes exactly one video" )
    if args.as_key: check_key( args.as_key )
    plan = [ ( video_entry( key, project_root ), args.as_key or key ) for key in args.keys ]
    print( f"Public folder '{settings[ 'folder' ]}': anyone with the link can read it." )
    for entry, target in plan:
        print( f"- {entry[ 'key' ]}: {entry[ 'path' ]} ({entry[ 'size' ]} bytes)" )
        print( f"    Drive file {drive_name( target )}, title: {entry[ 'title' ]}" )
        for page in pages_asking_for( target, project_root ):
            print( f"    link goes into {page.relative_to( project_root )}" )
    return plan


def _publish( args, settings, project_root, make_publisher ):
    """Run `publish`; return the exit code."""
    plan = _plan_publish( args, settings, project_root )
    if not args.apply:
        print( "Dry run: nothing was sent to Drive." )
        return 0
    record    = read_record( project_root )
    publisher = make_publisher( settings[ "drive" ] )
    folder_id = next( ( saved for saved in reversed( record[ "folders" ] ) if publisher.file_state( saved ) == "live" ), None )
    if folder_id is None: folder_id = publisher.ensure_folder( settings[ "folder" ], parent_id="root" )
    if folder_id not in record[ "folders" ]:
        record[ "folders" ].append( folder_id )
        write_record( project_root, record )      # saved before it is shared, so close can always find it
    if publisher.share_with_anyone( folder_id ): print( "Folder is now readable by anyone with the link." )
    for entry, target in plan:
        done = publish_video( publisher, folder_id, entry, target, project_root, record )
        print( f"{'Replaced' if done[ 'replaced' ] else 'Published'} {entry[ 'key' ]}: {done[ 'link' ]}" )
        for page in done[ "pages" ]: print( f"    wrote the link into {page.relative_to( project_root )} (commit it)" )
    return 0


def _known_folders( publisher, settings, record ):
    """The saved public folder ids, plus the folder found by the configured name."""
    found = publisher.find_root_folder( settings[ "folder" ] )
    return record[ "folders" ] + ( [ found ] if found and found not in record[ "folders" ] else [] )


def _delete_and_check( publisher, file_id ):
    """
    Delete one Drive file and read back that it is gone.

    Ensures:
        - returns None when this call deleted it and Drive then answered 404, else why that is not proven
    """
    from cosa.utils.drive_publisher import DrivePublishError
    try:
        publisher.delete_file( file_id )
        state = publisher.file_state( file_id )
    except DrivePublishError as e:
        return str( e )
    return None if state is None else f"Drive still holds it ({state})"


def _takedown( args, settings, project_root, make_publisher ):
    """Run `takedown`; return the exit code."""
    for key in args.keys: check_key( key )
    if not args.apply:
        for key in args.keys: print( f"Would delete {drive_name( key )} from Drive and remove its links." )
        print( "Dry run: nothing was changed." )
        return 0
    record    = read_record( project_root )
    publisher = make_publisher( settings[ "drive" ] )
    folder_ids, failed = _known_folders( publisher, settings, record ), False
    for key in args.keys:
        name  = drive_name( key )
        saved = record[ "videos" ].get( name )
        ids   = [ saved[ "file_id" ] ] if saved else []
        ids  += [ found for found in ( publisher.find_file( name, folder ) for folder in folder_ids ) if found and found not in ids ]
        if not ids:
            print( f"NOT PROVEN {key}: no saved id and no file of that name was found. Nothing was changed; check Drive." )
            failed = True
            continue
        problems = [ ( file_id, why ) for file_id in ids if ( why := _delete_and_check( publisher, file_id ) ) ]
        for file_id, why in problems: print( f"NOT PROVEN {key}: {why}. It may still be public: {FILE_LINK.format( file_id=file_id )}" )
        if problems:
            failed = True
            continue
        record[ "videos" ].pop( name, None )
        write_record( project_root, record )
        print( f"Deleted {key} from Drive, and Drive no longer has it." )
        for page in write_links( key, None, project_root ): print( f"    removed the link from {page.relative_to( project_root )} (commit it)" )
    return 1 if failed else 0


def _close( args, settings, project_root, make_publisher ):
    """
    Run `close`; return the exit code.

    Ensures:
        - returns 0 only when every known folder, and every saved video still on Drive, reads back with no public permission
    """
    from cosa.utils.drive_publisher import FOLDER_LINK_TEMPLATE, DrivePublishError
    if not args.apply:
        print( "Would remove public access to the video folder. Dry run: nothing was changed." )
        return 0
    record    = read_record( project_root )
    publisher = make_publisher( settings[ "drive" ] )
    folder_ids, removed, problems = _known_folders( publisher, settings, record ), 0, []
    if not folder_ids: problems.append( f"no saved folder id and no folder named '{settings[ 'folder' ]}' was found" )
    for folder_id in folder_ids:
        link = FOLDER_LINK_TEMPLATE.format( folder_id=folder_id )
        try:
            removed += publisher.unshare_anyone( folder_id )
            if publisher.public_permission_count( folder_id ): problems.append( f"the folder is still public: {link}" )
        except DrivePublishError as e:
            problems.append( f"{e}. Check the folder: {link}" )
    for name, saved in record[ "videos" ].items():
        link = FILE_LINK.format( file_id=saved[ "file_id" ] )
        try:
            if publisher.file_state( saved[ "file_id" ] ) and publisher.public_permission_count( saved[ "file_id" ] ):
                problems.append( f"{name} is still public: {link}" )
        except DrivePublishError as e:
            problems.append( f"{e}. Check the video: {link}" )
    print( f"Removed {removed} public permission(s)." )
    for problem in problems: print( f"NOT PROVEN: {problem}" )
    if not problems: print( "Read back: nothing this command published is public." )
    return 1 if problems else 0


def main( argv=None, settings=None, make_publisher=None, project_root=None ):
    """
    Publish, take down or close off videos.

    Ensures:
        - returns 0 on success; 2 when refused, with nothing sent to Drive; 1 when Drive failed
        - takedown and close return 1 when Drive cannot show that public access is gone, printing the link
        - without --apply nothing is sent to Drive and no Google module is imported
        - `publish --apply` is refused while publishing is off; takedown and close work with it off
    """
    parser   = argparse.ArgumentParser( description="Publish narrated videos to a public Google Drive folder." )
    commands = parser.add_subparsers( dest="command", required=True )
    publish  = commands.add_parser( "publish", help="upload videos, or update ones already there" )
    takedown = commands.add_parser( "takedown", help="delete the Drive copy of videos" )
    close    = commands.add_parser( "close", help="remove public access to the whole folder" )
    publish.add_argument( "keys", nargs="+", metavar="release/name" )
    publish.add_argument( "--as", dest="as_key", help="publish onto this earlier video's link" )
    takedown.add_argument( "keys", nargs="+", metavar="release/name" )
    for command in ( publish, takedown, close ):
        command.add_argument( "--apply", action="store_true", help="do it; without this it is a dry run" )
    args = parser.parse_args( argv )

    from cosa.agents.podcast_generator import drive_hook
    from cosa.utils.drive_publisher import DrivePublishError
    root = project_root or cu.get_project_root()
    run  = { "publish": _publish, "takedown": _takedown, "close": _close }[ args.command ]
    try:
        if settings is None: settings = load_settings()
        settings = dict( settings, folder=check_folder_name( settings[ "folder" ], settings[ "podcast_folder" ] ) )
        settings[ "drive" ] = SimpleNamespace( drive_folder_name=settings[ "folder" ], drive_token_path=settings[ "token_path" ] )
        if args.command == "publish" and args.apply and not settings[ "enabled" ]:
            raise PublishRefused( f"publishing is off: set '{ENABLED_KEY} = true' in lupin-app.ini" )
        return run( args, settings, root, make_publisher or drive_hook._make_publisher )
    except PublishRefused as e:
        print( f"Refused: {e}" )
        return 2
    except DrivePublishError as e:
        print( f"Drive failed: {e}" )
        return 1


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit( main() )
