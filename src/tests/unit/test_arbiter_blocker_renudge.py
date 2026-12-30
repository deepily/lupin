"""
A blocker who is already answering is nudged once per chase window.

On 17 December 2026 one blocker got the same "You're blocking worker maria" nudge seven times in 43 minutes.
The blocking item was in progress, and the blocker had posted status and held a fresh hold. The nudges also
offered a dm_send reply that could not be delivered.
"""
import datetime
import json

import pytest

from cosa.agents.heartbeat_arbiter.arbiter_job import PING_MESSAGE_TEMPLATE
from cosa.agents.heartbeat_arbiter import dependency_graph
from lupin_arbiter_app.arbiter_live_notify import build_dm_send_payload
from lupin_cli.claude_code.hooks.lib.hook_common import build_peer_dm_reminder
from tests.unit.test_heartbeat_arbiter_job import FakeClock, FakeGateway, _event, _make_job, _write_events


T0     = datetime.datetime( 2026, 6, 5, 12, 0, 0, tzinfo=datetime.timezone.utc )
WINDOW = 2700


def _at( seconds ):
    return ( T0 + datetime.timedelta( seconds=seconds ) ).isoformat()


class _PresenceGateway( FakeGateway ):
    """FakeGateway with scripted presence entries; honors `since` like the real store."""
    def __init__( self, entries=None, raises=False, **kw ):
        super().__init__( **kw )
        self.entries = entries or [ ]
        self.raises  = raises

    def read( self, topic, since=None, limit=50 ):
        if topic != "presence":
            return [ ]
        if self.raises:
            raise RuntimeError( "commons down" )
        return [ e for e in self.entries if since is None or e[ "ts" ] > since ][ :limit ]


class _Fleet:
    """Alice waits on Bob: the event files, the owed rows and the holds behind one arbiter job."""
    def __init__( self, tmp_path, gateway=None, blocker_status="in_progress", bob_hold=False, **overrides ):
        self.dir      = str( tmp_path )
        self.clock    = FakeClock( now_iso=_at( 0 ) )
        self.gateway  = gateway if gateway is not None else _PresenceGateway()
        self.bob_hold = bob_hold
        self.owed     = {
            "Alice" : [ { "id": "row-1", "status": "blocked", "blocked_by": [ { "kind": "item", "id": "item-9" } ] } ],
            "Bob"   : [ { "id": "item-9", "status": blocker_status, "blocked_by": [ ] } ],
        }
        self.log      = [ ]
        self.job      = _make_job(
            tmp_path, gateway=self.gateway, clock=self.clock,
            owed_work_fn   = lambda names: self.owed,
            hold_reader_fn = self._read_hold,
            log_fn         = lambda event, **f: self.log.append( ( event, f ) ),
            manager_advisory_cooldown_seconds = overrides.pop( "window", WINDOW ),
            **overrides,
        )

    def _read_hold( self, sid ):
        if sid != "s-bob" or not self.bob_hold:
            return None
        return { "held_at": self.clock.now_iso(), "ttl_seconds": 900, "work_owed": True,
                 "reason": "working the blocking item", "awaiting": "none" }

    def poll( self, seconds, alice_awaiting="peer:Bob" ):
        self.clock._now_iso = _at( seconds )
        _write_events( self.dir, "s-alice", _event( "s-alice", "honored", awaiting=alice_awaiting, persona="Alice", ts=_at( seconds ) ) )
        _write_events( self.dir, "s-bob", _event( "s-bob", "honored", persona="Bob", ts=_at( seconds ) ) )
        self.job._offsets = { }
        self.job._poll_once()

    def nudges( self ):
        return [ body for recipient, body in self.gateway.sent if recipient == "Bob" and "blocking worker" in body ]


def _status_post( persona="Bob", seconds=10 ):
    return { "ts": _at( seconds ), "persona_name": persona, "body": "working it", "sender_session_id": "s-bob" }


# The seven send times of 17 December, as seconds after the first one. At 17:21 to 17:40 the waiter's edge was gone.
INCIDENT = [ ( 0, "peer:Bob" ), ( 66, "peer:Bob" ), ( 384, "peer:Bob" ), ( 800, "none" ),
             ( 2178, "peer:Bob" ), ( 2242, "peer:Bob" ), ( 2562, "peer:Bob" ) ]


