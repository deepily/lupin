"""
The notifications harness pins the app timezone and keeps the real configuration class.

A module that imports ConfigurationManager while a harness test runs keeps that name for the rest of the process.
So a replaced class would stay in that module, and every switch it read there would answer its default.
"""
import importlib
import sys

import pytest

import cosa.agents.prediction_engine as prediction_engine
import cosa.config.configuration_manager as cfg_module
from cosa.agents.prediction_engine import context_baseline
from cosa.config.app_timezone import get_app_timezone
from tests.helpers.notifications_endpoint_harness import build_harness

REAL = cfg_module.ConfigurationManager


def _manager(): return cfg_module.ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def test_the_configuration_class_a_first_import_would_bind_is_the_real_one( monkeypatch ):
    build_harness( monkeypatch )
    assert cfg_module.ConfigurationManager is REAL


def test_a_module_first_imported_under_the_harness_still_reads_its_switches_afterwards( monkeypatch ):
    name = "cosa.agents.prediction_engine.principles_forecast"
    monkeypatch.delitem( sys.modules, name, raising=False )
    monkeypatch.delattr( prediction_engine, "principles_forecast", raising=False )
    with pytest.MonkeyPatch.context() as harness_patches:
        build_harness( harness_patches )
        first_import = importlib.import_module( name )
    assert first_import.switch_enabled( context_baseline.SWITCH_KEY ) is True, "the INI ships this switch on"


def test_the_app_timezone_is_utc_until_a_test_sets_it_and_real_again_afterwards( monkeypatch ):
    real    = get_app_timezone( _manager() )
    harness = build_harness( monkeypatch )
    assert get_app_timezone( _manager() ) == "UTC"
    harness.set_app_timezone( "Asia/Tokyo" )
    assert get_app_timezone( _manager() ) == "Asia/Tokyo" and _manager().get( "app timezone" ) == "Asia/Tokyo"
    monkeypatch.undo()
    assert get_app_timezone( _manager() ) == real != "Asia/Tokyo"


def test_a_second_harness_starts_at_utc_again( monkeypatch ):
    build_harness( monkeypatch ).set_app_timezone( "Asia/Tokyo" )
    monkeypatch.undo()
    build_harness( monkeypatch )
    assert get_app_timezone( _manager() ) == "UTC"
