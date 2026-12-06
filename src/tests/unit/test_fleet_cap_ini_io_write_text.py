"""
Tests for write_text_to_disk, the text writer the code-health onboarding uses.

Every test writes to tmp_path, and the write lock lives there too. The live configuration file is never touched.
"""
import pytest

from lupin_mcp import fleet_cap_ini_io as io

BODY = """\
[Lupin: Baseline]
external repo demo path        = /var/external-projects/demo
external repo demo wiki dir    = docs
"""


@pytest.fixture
def ini( tmp_path, monkeypatch ):
    monkeypatch.setenv( "LUPIN_CONFIG_LOCK_DIR", str( tmp_path ) )
    path = tmp_path / "lupin-app.ini"
    path.write_text( BODY, encoding="utf-8" )
    return path


def test_an_existing_key_gets_its_new_text_and_keeps_its_column( ini ):
    assert io.write_text_to_disk( str( ini ), "external repo demo wiki dir", "doc/wiki" ) == "doc/wiki"
    assert ini.read_text().splitlines()[ 2 ] == "external repo demo wiki dir    = doc/wiki"


def test_a_blank_value_ends_the_line_at_the_equals_sign( ini ):
    assert io.write_text_to_disk( str( ini ), "external repo demo wiki dir", "" ) == ""
    assert ini.read_text().splitlines()[ 2 ] == "external repo demo wiki dir    ="


def test_an_absent_key_is_added_after_the_anchor( ini ):
    assert io.write_text_to_disk( str( ini ), "external repo demo test dirs", "", insert_after="external repo demo path" ) == ""
    assert ini.read_text().splitlines()[ 1: ] == [ "external repo demo path        = /var/external-projects/demo",
                                                   "external repo demo test dirs   =",
                                                   "external repo demo wiki dir    = docs" ]


def test_an_absent_key_with_no_anchor_is_refused_and_nothing_is_written( ini ):
    with pytest.raises( io.KeyNotFound ): io.write_text_to_disk( str( ini ), "external repo demo nothing", "x" )
    assert ini.read_text() == BODY


def test_a_write_that_cannot_be_read_back_is_refused( ini, monkeypatch ):
    monkeypatch.setattr( io, "read_value_from_disk", lambda path, key: None )
    with pytest.raises( io.KeyNotFound, match="could not read it back" ): io.write_text_to_disk( str( ini ), "external repo demo wiki dir", "x" )
