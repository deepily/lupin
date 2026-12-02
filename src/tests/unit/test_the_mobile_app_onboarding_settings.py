"""
The mobile app's code-health settings, read from the committed INI one key name at a time.

Venue: :7999-eligible. Nothing is written outside the test's temporary folder.
"""
import pytest

from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import spec as sp

EXCLUDE = "test,integration_test,generated,build,android,ios,linux,macos,windows,web,.dart_tool,tests,.venv,node_modules"

VALUES = [
    ( "external repo lupin-mobile index languages",                    "py,dart" ),
    ( "external repo lupin-mobile index source dirs",                  "lib,tool,src/scripts" ),
    ( "external repo lupin-mobile index test dirs",                    "" ),
    ( "external repo lupin-mobile index exclude",                      EXCLUDE ),
    ( "external repo lupin-mobile wiki dir",                           "" ),
    ( "external repo lupin-mobile filed title prefix",                 "" ),
    ( "external repo lupin-mobile duplicate check ceiling",            "800" ),
    ( "external repo lupin-mobile triage owner",                       "Tiffany" ),
    ( "external repo lupin-mobile accountable manager",                "tiffany" ),
    # Temporary: Rick doubled this cap from 800 to 1600 on 1 Dec 2026 (d78110860) until the first full
    # pass clears; when the INI goes back to 800, so does this line.
    ( "external repo lupin-mobile duplicate check daily cap",          "1600" ),
    ( "external repo lupin-mobile duplicate check languages",          "py,dart" ),
    ( "external repo lupin-mobile duplicate check same language only", "true" ),
]


@pytest.fixture( scope="module" )
def config():
    return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


@pytest.mark.parametrize( "key, value", VALUES )
def test_the_committed_ini_holds_the_mobile_value( config, key, value ):
    assert chs.read_text( config, key ) == value


def test_a_mobile_shaped_tree_is_indexed_from_the_committed_settings( config, tmp_path ):
    """tool/ is outside detection, so its presence in the Python roots shows the keys were read."""
    root = tmp_path / "lupin-mobile"
    for folder in ( "lib", "tool", "src/scripts" ): ( root / folder ).mkdir( parents=True )
    ( root / "pubspec.yaml" ).write_text( "name: x\n" )
    spec = sp.spec_for( root, config, "lupin-mobile" )
    here = root.resolve()
    assert spec.py_roots == spec.dart_roots == ( here / "lib", here / "tool", here / "src/scripts" )
    assert spec.js_roots == ()
    assert spec.skip_parts == frozenset( EXCLUDE.split( "," ) )
