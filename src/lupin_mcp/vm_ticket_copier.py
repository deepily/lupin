"""
Copy open tickets from the test VM's task store into the dev server's task store.

The test VM's Lupin writes to its own Cloud SQL store, which dev-server managers do not read. Rick copied
tickets across by hand. This tool does it for him. It opens an IAP tunnel to the VM's `:7999`.
It reads the open rows of each configured project changed since that project's last clean read. It files each on
the dev server once, under the project it has on the VM.

Rick's rulings of 5 Dec 2026 decide the shape:
- only open rows of the configured projects that were created on the VM itself; copied VM to dev only, once each
- the lupin project only; tickets of other projects, the kernel builder's included, stay on the VM
  (Rick's ruling of 7 Dec 2026); each copy keeps its VM project name
- each copy names its source row in `origin_ref` ("vm:<uuid>"), and the dev store refuses a second copy (409)
- the priority is copied exactly, P0 included, and the copy is not counted by the ratio gate; the create door
  grants both to a create that names its origin and files as "<persona> (vm-propagator)"
- every copy lands not_approved, so Rick still approves it
- the VM is read with its own existing key, from its key file over the IAP login the tunnel uses

Close-back (Rick's ruling of 7 Dec 2026): the one thing written back to the VM. When a dev
copy is done, dropped or wont_fix, a run closes its VM original the same way, once, and notes it in closes.json. The
close names the dev row in a `dev_row` receipt and quotes that row's own receipts in its reason. A VM store
that refuses it (one not yet deployed with that door) is counted as refused and asked again next run.

Usage:
    python -m lupin_mcp.vm_ticket_copier
    python -m lupin_mcp.vm_ticket_copier --dry-run      # list what a run would copy and close, write nothing

Exit codes: 0 finished clean; 1 could not reach the VM or the dev key; 2 finished with rows refused.
3 means switched off (`cron job vm-ticket-copier enabled` is not true); 4 means another run holds the lock.
"""
import argparse
import contextlib
import fcntl
import json
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

from cosa.repo.symindex import librarian_tick as config_io
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.utils.gcp_project import resolve_gcp_project_id
from cosa.utils.local_port import port_is_free
from cosa.utils.process_group import stop_process_group
from cosa.rest import task_store_rules as rules
from cosa.utils.csv_text import split_csv
from lupin_cli.claude_code.hooks.lib import task_store_client

ENABLED_KEY      = "cron job vm-ticket-copier enabled"
FILER_KEY        = "vm ticket copier filer persona"
PROJECT_KEY      = "vm ticket copier project"
PORT_KEY         = "vm ticket copier tunnel port"
KEY_FILE_KEY     = "vm ticket copier vm key file"
DEFAULT_FILER    = "mr radio"
DEFAULT_PROJECTS = ( "lupin", )
DEFAULT_PORT     = 18799
DEFAULT_KEY_FILE = "/mnt/lupin-data/lupin/src/conf/keys/notification-api-claude-code-dev"
KEY_MARK         = "VM_TICKET_COPIER_KEY="
DEV_API_BASE     = "http://localhost:7999"
VM_APP_PORT      = 7999
GCP_PROJECT_ENV  = "LUPIN_GCP_PROJECT_ID"
STATE_NAME       = "state.json"
LOCK_NAME        = "run.lock"
LEDGER_NAME      = "closes.json"
CLOSE_ON         = rules.TERMINAL_STATUSES
REASON_LIMIT     = 4000
PAGE_LIMIT       = 500
CURSOR_MARGIN    = timedelta( minutes=5 )
TUNNEL_TIMEOUT   = 60
HTTP_TIMEOUT     = 30

EXIT_OK          = 0
EXIT_UNREACHABLE = 1
EXIT_REFUSALS    = 2
EXIT_DISABLED    = 3
EXIT_LOCKED      = 4


class CopierError( RuntimeError ):
    """Raised when the copier cannot reach the VM or a store answers in a way it cannot use."""


