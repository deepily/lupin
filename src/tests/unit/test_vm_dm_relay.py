"""
The cross-host DM relay: both mailboxes, the receipt ladder, dedupe and the command line.

The two servers are `tests.helpers.dm_relay_fakes.FakeServer`, which run the real DM route code in memory.
No test opens a socket, a tunnel or an SSH session.
"""
import contextlib
import http.client
import io
import json
import os
import pathlib
import subprocess
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from cosa.config.app_timezone import format_app_time
from pydantic import ValidationError

from cosa.rest import dm_address
from cosa.rest.routers import dm
from lupin_mcp import vm_dm_relay as relay
from lupin_mcp.job_run import job_lock
from lupin_mcp.vm_access import VmAccessError, open_tunnel
from tests.helpers.dm_relay_fakes import TAG, FakeServer
from tests.helpers.vm_access_fakes import marked, runner_answering

NOW        = datetime( 2026, 12, 7, 16, 0, 0, tzinfo=timezone.utc )
MR_RADIO   = "aaaaaaaa-1111-1111-1111-111111111111"
DEV_MARIA  = "bbbbbbbb-2222-2222-2222-222222222222"
VM_MARIA   = "cccccccc-3333-3333-3333-333333333333"


@pytest.fixture( autouse=True )
def _no_tutor( monkeypatch ):
    """The tutor calls a model; a seat's own send here leaves its body as written."""
    from cosa.rest.routers import dm
    monkeypatch.setattr( dm, "_apply_dm_tutor", lambda text: ( text, None ) )


class World:
    """Both hosts and a state file, with one relay pass per `run`."""

    def __init__( self, tmp_path ):
        self.dev   = FakeServer( "dev", "test-vm", { "mr radio": MR_RADIO, "maria": DEV_MARIA } )
        self.vm    = FakeServer( "test-vm", "dev", { "maria": VM_MARIA } )
        self.path  = str( tmp_path / "state.json" )
        self.shown = set()
        self.asked = [ ]
        self.out   = io.StringIO()

    def call( self, server, method, path, params=None, payload=None ):
        return { "dev": self.dev, "vm": self.vm }[ server[ 0 ] ].call( method, path, params, payload )

    def seen( self, session, ids ):
        self.asked.append( ( session, list( ids ) ) )
        return self.shown & set( ids )

    def run( self, now=NOW, vm_up=True, seen=None ):
        hosts = { "dev": ( "dev", "k" ), "test-vm": ( "vm", "k" ) if vm_up else None }
        return relay.run_pass( hosts, None if vm_up else "test-vm cannot be reached: no tunnel", self.path,
                               seen or self.seen, TAG, now, self.out, self.call )

    def state( self ):
        with open( self.path ) as handle: return json.load( handle )

    def entry( self, message_id ):
        return self.state()[ "ledger" ][ message_id ]

    def statuses( self, persona="mr radio", host=None ):
        return [ r[ "body" ] for r in ( host or self.dev ).inbox_of( persona ) if r[ "sender_persona" ] == "dm relay" ]


@pytest.fixture
def world( tmp_path ):
    return World( tmp_path )


def _send( world, text="please sync" ):
    return world.dev.seat_send( "mr radio", "maria@test-vm", text )


def test_a_dev_send_reaches_the_vm_seat_and_not_the_dev_seat_of_the_same_name( world ):
    sent = _send( world )
    assert sent[ "relayed" ] == "pending"
    assert world.run() == relay.EXIT_OK
    got = world.vm.inbox_of( "maria" )
    assert [ r[ "sender_persona" ] for r in got ] == [ "mr radio@dev" ]
    assert got[ 0 ][ "relay_origin_id" ] == sent[ "message_id" ]
    assert got[ 0 ][ "thread_id" ] == sent[ "thread_id" ]
    assert got[ 0 ][ "body" ].endswith( "please sync" ) and got[ 0 ][ "body" ].count( " at " ) == 1
    assert world.dev.inbox_of( "maria" ) == [ ]
    assert world.vm.posts[ 0 ][ 1 ][ "sender_session_id" ] == TAG      # the tag that skips the tutor on the far side
    entry = world.entry( sent[ "message_id" ] )
    assert ( entry[ "rung" ], entry[ "remote_id" ], entry[ "remote_session" ] ) == ( 2, got[ 0 ][ "message_id" ], VM_MARIA[ :8 ] )
    assert "body" not in entry
    assert world.state()[ "rosters" ][ "test-vm" ] == [ "maria" ]
    assert world.statuses() and "stored on test-vm" in world.statuses()[ 0 ]


