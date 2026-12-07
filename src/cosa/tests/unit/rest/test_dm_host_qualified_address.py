"""
Host-qualified DM addresses such as `maria@test-vm` never reach the persona guesser.

A DM server resolves only its own host's seats, and its persona chain ends in an LLM guesser.
`maria@test-vm` misses the exact match, because it normalizes to "mariatestvm".
Before this change it then went to the guesser with the local roster.
The guesser could answer "maria" and deliver the DM to the local Maria.
Each test installs a fake guesser that records its calls and always answers "maria".
It is installed through `configure_llm_disambiguator`, the same door the server lifespan uses.
Every test asserts the call count, not only the outcome.
A guesser never consulted and one that answered None give the same 422; only the count tells them apart.
"""

import unittest
from unittest.mock import MagicMock, patch

from cosa.rest.dm_address import DEFAULT_RELAY_TAG
from cosa.rest.routers.commons import _resolve_dm_recipient
from lupin_mcp.commons_persona_matcher import configure_llm_disambiguator


DEV_SETTINGS = { "own_label": "dev", "remote_labels": { "test-vm" }, "relay_tag": DEFAULT_RELAY_TAG }
LOCAL_MARIA  = "aaaaaaaa-1111-2222-3333-444444444444"


class RecordingGuesser:
    """A stand-in for CommonsLlmDisambiguator that records every call and always picks "maria"."""

    def __init__( self ):
        """
        Start with no calls.

        Ensures:
            - self.calls is an empty list
        """
        self.calls = []

    def disambiguate( self, personas, reference ):
        """
        Record the call and answer "maria" when it is on the roster.

        Ensures:
            - appends ( reference, [ names ] ) to self.calls
            - returns "maria" when a persona of that name was offered, else None
        """
        names = [ p.name for p in personas ]
        self.calls.append( ( reference, names ) )
        return "maria" if "maria" in names else None


def _resolve_here( recipient_session_id, recipient_persona, authenticated_user_id, allow_guess ):
    """
    The production resolver over a fake roster: one live local seat, maria.

    Ensures:
        - calls the real `_resolve_dm_recipient` with a roster holding only LOCAL_MARIA as "maria"
    """
    return _resolve_dm_recipient(
        recipient_session_id             = recipient_session_id,
        recipient_persona                = recipient_persona,
        authenticated_user_id            = authenticated_user_id,
        raw_sessions_fn                  = lambda: [ ( "bridge", LOCAL_MARIA, { "name": "maria" } ) ],
        bridge_loader                    = lambda p: { "owner_user_id": "u" },
        active_session_threshold_seconds = 600,
        now_epoch_fn                     = lambda: 1000.0,
        mtime_fn                         = lambda p: 1000.0,
        allow_guess                      = allow_guess,
    )


def _body( recipient ):
    """
    A valid send request to a recipient persona.

    Ensures:
        - returns a DmSendRequest with sender_project set, so the send reaches dispatch
    """
    from cosa.rest.routers.dm import DmSendRequest
    return DmSendRequest( sender_session_id="mr-radio-session", body="ping", recipient_persona=recipient,
                          sender_persona="mr radio", sender_project="lupin" )


class _GuesserCase( unittest.TestCase ):
    """Installs a recording guesser for each test and removes it afterwards."""

    def setUp( self ):
        """
        Install the recording guesser.

        Ensures:
            - self.guesser is the installed disambiguator; it is uninstalled at cleanup
        """
        self.guesser = RecordingGuesser()
        configure_llm_disambiguator( self.guesser )
        self.addCleanup( configure_llm_disambiguator, None )

    def resolve( self, recipient, settings=None, session_id=None ):
        """
        Resolve a recipient through the production wrapper.

        Ensures:
            - returns make_dm_recipient_resolver( _resolve_here, settings )( session_id, recipient, "u" )
            - settings of None means DEV_SETTINGS
        """
        from cosa.rest.routers.dm import make_dm_recipient_resolver
        if settings is None: settings = DEV_SETTINGS
        return make_dm_recipient_resolver( resolve_fn=_resolve_here, settings=settings )( session_id, recipient, "u" )


