"""
Integration: one refresh over a fleet of fake seats.

The seats are fresh, old and idle, old and busy, silent, and without the report tool.
Only `_Wiring` touches the server code. It is not written yet, so every test here fails
until the refresh code exists. The scenarios come from the fleet map plan, not from code.
"""

import pytest

ANSWER_LIMIT_S = 90


class _Wiring:
    """
    The one seam to the server's refresh. Nothing else in this module may import it.

    Requires, once written:
        - the message sender and the clock are replaced, so no message leaves the process
        - reports and task data live in a throwaway database
    """

    old_age_s  = None        # a report older than this is asked for again
    cooldown_s = None        # a second refresh inside this sends nothing

    def add_seat( self, name, has_tool=True, report_age_s=None ):
        """Add one fake seat, with a stored report of that age unless the age is None."""
        raise NotImplementedError( "waiting on the step 3 refresh interface" )

    def refresh( self ):
        """Call the refresh route and return its body."""
        raise NotImplementedError( "waiting on the step 3 refresh interface" )

    def advance( self, seconds ):
        """Move the injected clock and let anything due run."""
        raise NotImplementedError( "waiting on the step 3 refresh interface" )

    def answer( self, name ):
        """Publish a report for that seat, as the seat itself would."""
        raise NotImplementedError( "waiting on the step 3 refresh interface" )

    def asked( self ):
        """Return the seat names a message was sent to, in order, repeats kept."""
        raise NotImplementedError( "waiting on the step 3 refresh interface" )

    def seat( self, name ):
        """Return that seat's entry as a client would read it now."""
        raise NotImplementedError( "waiting on the step 3 refresh interface" )

    def pushed( self ):
        """Return (seat name, refresh_state) for every websocket event sent, in order."""
        raise NotImplementedError( "waiting on the step 3 refresh interface" )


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


def test_a_seat_without_the_tool_is_never_asked_and_says_why( fleet ):
    fleet.refresh()
    fleet.advance( fleet.cooldown_s + 1 )
    fleet.refresh()

    assert "no_tool" not in fleet.asked()
    assert fleet.seat( "no_tool" )[ "no_report_text" ] == "no report: needs a restart"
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
