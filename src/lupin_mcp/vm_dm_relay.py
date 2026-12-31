"""
Carry host-qualified DMs between the dev server and the test VM, and report each one.

A server stores a DM addressed to the other host, such as `maria@test-vm`, in its relay mailbox.
One run of this program is one pass. It runs on the dev host only. It opens an IAP tunnel to the
VM's `:7999`. It takes new mail out of both mailboxes and posts each message to the other server. The VM
never holds a dev credential and never connects to dev.

Each message has an entry in the state file that climbs a receipt ladder. The sender is sent a short
status DM as it climbs. "Delivered" is never claimed.

- 1 queued: stored in a mailbox.
- 2 stored: the other server resolved a seat and gives the row back by id.
- 3 read: the id is in that VM seat's list of surfaced DMs.
- 4 answered: the seat replied to it, and the reply was carried back.

Rules that keep a message from going to the wrong seat or twice:
- nothing is posted to a server that does not report the relay rule, because an older server would
  hand `maria@test-vm` to its name guesser
- every seat is named in the qualified form or by session id, never by a bare persona name
- the state file records that a post is about to happen; after a crash the other server is searched
  for the message's `relay_origin_id` before anything is posted again

An undelivered message stays queued and is never dropped. A finished entry is forgotten after
seven days, so a reply to a message older than that arrives without its link to the original.

Usage:
    python -m lupin_mcp.vm_dm_relay

Exit codes: 0 finished clean; 1 a server could not be used this pass; 2 a message was refused for good.
3 means switched off (`cron job vm-dm-relay enabled` is not true); 4 means another run holds the lock.
5 means the state file is there but cannot be read; nothing is posted until a person repairs it.
6 means the test VM's instance is stopped or suspended and nothing else went wrong. The job counts that as a
clean run, because it starts every minute; each waiting sender is still told why. Any other failure to reach
the VM, and a state that cannot be read, is 1.
"""
import argparse
import http.client
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from cosa.config.app_timezone import format_app_time
from cosa.agents.heartbeat_arbiter.ping_throttle import prune_window
from cosa.repo.symindex import librarian_tick as config_io
from cosa.rest.dm_address import ( DEFAULT_RELAY_TAG, HOST_LABELS, MAILBOX_TAG_KEY, RELAY_RULE_VERSION,
                                   relay_state_path, split_qualified )
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from cosa.utils.http_json import send_json
from lupin_mcp import vm_ticket_copier as copier
from lupin_mcp.commons_persona_matcher import match_persona_exact
from lupin_mcp.job_run import job_lock
from lupin_mcp.vm_access import STOPPED_STATES, VmAccessError, open_tunnel, vm_env, vm_key, vm_state

ENABLED_KEY      = "cron job vm-dm-relay enabled"
PORT_KEY         = "vm dm relay tunnel port"
SEEN_DIR_KEY     = "vm dm relay vm seen dir"
DEFAULT_PORT     = 18798
DEFAULT_SEEN_DIR = "/mnt/lupin-data/projects-data/lupin"
DEV, VM          = HOST_LABELS
RELAY_PERSONA    = "dm relay"
RELAY_PROJECT    = "lupin"       # the DM server refuses a send that names no project
LOCK_NAME        = "run.lock"
PAGE_LIMIT       = 200
HTTP_TIMEOUT     = 30
SEEN_TIMEOUT     = 60
SEEN_MARK        = "SEEN="      # lupin-vm.sh echoes the command, ids included, so only marked lines count

UNREACHABLE_PASSES = 5
UNREAD_AFTER       = timedelta( minutes=10 )
NO_REPLY_AFTER     = timedelta( minutes=30 )
CLOCK_MARGIN       = timedelta( minutes=5 )
RETENTION          = timedelta( days=7 )

EXIT_OK          = 0
EXIT_UNREACHABLE = 1
EXIT_REFUSALS    = 2
EXIT_DISABLED    = 3
EXIT_LOCKED      = 4
EXIT_BAD_STATE   = 5
EXIT_VM_AWAY     = 6


