"""
An outside process can address one Claude Code seat through notify-claude-async.

The CLI's --job-id and --direction flags travel through
AsyncNotificationRequest into the /api/notify query, and a bare 8-hex seat hash
is a valid job_id. A seat's cc-listener accepts exactly that shape.
"""

import sys
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from lupin_cli.notifications import notify_user_async as nua
from lupin_cli.notifications.notification_models import (
    AsyncNotificationRequest,
    AsyncNotificationResponse,
    NotificationType,
)


def _request( **kwargs ):
    """
    Build a request with a fixed target user.

    Requires:
        - kwargs are AsyncNotificationRequest fields

    Ensures:
        - returns a validated AsyncNotificationRequest
    """
    return AsyncNotificationRequest( message="hello", target_user="rick@example.com", **kwargs )


class TestSeatHashJobId:

    def test_a_bare_eight_hex_seat_hash_is_a_valid_job_id( self ):
        assert _request( job_id="4ce5bf22" ).to_api_params()[ "job_id" ] == "4ce5bf22"

    @pytest.mark.parametrize( "job_id", [ "dr-a1b2c3d4", "agy-00000001", "a" * 64 ] )
    def test_the_existing_job_id_shapes_still_validate( self, job_id ):
        assert _request( job_id=job_id ).job_id == job_id

    @pytest.mark.parametrize( "job_id", [ "4ce5bf2", "4ce5bf223", "4CE5BF22", "agy-inbox" ] )
    def test_a_near_miss_seat_hash_is_refused( self, job_id ):
        with pytest.raises( ValidationError ):
            _request( job_id=job_id )


class TestDirection:

    def test_no_direction_leaves_the_server_default_in_charge( self ):
        assert "direction" not in _request().to_api_params()

    @pytest.mark.parametrize( "direction", [ "human_to_ai", "ai_to_ai", "ai_to_human" ] )
    def test_a_named_direction_reaches_the_query( self, direction ):
        assert _request( direction=direction ).to_api_params()[ "direction" ] == direction

    def test_an_unknown_direction_is_refused( self ):
        with pytest.raises( ValidationError ):
            _request( direction="sideways" )


class TestCliFlags:

    def run_main( self, argv ):
        """
        Run the CLI with a captured notify_user_async.

        Requires:
            - argv is the argument list after the program name

        Ensures:
            - returns ( exit code, the request passed to notify_user_async or None )
        """
        sent     = MagicMock( return_value=AsyncNotificationResponse(
            success=True, status="queued", target_user="rick@example.com" ) )
        with patch.object( sys, "argv", [ "notify-claude-async" ] + argv ), \
             patch.object( nua, "notify_user_async", sent ), \
             patch.object( nua, "get_api_config", return_value={ "global_notification_recipient": "rick@example.com" } ):
            with pytest.raises( SystemExit ) as exit_info:
                nua.main()
        request = sent.call_args.kwargs[ "request" ] if sent.called else None
        return exit_info.value.code, request

    def test_job_id_direction_and_the_seat_type_reach_the_request( self ):
        code, request = self.run_main( [ "plan ready", "--type", "user_initiated_message",
                                         "--job-id", "4ce5bf22", "--direction", "ai_to_ai" ] )
        assert code == 0
        assert request.job_id            == "4ce5bf22"
        assert request.direction         == "ai_to_ai"
        assert request.notification_type == NotificationType.USER_INITIATED_MESSAGE

    def test_without_the_flags_neither_field_is_set( self ):
        code, request = self.run_main( [ "plain" ] )
        assert code == 0
        assert request.job_id is None and request.direction is None

    def test_a_malformed_job_id_exits_one_before_sending( self ):
        code, request = self.run_main( [ "x", "--job-id", "agy-inbox" ] )
        assert code == 1
        assert request is None


def _live_seat( session_id, persona_name ):
    """
    Build one entry as find_active_voice_persona_sessions returns it.

    Requires:
        - session_id is a full session id string
        - persona_name is a voice-pool name, as the bridge stores it

    Ensures:
        - returns ( bridge path, session id, persona dict )
    """
    return ( f"/sessions/cc-{session_id[:4]}.json", session_id, { "name": persona_name } )


