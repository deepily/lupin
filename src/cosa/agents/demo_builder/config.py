"""Settings for the demo builder job, read from lupin-app.ini."""

import contextlib
import sys
from dataclasses import dataclass

from cosa.agents.shared.config_loader import load_dataclass_from_ini, model_field
from cosa.utils.csv_text import split_csv

LONGEST = 3600   # seconds; a longer demo video is a mistyped setting or answer
KEY_MAP = {
    "model"                  : "demo builder model",
    "max_turns"              : "demo builder max turns",
    "max_facets"             : "demo builder max facets",
    "max_extras"             : "demo builder max extras",
    "max_brief_characters"   : "demo builder max brief characters",
    "max_card_rounds"        : "demo builder max card rounds",
    "card_timeout_seconds"   : "demo builder card timeout seconds",
    "script_card_asks"       : "demo builder script card asks",
    "max_scene_tries"        : "demo builder max scene tries",
    "replay_timeout_seconds" : "demo builder replay timeout seconds",
    "audiences"              : "demo builder audiences",
    "length_targets_seconds" : "demo builder length targets seconds",
}


# A card question needs at least two options and takes at most twenty; the notification model refuses others.
MIN_OPTIONS, MAX_OPTIONS = 2, 20


def _offered( entries, key ):
    """
    Check that a setting gives a card question a number of options it can show.

    Ensures:
        - returns entries unchanged

    Raises:
        - ValueError naming the key when there are fewer than two or more than twenty
    """
    if not MIN_OPTIONS <= len( entries ) <= MAX_OPTIONS:
        raise ValueError( f"'{key}' needs {MIN_OPTIONS} to {MAX_OPTIONS} entries for the card, got {len( entries )}" )
    return entries


@dataclass
class DemoBuilderConfig:
    """
    What the demo builder reads from lupin-app.ini.

    Requires:
        - model is a model id or tier name; audiences and length_targets_seconds are comma-separated lists

    Ensures:
        - model has no default in code: the INI file is the only place it is set
    """

    model                  : str = model_field( "demo builder model" )
    max_turns              : int = 12
    max_facets             : int = 8
    max_extras             : int = 3
    max_brief_characters   : int = 4000
    max_card_rounds        : int = 2
    card_timeout_seconds   : int = 600
    script_card_asks       : int = 6
    max_scene_tries        : int = 3
    replay_timeout_seconds : int = 300
    audiences              : str = "engineers,operators,executives,new users"
    length_targets_seconds : str = "60,120,180,300"

    def audience_list( self ):
        """
        The audiences the card offers.

        Ensures:
            - returns the non-blank entries of audiences, in order

        Raises:
            - ValueError when there are fewer than two or more than twenty
        """
        return _offered( split_csv( self.audiences ), KEY_MAP[ "audiences" ] )

    def length_list( self ):
        """
        The length targets the card offers, in seconds.

        Ensures:
            - returns the entries of length_targets_seconds as ints, in order

        Raises:
            - ValueError when an entry is not a whole number from 1 to 3600, or there are fewer than two or more than twenty
        """
        lengths = _offered( [ int( entry ) for entry in split_csv( self.length_targets_seconds ) ], KEY_MAP[ "length_targets_seconds" ] )
        if any( not 1 <= length <= LONGEST for length in lengths ):
            raise ValueError( f"'demo builder length targets seconds' needs whole numbers from 1 to {LONGEST}, got {self.length_targets_seconds!r}" )
        return lengths


def load_config( config_mgr=None, debug=False ):
    """
    Read the demo builder settings.

    Requires:
        - config_mgr has the ConfigurationManager get and get_required methods, or is None to use the process's own

    Ensures:
        - returns a DemoBuilderConfig; settings absent from the INI take the dataclass defaults
        - building the process's own manager writes its banner to stderr, never stdout

    Raises:
        - MissingConfigKeyError when 'demo builder model' is absent or blank
    """
    if config_mgr is None:
        from cosa.config.configuration_manager import ConfigurationManager
        with contextlib.redirect_stdout( sys.stderr ): config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return load_dataclass_from_ini( DemoBuilderConfig, config_mgr, KEY_MAP, debug=debug, silent=True )
