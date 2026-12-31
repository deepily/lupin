"""
The job's side of the files it exchanges with the host's run watcher.

The formats are in cosa.utils.host_run_files. This module reads what the host wrote into one view
and writes the two requests. It also reads the run order, the small file or dict a submit names.
"""

import datetime
import json
import os

from cosa.agents.shared.config_loader import required_text
from cosa.utils import host_run_files as files

FOLDER_KEY  = "host run follower folder"
ORDER_KEYS  = ( "arm", "model_id", "frozen_sha", "start_reds" )
CAP_KEYS    = ( "pilot", "cap_working_days" )
# The id used only to check an order's values before the job has its own.
CHECK_ID    = "order"


def _now():
    """The current moment, with its offset."""
    return datetime.datetime.now( datetime.timezone.utc )


def check_order( values ):
    """
    Check the values of a run order and return them complete.

    Requires:
        - values is any object

    Ensures:
        - returns { arm, model_id, frozen_sha, start_reds, pilot, cap_working_days }, pilot False and the cap None when left out
        - the values pass the same check the watcher makes of a start request

    Raises:
        - ValueError naming the first thing wrong
    """
    if not isinstance( values, dict ): raise ValueError( "a run order is a JSON object" )
    unknown = sorted( set( values ) - set( ORDER_KEYS + CAP_KEYS ) )
    missing = sorted( set( ORDER_KEYS ) - set( values ) )
    if unknown or missing: raise ValueError( f"a run order has unknown keys {unknown} and missing keys {missing}" )
    order = { **{ key : values[ key ] for key in ORDER_KEYS }, "pilot" : values.get( "pilot", False ), "cap_working_days" : values.get( "cap_working_days" ) }
    files.build_start_request( CHECK_ID, now=_now(), **order )
    return order


def read_order_file( path ):
    """
    Read a run order from a JSON file.

    Requires:
        - path is the real path of a file, already known to be inside the project

    Ensures:
        - returns what check_order returns for the file's object

    Raises:
        - ValueError when the file cannot be read, is too large, is not JSON, or check_order refuses it
    """
    try:
        with open( path, "rb" ) as f: raw = f.read( files.MAX_REQUEST_BYTES + 1 )
    except OSError as error:
        raise ValueError( f"the run order cannot be read: {error.strerror}" ) from error
    if len( raw ) > files.MAX_REQUEST_BYTES: raise ValueError( f"the run order is over {files.MAX_REQUEST_BYTES} bytes" )
    try:
        values = json.loads( raw.decode( "utf-8" ) )
    except ( ValueError, RecursionError ) as error:
        raise ValueError( "the run order is not JSON" ) from error
    return check_order( values )


# The reason on an accepted stop that means no unit and no hold file: no new end record will come.
NOTHING_LEFT = "nothing_left"


class HostRunFiles:
    """The host port of the follower job: the requests folder and the status folder."""

    def __init__( self, folder=None, now=_now ):
        """
        Remember where the two folders are.

        Requires:
            - folder holds requests/ and status/, or is None for the INI key
            - now() returns the current moment with its offset

        Ensures:
            - nothing is read or written yet
        """
        folder            = required_text( FOLDER_KEY ) if folder is None else folder
        self.requests_dir = os.path.join( folder, files.REQUESTS_DIR )
        self.status_dir   = os.path.join( folder, files.STATUS_DIR )
        self.now          = now

    def read( self, run_id ):
        """
        What the host last wrote about one run.

        Ensures:
            - returns { status, end, alive, refusal, nothing_left, watcher }
            - watcher is True when the heartbeat is fresh; alive is None when it is not, and otherwise
              whether the heartbeat lists the run among the active ones
            - refusal is the watcher's reason for refusing the start, or None
            - nothing_left is True when the watcher answered a stop with no unit and no hold file left
            - the stop answer is read before the end record, so an end written first is in the same view

        Raises:
            - HostRunFileError when a file is there and cannot be read
        """
        beat     = files.read_heartbeat( self.status_dir )
        watching = files.is_watching( beat, self.now() )
        answer   = files.read_answer( self.status_dir, run_id, files.START )
        stopped  = files.read_answer( self.status_dir, run_id, files.STOP )
        refused  = answer is not None and answer.get( "outcome" ) == files.REFUSED
        return { "status"  : files.read_status( self.status_dir, run_id ),
                 "end"     : files.read_end( self.status_dir, run_id ),
                 "alive"   : run_id in beat.get( "runs", [ ] ) if watching else None,
                 "refusal" : ( answer.get( "reason" ) or "no reason given" ) if refused else None,
                 "nothing_left" : stopped is not None and stopped.get( "outcome" ) == files.ACCEPTED and stopped.get( "reason" ) == NOTHING_LEFT,
                 "watcher" : watching }

    def request_start( self, run_id, order ):
        """
        Ask the watcher to start a run.

        Requires:
            - order is what check_order returned

        Raises:
            - HostRunFileError for a value the watcher would refuse; OSError when the folder cannot be written
        """
        files.write_request( self.requests_dir, files.build_start_request( run_id, now=self.now(), **order ) )

    def request_stop( self, run_id ):
        """
        Ask the watcher to stop a run, or to clean up after one whose unit is gone.

        Raises:
            - OSError when the folder cannot be written
        """
        files.write_request( self.requests_dir, files.build_stop_request( run_id, self.now() ) )
