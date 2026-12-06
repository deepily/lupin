"""
The purpose-line job writer: Lupin's paths and prompt, and a second repository's.

Each checkout is a folder under a temporary path named for its repo, with its data folder beside it.
Lupin's expected paths and prompt are literals, written before the writer learned a second repo.
"""
import hashlib
import json
import pathlib

import pytest

from cosa.repo.symindex import candidate_build as cb
from cosa.repo.symindex.candidates import purpose_lines as pl
from cosa.repo.symindex.candidates import storage_paths as sp
from cosa.repo.symindex.candidates.errors import CandidateError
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


@pytest.fixture
def container( world, monkeypatch ):
    """The same world, with container roots that exist: each links to its host checkout."""
    tmp_path, lupin, mobile = world
    ( tmp_path / "container" ).mkdir()
    as_lupin, as_mobile = tmp_path / "container" / "lupin", tmp_path / "container" / "mobile"
    as_lupin.symlink_to( lupin )
    as_mobile.symlink_to( mobile )
    values = { **sp.build_config().values, "reuse candidate container root": str( as_lupin ), "external repo mobile path": str( as_mobile ) }
    monkeypatch.setattr( sp, "build_config", lambda: FakeConfig( values ) )
    index = tmp_path / "projects-data" / "mobile" / "reuse-review" / "index" / "mobile" / "current"
    index.mkdir( parents=True )
    ( index / "symbols.jsonl" ).write_text( "{}\n", encoding="utf-8" )
    return lupin, mobile, as_lupin, as_mobile, index / "symbols.jsonl"


def test_a_second_repos_writer_names_container_paths_that_exist( container ):
    lupin, mobile, as_lupin, as_mobile, symbols = container
    writer = cb.make_job_writer( str( mobile ), "http://x", LOGIN )
    assert writer.work_dir == lupin / "io" / "reuse-candidate-purpose" / "mobile"
    assert writer.index_path == str( symbols ) and symbols.is_file()
    prompt = prompt_of( writer )
    seen   = str( as_lupin / "io" / "reuse-candidate-purpose" / "mobile" / f"request-{KEY}.json" )
    assert f"The ids are in {seen}." in prompt and pathlib.Path( seen ).is_file()
    assert f"Write the JSON list to {seen.replace( 'request-', 'response-' )}," in prompt
    assert f" The files it names are under {as_mobile}." in prompt and as_mobile.is_dir()
    assert str( mobile ) not in prompt and str( lupin / "io" ) not in prompt


def test_the_second_repos_handoff_is_outside_its_checkout_and_its_data_folder( container ):
    lupin, mobile, *_ = container
    work = cb.make_job_writer( str( mobile ), "http://x", LOGIN ).work_dir
    assert lupin in work.parents and mobile not in work.parents and "projects-data" not in work.parts


def test_a_registered_repos_checkout_and_data_folder_are_translated( world ):
    tmp_path, lupin, mobile = world
    data = tmp_path / "projects-data" / "mobile" / "reuse-review" / "index" / "x.jsonl"
    assert sp.container_path( mobile / "lib" / "a.dart", mobile ) == "/var/external-projects/mobile/lib/a.dart"
    assert sp.container_path( mobile, mobile ) == "/var/external-projects/mobile"
    assert sp.container_path( data, mobile ) == str( data )
    lupins = tmp_path / "projects-data" / "lupin" / "reuse-review" / "vectors"
    assert sp.container_path( lupins, lupin ) == str( lupins )


@pytest.mark.parametrize( "inside", [ "projects-data/mobile/other/x", "projects-data/lupin/reuse-review/x", "elsewhere/x" ] )
def test_a_path_in_neither_the_checkout_nor_its_reuse_folder_is_refused( world, inside ):
    tmp_path, _, mobile = world
    with pytest.raises( CandidateError ) as refused: sp.container_path( tmp_path / inside, mobile )
    assert refused.value.code == sp.HANDOFF_NOT_IN_CONTAINER


def test_an_unregistered_checkouts_data_folder_is_refused( world ):
    tmp_path, *_ = world
    stranger = tmp_path / "stranger"
    stranger.mkdir()
    assert sp.registered_checkout( stranger, FakeConfig( {} ) ) is None
    with pytest.raises( CandidateError ):
        sp.container_path( tmp_path / "projects-data" / "stranger" / "reuse-review" / "x", stranger )


def test_the_registered_checkout_is_a_second_repos_ini_path_and_none_for_lupin( world ):
    _, lupin, mobile = world
    assert sp.registered_checkout( mobile, sp.build_config() ) == "/var/external-projects/mobile"
    assert sp.registered_checkout( lupin, sp.build_config() ) is None
