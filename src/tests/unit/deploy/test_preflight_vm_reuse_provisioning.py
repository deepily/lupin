"""
The VM preflight blocks a voice server that cannot run a reuse lookup.

Two things are needed: the pinned claude-agent-sdk in its venv, and a pack size in its registration.
The whole script runs against a stand-in venv and a stand-in registration file. No SSH, network or docker.
"""
import json

import pytest

from tests.unit.deploy.test_preflight_vm_host_test_fixes import ROOT, _line, _lib, _run, venue   # noqa: F401  (venue is a fixture)

PACK = "LUPIN_REUSE_JEV_PACK_SIZE"
PIN  = _lib( f"pfv_pinned_version '{ROOT}/pyproject.toml' claude-agent-sdk" ).stdout


def provision( venue, sdk, pack ):
    """Ensures: points the preflight at a venv reporting sdk and a registration holding pack."""
    python = venue[ "home" ] / "cc-venv/bin/python"
    python.parent.mkdir( parents=True )
    answer = "exit 1" if sdk is None else f"echo {sdk}"
    python.write_text( f"#!/bin/sh\ncase \"$2\" in *claude_agent_sdk*) {answer} ;; *version_info*) echo 3.13 ;; esac\n" )
    python.chmod( 0o755 )
    entry = { "env": {} if pack is None else { PACK: pack } }
    ( venue[ "home" ] / "claude.json" ).write_text( json.dumps( { "mcpServers": { "cosa-voice": entry } } ) )
    venue[ "env" ] = { **venue[ "env" ], "LUPIN_CC_VENV": str( venue[ "home" ] / "cc-venv" ), "PREFLIGHT_VM_CLAUDE_JSON": str( venue[ "home" ] / "claude.json" ) }
    return venue


def test_the_pin_the_preflight_compares_with_is_a_version():
    assert PIN and PIN[ 0 ].isdigit()


def test_a_provisioned_voice_server_passes_both( venue ):
    out = _run( provision( venue, PIN, "50" ), "post" )
    assert "[OK]" in _line( out, f"CC venv claude-agent-sdk is {PIN}" )
    assert "[OK]" in _line( out, "sets the reuse pack size" )


@pytest.mark.parametrize( "sdk, shown", [ ( None, "not importable" ), ( "0.0.1", "0.0.1" ) ] )
def test_a_missing_or_other_sdk_blocks_after_a_deploy_and_warns_before_one( venue, sdk, shown ):
    provision( venue, sdk, "50" )
    needle = f"claude-agent-sdk is '{shown}'"
    assert "[FAIL]" in _line( _run( venue, "post" ), needle )
    before = _line( _run( venue, "pre" ), needle )
    assert "[FAIL]" not in before and "[WARN]" in before
    assert "install-voice" in _run( venue, "post" )


@pytest.mark.parametrize( "pack, needle", [ ( None, f"registered without {PACK}" ), ( "fifty", "not a positive whole number" ), ( "0", "not a positive whole number" ) ] )
def test_a_missing_or_bad_pack_size_blocks_after_a_deploy( venue, pack, needle ):
    assert "[FAIL]" in _line( _run( provision( venue, PIN, pack ), "post" ), needle )
