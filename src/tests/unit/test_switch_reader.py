"""
Tests of the shared switch reader and of the forecaster's reader that calls it.

The first two tests read a switch and an unreadable switch. The last two tests check that caller.
"""
import inspect

from cosa.agents.prediction_engine import principles_forecast as pf
from cosa.config import switch_reader as sr


class Manager:
    """Stand-in for ConfigurationManager that records what it was asked."""
    asked = []
    value = True
    error = None

    def __init__( self, env_var_name=None ):
        Manager.asked.append( ( "env", env_var_name ) )

    def get( self, key, default=None, return_type=None ):
        Manager.asked.append( ( key, default, return_type ) )
        if Manager.error is not None: raise Manager.error
        return Manager.value


def fresh( value=True, error=None ):
    Manager.asked, Manager.value, Manager.error = [], value, error


def test_a_readable_switch_returns_the_managers_answer_and_passes_key_default_and_type():
    fresh( value=False )
    assert sr.read_switch( Manager, "some key", "False", lambda e: "never" ) is False
    assert Manager.asked == [ ( "env", sr.ENV_VAR_NAME ), ( "some key", "False", "boolean" ) ]
    fresh( value=True )
    assert sr.read_switch( Manager, "some key", False, lambda e: "never" ) is True


def test_an_unreadable_switch_is_off_and_prints_the_callers_line( capsys ):
    fresh( error=RuntimeError( "no ini" ) )
    assert sr.read_switch( Manager, "k", False, lambda e: f"line: {e}" ) is False
    assert capsys.readouterr().out == "line: no ini\n"


def test_a_manager_that_cannot_be_built_is_also_off( capsys ):
    def broken( env_var_name ): raise OSError( "no file" )
    assert sr.read_switch( broken, "k", False, lambda e: e.__class__.__name__ ) is False
    assert capsys.readouterr().out == "OSError\n"


def test_the_caller_reads_through_the_shared_reader_and_keeps_its_own_line( monkeypatch, capsys ):
    monkeypatch.setattr( pf, "ConfigurationManager", Manager )
    fresh( value=True )
    assert pf.switch_enabled( "a key" ) is True
    assert Manager.asked[ 1 ] == ( "a key", False, "boolean" )
    fresh( error=RuntimeError( "boom" ) )
    assert pf.switch_enabled( "a key" ) is False
    assert capsys.readouterr().out == "[PRINCIPLES] ⚠️ Switch 'a key' unreadable, treated as off: boom\n"


def test_the_caller_repeats_no_try_and_no_manager_call():
    body = inspect.getsource( pf.switch_enabled )
    assert "read_switch(" in body and "except Exception" not in body
