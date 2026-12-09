"""
Once a day, prove that a DM from dev reaches the test VM and that its answer comes back.

It sends one DM to a seat name that does not exist on the VM, so no seat is ever disturbed. The cross-host
relay carries it, the VM refuses it, and the relay records the refusal on dev, which is what `dm_status` reads.
That refusal inside five minutes is a pass, and a pass prints one line. Anything else sends Rick an alert that
names the stage that failed. A stopped VM is reported as off, not as a broken loop.

Usage:  python -m lupin_mcp.vm_dm_daily_check

Exit codes: 0 pass; 2 failed and the alert arrived; 3 failed and the alert did not arrive; 4 the VM is off.
"""
import argparse
import os
import subprocess
import sys
import time

from cosa.rest.dm_address import read_relay_entry, relay_state_path
from cosa.utils.polling import poll_until
from lupin_mcp import duplicate_check_daily as dcd
from lupin_mcp import vm_dm_relay as relay
from lupin_mcp import vm_ticket_copier as copier
from lupin_mcp.outbound_api_key import load_outbound_api_key, outbound_key_failure_detail
from lupin_mcp.vm_access import STOPPED_STATES, VmAccessError, vm_env, vm_state

JOB          = "vm-dm-daily-check"
NAME         = "nobody-daily-check"                 # no seat may ever carry this name
ADDRESS      = f"{NAME}@{relay.VM}"
SENDER       = "dmcheck0"                           # no seat has it, so the relay's status DMs to the sender go nowhere
WAIT_SECONDS = 300
POLL_SECONDS = 15
EXPECTED     = "recipient_not_found"

EXIT_PASS, EXIT_TOLD, EXIT_ALERT_LOST, EXIT_VM_OFF = 0, 2, 3, 4


def read_vm_stopped( environ, root, runner ):
    """
    Say whether the test VM's instance is stopped or suspended.

    Ensures:
        - True only when GCE answers one of STOPPED_STATES
        - False for a running VM and for a state that cannot be read, so doubt never hides a failure

    Raises:
        - nothing
    """
    try: script, env = vm_env( environ, root )
    except VmAccessError: return False
    return vm_state( script, env, runner ) in STOPPED_STATES


def send_probe( server, call ):
    """
    Send the probe DM to the dev server.

    Requires:
        - server is ( base url, API key ); call has the signature of vm_dm_relay.call_api

    Ensures:
        - returns ( message id, None ) when the server answered 201
        - otherwise returns ( None, one phrase naming the answer ); nothing else of the answer's body is repeated
    """
    status, body = call( server, "POST", "/api/dm/send", payload={
        "sender_session_id" : SENDER,
        "sender_persona"    : "daily dm check",
        "sender_project"    : relay.RELAY_PROJECT,
        "recipient_persona" : ADDRESS,
        "body"              : "Daily test of the dev to VM message path. No seat should receive this.",
    } )
    if status == 201: return body[ "message_id" ], None
    if status is None: return None, f"no answer ({body[ 'error' ]})"
    detail = body.get( "detail" )
    named  = f" {detail[ 'error' ]}" if isinstance( detail, dict ) and "error" in detail else ""
    return None, f"HTTP {status}{named}"


def has_final_answer( entry ):
    """Ensures: True once the ledger entry holds the VM's final word: refused or stored."""
    return entry is not None and ( "failed" in entry or entry[ "rung" ] >= 2 )


def judge_entry( entry ):
    """
    Read the relay's ledger entry for the probe once the wait is over.

    Requires:
        - entry is what read_relay_entry returns

    Ensures:
        - returns None for the expected refusal
        - otherwise one sentence naming the stage that failed: still pending on dev, carried with no answer,
          refused for another reason, or stored for a seat
    """
    minutes = WAIT_SECONDS // 60
    if entry is None:
        return f"it is still pending after {minutes} minutes: the relay has not picked it up"
    if "failed" in entry:
        if entry[ "failed" ].startswith( EXPECTED ): return None
        return f"the VM refused it for the wrong reason: {entry[ 'failed' ]}"
    if entry[ "rung" ] >= 2:
        return "the VM stored it for a seat, though no seat has that name"
    if entry.get( "attempted" ):
        return f"it was carried to the VM but no answer came back in {minutes} minutes"
    return f"it is still pending after {minutes} minutes: the relay holds it but has not sent it to the VM"


def send_alert( problem, notify, environ, out ):
    """
    Send Rick the alert for one failed run.

    Requires:
        - notify has the signature of duplicate_check_daily.live_notifier

    Ensures:
        - prints one line naming the problem
        - returns EXIT_TOLD when the alert arrived, else EXIT_ALERT_LOST with a second line saying so
    """
    out.write( f"{JOB}: FAILED: {problem}\n" )
    abstract = ( f"**The daily dev to VM message test failed**: {problem}.  \n"
                 f"Probe address: `{ADDRESS}`. Relay log: `~/.lupin/logs/vm-dm-relay.log`." )
    if notify( f"The daily message test to the test VM failed: {problem}.", abstract, environ=environ, priority="high", job=JOB ):
        return EXIT_TOLD
    out.write( f"{JOB}: the alert did not arrive\n" )
    return EXIT_ALERT_LOST


def main( argv=None, out=None, environ=None, call=relay.call_api, runner=subprocess.run, dev_key=None,
          entry_fn=None, notify=dcd.live_notifier, sleep=time.sleep, clock=time.monotonic ):
    """
    Command line: run one test of the message path.

    Ensures:
        - a VM read as stopped sends nothing and returns EXIT_VM_OFF
        - a send that is not accepted, or no dev key, alerts at once
        - otherwise waits up to WAIT_SECONDS for the relay's ledger to hold the VM's answer
        - the expected refusal returns EXIT_PASS with one line and no notification
        - any other result alerts, unless the VM reads as stopped by then, which returns EXIT_VM_OFF

    Raises:
        - SystemExit from argparse for a bad argument
    """
    argparse.ArgumentParser( description="Test the dev to VM message path once." ).parse_args( argv )
    out     = out if out is not None else sys.stdout
    environ = environ if environ is not None else os.environ
    root    = environ.get( "LUPIN_ROOT" )
    if entry_fn is None:
        entry_fn = lambda message_id: read_relay_entry( message_id, relay_state_path( root ) )

    def report_vm_off():
        """Ensures: prints that the VM is off and returns EXIT_VM_OFF."""
        out.write( f"{JOB}: VM off, so the message path was not tested\n" )
        return EXIT_VM_OFF

    if read_vm_stopped( environ, root, runner ): return report_vm_off()
    key = dev_key or load_outbound_api_key()
    if key is None:
        return send_alert( f"the send was refused on dev: {outbound_key_failure_detail( copier.DEV_API_BASE )}", notify, environ, out )
    message_id, refusal = send_probe( ( copier.DEV_API_BASE, key ), call )
    if message_id is None:
        return send_alert( f"the send was refused on dev: {refusal}", notify, environ, out )

    def read_answer():
        """Ensures: returns the ledger entry once it holds the final answer, else None."""
        entry = entry_fn( message_id )
        return entry if has_final_answer( entry ) else None

    entry   = poll_until( read_answer, WAIT_SECONDS, POLL_SECONDS, sleep=sleep, clock=clock ) or entry_fn( message_id )
    problem = judge_entry( entry )
    if problem is None:
        out.write( f"{JOB}: pass: {message_id} came back refused: {entry[ 'failed' ]}\n" )
        return EXIT_PASS
    if read_vm_stopped( environ, root, runner ): return report_vm_off()
    return send_alert( problem, notify, environ, out )


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is tested
    sys.exit( main() )
