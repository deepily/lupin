"""
The code-health offboarding command, run against what the real onboarding wrote.

Each test starts from the scratch Lupin checkout and repo `demo` of test_code_health_onboard. The main assertion is a
round trip: the four Lupin files are byte for byte what they were before the repo was onboarded.

Venue: :7999-eligible. No server, no network, every write under tmp_path.
"""
import io
import json
import os
import subprocess

import pytest

from cosa.rest import job_registry
from lupin_mcp import code_health_offboard as off
from lupin_mcp import code_health_onboard as ob
from lupin_mcp import fleet_cap_ini_io as ini_io
from tests.unit.test_code_health_onboard import ARGS, _onboard, _snapshot, world   # noqa: F401  (world is a fixture)


def _off( lupin, *argv, run=None ):
    out = io.StringIO()
    rc  = off.main( [ "demo", *argv ], root=str( lupin ), run=run, out=out )
    return rc, out.getvalue()


def _hooks( demo ):
    return [ name for name in ( "pre-commit", "pre-push" ) if os.path.lexists( demo / ".git" / "hooks" / name ) ]


@pytest.fixture
def onboarded( world ):   # noqa: F811
    """The scratch world with `demo` onboarded; returns its paths and the files as they were."""
    lupin, demo = world
    before = _snapshot( lupin )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--hooks" ] )
    assert rc == ob.EXIT_OK, out
    assert _snapshot( lupin ) != before and _hooks( demo ) == [ "pre-commit", "pre-push" ]
    return lupin, demo, before


def test_onboard_then_offboard_leaves_the_four_lupin_files_as_they_were( onboarded ):
    lupin, demo, before = onboarded
    rc, out = _off( lupin )
    assert rc == ob.EXIT_OK, out
    after = _snapshot( lupin )
    assert [ rel for rel in before if before[ rel ] != after[ rel ] ] == []
    assert _hooks( demo ) == []


def test_offboard_keeps_the_data_and_names_what_a_person_still_does( onboarded ):
    lupin, demo, _ = onboarded
    data = demo.parent.parent / "projects-data" / "demo"
    ledger = sorted( data.rglob( "*" ) )
    assert ledger
    ( lupin / off.HAND_EDITED[ 0 ] ).write_text( "a: /mnt/x/demo\nb: /mnt/x/demo-builder\nc: /mnt/x/demo/reuse-review\n" )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_OK, out
    assert sorted( data.rglob( "*" ) ) == ledger and f"kept: {data} holds the spend ledger" in out
    assert f"{off.HAND_EDITED[ 0 ]}:1 still names demo" in out and f"{off.HAND_EDITED[ 0 ]}:3 still names demo" in out
    assert f"{off.HAND_EDITED[ 0 ]}:2" not in out
    assert "delete the cron lines ending in # " in out and "-demo" in out.split( "delete the cron lines" )[ 1 ]
    assert "kept: the doc viewer entry" not in out and "ACTION" not in out


def test_a_second_offboard_is_refused_and_writes_nothing( onboarded ):
    lupin, _, _ = onboarded
    assert _off( lupin )[ 0 ] == ob.EXIT_OK
    before = _snapshot( lupin )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_REFUSED and "nothing to remove" in out and _snapshot( lupin ) == before


def test_a_dry_run_writes_nothing_and_removes_no_hook( onboarded ):
    lupin, demo, _ = onboarded
    before = _snapshot( lupin )
    rc, out = _off( lupin, "--dry-run" )
    assert rc == ob.EXIT_OK and "would be removed" in out and "compose edited" in out and "nothing was written" in out
    assert _snapshot( lupin ) == before and _hooks( demo ) == [ "pre-commit", "pre-push" ]
    rc, out = _off( lupin, "--dry-run", "--part", "host" )
    assert "INI lines" not in out and "would be removed" in out
    rc, out = _off( lupin, "--dry-run", "--part", "settings" )
    assert "INI lines" in out and "hooks of" not in out
    rc, out = _off( lupin, "--dry-run", "--checkout", str( demo.parent / "gone" ) )
    assert "skipped, the checkout is not here" in out