class TestRemoteAddressGoesToRelay( _GuesserCase ):
    """Leak 1: the DM route must not hand a remote address to the guesser."""

    def test_remote_address_goes_to_relay_mailbox_and_never_to_the_guesser( self ):
        res = self.resolve( "maria@test-vm" )
        self.assertEqual( self.guesser.calls, [] )
        self.assertEqual( res[ "http_status" ], 200 )
        self.assertEqual( res[ "session_id" ], DEFAULT_RELAY_TAG )
        self.assertNotEqual( res[ "session_id" ], LOCAL_MARIA )
        self.assertEqual( res[ "persona_name" ], "maria@test-vm" )
        self.assertTrue( res[ "relayed" ] )

    def test_send_to_remote_address_is_stored_for_the_relay_and_says_pending( self ):
        import cosa.rest.routers.dm as dm
        queue, persist = MagicMock(), MagicMock( return_value="db-1" )
        with patch.object( dm, "get_dm_quality_judgment_enabled", lambda: False ):
            out = dm.execute_dm_send(
                authenticated_user_id = "u",
                body                  = _body( "maria@test-vm" ),
                notification_queue    = queue,
                resolve_recipient_fn  = dm.make_dm_recipient_resolver( resolve_fn=_resolve_here, settings=DEV_SETTINGS ),
                build_sender_id       = lambda s, project=None: f"sender::{s}",
                persist_fn            = persist,
                new_id_fn             = lambda: "msg-1",
                defer_grade_fn        = lambda job: True,
            )
        self.assertEqual( self.guesser.calls, [] )
        self.assertEqual( out[ "http_status" ], 201 )
        self.assertEqual( out[ "relayed" ], "pending" )
        self.assertEqual( persist.call_args.kwargs[ "job_id" ], DEFAULT_RELAY_TAG )
        self.assertEqual( queue.push_notification.call_args.kwargs[ "job_id" ], DEFAULT_RELAY_TAG )


class TestOwnAndUnknownLabels( _GuesserCase ):
    """Leak 1, other branches: this host's label matches exactly; other labels are refused."""

    def test_own_label_resolves_locally_by_exact_name_without_the_guesser( self ):
        res = self.resolve( "maria@dev" )
        self.assertEqual( self.guesser.calls, [] )
        self.assertEqual( res[ "http_status" ], 200 )
        self.assertEqual( res[ "session_id" ], LOCAL_MARIA )
        self.assertNotIn( "relayed", res )

    def test_own_label_with_a_name_nobody_has_is_refused_without_the_guesser( self ):
        res = self.resolve( "mariah@dev" )
        self.assertEqual( self.guesser.calls, [] )
        self.assertEqual( res[ "http_status" ], 422 )
        self.assertEqual( res[ "detail" ][ "error" ], "recipient_not_found" )

    def test_unknown_label_is_refused_without_the_guesser( self ):
        res = self.resolve( "maria@nowhere" )
        self.assertEqual( self.guesser.calls, [] )
        self.assertEqual( res[ "http_status" ], 422 )
        self.assertEqual( res[ "detail" ][ "error" ], "unknown_host_label" )
        self.assertEqual( res[ "detail" ][ "remote_host_labels" ], [ "test-vm" ] )

    def test_addressing_off_refuses_every_qualified_address_without_the_guesser( self ):
        res = self.resolve( "maria@test-vm", settings={ "own_label": "", "remote_labels": set(), "relay_tag": DEFAULT_RELAY_TAG } )
        self.assertEqual( self.guesser.calls, [] )
        self.assertEqual( res[ "http_status" ], 422 )
        self.assertEqual( res[ "detail" ][ "error" ], "cross_host_addressing_off" )


class TestBareNamesUnchanged( _GuesserCase ):
    """The rule changes nothing for a bare name or a session id."""

    def test_bare_name_still_resolves_locally( self ):
        res = self.resolve( "maria" )
        self.assertEqual( res[ "session_id" ], LOCAL_MARIA )
        self.assertEqual( self.guesser.calls, [] )   # an exact hit never needs the guesser

    def test_bare_name_miss_still_consults_the_guesser( self ):
        res = self.resolve( "mariah" )
        self.assertEqual( len( self.guesser.calls ), 1 )
        self.assertEqual( res[ "session_id" ], LOCAL_MARIA )

    def test_session_id_keeps_precedence_over_a_qualified_persona( self ):
        res = self.resolve( "maria@test-vm", session_id=LOCAL_MARIA )
        self.assertEqual( res[ "session_id" ], LOCAL_MARIA )
        self.assertEqual( self.guesser.calls, [] )


class TestMarkRelayed( unittest.TestCase ):
    """The relayed marker appears only on a successful relayed send."""

    def test_marker_set_only_when_relayed_and_successful( self ):
        from cosa.rest.routers.dm import _mark_relayed
        self.assertEqual( _mark_relayed( True,  { "http_status": 201 } ).get( "relayed" ), "pending" )
        self.assertNotIn( "relayed", _mark_relayed( False, { "http_status": 201 } ) )
        self.assertNotIn( "relayed", _mark_relayed( True,  { "http_status": 422 } ) )
        self.assertNotIn( "relayed", _mark_relayed( True,  {} ) )

    def test_experiment_path_result_is_marked_too( self ):
        import cosa.rest.routers.dm as dm
        with patch.object( dm.dm_experiment, "assignment_at", return_value={ "arm": "x" } ), \
             patch.object( dm, "_execute_experiment", return_value={ "http_status": 201 } ):
            out = dm.execute_dm_send(
                authenticated_user_id = "u",
                body                  = _body( "maria@test-vm" ),
                notification_queue    = MagicMock(),
                resolve_recipient_fn  = dm.make_dm_recipient_resolver( resolve_fn=_resolve_here, settings=DEV_SETTINGS ),
                build_sender_id       = lambda s, project=None: s,
                persist_fn            = MagicMock(),
            )
        self.assertEqual( out[ "relayed" ], "pending" )


if __name__ == "__main__":
    unittest.main()
