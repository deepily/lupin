#!/usr/bin/env python3
"""
ConfigurationManager reads the real splainer file, built either way, and explains keys.

The loader once put the project root in front of a path that was already whole.
ConfigParser.read() skips a missing file, so the splainer was empty and nothing said so.
"""

import configparser

import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager, MissingConfigKeyError

CONFIG   = "/src/conf/lupin-app.ini"
SPLAINER = "/src/conf/lupin-app-splainer.ini"
BLOCK    = "Lupin: Development"
KEY      = "app timezone"


def _expected():
    """The splainer's entries, read straight from the file by this test."""
    parser = configparser.ConfigParser( interpolation=None )
    with open( cu.get_project_root() + SPLAINER, encoding="utf-8" ) as handle:
        parser.read_file( handle )
    return dict( parser[ "default" ] )


@pytest.fixture( params=[ "launch variable", "explicit paths" ] )
def manager( request, monkeypatch ):
    """A fresh manager on the real files, built each of the two ways."""
    root = cu.get_project_root()
    ConfigurationManager.reset_for_testing()
    if request.param == "launch variable":
        monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS",
                            f"config_path={CONFIG} splainer_path={SPLAINER} config_block_id={BLOCK.replace( ' ', '+' )}" )
        yield ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", silent=True, _reset_singleton=True )
    else:
        yield ConfigurationManager( config_path=root + CONFIG, splainer_path=root + SPLAINER,
                                    config_block_id=BLOCK, silent=True, _reset_singleton=True )
    ConfigurationManager.reset_for_testing()


def test_a_real_line_is_explained( manager, capsys ):
    expected = _expected()[ KEY ]
    capsys.readouterr()
    manager.splain_me( KEY )
    assert f"'Splainer says: [{KEY}] = {expected}" in capsys.readouterr().out


def test_every_key_in_the_real_file_is_explained( manager, capsys ):
    expected = _expected()
    assert len( expected ) > 1000, "the file read came back nearly empty"
    assert any( "%" in value for value in expected.values() ), "no entry with a percent sign is left to guard"
    capsys.readouterr()
    for key, value in expected.items():
        manager.splain_me( key )
        out = capsys.readouterr().out
        assert f"'Splainer says: [{key}] = {value}" in out, key


def test_a_key_with_no_entry_is_said_to_have_none( manager, capsys ):
    capsys.readouterr()
    manager.splain_me( "no such configuration key" )
    assert "NOT found in the 'splainer.ini file" in capsys.readouterr().out


def test_a_missing_required_key_whose_entry_holds_a_percent_sign_raises_its_own_error( manager, capsys ):
    key = next( k for k, v in _expected().items() if "%" in v )
    manager.config.remove_option( BLOCK, key )
    manager.config.remove_option( "DEFAULT", key )
    with pytest.raises( MissingConfigKeyError ):
        manager.get_required( key )


def test_a_splainer_that_vanishes_is_an_error_not_an_empty_one( manager, tmp_path ):
    manager.splainer_path = str( tmp_path / "gone.ini" )
    with pytest.raises( FileNotFoundError ):
        manager._load_splainer_definitions()