def test_the_two_parts_each_do_their_own_half( onboarded ):
    lupin, demo, before = onboarded
    written = _snapshot( lupin )
    rc, out = _off( lupin, "--part", "host" )
    assert rc == ob.EXIT_OK, out
    assert _hooks( demo ) == [] and _snapshot( lupin ) == written and "next:" not in out
    rc, out = _off( lupin, "--part", "settings" )
    assert rc == ob.EXIT_OK, out
    assert _snapshot( lupin ) == before and "removed" in out


def test_part_host_refuses_a_checkout_that_is_not_here_and_part_all_skips_its_hooks( onboarded ):
    lupin, demo, before = onboarded
    gone = str( demo.parent / "gone" )
    rc, out = _off( lupin, "--part", "host", "--checkout", gone )
    assert rc == ob.EXIT_REFUSED and f"{gone} is not a folder" in out
    rc, out = _off( lupin, "--checkout", gone )
    assert rc == ob.EXIT_OK and f"skipped: git hooks, because {gone}" in out and "kept: " not in out
    assert _snapshot( lupin ) == before and _hooks( demo ) == [ "pre-commit", "pre-push" ]


def test_a_doc_viewer_entry_the_onboarding_did_not_write_stays( world ):   # noqa: F811
    lupin, demo = world
    ini, splainer = str( lupin / ob.INI_REL ), str( lupin / ob.SPLAINER_REL )
    repos = ini_io.read_value_from_disk( ini, ob.REPOS_KEY )
    ini_io.write_text_to_disk( ini, ob.REPOS_KEY, f"{repos}, demo" )
    for path, text in ( ( ini, "/var/external-projects/demo" ), ( splainer, "Hand written." ) ):
        ini_io.write_text_to_disk( path, "external repo demo path", text, insert_after="external repo lupin-mobile path" )
    before = _snapshot( lupin )
    assert _onboard( lupin, list( ARGS ) + [ "--hooks" ] )[ 0 ] == ob.EXIT_OK
    rc, out = _off( lupin )
    assert rc == ob.EXIT_OK and "kept: the doc viewer entry of demo" in out, out
    assert ini_io.read_value_from_disk( ini, "external repo demo path" ) == "/var/external-projects/demo"
    assert "demo" in ini_io.read_value_from_disk( ini, ob.REPOS_KEY )
    assert ini_io.read_value_from_disk( ini, "external repo demo jev token limit" ) is None
    assert _snapshot( lupin )[ job_registry.REGISTRY_FILE ] == before[ job_registry.REGISTRY_FILE ]


def test_a_half_removed_repo_with_no_rows_is_still_finished( onboarded ):
    lupin, demo, before = onboarded
    ( lupin / job_registry.REGISTRY_FILE ).write_bytes( before[ job_registry.REGISTRY_FILE ] )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_OK, out
    after = _snapshot( lupin )
    assert [ rel for rel in before if before[ rel ] != after[ rel ] ] == []
    assert "delete the cron lines" not in out and "registry rows removed" not in out
    assert _hooks( demo ) == [], "the checkout is found beside Lupin when no row names it"


def test_a_registry_the_generator_refuses_is_put_back( onboarded, monkeypatch ):
    lupin, _, _ = onboarded
    registry = ( lupin / job_registry.REGISTRY_FILE ).read_bytes()
    def refuse( _ ): raise ValueError( "bad registry" )
    monkeypatch.setattr( off.cron_generate, "managed_jobs", refuse )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_PARTIAL and "STOPPED PARTWAY: ValueError: bad registry" in out
    assert ( lupin / job_registry.REGISTRY_FILE ).read_bytes() == registry