class RelayError( RuntimeError ):
    """Raised when a server does not answer a read the pass depends on."""


def read_settings( reader=None ):
    """
    Read the relay's settings from the configuration file, fresh.

    Requires:
        - reader is a callable ( key ) returning a string or None, or None for the live disk reader

    Ensures:
        - returns { enabled, port, key_file, seen_dir, tag }
        - the VM key file is the ticket copier's own setting, so there is one place to change it
        - a blank or absent value takes its default; a port that is not a positive integer takes DEFAULT_PORT
    """
    port = config_io.read_stripped( PORT_KEY, str( DEFAULT_PORT ), reader )
    return {
        "enabled"  : config_io.read_enabled( reader, key=ENABLED_KEY ),
        "port"     : int( port ) if port.isdigit() and int( port ) > 0 else DEFAULT_PORT,
        "key_file" : config_io.read_stripped( copier.KEY_FILE_KEY, copier.DEFAULT_KEY_FILE, reader ),
        "seen_dir" : config_io.read_stripped( SEEN_DIR_KEY, DEFAULT_SEEN_DIR, reader ),
        "tag"      : config_io.read_stripped( MAILBOX_TAG_KEY, DEFAULT_RELAY_TAG, reader ),
    }


def call_api( server, method, path, params=None, payload=None, send=send_json ):
    """
    Send one request to one server and return its answer.

    Requires:
        - server is ( base url, API key ); method is "GET" or "POST"

    Ensures:
        - returns ( status, body dict ) for any HTTP answer; a body that is not a JSON object becomes { "error": text }
        - returns ( None, { "error": reason } ) when no HTTP answer came
        - the key is sent in the X-API-Key header and never appears in the result
    """
    url = server[ 0 ] + path + ( "?" + urlencode( params ) if params else "" )
    try:
        status, text, _ = send( url, payload, headers={ "X-API-Key": server[ 1 ] }, timeout=HTTP_TIMEOUT, method=method )
    except ( OSError, http.client.HTTPException ) as e:
        return None, { "error": f"{type( e ).__name__}: {e}" }
    try: body = json.loads( text )
    except ValueError: body = None
    return status, body if isinstance( body, dict ) else { "error": text[ :200 ] }


def rule_problem( server, label, call=call_api ):
    """
    Say why nothing may be posted to a server, or None when it serves the relay rule.

    Ensures:
        - None only when GET /api/dm/relay-capability answers 200 with host_label == label and
          rule_version at least RELAY_RULE_VERSION
        - otherwise one sentence naming the host and what it answered
        - never posts anything, so a server without the rule is not asked to resolve any name
    """
    status, body = call( server, "GET", "/api/dm/relay-capability" )
    version      = body.get( "rule_version" )
    if status == 200 and body.get( "host_label" ) == label and isinstance( version, int ) and version >= RELAY_RULE_VERSION:
        return None
    if status is None: return f"{label} did not answer: {body[ 'error' ]}"
    return f"{label} is not serving the relay rule (answered {status} {str( body )[ :120 ]}), so it needs a deploy or a bounce"


def list_rows( server, params, call=call_api ):
    """
    Read a DM listing oldest first, one page after another, until a short page.

    Requires:
        - params are GET /api/dm/list parameters without order or limit; "since" and "after_id" resume a read

    Ensures:
        - returns every row, in ( created_at, message_id ) order
        - pages with the last row's created_at and message_id, so no row is skipped or repeated

    Raises:
        - RelayError when a page is not answered with 200
    """
    query = dict( params, order="asc", limit=PAGE_LIMIT )
    rows  = [ ]
    while True:
        status, body = call( server, "GET", "/api/dm/list", params=query )
        if status != 200: raise RelayError( f"GET /api/dm/list answered {status}: {str( body )[ :200 ]}" )
        page = body[ "messages" ]
        rows.extend( page )
        if len( page ) < PAGE_LIMIT: return rows
        query = dict( query, since=page[ -1 ][ "created_at" ], after_id=page[ -1 ][ "message_id" ] )


