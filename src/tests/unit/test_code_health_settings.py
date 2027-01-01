"""Unit tests for the code-health settings reader, through the real ConfigurationManager."""
import json
import pathlib

import pytest

import cosa.utils.util as cu
from cosa.rest.job_registry import REGISTRY_FILE, load_registry
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs

ARGS = ( "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini "
         "config_block_id=Lupin:+Development" )


@pytest.fixture
def config( monkeypatch ):
    """The real manager over the real INI; a fresh singleton before and after."""
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    yield mgr
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


def put( config, kind, value, name="t" ):
    config.set_config( chs.repo_key( name, kind ), value )


def test_repo_key_follows_the_external_repo_pattern():
    assert chs.repo_key( "lupin", chs.CEILING_KIND ) == "external repo lupin duplicate check ceiling"


def test_the_real_ini_yields_lupins_values( config ):
    """Field by field against the table's defaults."""
    assert chs.repo_settings( config, "lupin" ) == { "index_languages": [], "index_source_dirs": [], "index_test_dirs": [], "index_exclude": [], "index_exclude_files": [],
                                                      "index_module_base": None, "wiki_dir": None, "filed_title_prefix": "[LUPIN]" }
    # Rick tunes the ceiling, so the test sets the value it reads back.
    put( config, chs.CEILING_KIND, "1234", name="lupin" )
    assert chs.duplicate_check_ceiling( config, "lupin" ) == 1234
    assert chs.jev_token_limit( config, "lupin" ) == 3330000000        # Rick raised it to 3.33B on 7 Dec to record earlier unledgered spend (row 15f86c3d); this pin moves with it
    assert chs.data_subdir( config ) == "code-health"


def test_a_repo_with_no_keys_gets_defaults_and_detection( config ):
    """Missing keys give the default or the blank detection answer."""
    assert chs.repo_settings( config, "none-such" ) == { "index_languages": [], "index_source_dirs": [], "index_test_dirs": [], "index_exclude": [], "index_exclude_files": [],
                                                          "index_module_base": None, "wiki_dir": None, "filed_title_prefix": "[NONE-SUCH]" }


def test_the_data_subdir_defaults_when_the_key_is_gone( config ):
    config.set_config( chs.DATA_SUBDIR_KEY, "" )
    assert chs.data_subdir( config ) == "code-health"
    config.set_config( chs.DATA_SUBDIR_KEY, "elsewhere" )
    assert chs.data_subdir( config ) == "elsewhere"


def test_values_are_read_stripped_and_split( config ):
    put( config, chs.LANGUAGES_KIND, " py, ts ,dart " )
    put( config, chs.SOURCE_DIRS_KIND, "src/a, lib" )
    put( config, chs.TEST_DIRS_KIND, "tests" )
    put( config, chs.EXCLUDE_KIND, "vendor, build" )
    put( config, chs.WIKI_DIR_KIND, "docs/wiki" )
    put( config, chs.TITLE_KIND, "[T]" )
    put( config, chs.MODULE_BASE_KIND, " src " )
    assert chs.repo_settings( config, "t" ) == { "index_languages": [ "py", "ts", "dart" ], "index_source_dirs": [ "src/a", "lib" ], "index_test_dirs": [ "tests" ],
                                                  "index_exclude": [ "vendor", "build" ], "index_exclude_files": [], "index_module_base": "src", "wiki_dir": "docs/wiki", "filed_title_prefix": "[T]" }


@pytest.mark.parametrize( "func", [ chs.duplicate_check_ceiling, chs.jev_token_limit ] )
def test_a_numeric_key_with_no_value_is_refused_naming_the_key( config, func ):
    """No code default for the ceiling or the Jev limit."""
    with pytest.raises( chs.CodeHealthSettingError, match="external repo none-such" ):
        func( config, "none-such" )