def data_dir( root=None ):
    """
    Name the folder that holds the copier's state and lock.

    Ensures:
        - returns <fleet data root>/ticket-copier; nothing is created
    """
    from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
    return os.path.join( str( fleet_data_root( root ) ), "ticket-copier" )


def read_settings( reader=None ):
    """
    Read the copier's settings from the configuration file, fresh.

    Requires:
        - reader is a callable ( key ) returning a string or None, or None for the live disk reader

    Ensures:
        - returns { enabled, filer, projects, port, key_file }; projects is a list, from parse_projects
        - a blank or absent value takes its default; a port that is not a positive integer takes DEFAULT_PORT
    """
    port = config_io.read_stripped( PORT_KEY, str( DEFAULT_PORT ), reader )
    return {
        "enabled" : config_io.read_enabled( reader, key=ENABLED_KEY ),
        "filer"   : config_io.read_stripped( FILER_KEY, DEFAULT_FILER, reader ),
        "projects": parse_projects( config_io.read_stripped( PROJECT_KEY, "", reader ) ),
        "port"    : int( port ) if port.isdigit() and int( port ) > 0 else DEFAULT_PORT,
        "key_file": config_io.read_stripped( KEY_FILE_KEY, DEFAULT_KEY_FILE, reader ),
    }


def parse_projects( text ):
    """
    Read the comma-separated project list of the project key.

    Requires:
        - text is a string

    Ensures:
        - returns the names in order, each stripped, blanks and repeats dropped
        - returns list( DEFAULT_PROJECTS ) when no name is left
    """
    names = [ ]
    for name in split_csv( text ):
        if name not in names: names.append( name )
    return names or list( DEFAULT_PROJECTS )


def read_all_projects( settings, vm, cursors, client ):
    """
    Read every configured project's changed rows from the VM, before anything is written.

    Requires:
        - cursors maps a project to its ISO-8601 cursor; a project absent from it is read from the start

    Ensures:
        - returns [ ( project, rows read, copyable rows ) ], one per project, in the configured order

    Raises:
        - CopierError when any project's read fails, so a run copies nothing unless every read succeeded
    """
    read = [ ]
    for project in settings[ "projects" ]:
        rows = fetch_vm_rows( vm, project, cursors.get( project ), client )
        read.append( ( project, rows, [ r for r in rows if is_copyable( r, project ) ] ) )
    return read


def origin_ref_for( row ):
    """
    Name a VM row as the dev store records it.

    Ensures:
        - returns "vm:<the row's id>"
    """
    return f"{rules.VM_ORIGIN_PREFIX}{row[ 'id' ]}"


def is_copyable( row, project ):
    """
    Say whether a VM row is one Rick ruled should be copied.

    Ensures:
        - True for an open row (not done, dropped or wont_fix) of project that is not itself a copy (no origin_ref)
    """
    return row.get( "project" ) == project and row.get( "status" ) not in rules.TERMINAL_STATUSES and not row.get( "origin_ref" )


def to_create( row, filer, now ):
    """
    Build the dev-store create for one VM row.

    Requires:
        - row is a full serialized VM row; filer is the persona the copier files as; now is an aware datetime

    Ensures:
        - title, project, item class, priority and urgency are the VM row's, priority exactly
        - the body starts with a line naming the VM row, its status and priority, and the copy time
        - correlation_key is the VM row's epic key, or "epic:unassigned" when it has none
        - owner and accountable manager are left empty, because the VM's personas need not exist on dev
        - created_by is "<filer> (vm-propagator)", origin_ref names the VM row, status is not_approved
    """
    header = ( f"Copied from test VM row {row[ 'id' ]} by {rules.VM_PROPAGATOR_TOOL} at {now.isoformat( timespec='seconds' )}. "
               f"VM status {row.get( 'status' )}, VM priority {row.get( 'priority' )}." )
    key    = ( row.get( "correlation_key" ) or "" ).strip()
    return {
        "item_class"      : row[ "item_class" ],
        "title"           : row[ "title" ],
        "project"         : row[ "project" ],
        "body"            : header + ( "\n\n" + row[ "body" ] if row.get( "body" ) else "" ),
        "priority"        : row[ "priority" ],
        "urgency"         : row.get( "urgency" ) or "normal",
        "correlation_key" : key if key.startswith( rules.EPIC_KEY_PREFIX ) else rules.EPIC_KEY_UNASSIGNED,
        "created_by"      : rules.filer_created_by( filer, rules.VM_PROPAGATOR_TOOL ),
        "origin_ref"      : origin_ref_for( row ),
        "status"          : "not_approved",
    }


