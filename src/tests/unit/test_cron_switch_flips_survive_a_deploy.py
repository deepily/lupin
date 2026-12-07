"""
A flip on a server's own panel survives a deploy and edits no shared section.

The deploy replaces the server's configuration file with git's, then runs the module's `reapply` command.
These tests do the same over a small file: flip, put the shipped text back, run the real command.
"""
import io
import os
import pathlib
import subprocess
import sys

import pytest

import cosa.rest.cron_job_switches as sw
import cosa.utils.util as cu
from lupin_mcp import fleet_cap_ini_io as ini_io

SRC       = pathlib.Path( cu.get_project_root() ) / "src"
JOB       = "vector-refresh-lupin"                      # any real registry job: the command reads the real registry
OTHER     = "wiki-librarian-lupin"
KEY       = f"cron job {JOB} enabled"
DEV, VM   = "Lupin:+Development", "Lupin:+Testing-GCS"
SHIPPED   = f"""[default]

[Lupin: Baseline]
switch flips stay in server section = false
{KEY} = true
cron job {OTHER} enabled = true

[Lupin: Development]
inherits = Lupin: Baseline

[Lupin: Testing-GCS]
inherits = Lupin: Development
switch flips stay in server section = true
cron job {OTHER} enabled = false

# a comment that belongs to the next section
[Lupin: Production]
inherits = Lupin: Baseline
"""


def block( name ):
    """Ensures: returns the configuration arguments naming a block."""
    return f"config_path=/x splainer_path=/y config_block_id={name}"


@pytest.fixture
def server( tmp_path, monkeypatch ):
    """Ensures: returns the configuration file of a server that reads the test VM's block."""
    path = tmp_path / "lupin-app.ini"
    path.write_text( SHIPPED, encoding="utf-8" )
    monkeypatch.setenv( sw.INI_OVERRIDE_ENV, str( path ) )
    monkeypatch.setenv( "LUPIN_CONFIG_LOCK_DIR", str( tmp_path / "lock" ) )
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", block( VM ) )
    return path


def sections( path ):
    """Ensures: returns { section name: its setting lines }."""
    found, name = {}, None
    for line in path.read_text( encoding="utf-8" ).split( "\n" ):
        if line.startswith( "[" ): name = line[ 1:-1 ]; found[ name ] = []
        elif "=" in line and not line.startswith( "#" ): found[ name ].append( " ".join( line.split() ) )
    return found


def deploy( path ):
    """Ensures: restores git's text, runs the deploy's command and returns its output."""
    path.write_text( SHIPPED, encoding="utf-8" )
    env = { **os.environ, "PYTHONPATH": str( SRC ), "LUPIN_ROOT": str( SRC.parent ) }
    done = subprocess.run( [ sys.executable, "-m", "cosa.rest.cron_job_switches", "reapply" ], env=env, capture_output=True, text=True, timeout=120 )
    assert done.returncode == 0, done.stdout + done.stderr[ -800: ]
    return done.stdout


def test_a_flip_of_a_job_with_no_line_here_adds_one_and_leaves_the_shared_section( server ):
    sw.write_switch( JOB, False, "rick" )
    got = sections( server )
    assert f"{KEY} = true" in got[ "Lupin: Baseline" ]
    assert got[ "Lupin: Testing-GCS" ][ -1 ] == f"{KEY} = false"
    assert sw.read_enabled( JOB ) is False and sw.read_attribution()[ JOB ][ "section" ] == "Lupin: Testing-GCS"
    assert server.read_text().index( f"{KEY} = false" ) < server.read_text().index( "# a comment" )


def test_a_flip_survives_a_deploy_and_is_listed( server ):
    sw.write_switch( JOB, False, "rick" )
    sw.write_switch( OTHER, True, "rick" )
    said = deploy( server )
    assert sw.read_enabled( JOB ) is False and sw.read_enabled( OTHER ) is True
    assert f"re-applied {JOB}: off in [Lupin: Testing-GCS]" in said and f"re-applied {OTHER}: on" in said
    assert "WARNING" not in said and f"{KEY} = true" in sections( server )[ "Lupin: Baseline" ]
    assert "re-applied" in deploy( server ), "the record must still hold the flips for the next deploy"


