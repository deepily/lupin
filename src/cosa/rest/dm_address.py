"""
Host-qualified DM addresses: `<persona>@<host label>`, such as `maria@test-vm`.

A DM server can only resolve seats on its own host, because it reads that host's session bridges.
A recipient with an `@` names a host. Before any name matching runs, this module decides where it goes.
It goes to the relay mailbox for another host, resolves here by exact name for this host, or is refused.
A qualified address never reaches the persona guesser, which could match `maria@test-vm` to a local `maria`.

Known limitation, by Rick's ruling of 5 Dec 2026: this two-host form is a stopgap.
It assumes exactly one remote host, the test VM, and one relay between it and dev.
A third host needs the addressing rethought: how labels are allocated, and whether relays chain.
It also needs a way for a reply to cross more than one hop.
"""

import os

from cosa.utils.atomic_json import load_json_section
from cosa.utils.csv_text import split_csv

LABEL_KEY         = "dm relay host label"
REMOTE_HOSTS_KEY  = "dm relay remote hosts"
MAILBOX_TAG_KEY   = "dm relay mailbox tag"
DEFAULT_RELAY_TAG = "dmrelay0"

# The host labels that exist. The broadcast parser needs them: only a glued "@<one of these>" is an address,
# and any other "@" run is read as separate persona names. The INI's labels must come from this list.
HOST_LABELS = ( "dev", "test-vm" )

# The version of the server rule this code serves. The relay posts to a server only when the server
# reports at least the version the relay needs; raise it when a change makes an older server unsafe.
RELAY_RULE_VERSION = 1

# Where the relay keeps the seat names it last saw on each remote host, under this repo's fleet data root.
# The relay writes { "rosters": { "<host label>": [ "<persona>", ... ] } }; the DM server only reads it.
RELAY_STATE_DIR  = "vm-dm-relay"
RELAY_STATE_NAME = "state.json"

ROUTE_RELAY  = "relay"
ROUTE_LOCAL  = "local"
ROUTE_REFUSE = "refuse"


def split_qualified( recipient ):
    """
    Split a host-qualified address at its last "@".

    Requires:
        - recipient is a string or None

    Ensures:
        - returns None when recipient is None or holds no "@", so the caller resolves it as before
        - otherwise returns ( persona, label ): the persona stripped, the label stripped and lower-cased
        - splits at the last "@", so a persona name can never be read as a host label
    """
    if recipient is None or "@" not in recipient: return None
    persona, _, label = recipient.rpartition( "@" )
    return persona.strip(), label.strip().lower()


def read_relay_settings( reader=None ):
    """
    Read this server's host label, the remote host labels and the relay mailbox tag.

    Requires:
        - reader is None (read lupin-app.ini through ConfigurationManager) or a callable
          reader( key, default ) returning a string

    Ensures:
        - returns { own_label, remote_labels, relay_tag }; labels are lower-cased and stripped,
          remote_labels is a set, and own_label is "" when unset
        - a config-read failure returns own_label "" and no remote labels, which refuses every
          qualified address: it never lets one fall through to the guesser

    Raises:
        - nothing
    """
    try:
        if reader is None:
            from cosa.config.configuration_manager import ConfigurationManager
            cm     = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
            reader = lambda key, default: cm.get( key, default=default )
        own     = ( reader( LABEL_KEY, "" ) or "" ).strip().lower()
        remotes = set( split_csv( reader( REMOTE_HOSTS_KEY, "" ), lower=True ) )
        tag     = ( reader( MAILBOX_TAG_KEY, DEFAULT_RELAY_TAG ) or DEFAULT_RELAY_TAG ).strip()
    except Exception as e:
        print( f"[dm-address] WARNING: relay settings unreadable, every qualified address is refused: {e}" )
        return { "own_label": "", "remote_labels": set(), "relay_tag": DEFAULT_RELAY_TAG }
    return { "own_label": own, "remote_labels": remotes - { own }, "relay_tag": tag }


def _refusal( error, recipient, settings, action ):
    """
    Build a 422 refusal for a qualified address.

    Ensures:
        - returns { route, http_status: 422, detail } where detail names the error, the address as
          supplied, this host's label, the remote labels, and what the caller should do instead
    """
    return {
        "route"       : ROUTE_REFUSE,
        "http_status" : 422,
        "detail"      : {
            "error"                 : error,
            "supplied_persona"      : recipient,
            "this_host_label"       : settings[ "own_label" ],
            "remote_host_labels"    : sorted( settings[ "remote_labels" ] ),
            "suggested_next_action" : action,
        },
    }