def fetch_vm_rows( vm, project, since, client=task_store_client ):
    """
    Read every VM row of project that changed since a time, held rows included.

    Requires:
        - vm is a ( settings, key ) pair: the task-store client's settings dict and that server's key; since is an ISO-8601 string, or None for every row
        - client is the task-store client module, or a stand-in with its query_all_pages

    Ensures:
        - pages by offset, PAGE_LIMIT at a time, through the shared pager, until the answer says has_more is false
        - held (not_approved), parked and closed rows are all included (include_terminal=true, hide_parked=false);
          is_copyable drops the closed ones
        - a row that moves between pages mid-read may be read twice; the dev store's 409 absorbs that

    Raises:
        - CopierError when the VM cannot be reached, answers a page with an error, or says has_more on a page with no rows
    """
    # include_terminal is what makes the store send held (not_approved) rows too, and new VM tickets start held.
    params = { "project": project, "include_terminal": "true", "hide_parked": "false" }
    if since: params[ "updated_since" ] = since
    ok, status, body = client.query_all_pages( vm[ 0 ], vm[ 1 ], params, page_size=PAGE_LIMIT )
    if not ok:
        if status is None: raise CopierError( f"GET /api/tasks failed: {body.get( 'error' )}" )
        raise CopierError( f"GET /api/tasks answered {status}: {str( body )[ :200 ]}" )
    if body[ "stalled_at" ] is not None: raise CopierError( f"the VM said has_more at offset {body[ 'stalled_at' ]} but sent no rows" )
    return body[ "tasks" ]


def copy_rows( rows, dev, filer, now, out, client=task_store_client ):
    """
    File each VM row on the dev server once.

    Requires:
        - dev is a ( settings, key ) pair: the task-store client's settings dict and that server's key; client is the task-store client module, or a stand-in with its create_task

    Ensures:
        - returns { copied, already, refused }: a 201, a 409, and any other answer
        - prints one line per copied and per refused row; a refused line carries the server's answer

    Raises:
        - CopierError when the dev server cannot be reached at all
    """
    counts = { "copied": 0, "already": 0, "refused": 0 }
    for row in rows:
        ok, status, body = client.create_task( dev[ 0 ], dev[ 1 ], to_create( row, filer, now ) )
        if status is None: raise CopierError( f"POST /api/tasks failed: {body.get( 'error' )}" )
        if status == 201:
            counts[ "copied" ] += 1
            out.write( f"copied {origin_ref_for( row )} ({row[ 'priority' ]}) {row[ 'title' ][ :60 ]}\n" )
        elif status == 409:
            counts[ "already" ] += 1
        else:
            counts[ "refused" ] += 1
            out.write( f"REFUSED {origin_ref_for( row )}: {status} {str( body.get( 'detail', body ) )[ :300 ]}\n" )
    return counts


