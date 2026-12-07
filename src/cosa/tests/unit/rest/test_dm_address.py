"""
Unit tests for cosa.rest.dm_address: splitting, settings and routing of addresses.
"""

import unittest
from unittest.mock import patch

from cosa.rest import dm_address as da


DEV = { "own_label": "dev", "remote_labels": { "test-vm" }, "relay_tag": da.DEFAULT_RELAY_TAG }


class TestSplitQualified( unittest.TestCase ):

    def test_no_at_or_none_is_not_qualified( self ):
        self.assertIsNone( da.split_qualified( None ) )
        self.assertIsNone( da.split_qualified( "maria" ) )

    def test_splits_at_the_last_at_and_normalizes_the_label( self ):
        self.assertEqual( da.split_qualified( " mr radio @ Test-VM " ), ( "mr radio", "test-vm" ) )
        self.assertEqual( da.split_qualified( "a@b@dev" ), ( "a@b", "dev" ) )


class TestReadRelaySettings( unittest.TestCase ):

    def test_reader_values_are_normalized_and_own_label_is_not_remote( self ):
        values = { da.LABEL_KEY: " Dev ", da.REMOTE_HOSTS_KEY: "test-vm, ,DEV", da.MAILBOX_TAG_KEY: " dmrelay0 " }
        got    = da.read_relay_settings( lambda key, default: values[ key ] )
        self.assertEqual( got, { "own_label": "dev", "remote_labels": { "test-vm" }, "relay_tag": "dmrelay0" } )

    def test_empty_values_fall_back_to_off_and_the_default_tag( self ):
        got = da.read_relay_settings( lambda key, default: None )
        self.assertEqual( got, { "own_label": "", "remote_labels": set(), "relay_tag": da.DEFAULT_RELAY_TAG } )

    def test_unreadable_config_refuses_everything( self ):
        def boom( key, default ): raise RuntimeError( "no ini" )
        got = da.read_relay_settings( boom )
        self.assertEqual( got[ "own_label" ], "" )
        self.assertEqual( got[ "remote_labels" ], set() )

    def test_default_reader_uses_the_configuration_manager( self ):
        class FakeCm:
            def __init__( self, env_var_name ): self.env_var_name = env_var_name
            def get( self, key, default=None ): return { da.LABEL_KEY: "dev", da.REMOTE_HOSTS_KEY: "test-vm" }.get( key, default )
        with patch( "cosa.config.configuration_manager.ConfigurationManager", FakeCm ):
            got = da.read_relay_settings()
        self.assertEqual( got, DEV )


class TestRouteRecipient( unittest.TestCase ):

    def test_bare_name_is_left_alone( self ):
        self.assertIsNone( da.route_recipient( "maria", DEV ) )

    def test_remote_label_goes_to_the_relay_with_the_address_whole( self ):
        self.assertEqual( da.route_recipient( "Maria@Test-VM", DEV ),
                          { "route": da.ROUTE_RELAY, "session_id": da.DEFAULT_RELAY_TAG, "persona_name": "Maria@test-vm" } )

    def test_own_label_resolves_locally_by_bare_name( self ):
        self.assertEqual( da.route_recipient( "mr radio@dev", DEV ), { "route": da.ROUTE_LOCAL, "persona": "mr radio" } )

    def test_refusals( self ):
        off = { "own_label": "", "remote_labels": set(), "relay_tag": da.DEFAULT_RELAY_TAG }
        for recipient, settings, error in [
            ( "maria@test-vm", off, "cross_host_addressing_off" ),
            ( "@test-vm",      DEV, "malformed_host_address" ),
            ( "maria@",        DEV, "malformed_host_address" ),
            ( "maria@nowhere", DEV, "unknown_host_label" ),
        ]:
            got = da.route_recipient( recipient, settings )
            self.assertEqual( got[ "route" ], da.ROUTE_REFUSE, recipient )
            self.assertEqual( got[ "http_status" ], 422 )
            self.assertEqual( got[ "detail" ][ "error" ], error )
            self.assertEqual( got[ "detail" ][ "supplied_persona" ], recipient )


class TestQuickSmokeTest( unittest.TestCase ):

    def test_smoke_passes( self ):
        with patch( "builtins.print" ) as p:
            da.quick_smoke_test()
        self.assertEqual( p.call_args_list[ -1 ].args[ 0 ], "PASS" )

    def test_smoke_reports_fail_when_routing_breaks( self ):
        with patch.object( da, "route_recipient", return_value=None ), patch( "builtins.print" ) as p:
            da.quick_smoke_test()
        self.assertEqual( p.call_args_list[ -1 ].args[ 0 ], "FAIL" )


if __name__ == "__main__":
    unittest.main()
