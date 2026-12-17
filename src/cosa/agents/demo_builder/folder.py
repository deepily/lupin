"""The demo's own folder under io/demo-videos, a stand-in for the replay runner's."""

import re
import uuid
from pathlib import Path

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.test_suite.demo_recording import RELEASE_KEY, RELEASE_RE

DEMO_ID_RE = re.compile( r"demo-[0-9a-f]{8}" )


def new_demo_id():
    """A fresh demo id: "demo-" and eight hex characters."""
    return f"demo-{uuid.uuid4().hex[ :8 ]}"


def make_demo_folder( release, project_root=None ):
    """
    Create the folder for a new demo.

    Requires:
        - release is the `demo video release` folder name

    Ensures:
        - creates and returns io/demo-videos/<release>/<demo id>/, which did not exist before

    Raises:
        - ValueError when release is not a plain folder name
    """
    if not isinstance( release, str ) or not RELEASE_RE.fullmatch( release ):
        raise ValueError( f"'{RELEASE_KEY}' is not a folder name: {release!r}" )
    directory = Path( folders.demo_root( project_root ) ) / release / new_demo_id()
    directory.mkdir( parents=True )
    return directory


def configured_release( config_mgr=None ):
    """
    The `demo video release` folder name from lupin-app.ini.

    Requires:
        - config_mgr has a ConfigurationManager `get_required` method, or is None to use the process's own

    Ensures:
        - returns the release name, read when called
        - building the process's own manager writes its banner to stderr, never stdout

    Raises:
        - MissingConfigKeyError when the key is absent or blank
    """
    if config_mgr is None:
        import contextlib
        import sys
        from cosa.config.configuration_manager import ConfigurationManager
        with contextlib.redirect_stdout( sys.stderr ): config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return config_mgr.get_required( RELEASE_KEY, silent=True )