def find_closes( settings, vm, dev, ledger, client=task_store_client ):
    """
    Pair each unrecorded VM original with its dev copy, when that copy is closed.

    Requires:
        - vm and dev are ( settings, key ) pairs; ledger maps a VM row id to its record
        - client is the task-store client module, or a stand-in with its query_all_pages and query_tasks

    Ensures:
        - returns [ ( VM row, dev row ) ] over the configured projects, VM rows read from the start
        - a VM row that is itself a copy (it has an origin_ref) is left alone
        - the dev copy is the row whose origin_ref equals "vm:<VM id>" exactly

    Raises:
        - CopierError when either store cannot be read
    """
    pairs = [ ]
    for project in settings[ "projects" ]:
        for row in fetch_vm_rows( vm, project, None, client ):
            if row.get( "origin_ref" ) or row[ "id" ] in ledger: continue
            ref = origin_ref_for( row )
            ok, status, body = client.query_tasks( dev[ 0 ], dev[ 1 ], { "origin_ref": ref, "include_terminal": "true", "hide_parked": "false" } )
            if not ok: raise CopierError( f"GET /api/tasks on dev failed: {status} {str( body )[ :200 ]}" )
            copy = next( ( r for r in body[ "tasks" ] if r.get( "origin_ref" ) == ref ), None )
            if copy is not None and copy[ "status" ] in CLOSE_ON: pairs.append( ( row, copy ) )
    return pairs


def close_reason( copy, events ):
    """
    Say why a VM row is being closed, naming the dev row and quoting its closing receipts.

    Requires:
        - copy is the closed dev row; events is its event list, oldest first

    Ensures:
        - quotes the receipts and reason of the newest event that moved the row to its status
        - says "none" for either one the event lacks, or when there is no such event
        - at most REASON_LIMIT characters
    """
    closing  = [ e for e in events if str( e.get( "transition" ) ).endswith( f"->{copy[ 'status' ]}" ) ]
    event    = closing[ -1 ] if closing else { }
    receipts = event.get( "receipt_refs" )
    return ( rules.DEV_CLOSE_PREFIX.format( dev_row=copy[ "id" ], status=copy[ "status" ] )
             + f"{json.dumps( receipts, sort_keys=True ) if receipts else 'none'}. "
             f"Dev reason: {event.get( 'reason' ) or 'none'}" )[ :REASON_LIMIT ]


def close_rows( pairs, vm, dev, filer, ledger_path, now, out, client=task_store_client ):
    """
    Close each VM original the way its dev copy was closed, and record it.

    Requires:
        - pairs is find_closes' answer; client has the task-store client's task_events and transition_task

    Ensures:
        - returns { closed, already, refused }: a 200, a VM row already closed, and any other answer
        - closed and already-closed rows are written to the ledger one at a time, so they are not sent again
        - a refused row is left out of the ledger, so the next run asks again
        - the close names the dev row in a `dev_row` receipt and files as "<filer> (vm-propagator)"

    Raises:
        - CopierError when either server cannot be reached, or dev does not give the row's events
    """
    counts = { "closed": 0, "already": 0, "refused": 0 }
    ledger = load_json_dict( ledger_path )
    for row, copy in pairs:
        if row[ "status" ] in rules.TERMINAL_STATUSES:
            outcome = "already"
        else:
            ok, status, body = client.task_events( dev[ 0 ], dev[ 1 ], copy[ "id" ] )
            if not ok: raise CopierError( f"GET /api/tasks/{copy[ 'id' ]}/events failed: {status} {str( body )[ :200 ]}" )
            ok, status, body = client.transition_task( vm[ 0 ], vm[ 1 ], row[ "id" ], {
                "to_status"    : copy[ "status" ],
                "actor"        : rules.filer_created_by( filer, rules.VM_PROPAGATOR_TOOL ),
                "authority"    : "standing",
                "receipt_refs" : { rules.DEV_ROW_RECEIPT_KEY: copy[ "id" ] },
                "reason"       : close_reason( copy, body[ "events" ] ),
            } )
            if status is None: raise CopierError( f"POST /api/tasks/{row[ 'id' ]}/transition failed: {body.get( 'error' )}" )
            outcome = "closed" if status == 200 else "refused"
        counts[ outcome ] += 1
        if outcome == "refused":
            out.write( f"REFUSED close of {origin_ref_for( row )}: {status} {str( body.get( 'detail', body ) )[ :300 ]}\n" )
            continue
        if outcome == "closed": out.write( f"closed {origin_ref_for( row )} as {copy[ 'status' ]} (dev row {copy[ 'id' ]})\n" )
        ledger[ row[ "id" ] ] = { "dev_id": copy[ "id" ], "status": copy[ "status" ], "outcome": outcome, "at": now.isoformat() }
        write_json_atomic( ledger_path, indent=2, data=ledger )
    return counts


