"""
Render an epoch as the time a person reads, for scripts the system Python runs.

The app's own formatter is used when it can be imported and can read the time zone.
Otherwise the time is shown in UTC and says so. Only the standard library is needed to import this module.
"""
import datetime
import os
import sys


def format_epoch( epoch ):
    """
    Render an epoch in seconds as the time a person reads.

    Requires:
        - epoch is a number of seconds since the Unix epoch
    Ensures:
        - returns "YYYY.MM.DD at HH:MM:SS" in the app timezone when LUPIN_ROOT and the configuration can be read
        - otherwise returns "YYYY.MM.DD at HH:MM:SS UTC"
    """
    moment = datetime.datetime.fromtimestamp( epoch, datetime.timezone.utc )
    in_utc = moment.strftime( "%Y.%m.%d at %H:%M:%S UTC" )
    root   = os.environ.get( "LUPIN_ROOT" )
    if root is None: return in_utc
    source = os.path.join( root, "src" )
    if source not in sys.path: sys.path.insert( 0, source )
    try:
        from cosa.config.app_timezone import format_app_time
    except ImportError:
        return in_utc
    shown = format_app_time( moment )
    return in_utc if shown == moment.isoformat() else shown    # the helper gives the ISO form back when it cannot read the zone
