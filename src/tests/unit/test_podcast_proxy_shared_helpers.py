"""
The podcast proxy helpers the approved-job door and the viewer door share.

These tests moved here from the old ask and start doors' files when those doors were deleted.
They cover the INI readers, the size wording, the card's session binding and the languages parser.

Venue: :7999-eligible. Pure functions with a stub config; no server, no database.
"""
import pytest

from cosa.rest import podcast_proxy as pp

SESSION_ID = "b9537836"
STABLE_ID  = "b9537836-1111-4222-8333-444455556666"
RESPUN_ID  = "0badc0de"


class Config:
    """A config manager that answers one value and records what it was asked."""
    def __init__( self, value ): self.value, self.seen = value, [ ]
    def get( self, key, default=None, return_type=None ):
        self.seen.append( ( key, default, return_type ) )
        return self.value


def test_the_max_age_comes_from_the_ini_key_and_a_missing_key_gives_the_default():
    config = Config( 120 )
    assert pp.max_age_seconds( config ) == 120
    assert config.seen == [ ( "podcast proxy card max age seconds", 900, "int" ) ]


@pytest.mark.parametrize( "bad", [ 0, -5 ] )
def test_a_max_age_of_zero_or_less_is_refused( bad ):
    with pytest.raises( ValueError, match="must be positive" ): pp.max_age_seconds( Config( bad ) )


def test_the_server_reads_its_own_ini_when_no_config_is_given():
    assert pp.max_age_seconds() == 900


def test_the_dry_run_switch_reads_its_ini_key_with_a_false_default_and_the_shipped_ini_has_it_off( monkeypatch ):
    monkeypatch.delenv( "LUPIN_PODCAST_PROXY_DRY_RUN", raising=False )
    config = Config( True )
    assert pp.dry_run_enabled( config ) is True
    assert config.seen == [ ( "podcast proxy dry run", False, "boolean" ) ]
    assert pp.dry_run_enabled() is False


@pytest.mark.parametrize( "value,expected", [ ( "true", True ), ( "1", True ), ( " YES ", True ), ( "false", False ), ( "off", False ),
                                             ( "no", False ), ( "", False ), ( "0", False ) ] )
def test_the_dry_run_environment_variable_can_only_turn_the_switch_on( monkeypatch, value, expected ):
    monkeypatch.setenv( "LUPIN_PODCAST_PROXY_DRY_RUN", value )
    assert pp.dry_run_enabled( Config( False ) ) is expected


@pytest.mark.parametrize( "size,text", [ ( 0, "0 bytes" ), ( 1023, "1023 bytes" ), ( 1024, "1.0 KiB" ),
                                          ( 1048575, "1024.0 KiB" ), ( 1048576, "1.0 MiB" ) ] )
def test_the_size_reads_in_the_unit_a_person_uses( size, text ):
    assert pp.human_size( size ) == text


def test_binding_id_is_the_stable_prefix_when_the_bridge_has_one_and_the_id_otherwise():
    assert pp.binding_id( RESPUN_ID, { "stable_session_id": STABLE_ID } ) == SESSION_ID
    assert pp.binding_id( SESSION_ID, { "stable_session_id": STABLE_ID } ) == SESSION_ID
    assert pp.binding_id( RESPUN_ID, { "session_id": "x" } ) == RESPUN_ID
    assert pp.binding_id( RESPUN_ID, None ) == RESPUN_ID


def test_normalize_languages_shapes():
    assert pp.normalize_languages( None ) is None and pp.normalize_languages( "" ) is None and pp.normalize_languages( [ " ", "" ] ) is None
    assert pp.normalize_languages( "en,es-MX" ) == [ "en", "es-MX" ] and pp.normalize_languages( [ " en ", "es" ] ) == [ "en", "es" ]
    with pytest.raises( ValueError ):
        pp.normalize_languages( 5 )
