"""
Lupin's librarian tick leaves the mobile wiki to the mobile job once that is switched on.

The switch is read from a real file through the one reader the jobs use, one test per key state.
Only a true reading skips the corpus, so the mobile wiki is never left unlinted.

Venue: :7999 (unit, no server, tmp_path only).
"""
import json

import pytest

import cosa.repo.symindex.librarian_tick as lt
from tests.unit.test_librarian_tick import FakeLibrarian, cron, mobile_corpus, pipeline, report, run_main   # noqa: F401 - cron and pipeline are fixtures

KEY = "cron job wiki-librarian-lupin-mobile enabled"


def tick( cron, tmp_path, monkeypatch, line ):
    """
    Run one forced Lupin tick with the mobile switch file holding line.

    Requires:
        - line is the text of the switch file's one setting, or None for a file without the key

    Ensures:
        - returns ( exit code, summary, log text, the mobile librarians that were built )
    """
    wiki = tmp_path / "mobile-wiki" / "capabilities"
    wiki.mkdir( parents=True, exist_ok=True )
    ( wiki / "m.md" ).write_text( "# m\n" )
    ini = tmp_path / "flipped.ini"
    ini.write_text( "[Lupin]\n" + ( "" if line is None else line + "\n" ) )
    built = []

    def make_mobile( corpus, env, pending, log ):
        built.append( corpus[ "root" ] )
        return FakeLibrarian()

    import io
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setenv( "LUPIN_CRON_SWITCH_INI", str( ini ) )
    code = lt.main( [ "--force", "--root", str( tmp_path / "lupin" ), "--python", "/py" ], environ=cron[ "env" ], out=out, err=err,
                    crontab_cmd=cron[ "cmd" ], make_librarian=lambda env, p, log: FakeLibrarian(), export_fn=lambda rows, path: report(),
                    enabled_fn=lambda: True, wait_fn=lambda: ( True, 0 ), mobile_corpus_fn=lambda: mobile_corpus( wiki_dir=str( tmp_path / "mobile-wiki" ) ),
                    make_mobile_librarian=make_mobile )
    log = ( tmp_path / "data" / "lupin" / "reuse-review" / "librarian" / lt.LOG_NAME ).read_text()
    return code, json.loads( out.getvalue() ), log, built


def test_the_job_name_gives_the_key_the_mobile_row_uses():
    assert lt.switch_key( lt.MOBILE_JOB_NAME ) == KEY


def test_a_true_key_skips_the_mobile_corpus_and_says_why( cron, tmp_path, monkeypatch, pipeline ):
    code, summary, log, built = tick( cron, tmp_path, monkeypatch, f"{KEY} = true" )
    assert code == 0 and summary[ "ran" ] is True
    assert "lupin_mobile" not in summary and built == []
    assert f"lupin-mobile corpus skipped: {KEY} is true, so that job lints it" in log


@pytest.mark.parametrize( "line", [ f"{KEY} = false", None, f"{KEY} = yes" ], ids=[ "false", "absent", "another-word" ] )
def test_any_reading_but_true_still_lints_the_mobile_wiki( cron, tmp_path, monkeypatch, pipeline, line ):
    code, summary, log, built = tick( cron, tmp_path, monkeypatch, line )
    assert code == 0 and "lupin_mobile" in summary and len( built ) == 1
    assert "is true, so that job lints it" not in log
