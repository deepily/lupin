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