def test_a_flip_back_to_the_shipped_value_is_kept_and_not_rewritten( server ):
    sw.write_switch( JOB, False, "rick" )
    sw.write_switch( JOB, True, "rick" )
    assert sw.read_attribution()[ JOB ][ "base" ] is True
    assert f"kept {JOB}: on" in deploy( server )
    assert server.read_text() == SHIPPED


def test_a_deploy_that_changed_the_value_is_overridden_with_a_warning( server ):
    sw.write_switch( JOB, False, "rick" )
    sw.write_switch( JOB, True, "rick" )                                    # flipped on while the shipped value was on
    server.write_text( SHIPPED.replace( f"{KEY} = true", f"{KEY} = false" ), encoding="utf-8" )     # git then turned it off
    said = sw.reapply_flips( { JOB } )
    assert said[ 0 ].startswith( f"WARNING re-applied {JOB}: on" ) and "overrides the deployed value off" in said[ 0 ]
    assert sw.read_enabled( JOB ) is True


def test_a_record_from_before_the_base_was_kept_warns( server ):
    server.with_name( server.name + ".cron-state.json" ).write_text( f'{{"{JOB}": {{"on": false}}}}', encoding="utf-8" )
    assert sw.reapply_flips( { JOB } )[ 0 ].startswith( "WARNING re-applied" )


def test_unknown_jobs_are_skipped_and_an_empty_record_says_so( server ):
    assert sw.reapply_flips( { JOB } ) == [ "nothing to re-apply: no flips are recorded" ]
    server.with_name( server.name + ".cron-state.json" ).write_text( '{"gone": {"on": true}}', encoding="utf-8" )
    assert sw.reapply_flips( { JOB } ) == [ "skipped gone: no such job or no readable switch" ]


def test_a_server_without_its_own_section_writes_the_line_it_reads_and_reapplies_nothing( server, monkeypatch ):
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", block( DEV ) )
    sw.write_switch( JOB, False, "rick" )
    assert f"{KEY} = false" in sections( server )[ "Lupin: Baseline" ] and "base" not in sw.read_attribution()[ JOB ]
    assert sw.reapply_flips( { JOB } )[ 0 ].startswith( "nothing to re-apply: `switch flips stay in server section` is not true" )


def test_a_section_that_defines_a_switch_twice_is_not_written( server ):
    doubled = SHIPPED.replace( f"cron job {OTHER} enabled = false", f"{KEY} = true\n{KEY} = true" )
    server.write_text( doubled, encoding="utf-8" )
    server.with_name( server.name + ".cron-state.json" ).write_text( f'{{"{JOB}": {{"on": false}}}}', encoding="utf-8" )
    assert sw.reapply_flips( { JOB } ) == [ f"skipped {JOB}: no such job or no readable switch" ]
    with pytest.raises( ini_io.KeyDefinedTwice ):
        ini_io.write_bool_in_section( str( server ), KEY, "Lupin: Testing-GCS", False )
    assert server.read_text() == doubled


def test_the_command_prints_one_line_per_recorded_flip( server ):
    sw.write_switch( JOB, False, "rick" )
    out = io.StringIO()
    assert sw.main( [ "reapply" ], out=out ) == 0
    assert out.getvalue() == f"switch flips: kept {JOB}: off, the file already says so\n"


def test_the_command_reports_a_failure_and_exits_1( server, monkeypatch ):
    def refuse( jobs ): raise OSError( "read-only file system" )
    monkeypatch.setattr( sw, "reapply_flips", refuse )
    out = io.StringIO()
    assert sw.main( [ "reapply" ], out=out ) == 1 and "FAILED, read-only file system" in out.getvalue()