def test_the_rosters_the_relay_writes_are_the_ones_the_server_hint_reads( world ):
    world.run()
    assert dm_address.read_remote_rosters( world.path ) == { "test-vm": [ "maria" ] }


def test_a_second_pass_posts_nothing_new( world ):
    _send( world )
    world.run()
    before = ( len( world.vm.rows ), len( world.dev.rows ) )
    assert world.run() == relay.EXIT_OK
    assert ( len( world.vm.rows ), len( world.dev.rows ) ) == before


def test_a_message_is_read_then_answered_and_the_reply_returns_to_the_senders_session( world ):
    sent = _send( world )
    world.run()
    vm_id = world.entry( sent[ "message_id" ] )[ "remote_id" ]
    world.shown = { vm_id }
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 3
    assert any( "read by maria@test-vm" in s for s in world.statuses() )
    reply = world.vm.seat_send( "maria", "mr radio@dev", "synced", reply_to=vm_id, thread_id=sent[ "thread_id" ] )
    assert reply[ "relayed" ] == "pending"
    world.run()
    back = [ r for r in world.dev.inbox_of( "mr radio" ) if r[ "sender_persona" ] == "maria@test-vm" ]
    assert [ ( r[ "reply_to" ], r[ "thread_id" ] ) for r in back ] == [ ( sent[ "message_id" ], sent[ "thread_id" ] ) ]
    path, payload = [ p for p in world.dev.posts if p[ 1 ].get( "relay_origin_id" ) == reply[ "message_id" ] ][ 0 ]
    assert path == "/api/dm/respond" and payload[ "recipient_session_id" ] == MR_RADIO[ :8 ]
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 4
    assert any( "stored on dev" in s for s in world.statuses( "maria", world.vm ) )


def test_a_reply_to_a_respun_sender_falls_back_to_the_qualified_name( world ):
    sent = _send( world )
    world.run()
    world.dev.seats[ "mr radio" ] = "dddddddd-4444-4444-4444-444444444444"
    world.vm.seat_send( "maria", "mr radio@dev", "synced", reply_to=world.entry( sent[ "message_id" ] )[ "remote_id" ], thread_id=sent[ "thread_id" ] )
    world.run()
    assert [ r[ "sender_persona" ] for r in world.dev.inbox_of( "mr radio" ) ] == [ "maria@test-vm" ]
    replies = [ p for path, p in world.dev.posts if path == "/api/dm/respond" ]
    assert [ ( p.get( "recipient_session_id" ), p.get( "recipient_persona" ) ) for p in replies ] == [ ( MR_RADIO[ :8 ], None ), ( None, "mr radio@dev" ) ]


def test_a_reply_addressed_to_someone_else_goes_to_that_name_not_the_original_sender( world ):
    sent = _send( world )
    world.run()
    world.vm.seat_send( "maria", "maria@dev", "for you", reply_to=world.entry( sent[ "message_id" ] )[ "remote_id" ], thread_id=sent[ "thread_id" ] )
    world.run()
    assert [ r[ "sender_persona" ] for r in world.dev.inbox_of( "maria" ) ] == [ "maria@test-vm" ]
    assert not [ r for r in world.dev.inbox_of( "mr radio" ) if r[ "sender_persona" ] == "maria@test-vm" ]


def test_a_follow_up_to_ones_own_message_points_at_its_copy_on_the_other_host( world ):
    sent = _send( world )
    world.run()
    world.dev.seat_send( "mr radio", "maria@test-vm", "one more thing", reply_to=sent[ "message_id" ], thread_id=sent[ "thread_id" ] )
    world.run()
    second = world.vm.inbox_of( "maria" )[ 1 ]
    assert second[ "reply_to" ] == world.entry( sent[ "message_id" ] )[ "remote_id" ]
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 2


def test_an_unknown_seat_is_final_and_the_sender_sees_the_vm_roster( world ):
    sent = world.dev.seat_send( "mr radio", "nobody@test-vm", "hello" )
    assert world.run() == relay.EXIT_REFUSALS
    assert world.entry( sent[ "message_id" ] )[ "failed" ] == "recipient_not_found; seats there: maria"
    assert "not delivered, and it will not be retried" in world.statuses()[ 0 ]
    posts = len( world.vm.posts )
    assert world.run() == relay.EXIT_OK
    assert ( len( world.vm.posts ), len( world.statuses() ) ) == ( posts, 1 )