def run( settings, vm, dev, state_path, now, out, client=task_store_client ):
    """
    Copy once, then close back: file new VM rows on dev, close those whose copy is closed.

    Requires:
        - now is the run's start, an aware datetime
        - vm and dev are ( settings, key ) pairs: the task-store client's settings dict and each server's key; client is the task-store client module or a stand-in

    Ensures:
        - each project has its own cursor in the state's "cursors"; a project with no cursor is read from the start
        - a project's cursor moves to now minus CURSOR_MARGIN only when none of its rows was refused, so a refused
          row is read again; last_clean_run moves only when no row of any project was refused
        - the state's single-project "cursor" of earlier versions is dropped; its project is read again from the
          start once, and the dev store's 409 absorbs the rows already copied
        - prints the summary line `vm ticket copier: read N, copied N, already N, refused N`, totalled over projects
        - the ledger of closes sits beside the state file; prints `vm ticket copier close-back: closed N,
          already closed N, refused N`
        - a refused close counts as a refusal for the exit code and for last_clean_run, and moves no cursor
        - returns EXIT_REFUSALS when any copy or close was refused, else EXIT_OK

    Raises:
        - CopierError when the VM or the dev server cannot be reached
    """
    state   = load_json_dict( state_path )
    cursors = dict( state.get( "cursors" ) or { } )
    totals  = { "read": 0, "copied": 0, "already": 0, "refused": 0 }
    for project, rows, chosen in read_all_projects( settings, vm, cursors, client ):
        counts = copy_rows( chosen, dev, settings[ "filer" ], now, out, client )
        totals[ "read" ] += len( rows )
        for name in counts: totals[ name ] += counts[ name ]
        if not counts[ "refused" ]: cursors[ project ] = ( now - CURSOR_MARGIN ).isoformat()
    out.write( f"vm ticket copier: read {totals[ 'read' ]}, copied {totals[ 'copied' ]}, already {totals[ 'already' ]}, refused {totals[ 'refused' ]}\n" )
    state = { k: v for k, v in state.items() if k != "cursor" }
    state[ "cursors" ] = cursors
    write_json_atomic( state_path, indent=2, data=state )
    ledger_path = os.path.join( os.path.dirname( state_path ), LEDGER_NAME )
    pairs       = find_closes( settings, vm, dev, load_json_dict( ledger_path ), client )
    closes      = close_rows( pairs, vm, dev, settings[ "filer" ], ledger_path, now, out, client )
    out.write( f"vm ticket copier close-back: closed {closes[ 'closed' ]}, already closed {closes[ 'already' ]}, refused {closes[ 'refused' ]}\n" )
    refused = totals[ "refused" ] + closes[ "refused" ]
    if not refused: write_json_atomic( state_path, indent=2, data={ **state, "last_clean_run": now.isoformat() } )
    return EXIT_REFUSALS if refused else EXIT_OK


