"""
The AGY inbox: the listener writes tagged notifications, the reader returns each once.

The listener keeps only notification_queue_update events whose job_id
is the inbox tag, writes each notification id once, and stamps strictly increasing
received_at values. The reader prints entries newer than its mark and moves the mark
past the newest one.
"""

import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from cosa.agents.utils.proxy_agents.base_config import CLOSE_CODE_SESSION_IN_USE, RECONNECT_MAX_ATTEMPTS, REFUSED_PAUSE_SECONDS
from cosa.rest import websocket_manager
from lupin_cli.agy_inbox import INBOX_TAG
from lupin_cli.agy_inbox import listener as lst
from lupin_cli.agy_inbox import reader as rdr


def _event( job_id=INBOX_TAG, notification_id="n-1", message="hi" ):
    """
    Build a notification_queue_update payload as the server emits it.

    Ensures:
        - returns ( event_type, event_data ) with the given job_id, id and message
    """
    return "notification_queue_update", { "notification": {
        "id": notification_id, "job_id": job_id, "message": message, "sender_id": "claude.code@x.deepily.ai#4ce5bf22",
        "sender_persona": "Maria", "title": None, "abstract": "detail", "timestamp": "t", "priority": "high" } }


def _listener( tmp_path ):
    """
    Build a listener writing to a temporary inbox, with logging captured.

    Ensures:
        - returns a listener whose _log is a MagicMock
    """
    listener      = lst.AgyInboxListener( "svc@example.com", "pw", inbox_path=str( tmp_path / "sub" / "inbox.jsonl" ) )
    listener._log = MagicMock()
    return listener


def _lines( path ):
    """Return the parsed JSON lines of a file."""
    return [ json.loads( line ) for line in open( path, encoding="utf-8" ) ]


class TestEntryFromEvent:

    def test_a_tagged_notification_becomes_an_entry_of_the_named_fields( self ):
        entry = lst.entry_from_event( *_event(), INBOX_TAG )
        assert set( entry ) == set( lst.ENTRY_FIELDS )
        assert entry[ "message" ] == "hi" and entry[ "sender_persona" ] == "Maria"

    def test_a_missing_field_reads_as_none( self ):
        entry = lst.entry_from_event( "notification_queue_update", { "notification": { "job_id": INBOX_TAG } }, INBOX_TAG )
        assert entry[ "abstract" ] is None

    @pytest.mark.parametrize( "event_type, event_data", [
        ( "sys_ping", { "notification": { "job_id": INBOX_TAG } } ),
        ( "notification_queue_update", {} ),
        ( "notification_queue_update", { "notification": "not a dict" } ),
        ( "notification_queue_update", { "notification": { "job_id": "4ce5bf22" } } ),
        ( "notification_queue_update", { "notification": { "job_id": None } } ),
    ] )
    def test_everything_else_is_ignored( self, event_type, event_data ):
        assert lst.entry_from_event( event_type, event_data, INBOX_TAG ) is None


class TestListener:

    def test_it_connects_as_the_tagged_cc_listener_session( self, tmp_path ):
        listener = _listener( tmp_path )
        assert listener.session_id        == f"cc-listener-{INBOX_TAG}"
        assert listener.subscribed_events == [ "notification_queue_update" ]
        assert listener.on_event          == listener._handle_event

    def test_a_tagged_notification_is_appended_with_received_at( self, tmp_path ):
        listener = _listener( tmp_path )
        asyncio.run( listener._handle_event( *_event() ) )
        [ line ] = _lines( listener.inbox_path )
        assert line[ "message" ] == "hi"
        assert datetime.fromisoformat( line[ "received_at" ] ).tzinfo == timezone.utc
        assert listener.written_count == 1

    def test_an_untagged_notification_writes_nothing( self, tmp_path ):
        listener = _listener( tmp_path )
        asyncio.run( listener._handle_event( *_event( job_id="4ce5bf22" ) ) )
        assert not ( tmp_path / "sub" / "inbox.jsonl" ).exists()

    def test_a_repeated_notification_id_is_written_once( self, tmp_path ):
        listener       = _listener( tmp_path )
        listener.debug = True
        asyncio.run( listener._handle_event( *_event() ) )
        asyncio.run( listener._handle_event( *_event() ) )
        assert len( _lines( listener.inbox_path ) ) == 1
        assert "Duplicate n-1" in listener._log.call_args.args[ 0 ]

    def test_a_repeat_is_dropped_silently_without_debug( self, tmp_path ):
        listener = _listener( tmp_path )
        asyncio.run( listener._handle_event( *_event() ) )
        listener._log.reset_mock()
        asyncio.run( listener._handle_event( *_event() ) )
        listener._log.assert_not_called()

    def test_notifications_without_an_id_are_all_kept( self, tmp_path ):
        listener = _listener( tmp_path )
        asyncio.run( listener._handle_event( *_event( notification_id=None ) ) )
        asyncio.run( listener._handle_event( *_event( notification_id=None ) ) )
        assert len( _lines( listener.inbox_path ) ) == 2

    def test_received_at_strictly_increases_even_when_the_clock_stands_still( self, tmp_path ):
        listener = _listener( tmp_path )
        frozen   = datetime( 2026, 12, 3, 20, 0, 0, tzinfo=timezone.utc )
        with patch.object( lst, "datetime" ) as fake:
            fake.now.return_value = frozen
            stamps = [ listener._next_received_at() for _ in range( 3 ) ]
        assert stamps == sorted( set( stamps ) )
        assert stamps[ 0 ] == "2026-12-03T20:00:00.000000+00:00"
        assert stamps[ 2 ] == "2026-12-03T20:00:00.000002+00:00"

    def test_a_failed_write_is_logged_and_the_id_stays_retryable( self, tmp_path ):
        listener = _listener( tmp_path )
        with patch.object( lst, "append_entry", side_effect=OSError( "disk full" ) ):
            asyncio.run( listener._handle_event( *_event() ) )
        assert "ERROR writing" in listener._log.call_args.args[ 0 ]
        assert listener.written_count == 0
        asyncio.run( listener._handle_event( *_event() ) )
        assert listener.written_count == 1


