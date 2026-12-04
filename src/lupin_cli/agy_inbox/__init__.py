"""
AGY inbox: a polled mailbox for a planner process that is not a fleet seat.

A Claude Code seat sends to it with notify( job_id=INBOX_TAG ). The listener
writes each matching notification as one JSON line, and the reader prints only
the lines newer than its saved mark. Plan: src/rnd/v0.2.5/2026.12.03-agy-maria-notification-bridge-plan.md

Main Components:
- listener: AgyInboxListener, a BaseWebSocketListener subclass that appends to the inbox file
- reader: prints the entries received after the last-read mark, then moves the mark
"""

import os

INBOX_TAG          = "agy-00000001"
DEFAULT_INBOX_PATH = os.path.expanduser( "~/.lupin/agy-inbox.jsonl" )
DEFAULT_MARK_PATH  = os.path.expanduser( "~/.lupin/agy-inbox.last-read" )
