"""
The purpose-line job writer: Lupin's paths and prompt, and a second repository's.

Each checkout is a folder under a temporary path named for its repo, with its data folder beside it.
Lupin's expected paths and prompt are literals, written before the writer learned a second repo.
"""
import hashlib
import json

import pytest

from cosa.repo.symindex import candidate_build as cb
from cosa.repo.symindex.candidates import purpose_lines as pl
from cosa.repo.symindex.candidates import storage_paths as sp
from tests.unit.test_candidates_storage_paths import FULL, FakeConfig

LOGIN = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": "e", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": "p" }
KEY   = hashlib.sha256( b"m.a" ).hexdigest()[ :12 ]


@pytest.fixture
def world( tmp_path, monkeypatch ):
    """A Lupin checkout, a second one and their data folders, with their settings."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "projects-data" ) )
    lupin, mobile = tmp_path / "lupin", tmp_path / "mobile"
    ( lupin / "src" / "cosa" ).mkdir( parents=True )
    ( lupin / "src" / "lupin_mcp" ).mkdir()
    mobile.mkdir()
    values = { **FULL, "reuse review data subdir": "reuse-review", "reuse candidate purpose handoff subdir": "io/reuse-candidate-purpose",
               "external repo lupin path": "/var/external-projects/lupin", "external repo mobile path": "/var/external-projects/mobile" }
    monkeypatch.setattr( sp, "build_config", lambda: FakeConfig( values ) )
    monkeypatch.setattr( "cosa.utils.util.get_project_root", lambda: str( lupin ) )
    return tmp_path, lupin, mobile


def prompt_of( writer ):
    """The prompt one writer call submits; the stand-in job writes its answer at once."""
    sent = []

    def submit( payload ):
        sent.append( payload[ "args" ][ "prompt" ] )
        ( writer.work_dir / f"response-{KEY}.json" ).write_text( json.dumps( [ { "id": "m.a", "purpose": "Return a." } ] ), encoding="utf-8" )

    writer.submit = submit
    assert writer( [ "m.a" ] ) == { "m.a": "Return a." }
    return sent[ 0 ]


def test_lupins_writer_keeps_its_paths_and_its_prompt( world ):
    _, lupin, _ = world
    writer = cb.make_job_writer( str( lupin ), "http://x", LOGIN )
    assert writer.work_dir == lupin / "io" / "reuse-candidate-purpose"
    assert writer.index_path == "/var/lupin/src/docs/index/current/symbols.jsonl"
    assert prompt_of( writer ) == (
        f"{pl.PROMPT_TEXT} The ids are in /var/lupin/io/reuse-candidate-purpose/request-{KEY}.json. "
        "Each id is the id field of one line of /var/lupin/src/docs/index/current/symbols.jsonl, which names its file and line. "
        f"Write the JSON list to /var/lupin/io/reuse-candidate-purpose/response-{KEY}.json, then reply with the word done." )
