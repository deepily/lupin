"""
A self-re-spin reports the manager model and the running model.

Reporting only: nothing here changes a seat's model.
"""
import json

import pytest

import lupin_mcp.respin_model as rm
import lupin_mcp.self_respin_core as sr


class _Config:
    """Answers the spawn-model keys from a dict; every other key gets its default."""
    def __init__( self, keys ): self.keys = keys
    def get( self, key, default=None, **_ ): return self.keys.get( key, default )
    def get_required( self, key, **_ ): return self.keys[ key ]


_TIERS = { "model tier opus": "id-opus", "model tier sonnet": "id-sonnet" }


@pytest.mark.parametrize( "keys,expected", [
    ( { "cc session spawn model manager": "opus", "cc session spawn model default": "sonnet" }, "id-opus" ),
    ( { "cc session spawn model default": "sonnet" }, "id-sonnet" ),
    ( {}, None ),
] )
def test_manager_gets_the_spawned_managers_model( keys, expected ):
    got = rm.manager_respin_model( "sid", lambda: _Config( { **_TIERS, **keys } ), is_manager_fn=lambda s: True )
    assert got == expected


def test_a_worker_seat_has_no_manager_model():
    keys = { **_TIERS, "cc session spawn model manager": "opus" }
    assert rm.manager_respin_model( "sid", lambda: _Config( keys ), is_manager_fn=lambda s: False ) is None


def test_no_config_manager_means_no_model():
    assert rm.manager_respin_model( "sid", lambda: None, is_manager_fn=lambda s: True ) is None


def test_a_failing_lookup_is_printed_not_raised( capsys ):
    def boom(): raise RuntimeError( "no ini" )
    assert rm.manager_respin_model( "sid", boom, is_manager_fn=lambda s: True ) is None
    assert "no ini" in capsys.readouterr().err


def _seat( tmp_path, records ):
    """A transcript that holds `records`; returns the path resolver for it."""
    transcript = tmp_path / "t.jsonl"
    transcript.write_text( "".join( json.dumps( r ) + "\n" for r in records ) )
    return lambda sid: str( transcript )


def _turn( model, kind="assistant" ):
    return { "type": kind, "message": { "model": model } }


def test_running_model_is_the_last_real_assistant_turn( tmp_path ):
    finder = _seat( tmp_path, [ _turn( "id-old" ), _turn( "id-new" ), _turn( "<synthetic>" ),
                                _turn( None ), _turn( "id-user", kind="user" ) ] )
    assert rm.running_model( "sid", transcript_path_fn=finder ) == "id-new"


def test_no_assistant_turn_means_no_running_model( tmp_path ):
    assert rm.running_model( "sid", transcript_path_fn=_seat( tmp_path, [] ) ) is None


def test_no_transcript_means_no_running_model():
    assert rm.running_model( "sid", transcript_path_fn=lambda sid: "" ) is None


def test_a_malformed_record_is_printed_not_raised( tmp_path, capsys ):
    assert rm.running_model( "sid", transcript_path_fn=_seat( tmp_path, [ { "type": "assistant" } ] ) ) is None
    assert "running model" in capsys.readouterr().err


def _from_bridge( **kwargs ):
    return sr.self_respin_from_bridge(
        "/m", "n", identity_fn=lambda: ( "sid-self", "cheech" ), pressure_fn=lambda p: ( "over_budget", 61.0 ),
        perform_fn=lambda sid, **k: sr.SelfRespinResult( status="scheduled", reason="ok" ), **kwargs )


def test_the_result_carries_both_models_for_its_own_seat():
    r = _from_bridge( models_fn=lambda sid: ( f"manager-for-{sid}", f"running-for-{sid}" ) )
    assert ( r.status, r.manager_model, r.running_model ) == ( "scheduled", "manager-for-sid-self", "running-for-sid-self" )


def test_without_a_models_seam_neither_is_reported():
    r = _from_bridge()
    assert ( r.manager_model, r.running_model ) == ( None, None )