@pytest.mark.parametrize( "kind,func", [ ( chs.CEILING_KIND, chs.duplicate_check_ceiling ), ( chs.JEV_LIMIT_KIND, chs.jev_token_limit ) ] )
@pytest.mark.parametrize( "bad", [ "0", "-5", "12.5", "abc", "" ] )
def test_a_bad_number_fails_loud_and_names_the_key( config, kind, func, bad ):
    """Zero, negative, not a whole number, blank."""
    put( config, kind, bad )
    with pytest.raises( chs.CodeHealthSettingError, match=chs.repo_key( "t", kind ) ):
        func( config, "t" )


def test_a_good_number_is_returned_as_an_int( config ):
    put( config, chs.CEILING_KIND, "7" )
    assert chs.duplicate_check_ceiling( config, "t" ) == 7


def test_a_language_outside_the_three_is_refused( config ):
    put( config, chs.LANGUAGES_KIND, "py, rust" )
    with pytest.raises( chs.CodeHealthSettingError, match="index languages" ):
        chs.index_languages( config, "t" )


@pytest.mark.parametrize( "kind", [ chs.SOURCE_DIRS_KIND, chs.TEST_DIRS_KIND ] )
@pytest.mark.parametrize( "bad", [ "/abs/path", "src/../x" ] )
def test_an_absolute_or_climbing_dir_is_refused( config, kind, bad ):
    """Refusal test."""
    put( config, kind, f"ok, {bad}" )
    with pytest.raises( chs.CodeHealthSettingError, match=chs.repo_key( "t", kind ) ):
        chs.relative_paths( config, "t", kind )


@pytest.mark.parametrize( "bad", [ "/abs/wiki", "../wiki" ] )
def test_an_absolute_or_climbing_wiki_dir_is_refused( config, bad ):
    """Refusal test."""
    put( config, chs.WIKI_DIR_KIND, bad )
    with pytest.raises( chs.CodeHealthSettingError, match="wiki dir" ):
        chs.wiki_dir( config, "t" )


@pytest.mark.parametrize( "bad", [ "/abs/test_*.py", "../elsewhere/*.py" ] )
def test_an_absolute_or_climbing_exclude_files_pattern_is_refused( config, bad ):
    """Refusal test."""
    put( config, chs.EXCLUDE_FILES_KIND, f"tool/test_*.py, {bad}" )
    with pytest.raises( chs.CodeHealthSettingError, match="index exclude files" ):
        chs.index_exclude_files( config, "t" )


@pytest.mark.parametrize( "bad", [ "a/b", "a\\b" ] )
def test_a_path_in_the_exclude_list_is_refused( config, bad ):
    """Refusal test."""
    put( config, chs.EXCLUDE_KIND, f"ok, {bad}" )
    with pytest.raises( chs.CodeHealthSettingError, match="index exclude" ):
        chs.index_exclude( config, "t" )


@pytest.mark.parametrize( "bad", [ "a/b", "a\\b", ".", ".." ] )
def test_a_data_subdir_that_is_a_path_is_refused( config, bad ):
    config.set_config( chs.DATA_SUBDIR_KEY, bad )
    with pytest.raises( chs.CodeHealthSettingError, match="code health data subdir" ):
        chs.data_subdir( config )


def test_the_registry_has_lupin_and_a_job_with_a_repo_key_counts():
    assert chs.registry_repo_names( load_registry( cu.get_project_root() ) ) == [ "lupin", "lupin-mobile", "lupin-workbench", "planning-is-prompting", "unified-headless-wrapper-builder", "unified-headless-wrapper-trust-gate-builder" ]
    assert chs.registry_repo_names( { "jobs": [ { "id": 1 }, { "repo": "other" } ] } ) == [ "lupin", "other" ]


def test_name_matches_the_checkout_directory_for_lupin_and_a_mismatch_is_caught():
    """The real name matches; a name that differs from its directory is reported."""
    assert chs.name_mismatches( { "lupin": cu.get_project_root() } ) == []
    assert chs.name_mismatches( { "par-pacific": "/nowhere/par-pacific-financials-er-442109" } ) == [ "par-pacific" ]