def preview( settings, vm, state_path, out, client=task_store_client, dev=None ):
    """
    List the VM rows a run would copy and close, writing nothing anywhere.

    Ensures:
        - reads each project from the same cursor a run would; the state file is read and never written
        - prints one line per row a run would send: its origin_ref, priority and title
        - prints the summary line `vm ticket copier (dry run): read N, would copy N; nothing was written`
        - writes nothing to the dev store, so a row already copied there is still listed
        - with dev, also lists each open VM row a run would close; without it, says close-back is not listed
        - returns EXIT_OK

    Raises:
        - CopierError when the VM cannot be reached
    """
    read = read_all_projects( settings, vm, load_json_dict( state_path ).get( "cursors" ) or { }, client )
    for _, _, chosen in read:
        for row in chosen: out.write( f"would copy {origin_ref_for( row )} ({row[ 'project' ]}, {row[ 'priority' ]}) {row[ 'title' ][ :80 ]}\n" )
    out.write( f"vm ticket copier (dry run): read {sum( len( r ) for _, r, _ in read )}, would copy {sum( len( c ) for _, _, c in read )}; nothing was written\n" )
    if dev is None:
        out.write( "vm ticket copier (dry run): close-back not listed, because there is no dev key\n" )
        return EXIT_OK
    ledger = load_json_dict( os.path.join( os.path.dirname( state_path ), LEDGER_NAME ) )
    for row, copy in find_closes( settings, vm, dev, ledger, client ):
        if row[ "status" ] not in rules.TERMINAL_STATUSES: out.write( f"would close {origin_ref_for( row )} as {copy[ 'status' ]} (dev row {copy[ 'id' ]})\n" )
    return EXIT_OK


def vm_key( key_file, script, env, runner=subprocess.run ):
    """
    Read the VM's own API key, the one its api_keys table accepts, from its key file over IAP.

    Requires:
        - key_file is the key file's path on the VM; script is lupin-vm.sh; env carries LUPIN_GCP_PROJECT_ID

    Ensures:
        - runs `lupin-vm.sh run` with a command that prints the file's first line after KEY_MARK
        - returns that line's text after the mark, stripped; it stays in memory and is never printed
        - the script's own log lines on stdout are ignored; only the marked line is read
        - a refusal names the file and quotes stderr only, never stdout, so the key cannot reach a log

    Raises:
        - CopierError when the run fails, times out, or prints no marked line with a value
    """
    command = f"sed -n '1s/^/{KEY_MARK}/p' {shlex.quote( key_file )}"
    try:
        done = runner( [ script, "run", command ], capture_output=True, text=True, timeout=TUNNEL_TIMEOUT, env=env )
    except ( OSError, subprocess.TimeoutExpired ) as e:
        raise CopierError( f"could not read the VM key file {key_file}: {e}" )
    marked = [ line[ len( KEY_MARK ): ].strip() for line in done.stdout.splitlines() if line.startswith( KEY_MARK ) ]
    if done.returncode != 0 or not marked or not marked[ 0 ]:
        raise CopierError( f"could not read the VM key file {key_file}: {done.stderr.strip()[ -200: ] or 'no value'}" )
    return marked[ 0 ]


def port_open( port ):
    """
    Say whether something accepts connections on localhost:port.

    Ensures:
        - True when a TCP connect succeeds within one second, else False; the negation of the shared port_is_free
    """
    return not port_is_free( port )


