"""
The workbench copy's settings resolve from the shipped INI.

The copy is a Lupin checkout in a folder named lupin-workbench, so its settings key off that name. The
tree here is a throwaway git checkout of that name. Venue: :7999-eligible. No server and no network.
"""
import json
import pathlib
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import spec as sym_spec
from cosa.utils.notification_utils import is_known_project

NAME = "lupin-workbench"
ARGS = ( "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini "
         "config_block_id=Lupin:+Development" )


@pytest.fixture
def config( monkeypatch ):
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    return ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )


def checkout( tmp_path, name ):
    """A git checkout laid out as a Lupin tree."""
    root = tmp_path / name
    for folder in ( "src/cosa", "src/lupin_app", "src/lupin_cli", "src/lupin_mcp", "src/tests" ):
        ( root / folder ).mkdir( parents=True )
        ( root / folder / "__init__.py" ).write_text( "" )
    subprocess.run( [ "git", "init", "-q", str( root ) ], check=True )
    return root


def test_the_workbench_is_a_registered_repo_with_its_own_settings( tmp_path, config ):
    context = chs.repo_context( checkout( tmp_path, NAME ), config, environ={} )
    assert context[ "name" ] == NAME
    assert ( context[ "triage_owner" ], context[ "accountable_manager" ] ) == ( "Maria", "maria" )
    assert chs.repo_model_transport( config, NAME ) == "agy"
    assert chs.jev_token_limit( config, NAME ) == 1428571428
    assert chs.duplicate_check_ceiling( config, NAME ) == 800
    assert chs.merge_gates( config, NAME ) == []


def test_spec_for_reads_the_workbench_as_it_reads_lupin( tmp_path, config ):
    root  = checkout( tmp_path, NAME )
    spec  = sym_spec.spec_for( root, config )
    lupin = sym_spec.spec_for( root, config, name="lupin" )
    assert spec.name == NAME
    assert spec.py_roots == lupin.py_roots and spec.py_roots
    assert spec.module_base == lupin.module_base


def test_the_name_a_session_is_detected_by_is_a_known_project():
    assert is_known_project( NAME )


def test_the_shipped_roster_template_names_the_workbench_manager():
    text = ( pathlib.Path( cu.get_project_root() ) / "src" / "conf" / "fleet-roster.env.template" ).read_text()
    assert '\nCOSA_VOICE_MANAGERS__LUPIN_WORKBENCH="Maria"\n' in text


def test_the_workbench_jobs_ship_switched_off( config ):
    registry = json.loads( ( pathlib.Path( cu.get_project_root() ) / "src" / "conf" / "job-registry.json" ).read_text() )
    rows     = [ job for job in registry[ "jobs" ] if job.get( "repo" ) == NAME ]
    assert len( rows ) == 4                       # the sync job is not here: Rick turns it on, row 603954f4
    assert [ config.get( row[ "enabled_key" ] ) for row in rows ] == [ "false" ] * 4