@pytest.mark.parametrize( "answer", [
    ( 422, { "detail": [ { "loc": [ "body", "sender_icon" ], "msg": "Extra inputs are not permitted" } ] } ),
    ( 422, { "detail": "sender_project is REQUIRED" } ),
    ( 422, { "detail": { "message": "no error name" } } ),
    ( 500, { "detail": "boom" } ),
    ( None, { "error": "timed out" } ),
] )
def test_an_answer_that_is_not_a_refusal_keeps_the_message_queued_and_fails_the_pass( world, answer ):
    sent = _send( world )
    world.vm.fail[ "/api/dm/send" ] = answer
    codes = [ world.run() for _ in range( relay.UNREACHABLE_PASSES ) ]
    entry = world.entry( sent[ "message_id" ] )
    assert codes == [ relay.EXIT_UNREACHABLE ] * relay.UNREACHABLE_PASSES
    assert entry[ "rung" ] == 1 and "failed" not in entry and entry[ "told" ] == [ "waiting" ]
    assert "still queued, not delivered" in world.statuses()[ 0 ]
    said = world.out.getvalue() + world.statuses()[ 0 ]
    assert all( word not in said for word in ( "boom", "REQUIRED", "Extra inputs", "no error name" ) )
    del world.vm.fail[ "/api/dm/send" ]
    assert world.run() == relay.EXIT_OK
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 2 and len( world.vm.inbox_of( "maria" ) ) == 1


def test_a_rejected_request_shape_never_puts_the_body_in_the_ledger_the_log_or_a_status( world ):
    # The VM answers as FastAPI does when its request model wants a field this relay did not send.
    class Stricter( dm.DmSendRequest ): one_more_field: str
    plain = world.vm.call
    def call( method, path, params=None, payload=None ):
        if path != "/api/dm/send": return plain( method, path, params, payload )
        try: Stricter( **payload )
        except ValidationError as e: return 422, { "detail": json.loads( e.json() ) }
    world.vm.call = call
    sent = _send( world, "the secret words" )
    assert "the secret words" in json.dumps( call( "POST", "/api/dm/send", payload={ "body": "the secret words" } )[ 1 ] ), "the refusal no longer echoes, so this proves nothing"
    codes = [ world.run() for _ in range( relay.UNREACHABLE_PASSES ) ]
    entry = world.entry( sent[ "message_id" ] )
    assert codes == [ relay.EXIT_UNREACHABLE ] * relay.UNREACHABLE_PASSES and "failed" not in entry
    assert "the other server rejected the request" in world.out.getvalue() and "the other server rejected the request" in world.statuses()[ 0 ]
    entry.pop( "body" )
    assert "the secret words" not in json.dumps( entry ) + world.out.getvalue() + " ".join( world.statuses() )
    assert len( world.statuses() ) == 1


@pytest.mark.parametrize( "break_vm", [
    lambda vm: setattr( vm, "version", 0 ),
    lambda vm: setattr( vm, "label", "dev" ),
    lambda vm: vm.fail.__setitem__( "/api/dm/relay-capability", ( 404, { "detail": "Not Found" } ) ),
], ids=[ "older_rule", "wrong_host", "no_route" ] )
def test_nothing_is_posted_to_a_server_that_does_not_serve_the_rule( world, break_vm ):
    sent = _send( world )
    break_vm( world.vm )
    assert world.run() == relay.EXIT_UNREACHABLE
    assert world.vm.posts == [ ]
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 1


def test_an_unreachable_vm_leaves_mail_queued_and_tells_the_sender_once( world ):
    sent = _send( world )
    for _ in range( relay.UNREACHABLE_PASSES - 1 ):
        assert world.run( vm_up=False ) == relay.EXIT_UNREACHABLE
    assert world.statuses() == [ ]
    world.run( vm_up=False )
    world.run( vm_up=False )
    assert len( world.statuses() ) == 1 and "still queued" in world.statuses()[ 0 ] and "no tunnel" in world.statuses()[ 0 ]
    world.run( now=NOW + relay.RETENTION + timedelta( days=1 ), vm_up=False )
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 1
    world.run()
    assert len( world.vm.inbox_of( "maria" ) ) == 1


def test_a_pass_that_died_after_the_post_does_not_post_again( world ):
    sent = _send( world )
    world.run()
    state = world.state()
    entry = state[ "ledger" ][ sent[ "message_id" ] ]
    for key in ( "remote_id", "remote_session", "settled_at" ): del entry[ key ]
    entry.update( rung=1, body="please sync" )
    with open( world.path, "w" ) as handle: json.dump( state, handle )
    world.run()
    assert len( world.vm.inbox_of( "maria" ) ) == 1
    assert world.entry( sent[ "message_id" ] )[ "remote_id" ] == world.vm.inbox_of( "maria" )[ 0 ][ "message_id" ]