def scratch_registry( tmp_path, repo ):
    """Copy the real registry, add a row naming `repo`, and load it with the real reader."""
    doc = json.loads( ( pathlib.Path( cu.get_project_root() ) / REGISTRY_FILE ).read_text() )
    doc[ "jobs" ].append( { "job": "scratch-negative-control", "title": "Scratch row", "description": "Does a small thing.", "owner": "clayton", "repo": repo } )
    ( tmp_path / REGISTRY_FILE ).parent.mkdir( parents=True )
    ( tmp_path / REGISTRY_FILE ).write_text( json.dumps( doc ) )
    return load_registry( tmp_path )


def test_the_real_registry_passes_the_name_check_and_names_lupin( config ):
    """Positive control: the live registry names lupin and every name matches its directory."""
    registry = load_registry( cu.get_project_root() )
    assert chs.registry_repo_names( registry ) == [ "lupin", "lupin-mobile", "lupin-workbench", "planning-is-prompting", "unified-headless-wrapper-builder", "unified-headless-wrapper-trust-gate-builder" ]
    assert chs.check_registry_names( registry, config ) == [ "lupin", "lupin-mobile", "lupin-workbench", "planning-is-prompting", "unified-headless-wrapper-builder", "unified-headless-wrapper-trust-gate-builder" ]


def test_a_row_whose_repo_differs_from_its_directory_name_fails_naming_the_repo( config, tmp_path ):
    """Negative control: par-pacific lives in a differently named directory, so its row fails."""
    registry = scratch_registry( tmp_path, "par-pacific" )
    assert chs.registry_repo_names( registry ) == [ "lupin", "lupin-mobile", "lupin-workbench", "par-pacific", "planning-is-prompting", "unified-headless-wrapper-builder", "unified-headless-wrapper-trust-gate-builder" ]
    with pytest.raises( chs.CodeHealthSettingError ) as raised:
        chs.check_registry_names( registry, config )
    assert str( raised.value ) == "repo name must equal its checkout's directory name; failing: par-pacific"


def test_a_row_whose_repo_matches_its_directory_name_passes( config, tmp_path ):
    """A row whose repo name equals its directory name passes."""
    registry = scratch_registry( tmp_path, "cosa-voice" )
    assert chs.check_registry_names( registry, config ) == [ "cosa-voice", "lupin", "lupin-mobile", "lupin-workbench", "planning-is-prompting", "unified-headless-wrapper-builder", "unified-headless-wrapper-trust-gate-builder" ]


def test_a_row_for_a_repo_with_no_path_key_fails_naming_it( config, tmp_path ):
    registry = scratch_registry( tmp_path, "none-such" )
    with pytest.raises( chs.CodeHealthSettingError, match="failing: none-such$" ):
        chs.check_registry_names( registry, config )


def test_every_failing_repo_is_named_in_order( config, tmp_path ):
    registry = scratch_registry( tmp_path, "par-pacific" )
    registry[ "jobs" ].append( { "job": "second", "title": "t", "description": "Does a small thing.", "owner": "clayton", "repo": "claude-plans" } )
    registry[ "jobs" ].append( { "job": "third", "title": "t", "description": "Does a small thing.", "owner": "clayton", "repo": "none-such" } )
    with pytest.raises( chs.CodeHealthSettingError, match="failing: claude-plans, none-such, par-pacific$" ):
        chs.check_registry_names( registry, config )


def test_an_empty_registry_is_refused_rather_than_passed( config ):
    with pytest.raises( chs.CodeHealthSettingError, match="names no repo" ):
        chs.check_registry_names( { "jobs": [] }, config )

def test_data_dir_is_the_subdir_under_the_fleet_data_root_and_never_under_io( config, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "d" ) )
    got = chs.data_dir( tmp_path / "myrepo", config )
    assert got == tmp_path / "d" / "myrepo" / "code-health" and "io" not in got.parts


def test_data_dir_follows_the_ini_key_and_refuses_a_path( config, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "d" ) )
    config.set_config( chs.DATA_SUBDIR_KEY, "elsewhere" )
    assert chs.data_dir( tmp_path / "myrepo", config ) == tmp_path / "d" / "myrepo" / "elsewhere"
    config.set_config( chs.DATA_SUBDIR_KEY, "a/b" )
    with pytest.raises( chs.CodeHealthSettingError, match=chs.DATA_SUBDIR_KEY ): chs.data_dir( tmp_path / "myrepo", config )


