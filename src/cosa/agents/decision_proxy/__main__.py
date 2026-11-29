#!/usr/bin/env python3
"""
CLI entry point for the Decision Proxy Agent.

Connects to the Lupin WebSocket, subscribes to notification events,
and automatically handles decisions using a trust-aware strategy chain.

Usage:
    python -m cosa.agents.decision_proxy
    python -m cosa.agents.decision_proxy --profile swe_team --trust-mode shadow
    python -m cosa.agents.decision_proxy --debug --verbose
    python -m cosa.agents.decision_proxy --dry-run

Profiles:
    swe_team: SWE engineering decisions (deployment, testing, deps, etc.)
"""

import argparse
import asyncio
import signal
import sys

from cosa.agents.utils.proxy_agents.base_cli import add_common_args
from cosa.agents.decision_proxy.config import (
    DEFAULT_SESSION_ID,
    DEFAULT_PROFILE,
    DEFAULT_TRUST_MODE,
    TRUST_MODE_CHOICES,
    TRUST_LEVELS,
    get_credentials,
    earned_trust_enabled,
)
from cosa.agents.decision_proxy.listener import DecisionListener
from cosa.agents.decision_proxy.responder import DecisionResponder
from cosa.agents.decision_proxy.user_presence import responder_presence_kwargs
from cosa.agents.decision_proxy.voice_io import notify


# Available profiles — domain layers register themselves here
AVAILABLE_PROFILES = {
    "swe_team" : {
        "description" : "SWE engineering decisions (deployment, testing, deps, architecture, destructive, general)",
        "loader"      : "_load_swe_team_profile",
    },
}


def _load_swe_team_profile( responder, debug=False, user_email=None ):
    """
    Load the SWE team engineering strategy into the responder.

    Requires:
        - cosa.agents.swe_team.proxy package is available

    Ensures:
        - Sets domain_strategy on the responder
        - Registers SWE categories with the responder
        - With the earned-trust switch on, restores user_email's stored trust, read-only and once at load
        - With the switch off, every category starts at trust level 1
        - Returns True on success, False on import failure
    """
    # BOTH imports below were previously wrong names that config/engineering_strategy
    # never defined — `SweEngineeringStrategy` and `ACCEPTED_SENDERS` — so this block
    # raised ImportError on EVERY start and the profile silently fell through to
    # shadow-only with an empty allowlist (960a4ec9). The real symbols are the
    # package-level `EngineeringStrategy` and the `swe_proxy_config_from_config_mgr`
    # factory whose `accepted_senders` (INI-overridable, defaulting to the three
    # swe.* addresses) is the allowlist.
    try:
        from cosa.agents.swe_team.strategy_builder import build_ini_engineering_strategy, load_trust_state

        strategy, swe_cfg = build_ini_engineering_strategy(
            trust_mode = responder.trust_mode,
            debug      = debug,
        )
        if earned_trust_enabled():
            restored = load_trust_state( strategy, user_email )
            print( f"[DecisionProxy] Earned trust on: restored {restored} categories" )
        responder.set_domain_strategy( strategy )
        responder.accepted_senders = swe_cfg[ "accepted_senders" ]

        if debug: print( "[DecisionProxy] SWE team profile loaded" )
        return True

    except Exception as e:
        # Widened from ImportError (extra-2 review): a NON-import failure out of
        # swe_proxy_config_from_config_mgr or EngineeringStrategy construction would
        # otherwise escape this handler and crash main() with a traceback — the same
        # "dead profile" outcome, just louder and uglier. ANY load failure returns
        # False so main() makes ONE clean refuse-to-start decision. Broad is correct
        # here because the caller treats False as "refuse to start", never "continue
        # degraded" — so nothing is masked, it is surfaced and then halted.
        print( f"[DecisionProxy] SWE team profile failed to load ({type( e ).__name__}): {e}" )
        return False


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog        = "decision_proxy",
        description = "Decision Proxy Agent — trust-aware autonomous decision-making"
    )

    # Add shared args (host, port, email, password, session-id, debug, verbose, dry-run)
    add_common_args( parser )

    # Override session-id default
    for action in parser._actions:
        if hasattr( action, "dest" ) and action.dest == "session_id":
            action.default = DEFAULT_SESSION_ID
            break

    # Decision-proxy-specific args
    parser.add_argument(
        "--profile",
        default = DEFAULT_PROFILE,
        choices = list( AVAILABLE_PROFILES.keys() ),
        help    = f"Domain profile to load (default: {DEFAULT_PROFILE})"
    )
    parser.add_argument(
        "--trust-mode",
        default = DEFAULT_TRUST_MODE,
        choices = TRUST_MODE_CHOICES,
        help    = f"Trust operating mode (default: {DEFAULT_TRUST_MODE})"
    )

    return parser.parse_args()


