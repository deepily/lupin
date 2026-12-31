"""
`dm_status` says how far a DM to another host has got.

The ledger entries here are written by the relay itself, running over two fake servers that use the real
DM routes. So the keys `dm_status` reads are the keys the relay writes.
"""
import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from cosa.config.app_timezone import format_app_time
from cosa.rest import dm_address
from lupin_mcp import cosa_voice_mcp as m
from lupin_mcp import vm_dm_relay as relay
from tests.helpers.dm_relay_fakes import FakeServer, TAG

NOW = datetime( 2026, 12, 7, 16, 0, 0, tzinfo=timezone.utc )


class World:
    """A dev server, a VM server and the relay's state file."""

    def __init__( self, tmp_path ):
        self.path  = str( tmp_path / "state.json" )
        self.dev   = FakeServer( "dev", "test-vm", { "rio": "11111111-aaaa" } )
        self.vm    = FakeServer( "test-vm", "dev", { "maria": "22222222-bbbb" } )
        self.shown = set()

    def send( self, to="maria@test-vm" ):
        return self.dev.seat_send( "rio", to, "hello there" )[ "message_id" ]

    def run( self, now=NOW, vm=True ):
        hosts = { relay.DEV: self.dev, relay.VM: self.vm if vm else None }
        relay.run_pass( hosts, "test-vm is not reachable", self.path, lambda s, ids: self.shown & set( ids ), TAG, now,
                        io.StringIO(), call=lambda server, method, path, params=None, payload=None: server.call( method, path, params, payload ) )

    def get_dm( self, message_id ):
        status, body = self.dev.call( "GET", "/api/dm/get", params={ "message_id": message_id } )
        return { "status": "ok", **body } if status == 200 else { "status": "error", "reason": "not_found" }

    def status( self, message_id ):
        return m._dm_status_impl( message_id=message_id, entry_fn=lambda i: dm_address.read_relay_entry( i, self.path ), get_dm_fn=self.get_dm )


@pytest.fixture
def world( tmp_path ):
    return World( tmp_path )


def test_before_any_pass_a_cross_host_dm_has_no_receipt_and_is_not_called_delivered( world ):
    sent = world.send()
    got  = world.status( sent )
    assert ( got[ "state" ], got[ "rung" ], got[ "address" ] ) == ( "no_receipt", 1, "maria@test-vm" )
    assert "no record of it here" in got[ "detail" ]


def test_the_four_rungs_are_reported_as_the_relay_records_them( world ):
    sent = world.send()
    world.run( vm=False )
    queued = world.status( sent )
    assert ( queued[ "state" ], queued[ "rung" ] ) == ( "queued", 1 ) and queued[ "detail" ].endswith( "unusable: 1." )

    world.run()
    stored = world.status( sent )
    assert ( stored[ "state" ], stored[ "rung" ], stored[ "remote_session" ] ) == ( "stored", 2, "22222222" )
    assert "does not mean it was read" in stored[ "detail" ] and "read_at" not in stored

    copy = world.vm.inbox_of( "maria" )[ 0 ]
    world.shown.add( copy[ "message_id" ] )
    world.run( NOW + timedelta( minutes=1 ) )
    read = world.status( sent )
    assert ( read[ "state" ], read[ "rung" ] ) == ( "read", 3 )
    assert read[ "read_at" ] == ( NOW + timedelta( minutes=1 ) ).isoformat() and read[ "detail" ] == f"Read at {format_app_time( read[ 'read_at' ] )}, no reply yet."

    world.vm.seat_send( "maria", "rio@dev", "ack", reply_to=copy[ "message_id" ], thread_id=copy[ "thread_id" ] )
    world.run( NOW + timedelta( minutes=2 ) )
    answered = world.status( sent )
    assert ( answered[ "state" ], answered[ "rung" ] ) == ( "answered", 4 ) and "replied" in answered[ "detail" ]


def test_a_refused_dm_reports_the_reason_and_never_its_body( world ):
    sent = world.send( "nobody@test-vm" )
    world.run()
    got = world.status( sent )
    assert got[ "state" ] == "failed" and "seats there: maria" in got[ "detail" ]
    assert "hello there" not in json.dumps( got )


def test_a_queued_entry_still_holds_the_body_and_the_status_leaves_it_out( world ):
    sent = world.send()
    world.run( vm=False )
    assert "hello there" in dm_address.read_relay_entry( sent, world.path )[ "body" ]
    assert "hello there" not in json.dumps( world.status( sent ) )


def test_a_local_dm_is_local_and_an_unknown_id_keeps_the_error( world ):
    local = world.dev.seat_send( "rio", "rio", "note to self" )[ "message_id" ]
    got   = world.status( local )
    assert ( got[ "state" ], got[ "rung" ] ) == ( "local", None ) and "address" not in got
    assert world.status( "00000000-0000-0000-0000-00000000dead" ) == { "status": "error", "reason": "not_found" }


@pytest.mark.parametrize( "text", [ None, "not json", '{"ledger": []}', '{"ledger": {"abc": "x"}}' ] )
def test_a_missing_or_misshapen_state_file_gives_no_entry( tmp_path, text ):
    path = tmp_path / "state.json"
    if text is not None: path.write_text( text, encoding="utf-8" )
    assert dm_address.read_relay_entry( "abc", str( path ) ) is None


def test_the_reader_and_the_relay_use_one_state_path( monkeypatch, tmp_path ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path ) )
    path = dm_address.relay_state_path()
    assert path.startswith( str( tmp_path ) ) and path.endswith( "vm-dm-relay/state.json" )
    ( tmp_path / "lupin" / "vm-dm-relay" ).mkdir( parents=True )
    ( tmp_path / "lupin" / "vm-dm-relay" / "state.json" ).write_text( '{"ledger": {"abc": {"rung": 2}}}', encoding="utf-8" )
    assert dm_address.read_relay_entry( "abc" ) == { "rung": 2 }


def test_the_registered_tool_reads_the_ledger_and_asks_the_server_only_when_it_must( monkeypatch ):
    asked = [ ]
    entry = { "address": "maria@test-vm", "rung": 2, "destination": "test-vm", "remote_session": "22222222" }
    monkeypatch.setattr( m, "read_relay_entry", lambda i: entry if i == "known" else None )
    monkeypatch.setattr( m, "_dm_get_impl", lambda **kwargs: asked.append( kwargs[ "message_id" ] ) or { "status": "ok" } )
    assert m.dm_status.fn( "known" )[ "state" ] == "stored" and asked == [ ]
    assert m.dm_status.fn( "other" )[ "state" ] == "local" and asked == [ "other" ]


def test_the_send_tool_tells_a_seat_how_to_address_and_check_another_host():
    text = m.dm_send.description
    assert "`name@host`" in text and "dm_status(message_id)" in text
    assert "refused as `unknown_host_label`; that is expected, not a fault" in text


def test_the_refusal_the_send_text_names_is_the_one_a_server_with_no_remote_hosts_gives( world ):
    world.dev.settings[ "remote_labels" ] = set()
    got = world.dev.seat_send( "rio", "maria@test-vm", "hello" )
    assert got[ "http_status" ] == 422 and got[ "detail" ][ "error" ] == "unknown_host_label" and world.dev.rows == [ ]
