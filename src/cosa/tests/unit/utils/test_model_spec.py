"""
Unit tests for cosa.utils.model_spec: tier names resolve, full model ids pass through.
"""

from unittest.mock import patch

import pytest

from cosa.config.configuration_manager import MissingConfigKeyError
from cosa.utils import model_spec
from cosa.utils.model_spec import TIER_NAMES, resolve_model, tier_model_id


class _Mgr:
    """get_required answers from a dict and records each key it was asked for."""

    def __init__( self, values ):
        self.values = values
        self.asked  = []

    def get_required( self, key, silent=False, return_type="string" ):
        self.asked.append( ( key, silent ) )
        if key not in self.values: raise MissingConfigKeyError( key, "Test: Block", None )
        return self.values[ key ]


def test_the_tier_names_are_the_four_families():
    assert TIER_NAMES == ( "haiku", "sonnet", "opus", "fable" )


@pytest.mark.parametrize( "tier", TIER_NAMES )
def test_each_tier_reads_its_own_key_silently_and_trims_it( tier ):
    mgr = _Mgr( { f"model tier {tier}": f"  id-for-{tier}  " } )
    assert tier_model_id( tier, mgr ) == f"id-for-{tier}"
    assert mgr.asked == [ ( f"model tier {tier}", True ) ]


def test_a_tier_name_is_read_in_any_case_and_with_surrounding_space():
    mgr = _Mgr( { "model tier opus": "id-for-opus" } )
    assert tier_model_id( "  OpUs ", mgr ) == "id-for-opus"


def test_an_unknown_tier_is_refused_before_any_key_is_read():
    mgr = _Mgr( {} )
    with pytest.raises( ValueError, match="unknown model tier 'gpt'" ):
        tier_model_id( "gpt", mgr )
    assert mgr.asked == []


def test_a_missing_tier_key_raises_the_managers_error():
    with pytest.raises( MissingConfigKeyError, match="model tier fable" ):
        tier_model_id( "fable", _Mgr( {} ) )


def test_resolve_model_turns_a_tier_name_into_its_id():
    assert resolve_model( "Sonnet", _Mgr( { "model tier sonnet": "id-for-sonnet" } ) ) == "id-for-sonnet"


def test_resolve_model_passes_a_full_id_through_trimmed_and_reads_nothing():
    mgr = _Mgr( {} )
    assert resolve_model( "  some-pinned-model-id ", mgr ) == "some-pinned-model-id"
    assert mgr.asked == []


def test_resolve_model_needs_no_manager_for_a_full_id():
    with patch.object( model_spec, "_process_config_mgr", side_effect=AssertionError( "built a manager" ) ):
        assert resolve_model( "some-pinned-model-id" ) == "some-pinned-model-id"


@pytest.mark.parametrize( "bad", [ "", "   ", None, 7 ] )
def test_resolve_model_refuses_a_blank_or_non_string_setting( bad ):
    with pytest.raises( ValueError, match="non-blank string" ):
        resolve_model( bad, _Mgr( {} ) )


def test_with_no_manager_the_process_manager_is_built_once_per_tier_read():
    built = _Mgr( { "model tier haiku": "id-for-haiku" } )
    with patch.object( model_spec, "_process_config_mgr", return_value=built ) as make:
        assert resolve_model( "haiku" ) == "id-for-haiku"
    assert make.call_count == 1


def test_the_process_manager_is_built_for_the_cli_env_var_with_its_banner_on_stderr( capsys ):
    made = []
    class _Builds:
        def __init__( self, env_var_name=None ):
            made.append( env_var_name )
            print( "BANNER" )
    with patch( "cosa.config.configuration_manager.ConfigurationManager", _Builds ):
        assert isinstance( model_spec._process_config_mgr(), _Builds )
    captured = capsys.readouterr()
    assert made == [ "LUPIN_CONFIG_MGR_CLI_ARGS" ]
    assert ( captured.out, captured.err ) == ( "", "BANNER\n" )


def test_the_shipped_ini_gives_every_tier_an_id_of_its_own_family():
    for tier in TIER_NAMES:
        assert tier_model_id( tier ).startswith( f"claude-{tier}-" )


def test_the_smoke_test_passes_against_the_shipped_ini( capsys ):
    assert model_spec.quick_smoke_test() is True
    out = capsys.readouterr().out
    assert out.count( "✓" ) == len( TIER_NAMES ) + 1 and "✗" not in out


def test_the_smoke_test_reports_a_tier_that_points_at_another_family( capsys ):
    wrong = _Mgr( { f"model tier {t}": "claude-opus-x" for t in TIER_NAMES } )
    with patch.object( model_spec, "_process_config_mgr", return_value=wrong ):
        assert model_spec.quick_smoke_test() is False
    assert capsys.readouterr().out.count( "✗" ) == 3
