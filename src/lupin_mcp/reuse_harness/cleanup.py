"""
The last step of a harness run: remove what a failed run left and record its end.

On the test VM, harness-run has systemd start this after the run's process is gone, however it ended. The run's hold file says whether
there is work: a run that ended well removed it. Logs, reports and trees are kept.
"""
import argparse
import datetime
import json
import os
import sys

from cosa.utils.atomic_json import write_json_atomic
from lupin_mcp.reuse_harness import databases
from lupin_mcp.reuse_harness import hold
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import seat_client
from lupin_mcp.reuse_harness import server

NOT_NEEDED = "not_needed"
DONE       = "done"
FAILED     = "failed"
REFUSED    = "refused"
# What systemd tells a step that runs after a unit: the overall result, how the process ended, and its code or signal.
UNIT_KEYS  = ( "SERVICE_RESULT", "EXIT_CODE", "EXIT_STATUS" )


def stop_seats( run_id ):
    """Stop every process of the seat account and its manager."""
    seat_client.SeatClient().stop_all( run_id )


def remove_server( run_id ):
    """Remove the run's container, then its database, both named from the run id."""
    servers = server.Servers( databases.Databases( databases.maintenance_url() ), image="", sender_key="" )
    servers.stop( { "container" : harness.container_name( run_id ), "db_name" : harness.db_name( run_id ) } )


def clean( run_id, hold_dir, stop=stop_seats, remove=remove_server, runs_now=hold.runs_now ):
    """
    Remove what one run left, when its hold file says there may be something.

    Ensures:
        - returns ( outcome, problems ); problems is empty for the outcomes not_needed and done
        - without the run's hold file nothing is touched, which is not_needed
        - nothing is touched while the run's process is alive, or when the file does not name one; that is refused
        - the seats are not stopped while another run holds the VM, because all runs share the seat account
        - the server is removed even when the seats could not be stopped
        - the hold file is removed only when everything else was; else it stays and the outcome is failed
    """
    path = os.path.join( hold_dir, run_id )
    if not os.path.exists( path ): return NOT_NEEDED, []
    pid = hold.holder_pid( path )
    if pid is None: return REFUSED, [ f"{path} does not name the process of run {run_id}" ]
    if runs_now( pid, run_id ): return REFUSED, [ f"run {run_id} is still running as process {pid}" ]
    problems = []
    waiting  = hold.others( hold_dir, run_id )
    if waiting: problems.append( f"the seats were not stopped, because another run holds the VM: {', '.join( waiting )}" )
    for step in ( [] if waiting else [ stop ] ) + [ remove ]:
        try:
            step( run_id )
        except Exception as error:    # whatever went wrong, the next step must still run and the hold file must stay
            problems.append( f"{type( error ).__name__}: {error}" )
    if problems: return FAILED, problems
    os.remove( path )
    return DONE, []


def write_end( status_dir, run_id, outcome, problems, environ ):
    """
    Write how the run ended to <status_dir>/<run_id>.end.json, in one rename.

    Ensures:
        - returns the record: the run, the time, systemd's three values in lower case, the cleanup's outcome and its problems
        - a cleanup started by hand has no values from systemd, so it keeps those already in the file; with no file they are None
    """
    path  = os.path.join( status_dir, f"{run_id}.end.json" )
    known = { key.lower() : environ.get( key ) for key in UNIT_KEYS }
    if known[ "service_result" ] is None and os.path.exists( path ):
        with open( path, encoding="utf-8" ) as f: before = json.load( f )
        known = { key : before[ key ] for key in known }
    record = { "run" : run_id, "cleaned_at" : datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" ), **known, "cleanup" : outcome, "problems" : problems }
    write_json_atomic( path, record, sort_keys=True )
    return record


def main( argv, environ=None, cleaner=clean ):
    """
    Clean up after one run and record its end.

    Ensures:
        - prints the record; returns 0 when nothing of the run is left, else 1
    """
    parser = argparse.ArgumentParser( prog="python -m lupin_mcp.reuse_harness.cleanup", description="Remove what a failed or stopped harness run left." )
    for flag in ( "--run-id", "--hold-dir", "--status-dir" ): parser.add_argument( flag, required=True )
    args = parser.parse_args( argv )
    outcome, problems = cleaner( args.run_id, args.hold_dir )
    print( json.dumps( write_end( args.status_dir, args.run_id, outcome, problems, os.environ if environ is None else environ ), sort_keys=True ) )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
