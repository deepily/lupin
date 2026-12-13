#!/usr/bin/env python3
"""
AgyInboxListener: writes AGY-inbox-tagged notifications to a JSON-lines file.

It connects as the WebSocket session cc-listener-<tag>, so the server's listener emit
reaches it whatever user it logs in as. It keeps only notification_queue_update events
whose job_id equals the tag. The tag has a letter prefix, so it can never equal an
8-hex seat hash and no seat's own listener acts on it.

Run:
    PYTHONPATH=$LUPIN_ROOT/src python -m lupin_cli.agy_inbox.listener [--inbox PATH] [--tag TAG]
"""

import argparse
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone

from cosa.agents.utils.proxy_agents.base_config import DEFAULT_SERVER_HOST, DEFAULT_SERVER_PORT
from cosa.agents.utils.proxy_agents.base_listener import BaseWebSocketListener
from lupin_cli.agy_inbox import DEFAULT_INBOX_PATH, INBOX_TAG

SUBSCRIBED_EVENTS = [ "notification_queue_update" ]
ENTRY_FIELDS      = ( "id", "sender_id", "sender_persona", "voice_persona", "title", "message", "abstract", "job_id", "timestamp" )


def entry_from_event( event_type, event_data, tag ):
    """
    Pick out a notification addressed to the inbox tag.

    Requires:
        - event_type is a string; event_data is a dict; tag is a non-empty string

    Ensures:
        - returns a dict of ENTRY_FIELDS (missing ones as None) when the event is a
          notification_queue_update whose notification carries job_id == tag
        - returns None for every other event, and for a payload with no notification dict
    """
    if event_type != "notification_queue_update": return None
    notification = event_data.get( "notification" )
    if not isinstance( notification, dict ): return None
    if notification.get( "job_id" ) != tag: return None
    return { field: notification.get( field ) for field in ENTRY_FIELDS }


def append_entry( path, entry ):
    """
    Append one entry to the inbox file as a single JSON line.

    Requires:
        - path is a writable file path; its directory is created when absent
        - entry is a JSON-serialisable dict

    Ensures:
        - the file gains exactly one line, ending in a newline, written in one call
          so a reader never sees half a line from this writer
    """
    os.makedirs( os.path.dirname( path ) or ".", exist_ok=True )
    line = json.dumps( entry, ensure_ascii=False ) + "\n"
    with open( path, "a", encoding="utf-8" ) as handle:
        handle.write( line )


class AgyInboxListener( BaseWebSocketListener ):
    """
    Listener that appends inbox-tagged notifications to a JSON-lines file.

    Requires:
        - email and password authenticate against the Lupin server
        - inbox_path is a writable file path

    Ensures:
        - every kept notification is written once, even when the server sends it again
          after a reconnect (deduplicated on the notification id)
        - received_at strictly increases from line to line, so a reader's
          "newer than my mark" test never skips or repeats a line
        - an unavailable server never stops it; refused logins do
    """

    LOG_PREFIX     = "[AGY-Inbox]"
    KEEPS_RETRYING = True     # nothing restarts this listener after a long server restart

    def __init__( self, email, password, inbox_path=DEFAULT_INBOX_PATH, tag=INBOX_TAG,
                  host=DEFAULT_SERVER_HOST, port=DEFAULT_SERVER_PORT, debug=False, verbose=False ):
        """
        Initialise the listener; nothing connects until run().

        Requires:
            - email and password are non-empty strings
            - tag is a non-empty string matching the sender's job_id

        Ensures:
            - the WebSocket session id is cc-listener-<tag>
        """
        super().__init__(
            email             = email,
            password          = password,
            session_id        = f"cc-listener-{tag}",
            on_event          = self._handle_event,
            subscribed_events = SUBSCRIBED_EVENTS,
            host              = host,
            port              = port,
            debug             = debug,
            verbose           = verbose,
        )
        self.inbox_path       = inbox_path
        self.tag              = tag
        self._seen_ids        = set()
        self._last_received   = None
        self.written_count    = 0

    def _next_received_at( self ):
        """
        Return a UTC time stamp later than every one this listener has written.

        Ensures:
            - returns an ISO-8601 string with microseconds and a +00:00 offset
            - each call's value is strictly later than the previous call's
        """
        now = datetime.now( timezone.utc )
        if self._last_received is not None and now <= self._last_received:
            now = self._last_received + timedelta( microseconds=1 )
        self._last_received = now
        return now.isoformat( timespec="microseconds" )

    async def _handle_event( self, event_type, event_data ):
        """
        Append an inbox-tagged notification to the file; ignore everything else.

        Requires:
            - event_type is a string; event_data is a dict

        Ensures:
            - a match not seen before gains received_at and is appended once
            - a repeat of a seen notification id is dropped
            - a failed write is logged and never raises, so the connection stays up
        """
        entry = entry_from_event( event_type, event_data, self.tag )
        if entry is None: return
        notification_id = entry[ "id" ]
        if notification_id is not None and notification_id in self._seen_ids:
            if self.debug: self._log( f"{self.LOG_PREFIX} Duplicate {notification_id} dropped" )
            return
        entry = { "received_at": self._next_received_at(), **entry }
        try:
            append_entry( self.inbox_path, entry )
        except OSError as e:
            self._log( f"{self.LOG_PREFIX} ERROR writing {self.inbox_path}: {e!r}" )
            return
        if notification_id is not None: self._seen_ids.add( notification_id )
        self.written_count += 1
        self._log( f"{self.LOG_PREFIX} Wrote #{self.written_count} from {entry[ 'sender_id' ]}" )


def build_parser():
    """
    Build the command-line parser.

    Ensures:
        - returns a parser with --inbox, --tag, --host, --port and --debug
    """
    parser = argparse.ArgumentParser( description="Write AGY-inbox notifications to a JSON-lines file." )
    parser.add_argument( "--inbox", default=DEFAULT_INBOX_PATH, help=f"Inbox file (default: {DEFAULT_INBOX_PATH})" )
    parser.add_argument( "--tag", default=INBOX_TAG, help=f"job_id the sender uses (default: {INBOX_TAG})" )
    parser.add_argument( "--host", default=DEFAULT_SERVER_HOST, help="Lupin server host" )
    parser.add_argument( "--port", type=int, default=DEFAULT_SERVER_PORT, help="Lupin server port" )
    parser.add_argument( "--debug", action="store_true", help="Log every match and duplicate" )
    return parser


def main( argv=None ):
    """
    Run the listener until interrupted, using the hook service-account credentials.

    Requires:
        - ~/.lupin/config (or a project credential file) holds the hook credentials

    Ensures:
        - returns 0 after a keyboard interrupt; credential errors propagate
    """
    from lupin_cli.claude_code.hooks.lib.hook_credentials import get_hook_credentials

    args            = build_parser().parse_args( argv )
    email, password = get_hook_credentials()
    listener        = AgyInboxListener( email, password, inbox_path=args.inbox, tag=args.tag,
                                        host=args.host, port=args.port, debug=args.debug )
    try:
        asyncio.run( listener.run() )
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point; main() is tested directly
    raise SystemExit( main() )