def test_a_section_the_file_lacks_is_refused( server ):
    with pytest.raises( ini_io.KeyNotFound ):
        ini_io.write_bool_in_section( str( server ), KEY, "Lupin: Nowhere", False )
    assert server.read_text() == SHIPPED


def test_an_added_line_in_a_section_with_no_settings_follows_its_header( tmp_path, monkeypatch ):
    monkeypatch.setenv( "LUPIN_CONFIG_LOCK_DIR", str( tmp_path ) )
    path = tmp_path / "a.ini"
    path.write_text( "[One]\n\n[Two]\n", encoding="utf-8" )
    ini_io.write_bool_in_section( str( path ), KEY, "One", True )
    assert path.read_text().split( "\n" )[ :2 ] == [ "[One]", f"{KEY} = true" ]


def test_the_shipped_settings_keep_flips_for_the_test_vm_only( monkeypatch ):
    ini = str( SRC / "conf/lupin-app.ini" )
    expected = { "Lupin:+Testing-GCS": "true", "Lupin:+Development": "false", "Lupin:+Testing": "false", "Lupin:+Production": "false" }
    for name, value in expected.items():
        monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", block( name ) )
        assert ini_io.read_value_from_disk( ini, sw.OWN_SECTION_KEY ) == value, name


def test_the_deploy_runs_the_command_in_the_servers_container_after_the_restart():
    deploy_text = ( SRC / "scripts/lupin-vm.sh" ).read_text( encoding="utf-8" )
    line = "sudo docker exec -w /var/lupin -e PYTHONPATH=/var/lupin/src $REST_CONTAINER python -m cosa.rest.cron_job_switches reapply ||"
    assert deploy_text.count( line ) == 1
    assert deploy_text.index( "== [3/3] verify ==" ) < deploy_text.index( line )


def test_a_job_the_registry_dropped_is_skipped_even_when_its_line_remains( server ):
    server.with_name( server.name + ".cron-state.json" ).write_text( f'{{"{JOB}": {{"on": false}}}}', encoding="utf-8" )
    assert sw.reapply_flips( { OTHER } ) == [ f"skipped {JOB}: no such job or no readable switch" ]
    assert server.read_text() == SHIPPED


def test_once_git_agrees_with_a_flip_a_later_change_in_git_is_warned_about( server ):
    shipped_off = SHIPPED.replace( f"{KEY} = true", f"{KEY} = false" )
    server.write_text( shipped_off, encoding="utf-8" )
    sw.write_switch( JOB, True, "rick" )
    server.write_text( shipped_off, encoding="utf-8" )
    assert sw.reapply_flips( { JOB } )[ 0 ].startswith( f"re-applied {JOB}: on" )       # deploy 1: git still says off
    server.write_text( SHIPPED, encoding="utf-8" )
    assert sw.reapply_flips( { JOB } )[ 0 ].startswith( f"kept {JOB}: on" )             # deploy 2: git now says on
    server.write_text( shipped_off, encoding="utf-8" )
    said = sw.reapply_flips( { JOB } )                                                  # deploy 3: git says off again
    assert said[ 0 ].startswith( f"WARNING re-applied {JOB}: on" ) and "overrides the deployed value off" in said[ 0 ]
    entry = sw.read_attribution()[ JOB ]
    assert entry[ "on" ] is True and entry[ "by" ] == "rick", "agreeing with git must not rewrite who flipped it"


def test_a_flip_already_marked_as_agreeing_leaves_the_record_file_alone( server ):
    sw.write_switch( JOB, True, "rick" )
    record = server.with_name( server.name + ".cron-state.json" )
    before = record.stat().st_ino
    assert sw.reapply_flips( { JOB } )[ 0 ].startswith( f"kept {JOB}: on" )
    assert record.stat().st_ino == before, "an atomic rewrite would have replaced the file"