def take_mail( state, server, source, destination, tag, call=call_api ):
    """
    Move a server's new mailbox rows into the state file's ledger.

    Requires:
        - state is the relay's state dict; source and destination are the two host labels

    Ensures:
        - each new row addressed to destination becomes a ledger entry at rung 1, keyed by its message_id
        - the source's cursor moves to the last row read, so a row is read once
        - a row with no "<persona>@<destination>" address is passed over
        - changes only state; writes nothing to either server

    Raises:
        - RelayError when the mailbox cannot be read; state is then unchanged
    """
    cursor = state.setdefault( "cursors", { } ).get( source ) or { }
    rows   = list_rows( server, dict( cursor, session_id=tag ), call )
    ledger = state.setdefault( "ledger", { } )
    for row in rows:
        parts = split_qualified( row.get( "relay_to" ) )
        if parts is None or parts[ 1 ] != destination or row[ "message_id" ] in ledger: continue
        project, _, session = row[ "sender_id" ].partition( "@" )[ 2 ].partition( "#" )
        ledger[ row[ "message_id" ] ] = {
            "source"         : source,
            "destination"    : destination,
            "address"        : row[ "relay_to" ],
            "body"           : row[ "body" ],
            "thread_id"      : row[ "thread_id" ],
            "reply_to"       : row[ "reply_to" ],
            "sender_persona" : row[ "sender_persona" ],
            "sender_icon"    : row[ "sender_icon" ],
            "sender_project" : project.split( "." )[ 0 ],
            "sender_session" : session[ :8 ],
            "created_at"     : row[ "created_at" ],
            "rung"           : 1,
            "passes"         : 0,
            "told"           : [ ],
        }
    if rows: state[ "cursors" ][ source ] = { "since": rows[ -1 ][ "created_at" ], "after_id": rows[ -1 ][ "message_id" ] }


def find_delivered( server, origin_id, entry, call=call_api ):
    """
    Look on the destination for a message an interrupted pass may already have posted.

    Ensures:
        - returns the row whose relay_origin_id is origin_id, or None
        - searches the account's DMs from CLOCK_MARGIN before the message was written, and never the body

    Raises:
        - RelayError when the destination cannot be read
    """
    since = ( datetime.fromisoformat( entry[ "created_at" ] ) - CLOCK_MARGIN ).isoformat()
    rows  = list_rows( server, { "scope": "account", "since": since }, call )
    return next( ( row for row in rows if row.get( "relay_origin_id" ) == origin_id ), None )


def replied_to( ledger, entry ):
    """
    Find the message this one answers, among those carried the other way.

    Ensures:
        - returns ( its id on the destination, its ledger entry ) when entry's reply_to is the id that
          message was given on this entry's source, else ( None, None )
    """
    return next( ( ( key, e ) for key, e in ledger.items()
                   if entry[ "reply_to" ] and e.get( "remote_id" ) == entry[ "reply_to" ] ), ( None, None ) )


def post_message( ledger, origin_id, entry, server, tag, call=call_api ):
    """
    Post one queued message to its destination.

    Requires:
        - ledger holds entry under origin_id; server is the destination

    Ensures:
        - returns ( status, body ) of the post
        - a reply to a message the destination sent goes through /api/dm/respond, naming that message's own id,
          and to the sender's session when the reply is addressed to that sender; a session that is gone falls
          back to the qualified address
        - anything else goes through /api/dm/send to the qualified address
        - the sender is named "<persona>@<source>", the thread id is kept, and the relay tag is the session
    """
    answered_id, answered = replied_to( ledger, entry )
    earlier = ledger.get( entry[ "reply_to" ] ) or { }
    payload = {
        "sender_session_id" : tag,
        "sender_persona"    : f"{entry[ 'sender_persona' ] or 'unknown'}@{entry[ 'source' ]}",
        "sender_icon"       : entry[ "sender_icon" ],
        "sender_project"    : entry[ "sender_project" ] or RELAY_PROJECT,
        "body"              : entry[ "body" ],
        "thread_id"         : entry[ "thread_id" ],
        "reply_to"          : answered_id or earlier.get( "remote_id" ),
        "relay_origin_id"   : origin_id,
    }
    payload = { key: value for key, value in payload.items() if value is not None }
    path    = "/api/dm/respond" if answered else "/api/dm/send"
    persona = split_qualified( entry[ "address" ] )[ 0 ]
    if answered and answered[ "sender_session" ] and match_persona_exact( persona, [ answered[ "sender_persona" ] or "" ] ):
        status, body = call( server, "POST", path, payload=dict( payload, recipient_session_id=answered[ "sender_session" ] ) )
        if status != 422: return status, body
    return call( server, "POST", path, payload=dict( payload, recipient_persona=entry[ "address" ] ) )