def route_recipient( recipient, settings ):
    """
    Decide where a recipient persona goes before any name matching runs.

    Requires:
        - recipient is the request's recipient_persona, a string or None
        - settings is the dict read_relay_settings returns

    Ensures:
        - returns None for a recipient with no "@": the caller resolves it exactly as before
        - returns { route: "relay", session_id: <relay tag>, persona_name: <address> } when the label
          is a configured remote host; the address is kept whole for the relay to carry
        - returns { route: "local", persona: <bare name> } when the label is this host's own label; the
          caller must then match by exact normalized name only, never through the guesser
        - returns a 422 refusal when cross-host addressing is not configured here, when the persona or
          the label is empty, or when the label is unknown
        - never calls a name matcher, so a qualified address cannot reach the guesser through this function
    """
    parts = split_qualified( recipient )
    if parts is None: return None
    persona, label = parts
    if not settings[ "own_label" ]:
        return _refusal( "cross_host_addressing_off", recipient, settings,
                         "This server has no host label, so it cannot route an address with '@'. Send to a bare persona name." )
    if not persona or not label:
        return _refusal( "malformed_host_address", recipient, settings,
                         "Write the address as <persona>@<host label>, for example maria@test-vm." )
    if label == settings[ "own_label" ]:
        return { "route": ROUTE_LOCAL, "persona": persona }
    if label in settings[ "remote_labels" ]:
        return { "route": ROUTE_RELAY, "session_id": settings[ "relay_tag" ], "persona_name": f"{persona}@{label}" }
    return _refusal( "unknown_host_label", recipient, settings,
                     "Use this host's label or one of the remote host labels listed here." )


def relay_state_path( root=None ):
    """
    Name the relay's state file under the fleet data root.

    Requires:
        - root is None (this checkout) or the path of a repository

    Ensures:
        - returns the same path for the relay that writes it and for every reader
    """
    from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
    return os.path.join( str( fleet_data_root( root ) ), RELAY_STATE_DIR, RELAY_STATE_NAME )


def read_relay_entry( message_id, path=None ):
    """
    Read what the relay has recorded about one message.

    Requires:
        - message_id is the id the sending server gave the DM
        - path is None (the relay's state file) or a file path

    Ensures:
        - returns the entry stored under message_id in the file's "ledger" object
        - returns None when there is no such entry, or the file is missing, unreadable or not that shape

    Raises:
        - nothing
    """
    entry = load_json_section( path or relay_state_path(), "ledger" ).get( message_id )
    return entry if isinstance( entry, dict ) else None


def read_remote_rosters( path=None ):
    """
    Read the seat names the relay last saw on each remote host.

    Requires:
        - path is None (the relay's state file under the fleet data root) or a file path

    Ensures:
        - returns { host label: [ persona names ] } from the file's "rosters" object
        - returns {} when the file is missing, unreadable or not that shape

    Raises:
        - nothing
    """
    try:
        if path is None: path = relay_state_path()
        return { label: [ str( name ) for name in names ] for label, names in load_json_section( path, "rosters" ).items() }
    except ( OSError, ValueError, TypeError ):
        return {}


def add_remote_hint( resolution, recipient, settings, rosters_fn ):
    """
    Add "did you mean <name>@<host>?" to a failed bare-name lookup.

    Requires:
        - resolution is a `_resolve_dm_recipient` result for the bare name recipient
        - settings is the dict read_relay_settings returns
        - rosters_fn() returns the dict read_remote_rosters returns

    Ensures:
        - returns resolution unchanged unless it is a 422 recipient_not_found and a configured remote
          host's roster holds the name (exact normalized match)
        - otherwise puts the question in front of detail["suggested_next_action"]; nothing is sent anywhere
        - rosters_fn is called only for such a 422
    """
    if resolution[ "http_status" ] != 422 or resolution[ "detail" ].get( "error" ) != "recipient_not_found":
        return resolution
    from lupin_mcp.commons_persona_matcher import match_persona_exact
    rosters = rosters_fn()
    for label in sorted( settings[ "remote_labels" ] ):
        name = match_persona_exact( recipient, rosters.get( label, [] ) )
        if name is None: continue
        detail = resolution[ "detail" ]
        detail[ "suggested_next_action" ] = f"Did you mean {name}@{label}? {detail[ 'suggested_next_action' ]}"
        break
    return resolution


def quick_smoke_test():
    """
    Print the routing of a few addresses under the dev host's settings.

    Ensures:
        - prints one line per address, then a final verdict line that reads pass or fail; touches no server
    """
    settings = { "own_label": "dev", "remote_labels": { "test-vm" }, "relay_tag": DEFAULT_RELAY_TAG }
    cases    = {
        "maria"           : None,
        "maria@test-vm"   : ROUTE_RELAY,
        "mr radio@dev"    : ROUTE_LOCAL,
        "maria@nowhere"   : ROUTE_REFUSE,
        "@test-vm"        : ROUTE_REFUSE,
    }
    ok = True
    for address, want in cases.items():
        got   = route_recipient( address, settings )
        route = got[ "route" ] if got else None
        ok    = ok and route == want
        print( f"  {'✓' if route == want else '✗'} {address!r} -> {route}" )
    print( "PASS" if ok else "FAIL" )


if __name__ == "__main__":
    quick_smoke_test()
