"""
The fleet map's refresh: ask the seats whose report is old, and follow who answers.

The state lives in memory, so a server bounce forgets a refresh in flight. The reports
themselves are in the database. The send, the clock and the event emit are injected, so a
test drives a whole refresh with fake seats.

A session id here is the stable one, which is what the fleet state lists.
"""

import threading
from datetime import datetime

from cosa.agents.heartbeat_arbiter.fleet_render import _fmt_age
from cosa.utils.iso_timestamp import parse_iso


ASK_TEXT = "Fleet map refresh: publish your report now with publish_fleet_report. No reply to this message is needed."

IDLE     = "idle"
ASKING   = "asking"
ANSWERED = "answered"
NO_REPLY = "no_reply"


class FleetRefresher:
    """One server's view of the latest refresh. Safe to call from several threads."""

    def __init__( self, send_fn, clock_fn, emit_fn, stale_seconds, cooldown_seconds, reply_timeout_seconds ):
        """
        Hold the seams and the three limits.

        Requires:
            - send_fn( session_id, persona, text ) returns True when the message was handed over
            - clock_fn() returns an aware datetime
            - emit_fn( session_id ) pushes that seat's card to the browser
        """
        self._send_fn      = send_fn
        self._clock_fn     = clock_fn
        self._emit_fn      = emit_fn
        self.stale_seconds         = stale_seconds
        self.cooldown_seconds      = cooldown_seconds
        self.reply_timeout_seconds = reply_timeout_seconds
        self._lock         = threading.Lock()
        self._asks         = { }
        self._unsent       = set()
        self._started      = None

    def start( self, seats ):
        """
        Ask every seat that has the report tool and no report younger than the stale limit.

        Requires:
            - seats is a list of { session_id, persona, project, report_as_of, has_tool }

        Ensures:
            - inside the cooldown nothing is sent and the last refresh stands
            - otherwise each due seat is sent ASK_TEXT once and is asking
            - a seat whose send fails or raises is no_reply at once, shown as "request not sent"
            - the cooldown starts only when at least one seat was due
            - returns the refresh block
        """
        with self._lock:
            now = self._clock_fn()
            if self._cooldown_left( now ) > 0:
                return self._block( now )
            due        = [ seat for seat in seats if seat[ "has_tool" ] and self._is_old( seat[ "report_as_of" ], now ) ]
            self._asks = { seat[ "session_id" ]: ( ASKING, now ) for seat in due }
            self._unsent.clear()
            if due: self._started = now

        for seat in due:
            try:
                sent = self._send_fn( seat[ "session_id" ], seat[ "persona" ], ASK_TEXT )
            except Exception as error:
                print( f"[FLEET-MAP] ask to {seat[ 'persona' ]} failed: {type( error ).__name__}: {error}", flush=True )
                sent = False
            if not sent:
                with self._lock:
                    self._unsent.add( seat[ "session_id" ] )
                self._move( seat[ "session_id" ], ( ASKING, ), NO_REPLY )
        return self.block()

    def answered( self, session_id ):
        """
        Record that a seat published.

        Ensures:
            - an asked seat, even one already marked no_reply, becomes answered and its card is pushed
            - a seat that was not asked is left alone
        """
        self._move( session_id, ( ASKING, NO_REPLY ), ANSWERED )

    def expire( self ):
        """
        Mark every ask older than the reply limit as no_reply, and push each such card.

        Ensures:
            - an ask is overdue once reply_timeout_seconds have passed since the refresh asked it
        """
        now = self._clock_fn()
        with self._lock:
            overdue = [ sid for sid, ( state, at ) in self._asks.items()
                        if state == ASKING and ( now - at ).total_seconds() >= self.reply_timeout_seconds ]
        for session_id in overdue:
            self._move( session_id, ( ASKING, ), NO_REPLY )

    def state_of( self, session_id ):
        """
        One seat's refresh state and the sentence shown for it.

        Ensures:
            - returns ( refresh_state, refresh_text ); an unasked seat is ( "idle", "" )
        """
        with self._lock:
            entry  = self._asks.get( session_id )
            unsent = session_id in self._unsent
        if entry is None: return ( IDLE, "" )
        state, at = entry
        if state == ASKING:   return ( state, "asking" )
        if state == NO_REPLY and unsent: return ( state, "request not sent" )
        if state == NO_REPLY: return ( state, f"no reply after {self.reply_timeout_seconds}s" )
        return ( state, f"answered {_fmt_age( ( self._clock_fn() - at ).total_seconds() )} ago" )

    def block( self ):
        """The refresh summary: { in_progress, asked, answered, cooldown_remaining_s }."""
        with self._lock:
            return self._block( self._clock_fn() )

    def _move( self, session_id, from_states, to_state ):
        """
        Change one ask's state and push its card.

        Ensures:
            - does nothing unless the seat is in one of from_states
            - a failing emit is printed and swallowed, so a publish never fails on a push
        """
        with self._lock:
            entry = self._asks.get( session_id )
            if entry is None or entry[ 0 ] not in from_states:
                return
            self._asks[ session_id ] = ( to_state, self._clock_fn() )
        try:
            self._emit_fn( session_id )
        except Exception as error:
            print( f"[FLEET-MAP] push for {session_id[ :8 ]} failed: {type( error ).__name__}: {error}", flush=True )

    def _block( self, now: datetime ):
        """The summary, for a caller that holds the lock."""
        states = [ state for state, _ in self._asks.values() ]
        return {
            "in_progress"          : ASKING in states,
            "asked"                : len( states ),
            "answered"             : states.count( ANSWERED ),
            "cooldown_remaining_s" : self._cooldown_left( now ),
        }

    def _cooldown_left( self, now: datetime ):
        """Whole seconds until another refresh may send, never below zero."""
        if self._started is None: return 0
        return max( 0, int( self.cooldown_seconds - ( now - self._started ).total_seconds() ) )

    def _is_old( self, report_as_of, now: datetime ):
        """True with no readable report stamp, or one older than the stale limit."""
        stamp = parse_iso( report_as_of )
        return stamp is None or ( now - stamp ).total_seconds() > self.stale_seconds
