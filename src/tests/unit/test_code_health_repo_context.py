"""
The one answer to "which repo is this": the repo context of a host checkout.

Venue: :7999-eligible. Every repository is made under the test's temporary folder.
"""
import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from lupin_mcp import duplicate_check_filing as filing


@pytest.fixture
def ini():
    """Ensures: returns a manager over Lupin's real INI."""
    return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def test_lupins_values_before_the_repo_context_are_these_literals( ini ):
    assert ini.get( "duplicate check triage owner" )       == "Cheech"
    assert ini.get( "wiki librarian owner persona" )       == "cheech"
    assert ini.get( "wiki librarian accountable manager" ) == "cheech"
    assert filing.PROJECT == "lupin"
    assert chs.repo_settings( ini, "lupin" ) == { "index_languages": [], "index_source_dirs": [], "index_test_dirs": [], "index_exclude": [], "wiki_dir": None, "filed_title_prefix": "[LUPIN]" }
