"""
The token figures of a run's seats, as the status file holds them under `tokens`.

A seat's figures are read by the usage verb, which never stops the seat account. A read that fails keeps the figures
of the last good read and marks them stale. A dismissed seat stays in the totals. None of this is evidence for
scoring: a seat can write its own transcript.
"""
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness.seat_client import USAGE_KEYS


class TokenLedger:
    """Keeps one set of token figures for every session the run has seen."""

    def __init__( self, read, now ):
        """
        Remember how to read a session.

        Requires:
            - read( session_id ) returns a dict of USAGE_KEYS to whole numbers, or raises HarnessError, as SeatClient.usage does
            - now() returns the current timezone-aware moment

        Ensures:
            - nothing is read yet
        """
        self.read     = read
        self.now      = now
        self.sessions = {}
        self.settled  = set()

    def read_sessions( self, live ):
        """
        Read the figures of the live sessions, and of every ended one not yet read since it ended.

        Requires:
            - live holds the session ids of the seats that are running now

        Ensures:
            - a session once seen is kept
            - a good read replaces a session's figures, with stale False and read_at the moment of the read
            - a failed read keeps the old figures, or nulls when there never were any, and sets stale True
            - an ended session is read until one read succeeds, and then no more
        """
        for session_id in live:
            self.sessions.setdefault( session_id, dict( dict.fromkeys( USAGE_KEYS ), stale=True, read_at=None ) )
            self.settled.discard( session_id )
        for session_id, held in self.sessions.items():
            if session_id in self.settled: continue
            try:
                figures = self.read( session_id )
            except err.HarnessError:
                held[ "stale" ] = True
                continue
            held.update( figures, stale=False, read_at=self.now().isoformat() )
            if session_id not in live: self.settled.add( session_id )

    def report( self ):
        """
        Return the figures of each session and their sum.

        Ensures:
            - returns { sessions, total }; total holds USAGE_KEYS summed over every session that was ever read, and stale
            - a total of no read session is null, never 0
            - total is stale when any session's figures are
        """
        read  = [ held for held in self.sessions.values() if held[ "read_at" ] is not None ]
        total = { key : sum( held[ key ] for held in read ) if read else None for key in USAGE_KEYS }
        total[ "stale" ] = any( held[ "stale" ] for held in self.sessions.values() )
        return { "sessions" : { session_id : dict( held ) for session_id, held in self.sessions.items() }, "total" : total }