def test_data_dir_builds_the_process_config_when_none_is_given( config, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "d" ) )
    assert chs.data_dir( tmp_path / "myrepo" ) == tmp_path / "d" / "myrepo" / "code-health"


def test_repo_of_names_the_repo_a_job_belongs_to_and_defaults_to_lupin():
    assert chs.repo_of( { "job": "x" } ) == "lupin"
    assert chs.repo_of( { "job": "x", "repo": "other" } ) == "other"


# ---- model ids (row 5fa4750e: a model id lives in lupin-app.ini, never in code) ------------------------------------

MODEL_KEYS = ( chs.JUDGE_MODEL_KEY, chs.REWRITE_MODEL_KEY, chs.DRAFTER_MODEL_KEY, chs.EXPANSION_MODEL_KEY )


def test_the_real_ini_names_opus_for_the_judge_and_the_rewrite_and_sonnet_for_the_drafter( config ):
    assert [ chs.model_id( key, config ) for key in MODEL_KEYS[ :3 ] ] == [ "claude-opus-5-5", "claude-opus-5-5", "claude-sonnet-5-5" ], "no key names Fable; the drafter differs from the need checker"  # model-literal: asserts the INI-pinned ids


def test_the_real_ini_names_opus_for_the_need_expander_while_the_drafter_stays_sonnet( config ):
    assert chs.model_id( chs.EXPANSION_MODEL_KEY, config ) == "claude-opus-5-5"  # model-literal: asserts the INI-pinned ids
    assert chs.model_id( chs.DRAFTER_MODEL_KEY, config ) == "claude-sonnet-5-5"  # model-literal: asserts the INI-pinned ids


def test_the_real_ini_holds_the_four_ids_that_moved_out_of_code_in_row_a3ecd4ea_with_the_values_the_code_held( config ):
    moved = { chs.ALIKE_MODEL_KEY: "claude-opus-5-5", chs.NEED_WRITER_MODEL_KEY: "claude-sonnet-5-5", chs.SECOND_MODEL_KEY: "claude-opus-5-5",  # model-literal: asserts the INI-pinned ids
              "notification proxy llm fallback model": "claude-sonnet-4-5-20250929" }  # model-literal: asserts the INI-pinned ids
    assert { key: chs.model_id( key, config ) for key in moved } == moved


@pytest.mark.parametrize( "key", MODEL_KEYS )
def test_a_model_key_follows_the_ini_and_is_read_stripped( config, key ):
    config.set_config( key, "  claude-opus-5-5 " )  # model-literal: asserts the INI-pinned ids
    assert chs.model_id( key, config ) == "claude-opus-5-5"  # model-literal: asserts the INI-pinned ids


@pytest.mark.parametrize( "bad", [ "", "   ", "claude opus" ] )
@pytest.mark.parametrize( "key", MODEL_KEYS )
def test_a_blank_or_spaced_model_key_is_refused_naming_the_key_with_no_code_default( config, key, bad ):
    config.set_config( key, bad )
    with pytest.raises( chs.CodeHealthSettingError, match=f"^{key}: .*no default" ): chs.model_id( key, config )


def test_model_id_builds_the_process_config_when_none_is_given( config ):
    config.set_config( chs.JUDGE_MODEL_KEY, "claude-opus-5-5" )  # model-literal: asserts the INI-pinned ids
    assert chs.model_id( chs.JUDGE_MODEL_KEY ) == "claude-opus-5-5"  # model-literal: asserts the INI-pinned ids


def test_building_the_process_config_for_a_model_id_keeps_stdout_clean( config, capsys ):
    """A first construction's banner goes to stderr, keeping the tools' JSON stdout clean."""
    ConfigurationManager.reset_for_testing()
    capsys.readouterr()
    assert chs.model_id( chs.JUDGE_MODEL_KEY ) == "claude-opus-5-5"  # model-literal: asserts the INI-pinned ids
    seen = capsys.readouterr()
    assert seen.out == "" and "Using environment variables" in seen.err