def test_the_state_file_says_attempted_before_the_post_is_made( world ):
    sent, seen = _send( world ), [ ]
    real = world.vm.call
    def spy( method, path, params=None, payload=None ):
        if method == "POST": seen.append( world.entry( sent[ "message_id" ] ).get( "attempted" ) )
        return real( method, path, params, payload )
    world.vm.call = spy
    world.run()
    assert seen == [ True ]


def test_an_attempted_message_stays_queued_when_the_earlier_post_cannot_be_checked( world ):
    sent = _send( world )
    world.vm.fail[ "/api/dm/send" ] = ( 500, { "detail": "boom" } )
    world.run()
    assert "answered 500" in world.out.getvalue()
    del world.vm.fail[ "/api/dm/send" ]
    real = world.vm.call
    world.vm.call = lambda method, path, params=None, payload=None: ( 503, { } ) if path == "/api/dm/list" and params.get( "scope" ) else real( method, path, params, payload )
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 1 and "could not check for an earlier post" in world.out.getvalue()
    assert len( world.vm.rows ) == 0


def test_a_201_without_the_row_stays_below_stored_and_is_not_posted_twice( world ):
    sent = _send( world )
    world.vm.fail[ "/api/dm/get" ] = ( 404, { "detail": "DM not found" } )
    world.run()
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 1
    assert world.statuses() == [ ]
    del world.vm.fail[ "/api/dm/get" ]
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 2 and len( world.vm.inbox_of( "maria" ) ) == 1


def test_unread_and_unanswered_messages_are_each_reported_once( world ):
    sent = _send( world )
    world.run()
    world.run( now=NOW + relay.UNREAD_AFTER )
    world.run( now=NOW + relay.UNREAD_AFTER * 2 )
    assert len( [ s for s in world.statuses() if "still not read" in s ] ) == 1
    world.shown = { world.entry( sent[ "message_id" ] )[ "remote_id" ] }
    read_at = NOW + relay.UNREAD_AFTER * 3
    world.run( now=read_at )
    world.run( now=read_at + relay.NO_REPLY_AFTER )
    world.run( now=read_at + relay.NO_REPLY_AFTER * 2 )
    assert len( [ s for s in world.statuses() if "still no reply" in s ] ) == 1
    said = [ s for s in world.statuses() if "still no reply" in s ][ 0 ]
    assert f"read at {format_app_time( read_at )} and still no reply." in said and read_at.isoformat() not in said
    assert world.asked[ -1 ][ 0 ] == VM_MARIA[ :8 ]


def test_a_seat_that_cannot_be_asked_is_reported_and_asked_again( world ):
    sent = _send( world )
    def broken( session, ids ): raise VmAccessError( "ssh timed out" )
    world.run( seen=broken )
    assert "ssh timed out" in world.out.getvalue() and world.entry( sent[ "message_id" ] )[ "rung" ] == 2


def test_a_status_dm_that_fails_is_retried_and_one_to_a_gone_session_is_not( world ):
    sent = _send( world )
    world.dev.fail[ "/api/dm/send" ] = ( 500, { } )
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "told" ] == [ ]
    world.dev.fail[ "/api/dm/send" ] = ( 422, { "detail": "sender_project is REQUIRED" } )
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "told" ] == [ ]
    del world.dev.fail[ "/api/dm/send" ]
    del world.dev.seats[ "mr radio" ]
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "told" ] == [ "stored" ]


def test_a_read_receipt_sends_nothing_to_a_dev_server_that_lost_the_rule( world ):
    sent = _send( world )
    world.run()
    world.shown, world.dev.version = { world.entry( sent[ "message_id" ] )[ "remote_id" ] }, 0
    posted = len( world.dev.posts )
    world.run( now=NOW + timedelta( minutes=1 ) )
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 3 and len( world.dev.posts ) == posted
    world.dev.version = 1
    world.run( now=NOW + timedelta( minutes=2 ) )
    assert world.entry( sent[ "message_id" ] )[ "told" ] == [ "stored", "read" ]


@pytest.mark.parametrize( "damage", [ "not json", "[]", "" ] )
def test_a_state_file_that_cannot_be_read_stops_the_pass_and_is_left_alone( world, damage ):
    _send( world )
    world.run()
    posted = ( len( world.dev.posts ), len( world.vm.posts ) )
    with open( world.path, "w" ) as handle: handle.write( damage )
    assert world.run() == relay.EXIT_BAD_STATE
    assert ( len( world.dev.posts ), len( world.vm.posts ) ) == posted and world.path in world.out.getvalue()
    with open( world.path ) as handle: assert handle.read() == damage