def test_a_hook_the_installer_leaves_is_named_for_a_person( onboarded ):
    lupin, demo, _ = onboarded
    hook = demo / ".git" / "hooks" / "pre-commit"
    hook.unlink()
    hook.write_text( "#!/bin/sh\n" )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_OK and "pre-commit: LEFT ALONE" in out and "ACTION: look at the hooks of demo" in out
    assert _hooks( demo ) == [ "pre-commit" ]


def test_an_installer_that_cannot_run_stops_partway_with_the_settings_untouched( onboarded ):
    lupin, _, _ = onboarded
    written = _snapshot( lupin )
    rc, out = _off( lupin, run=lambda argv: subprocess.CompletedProcess( argv, 2, "", "installer broke" ) )
    assert rc == ob.EXIT_PARTIAL and "installer broke" in out and _snapshot( lupin ) == written


@pytest.mark.parametrize( "name", [ "lupin", "lupin-mobile", "Bad Name" ] )
def test_the_template_lupin_and_a_bad_name_are_refused( world, name ):   # noqa: F811
    lupin, _ = world
    before, out = _snapshot( lupin ), io.StringIO()
    assert off.main( [ name ], root=str( lupin ), out=out ) == ob.EXIT_REFUSED
    assert "not a repo name" in out.getvalue() and _snapshot( lupin ) == before


@pytest.mark.parametrize( "name", [ "projects-data", "projects", "mnt", "tmp" ] )
def test_a_folder_on_the_way_to_the_data_is_refused_as_a_repo_name( onboarded, name ):
    lupin, _, _ = onboarded
    before, out = _snapshot( lupin ), io.StringIO()
    assert off.main( [ name ], root=str( lupin ), out=out ) == ob.EXIT_REFUSED, out.getvalue()
    assert "nothing to remove" in out.getvalue() and _snapshot( lupin ) == before


def test_main_defaults_to_the_project_root_and_the_process_stream( world, monkeypatch, capsys ):   # noqa: F811
    lupin, _ = world
    monkeypatch.setattr( "cosa.utils.util.get_project_root", lambda: str( lupin ) )
    assert off.main( [ "demo" ] ) == ob.EXIT_REFUSED
    assert "nothing to remove" in capsys.readouterr().out


def test_compose_remove_keeps_the_other_roots_in_order():
    text = ( "      - /d/a/reuse-review:/d/a/reuse-review:ro\n      - /d/demo/reuse-review:/d/demo/reuse-review:ro\n"
             f"      {ob.EXTRA_ROOTS}: /d/{ob.TEMPLATE}/reuse-review:/d/demo/reuse-review:/d/demo-x/reuse-review\n" )
    assert off.compose_remove( text, "demo" ) == ( "      - /d/a/reuse-review:/d/a/reuse-review:ro\n"
             f"      {ob.EXTRA_ROOTS}: /d/{ob.TEMPLATE}/reuse-review:/d/demo-x/reuse-review\n" )
    assert off.compose_remove( text, "other" ) == text
    assert off.compose_remove( text, "d" ) == text, "a folder above the data folders is not a repo"


def test_remove_keys_from_disk_removes_every_definition_and_writes_nothing_for_none( tmp_path, monkeypatch ):
    monkeypatch.setenv( "LUPIN_CONFIG_LOCK_DIR", str( tmp_path ) )
    ini = tmp_path / "a.ini"
    ini.write_text( "[a]\nkeep = 1\ngone = 2\n[b]\ngone    = 3\ngone too = 4\n" )
    assert ini_io.remove_keys_from_disk( str( ini ), [ "gone" ] ) == 2
    assert ini.read_text() == "[a]\nkeep = 1\n[b]\ngone too = 4\n"
    stamp = os.stat( ini ).st_ino
    assert ini_io.remove_keys_from_disk( str( ini ), [ "absent" ] ) == 0 and os.stat( ini ).st_ino == stamp


