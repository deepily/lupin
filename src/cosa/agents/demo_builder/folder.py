"""The demo's own folder under io/demo-videos, named as the replay runner names it."""

import cosa.utils.util as cu
from cosa.agents.shared.config_loader import required_text
from cosa.agents.test_suite.demo_recording import RELEASE_KEY, RELEASE_RE
from lupin_mcp.demo_video.demo_replay import demo_folder, make_demo_id


def checked_release( release=None, config_mgr=None ):
    """
    The release folder a new demo goes under.

    Requires:
        - release is a folder name, or None to read `demo video release` from lupin-app.ini
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - returns the release name, read when called
        - building the process's own manager writes its banner to stderr, never stdout

    Raises:
        - MissingConfigKeyError when the key is read and is absent or blank
        - ValueError when the release is not a plain folder name
    """
    if release is None: release = required_text( RELEASE_KEY, config_mgr )
    if not isinstance( release, str ) or not RELEASE_RE.fullmatch( release ):
        raise ValueError( f"'{RELEASE_KEY}' is not a folder name: {release!r}" )
    return release


def make_demo_folder( release ):
    """
    Create the folder for a new demo.

    Requires:
        - release is a name checked_release returned

    Ensures:
        - creates and returns io/demo-videos/<release>/<demo id>/, which did not exist before
    """
    directory = demo_folder( cu.get_project_root(), release, make_demo_id() )
    directory.mkdir( parents=True )
    return directory