@pytest.mark.parametrize( "kwargs", [
    { "bob_hold": True },
    { "gateway": "status" },
], ids=[ "fresh hold", "posted status" ] )
def test_one_nudge_for_an_answering_blocker_across_an_edge_flap( tmp_path, kwargs ):
    if kwargs.get( "gateway" ) == "status":
        kwargs = { "gateway": _PresenceGateway( [ _status_post() ] ) }
    fleet = _Fleet( tmp_path, **kwargs )
    for seconds, awaiting in INCIDENT:
        fleet.poll( seconds, awaiting )
    assert len( fleet.nudges() ) == 1
    reasons = { f[ "reason" ] for e, f in fleet.log if e == "arbiter_blocker_nudge_suppressed" }
    assert reasons == { "hold" if fleet.bob_hold else "status" }


def test_an_answering_blocker_is_nudged_again_after_the_window( tmp_path ):
    fleet = _Fleet( tmp_path, bob_hold=True )
    fleet.poll( 0 )
    fleet.poll( WINDOW - 1 )
    assert len( fleet.nudges() ) == 1
    fleet.poll( WINDOW )
    assert len( fleet.nudges() ) == 2


@pytest.mark.parametrize( "kwargs", [
    { },                                                                      # silent, no hold
    { "bob_hold": True, "blocker_status": "queued" },                         # nobody is working the item
    { "bob_hold": True, "window": 0 },                                        # window switched off
    { "gateway": "stale" },                                                   # status older than the window
    { "gateway": "other" },                                                   # someone else's status
    { "gateway": "down" },                                                    # presence unreadable
], ids=[ "silent", "item not in progress", "window zero", "stale status", "other persona", "presence down" ] )
def test_the_backoff_still_renudges_when_the_blocker_is_not_answering( tmp_path, kwargs ):
    gateways = {
        "stale" : _PresenceGateway( [ _status_post( seconds=-WINDOW - 60 ) ] ),
        "other" : _PresenceGateway( [ _status_post( persona="Cara" ) ] ),
        "down"  : _PresenceGateway( raises=True ),
    }
    if "gateway" in kwargs:
        kwargs = { "gateway": gateways[ kwargs[ "gateway" ] ] }
    fleet = _Fleet( tmp_path, **kwargs )
    fleet.poll( 0 )
    fleet.poll( 66 )
    assert len( fleet.nudges() ) == 2


def test_a_new_blocking_item_is_nudged_inside_the_window( tmp_path ):
    fleet = _Fleet( tmp_path, bob_hold=True )
    fleet.poll( 0 )
    fleet.owed[ "Alice" ][ 0 ][ "blocked_by" ] = [ { "kind": "item", "id": "item-10" } ]
    fleet.owed[ "Bob" ] = [ { "id": "item-10", "status": "in_progress", "blocked_by": [ ] } ]
    fleet.poll( 66 )
    assert len( fleet.nudges() ) == 2


def test_an_old_nudge_stamp_is_pruned( tmp_path ):
    fleet = _Fleet( tmp_path, bob_hold=True )
    fleet.poll( 0 )
    assert fleet.job._blocker_nudged_at
    fleet.poll( WINDOW + 1, "none" )
    assert fleet.job._blocker_nudged_at == { }


def test_a_blocker_who_is_their_own_manager_gets_one_message( tmp_path ):
    fleet = _Fleet( tmp_path, resolve_manager_fn=lambda sid, declared_manager=None: { "manager_persona": "BOB" } )
    fleet.poll( 0 )
    assert [ r for r, _ in fleet.gateway.sent ] == [ "Bob" ]