def tell_sender( origin_id, entry, name, text, server, tag, call=call_api ):
    """
    Send the sender one status DM, once.

    Requires:
        - server is the source host, or None when it cannot be posted to this pass

    Ensures:
        - does nothing when name is already in entry["told"], server is None or the sender's session is unknown
        - posts to the sender's own session, so the DM cannot enter a mailbox
        - records name after a 201, or after a 422 saying that session is gone; any other answer is retried
    """
    if server is None or name in entry[ "told" ] or not entry[ "sender_session" ]: return
    status, body = call( server, "POST", "/api/dm/send", payload={
        "sender_session_id"    : tag,
        "sender_persona"       : RELAY_PERSONA,
        "sender_project"       : RELAY_PROJECT,
        "recipient_session_id" : entry[ "sender_session" ],
        "body"                 : f"Relay status for your DM to {entry[ 'address' ]}: {text} No reply is needed.",
        "thread_id"            : entry[ "thread_id" ],
        "reply_to"             : origin_id,
    } )
    detail = body.get( "detail" )
    gone   = status == 422 and isinstance( detail, dict ) and detail.get( "error" ) == "recipient_inactive"
    if status == 201 or gone: entry[ "told" ].append( name )


def deliver( state, hosts, problems, tag, now, save, out, call=call_api ):
    """
    Take every queued message as far up the ladder as its destination allows.

    Requires:
        - hosts maps a label to a server or None; problems maps a label to why nothing may be posted there
        - save() writes state to disk

    Ensures:
        - a message for an unusable destination stays queued; after UNREACHABLE_PASSES passes its sender is told why
        - the state is saved with the entry marked attempted before each post, and again after a 201
        - an attempted entry with no remote id is searched for on the destination before it is posted again
        - rung 2 needs the 201 and then GET /api/dm/get answering 200 for that id
        - a 422 whose detail is an object naming an error is a refusal and is final: the entry is marked failed and
          the sender is told, with the destination's seat names
        - any other answer, including a 422 about the request's shape, and a failed search for an earlier post,
          leave the message queued; after UNREACHABLE_PASSES passes its sender is told why
        - nothing from the body of such an answer is recorded, logged or sent, because it can echo the message
        - a delivered reply moves the message it answers to rung 4
        - returns ( messages refused for good, messages left queued by a bad answer ) for this pass
    """
    ledger  = state.setdefault( "ledger", { } )
    usable  = { label: None if label in problems else server for label, server in hosts.items() }
    refused = 0
    stuck   = 0
    for origin_id, entry in list( ledger.items() ):
        sender = usable[ entry[ "source" ] ]
        target = usable[ entry[ "destination" ] ]
        if entry[ "rung" ] == 1 and "failed" not in entry:
            if target is None:
                entry[ "passes" ] += 1
                if entry[ "passes" ] >= UNREACHABLE_PASSES:
                    tell_sender( origin_id, entry, "waiting", f"still queued, not delivered. {problems[ entry[ 'destination' ] ]}.", sender, tag, call )
                continue
            why = None
            try:
                found = find_delivered( target, origin_id, entry, call ) if entry.get( "attempted" ) and "remote_id" not in entry else None
            except RelayError as e:
                found, why = None, f"could not check for an earlier post: {e}"
            if found: entry.update( remote_id=found[ "message_id" ], remote_session=found[ "recipient_session_hash8" ] )
            if "remote_id" not in entry and why is None:
                entry[ "attempted" ] = True
                save()
                status, body = post_message( ledger, origin_id, entry, target, tag, call )
                detail = body.get( "detail" )
                if status == 422 and isinstance( detail, dict ) and detail.get( "error" ):
                    names  = ", ".join( c[ "persona" ] for c in detail.get( "candidate_alternatives" ) or [ ] ) or "none"
                    entry.update( failed=f"{detail.get( 'error' )}; seats there: {names}", settled_at=now.isoformat() )
                    refused += 1
                    out.write( f"REFUSED {origin_id} to {entry[ 'address' ]}: {entry[ 'failed' ]}\n" )
                elif status == 201:
                    entry.update( remote_id=body[ "message_id" ], remote_session=body[ "recipient_session_hash8" ] )
                    save()
                else:
                    said = "the other server rejected the request" if status == 422 else body.get( "error" ) if status is None else "no receipt"
                    why  = f"{entry[ 'destination' ]} answered {status}: {said}"
            if why is not None:
                stuck += 1
                entry[ "passes" ] += 1
                out.write( f"{origin_id}: left queued, {why}\n" )
                if entry[ "passes" ] >= UNREACHABLE_PASSES:
                    tell_sender( origin_id, entry, "waiting", f"still queued, not delivered. {why}.", sender, tag, call )
            if "remote_id" in entry and call( target, "GET", "/api/dm/get", params={ "message_id": entry[ "remote_id" ] } )[ 0 ] == 200:
                entry.update( rung=2, settled_at=now.isoformat() )
                entry.pop( "body" )
                answered = replied_to( ledger, entry )[ 1 ]
                if answered: answered.update( rung=4, settled_at=now.isoformat() )
                out.write( f"stored {origin_id} on {entry[ 'destination' ]} for seat {entry[ 'remote_session' ]}\n" )
        if "failed" in entry:
            tell_sender( origin_id, entry, "failed", f"not delivered, and it will not be retried. {entry[ 'failed' ]}.", sender, tag, call )
        elif entry[ "rung" ] == 2:
            tell_sender( origin_id, entry, "stored", f"stored on {entry[ 'destination' ]} for seat {entry[ 'remote_session' ]}. That does not mean it was read.", sender, tag, call )
    return refused, stuck


