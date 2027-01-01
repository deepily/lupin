"""
The files a queue job and the host's run watcher exchange through one shared folder.

The job writes <requests>/<run id>.<verb>.request.json and nothing else. The watcher claims each file, answers in
<status>/<run id>.<verb>.json and rewrites <status>/watcher.heartbeat.json. The run itself writes <run id>.json, and its
cleanup <run id>.end.json. A run id holds no dot, so no two of these names can meet.

Standard library and atomic_json only, because the watcher runs a root-owned copy of these two modules.
"""
import datetime
import json
import os
import re
import stat

from cosa.utils.atomic_json import write_json_atomic

SCHEMA         = 1
START          = "start"
STOP           = "stop"
ACCEPTED       = "accepted"
REFUSED        = "refused"
REQUESTS_DIR   = "requests"
STATUS_DIR     = "status"
HEARTBEAT_NAME = "watcher.heartbeat.json"
ARMS           = ( "everything", "nothing", "crew" )
RUN_ID         = re.compile( r"[a-z0-9][a-z0-9-]{0,39}" )
MODEL_ID       = re.compile( r"[A-Za-z0-9][A-Za-z0-9._:@\[\]-]{0,99}" )
COMMIT         = re.compile( r"[0-9a-f]{40}" )
FILE_NAME      = re.compile( r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}" )
REQUEST_KEYS   = { START : { "schema", "verb", "run_id", "requested_at", "arm", "model_id", "frozen_sha", "start_reds", "pilot", "cap_working_days" },
                   STOP  : { "schema", "verb", "run_id", "requested_at" } }
# A larger request file is refused unread.
MAX_REQUEST_BYTES = 4096
# A start request older than this is refused. A stop request never expires.
START_SECONDS     = 300
# A heartbeat older than this means nothing is watching.
HEARTBEAT_SECONDS = 30
# No run is capped above this many working days.
MAX_CAP_DAYS      = 1000


class HostRunFileError( ValueError ):
    """A file or value the other side must not act on; its text says why, for the job's card."""


def check_run_id( run_id ):
    """Return run_id, or raise when it is not 1 to 40 of a-z, 0-9 and '-', no '-' first."""
    if not ( isinstance( run_id, str ) and RUN_ID.fullmatch( run_id ) ): raise HostRunFileError( f"not a run id: {run_id!r}" )
    return run_id


def check_request( data ):
    """
    Say whether a request may be acted on.

    Ensures:
        - returns data: a dict with the keys of its verb and no others, each of the right type and shape
        - a start request is either a pilot with no cap, or not a pilot with a cap above zero and at most MAX_CAP_DAYS
        - whether the model id and the start-reds file are allowed on this host is not checked here

    Raises:
        - HostRunFileError naming the first thing wrong
    """
    if not isinstance( data, dict ): raise HostRunFileError( "a request is a JSON object" )
    verb = data.get( "verb" )
    if verb not in ( START, STOP ): raise HostRunFileError( f"the verb must be {START} or {STOP}, not {verb!r}" )
    wrong = sorted( set( data ) ^ REQUEST_KEYS[ verb ] )
    if wrong: raise HostRunFileError( f"a {verb} request has keys missing or not known: {wrong}" )
    if data[ "schema" ] != SCHEMA: raise HostRunFileError( f"schema {data[ 'schema' ]!r} is not {SCHEMA}" )
    check_run_id( data[ "run_id" ] )
    _moment( data[ "requested_at" ] )
    if verb == STOP: return data
    if data[ "arm" ] not in ARMS: raise HostRunFileError( f"the arm must be one of {ARMS}, not {data[ 'arm' ]!r}" )
    for key, pattern in ( ( "model_id", MODEL_ID ), ( "frozen_sha", COMMIT ), ( "start_reds", FILE_NAME ) ):
        if not ( isinstance( data[ key ], str ) and pattern.fullmatch( data[ key ] ) ): raise HostRunFileError( f"not a {key}: {data[ key ]!r}" )
    pilot, cap = data[ "pilot" ], data[ "cap_working_days" ]
    if not isinstance( pilot, bool ): raise HostRunFileError( f"pilot must be true or false, not {pilot!r}" )
    if pilot and cap is not None: raise HostRunFileError( "a pilot run has no cap" )
    if not pilot and not ( isinstance( cap, ( int, float ) ) and not isinstance( cap, bool ) and 0 < cap <= MAX_CAP_DAYS ):
        raise HostRunFileError( f"a run that is not a pilot needs cap_working_days above zero and at most {MAX_CAP_DAYS}, not {str( cap )[ :40 ]!s}" )
    return data


def build_start_request( run_id, arm, model_id, frozen_sha, start_reds, now, pilot=False, cap_working_days=None ):
    """
    Build a checked start request.

    Requires:
        - now is a timezone-aware datetime
        - start_reds is a file name in the host's start-reds folder, not a path

    Raises:
        - HostRunFileError as check_request does
    """
    return check_request( { "schema" : SCHEMA, "verb" : START, "run_id" : run_id, "requested_at" : now.isoformat(), "arm" : arm,
                            "model_id" : model_id, "frozen_sha" : frozen_sha, "start_reds" : start_reds, "pilot" : pilot, "cap_working_days" : cap_working_days } )


def build_stop_request( run_id, now ):
    """Build a checked stop request. now is a timezone-aware datetime."""
    return check_request( { "schema" : SCHEMA, "verb" : STOP, "run_id" : run_id, "requested_at" : now.isoformat() } )


