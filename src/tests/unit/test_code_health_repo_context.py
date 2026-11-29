"""
The one answer to "which repo is this": the repo context of a host checkout.

Venue: :7999-eligible. Every repository is made under the test's temporary folder.
"""

import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from lupin_mcp import duplicate_check_filing as filing
from tests.unit import second_repo_helpers as sr
from tests.unit.test_duplicate_check_daily import git

LUPIN_ROSTER = { "COSA_VOICE_MANAGERS__LUPIN": "Mr. Radio, Cheech" }


@pytest.fixture
def ini():
    """Ensures: returns a manager over Lupin's real INI."""
    return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


@pytest.fixture
def second( tmp_path, ini ):
    """Ensures: returns a registered second repo's checkout and its settings over Lupin's INI."""
    root = tmp_path / sr.NAME
    root.mkdir()
    git( root, "init", "-q", "-b", "main" )
    sr.make_scratch_repo( root )
    values = sr.scratch_values( root, ini.get( "external repos" ), "stub" )
    return { "root": root, "values": values, "config": sr.LayeredSettings( values, ini ) }


def lupin_context( ini ):
    """Ensures: returns the context of the checkout this test runs in."""
    return chs.repo_context( cu.get_project_root(), ini, environ=LUPIN_ROSTER )


def second_context( second, **over ):
    """Ensures: returns the second repo's context under its own roster variable."""
    return chs.repo_context( over.get( "root", second[ "root" ] ), second[ "config" ], environ={ "COSA_VOICE_MANAGERS__SCRATCH_APP": "Sam" } )


def test_lupins_values_before_the_repo_context_are_these_literals( ini ):
    assert ini.get( "duplicate check triage owner" )       == "Cheech"
    assert ini.get( "wiki librarian owner persona" )       == "cheech"
    assert ini.get( "wiki librarian accountable manager" ) == "cheech"
    assert filing.PROJECT == "lupin"
    assert chs.repo_settings( ini, "lupin" ) == { "index_languages": [], "index_source_dirs": [], "index_test_dirs": [], "index_exclude": [], "wiki_dir": None, "filed_title_prefix": "[LUPIN]" }


def test_the_name_is_the_main_repos_name( ini, second ):
    assert lupin_context( ini )[ "name" ] == "lupin"
    assert second_context( second )[ "name" ] == sr.NAME


def test_registered_is_true_for_a_registered_checkout( ini, second ):
    assert lupin_context( ini )[ "registered" ] is True and second_context( second )[ "registered" ] is True


def test_the_settings_are_the_repos_own( ini, second ):
    assert lupin_context( ini )[ "settings" ] == { "index_languages": [], "index_source_dirs": [], "index_test_dirs": [], "index_exclude": [], "wiki_dir": None, "filed_title_prefix": "[LUPIN]" }
    assert second_context( second )[ "settings" ] == { "index_languages": [ "py", "dart" ], "index_source_dirs": [ "pkg", "lib" ], "index_test_dirs": [],
                                                       "index_exclude": [ "tests", "node_modules", "generated" ], "wiki_dir": "docs/wiki", "filed_title_prefix": "[SCRATCH]" }


@pytest.mark.parametrize( "field, leaf", [ ( "code_health_dir", "code-health" ), ( "reuse_review_dir", "reuse-review" ) ] )
def test_each_data_folder_sits_under_the_repos_fleet_data_folder( ini, second, monkeypatch, tmp_path, field, leaf ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    assert lupin_context( ini )[ field ] == tmp_path / "data" / "lupin" / leaf
    assert second_context( second )[ field ] == tmp_path / "data" / sr.NAME / leaf


@pytest.mark.parametrize( "field, lupin, other", [
    ( "task_project",        "lupin",   sr.NAME ),
    ( "title_prefix",        "[LUPIN]", "[SCRATCH]" ),
    ( "triage_owner",        "Cheech",  "sam" ),
    ( "accountable_manager", "cheech",  "sam" ),
    ( "manager_roster",      [ "Mr. Radio", "Cheech" ], [ "Sam" ] ),
] )
def test_each_field_gives_lupins_literal_and_the_second_repos_own( ini, second, field, lupin, other ):
    assert lupin_context( ini )[ field ] == lupin
    assert second_context( second )[ field ] == other


def test_the_context_holds_these_fields_and_no_other( ini ):
    assert sorted( lupin_context( ini ) ) == [ "accountable_manager", "code_health_dir", "manager_roster", "name", "registered", "reuse_review_dir",
                                               "settings", "task_project", "title_prefix", "triage_owner" ]


def test_the_two_new_lupin_keys_agree_with_the_keys_the_jobs_still_read( ini ):
    assert ini.get( "external repo lupin triage owner" ) == ini.get( "duplicate check triage owner" )
    assert ini.get( "external repo lupin accountable manager" ) == ini.get( "wiki librarian accountable manager" )


def test_an_unregistered_checkout_is_refused_by_name( second, ini ):
    with pytest.raises( chs.CodeHealthSettingError, match=f"{sr.NAME}: the checkout .* is not registered" ):
        chs.repo_context( second[ "root" ], ini )


@pytest.mark.parametrize( "kind", [ "triage owner", "accountable manager" ] )
@pytest.mark.parametrize( "blank", [ "", "   " ] )
def test_a_missing_owner_or_manager_is_refused_and_never_guessed( second, kind, blank ):
    second[ "values" ][ f"external repo {sr.NAME} {kind}" ] = blank
    with pytest.raises( chs.CodeHealthSettingError, match=f"external repo {sr.NAME} {kind}: no value is set" ):
        second_context( second )


def test_a_worktree_named_for_a_seat_resolves_to_its_main_repos_name_and_keys( second ):
    seat = second[ "root" ] / ".claude" / "worktrees" / "seat-x"
    git( second[ "root" ], "worktree", "add", "-q", "--detach", str( seat ) )
    context = second_context( second, root=seat )
    assert seat.name == "seat-x" and context[ "name" ] == sr.NAME and context[ "task_project" ] == sr.NAME
    assert context[ "triage_owner" ] == "sam" and context[ "title_prefix" ] == "[SCRATCH]" and context[ "code_health_dir" ] == second_context( second )[ "code_health_dir" ]


def test_with_no_configuration_the_processes_own_is_built():
    context = chs.repo_context( cu.get_project_root(), environ={} )
    assert context[ "name" ] == "lupin" and context[ "manager_roster" ] == [] and context[ "triage_owner" ] == "Cheech"