@pytest.mark.parametrize( "failure", [ OSError( "refused" ), http.client.BadStatusLine( "junk" ), http.client.IncompleteRead( b"x" ) ] )
def test_a_request_with_no_usable_answer_is_an_error_not_a_crash( failure ):
    def send( *args, **kwargs ): raise failure
    status, body = relay.call_api( ( "http://h", "k" ), "GET", "/p", send=send )
    assert status is None and body[ "error" ].startswith( type( failure ).__name__ )


def test_a_settled_entry_is_forgotten_after_the_retention_time( world ):
    sent = _send( world )
    world.run()
    world.run( now=NOW + relay.RETENTION )
    assert sent[ "message_id" ] not in world.state()[ "ledger" ]


def test_an_unreadable_mailbox_stops_posts_to_that_server_only( world ):
    sent = _send( world )
    world.dev.fail[ "/api/dm/list" ] = ( 500, { } )
    assert world.run() == relay.EXIT_UNREACHABLE
    assert "dev mailbox could not be read" in world.out.getvalue()
    assert world.dev.posts == [ ] and sent[ "message_id" ] not in world.state()[ "ledger" ]


def test_a_roster_that_cannot_be_read_does_not_stop_the_pass( world ):
    sent = _send( world )
    world.vm.fail[ "/api/commons/active-sessions" ] = ( 503, { } )
    assert world.run() == relay.EXIT_OK
    assert "rosters" not in world.state() and world.entry( sent[ "message_id" ] )[ "rung" ] == 2


def test_a_mailbox_longer_than_one_page_is_read_whole_and_resumed_from_the_last_row( world, monkeypatch ):
    monkeypatch.setattr( relay, "PAGE_LIMIT", 2 )
    for number in range( 5 ): _send( world, f"message {number}" )
    world.run()
    assert [ r[ "body" ][ -1 ] for r in world.vm.inbox_of( "maria" ) ] == [ "0", "1", "2", "3", "4" ]
    last = world.state()[ "cursors" ][ "dev" ][ "after_id" ]
    assert last == [ str( r.id ) for r in world.dev.rows if r.job_id == TAG ][ -1 ]


def test_a_sender_with_no_project_on_its_row_is_still_carried( world ):
    sent = _send( world )
    next( r for r in world.dev.rows if str( r.id ) == sent[ "message_id" ] ).sender_id = "unknown"
    world.run()
    assert world.entry( sent[ "message_id" ] )[ "rung" ] == 2
    assert world.vm.posts[ 0 ][ 1 ][ "sender_project" ] == relay.RELAY_PROJECT
    assert world.dev.posts == [ ]           # no session on the row, so no status DM to address
    world.vm.seat_send( "maria", "mr radio@dev", "ok", reply_to=world.entry( sent[ "message_id" ] )[ "remote_id" ], thread_id=sent[ "thread_id" ] )
    world.run()
    assert [ ( p.get( "recipient_session_id" ), p[ "recipient_persona" ] ) for path, p in world.dev.posts ] == [ ( None, "mr radio@dev" ) ]


def test_a_mailbox_row_without_an_address_for_the_other_host_is_passed_over( world ):
    world.dev._persist( "claude.code@lupin.deepily.ai#x", "u", "stray", "ai_to_ai", "p", None, None, "t", TAG )
    assert world.run() == relay.EXIT_OK
    assert world.state()[ "ledger" ] == { } and world.vm.posts == [ ]


def test_call_api_builds_the_request_and_never_returns_a_non_object( ):
    calls = [ ]
    def send( url, payload, headers, timeout, method ):
        calls.append( ( url, payload, headers, method ) )
        return 200, '{ "a": 1 }', { }
    assert relay.call_api( ( "http://h", "secret" ), "GET", "/p", params={ "since": "1+2" }, send=send ) == ( 200, { "a": 1 } )
    assert calls == [ ( "http://h/p?since=1%2B2", None, { "X-API-Key": "secret" }, "GET" ) ]
    assert relay.call_api( ( "h", "k" ), "POST", "/p", payload={ }, send=lambda *a, **k: ( 502, "<html>", { } ) ) == ( 502, { "error": "<html>" } )
    assert relay.call_api( ( "h", "k" ), "GET", "/p", send=lambda *a, **k: ( 200, "[1]", { } ) ) == ( 200, { "error": "[1]" } )
    def refused( *a, **k ): raise ConnectionRefusedError( "no" )
    status, body = relay.call_api( ( "h", "k" ), "GET", "/p", send=refused )
    assert status is None and "ConnectionRefusedError" in body[ "error" ]


