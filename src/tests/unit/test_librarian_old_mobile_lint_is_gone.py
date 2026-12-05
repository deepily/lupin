"""
Lupin's librarian tick no longer lints the lupin-mobile wiki; its own job row does.

The code, its pending file and the four `wiki librarian mobile *` keys are gone. A Lupin tick with a
lupin-mobile checkout beside it indexes only Lupin, files only Lupin's rows and reports no mobile corpus.

Venue: :7999 (unit, no server, tmp_path only).
"""
import configparser
import json
import os

import cosa.repo.symindex.librarian_tick as lt
from tests.unit.test_librarian_tick import FakeLibrarian, cron, pipeline, report, run_main   # noqa: F401 - cron and pipeline are fixtures

ROOT     = os.environ[ "LUPIN_ROOT" ]
KEYS     = [ "wiki librarian mobile repo root", "wiki librarian mobile index dir",
             "wiki librarian mobile owner persona", "wiki librarian mobile accountable manager" ]
REMOVED  = [ "run_mobile", "read_mobile_corpus", "_live_mobile_librarian", "read_persona",
             "MOBILE_ROOT_KEY", "MOBILE_INDEX_KEY", "MOBILE_OWNER_KEY", "MOBILE_MANAGER_KEY", "MOBILE_PENDING_NAME" ]


def load( name ):
    """Ensures: returns every key of the named file under src/conf, across all its sections."""
    parser = configparser.ConfigParser( interpolation=None, delimiters=( "=", ) )
    parser.optionxform = str
    parser.read( os.path.join( ROOT, "src", "conf", name ) )
    keys = { key for section in parser.sections() for key, _ in parser.items( section ) }
    assert len( keys ) > 100, f"{name} read as almost empty, so an absence below would prove nothing"
    return keys


def test_the_four_mobile_keys_are_gone_from_the_ini_and_the_splainer():
    for name in ( "lupin-app.ini", "lupin-app-splainer.ini" ):
        keys = load( name )
        assert "wiki librarian tick enabled" in keys, "control: a sibling key is still found"
        assert [ key for key in KEYS if key in keys ] == [], name


def test_the_mobile_lint_code_and_its_pending_file_name_are_gone():
    assert [ name for name in REMOVED if hasattr( lt, name ) ] == []
    assert hasattr( lt, "run_tick" ), "control: the module that was searched is the tick"
    source = open( lt.__file__, encoding="utf-8" ).read()
    assert "pending-lupin-mobile" not in source and "wiki librarian mobile" not in source


def test_a_lupin_tick_beside_a_mobile_checkout_lints_only_lupin( cron, tmp_path, monkeypatch, pipeline ):
    app = tmp_path / "lupin-mobile" / "src" / "docs" / "wiki" / "capabilities"
    app.mkdir( parents=True )
    ( app / "m.md" ).write_text( "# m\n" )
    indexed, built = [], []
    monkeypatch.setattr( lt.build_mod, "ensure", lambda root, out, spec=None: indexed.append( str( root ) ) or "gen-dir" )
    code, out, _ = run_main( [ "--force" ], cron, tmp_path, monkeypatch, export_fn=lambda rows, path: report(), enabled_fn=lambda: True,
                             make_librarian=lambda env, pending, log: built.append( pending ) or FakeLibrarian() )
    summary = json.loads( out )
    assert code == 0 and summary[ "ran" ] is True and "lupin_mobile" not in summary
    assert indexed == [ str( tmp_path / "lupin" ) ]
    assert len( built ) == 1 and built[ 0 ].endswith( lt.PENDING_NAME )
    folder = tmp_path / "data" / "lupin" / "reuse-review" / "librarian"
    assert sorted( p.name for p in folder.iterdir() if "mobile" in p.name ) == []
