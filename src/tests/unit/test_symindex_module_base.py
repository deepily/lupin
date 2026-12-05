"""Unit tests for the per-repo `index module base` key: the spec and its module names."""
import pytest

from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import py_index
from cosa.repo.symindex import spec as sp
from tests.unit.symindex_helpers import make_lupin_repo, make_repo

ARGS    = ( "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini "
            "config_block_id=Lupin:+Development" )
BUILDER = "unified-headless-wrapper-builder"


@pytest.fixture
def config( monkeypatch ):
    """The real manager over the real INI; a fresh singleton before and after."""
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    yield mgr
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


def put( config, kind, value, name="t" ):
    config.set_config( chs.repo_key( name, kind ), value )


def kernel_tree( base ):
    """A tree shaped like the kernel builder's clone, with its one package under src/."""
    root = base / BUILDER
    ( root / "src" / "uhw_kernel" / "tests" ).mkdir( parents=True )
    ( root / "src" / "uhw_kernel" / "__init__.py" ).write_text( '"""Kernel."""\n', encoding="utf-8" )
    ( root / "src" / "uhw_kernel" / "admission.py" ).write_text( 'def admit():\n    """Admit a request."""\n', encoding="utf-8" )
    return root


def test_the_builder_settings_without_a_module_base_reproduce_todays_refusal( tmp_path, config ):
    """The settings of commit 93db7a72d, before this key: the index refuses to build."""
    root = kernel_tree( tmp_path )
    put( config, chs.MODULE_BASE_KIND, "", name=BUILDER )
    with pytest.raises( chs.CodeHealthSettingError, match=f"external repo {BUILDER} index source dirs: every Python dir is under src/" ):
        sp.spec_for( root, config, BUILDER )


def test_the_builder_settings_as_committed_give_the_kernels_own_import_names( tmp_path, config ):
    root = kernel_tree( tmp_path )
    assert chs.index_module_base( config, BUILDER ) == "src"
    spec = sp.spec_for( root, config, BUILDER )
    assert spec.module_base == root.resolve() / "src"
    assert py_index.module_name( spec, spec.module_base / "uhw_kernel" / "admission.py" ) == "uhw_kernel.admission"
    assert sp.tests_spec( root, config, BUILDER ).module_base == root.resolve() / "src"


def test_lupins_and_the_mobile_apps_specs_are_unchanged( tmp_path, config ):
    """The control: both ship the key blank, so their module bases are what detection gives."""
    assert chs.index_module_base( config, "lupin" ) is None and chs.index_module_base( config, "lupin-mobile" ) is None
    lupin = make_lupin_repo( tmp_path )
    assert sp.spec_for( lupin, config, "lupin" ).module_base == sp.detected_spec( lupin ).module_base == lupin.resolve() / "src"
    assert sp.tests_spec( lupin, config, "lupin" ).module_base == lupin.resolve() / "src"
    mobile = tmp_path / "lupin-mobile"
    for rel in ( "lib", "tool", "src/scripts" ): ( mobile / rel ).mkdir( parents=True )
    assert sp.spec_for( mobile, config, "lupin-mobile" ).module_base == mobile.resolve()


def test_a_module_base_that_is_not_a_directory_is_refused_naming_the_key_unless_missing_is_allowed( tmp_path, config ):
    root = make_repo( tmp_path )
    put( config, chs.MODULE_BASE_KIND, "nowhere" )
    with pytest.raises( chs.CodeHealthSettingError, match="external repo t index module base: 'nowhere' is not a directory" ):
        sp.spec_for( root, config, "t" )
    with pytest.raises( chs.CodeHealthSettingError, match="external repo t index module base: 'nowhere'" ):
        sp.tests_spec( root, config, "t" )
    put( config, chs.LANGUAGES_KIND, "ts" )
    detected = sp.detected_spec( root )
    spec     = sp.override_spec( detected, chs.repo_settings( config, "t" ), "t", missing_ok=True )
    assert spec.module_base == detected.root / "nowhere" and spec.py_roots == ()


def test_a_python_dir_outside_the_module_base_is_refused_naming_the_key( tmp_path, config ):
    root = make_repo( tmp_path )
    ( root / "src" ).mkdir()
    put( config, chs.SOURCE_DIRS_KIND, "pkg" )
    put( config, chs.MODULE_BASE_KIND, "src" )
    with pytest.raises( chs.CodeHealthSettingError, match="external repo t index module base: .*pkg lies outside the module base" ):
        sp.spec_for( root, config, "t" )


def test_a_test_dir_outside_the_module_base_is_refused_naming_the_key( tmp_path, config ):
    """The tests index checks its dirs against a set base, as Rachel's review asked."""
    root = kernel_tree( tmp_path )
    ( root / "tests" ).mkdir()
    put( config, chs.TEST_DIRS_KIND, "", name=BUILDER )
    with pytest.raises( chs.CodeHealthSettingError, match=f"external repo {BUILDER} index module base: .*tests lies outside the module base" ):
        sp.tests_spec( root, config, BUILDER )
    put( config, chs.TEST_DIRS_KIND, "src/uhw_kernel/tests", name=BUILDER )
    assert sp.tests_spec( root, config, BUILDER ).py_roots == ( root.resolve() / "src" / "uhw_kernel" / "tests", )


def test_the_builder_settings_as_committed_find_the_kernels_tests_folder( tmp_path, config ):
    """Detection looks only at the root, so the committed `index test dirs` names the folder."""
    root = kernel_tree( tmp_path )
    assert chs.relative_paths( config, BUILDER, chs.TEST_DIRS_KIND ) == [ "src/uhw_kernel/tests" ]
    assert sp.tests_spec( root, config, BUILDER ).py_roots == ( root.resolve() / "src" / "uhw_kernel" / "tests", )
    put( config, chs.TEST_DIRS_KIND, "", name=BUILDER )
    assert sp.tests_spec( root, config, BUILDER ).py_roots == ( ), "blank finds no folder, as Rachel's review observed"


def test_an_absolute_module_base_is_refused_by_the_reader( config ):
    put( config, chs.MODULE_BASE_KIND, "/src" )
    with pytest.raises( chs.CodeHealthSettingError, match="external repo t index module base" ):
        chs.index_module_base( config, "t" )


def test_off_disk_the_settings_are_checked_as_paths_without_looking_for_them( tmp_path, config ):
    """A checkout on another host: nothing is looked for, but the layout is still judged."""
    away     = sp.detected_spec( tmp_path / "vm" / BUILDER )
    settings = chs.repo_settings( config, BUILDER )
    spec     = sp.override_spec( away, settings, BUILDER, on_disk=False )
    assert spec.module_base == away.root / "src" and spec.py_roots == ( away.root / "src" / "uhw_kernel", )
    with pytest.raises( chs.CodeHealthSettingError, match="every Python dir is under src/" ):
        sp.override_spec( away, dict( settings, index_module_base=None ), BUILDER, on_disk=False )