def test_a_server_that_does_not_answer_is_named_as_such():
    problem = relay.rule_problem( ( "h", "k" ), "test-vm", call=lambda *a, **k: ( None, { "error": "timed out" } ) )
    assert problem == "test-vm did not answer: timed out"


def test_read_seen_greps_the_seats_own_file_and_reads_only_the_marked_lines():
    ran = [ ]
    def runner( args, **kwargs ):
        ran.append( args )
        return SimpleNamespace( returncode=0, stdout="[lupin-vm] + gcloud --command grep -e id-1 -e id-2 file\nSEEN=id-1\nid-2\n", stderr="" )
    assert relay.read_seen( "cccccccc", [ "id-1", "id-2" ], "/d ir", "vm.sh", { }, runner ) == { "id-1" }
    assert ran == [ [ "vm.sh", "run", "grep -s -o -F -e id-1 -e id-2 '/d ir/.dm-inbox-hwm-cccccccc.json' | sed 's/^/SEEN=/'; true" ] ]


@pytest.mark.parametrize( "surfaced, expected", [ ( [ ], set() ), ( [ "id-2" ], { "id-2" } ), ( None, set() ) ] )
def test_read_seen_through_the_real_vm_script_reports_only_what_the_file_holds( tmp_path, surfaced, expected ):
    # The real lupin-vm.sh echoes the command, ids included. The stand-in gcloud runs that command here.
    gcloud = tmp_path / "gcloud"
    gcloud.write_text( '#!/bin/bash\nwhile [ $# -gt 0 ]; do case "$1" in --command=*) exec bash -c "${1#--command=}";; '
                       '--command) exec bash -c "$2";; esac; shift; done\nexit 9\n' )
    gcloud.chmod( 0o755 )
    if surfaced is not None: ( tmp_path / ".dm-inbox-hwm-cccccccc.json" ).write_text( json.dumps( { "surfaced_ids": surfaced } ) )
    script = os.path.join( os.environ[ "LUPIN_ROOT" ], "src/scripts/lupin-vm.sh" )
    env    = { "PATH": f"{tmp_path}:/usr/bin:/bin", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "test-project" }
    ran    = [ ]
    def runner( args, **kwargs ):
        ran.append( subprocess.run( args, **kwargs ) )
        return ran[ -1 ]
    assert relay.read_seen( "cccccccc", [ "id-1", "id-2" ], str( tmp_path ), script, env, runner ) == expected
    assert "-e id-1 -e id-2" in ran[ 0 ].stdout, "the script no longer echoes the command, so this test proves nothing"


@pytest.mark.parametrize( "failure", [ OSError( "no script" ), subprocess.TimeoutExpired( "vm.sh", 60 ), None ] )
def test_read_seen_refuses_to_read_a_failed_run_as_unread( failure ):
    def runner( args, **kwargs ):
        if failure: raise failure
        return SimpleNamespace( returncode=255, stdout="", stderr="permission denied" )
    with pytest.raises( VmAccessError, match="could not read what seat cccccccc has seen" ):
        relay.read_seen( "cccccccc", [ "id-1" ], "/d", "vm.sh", { }, runner )


def test_settings_defaults_and_overrides():
    off = relay.read_settings( lambda key: None )
    assert off == { "enabled": False, "port": relay.DEFAULT_PORT, "key_file": relay.copier.DEFAULT_KEY_FILE,
                    "seen_dir": relay.DEFAULT_SEEN_DIR, "tag": TAG }
    values = { relay.ENABLED_KEY: "true", relay.PORT_KEY: "1234", relay.SEEN_DIR_KEY: "/s", relay.copier.KEY_FILE_KEY: "/k", dm_address.MAILBOX_TAG_KEY: "tag00000" }
    assert relay.read_settings( values.get ) == { "enabled": True, "port": 1234, "key_file": "/k", "seen_dir": "/s", "tag": "tag00000" }
    assert relay.read_settings( { relay.PORT_KEY: "0" }.get )[ "port" ] == relay.DEFAULT_PORT


# ---------------------------------------------------------------- the command line

ENV = { "LUPIN_GCP_PROJECT_ID": "p", "LUPIN_ROOT": "/checkout" }


def _main( tmp_path, monkeypatch, out, **kwargs ):
    monkeypatch.setattr( "lupin_cli.claude_code.hooks.lib.heartbeat_hold.fleet_data_root", lambda root=None: tmp_path )
    kwargs.setdefault( "reader", { relay.ENABLED_KEY: "true" }.get )
    kwargs.setdefault( "dev_key", "devkey" )
    kwargs.setdefault( "runner", runner_answering( stdout=marked( "vmkey" ) ) )
    return relay.main( [ ], out=out, environ=ENV, clock=lambda: NOW, **kwargs )


