"""
The client-config payload carries the urgent floor for the TTS slider.

Both pages read `tts_urgent_floor_fraction` from /api/config/client: the fraction an urgent
notification is spoken at when the operator's TTS slider is at zero.
"""

import asyncio
import configparser
import pathlib

import cosa.rest.routers.system as system
from cosa.utils import util as cu


class _FakeConfig:
    """A configuration manager that answers from a dict and records each key it was asked for."""

    def __init__( self, values ):
        self.values = values
        self.asked  = [ ]

    def get( self, key, default=None, return_type="str" ):
        """Ensures: returns the dict's value for key, else default, and notes the key."""
        self.asked.append( ( key, default, return_type ) )
        return self.values.get( key, default )


def _payload( monkeypatch, values ):
    """Ensures: returns ( payload, fake ) from get_client_config run on a manager holding values."""
    fake = _FakeConfig( values )
    monkeypatch.setattr( system, "ConfigurationManager", lambda *a, **k: fake )
    monkeypatch.setattr( system, "get_app_timezone", lambda cfg: "America/New_York" )
    return asyncio.run( system.get_client_config( "someone" ) ), fake


def test_the_payload_defaults_the_floor_to_a_tenth_asked_as_a_float( monkeypatch ):
    """No key in the file means 0.1, asked as a float."""
    payload, fake = _payload( monkeypatch, { } )
    assert payload[ "tts_urgent_floor_fraction" ] == 0.1
    assert ( "tts urgent floor fraction", 0.1, "float" ) in fake.asked


def test_the_payload_follows_the_key( monkeypatch ):
    """A configured floor reaches the page as a float, and 0 is carried as 0, not replaced."""
    payload, _ = _payload( monkeypatch, { "tts urgent floor fraction": 0.3 } )
    assert payload[ "tts_urgent_floor_fraction" ] == 0.3
    payload, _ = _payload( monkeypatch, { "tts urgent floor fraction": 0 } )
    assert payload[ "tts_urgent_floor_fraction" ] == 0.0


def test_the_shipped_ini_sets_a_positive_floor_and_the_splainer_explains_it():
    """The INI sets a floor above 0 in Baseline, and the splainer file has the key."""
    root = pathlib.Path( cu.get_project_root() )
    ini  = configparser.ConfigParser( interpolation=None, strict=False )
    ini.optionxform = str
    ini.read( root / "src/conf/lupin-app.ini" )
    assert 0 < float( ini[ "Lupin: Baseline" ][ "tts urgent floor fraction" ] ) < 1
    splain = ( root / "src/conf/lupin-app-splainer.ini" ).read_text()
    assert "\ntts urgent floor fraction " in splain