def read_seen( session, message_ids, seen_dir, script, env, runner=subprocess.run ):
    """
    Ask the VM which of these DMs one of its seats has been shown.

    Requires:
        - session is the seat's 8-character session hash; message_ids is a non-empty list
        - script is lupin-vm.sh and env carries LUPIN_GCP_PROJECT_ID

    Ensures:
        - runs one read-only grep on the VM over the seat's .dm-inbox-hwm-<session>.json
        - reads only the stdout lines that start with SEEN_MARK, never the script's echo of the command
        - returns the set of ids found; a seat with no such file yet has seen nothing

    Raises:
        - VmAccessError when the run fails or times out
    """
    wanted  = " ".join( f"-e {shlex.quote( i )}" for i in message_ids )
    path    = shlex.quote( f"{seen_dir}/.dm-inbox-hwm-{session}.json" )
    command = f"grep -s -o -F {wanted} {path} | sed 's/^/{SEEN_MARK}/'; true"
    try:
        done = runner( [ script, "run", command ], capture_output=True, text=True, timeout=SEEN_TIMEOUT, env=env )
    except ( OSError, subprocess.TimeoutExpired ) as e:
        raise VmAccessError( f"could not read what seat {session} has seen: {e}" )
    if done.returncode != 0: raise VmAccessError( f"could not read what seat {session} has seen: {done.stderr.strip()[ -200: ]}" )
    found = { line[ len( SEEN_MARK ): ].strip() for line in done.stdout.splitlines() if line.startswith( SEEN_MARK ) }
    return found & set( message_ids )