class TestListenerMain:

    def test_main_builds_the_listener_from_the_flags_and_hook_credentials( self, tmp_path ):
        built = {}

        async def fake_run( self ):
            built[ "listener" ] = self

        with patch( "lupin_cli.claude_code.hooks.lib.hook_credentials.get_hook_credentials",
                    return_value=( "svc@example.com", "pw" ) ), \
             patch.object( lst.AgyInboxListener, "run", fake_run ):
            code = lst.main( [ "--inbox", str( tmp_path / "i.jsonl" ), "--tag", "agy-00000002",
                               "--host", "h", "--port", "8000", "--debug" ] )
        listener = built[ "listener" ]
        assert code == 0
        assert ( listener.inbox_path, listener.tag, listener.host, listener.port, listener.debug ) == \
               ( str( tmp_path / "i.jsonl" ), "agy-00000002", "h", 8000, True )
        assert listener.email == "svc@example.com"

    def test_a_keyboard_interrupt_ends_main_cleanly( self ):
        async def interrupted( self ):
            raise KeyboardInterrupt

        with patch( "lupin_cli.claude_code.hooks.lib.hook_credentials.get_hook_credentials",
                    return_value=( "svc@example.com", "pw" ) ), \
             patch.object( lst.AgyInboxListener, "run", interrupted ):
            assert lst.main( [] ) == 0


