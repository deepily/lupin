"""
Copy open tickets from the test VM's task store into the dev server's task store.

The test VM's Lupin writes to its own Cloud SQL store, which dev-server managers do not read. Rick copied
tickets across by hand. This tool does it for him. It opens an IAP tunnel to the VM's `:7999`.
It reads the open rows of one project changed since its last clean run, and files each on the dev server once.

Rick's rulings of 5 Dec 2026 decide the shape:
- only open rows of the project that were created on the VM itself; VM to dev only; copy once, no status sync
- each copy names its source row in `origin_ref` ("vm:<uuid>"), and the dev store refuses a second copy (409)
- the priority is copied exactly, P0 included, and the copy is not counted by the ratio gate; the create door
  grants both to a create that names its origin and files as "<persona> (vm-propagator)"
- every copy lands not_approved, so Rick still approves it
- the VM is read with its own existing key, from its key file over the IAP login the tunnel uses

Usage:
    python -m lupin_mcp.vm_ticket_copier
    python -m lupin_mcp.vm_ticket_copier --dry-run      # list what a run would copy, write nothing

Exit codes: 0 finished clean; 1 could not reach the VM or the dev key; 2 finished with rows refused.
3 means switched off (`cron job vm-ticket-copier enabled` is not true); 4 means another run holds the lock.
"""
import argparse
import contextlib
import fcntl
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

from cosa.repo.symindex import librarian_tick as config_io
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.utils.gcp_project import resolve_gcp_project_id
from cosa.rest import task_store_rules as rules

ENABLED_KEY      = "cron job vm-ticket-copier enabled"
FILER_KEY        = "vm ticket copier filer persona"
PROJECT_KEY      = "vm ticket copier project"
PORT_KEY         = "vm ticket copier tunnel port"
KEY_FILE_KEY     = "vm ticket copier vm key file"
DEFAULT_FILER    = "mr radio"
DEFAULT_PROJECT  = "lupin"
DEFAULT_PORT     = 18799
DEFAULT_KEY_FILE = "/mnt/lupin-data/lupin/src/conf/keys/notification-api-claude-code-dev"
KEY_MARK         = "VM_TICKET_COPIER_KEY="
DEV_API_BASE     = "http://localhost:7999"
VM_APP_PORT      = 7999
GCP_PROJECT_ENV  = "LUPIN_GCP_PROJECT_ID"
STATE_NAME       = "state.json"
LOCK_NAME        = "run.lock"
PAGE_LIMIT       = 500
CURSOR_MARGIN    = timedelta( minutes=5 )
TUNNEL_TIMEOUT   = 60
HTTP_TIMEOUT     = 30
TERMINAL         = ( "done", "dropped" )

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
        - returns { enabled, filer, project, port, key_file }
        - a blank or absent value takes its default; a port that is not a positive integer takes DEFAULT_PORT
    """
    def text( key, default ):
        """Ensures: returns the stripped value of key, or default when it is blank or absent."""
        return ( config_io.read_value( key, reader ) or "" ).strip() or default
    port = text( PORT_KEY, str( DEFAULT_PORT ) )
    return {
        "enabled" : config_io.read_enabled( reader, key=ENABLED_KEY ),
        "filer"   : text( FILER_KEY, DEFAULT_FILER ),
        "project" : text( PROJECT_KEY, DEFAULT_PROJECT ),
        "port"    : int( port ) if port.isdigit() and int( port ) > 0 else DEFAULT_PORT,
        "key_file": text( KEY_FILE_KEY, DEFAULT_KEY_FILE ),
    }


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
        - True for an open row (not done or dropped) of project that is not itself a copy (no origin_ref)
    """
    return row.get( "project" ) == project and row.get( "status" ) not in TERMINAL and not row.get( "origin_ref" )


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