@contextlib.contextmanager
def open_tunnel( port, script, env=None, popen=subprocess.Popen, ready=port_open, sleep=time.sleep, timeout=TUNNEL_TIMEOUT, killpg=os.killpg, getpgid=os.getpgid ):
    """
    Hold an IAP tunnel from localhost:port to the VM's app port for the length of the block.

    Requires:
        - script is the path of src/scripts/lupin-vm.sh
        - env is the tunnel's environment, which carries LUPIN_GCP_PROJECT_ID, or None to inherit this one
        - killpg and getpgid are the os functions, or stand-ins, handed to the shared group stop

    Ensures:
        - starts `lupin-vm.sh tunnel <port> 7999` and yields once the port accepts connections
        - the tunnel runs in its own process group, and the whole group is stopped when the block ends, however it
          ends, so the gcloud child of the script cannot outlive it and keep the port; the stop is the shared
          stop_process_group: SIGTERM, a 10 s wait, then SIGKILL

    Raises:
        - CopierError when the port is already taken, or the tunnel exits or does not come up within timeout
    """
    if ready( port ): raise CopierError( f"localhost:{port} is already in use, so the tunnel cannot bind it" )
    proc = popen( [ script, "tunnel", str( port ), str( VM_APP_PORT ) ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True, env=env )
    try:
        waited = 0
        while not ready( port ):
            if proc.poll() is not None: raise CopierError( f"the tunnel exited with {proc.returncode}: {( proc.stderr.read() or '' ).strip()[ :300 ]}" )
            if waited >= timeout: raise CopierError( f"the tunnel did not open localhost:{port} within {timeout}s" )
            sleep( 1 ); waited += 1
        yield
    finally:
        stop_process_group( proc, killpg=killpg, getpgid=getpgid )


def main( argv=None, out=None, environ=None, reader=None, root=None, client=task_store_client, runner=subprocess.run, tunnel=open_tunnel, dev_key=None, clock=None ):
    """
    Command line: copy once, if switched on and no other run holds the lock.

    Ensures:
        - returns EXIT_DISABLED without reading anything when the switch is off and --dry-run is not given
        - with --dry-run, runs whatever the switch says and returns preview's code; a missing dev key only
          leaves close-back out of the list
        - returns EXIT_LOCKED when another run holds the lock
        - returns EXIT_UNREACHABLE with the reason printed when the dev key, the GCP project, the secret or the tunnel fails
        - the GCP project comes from the environment, else from src/scripts/cloud-run.env, because cron runs no login shell
        - otherwise returns run's exit code
        - every task-store call goes through client, the shared task-store client module unless a stand-in is given

    Raises:
        - SystemExit from argparse for a bad argument
    """
    parser = argparse.ArgumentParser( description="Copy open tickets from the test VM's task store into the dev store." )
    parser.add_argument( "--dry-run", action="store_true", help="list the rows a run would copy; write nothing to the dev store or the cursor" )
    args     = parser.parse_args( argv )
    out      = out if out is not None else sys.stdout
    environ  = environ if environ is not None else os.environ
    settings = read_settings( reader )
    if not settings[ "enabled" ] and not args.dry_run:
        out.write( f"vm ticket copier: switched off ({ENABLED_KEY} is not true)\n" )
        return EXIT_DISABLED
    folder = data_dir( root )
    os.makedirs( folder, exist_ok=True )
    with open( os.path.join( folder, LOCK_NAME ), "w" ) as lock:
        try: fcntl.flock( lock, fcntl.LOCK_EX | fcntl.LOCK_NB )
        except BlockingIOError:
            out.write( "vm ticket copier: another run holds the lock\n" )
            return EXIT_LOCKED
        try:
            if dev_key is None:
                from lupin_mcp.outbound_api_key import load_outbound_api_key, outbound_key_failure_detail
                dev_key = load_outbound_api_key()
                if dev_key is None and not args.dry_run: raise CopierError( outbound_key_failure_detail( DEV_API_BASE ) )
            checkout = environ.get( "LUPIN_ROOT", "" ) or root or ""
            try: gcp = resolve_gcp_project_id( environ, os.path.join( checkout, "src", "scripts", "cloud-run.env" ) )
            except RuntimeError as e: raise CopierError( str( e ) )
            script = os.path.join( checkout, "src", "scripts", "lupin-vm.sh" )
            env    = dict( environ, **{ GCP_PROJECT_ENV: gcp } )
            key    = vm_key( settings[ "key_file" ], script, env, runner )
            with tunnel( settings[ "port" ], script, env ):
                vm         = ( { "api_base_url": f"http://127.0.0.1:{settings[ 'port' ]}", "timeout_seconds": HTTP_TIMEOUT }, key )
                state_path = os.path.join( folder, STATE_NAME )
                dev        = None if dev_key is None else ( { "api_base_url": DEV_API_BASE, "timeout_seconds": HTTP_TIMEOUT }, dev_key )
                if args.dry_run:
                    code = preview( settings, vm, state_path, out, client, dev )
                else:
                    now  = clock() if clock else datetime.now( timezone.utc )
                    code = run( settings, vm, dev, state_path, now, out, client )
            return code
        except CopierError as e:
            out.write( f"vm ticket copier: could not copy: {e}\n" )
            return EXIT_UNREACHABLE


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is tested
    sys.exit( main() )
