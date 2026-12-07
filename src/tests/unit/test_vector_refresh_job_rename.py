"""
Lupin's vector job was renamed from vector-refresh to vector-refresh-lupin.

These check the three things a rename can break: the old cron lines, the switch, and the run history.
"""
import configparser
import datetime
import pathlib

import pytest

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from cosa.repo.symindex import librarian_tick as lt
from lupin_mcp import cron_generate as cg
from lupin_mcp import job_summary as js

OLD    = "vector-refresh"
NEW    = "vector-refresh-lupin"
MOBILE = "vector-refresh-lupin-mobile"
ENTRY  = "/work/lupin/src/scripts/cron-job.sh"
# the shape of the lines installed on 30 Nov 2026, before the rename
OLD_LINES = [ f"47 10 * * * {ENTRY} {OLD} cron >> /d/refresh.log 2>&1 # reuse-vector-refresh",
              f"@reboot sleep 240 && {ENTRY} {OLD} boot >> /d/refresh.log 2>&1 # reuse-vector-refresh",
              f"47 10 * * * '/work/my lupin/src/scripts/cron-job.sh' {OLD} cron >> /d/refresh.log 2>&1 # reuse-vector-refresh" ]
OTHERS    = [ f"17 11 * * * {ENTRY} {MOBILE} cron --root /m >> /m/refresh.log 2>&1 # reuse-vector-refresh-lupin-mobile",
              f"@reboot sleep 360 && {ENTRY} {MOBILE} boot --root /m >> /m/refresh.log 2>&1 # reuse-vector-refresh-lupin-mobile",
              "0 3 * * * somebody-elses-line" ]


def installed( only ):
    """Ensures: returns the crontab after an install over the old lines and the others."""
    lines, tags, legacy = cg.generate( cu.get_project_root(), {}, only )
    return lt.merge_lines( "\n".join( OLD_LINES + OTHERS ) + "\n", lines, tags, legacy ).splitlines(), lines


def test_installing_only_the_renamed_job_replaces_the_old_lines_and_keeps_every_other_line():
    after, lines = installed( NEW )
    assert len( lines ) == 3 and all( f" {NEW} " in line and line.endswith( "# reuse-vector-refresh-lupin" ) for line in lines )
    assert after == OTHERS + lines


def test_installing_the_whole_block_also_leaves_no_old_line():
    after, lines = installed( None )
    assert not [ line for line in after if f" {OLD} " in line ]
    assert sum( f" {NEW} " in line for line in after ) == 3 and "0 3 * * * somebody-elses-line" in after


def test_a_second_install_changes_nothing():
    lines, tags, legacy = cg.generate( cu.get_project_root(), {}, NEW )
    once = lt.merge_lines( "\n".join( OTHERS ) + "\n", lines, tags, legacy )
    assert lt.merge_lines( once, lines, tags, legacy ) == once


def test_the_registry_names_the_new_job_and_both_ini_files_hold_its_switch():
    root = pathlib.Path( cu.get_project_root() )
    jobs = { j[ "job" ]: j for j in jr.load_registry( str( root ) )[ "jobs" ] }
    assert OLD not in jobs and jobs[ NEW ][ "enabled_key" ] == f"cron job {NEW} enabled"
    assert "Lupin" in jobs[ NEW ][ "title" ] and "Lupin" in jobs[ NEW ][ "description" ]
    for name in ( "lupin-app.ini", "lupin-app-splainer.ini" ):
        parser = configparser.ConfigParser( interpolation=None, strict=False )
        parser.read( root / "src" / "conf" / name )
        keys = { key for section in parser.sections() for key in parser.options( section ) }
        assert f"cron job {NEW} enabled" in keys, name
    parser = configparser.ConfigParser( interpolation=None, strict=False )
    parser.read( root / "src" / "conf" / "lupin-app.ini" )
    assert parser[ "Lupin: Baseline" ][ f"cron job {NEW} enabled" ] == "true"              # one server's own section may override it


def test_history_written_under_the_old_name_is_still_read_under_the_new_one( tmp_path ):
    def attempt( day ):
        when = f"2026-11-{day}T10:47:00-05:00"
        return { "started_at": when, "finished_at": when, "trigger": "cron", "outcome": "clean", "stage": None, "failure": None, "evidence": None, "mode": None }
    path = tmp_path / "job-summary.json"
    js.write_summary( path, OLD, attempt( 29 ) )
    js.append_run( tmp_path / js.RUNS_FILE, attempt( 29 ), { "job": OLD, "vector_rows": 5, "index_rows": 5, "reason": None } )
    doc = js.write_summary( path, NEW, attempt( 30 ) )
    js.append_run( tmp_path / js.RUNS_FILE, attempt( 30 ), { "job": NEW, "vector_rows": 6, "index_rows": 6, "reason": None } )
    assert doc[ "job" ] == NEW and [ r[ "at" ][ :10 ] for r in doc[ "recent" ] ] == [ "2026-11-29", "2026-11-30" ]
    from lupin_mcp.duplicate_check_history import read_history
    got = js.green_days( read_history( tmp_path )[ "lines" ], "vector_refresh", zone="America/New_York" )
    assert got[ "green" ] == 2


if __name__ == "__main__":  # pragma: no cover - direct run
    pytest.main( [ __file__, "-q" ] )
