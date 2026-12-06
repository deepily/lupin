"""
The jobs-page E2E fixture reseeds a scratch config copy that predates a job rename.

The copy on the :8000 host was made on 30 Nov, before 1ff54020a renamed duplicate-check to duplicate-check-lupin.
The old fixture copied only a missing file, so every flip of the new name raised KeyNotFound.
"""

import cosa.utils.util as cu
from lupin_mcp import fleet_cap_ini_io as ini_io
from tests.helpers.cron_switch_copy import seed_switch_copy, switch_names

REAL_INI = cu.get_project_root() + "/src/conf/lupin-app.ini"
KEY      = "cron job duplicate-check-lupin enabled"


def real_text():
    """Ensures: returns the shipped configuration file's text."""
    with open( REAL_INI, encoding="utf-8" ) as handle: return handle.read()


def test_the_shipped_file_defines_the_switch_the_e2e_flips():
    names = switch_names( real_text() )
    assert "duplicate-check-lupin" in names and "fleet-arbiter" in names and len( names ) > 10


def test_a_copy_made_before_the_job_rename_is_reseeded_and_its_switch_can_be_flipped( tmp_path ):
    stale = tmp_path / "cron-switches.test.ini"
    stale.write_text( real_text().replace( KEY, "cron job duplicate-check enabled" ), encoding="utf-8" )
    assert ini_io.read_value_from_disk( str( stale ), KEY ) is None, "the stale copy must lack the switch, as the 30 Nov one did"
    assert seed_switch_copy( REAL_INI, str( stale ) ) is True
    assert stale.read_bytes() == open( REAL_INI, "rb" ).read()
    ini_io.write_bool_to_disk( str( stale ), KEY, False )
    assert ini_io.read_value_from_disk( str( stale ), KEY ) == "false"


def test_a_missing_copy_is_written( tmp_path ):
    copy = tmp_path / "cron-switches.test.ini"
    assert seed_switch_copy( REAL_INI, str( copy ) ) is True and copy.read_bytes() == open( REAL_INI, "rb" ).read()


def test_a_current_copy_keeps_its_own_values( tmp_path ):
    copy = tmp_path / "cron-switches.test.ini"
    copy.write_text( real_text() + "\ncron job retired-job enabled = false\n", encoding="utf-8" )
    before = copy.read_bytes()
    assert seed_switch_copy( REAL_INI, str( copy ) ) is False and copy.read_bytes() == before