def write_request( requests_dir, request ):
    """
    Put a request where the watcher looks, in one rename.

    Ensures:
        - returns the path; a request of the same run and verb that was not yet claimed is replaced

    Raises:
        - HostRunFileError as check_request does; OSError when the folder cannot be written
    """
    check_request( request )
    path = os.path.join( requests_dir, f"{request[ 'run_id' ]}.{request[ 'verb' ]}.request.json" )
    write_json_atomic( path, request, sort_keys=True )
    return path


def read_request( path ):
    """
    Read one request file, trusting nothing about it.

    Ensures:
        - returns the checked request
        - the file is opened without following a link and without waiting on a pipe, and no more than MAX_REQUEST_BYTES is read
        - the run id and verb inside are the ones the file name gives

    Raises:
        - HostRunFileError for a link, anything but a regular file, a file too large, bad JSON or a request check_request refuses
        - FileNotFoundError when there is no file
    """
    try:
        handle = os.open( path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK )
    except FileNotFoundError:
        raise
    except OSError as error:
        raise HostRunFileError( f"the request cannot be opened: {error.strerror}" ) from error
    try:
        if not stat.S_ISREG( os.fstat( handle ).st_mode ): raise HostRunFileError( "the request is not a regular file" )
        raw = os.read( handle, MAX_REQUEST_BYTES + 1 )
    finally:
        os.close( handle )
    if len( raw ) > MAX_REQUEST_BYTES: raise HostRunFileError( f"the request is over {MAX_REQUEST_BYTES} bytes" )
    try:
        data = json.loads( raw.decode( "utf-8" ) )
    except ( ValueError, RecursionError ) as error:
        raise HostRunFileError( "the request is not JSON" ) from error
    check_request( data )
    named = f"{data[ 'run_id' ]}.{data[ 'verb' ]}.request.json"
    if os.path.basename( path ) != named: raise HostRunFileError( f"the file of this request must be named {named}" )
    return data


def is_expired( request, now ):
    """Say whether a start request is too old or too far ahead to act on; a stop never is."""
    return request[ "verb" ] == START and abs( ( now - _moment( request[ "requested_at" ] ) ).total_seconds() ) > START_SECONDS


def write_answer( status_dir, run_id, verb, outcome, now, requested_at=None, reason=None ):
    """
    Write what the watcher did with a request to <status_dir>/<run id>.<verb>.json.

    Requires:
        - verb is one of the two verbs above and outcome one of the two outcomes
        - requested_at is the request's own value, so the job knows which request is answered; None when it could not be read
    """
    write_json_atomic( os.path.join( status_dir, f"{check_run_id( run_id )}.{verb}.json" ),
                       { "schema" : SCHEMA, "run_id" : run_id, "verb" : verb, "outcome" : outcome, "reason" : reason,
                         "requested_at" : requested_at, "answered_at" : now.isoformat() }, sort_keys=True )


def read_answer( status_dir, run_id, verb ):
    """Return the watcher's answer to a start or stop request, or None before there is one."""
    return _read_record( os.path.join( status_dir, f"{check_run_id( run_id )}.{verb}.json" ) )


def read_status( status_dir, run_id ):
    """Return what the run itself last wrote, or None before it has written."""
    return _read_record( os.path.join( status_dir, f"{check_run_id( run_id )}.json" ) )


def read_end( status_dir, run_id ):
    """Return how the run ended and what its cleanup did, or None while there is no such record."""
    return _read_record( os.path.join( status_dir, f"{check_run_id( run_id )}.end.json" ) )


def write_heartbeat( status_dir, now, runs, held, models, start_reds ):
    """
    Say that the watcher is up and what it sees.

    Requires:
        - runs are the run ids whose unit or cleanup unit is active; held are the names of the hold files
        - models and start_reds are what a start request may name
    """
    write_json_atomic( os.path.join( status_dir, HEARTBEAT_NAME ),
                       { "schema" : SCHEMA, "written_at" : now.isoformat(), "runs" : sorted( runs ), "held" : sorted( held ),
                         "models" : sorted( models ), "start_reds" : sorted( start_reds ) }, sort_keys=True )


def read_heartbeat( status_dir ):
    """Return the watcher's last heartbeat, or None when it has never written one."""
    return _read_record( os.path.join( status_dir, HEARTBEAT_NAME ) )


def is_watching( heartbeat, now ):
    """Say whether a heartbeat, or None, shows a watcher at work now."""
    return heartbeat is not None and ( now - _moment( heartbeat[ "written_at" ] ) ).total_seconds() <= HEARTBEAT_SECONDS


def _moment( text ):
    """Read an ISO-8601 time that names its offset, or raise HostRunFileError."""
    try:
        moment = datetime.datetime.fromisoformat( text )
    except ( TypeError, ValueError ) as error:
        raise HostRunFileError( f"not a time: {text!r}" ) from error
    if moment.tzinfo is None: raise HostRunFileError( f"the time names no offset: {text!r}" )
    return moment


def _read_record( path ):
    """
    Read a file of the status folder.

    Ensures:
        - returns None when there is no file

    Raises:
        - HostRunFileError when the file is there and is not a JSON object, or cannot be read: that is never taken for no file
    """
    try:
        with open( path, encoding="utf-8" ) as f: data = json.load( f )
    except FileNotFoundError:
        return None
    except ( OSError, ValueError ) as error:
        raise HostRunFileError( f"{path} cannot be read: {error}" ) from error
    if not isinstance( data, dict ): raise HostRunFileError( f"{path} is not a JSON object" )
    return data
