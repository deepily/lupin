"""
Reach the test VM from the dev host: its environment, its API key and an IAP tunnel.

The VM ticket copier uses these, and the cross-host DM relay is to use them too. All of it goes through
`src/scripts/lupin-vm.sh`. A failure is a VmAccessError, which each tool reports in its own words.
"""
import contextlib
import os
import shlex
import subprocess
import time

from cosa.utils.gcp_project import resolve_gcp_project_id
from cosa.utils.local_port import port_is_free
from cosa.utils.process_group import stop_process_group

KEY_MARK        = "VM_ACCESS_KEY="
VM_APP_PORT     = 7999
GCP_PROJECT_ENV = "LUPIN_GCP_PROJECT_ID"
TUNNEL_TIMEOUT  = 60
STOPPED_STATES  = ( "SUSPENDED", "TERMINATED", "STOPPED" )      # GCE calls a stopped instance `TERMINATED`


class VmAccessError( RuntimeError ):
    """Raised when the test VM cannot be reached: no GCP project, no key or no tunnel."""


def vm_env( environ, root=None ):
    """
    Name lupin-vm.sh and the environment it needs.

    Requires:
        - environ is a mapping; root is the checkout to use when environ has no LUPIN_ROOT, or None

    Ensures:
        - returns ( path of src/scripts/lupin-vm.sh, a copy of environ carrying LUPIN_GCP_PROJECT_ID )
        - the GCP project comes from environ, else from src/scripts/cloud-run.env, because cron runs no login shell

    Raises:
        - VmAccessError when the GCP project is in neither place
    """
    checkout = environ.get( "LUPIN_ROOT", "" ) or root or ""
    try: gcp = resolve_gcp_project_id( environ, os.path.join( checkout, "src", "scripts", "cloud-run.env" ) )
    except RuntimeError as e: raise VmAccessError( str( e ) )
    return os.path.join( checkout, "src", "scripts", "lupin-vm.sh" ), dict( environ, **{ GCP_PROJECT_ENV: gcp } )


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
        - VmAccessError when the run fails, times out, or prints no marked line with a value
    """
    command = f"sed -n '1s/^/{KEY_MARK}/p' {shlex.quote( key_file )}"
    try:
        done = runner( [ script, "run", command ], capture_output=True, text=True, timeout=TUNNEL_TIMEOUT, env=env )
    except ( OSError, subprocess.TimeoutExpired ) as e:
        raise VmAccessError( f"could not read the VM key file {key_file}: {e}" )
    marked = [ line[ len( KEY_MARK ): ].strip() for line in done.stdout.splitlines() if line.startswith( KEY_MARK ) ]
    if done.returncode != 0 or not marked or not marked[ 0 ]:
        raise VmAccessError( f"could not read the VM key file {key_file}: {done.stderr.strip()[ -200: ] or 'no value'}" )
    return marked[ 0 ]


def parse_vm_state( returncode, stdout ):
    """
    Read the instance state from one `lupin-vm.sh vm-status` call.

    Requires:
        - returncode is the call's exit code and stdout is its output, a string

    Ensures:
        - returns the last word of the output, upper-cased, such as `RUNNING` or `SUSPENDED`; the script's own
          `[lupin-vm]` lines, which echo the command, are not read
        - returns None when the exit code is not 0 or no word is left

    Raises:
        - nothing
    """
    words = " ".join( line for line in stdout.splitlines() if not line.startswith( "[lupin-vm]" ) ).split()
    return words[ -1 ].upper() if returncode == 0 and words else None


def vm_state( script, env, runner=subprocess.run ):
    """
    Ask GCE what state the test VM's instance is in, through `lupin-vm.sh vm-status`.

    Requires:
        - script is lupin-vm.sh and env carries LUPIN_GCP_PROJECT_ID

    Ensures:
        - returns what parse_vm_state reads from the call's exit code and output
        - returns None when the state cannot be read: the script is missing or cannot run, times out,
          exits non-zero (an expired gcloud login does) or prints nothing

    Raises:
        - nothing
    """
    try: done = runner( [ script, "vm-status" ], capture_output=True, text=True, timeout=TUNNEL_TIMEOUT, env=env )
    except ( OSError, subprocess.TimeoutExpired ): return None
    return parse_vm_state( done.returncode, done.stdout )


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
        - VmAccessError when the port is already taken, or the tunnel exits or does not come up within timeout
    """
    if ready( port ): raise VmAccessError( f"localhost:{port} is already in use, so the tunnel cannot bind it" )
    proc = popen( [ script, "tunnel", str( port ), str( VM_APP_PORT ) ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True, env=env )
    try:
        waited = 0
        while not ready( port ):
            if proc.poll() is not None: raise VmAccessError( f"the tunnel exited with {proc.returncode}: {( proc.stderr.read() or '' ).strip()[ :300 ]}" )
            if waited >= timeout: raise VmAccessError( f"the tunnel did not open localhost:{port} within {timeout}s" )
            sleep( 1 ); waited += 1
        yield
    finally:
        stop_process_group( proc, killpg=killpg, getpgid=getpgid )
