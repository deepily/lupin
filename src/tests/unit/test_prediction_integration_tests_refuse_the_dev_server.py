"""
The three prediction integration tests refuse a base url on the dev server, :7999.

Each file posts to the reset route with drop_table, which empties the decision rows. The proof imports
each file in a fresh interpreter with the variable set. A guard that was removed shows as a clean import
where a refusal belongs. The restart file takes its base url from the engine file.
"""

import os
import subprocess
import sys

import pytest

from tests.helpers.dev_server_guard import refuse_dev_server

FILES = [ "test_prediction_engine_e2e", "test_prediction_restart_e2e", "test_prediction_vote_steering_e2e" ]


def _import( name, base_url ):
    """Import one integration file in a fresh interpreter; return the finished process."""
    env = dict( os.environ, LUPIN_TEST_BASE_URL=base_url, PYTHONPATH=os.environ[ "LUPIN_ROOT" ] + "/src" )
    return subprocess.run( [ sys.executable, "-c", f"import tests.integration.{name}" ], env=env, capture_output=True, text=True, timeout=120 )


@pytest.mark.parametrize( "name", FILES )
def test_a_file_refuses_a_base_url_on_the_dev_server( name ):
    done = _import( name, "http://localhost:7999" )
    assert done.returncode != 0 and "dev server" in done.stderr, done.stderr[ -400: ]


@pytest.mark.parametrize( "name", FILES )
def test_the_same_file_imports_on_the_test_server_url( name ):
    done = _import( name, "http://localhost:8000" )
    assert done.returncode == 0, done.stderr[ -400: ]


@pytest.mark.parametrize( "url", [ "http://127.0.0.1:7999", "https://dev.example:7999/x" ] )
def test_any_host_on_port_7999_is_refused( url ):
    with pytest.raises( RuntimeError, match="7999" ):
        refuse_dev_server( url )


@pytest.mark.parametrize( "url", [ "http://localhost:8000", "http://localhost", "http://localhost:17999" ] )
def test_other_urls_pass_through_unchanged( url ):
    assert refuse_dev_server( url ) == url


TESTING_ENV = { "LUPIN_ENV" : "testing", "LUPIN_CONFIG_MGR_CLI_ARGS" : "config_path=/src/conf/lupin-app.ini config_block_id=Lupin:+Testing" }


@pytest.fixture
def container_marker( tmp_path ):
    """A file standing where the container runtime leaves its marker."""
    marker = tmp_path / ".dockerenv"
    marker.write_text( "" )
    return str( marker )


@pytest.mark.parametrize( "url", [ "http://localhost:7999", "http://127.0.0.1:7999" ] )
def test_the_test_containers_own_server_is_allowed( url, container_marker ):
    assert refuse_dev_server( url, environ=TESTING_ENV, container_marker=container_marker ) == url


def test_the_host_dev_server_is_refused_even_with_the_testing_environment( tmp_path ):
    with pytest.raises( RuntimeError, match="dev server" ):
        refuse_dev_server( "http://localhost:7999", environ=TESTING_ENV, container_marker=str( tmp_path / "absent" ) )


@pytest.mark.parametrize( "environ", [
    {},
    dict( TESTING_ENV, LUPIN_ENV="development" ),
    dict( TESTING_ENV, LUPIN_CONFIG_MGR_CLI_ARGS="config_block_id=Lupin:+Development" ),
    dict( TESTING_ENV, LUPIN_CONFIG_MGR_CLI_ARGS="config_block_id=Lupin:+Testing+Copy" ),
    { "LUPIN_ENV" : "testing" },
] )
def test_a_container_that_is_not_the_test_server_is_refused( environ, container_marker ):
    with pytest.raises( RuntimeError, match="dev server" ):
        refuse_dev_server( "http://localhost:7999", environ=environ, container_marker=container_marker )


@pytest.mark.parametrize( "url", [ "http://lupin-rest-dev:7999", "http://host.docker.internal:7999" ] )
def test_another_machine_on_port_7999_is_refused_from_the_test_container( url, container_marker ):
    with pytest.raises( RuntimeError, match="dev server" ):
        refuse_dev_server( url, environ=TESTING_ENV, container_marker=container_marker )


def test_a_file_on_the_host_refuses_port_7999_whatever_its_environment_says( monkeypatch ):
    for key, value in TESTING_ENV.items(): monkeypatch.setenv( key, value )
    done = _import( "test_prediction_engine_e2e", "http://localhost:7999" )
    assert done.returncode != 0 and "dev server" in done.stderr, done.stderr[ -400: ]