BUDGET = "duplicate check daily call budget"


def test_a_listed_model_has_its_daily_call_budget( config ):
    config.set_config( BUDGET, " claude-opus-5-5 = 2400 , claude-sonnet-5-5=100" )  # model-literal: asserts the INI-pinned ids
    assert chs.DAILY_BUDGET_KEY == BUDGET
    assert ( chs.daily_call_budget( config, "claude-opus-5-5" ), chs.daily_call_budget( config, "claude-sonnet-5-5" ) ) == ( 2400, 100 )  # model-literal: asserts the INI-pinned ids


def test_a_budget_the_test_sets_for_opus_is_read_and_fable_has_none( config ):
    config.set_config( BUDGET, "claude-opus-5-5=3333" )  # model-literal: asserts the INI-pinned ids
    assert chs.daily_call_budget( config, "claude-opus-5-5" ) == 3333  # model-literal: asserts the INI-pinned ids
    with pytest.raises( chs.CodeHealthSettingError, match = "no daily budget is listed for 'claude-fable-5-1'" ): chs.daily_call_budget( config, "claude-fable-5-1" )  # model-literal: asserts the INI-pinned ids


@pytest.mark.parametrize( "value, why", [ ( "", "no daily budget is listed" ), ( "claude-opus-5-5", "is not <model id>=" ), ( "claude-opus-5-5=0", "is not <model id>=" ),  # model-literal: asserts the INI-pinned ids
                                           ( "claude-opus-5-5=-3", "is not <model id>=" ), ( "claude-opus-5-5=many", "is not <model id>=" ), ( "=5", "is not <model id>=" ),  # model-literal: asserts the INI-pinned ids
                                           ( "claude-opus-5-5=5, claude-opus-5-5=6", "is listed twice" ), ( "claude-sonnet-5-5=5", "no daily budget is listed" ) ] )  # model-literal: asserts the INI-pinned ids
def test_a_blank_malformed_repeated_or_unlisted_budget_is_refused_naming_the_key( config, value, why ):
    config.set_config( BUDGET, value )
    with pytest.raises( chs.CodeHealthSettingError, match = BUDGET ) as caught: chs.daily_call_budget( config, "claude-opus-5-5" )  # model-literal: asserts the INI-pinned ids
    assert why in str( caught.value )


CAP = "external repo t duplicate check daily cap"


def test_a_repos_daily_cap_is_read_and_blank_or_absent_means_no_cap( config ):
    assert chs.duplicate_check_daily_cap( config, "none-such" ) is None
    assert chs.duplicate_check_daily_cap( config, "lupin" ) is None
    config.set_config( CAP, "  " )
    assert chs.duplicate_check_daily_cap( config, "t" ) is None
    config.set_config( CAP, " 800 " )
    assert chs.duplicate_check_daily_cap( config, "t" ) == 800


@pytest.mark.parametrize( "value", [ "0", "-1", "many", "8.5" ] )
def test_a_bad_daily_cap_is_refused_naming_the_key( config, value ):
    config.set_config( CAP, value )
    with pytest.raises( chs.CodeHealthSettingError, match = CAP ): chs.duplicate_check_daily_cap( config, "t" )


OPTIONAL = "external repo t optional number"


@pytest.mark.parametrize( "value, answer", [ ( None, None ), ( "", None ), ( "  ", None ), ( "1", 1 ), ( " 800 ", 800 ) ] )
def test_an_optional_positive_int_is_none_when_blank_or_absent_and_the_number_otherwise( config, value, answer ):
    if value is not None: config.set_config( OPTIONAL, value )
    assert chs.read_optional_positive_int( config, OPTIONAL ) == answer


@pytest.mark.parametrize( "value", [ "0", "-1", "many", "8.5" ] )
def test_a_bad_optional_positive_int_is_refused_naming_the_key( config, value ):
    config.set_config( OPTIONAL, value )
    with pytest.raises( chs.CodeHealthSettingError, match = OPTIONAL ): chs.read_optional_positive_int( config, OPTIONAL )