class TestPersonaLookup:
    """
    A sender names the seat by persona, so nobody copies Maria's seat hash each day.

    The seat hash is the first 8 characters of the session id, and a new Claude Code
    process gets a new one. The live bridges on the same host already map persona to id.
    """

    def test_one_live_seat_with_the_persona_gives_its_seat_hash( self ):
        seats = [ _live_seat( "4ce5bf22-aaaa-bbbb-cccc-000000000001", "maria" ),
                  _live_seat( "0227ceb8-aaaa-bbbb-cccc-000000000002", "mr radio" ) ]
        seat_hash, error = nua.resolve_persona_seat_hash( "maria", find_sessions=lambda: seats )
        assert ( seat_hash, error ) == ( "4ce5bf22", None )

    def test_the_hash_is_the_matching_seats_not_the_first_listed( self ):
        seats = [ _live_seat( "0227ceb8-aaaa-bbbb-cccc-000000000002", "mr radio" ),
                  _live_seat( "7d1e9a40-aaaa-bbbb-cccc-000000000004", "maria" ) ]
        seat_hash, error = nua.resolve_persona_seat_hash( "maria", find_sessions=lambda: seats )
        assert ( seat_hash, error ) == ( "7d1e9a40", None )
        assert nua.resolve_persona_seat_hash( "mr radio", find_sessions=lambda: seats )[ 0 ] == "0227ceb8"

    @pytest.mark.parametrize( "empty", [ "", "   ", "." ] )
    def test_an_empty_name_is_refused_without_reading_bridges( self, empty ):
        def must_not_run():
            raise AssertionError( "an empty name read the bridges" )
        seat_hash, error = nua.resolve_persona_seat_hash( empty, find_sessions=must_not_run )
        assert seat_hash is None
        assert "empty" in error

    @pytest.mark.parametrize( "spoken", [ "María", "MARIA", " maria " ] )
    def test_the_name_is_matched_as_the_store_matches_it( self, spoken ):
        seats = [ _live_seat( "4ce5bf22-aaaa-bbbb-cccc-000000000001", "maria" ) ]
        assert nua.resolve_persona_seat_hash( spoken, find_sessions=lambda: seats )[ 0 ] == "4ce5bf22"

    def test_no_live_seat_names_the_persona_and_the_live_ones( self ):
        seats = [ _live_seat( "0227ceb8-aaaa-bbbb-cccc-000000000002", "mr radio" ) ]
        seat_hash, error = nua.resolve_persona_seat_hash( "maria", find_sessions=lambda: seats )
        assert seat_hash is None
        assert "maria" in error and "mr radio" in error

    def test_no_live_seats_at_all_says_none_are_live( self ):
        seat_hash, error = nua.resolve_persona_seat_hash( "maria", find_sessions=lambda: [] )
        assert seat_hash is None
        assert "none" in error

    def test_two_live_seats_with_the_persona_refuse_rather_than_guess( self ):
        seats = [ _live_seat( "4ce5bf22-aaaa-bbbb-cccc-000000000001", "maria" ),
                  _live_seat( "9abc0123-aaaa-bbbb-cccc-000000000003", "maria" ) ]
        seat_hash, error = nua.resolve_persona_seat_hash( "maria", find_sessions=lambda: seats )
        assert seat_hash is None
        assert "4ce5bf22" in error and "9abc0123" in error

    def test_the_default_lookup_reads_a_real_bridge_file( self, tmp_path, monkeypatch ):
        import json, os
        from lupin_cli.claude_code.hooks.lib import session_bridge
        bridge = tmp_path / f"cc-{os.getpid()}.json"
        bridge.write_text( json.dumps( { "session_id"        : "4ce5bf22-aaaa-bbbb-cccc-000000000001",
                                         "stable_session_id" : "4ce5bf22-aaaa-bbbb-cccc-000000000001",
                                         "voice_persona"     : { "name": "maria", "display_name": "María" } } ) )
        monkeypatch.setattr( session_bridge, "SESSION_DIR", tmp_path )
        assert nua.resolve_persona_seat_hash( "maria" ) == ( "4ce5bf22", None )


class TestToPersonaFlag( TestCliFlags ):

    def run_with_seats( self, argv, seats ):
        """
        Run the CLI with a fixed set of live seats.

        Requires:
            - argv is the argument list after the program name
            - seats is what find_active_voice_persona_sessions would return

        Ensures:
            - returns ( exit code, the request passed to notify_user_async or None )
        """
        from lupin_cli.claude_code.hooks.lib import session_bridge
        with patch.object( session_bridge, "find_active_voice_persona_sessions", return_value=seats ):
            return self.run_main( argv )

    def test_to_persona_fills_the_seat_hash_the_seat_type_and_peer_direction( self ):
        seats = [ _live_seat( "4ce5bf22-aaaa-bbbb-cccc-000000000001", "maria" ) ]
        code, request = self.run_with_seats( [ "plan ready", "--to-persona", "maria" ], seats )
        assert code == 0
        assert request.job_id            == "4ce5bf22"
        assert request.direction         == "ai_to_ai"
        assert request.notification_type == NotificationType.USER_INITIATED_MESSAGE

    def test_an_empty_to_persona_refuses_instead_of_sending_a_plain_notification( self ):
        code, request = self.run_with_seats( [ "x", "--to-persona", "" ], [] )
        assert code == 1
        assert request is None

    def test_to_persona_sends_to_the_matching_seat_among_several( self ):
        seats = [ _live_seat( "0227ceb8-aaaa-bbbb-cccc-000000000002", "mr radio" ),
                  _live_seat( "7d1e9a40-aaaa-bbbb-cccc-000000000004", "maria" ) ]
        code, request = self.run_with_seats( [ "x", "--to-persona", "María" ], seats )
        assert code == 0
        assert request.job_id == "7d1e9a40"

    def test_a_named_direction_is_kept( self ):
        seats = [ _live_seat( "4ce5bf22-aaaa-bbbb-cccc-000000000001", "maria" ) ]
        code, request = self.run_with_seats( [ "x", "--to-persona", "maria", "--direction", "human_to_ai" ], seats )
        assert code == 0
        assert request.direction == "human_to_ai"

    def test_a_persona_with_no_live_seat_exits_one_before_sending( self, capsys ):
        code, request = self.run_with_seats( [ "x", "--to-persona", "maria" ], [] )
        assert code == 1
        assert request is None
        assert "maria" in capsys.readouterr().err

    def test_to_persona_with_another_type_is_refused( self ):
        seats = [ _live_seat( "4ce5bf22-aaaa-bbbb-cccc-000000000001", "maria" ) ]
        code, request = self.run_with_seats( [ "x", "--to-persona", "maria", "--type", "task" ], seats )
        assert code == 1
        assert request is None

    def test_to_persona_and_job_id_together_are_refused( self ):
        code, request = self.run_with_seats( [ "x", "--to-persona", "maria", "--job-id", "4ce5bf22" ], [] )
        assert code == 2
        assert request is None

    def test_without_to_persona_the_type_default_is_still_custom( self ):
        code, request = self.run_main( [ "plain" ] )
        assert code == 0
        assert request.notification_type == NotificationType.CUSTOM