class Api:
    """One task-store server, reached over HTTP with an X-API-Key."""

    def __init__( self, base_url, key, http=None ):
        """
        Hold the server's address, its key and the HTTP module.

        Requires:
            - http has `get` and `post` like the requests module, or is None for requests itself
        """
        if http is None:
            import requests as http
        self.base_url = base_url.rstrip( "/" )
        self.key      = key
        self.http     = http

    def get_json( self, path, params ):
        """
        Read one JSON answer.

        Ensures:
            - returns the decoded body of a 200

        Raises:
            - CopierError naming the path and the status, or the transport error, for anything else
        """
        try: r = self.http.get( self.base_url + path, params=params, headers={ "X-API-Key": self.key }, timeout=HTTP_TIMEOUT )
        except Exception as e: raise CopierError( f"GET {path} failed: {e}" )
        if r.status_code != 200: raise CopierError( f"GET {path} answered {r.status_code}: {r.text[ :200 ]}" )
        return r.json()

    def post( self, path, body ):
        """
        Send one JSON create.

        Ensures:
            - returns ( status code, response text ) whatever the status

        Raises:
            - CopierError naming the path and the transport error when no answer came back
        """
        try: r = self.http.post( self.base_url + path, json=body, headers={ "X-API-Key": self.key }, timeout=HTTP_TIMEOUT )
        except Exception as e: raise CopierError( f"POST {path} failed: {e}" )
        return r.status_code, r.text


def fetch_vm_rows( vm, project, since ):
    """
    Read every open VM row of project that changed since a time.

    Requires:
        - since is an ISO-8601 string, or None for every row

    Ensures:
        - pages by offset, PAGE_LIMIT at a time, until the answer says has_more is false
        - parked rows are included (hide_parked=false); terminal rows are not
        - a row that moves between pages mid-read may be read twice; the dev store's 409 absorbs that

    Raises:
        - CopierError from get_json, or when a page says has_more but holds no rows
    """
    params = { "project": project, "hide_parked": "false", "limit": PAGE_LIMIT }
    if since: params[ "updated_since" ] = since
    rows, offset = [], 0
    while True:
        page = vm.get_json( "/api/tasks", dict( params, offset=offset ) )
        rows.extend( page[ "tasks" ] )
        if not page.get( "has_more" ): return rows
        if not page[ "tasks" ]: raise CopierError( f"the VM said has_more at offset {offset} but sent no rows" )
        offset += len( page[ "tasks" ] )


def copy_rows( rows, dev, filer, now, out ):
    """
    File each VM row on the dev server once.

    Ensures:
        - returns { copied, already, refused }: a 201, a 409, and any other answer
        - prints one line per copied and per refused row; a refused line carries the server's answer

    Raises:
        - CopierError when the dev server cannot be reached at all
    """
    counts = { "copied": 0, "already": 0, "refused": 0 }
    for row in rows:
        status, text = dev.post( "/api/tasks", to_create( row, filer, now ) )
        if status == 201:
            counts[ "copied" ] += 1
            out.write( f"copied {origin_ref_for( row )} ({row[ 'priority' ]}) {row[ 'title' ][ :60 ]}\n" )
        elif status == 409:
            counts[ "already" ] += 1
        else:
            counts[ "refused" ] += 1
            out.write( f"REFUSED {origin_ref_for( row )}: {status} {text[ :300 ]}\n" )
    return counts


def run( settings, vm, dev, state_path, now, out ):
    """
    Copy once: read the VM rows changed since the cursor and file the copyable ones on dev.

    Requires:
        - now is the run's start, an aware datetime

    Ensures:
        - the cursor moves to now minus CURSOR_MARGIN only when no row was refused, so a refused row is read again
        - prints the summary line `vm ticket copier: read N, copied N, already N, refused N`
        - returns EXIT_REFUSALS when any row was refused, else EXIT_OK

    Raises:
        - CopierError when the VM or the dev server cannot be reached
    """
    state  = load_json_dict( state_path )
    rows   = fetch_vm_rows( vm, settings[ "project" ], state.get( "cursor" ) )
    chosen = [ r for r in rows if is_copyable( r, settings[ "project" ] ) ]
    counts = copy_rows( chosen, dev, settings[ "filer" ], now, out )
    out.write( f"vm ticket copier: read {len( rows )}, copied {counts[ 'copied' ]}, already {counts[ 'already' ]}, refused {counts[ 'refused' ]}\n" )
    if counts[ "refused" ]: return EXIT_REFUSALS
    write_json_atomic( state_path, indent=2, data=dict( state, cursor=( now - CURSOR_MARGIN ).isoformat(), last_clean_run=now.isoformat() ) )
    return EXIT_OK


