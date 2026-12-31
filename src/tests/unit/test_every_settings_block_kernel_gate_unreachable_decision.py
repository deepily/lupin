#!/usr/bin/env python3
"""
Only the development block may allow a tool call when the kernel gate cannot be reached.

Rick's ruling, recorded as kernel decision 34 on the test VM: `kernel gate unreachable decision` is
`allow` for the development server only. Baseline sets `deny`, Development sets `allow`, and
[Lupin: Testing] and [Lupin: Testing-GCS] both inherit from Development. Before this row neither
testing block overrode the key, so both read `allow`. The splainer states the rule in words ("only
the development server's block sets allow"); this file is the check that holds the settings to it.

The blocks are read through the real ConfigurationManager, with no mock on the settings file,
because the inheritance chain is the thing that went wrong. The population is every block header
in the shipped lupin-app.ini, so a block added later is checked without editing this file.

:7999-safe: reads one settings file, writes nothing.
"""
import re

import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager

KEY            = "kernel gate unreachable decision"
INI_REL_PATH   = "/src/conf/lupin-app.ini"
ALLOW_BLOCKS   = { "Lupin: Development" }
KEYLESS_BLOCKS = { "default" }
HEADER_PATTERN = re.compile( r"^\[([^\]]+)\]\s*$" )


def read_block_names():
    """
    List every block header in the shipped settings file, in file order.

    Requires:
        - LUPIN_ROOT names a checkout that holds src/conf/lupin-app.ini

    Ensures:
        - returns the bracketed names of every block, e.g. "Lupin: Testing"
    """
    with open( cu.get_project_root() + INI_REL_PATH, encoding="utf-8" ) as ini_file:
        return [ m.group( 1 ) for m in ( HEADER_PATTERN.match( line ) for line in ini_file ) if m ]


def read_decision( monkeypatch, block_name ):
    """
    Load the settings under one block and return its decision for an unreachable kernel gate.

    Requires:
        - block_name is a block header in lupin-app.ini

    Ensures:
        - returns the value of `kernel gate unreachable decision` for that block, after inheritance
        - leaves the ConfigurationManager singleton reset, so no later test inherits this block
    """
    block_id = block_name.replace( " ", "+" )
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS",
                        f"config_path={INI_REL_PATH} splainer_path=/src/conf/lupin-app-splainer.ini "
                        f"config_block_id={block_id}" )
    try:
        config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", silent=True, _reset_singleton=True )
        return config_mgr.get( KEY, silent=True )
    finally:
        monkeypatch.undo()
        ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


def test_settings_file_has_the_blocks_this_rule_is_about():
    """A loop over no blocks checks nothing, so first prove the four blocks that matter exist."""
    names = read_block_names()
    for expected in ( "Lupin: Baseline", "Lupin: Development", "Lupin: Testing", "Lupin: Testing-GCS" ):
        assert expected in names, f"{expected} is missing from {INI_REL_PATH}; found {names}"


@pytest.mark.parametrize( "block_name", [ "Lupin: Testing", "Lupin: Testing-GCS" ] )
def test_testing_blocks_deny_when_the_kernel_gate_is_unreachable( monkeypatch, block_name ):
    """Both test-server blocks inherit from Development, so each has to say deny itself."""
    assert read_decision( monkeypatch, block_name ) == "deny"


def test_development_block_still_allows( monkeypatch ):
    """
    Development is the one block that may allow.

    If this reads deny, the reader is broken or Rick's ruling changed.
    """
    assert read_decision( monkeypatch, "Lupin: Development" ) == "allow"


def test_every_block_but_development_denies( monkeypatch ):
    """
    Every block in the file resolves to deny except Development, which resolves to allow.

    [default] is the file's one-line placeholder (`foo = bar`, no `inherits`), so it carries no
    kernel settings at all. It is named here as the only block allowed to lack the key. A real
    block that loses the key is then caught instead of being skipped.
    """
    names    = read_block_names()
    resolved = { name: read_decision( monkeypatch, name ) for name in names }
    allowing = { name for name, value in resolved.items() if value == "allow" }
    assert allowing == ALLOW_BLOCKS, f"blocks resolving to allow: {sorted( allowing )}; all: {resolved}"
    missing  = { name for name, value in resolved.items() if value is None }
    assert missing == KEYLESS_BLOCKS, f"blocks without the key: {sorted( missing )}; all: {resolved}"
    others   = { name: value for name, value in resolved.items() if name not in ALLOW_BLOCKS | KEYLESS_BLOCKS }
    assert others and all( value == "deny" for value in others.values() ), others
