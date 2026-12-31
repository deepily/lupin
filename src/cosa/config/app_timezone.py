"""
The one reader of the `app timezone` key.

The zone comes from configuration and from nowhere else. Nothing here offers a default.
No caller may supply one. A key that is missing, blank or not an IANA zone name stops the caller.
"""
import contextlib
import datetime
import io
import sys
import zoneinfo

from cosa.utils.edt_timestamp import format_outreach_ts

APP_TIMEZONE_KEY             = "app timezone"
ARBITER_JOURNAL_TIMEZONE_KEY = "arbiter journal local timezone"


class InvalidAppTimezoneError( ValueError ):
    """Raised when a zone key holds a value that is not an IANA zone name."""


def get_zone_for_key( config_mgr, key ) -> str:
    """
    Read a configured IANA zone name from the given key.

    Requires:
        - config_mgr is a ConfigurationManager
        - key names a zone in the resolved config block

    Ensures:
        - Returns the IANA zone name configured under key
        - Never returns a code default

    Raises:
        - MissingConfigKeyError if the key is absent or blank in the resolved block
        - InvalidAppTimezoneError if the value is not a zone name zoneinfo knows
    """
    name = config_mgr.get_required( key ).strip()
    try:
        zoneinfo.ZoneInfo( name )
    except ( zoneinfo.ZoneInfoNotFoundError, ValueError ) as e:
        raise InvalidAppTimezoneError(
            f"Key [{key}] in block [{config_mgr.config_block_id}] is [{name}], not an IANA zone name: {e}"
        ) from e
    return name


def get_app_timezone( config_mgr ) -> str:
    """
    Read the configured user time zone name.

    Requires:
        - config_mgr is a ConfigurationManager

    Ensures:
        - Returns the IANA zone name configured under `app timezone`

    Raises:
        - MissingConfigKeyError if the key is absent or blank in the resolved block
        - InvalidAppTimezoneError if the value is not a zone name zoneinfo knows
    """
    return get_zone_for_key( config_mgr, APP_TIMEZONE_KEY )


def get_app_zone( config_mgr ) -> zoneinfo.ZoneInfo:
    """
    Read the configured user time zone as a ZoneInfo.

    Requires:
        - config_mgr is a ConfigurationManager

    Ensures:
        - Returns the ZoneInfo for the zone get_app_timezone names

    Raises:
        - MissingConfigKeyError if the key is absent or blank in the resolved block
        - InvalidAppTimezoneError if the value is not a zone name zoneinfo knows
    """
    return zoneinfo.ZoneInfo( get_app_timezone( config_mgr ) )


def process_config_mgr( started_config_mgr ):
    """
    Return the app's ConfigurationManager, loading the process configuration before startup.

    `lupin_app.main.config_mgr` stays None until the app's startup runs, and a notification built in
    a test process or a smoke block never runs it. The manager is a singleton, so inside the app both
    routes give the same object. The zone is still read by `get_app_timezone`, from configuration only.

    Requires:
        - started_config_mgr is the app's ConfigurationManager, or None before startup
        - when it is None, LUPIN_CONFIG_MGR_CLI_ARGS names a loadable configuration

    Ensures:
        - Returns started_config_mgr unchanged when it is not None
        - Otherwise returns the process ConfigurationManager, with its start-up banner on stderr, never stdout

    Raises:
        - ValueError if it is None and no configuration is loaded
    """
    if started_config_mgr is not None: return started_config_mgr
    from cosa.config.configuration_manager import ConfigurationManager
    with contextlib.redirect_stdout( sys.stderr ):
        return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def format_app_time( value, config_mgr=None ) -> str:
    """
    Render a time for a person to read, "YYYY.MM.DD at HH:MM:SS" in the app timezone.

    It is for message text only. Stored values and API fields keep their ISO form.

    Requires:
        - value is an aware datetime, an ISO-8601 string with an offset, or anything else
        - config_mgr is a ConfigurationManager, or None for the process configuration

    Ensures:
        - an aware time is returned converted to the `app timezone` zone
        - a naive time, a value that is not a time, and a zone that cannot be read come back as they are,
          a datetime in its ISO form
        - prints nothing, even when this call is the first to load the configuration
        - never raises, so a bad time or a missing configuration cannot stop the message that carries it
    """
    raw = value.isoformat() if isinstance( value, datetime.datetime ) else str( value )
    try:
        moment = datetime.datetime.fromisoformat( raw )
        if moment.tzinfo is None: return raw
        if config_mgr is None:
            from cosa.config.configuration_manager import ConfigurationManager
            # A caller's own output is read by programs and tests, so the loader's banner is dropped.
            with contextlib.redirect_stdout( io.StringIO() ):
                config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", silent=True )
        return format_outreach_ts( moment, get_app_zone( config_mgr ) )
    except Exception:
        return raw


def get_arbiter_journal_timezone( config_mgr ) -> str:
    """
    Read the configured zone the arbiter journal and outreach timestamps use.

    Requires:
        - config_mgr is a ConfigurationManager

    Ensures:
        - Returns the IANA zone name configured under `arbiter journal local timezone`

    Raises:
        - MissingConfigKeyError if the key is absent or blank in the resolved block
        - InvalidAppTimezoneError if the value is not a zone name zoneinfo knows
    """
    return get_zone_for_key( config_mgr, ARBITER_JOURNAL_TIMEZONE_KEY )


def read_arbiter_journal_timezone() -> str:
    """
    Read the arbiter journal zone from the process configuration.

    For callers that hold no config manager, such as a module-level log function.

    Requires:
        - LUPIN_CONFIG_MGR_CLI_ARGS names a loadable configuration

    Ensures:
        - Returns the IANA zone name configured under `arbiter journal local timezone`

    Raises:
        - ValueError if no configuration is loaded
        - MissingConfigKeyError if the key is absent or blank
        - InvalidAppTimezoneError if the value is not a zone name zoneinfo knows
    """
    from cosa.config.configuration_manager import ConfigurationManager
    return get_arbiter_journal_timezone( ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) )