def preview( settings, vm, state_path, out ):
    """
    Read the VM rows a run would copy and list them, writing nothing anywhere.

    Ensures:
        - reads from the same cursor a run would; the state file is read and never written
        - prints one line per row a run would send: its origin_ref, priority and title
        - prints the summary line `vm ticket copier (dry run): read N, would copy N; nothing was written`
        - sends nothing to the dev store, so a row already copied there is still listed
        - returns EXIT_OK

    Raises:
        - CopierError when the VM cannot be reached
    """
    rows   = fetch_vm_rows( vm, settings[ "project" ], load_json_dict( state_path ).get( "cursor" ) )
    chosen = [ r for r in rows if is_copyable( r, settings[ "project" ] ) ]
    for row in chosen: out.write( f"would copy {origin_ref_for( row )} ({row[ 'priority' ]}) {row[ 'title' ][ :80 ]}\n" )
    out.write( f"vm ticket copier (dry run): read {len( rows )}, would copy {len( chosen )}; nothing was written\n" )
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
        - True when a TCP connect succeeds within one second, else False
    """
    try:
        with socket.create_connection( ( "127.0.0.1", port ), timeout=1 ): return True
    except OSError:
        return False


@contextlib.contextmanager
def open_tunnel( port, script, env=None, popen=subprocess.Popen, ready=port_open, sleep=time.sleep, timeout=TUNNEL_TIMEOUT, killpg=os.killpg ):
    """
    Hold an IAP tunnel from localhost:port to the VM's app port for the length of the block.

    Requires:
        - script is the path of src/scripts/lupin-vm.sh
        - env is the tunnel's environment, which carries LUPIN_GCP_PROJECT_ID, or None to inherit this one

    Ensures:
        - starts `lupin-vm.sh tunnel <port> 7999` and yields once the port accepts connections
        - the tunnel runs in its own process group, and the whole group is stopped when the block ends, however it
          ends, so the gcloud child of the script cannot outlive it and keep the port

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
        stop_group( proc, killpg )


def stop_group( proc, killpg=os.killpg ):
    """
    Stop a process and every process in its group.

    Requires:
        - proc was started with start_new_session=True, so its pid is its group id

    Ensures:
        - sends SIGTERM to the group and waits up to 10 s, then SIGKILL to the group
        - a group that is already gone is not an error
    """
    try: killpg( proc.pid, signal.SIGTERM )
    except ProcessLookupError: return
    try: proc.wait( timeout=10 )
    except subprocess.TimeoutExpired:
        try: killpg( proc.pid, signal.SIGKILL )
        except ProcessLookupError: pass


def main( argv=None, out=None, environ=None, reader=None, root=None, http=None, runner=subprocess.run, tunnel=open_tunnel, dev_key=None, clock=None ):
    """
    Command line: copy once, if switched on and no other run holds the lock.

    Ensures:
        - returns EXIT_DISABLED without reading anything when the switch is off and --dry-run is not given
        - with --dry-run, runs whatever the switch says, loads no dev key and returns preview's code
        - returns EXIT_LOCKED when another run holds the lock
        - returns EXIT_UNREACHABLE with the reason printed when the dev key, the GCP project, the secret or the tunnel fails
        - the GCP project comes from the environment, else from src/scripts/cloud-run.env, because cron runs no login shell
        - otherwise returns run's exit code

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
            if dev_key is None and not args.dry_run:
                from lupin_mcp.outbound_api_key import load_outbound_api_key, outbound_key_failure_detail
                dev_key = load_outbound_api_key()
                if dev_key is None: raise CopierError( outbound_key_failure_detail( DEV_API_BASE ) )
            checkout = environ.get( "LUPIN_ROOT", "" ) or root or ""
            try: gcp = resolve_gcp_project_id( environ, os.path.join( checkout, "src", "scripts", "cloud-run.env" ) )
            except RuntimeError as e: raise CopierError( str( e ) )
            script = os.path.join( checkout, "src", "scripts", "lupin-vm.sh" )
            env    = dict( environ, **{ GCP_PROJECT_ENV: gcp } )
            key    = vm_key( settings[ "key_file" ], script, env, runner )
            with tunnel( settings[ "port" ], script, env ):
                vm  = Api( f"http://127.0.0.1:{settings[ 'port' ]}", key, http )
                state_path = os.path.join( folder, STATE_NAME )
                if args.dry_run:
                    code = preview( settings, vm, state_path, out )
                else:
                    now  = clock() if clock else datetime.now( timezone.utc )
                    code = run( settings, vm, Api( DEV_API_BASE, dev_key, http ), state_path, now, out )
            return code
        except CopierError as e:
            out.write( f"vm ticket copier: could not copy: {e}\n" )
            return EXIT_UNREACHABLE


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is tested
    sys.exit( main() )