@contextlib.contextmanager
def _tunnel( port, script, env ):
    yield


def test_main_switched_off_reads_nothing( tmp_path, monkeypatch ):
    out = io.StringIO()
    assert _main( tmp_path, monkeypatch, out, reader=lambda key: None, call=None ) == relay.EXIT_DISABLED
    assert "switched off" in out.getvalue() and not ( tmp_path / "vm-dm-relay" ).exists()


def test_main_steps_aside_for_another_pass( tmp_path, monkeypatch ):
    out = io.StringIO()
    with job_lock( str( tmp_path / "vm-dm-relay" / "state.json" ), name=relay.LOCK_NAME ):
        assert _main( tmp_path, monkeypatch, out, call=None ) == relay.EXIT_LOCKED


def test_main_runs_a_pass_through_the_tunnel_and_checks_receipts_over_it( tmp_path, monkeypatch ):
    world, out, ran = World( tmp_path ), io.StringIO(), [ ]
    _send( world )
    def call( server, method, path, params=None, payload=None ):
        assert server == ( ( "http://localhost:7999", "devkey" ) if "7999" in server[ 0 ] else ( f"http://127.0.0.1:{relay.DEFAULT_PORT}", "vmkey" ) )
        return ( world.dev if "7999" in server[ 0 ] else world.vm ).call( method, path, params, payload )
    def runner( args, **kwargs ):
        ran.append( args[ 2 ] )
        return SimpleNamespace( returncode=0, stdout=marked( "vmkey" ), stderr="" )
    assert _main( tmp_path, monkeypatch, out, call=call, runner=runner, tunnel=_tunnel ) == relay.EXIT_OK
    assert len( world.vm.inbox_of( "maria" ) ) == 1
    assert ".dm-inbox-hwm-cccccccc.json" in ran[ -1 ]
    assert ( tmp_path / "vm-dm-relay" / "state.json" ).exists()


def test_main_still_runs_a_dev_only_pass_when_the_vm_cannot_be_reached( tmp_path, monkeypatch ):
    world, out = World( tmp_path ), io.StringIO()
    _send( world )
    def call( server, method, path, params=None, payload=None ):
        return world.dev.call( method, path, params, payload )
    def tunnel( port, script, env ): raise VmAccessError( "the tunnel did not open" )
    assert _main( tmp_path, monkeypatch, out, call=call, tunnel=tunnel ) == relay.EXIT_UNREACHABLE
    assert "test-vm cannot be reached: the tunnel did not open" in out.getvalue() and "queued 1" in out.getvalue()


def test_the_registry_counts_a_stopped_vm_clean_and_neither_an_unreachable_server_nor_a_bad_state_file():
    registry = json.loads( ( pathlib.Path( relay.__file__ ).parents[ 1 ] / "conf" / "job-registry.json" ).read_text() )
    clean    = next( j for j in registry[ "jobs" ] if j[ "job" ] == "vm-dm-relay" )[ "clean_exit_codes" ]
    assert clean == [ 0, relay.EXIT_REFUSALS, relay.EXIT_DISABLED, relay.EXIT_LOCKED, relay.EXIT_VM_AWAY ]
    assert relay.EXIT_UNREACHABLE not in clean and relay.EXIT_BAD_STATE not in clean


def _answer( returncode=0, stdout="", stderr="" ):
    return SimpleNamespace( returncode=returncode, stdout=stdout, stderr=stderr )


def _vm_script( status, run ):
    """A lupin-vm.sh stand-in answering `vm-status` and `run`; an exception is raised."""
    def runner( args, **kwargs ):
        answer = status if args[ 1 ] == "vm-status" else run
        if isinstance( answer, Exception ): raise answer
        return answer
    return runner


def _state( word ):
    return _answer( stdout=f"[lupin-vm] + gcloud compute instances describe lupin-host-test\n{word}\n" )


KEY_OK  = _answer( stdout=marked( "vmkey" ) )
EXPIRED = _answer( returncode=1, stderr="Reauthentication failed" )


def _held_tunnel( port, script, env ):
    return open_tunnel( port, script, env, ready=lambda port: True )


def _reach_the_vm( tmp_path, monkeypatch, status, run, tunnel=_held_tunnel ):
    world = World( tmp_path )
    def call( server, method, path, params=None, payload=None ): return world.dev.call( method, path, params, payload )
    return _main( tmp_path, monkeypatch, io.StringIO(), call=call, runner=_vm_script( status, run ), tunnel=tunnel )