class TestReader:

    def _write( self, path, *received_ats, tail="" ):
        """Write entries with the given received_at values, then an optional raw tail."""
        with open( path, "w", encoding="utf-8" ) as handle:
            for stamp in received_ats:
                handle.write( json.dumps( { "received_at": stamp, "message": stamp } ) + "\n" )
            handle.write( tail )

    def test_a_missing_inbox_and_mark_mean_nothing_new( self, tmp_path, capsys ):
        assert rdr.main( [ "--inbox", str( tmp_path / "none" ), "--mark", str( tmp_path / "m" ) ] ) == 0
        assert capsys.readouterr().out == ""
        assert not ( tmp_path / "m" ).exists()

    def test_the_first_read_prints_everything_and_saves_the_newest_stamp( self, tmp_path, capsys ):
        inbox, mark = tmp_path / "i", tmp_path / "state" / "m"
        self._write( inbox, "2026-12-03T20:00:00.000001+00:00", "2026-12-03T20:00:00.000002+00:00" )
        rdr.main( [ "--inbox", str( inbox ), "--mark", str( mark ) ] )
        printed = [ json.loads( line ) for line in capsys.readouterr().out.splitlines() ]
        assert [ e[ "received_at" ] for e in printed ] == [ "2026-12-03T20:00:00.000001+00:00",
                                                            "2026-12-03T20:00:00.000002+00:00" ]
        assert mark.read_text() == "2026-12-03T20:00:00.000002+00:00\n"

    def test_a_second_read_prints_only_what_arrived_after_the_mark( self, tmp_path, capsys ):
        inbox, mark = tmp_path / "i", tmp_path / "m"
        self._write( inbox, "2026-12-03T20:00:00.000001+00:00" )
        rdr.main( [ "--inbox", str( inbox ), "--mark", str( mark ) ] )
        capsys.readouterr()
        rdr.main( [ "--inbox", str( inbox ), "--mark", str( mark ) ] )
        assert capsys.readouterr().out == ""
        self._write( inbox, "2026-12-03T20:00:00.000001+00:00", "2026-12-03T20:02:00.000000+00:00" )
        rdr.main( [ "--inbox", str( inbox ), "--mark", str( mark ) ] )
        assert [ json.loads( l )[ "message" ] for l in capsys.readouterr().out.splitlines() ] == \
               [ "2026-12-03T20:02:00.000000+00:00" ]

    def test_the_mark_is_the_newest_stamp_even_when_lines_are_out_of_order( self, tmp_path ):
        inbox, mark = tmp_path / "i", tmp_path / "m"
        self._write( inbox, "2026-12-03T20:05:00.000000+00:00", "2026-12-03T20:01:00.000000+00:00" )
        rdr.main( [ "--inbox", str( inbox ), "--mark", str( mark ) ] )
        assert mark.read_text() == "2026-12-03T20:05:00.000000+00:00\n"

    def test_peek_prints_without_moving_the_mark( self, tmp_path, capsys ):
        inbox, mark = tmp_path / "i", tmp_path / "m"
        self._write( inbox, "2026-12-03T20:00:00.000001+00:00" )
        rdr.main( [ "--inbox", str( inbox ), "--mark", str( mark ), "--peek" ] )
        assert capsys.readouterr().out != ""
        assert not mark.exists()

    def test_a_half_written_last_line_waits_for_the_next_read( self, tmp_path ):
        inbox = tmp_path / "i"
        self._write( inbox, "2026-12-03T20:00:00.000001+00:00", tail='{"received_at": "2026-12-03T20:0' )
        assert len( rdr.new_entries( str( inbox ), None ) ) == 1

    def test_a_bad_line_is_reported_and_skipped( self, tmp_path, capsys ):
        inbox = tmp_path / "i"
        self._write( inbox, tail='not json\n{"no_stamp": 1}\n[1]\n' )
        assert rdr.new_entries( str( inbox ), None ) == []
        assert capsys.readouterr().err.count( "agy-inbox: skipping line" ) == 3

    def test_a_blank_mark_file_reads_as_no_mark( self, tmp_path ):
        mark = tmp_path / "m"
        mark.write_text( "  \n" )
        assert rdr.read_mark( str( mark ) ) is None

    def test_write_mark_replaces_atomically_and_leaves_no_temp_file( self, tmp_path ):
        mark = tmp_path / "m"
        rdr.write_mark( str( mark ), "a" )
        rdr.write_mark( str( mark ), "b" )
        assert rdr.read_mark( str( mark ) ) == "b"
        assert not ( tmp_path / "m.tmp" ).exists()


class TestRoundTrip:

    def test_what_the_listener_writes_the_reader_returns_exactly_once( self, tmp_path ):
        listener = _listener( tmp_path )
        mark     = str( tmp_path / "m" )
        asyncio.run( listener._handle_event( *_event( notification_id="a", message="one" ) ) )
        first = rdr.new_entries( listener.inbox_path, rdr.read_mark( mark ) )
        rdr.write_mark( mark, first[ -1 ][ "received_at" ] )
        asyncio.run( listener._handle_event( *_event( notification_id="b", message="two" ) ) )
        second = rdr.new_entries( listener.inbox_path, rdr.read_mark( mark ) )
        assert [ e[ "message" ] for e in first ]  == [ "one" ]
        assert [ e[ "message" ] for e in second ] == [ "two" ]