def test_active_blocker_index_takes_persona_blocks_and_in_progress_items():
    ref   = lambda i: { "kind": "item", "id": i }
    owed  = {
        "Ann" : [ { "id": "a1", "blocked_by": [ ref( "b1" ), ref( "b2" ), ref( "gone" ), "junk", { "kind": "user", "id": "Rick" } ] } ],
        "Cal" : [ { "id": "c1", "blocked_by": [ ref( "b1" ) ] }, { "id": "c2", "blocked_by": [ ref( "b3" ) ] } ],
        "Dee" : [ { "id": "d1", "blocked_by": [ ref( "b1" ), { "kind": "persona", "id": "Bob" } ] } ],
        "Bob" : [ { "id": "b1", "status": "in_progress" }, { "id": "b2", "status": "in_progress" },
                  { "id": "b3", "status": "queued" }, "junk", { "status": "queued" } ],
        "Eve" : "not a list",
    }
    assert dependency_graph.build_store_active_blocker_index( owed ) == {
        ( "ann", "bob" ): frozenset( { "b1", "b2" } ), ( "dee", "bob" ): frozenset( { "b1", "d1" } ) }
    assert dependency_graph.build_store_active_blocker_index( None ) == { }
    assert dependency_graph.build_store_active_blocker_index( "junk" ) == { }


def test_the_nudge_says_where_to_post():
    assert "presence" in PING_MESSAGE_TEMPLATE


def test_the_pushed_dm_names_the_arbiter_and_offers_no_dm_reply():
    payload = build_dm_send_payload(
        recipient_persona="Bob", body="nudge", thread_id="t-1",
        sender_session_id="lupin-arbiter-app-8001", sender_project="lupin" )
    assert payload[ "sender_persona" ] == "heartbeat-arbiter"
    block = build_peer_dm_reminder( json.loads( json.dumps( payload ) )[ "body" ], persona=payload[ "sender_persona" ],
                                    icon=payload[ "sender_icon" ], msg_id="m-1", thread_id="t-1" )
    assert "dm_send( recipient=" not in block
    assert "presence" in block


def _raising_hold( sid ):
    raise RuntimeError( "hold unreadable" )


@pytest.mark.parametrize( "reader", [ None, _raising_hold ], ids=[ "unwired", "raises" ] )
def test_an_unreadable_hold_leaves_the_status_post_to_decide( tmp_path, reader ):
    fleet = _Fleet( tmp_path, gateway=_PresenceGateway( [ _status_post() ] ) )
    fleet.job._hold_reader_fn = reader
    fleet.poll( 0 )
    fleet.poll( 66 )
    assert len( fleet.nudges() ) == 1


def test_a_live_edge_with_no_active_blocker_is_nudged_beside_one_that_has( tmp_path ):
    fleet = _Fleet( tmp_path, bob_hold=True )
    fleet.owed[ "Cara" ] = [ { "id": "row-2", "status": "blocked", "blocked_by": [ { "kind": "item", "id": "item-10" } ] } ]
    fleet.owed[ "Bob" ].append( { "id": "item-10", "status": "queued", "blocked_by": [ ] } )
    def poll( seconds ):
        _write_events( fleet.dir, "s-cara", _event( "s-cara", "honored", awaiting="peer:Bob", persona="Cara", ts=_at( seconds ) ) )
        fleet.poll( seconds )
    poll( 0 )
    poll( 66 )
    assert len( [ b for b in fleet.nudges() if "worker Cara" in b ] ) == 2
    assert len( [ b for b in fleet.nudges() if "worker Alice" in b ] ) == 1


def test_an_item_blocked_on_its_own_owner_is_not_a_blocker_edge():
    owed = { "Ann": [ { "id": "a1", "blocked_by": [ { "kind": "item", "id": "a2" } ] }, { "id": "a2", "status": "in_progress" } ] }
    assert dependency_graph.build_store_active_blocker_index( owed ) == { }


def test_two_waiters_on_one_item_of_an_answering_blocker_are_each_nudged( tmp_path ):
    fleet = _Fleet( tmp_path, bob_hold=True )
    fleet.owed[ "Cara" ] = [ { "id": "row-2", "status": "blocked", "blocked_by": [ { "kind": "item", "id": "item-9" } ] } ]
    for seconds in ( 0, 66 ):
        _write_events( fleet.dir, "s-cara", _event( "s-cara", "honored", awaiting="peer:Bob", persona="Cara", ts=_at( seconds ) ) )
        fleet.poll( seconds )
    assert sorted( "worker Cara" in body for body in fleet.nudges() ) == [ False, True ]