@pytest.mark.parametrize( "reader, kind", [ ( chs.duplicate_check_daily_cap, "duplicate check daily cap" ), ( chs.purpose_jobs_per_hour, "purpose jobs per hour" ) ] )
def test_each_optional_number_setting_reads_its_own_key_through_the_shared_reader( config, monkeypatch, reader, kind ):
    seen = []
    monkeypatch.setattr( chs, "read_optional_positive_int", lambda got_config, key: seen.append( ( got_config, key ) ) or 7 )
    assert reader( config, "t" ) == 7
    assert seen == [ ( config, f"external repo t {kind}" ) ]


def test_the_check_languages_default_to_python_and_script_and_follow_the_key( config ):
    assert chs.duplicate_check_languages( config, "none-such" ) == [ "py", "ts" ]
    assert chs.duplicate_check_languages( config, "lupin" ) == [ "py", "ts" ]
    put( config, chs.CHECK_LANGUAGES_KIND, " py , dart " )
    assert chs.duplicate_check_languages( config, "t" ) == [ "py", "dart" ]
    put( config, chs.CHECK_LANGUAGES_KIND, "py,script" )
    with pytest.raises( chs.CodeHealthSettingError, match = "external repo t duplicate check languages" ): chs.duplicate_check_languages( config, "t" )


@pytest.mark.parametrize( "value, answer", [ ( "", False ), ( "false", False ), ( "FALSE", False ), ( "true", True ), ( " True ", True ) ] )
def test_same_language_only_reads_true_and_false_and_blank_is_false( config, value, answer ):
    assert chs.duplicate_check_same_language_only( config, "none-such" ) is False
    put( config, chs.SAME_LANGUAGE_KIND, value )
    assert chs.duplicate_check_same_language_only( config, "t" ) is answer


def test_another_word_for_same_language_only_is_refused_naming_the_key( config ):
    put( config, chs.SAME_LANGUAGE_KIND, "yes" )
    with pytest.raises( chs.CodeHealthSettingError, match = "external repo t duplicate check same language only" ): chs.duplicate_check_same_language_only( config, "t" )


# ── which registered repo a checkout is ─────────────────────────────────────

def _origin_repo( tmp_path, folder, url ):
    """A git checkout in tmp_path/folder whose origin is url, or with no origin when url is None."""
    import subprocess
    root = tmp_path / folder
    subprocess.run( [ "git", "init", "-q", str( root ) ], check=True )
    if url is not None: subprocess.run( [ "git", "-C", str( root ), "remote", "add", "origin", url ], check=True )
    return root


@pytest.mark.parametrize( "url, name", [
    ( "git@github.com:deepily/lupin-mobile.git", "lupin-mobile" ),
    ( "https://github.com/deepily/lupin.git", "lupin" ),
    ( "https://example.com/team/plain/", "plain" ),
    ( "/srv/checkouts/lupin-mobile", "lupin-mobile" ),
] )
def test_origin_repo_name_reads_every_url_form( tmp_path, url, name ):
    assert chs.origin_repo_name( _origin_repo( tmp_path, "x", url ) ) == name


def test_origin_repo_name_is_none_without_an_origin_or_without_git( tmp_path, monkeypatch ):
    assert chs.origin_repo_name( _origin_repo( tmp_path, "bare", None ) ) is None
    def no_git( *a, **k ): raise FileNotFoundError( "git" )
    monkeypatch.setattr( chs, "run_git", no_git )
    assert chs.origin_repo_name( tmp_path ) is None


def test_checkout_repo_name_prefers_a_registered_folder_then_a_registered_origin( tmp_path ):
    renamed = _origin_repo( tmp_path, "elsewhere", "git@github.com:deepily/lupin-mobile.git" )
    assert chs.checkout_repo_name( renamed, { "lupin-mobile" } ) == "lupin-mobile", "a clone in a renamed folder"
    assert chs.checkout_repo_name( renamed, { "elsewhere", "lupin-mobile" } ) == "elsewhere", "a registered folder name wins"
    assert chs.checkout_repo_name( renamed, { "lupin" } ) == "elsewhere", "neither registered reads as the folder, as before"
