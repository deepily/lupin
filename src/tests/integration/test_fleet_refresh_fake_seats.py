"""
Integration: one refresh over a fleet of fake seats.

The seats are fresh, old and idle, old and busy, silent, and without the report tool.
The refresher gets a fake sender, clock and event sink, so no message leaves the process.
The scenarios come from the fleet map plan. The refresh route is not exercised here.
"""

from datetime import datetime, timedelta, timezone

import pytest

ANSWER_LIMIT_S = 90


class _Wiring:
    """
    A refresher over fake seats; the one place that touches the server code.

    Ensures:
        - messages and events are recorded, never sent
        - time moves only when a test calls advance
    """

    old_age_s  = 600
    cooldown_s = 180

    def __init__( self ):
        from cosa.rest.fleet_refresh import FleetRefresher

        self.now      = datetime( 2026, 11, 29, 23, 0, tzinfo=timezone.utc )
        self.seats    = {}                   # name -> the seat dict the refresher is handed
        self._asked   = []
        self._pushed  = []
        self.refresher = FleetRefresher(
            send_fn               = self._send,
            clock_fn              = lambda: self.now,
            emit_fn               = self._emit,
            stale_seconds         = self.old_age_s,
            cooldown_seconds      = self.cooldown_s,
            reply_timeout_seconds = ANSWER_LIMIT_S,
        )

    def _name( self, session_id ):
        return next( name for name, seat in self.seats.items() if seat[ "session_id" ] == session_id )

    def _send( self, session_id, persona, text ):
        assert text.strip(), "a seat was sent an empty message"
        assert self._name( session_id ) == persona, "the message went to one seat under another's name"
        self._asked.append( persona )
        return True

    def _emit( self, session_id ):
        self._pushed.append( ( self._name( session_id ), self.refresher.state_of( session_id )[ 0 ] ) )

    def add_seat( self, name, has_tool=True, report_age_s=None ):
        """Add one fake seat, with a stored report of that age unless the age is None."""
        as_of = None if report_age_s is None else ( self.now - timedelta( seconds=report_age_s ) ).isoformat()
        self.seats[ name ] = { "session_id": f"stable-{name}", "persona": name, "project": "lupin",
                               "report_as_of": as_of, "has_tool": has_tool }

    def refresh( self ):
        """Start a refresh and return the refresh block with every seat's state."""
        block = self.refresher.start( list( self.seats.values() ) )
        return { "refresh": block, "seats": [ self.seat( name ) for name in self.seats ] }

    def advance( self, seconds ):
        """Move the clock, then run the expiry that production runs on a timer."""
        self.now += timedelta( seconds=seconds )
        self.refresher.expire()

    def answer( self, name ):
        """Record that this seat has published, as the publish route would."""
        self.seats[ name ][ "report_as_of" ] = self.now.isoformat()
        self.refresher.answered( self.seats[ name ][ "session_id" ] )

    def asked( self ):
        """Return the seat names a message was sent to, in order, repeats kept."""
        return list( self._asked )

    def seat( self, name ):
        """Return that seat's refresh state and text as they stand now."""
        state, text = self.refresher.state_of( self.seats[ name ][ "session_id" ] )
        return { "persona": name, "refresh_state": state, "refresh_text": text }

    def pushed( self ):
        """Return (seat name, refresh_state) for every event emitted, in order."""
        return list( self._pushed )


@pytest.fixture
def fleet():
    wiring = _Wiring()
    wiring.add_seat( "fresh",      report_age_s=5 )
    wiring.add_seat( "old_idle",   report_age_s=wiring.old_age_s + 60 )
    wiring.add_seat( "old_busy",   report_age_s=wiring.old_age_s + 60 )
    wiring.add_seat( "silent",     report_age_s=wiring.old_age_s + 60 )
    wiring.add_seat( "never_said", report_age_s=None )
    wiring.add_seat( "no_tool",    report_age_s=None, has_tool=False )
    return wiring


def _states( body ):
    return { seat[ "persona" ]: seat[ "refresh_state" ] for seat in body[ "seats" ] }


def test_refresh_returns_every_seat_at_once_and_asks_only_the_ones_that_need_it( fleet ):
    body = fleet.refresh()

    assert _states( body ) == { "fresh": "idle", "old_idle": "asking", "old_busy": "asking",
                                "silent": "asking", "never_said": "asking", "no_tool": "idle" }
    assert sorted( fleet.asked() ) == [ "never_said", "old_busy", "old_idle", "silent" ]
    assert ( body[ "refresh" ][ "asked" ], body[ "refresh" ][ "answered" ] ) == ( 4, 0 )


def test_a_seat_without_the_tool_is_never_asked_even_after_the_cooldown( fleet ):
    fleet.refresh()
    fleet.advance( fleet.cooldown_s + 1 )
    fleet.refresh()

    assert fleet.asked().count( "silent" ) == 2, "the second refresh asked nobody, so it proves nothing"
    assert "no_tool" not in fleet.asked()
    assert fleet.seat( "no_tool" )[ "refresh_state" ] == "idle"


def test_an_idle_seat_and_a_busy_one_are_answered_as_their_reports_arrive( fleet ):
    fleet.refresh()
    fleet.advance( 5 )
    fleet.answer( "old_idle" )

    assert fleet.seat( "old_idle" )[ "refresh_state" ] == "answered"
    assert fleet.seat( "old_busy" )[ "refresh_state" ] == "asking"

    fleet.advance( ANSWER_LIMIT_S - 10 )
    fleet.answer( "old_busy" )

    assert fleet.seat( "old_busy" )[ "refresh_state" ] == "answered"
    assert [ event for event in fleet.pushed() if event[ 1 ] == "answered" ] == [ ( "old_idle", "answered" ), ( "old_busy", "answered" ) ]


def test_a_silent_seat_is_marked_only_when_the_limit_passes( fleet ):
    fleet.refresh()
    fleet.answer( "old_idle" )
    fleet.advance( ANSWER_LIMIT_S - 1 )

    assert fleet.seat( "silent" )[ "refresh_state" ] == "asking"

    fleet.advance( 2 )

    assert fleet.seat( "silent" )[ "refresh_state" ] == "no_reply"
    assert fleet.seat( "old_idle" )[ "refresh_state" ] == "answered", "an answered seat must not be marked as missed"
    assert fleet.pushed().count( ( "silent", "no_reply" ) ) == 1
    assert ( "old_idle", "no_reply" ) not in fleet.pushed()


def test_an_answer_after_the_limit_still_replaces_no_reply( fleet ):
    fleet.refresh()
    fleet.advance( ANSWER_LIMIT_S + 1 )
    fleet.answer( "old_busy" )

    assert fleet.seat( "old_busy" )[ "refresh_state" ] == "answered"


def test_a_second_refresh_inside_the_cooldown_sends_nothing( fleet ):
    fleet.refresh()
    first = fleet.asked()
    fleet.advance( 1 )
    body = fleet.refresh()

    assert fleet.asked() == first
    assert body[ "refresh" ][ "cooldown_remaining_s" ] > 0
