"""The one time formatter the login probe and the stale MCP census share."""
import datetime
import os
import sys

import cosa.config.app_timezone as app_timezone
import cosa.utils.util as cu

sys.path.insert( 0, os.path.join( cu.get_project_root(), "src/scripts/lib" ) )
from epoch_text import format_epoch  # noqa: E402

EPOCH  = 1_787_808_859      # 2026-08-27T05:34:19Z
IN_UTC = "2026.08.27 at 05:34:19 UTC"


def test_with_no_project_root_the_time_is_utc_and_says_so( monkeypatch ):
    monkeypatch.delenv( "LUPIN_ROOT", raising=False )
    assert format_epoch( EPOCH ) == IN_UTC


def test_the_apps_formatter_is_used_and_its_source_folder_is_added_once( monkeypatch, tmp_path ):
    monkeypatch.setenv( "LUPIN_ROOT", str( tmp_path ) )
    monkeypatch.setattr( sys, "path", list( sys.path ) )
    monkeypatch.setattr( app_timezone, "format_app_time", lambda moment: f"shown {moment:%H:%M}" )
    assert format_epoch( EPOCH ) == "shown 05:34" and format_epoch( EPOCH ) == "shown 05:34"
    assert sys.path.count( os.path.join( str( tmp_path ), "src" ) ) == 1


def test_an_unreadable_zone_gives_the_utc_form_not_the_iso_form( monkeypatch ):
    monkeypatch.setattr( app_timezone, "format_app_time", lambda moment: moment.isoformat() )
    assert format_epoch( EPOCH ) == IN_UTC


def test_an_app_that_cannot_be_imported_gives_the_utc_form( monkeypatch ):
    monkeypatch.setitem( sys.modules, "cosa.config.app_timezone", None )
    assert format_epoch( EPOCH ) == IN_UTC