def check_receipts( state, dev, seen_fn, tag, now, out, call=call_api ):
    """
    Move stored VM messages to "read", and tell senders who are still waiting.

    Requires:
        - dev is the dev server, or None; seen_fn( session, ids ) returns the ids that seat has been shown

    Ensures:
        - asks once per VM seat that holds a stored message
        - a message found there moves to rung 3 and its sender is told
        - a sender is told once when a message is unread after UNREAD_AFTER, or read and unanswered after NO_REPLY_AFTER
        - a seat that cannot be asked is reported on out and asked again next pass
    """
    waiting = { k: e for k, e in state[ "ledger" ].items() if e[ "destination" ] == VM and e[ "rung" ] in ( 2, 3 ) and "failed" not in e }
    unread  = { }
    for entry in waiting.values():
        if entry[ "rung" ] == 2: unread.setdefault( entry[ "remote_session" ], [ ] ).append( entry[ "remote_id" ] )
    shown = set()
    for session, ids in unread.items():
        try: shown |= seen_fn( session, ids )
        except VmAccessError as e: out.write( f"{e}\n" )
    for origin_id, entry in waiting.items():
        if entry[ "remote_id" ] in shown: entry.update( rung=3, read_at=now.isoformat(), settled_at=now.isoformat() )
        age = now - datetime.fromisoformat( entry[ "settled_at" ] )
        if entry[ "rung" ] == 3:
            tell_sender( origin_id, entry, "read", f"read by {entry[ 'address' ]}, no reply yet.", dev, tag, call )
            if age >= NO_REPLY_AFTER:
                tell_sender( origin_id, entry, "no-reply", f"read at {format_app_time( entry[ 'read_at' ] )} and still no reply.", dev, tag, call )
        elif age >= UNREAD_AFTER:
            tell_sender( origin_id, entry, "unread", f"stored for seat {entry[ 'remote_session' ]} but still not read.", dev, tag, call )


def forget_old( state, now ):
    """
    Drop ledger entries that were settled longer ago than the retention time.

    Ensures:
        - an entry with no settled_at is queued mail and is always kept
    """
    stamp = lambda item: datetime.fromisoformat( item[ 1 ][ "settled_at" ] ) if "settled_at" in item[ 1 ] else now
    state[ "ledger" ] = dict( prune_window( state[ "ledger" ].items(), now, RETENTION.total_seconds(), stamp=stamp, strict=True ) )


def run_pass( hosts, vm_reason, state_path, seen_fn, tag, now, out, call=call_api, vm_away=False ):
    """
    One pass: check both servers, take their mail, deliver it, then check receipts.

    Requires:
        - hosts is { DEV: server, VM: server or None }; vm_reason says why VM is None
        - now is the pass's start, an aware datetime
        - vm_away is True when VM is None and its instance was read as stopped or suspended

    Ensures:
        - a state file that exists but is not a JSON object returns EXIT_BAD_STATE with the file left as it is;
          read as empty, it would send both mailboxes again from the start
        - each reachable server's relay rule is checked first, and nothing is posted to one that lacks it
        - the VM's seat names are written to the state's "rosters", which the dev server reads for its hint
        - the state file is written before and after every post
        - prints `vm dm relay: queued N, refused N` and each unusable server's reason
        - returns EXIT_UNREACHABLE when a message was left queued by a bad answer; else EXIT_VM_AWAY when vm_away
          and the VM was the only server that could not be used; else EXIT_UNREACHABLE when a server could not be
          used, else EXIT_REFUSALS when a message was refused for good, else EXIT_OK
    """
    state = load_json_dict( state_path, default=None )
    if state is None and os.path.lexists( state_path ):
        out.write( f"vm dm relay: {state_path} cannot be read, so nothing was sent; repair or move it\n" )
        return EXIT_BAD_STATE
    state    = state or { }
    problems = { VM: vm_reason } if hosts[ VM ] is None else { }
    for label, server in hosts.items():
        if server is None: continue
        problem = rule_problem( server, label, call )
        if problem: problems[ label ] = problem
    if VM not in problems:
        status, body = call( hosts[ VM ], "GET", "/api/commons/active-sessions" )
        if status == 200:
            state.setdefault( "rosters", { } )[ VM ] = sorted( s[ "persona_name" ] for s in body[ "sessions" ] if s.get( "persona_name" ) )
    for source, destination in ( ( DEV, VM ), ( VM, DEV ) ):
        if hosts[ source ] is None: continue
        try: take_mail( state, hosts[ source ], source, destination, tag, call )
        except RelayError as e: problems.setdefault( source, f"{source} mailbox could not be read: {e}" )
    state.setdefault( "ledger", { } )
    save = lambda: write_json_atomic( state_path, indent=2, data=state )
    save()
    refused, stuck = deliver( state, hosts, problems, tag, now, save, out, call )
    if VM not in problems:
        check_receipts( state, None if DEV in problems else hosts[ DEV ], seen_fn, tag, now, out, call )
    forget_old( state, now )
    save()
    for reason in problems.values(): out.write( f"vm dm relay: {reason}\n" )
    out.write( f"vm dm relay: queued {sum( 1 for e in state[ 'ledger' ].values() if e[ 'rung' ] == 1 and 'failed' not in e )}, refused {refused}\n" )
    if stuck: return EXIT_UNREACHABLE
    if problems: return EXIT_VM_AWAY if vm_away and list( problems ) == [ VM ] else EXIT_UNREACHABLE
    return EXIT_REFUSALS if refused else EXIT_OK


