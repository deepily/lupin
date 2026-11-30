"""The fleet map refresh: who is asked, the cooldown, answers and misses."""

import datetime

import pytest

from cosa.rest.fleet_refresh import ASK_TEXT, FleetRefresher


START = datetime.datetime( 2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc )


class World:
    """A fake clock, a fake sender and the pushes, each seen with the state at push time."""

    def __init__( self, send_result=True, emit_error=None ):
        self.now    = START
        self.sent   = [ ]
        self.pushed = [ ]
        self.send_result = send_result
        self.emit_error  = emit_error
        self.refresher   = FleetRefresher( self.send, lambda: self.now, self.emit,
                                           stale_seconds=600, cooldown_seconds=180, reply_timeout_seconds=90 )

    def send( self, session_id, persona, text ):
        self.sent.append( ( session_id, persona, text ) )
        if isinstance( self.send_result, Exception ): raise self.send_result
        return self.send_result

    def emit( self, session_id ):
        if self.emit_error: raise self.emit_error
        self.pushed.append( ( session_id, self.refresher.state_of( session_id )[ 0 ] ) )

    def later( self, seconds ):
        self.now += datetime.timedelta( seconds=seconds )


def _seat( sid, age=None, has_tool=True ):
    stamp = None if age is None else ( START - datetime.timedelta( seconds=age ) ).isoformat()
    return { "session_id": sid, "persona": sid, "project": "lupin", "report_as_of": stamp, "has_tool": has_tool }


def test_only_a_seat_with_the_tool_and_an_old_or_missing_report_is_asked():
    world = World()
    block = world.refresher.start( [ _seat( "fresh", age=600 ), _seat( "old", age=601 ), _seat( "never" ),
                                     _seat( "no-tool", has_tool=False ), _seat( "junk" ) | { "report_as_of": "soon" } ] )
    assert [ s[ 0 ] for s in world.sent ] == [ "old", "never", "junk" ]
    assert { s[ 2 ] for s in world.sent } == { ASK_TEXT }
    assert block == { "in_progress": True, "asked": 3, "answered": 0, "cooldown_remaining_s": 180 }
    assert world.refresher.state_of( "old" ) == ( "asking", "asking" )
    assert world.refresher.state_of( "fresh" ) == ( "idle", "" )


def test_the_cooldown_sends_nothing_and_counts_down_then_lets_a_refresh_through():
    world = World()
    world.refresher.start( [ _seat( "a" ) ] )
    world.later( 179 )
    assert world.refresher.start( [ _seat( "b" ) ] )[ "cooldown_remaining_s" ] == 1
    assert [ s[ 0 ] for s in world.sent ] == [ "a" ]
    world.later( 1 )
    assert world.refresher.start( [ _seat( "b" ) ] )[ "asked" ] == 1
    assert [ s[ 0 ] for s in world.sent ] == [ "a", "b" ]
    assert world.refresher.state_of( "a" ) == ( "idle", "" )


def test_a_refresh_with_nobody_due_starts_no_cooldown():
    world = World()
    assert world.refresher.start( [ _seat( "fresh", age=1 ) ] ) == { "in_progress": False, "asked": 0, "answered": 0, "cooldown_remaining_s": 0 }


@pytest.mark.parametrize( "result", [ False, RuntimeError( "no route" ) ] )
def test_a_failed_send_is_no_reply_at_once_and_pushed( result ):
    world = World( send_result=result )
    block = world.refresher.start( [ _seat( "a" ), _seat( "b" ) ] )
    assert world.pushed == [ ( "a", "no_reply" ), ( "b", "no_reply" ) ]
    assert block[ "in_progress" ] is False and block[ "asked" ] == 2
    assert world.refresher.state_of( "a" ) == ( "no_reply", "request not sent" )


def test_a_new_refresh_forgets_that_an_earlier_send_failed():
    world = World( send_result=False )
    world.refresher.start( [ _seat( "a" ) ] )
    world.send_result = True
    world.later( 180 )
    world.refresher.start( [ _seat( "a" ) ] )
    world.later( 90 )
    world.refresher.expire()
    assert world.refresher.state_of( "a" ) == ( "no_reply", "no reply after 90s" )


def test_an_answer_pushes_the_card_with_its_new_state_and_ages():
    world = World()
    world.refresher.start( [ _seat( "a" ) ] )
    world.refresher.answered( "a" )
    assert world.pushed == [ ( "a", "answered" ) ]
    world.later( 3 )
    assert world.refresher.state_of( "a" ) == ( "answered", "answered 3s ago" )
    assert world.refresher.block()[ "answered" ] == 1 and world.refresher.block()[ "in_progress" ] is False


def test_silence_is_a_miss_only_once_the_limit_has_passed_and_only_pushed_once():
    world = World()
    world.refresher.start( [ _seat( "quiet" ), _seat( "quick" ) ] )
    world.refresher.answered( "quick" )
    world.later( 89 )
    world.refresher.expire()
    assert world.refresher.state_of( "quiet" )[ 0 ] == "asking"
    world.later( 1 )
    world.refresher.expire()
    world.refresher.expire()
    assert world.pushed == [ ( "quick", "answered" ), ( "quiet", "no_reply" ) ]
    assert world.refresher.state_of( "quiet" ) == ( "no_reply", "no reply after 90s" )


def test_a_late_answer_turns_a_miss_into_answered():
    world = World()
    world.refresher.start( [ _seat( "a" ) ] )
    world.later( 91 )
    world.refresher.expire()
    world.refresher.answered( "a" )
    assert world.pushed[ -1 ] == ( "a", "answered" )


def test_a_publish_from_a_seat_that_was_not_asked_pushes_nothing():
    world = World()
    world.refresher.answered( "stranger" )
    world.refresher.start( [ _seat( "a" ) ] )
    world.refresher.answered( "a" )
    world.refresher.answered( "a" )
    assert world.pushed == [ ( "a", "answered" ) ]


def test_a_failing_push_never_reaches_the_publisher():
    world = World( emit_error=RuntimeError( "no socket" ) )
    world.refresher.start( [ _seat( "a" ) ] )
    world.refresher.answered( "a" )
    assert world.refresher.state_of( "a" )[ 0 ] == "answered"