async def main():
    """
    Main async entry point — sets up listener and responder, runs event loop.

    Ensures:
        - Connects to WebSocket and starts listening
        - Loads domain profile strategy
        - Handles Ctrl+C gracefully
        - Prints statistics on exit
    """
    args = parse_args()

    # Verbose implies debug
    if args.verbose:
        args.debug = True

    # Dry run implies debug
    if args.dry_run:
        args.debug = True

    # Resolve login credentials
    try:
        email, password = get_credentials( args.email, args.password )
    except ValueError as e:
        print( f"\n[DecisionProxy] Credential error: {e}" )
        sys.exit( 1 )

    # decision proxy enabled flag (960a4ec9): enforce the master switch the splainer
    # promises ("when false, the proxy will not run"). Read the INI flag and refuse to
    # start before connecting to the WebSocket — the flag is no longer inert.
    from cosa.config.configuration_manager import ConfigurationManager
    config_mgr    = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    proxy_enabled = config_mgr.get( "decision proxy enabled", default=False, return_type="boolean" )
    if not proxy_enabled:
        print( "\n[DecisionProxy] `decision proxy enabled` is false — the proxy will not run. "
               "Set it true in lupin-app.ini to start." )
        return

    # Show startup banner
    profile_info = AVAILABLE_PROFILES.get( args.profile, {} )
    print( "=" * 60 )
    print( "  Decision Proxy Agent" )
    print( "=" * 60 )
    print( f"  Server      : {args.host}:{args.port}" )
    print( f"  Email       : {email}" )
    print( f"  Session     : {args.session_id}" )
    print( f"  Profile     : {args.profile} -- {profile_info.get( 'description', '' )}" )
    print( f"  Trust Mode  : {args.trust_mode}" )
    print( f"  Debug       : {args.debug}" )
    print( f"  Dry Run     : {args.dry_run}" )

    # Print trust level table
    print( f"\n  Trust Levels:" )
    for level, info in TRUST_LEVELS.items():
        print( f"    L{level}: {info[ 'name' ]:25s} ({info[ 'min_decisions' ]:>5d} decisions) — {info[ 'description' ]}" )

    print( "=" * 60 )

    # Create responder
    responder = DecisionResponder(
        trust_mode = args.trust_mode,
        host       = args.host,
        port       = args.port,
        dry_run    = args.dry_run,
        debug      = args.debug,
        verbose    = args.verbose,
        enabled    = proxy_enabled,
        **responder_presence_kwargs(
            config_mgr, args.host, args.port,
            lambda: listener.authorization,       # read at each fetch; the listener is built below
            args.session_id
        )
    )

    # Load domain profile
    loader_name = profile_info.get( "loader", "" )
    loader_func = globals().get( loader_name )
    # A FAILED profile load must be LOUD, not a silent shadow-only run (960a4ec9).
    # main() previously ignored the loader's return value, so an ImportError left
    # the responder with no strategy AND an empty allowlist, yet the proxy connected
    # and announced itself IDENTICALLY to a healthy load — a dead profile
    # indistinguishable from a live one from outside. Consume the result and refuse
    # to start on failure, the same shape as the enabled=false refusal above.
    if not loader_func:
        print( f"[DecisionProxy] No loader for profile '{args.profile}' — refusing to start." )
        sys.exit( 1 )
    if not loader_func( responder, debug=args.debug, user_email=email ):
        print( f"[DecisionProxy] Profile '{args.profile}' failed to load — refusing to start "
               f"(a dead profile must not masquerade as a healthy one)." )
        sys.exit( 1 )

    print( "\nListening for decisions... (Ctrl+C to stop)\n" )

    # Create listener
    listener = DecisionListener(
        email      = email,
        password   = password,
        session_id = args.session_id,
        on_event   = responder.handle_event,
        host       = args.host,
        port       = args.port,
        debug      = args.debug,
        verbose    = args.verbose
    )

    # The answer door requires a credential (row e20e249a): every answer this proxy posts
    # carries the token its listener logged in with, read at post time.
    responder.authorization_fn = lambda: listener.authorization

    # Send startup notification
    notify(
        f"Decision Proxy connected. Mode: {args.trust_mode}, Profile: {args.profile}",
        priority = "low",
        host     = args.host,
        port     = args.port,
        debug    = args.debug
    )

    # Set up graceful shutdown
    loop = asyncio.get_running_loop()

    def shutdown_handler():
        print( "\n[DecisionProxy] Shutting down..." )
        asyncio.ensure_future( listener.stop() )

    try:
        loop.add_signal_handler( signal.SIGINT, shutdown_handler )
        loop.add_signal_handler( signal.SIGTERM, shutdown_handler )
    except NotImplementedError:
        pass

    try:
        await listener.run()
    except KeyboardInterrupt:
        pass
    finally:
        notify(
            "Decision Proxy disconnected.",
            priority = "low",
            host     = args.host,
            port     = args.port,
            debug    = args.debug
        )
        responder.print_stats()


if __name__ == "__main__":
    try:
        asyncio.run( main() )
    except KeyboardInterrupt:
        print( "\nBye." )