@pytest.mark.parametrize( "status, run", [
    pytest.param( _state( "RUNNING" ), _answer( returncode=1, stderr="No such file or directory" ), id="key file missing" ),
    pytest.param( _state( "RUNNING" ), _answer( stdout=marked( "" ) ), id="key file empty" ),
    pytest.param( EXPIRED, EXPIRED, id="gcloud login expired" ),
    pytest.param( _state( "RUNNING" ), _answer( returncode=255, stderr="IAP: permission denied" ), id="IAP permission denied" ),
    pytest.param( OSError( "no such script" ), OSError( "no such script" ), id="lupin-vm.sh missing" ),
    pytest.param( _state( "RUNNING" ), KEY_OK, id="tunnel port held" ),
    pytest.param( subprocess.TimeoutExpired( "vm.sh", 60 ), EXPIRED, id="state read times out" ),
    pytest.param( _answer(), EXPIRED, id="state read prints nothing" ),
    pytest.param( _state( "STOPPING" ), EXPIRED, id="still stopping" ),
    pytest.param( _state( "SUSPENDING" ), EXPIRED, id="still suspending" ),
] )
def test_a_vm_not_read_as_stopped_is_an_unreachable_pass( tmp_path, monkeypatch, status, run ):
    assert _reach_the_vm( tmp_path, monkeypatch, status, run ) == relay.EXIT_UNREACHABLE


@pytest.mark.parametrize( "word", [ "SUSPENDED", "TERMINATED", "STOPPED" ] )
def test_a_vm_read_as_stopped_or_suspended_is_a_vm_away_pass( tmp_path, monkeypatch, word ):
    assert _reach_the_vm( tmp_path, monkeypatch, _state( word ), EXPIRED ) == relay.EXIT_VM_AWAY


def test_a_stopped_vm_does_not_hide_a_dev_fault_or_a_missing_gcp_project( tmp_path, monkeypatch ):
    def dev_down( server, method, path, params=None, payload=None ): return None, { "error": "down" }
    runner = _vm_script( _state( "SUSPENDED" ), EXPIRED )
    assert _main( tmp_path, monkeypatch, io.StringIO(), call=dev_down, runner=runner ) == relay.EXIT_UNREACHABLE
    def no_project( environ, root=None ): raise VmAccessError( "no GCP project" )
    monkeypatch.setattr( relay, "vm_env", no_project )
    assert _reach_the_vm( tmp_path, monkeypatch, _state( "SUSPENDED" ), EXPIRED ) == relay.EXIT_UNREACHABLE


def test_a_stopped_vm_does_not_hide_a_post_that_dev_would_not_take( world ):
    world.vm.seat_send( "maria", "mr radio@dev", "from the vm" )
    world.dev.fail[ "/api/dm/send" ] = ( 500, { } )
    world.run()
    hosts = { "dev": ( "dev", "k" ), "test-vm": None }
    assert relay.run_pass( hosts, "test-vm cannot be reached", world.path, None, TAG, NOW, world.out, world.call, vm_away=True ) == relay.EXIT_UNREACHABLE
    del world.dev.fail[ "/api/dm/send" ]
    assert relay.run_pass( hosts, "test-vm cannot be reached", world.path, None, TAG, NOW, world.out, world.call, vm_away=True ) == relay.EXIT_VM_AWAY


def test_main_loads_the_dev_key_and_says_why_when_there_is_none( tmp_path, monkeypatch ):
    out = io.StringIO()
    monkeypatch.setattr( "lupin_mcp.outbound_api_key.load_outbound_api_key", lambda: None )
    monkeypatch.setattr( "lupin_mcp.outbound_api_key.outbound_key_failure_detail", lambda base: f"no key for {base}" )
    assert _main( tmp_path, monkeypatch, out, dev_key=None, call=None ) == relay.EXIT_UNREACHABLE
    assert "no key for http://localhost:7999" in out.getvalue()
    monkeypatch.setattr( "lupin_mcp.outbound_api_key.load_outbound_api_key", lambda: "loaded" )
    keys = [ ]
    def call( server, method, path, params=None, payload=None ):
        keys.append( server[ 1 ] )
        return None, { "error": "down" }
    def tunnel( port, script, env ): raise VmAccessError( "no" )
    _main( tmp_path, monkeypatch, out, dev_key=None, call=call, tunnel=tunnel )
    assert set( keys ) == { "loaded" }


def test_main_uses_the_real_streams_and_environment_by_default( monkeypatch, capsys ):
    monkeypatch.setattr( relay, "read_settings", lambda reader: { "enabled": False } )
    assert relay.main( [ ] ) == relay.EXIT_DISABLED
    assert "switched off" in capsys.readouterr().out
