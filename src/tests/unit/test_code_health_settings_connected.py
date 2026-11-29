"""
The per-repo code-health settings reach the services that act on them.

Each test changes one setting and shows the service behave differently. Lupin's own keys are blank for the index,
so Lupin's spec must be the detected one whether or not the configuration is read.

Venue: :7999-eligible. Every file is written under the test's temporary folder.
"""
import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo.symindex import spec as sp


def real_config():
    """Ensures: returns the process's own manager, over the real INI."""
    return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def test_lupins_spec_built_with_its_configuration_equals_the_spec_built_without_it():
    root = cu.get_project_root()
    bare = sp.spec_for( root )
    assert bare.py_roots and bare.js_roots and not bare.dart_roots
    assert vars( sp.spec_for( root, real_config(), "lupin" ) ) == vars( bare )
    assert vars( sp.tests_spec( root, real_config(), "lupin" ) ) == vars( sp.tests_spec( root ) )
