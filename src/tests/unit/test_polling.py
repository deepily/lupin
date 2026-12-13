"""The shared wait loop, and the wait for a server to answer."""
from cosa.utils import polling


class Clock:
    """A clock that moves only when something sleeps."""

    def __init__( self ):
        """Ensures: starts at 100 seconds with no sleep taken."""
        self.now, self.slept = 100.0, []

    def __call__( self ):
        """Ensures: returns the time."""
        return self.now

    def sleep( self, seconds ):
        """Ensures: records the sleep and moves the time."""
        self.slept.append( seconds )
        self.now += seconds


def answering_after( misses ):
    """Ensures: returns ( probe, seen ); the probe answers True after `misses` failures."""
    seen = []
    def probe( url ):
        """Ensures: records the address and answers."""
        seen.append( url )
        return len( seen ) > misses
    return probe, seen


def test_a_server_that_answers_at_once_costs_no_sleep():
    clock, ( probe, seen ) = Clock(), answering_after( 0 )
    assert polling.wait_for_server( probe=probe, sleep=clock.sleep, clock=clock ) == ( True, 0 )
    assert clock.slept == [] and seen == [ "http://localhost:7999" ]


def test_a_server_that_answers_later_reports_the_seconds_waited():
    clock, ( probe, seen ) = Clock(), answering_after( 3 )
    assert polling.wait_for_server( probe=probe, sleep=clock.sleep, clock=clock ) == ( True, 30 )
    assert clock.slept == [ 10, 10, 10 ] and len( seen ) == 4


def test_a_server_that_never_answers_gives_up_after_five_minutes():
    clock, ( probe, seen ) = Clock(), answering_after( 10 ** 6 )
    assert polling.wait_for_server( probe=probe, sleep=clock.sleep, clock=clock ) == ( False, 300 )
    assert len( seen ) == 31 and set( clock.slept ) == { 10 }


def test_the_default_probe_asks_the_health_address( monkeypatch ):
    from lupin_mcp.reuse_harness import commands
    asked = []
    monkeypatch.setattr( commands, "answers_health", lambda url: asked.append( url ) or True )
    assert polling.wait_for_server( "http://there:1" ) == ( True, 0 ) and asked == [ "http://there:1" ]