class TestListenerKeepsRetrying:

    def _drive( self, listener, calls_before_stop, each_call ):
        """Run the listener with no real waiting; return the logged lines."""
        calls = { "n": 0 }

        async def connect():
            calls[ "n" ] += 1
            if calls[ "n" ] >= calls_before_stop: listener._running = False
            each_call()

        sleep = AsyncMock()

        listener._connect_and_listen = connect
        with patch( "cosa.agents.utils.proxy_agents.base_listener.asyncio.sleep", new=sleep ):
            asyncio.run( listener.run() )
        self.waits = [ c.args[ 0 ] for c in sleep.await_args_list ]
        return [ c.args[ 0 ] for c in listener._log.call_args_list ], calls[ "n" ]

    def test_an_outage_longer_than_the_shared_limit_does_not_stop_it( self, tmp_path ):
        def down(): raise OSError( "refused" )

        lines, calls = self._drive( _listener( tmp_path ), 2000, down )
        assert calls == 2000
        assert lines[ -1 ].endswith( "(attempt 2000)..." )
        assert not any( "Giving up" in line for line in lines )

    @pytest.mark.parametrize( "status_code", [ 401, 403 ] )
    def test_refused_logins_make_it_pause_and_try_again( self, tmp_path, status_code ):
        listener = _listener( tmp_path )
        response = MagicMock( status_code=status_code, text="no" )

        with patch( "cosa.agents.utils.proxy_agents.base_listener.requests.post", return_value=response ):
            lines, calls = self._drive( listener, 3 * RECONNECT_MAX_ATTEMPTS + 1, listener._login )
        assert calls == 3 * RECONNECT_MAX_ATTEMPTS + 1
        assert sum( "Login or session id refused 10 times. Trying again in 60s..." in line for line in lines ) == 3
        assert self.waits.count( REFUSED_PAUSE_SECONDS ) == 3
        assert not any( "Giving up" in line for line in lines )

    def test_a_stop_during_the_pause_ends_it( self, tmp_path ):
        listener = _listener( tmp_path )

        async def pause( seconds ):
            if seconds == REFUSED_PAUSE_SECONDS: listener._running = False

        connect = AsyncMock( side_effect=lambda: setattr( listener, "_refused_logins", listener._refused_logins + 1 ) )
        with patch.object( listener, "_connect_and_listen", connect ), \
             patch( "cosa.agents.utils.proxy_agents.base_listener.asyncio.sleep", pause ):
            asyncio.run( listener.run() )
        assert connect.await_count == RECONNECT_MAX_ATTEMPTS

    @pytest.mark.parametrize( "close, pauses", [ ( Close( CLOSE_CODE_SESSION_IN_USE, "session_id_in_use" ), True ),
                                                ( Close( 1012, "restart" ), False ), ( None, False ) ] )
    def test_a_session_id_another_account_holds_makes_it_pause_and_any_other_close_does_not( self, tmp_path, close, pauses ):
        listener              = _listener( tmp_path )
        socket                = MagicMock()
        socket.send           = AsyncMock()
        socket.recv           = AsyncMock( side_effect=ConnectionClosedError( close, None ) )
        connection            = MagicMock()
        connection.__aenter__ = AsyncMock( return_value=socket )
        connection.__aexit__  = AsyncMock( return_value=False )
        connect               = listener._connect_and_listen
        tries                 = [ ]

        async def counted():
            tries.append( 1 )
            if len( tries ) == 40: listener._running = False
            await connect()

        with patch.object( listener, "_connect_and_listen", side_effect=counted ), \
             patch.object( listener, "_login", return_value="t" ), \
             patch( "cosa.agents.utils.proxy_agents.base_listener.asyncio.sleep", AsyncMock() ) as sleep, \
             patch( "cosa.agents.utils.proxy_agents.base_listener.websockets.connect", return_value=connection ):
            asyncio.run( listener.run() )
        assert len( tries ) == 40
        assert [ c.args[ 0 ] for c in sleep.await_args_list ].count( REFUSED_PAUSE_SECONDS ) == ( 3 if pauses else 0 )

    def test_the_listeners_know_the_servers_close_code( self ):
        assert CLOSE_CODE_SESSION_IN_USE == websocket_manager.CLOSE_CODE_SESSION_IN_USE == 4005

    @pytest.mark.parametrize( "status_code", [ 429, 500, 502 ] )
    def test_a_locked_or_failing_server_does_not_count_as_refused( self, tmp_path, status_code ):
        listener = _listener( tmp_path )
        response = MagicMock( status_code=status_code, text="later" )

        with patch( "cosa.agents.utils.proxy_agents.base_listener.requests.post", return_value=response ):
            lines, calls = self._drive( listener, 40, listener._login )
        assert calls == 40
        assert not any( "Giving up" in line for line in lines )

    def test_a_successful_connect_clears_the_refused_count( self, tmp_path ):
        listener                 = _listener( tmp_path )
        listener._running        = True
        listener._refused_logins = 7
        socket                   = MagicMock()
        socket.send              = AsyncMock()
        socket.recv              = AsyncMock( return_value=json.dumps( { "type": "auth_success" } ) )
        socket.__aiter__.return_value = []
        connection               = MagicMock()
        connection.__aenter__    = AsyncMock( return_value=socket )
        connection.__aexit__     = AsyncMock( return_value=False )

        with patch.object( listener, "_login", return_value="t" ), \
             patch( "cosa.agents.utils.proxy_agents.base_listener.websockets.connect", return_value=connection ):
            asyncio.run( listener._connect_and_listen() )
        assert listener._refused_logins == 0
