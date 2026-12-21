"""
The five symbol-index keys for unified-headless-wrapper, read from the committed INI.

Venue: :7999-eligible. Nothing is written outside the test's temporary folder.
"""
import re

import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import py_index
from cosa.repo.symindex import spec as sp

ARGS   = ( "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini "
           "config_block_id=Lupin:+Development" )
REPO   = "unified-headless-wrapper"
VALUES = [
    ( chs.LANGUAGES_KIND,   "py" ),
    ( chs.SOURCE_DIRS_KIND, "src/uhw_kernel,src/uhw_trust_gate" ),
    ( chs.TEST_DIRS_KIND,   "src/uhw_kernel/tests,src/uhw_trust_gate/tests" ),
    ( chs.EXCLUDE_KIND,     "tests" ),
    ( chs.MODULE_BASE_KIND, "src" ),
]
PLAN   = "/src/rnd/v0.2.6/2026.12.17-process-explainer-to-video/2026.12.17-implementation-plan.md"


@pytest.fixture
def config( monkeypatch ):
    """The real manager over the real INI; a fresh singleton before and after."""
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    yield mgr
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


def read( path ):
    with open( cu.get_project_root() + path, encoding="utf-8" ) as handle: return handle.read()


def write( root, rel, text='def f():\n    """Doc."""\n' ):
    path = root / rel
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( text, encoding="utf-8" )


def design_repo( base ):
    """A tree shaped like the design repo, with code the index must not read."""
    root = base / REPO
    for rel in ( "src/uhw_kernel/__init__.py", "src/uhw_kernel/admission.py", "src/uhw_kernel/sub/ledger.py",
                 "src/uhw_trust_gate/__init__.py", "src/uhw_trust_gate/gate.py",
                 "src/uhw_kernel/tests/test_admission.py", "src/uhw_trust_gate/tests/test_gate.py",
                 "src/scripts/helper.py", "src/lupin_headless.py" ):
        write( root, rel )
    return root


@pytest.mark.parametrize( "kind, value", VALUES )
def test_the_committed_ini_holds_the_design_repo_value( config, kind, value ):
    assert chs.read_text( config, chs.repo_key( REPO, kind ) ) == value


def test_the_ini_and_its_splainer_each_hold_exactly_the_five_keys():
    """Counted from the text of both files, so a sixth key or a missing twin turns this red."""
    expected = sorted( chs.repo_key( REPO, kind ) for kind, _ in VALUES )
    for path in ( "/src/conf/lupin-app.ini", "/src/conf/lupin-app-splainer.ini" ):
        found = re.findall( rf"^(external repo {re.escape( REPO )} index [a-z ]+?)\s*=", read( path ), re.MULTILINE )
        assert sorted( found ) == expected, path


def test_the_splainer_text_names_the_repo_and_is_not_blank():
    text = read( "/src/conf/lupin-app-splainer.ini" )
    for kind, _ in VALUES:
        line = re.search( rf"^{re.escape( chs.repo_key( REPO, kind ) )}\s*=\s*(.*)$", text, re.MULTILINE ).group( 1 )
        assert REPO in line and len( line ) > 40


def test_the_index_builds_over_the_two_folders_and_nothing_else( tmp_path, config ):
    root  = design_repo( tmp_path )
    spec  = sp.spec_for( root, config, REPO )
    here  = root.resolve()
    files = [ p.relative_to( here ).as_posix() for p in sp.all_files( spec ) ]
    assert spec.py_roots == ( here / "src/uhw_kernel", here / "src/uhw_trust_gate" )
    assert spec.js_roots == spec.dart_roots == ()
    assert files == [ "src/uhw_kernel/__init__.py", "src/uhw_kernel/admission.py", "src/uhw_kernel/sub/ledger.py",
                      "src/uhw_trust_gate/__init__.py", "src/uhw_trust_gate/gate.py" ]


def test_the_module_names_start_at_the_package_not_at_src( tmp_path, config ):
    root = design_repo( tmp_path )
    spec = sp.spec_for( root, config, REPO )
    names = { py_index.module_name( spec, p ) for p in sp.all_files( spec ) }
    assert names == { "uhw_kernel", "uhw_kernel.admission", "uhw_kernel.sub.ledger", "uhw_trust_gate", "uhw_trust_gate.gate" }
    found = [ s for p in sp.all_files( spec ) for s in py_index.extract_python( spec, p ) if s[ "module" ] == "uhw_trust_gate.gate" ]
    assert [ s[ "name" ] for s in found ] == [ "f" ]


def test_the_tests_index_reads_the_two_test_folders( tmp_path, config ):
    root  = design_repo( tmp_path )
    spec  = sp.tests_spec( root, config, REPO )
    here  = root.resolve()
    files = [ p.relative_to( here ).as_posix() for p in sp.all_files( spec ) ]
    assert files == [ "src/uhw_kernel/tests/test_admission.py", "src/uhw_trust_gate/tests/test_gate.py" ]


def test_a_missing_trust_gate_folder_is_refused_naming_the_key( tmp_path, config ):
    root = design_repo( tmp_path )
    for p in ( root / "src/uhw_trust_gate" ).rglob( "*.py" ): p.unlink()
    for p in sorted( ( root / "src/uhw_trust_gate" ).rglob( "*" ), reverse=True ): p.rmdir()
    ( root / "src/uhw_trust_gate" ).rmdir()
    with pytest.raises( chs.CodeHealthSettingError, match=f"external repo {REPO} index source dirs" ):
        sp.spec_for( root, config, REPO )


def test_the_plan_records_the_remeasured_file_count():
    """The count is the one measured on 21 December 2026 on the design repo."""
    text = read( PLAN )
    assert "Re-measured on 21 December 2026" in text
    assert re.search( r"read 113 code files \(98 kernel, 15 trust gate\)", text )