def _waits_on_bob( fleet, *rows ):
    """Make Alice's rows wait on Bob by name, with no blocking item."""
    fleet.owed[ "Alice" ] = [ { "id": row_id, "title": title, "status": "blocked",
                                "blocked_by": [ { "kind": "persona", "id": "bob" } ] } for row_id, title in rows ]
    fleet.owed[ "Bob" ] = [ ]


ROW = ( "3837dfc1-6c28-40e1-b0da-02a32764642d", "Turn code-health reuse onboarding into a workflow module" )


@pytest.mark.parametrize( "answering", [ "hold", "status" ] )
def test_a_persona_block_is_nudged_once_per_window_while_the_blocker_answers( tmp_path, answering ):
    gateway = _PresenceGateway( [ _status_post() ] ) if answering == "status" else _PresenceGateway()
    fleet   = _Fleet( tmp_path, gateway=gateway, bob_hold=answering == "hold" )
    _waits_on_bob( fleet, ROW )
    for seconds, awaiting in INCIDENT:
        fleet.poll( seconds, awaiting )
    assert len( fleet.nudges() ) == 1


def test_a_persona_block_is_renudged_while_the_blocker_is_silent( tmp_path ):
    fleet = _Fleet( tmp_path )
    _waits_on_bob( fleet, ROW )
    fleet.poll( 0 )
    fleet.poll( 66 )
    assert len( fleet.nudges() ) == 2


def test_a_second_row_waiting_on_the_same_person_is_nudged_inside_the_window( tmp_path ):
    fleet = _Fleet( tmp_path, bob_hold=True )
    _waits_on_bob( fleet, ROW )
    fleet.poll( 0 )
    _waits_on_bob( fleet, ROW, ( "row-new", "Another wait" ) )
    fleet.poll( 66 )
    assert len( fleet.nudges() ) == 2


@pytest.mark.parametrize( "kind", [ "persona", "item" ] )
def test_the_nudge_names_the_waiting_row_by_full_id_and_title( tmp_path, kind ):
    fleet = _Fleet( tmp_path )
    if kind == "persona":
        _waits_on_bob( fleet, ROW )
    else:
        fleet.owed[ "Alice" ][ 0 ].update( id=ROW[ 0 ], title=ROW[ 1 ] )
    fleet.poll( 0 )
    assert f"Waiting row {ROW[ 0 ]}: {ROW[ 1 ]}." in fleet.nudges()[ 0 ]


def test_the_nudge_lists_three_rows_counts_the_rest_and_cuts_a_long_title( tmp_path ):
    fleet = _Fleet( tmp_path )
    _waits_on_bob( fleet, ( "r1", "x" * 200 ), ( "r2", None ), ( "r3", "Third" ), ( "r4", "Fourth" ), ( "r5", "Fifth" ) )
    fleet.poll( 0 )
    body = fleet.nudges()[ 0 ]
    assert f"Waiting row r1: {'x' * 100}…." in body
    assert "Waiting row r2." in body and "Waiting row r3: Third." in body
    assert "r4" not in body and "and 2 more." in body


def test_the_manager_copy_names_the_row_too( tmp_path ):
    fleet = _Fleet( tmp_path, resolve_manager_fn=lambda sid, declared_manager=None: { "manager_persona": "Mona" } )
    _waits_on_bob( fleet, ROW )
    fleet.poll( 0 )
    assert [ ROW[ 0 ] in body for recipient, body in fleet.gateway.sent if recipient == "Mona" ] == [ True ]


def test_a_persona_ref_on_a_row_with_no_id_or_on_oneself_is_not_quietened():
    owed = { "Ann": [ { "blocked_by": [ { "kind": "persona", "id": "Bob" } ] },
                      { "id": "a1", "blocked_by": [ { "kind": "persona", "id": "Ann" }, { "kind": "persona", "id": 7 } ] } ] }
    assert dependency_graph.build_store_active_blocker_index( owed ) == { }