def test_a_repo_onboarded_with_part_settings_leaves_compose_alone_both_ways( world ):   # noqa: F811
    lupin, demo = world
    before = _snapshot( lupin )
    assert _onboard( lupin, argv=ARGS + ( "--part", "settings", "--checkout", str( demo ) ) )[ 0 ] == ob.EXIT_OK
    rc, out = _off( lupin, "--part", "settings" )
    assert rc == ob.EXIT_OK and ob.COMPOSE_REL + "\n" not in out.split( "next:" )[ 0 ], out
    after = _snapshot( lupin )
    assert [ rel for rel in before if before[ rel ] != after[ rel ] ] == []


def test_rows_that_name_two_checkouts_are_refused_unless_one_is_given( onboarded ):
    lupin, demo, before = onboarded
    path = lupin / job_registry.REGISTRY_FILE
    raw  = json.loads( path.read_text() )
    next( job for job in raw[ "jobs" ] if job.get( "repo" ) == "demo" )[ "repo_root" ] = "/somewhere/else/demo"
    path.write_text( json.dumps( raw, indent=2, ensure_ascii=False ) + "\n" )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_REFUSED and "give 2 checkouts" in out, out
    assert _off( lupin, "--checkout", str( demo ) )[ 0 ] == ob.EXIT_OK


def _titles( lupin ):
    return ini_io.read_value_from_disk( str( lupin / ob.INI_REL ), ob.TITLES_KEY ).split( ", " )


def test_offboard_removes_the_stale_set_title_and_says_so_in_its_dry_run( onboarded ):
    lupin, _, _ = onboarded
    assert "[DEMO] reuse vector set is stale" in _titles( lupin )
    rc, out = _off( lupin, "--dry-run" )
    assert rc == ob.EXIT_OK and "self-closing title removed" in out and "[DEMO] reuse vector set is stale" in _titles( lupin )
    assert _off( lupin )[ 0 ] == ob.EXIT_OK
    assert "[DEMO] reuse vector set is stale" not in _titles( lupin )


def test_offboard_keeps_a_title_another_repo_shares( world ):   # noqa: F811
    lupin, _ = world
    assert _onboard( lupin, list( ARGS ) + [ "--set", "filed title prefix=[LUPIN-MOBILE]" ] )[ 0 ] == ob.EXIT_OK
    before = _titles( lupin )
    rc, out = _off( lupin, "--dry-run" )
    assert rc == ob.EXIT_OK and "self-closing title unchanged" in out
    assert _off( lupin )[ 0 ] == ob.EXIT_OK
    assert _titles( lupin ) == before


def test_offboard_refuses_a_title_list_on_two_lines_and_writes_nothing( onboarded ):
    lupin, demo, _ = onboarded
    ini = lupin / ob.INI_REL
    key = f"\n{ob.TITLES_KEY} ="
    ini.write_text( ini.read_text().replace( key, f"{key}\n   " ) )
    before = _snapshot( lupin )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_REFUSED and "continues on a second line" in out and _snapshot( lupin ) == before
    assert _hooks( demo ) == [ "pre-commit", "pre-push" ]


def test_offboard_removes_a_title_when_nothing_else_of_the_repo_is_left( world ):   # noqa: F811
    lupin, _ = world
    before = _titles( lupin )
    ini_io.write_text_to_disk( str( lupin / ob.INI_REL ), ob.TITLES_KEY, ", ".join( before + [ "[DEMO] reuse vector set is stale" ] ) )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_OK, out
    assert _titles( lupin ) == before


def test_offboard_of_a_tree_without_the_title_key_still_removes_the_rest( onboarded ):
    lupin, _, _ = onboarded
    ini_io.remove_keys_from_disk( str( lupin / ob.INI_REL ), [ ob.TITLES_KEY ] )
    rc, out = _off( lupin )
    assert rc == ob.EXIT_OK, out
    assert ini_io.read_value_from_disk( str( lupin / ob.INI_REL ), "cron job vector-refresh-demo enabled" ) is None