def main( argv=None, out=None, environ=None, reader=None, root=None, call=call_api, runner=subprocess.run, tunnel=open_tunnel, dev_key=None, clock=None ):
    """
    Command line: run one pass, if switched on and no other pass holds the lock.

    Ensures:
        - returns EXIT_DISABLED without reading anything when the switch is off
        - returns EXIT_LOCKED when another pass holds the lock
        - returns EXIT_UNREACHABLE with the reason printed when there is no dev key
        - when the VM's environment, key or tunnel fails, still runs a dev-only pass, so senders learn why
          their messages are waiting; that pass is EXIT_VM_AWAY only when the instance reads stopped or suspended
        - otherwise returns run_pass's exit code

    Raises:
        - SystemExit from argparse for a bad argument
    """
    argparse.ArgumentParser( description="Carry host-qualified DMs between dev and the test VM, once." ).parse_args( argv )
    out      = out if out is not None else sys.stdout
    environ  = environ if environ is not None else os.environ
    settings = read_settings( reader )
    if not settings[ "enabled" ]:
        out.write( f"vm dm relay: switched off ({ENABLED_KEY} is not true)\n" )
        return EXIT_DISABLED
    state_path = relay_state_path( root )
    with job_lock( state_path, name=LOCK_NAME ) as held:
        if not held:
            out.write( "vm dm relay: another pass holds the lock\n" )
            return EXIT_LOCKED
        if dev_key is None:
            from lupin_mcp.outbound_api_key import load_outbound_api_key, outbound_key_failure_detail
            dev_key = load_outbound_api_key()
            if dev_key is None:
                out.write( f"vm dm relay: {outbound_key_failure_detail( copier.DEV_API_BASE )}\n" )
                return EXIT_UNREACHABLE
        dev   = ( copier.DEV_API_BASE, dev_key )
        now = clock() if clock else datetime.now( timezone.utc )
        script = env = None
        try:
            script, env = vm_env( environ, root )
            key         = vm_key( settings[ "key_file" ], script, env, runner )
            with tunnel( settings[ "port" ], script, env ):
                hosts   = { DEV: dev, VM: ( f"http://127.0.0.1:{settings[ 'port' ]}", key ) }
                seen_fn = lambda session, ids: read_seen( session, ids, settings[ "seen_dir" ], script, env, runner )
                return run_pass( hosts, None, state_path, seen_fn, settings[ "tag" ], now, out, call )
        except VmAccessError as e:
            away = script is not None and vm_state( script, env, runner ) in STOPPED_STATES
            return run_pass( { DEV: dev, VM: None }, f"{VM} cannot be reached: {e}", state_path, None, settings[ "tag" ], now, out, call, vm_away=away )


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is tested
    sys.exit( main() )
