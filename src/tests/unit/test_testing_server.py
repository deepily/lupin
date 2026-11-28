"""in_testing_server needs the container marker and both testing settings."""
import pytest

from cosa.utils.testing_server import in_testing_server

TESTING = { "LUPIN_ENV": "testing", "LUPIN_CONFIG_MGR_CLI_ARGS": "config_path=/x.ini config_block_id=Lupin:+Testing" }


@pytest.fixture
def marker( tmp_path ):
    path = tmp_path / ".dockerenv"
    path.write_text( "" )
    return str( path )


def test_the_testing_container_is_recognised( marker ):
    assert in_testing_server( TESTING, marker ) is True


def test_a_host_shell_with_both_settings_is_still_a_host( tmp_path ):
    assert in_testing_server( TESTING, str( tmp_path / "absent" ) ) is False


@pytest.mark.parametrize( "environ", [
    { },
    { "LUPIN_ENV": "testing" },
    { "LUPIN_CONFIG_MGR_CLI_ARGS": "config_block_id=Lupin:+Testing" },
    { "LUPIN_ENV": "development", "LUPIN_CONFIG_MGR_CLI_ARGS": "config_block_id=Lupin:+Testing" },
    { "LUPIN_ENV": "testing", "LUPIN_CONFIG_MGR_CLI_ARGS": "config_block_id=Lupin:+Development" },
    { "LUPIN_ENV": "testing", "LUPIN_CONFIG_MGR_CLI_ARGS": "config_block_id=Lupin:+Testing+Copy" },
] )
def test_a_container_that_lacks_either_setting_is_not_the_testing_server( marker, environ ):
    assert in_testing_server( environ, marker ) is False


def test_the_defaults_read_this_processes_own_environment( monkeypatch, marker ):
    for name, value in TESTING.items(): monkeypatch.setenv( name, value )

    assert in_testing_server( container_marker=marker ) is True
