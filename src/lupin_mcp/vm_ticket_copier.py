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

Close-forward follows Rick's ruling of 8 Dec 2026: "a ticket closed on the VM first should be propagated to
the Dev copy". When a VM original is closed and its dev copy is still open, a run closes the copy the same way.
It does so once and notes it in closes.json. The close names the VM row in a `vm_row` receipt and quotes that
row's own receipts in its reason.

Usage:
    python -m lupin_mcp.vm_ticket_copier
    python -m lupin_mcp.vm_ticket_copier --dry-run      # list what a run would copy and close, write nothing

Exit codes: 0 finished clean; 1 could not reach the VM or the dev key; 2 finished with rows refused.
3 means switched off (`cron job vm-ticket-copier enabled` is not true); 4 means another run holds the lock.
"""
import argparse
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from cosa.config.app_timezone import format_app_time
from cosa.repo.symindex import librarian_tick as config_io
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.rest import task_store_rules as rules
from cosa.utils.csv_text import split_csv
from lupin_cli.claude_code.hooks.lib import task_store_client
from lupin_mcp.vm_access import VmAccessError, open_tunnel, vm_env, vm_key

ENABLED_KEY      = "cron job vm-ticket-copier enabled"
FILER_KEY        = "vm ticket copier filer persona"
PROJECT_KEY      = "vm ticket copier project"
PORT_KEY         = "vm ticket copier tunnel port"
KEY_FILE_KEY     = "vm ticket copier vm key file"
DEFAULT_FILER    = "mr radio"
DEFAULT_PROJECTS = ( "lupin", )
DEFAULT_PORT     = 18799
DEFAULT_KEY_FILE = "/mnt/lupin-data/lupin/src/conf/keys/notification-api-claude-code-dev"
DEV_API_BASE     = "http://localhost:7999"
STATE_NAME       = "state.json"
LOCK_NAME        = "run.lock"
LEDGER_NAME      = "closes.json"
CLOSE_ON         = rules.TERMINAL_STATUSES
REASON_LIMIT     = 4000
PAGE_LIMIT       = 500
CURSOR_MARGIN    = timedelta( minutes=5 )
HTTP_TIMEOUT     = 30

EXIT_OK          = 0
EXIT_UNREACHABLE = 1
EXIT_REFUSALS    = 2
EXIT_DISABLED    = 3
EXIT_LOCKED      = 4


class CopierError( VmAccessError ):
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
    header = ( f"Copied from test VM row {row[ 'id' ]} by {rules.VM_PROPAGATOR_TOOL} at {format_app_time( now )}. "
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
    Pair each unrecorded VM original with its dev copy, when either of the two is closed.

    Requires:
        - vm and dev are ( settings, key ) pairs; ledger maps a VM row id to its record
        - client is the task-store client module, or a stand-in with its query_all_pages and query_tasks

    Ensures:
        - returns [ ( VM row, dev row ) ] over the configured projects, VM rows read from the start
        - a VM row that is itself a copy (it has an origin_ref) is left alone
        - the dev copy is the row whose origin_ref equals "vm:<VM id>" exactly
        - a pair is returned when the copy is closed, or when the VM row is closed (close_rows decides which
          side to write); a VM row with no copy on dev is left alone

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
            if copy is not None and ( copy[ "status" ] in CLOSE_ON or row[ "status" ] in CLOSE_ON ): pairs.append( ( row, copy ) )
    return pairs


def close_reason( copy, events, side="dev" ):
    """
    Say why a row on the other store is closed, quoting the receipts that closed its partner.

    Requires:
        - copy is the closed row; events is its event list, oldest first
        - side is "dev" when copy is the dev row (closing the VM original), "vm" when it is the VM original
          (closing the dev copy)

    Ensures:
        - opens with DEV_CLOSE_PREFIX for side "dev" and VM_CLOSE_PREFIX for side "vm", each naming copy and its status
        - quotes the receipts and reason of the newest event that moved the row to its status
        - says "none" for either one the event lacks, or when there is no such event
        - at most REASON_LIMIT characters
    """
    closing  = [ e for e in events if str( e.get( "transition" ) ).endswith( f"->{copy[ 'status' ]}" ) ]
    event    = closing[ -1 ] if closing else { }
    receipts = event.get( "receipt_refs" )
    opening  = ( rules.DEV_CLOSE_PREFIX.format( dev_row=copy[ "id" ], status=copy[ "status" ] ) if side == "dev"
                 else rules.VM_CLOSE_PREFIX.format( vm_row=copy[ "id" ], status=copy[ "status" ] ) )
    label    = "Dev" if side == "dev" else "VM"
    return ( opening + f"{json.dumps( receipts, sort_keys=True ) if receipts else 'none'}. "
             f"{label} reason: {event.get( 'reason' ) or 'none'}" )[ :REASON_LIMIT ]


def close_rows( pairs, vm, dev, filer, ledger_path, now, out, client=task_store_client ):
    """
    Close the open side of each pair the way the other side closed, and record it.

    Requires:
        - pairs is find_closes' answer; client has the task-store client's task_events and transition_task

    Ensures:
        - returns { closed, already, refused, forwarded }: closed is a 200 closing a VM original; already is a
          pair closed on both sides; forwarded is a 200 closing a dev copy whose VM original closed first;
          refused is any other answer to either write
        - a VM original is closed with a `dev_row` receipt naming the dev copy; a dev copy is closed with a
          `vm_row` receipt naming the VM original; both file as "<filer> (vm-propagator)"
        - closed, already-closed and forwarded rows are written to the ledger one at a time, so they are not sent again
        - a refused row is left out of the ledger, so the next run asks again

    Raises:
        - CopierError when either server cannot be reached, or dev does not give the row's events
    """
    counts = { "closed": 0, "already": 0, "refused": 0, "forwarded": 0 }
    ledger = load_json_dict( ledger_path )
    actor  = rules.filer_created_by( filer, rules.VM_PROPAGATOR_TOOL )
    for row, copy in pairs:
        closed_status = copy[ "status" ]
        if row[ "status" ] in rules.TERMINAL_STATUSES and copy[ "status" ] in rules.TERMINAL_STATUSES:
            outcome = "already"
        elif row[ "status" ] in rules.TERMINAL_STATUSES:
            ok, status, body = client.task_events( vm[ 0 ], vm[ 1 ], row[ "id" ] )
            if not ok: raise CopierError( f"GET /api/tasks/{row[ 'id' ]}/events on the VM failed: {status} {str( body )[ :200 ]}" )
            ok, status, body = client.transition_task( dev[ 0 ], dev[ 1 ], copy[ "id" ], {
                "to_status"    : row[ "status" ],
                "actor"        : actor,
                "authority"    : "standing",
                "receipt_refs" : { rules.VM_ROW_RECEIPT_KEY: row[ "id" ] },
                "reason"       : close_reason( row, body[ "events" ], side="vm" ),
            } )
            if status is None: raise CopierError( f"POST /api/tasks/{copy[ 'id' ]}/transition on dev failed: {body.get( 'error' )}" )
            outcome       = "forwarded" if status == 200 else "refused"
            closed_status = row[ "status" ]
        else:
            ok, status, body = client.task_events( dev[ 0 ], dev[ 1 ], copy[ "id" ] )
            if not ok: raise CopierError( f"GET /api/tasks/{copy[ 'id' ]}/events failed: {status} {str( body )[ :200 ]}" )
            ok, status, body = client.transition_task( vm[ 0 ], vm[ 1 ], row[ "id" ], {
                "to_status"    : copy[ "status" ],
                "actor"        : actor,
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
        if outcome == "forwarded": out.write( f"closed dev row {copy[ 'id' ]} as {row[ 'status' ]}, because {origin_ref_for( row )} closed first\n" )
        ledger[ row[ "id" ] ] = { "dev_id": copy[ "id" ], "status": closed_status, "outcome": outcome, "at": now.isoformat() }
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
          already closed N, refused N, closed on dev N`, the last being dev copies whose VM original closed first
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
    out.write( f"vm ticket copier close-back: closed {closes[ 'closed' ]}, already closed {closes[ 'already' ]}, refused {closes[ 'refused' ]}, closed on dev {closes[ 'forwarded' ]}\n" )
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
        - with dev, also lists each open VM row a run would close and each open dev copy it would close because
          its VM original closed first; without it, says close-back is not listed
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
        elif copy[ "status" ] not in rules.TERMINAL_STATUSES: out.write( f"would close dev row {copy[ 'id' ]} as {row[ 'status' ]}, because {origin_ref_for( row )} closed first\n" )
    return EXIT_OK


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
            script, env = vm_env( environ, root )
            key         = vm_key( settings[ "key_file" ], script, env, runner )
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
        except VmAccessError as e:
            out.write( f"vm ticket copier: could not copy: {e}\n" )
            return EXIT_UNREACHABLE


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is tested
    sys.exit( main() )
