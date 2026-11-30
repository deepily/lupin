"""
Each repo's Jev spend ledger: where Lupin's is written, and a second repo's.

Lupin's path is a literal, written before the sync read a job row. Data folders are temporary.
"""
import json
import subprocess

import pytest

from cosa.repo import code_health_settings as chs
from cosa.repo.doc_lint import jev_transport as jt
from cosa.repo.symindex import build as sx_build
from cosa.repo.symindex.paths import default_out_dir
from cosa.rest import job_registry
from lupin_mcp import reuse_ledger as rl
from lupin_mcp import reuse_ledger_sync as sync_mod
from lupin_mcp import reuse_tools as rt
from tests.unit.second_repo_helpers import blank_mobile_index_keys, write_registry
from tests.unit.test_reuse_ledger_sync import config, limit       # noqa: F401  (fixtures)
from tests.unit.test_reuse_tools import UNREL

SOURCE = '''def read_settings( path ):
    """Read the settings of an app."""
    return path
'''


def test_lupins_ledger_is_written_in_lupins_data_folder( config, limit, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path ) )
    ( tmp_path / "lupin" ).mkdir()
    assert sync_mod.main( [ "sync" ], config ) == sync_mod.EXIT_OK
    assert rl.AccountLedger( tmp_path / "lupin" / "jev-spend-ledger.jsonl" ).limit_tokens() == limit


MOBILE       = "lupin-mobile"
MOBILE_KEY   = f"external repo {MOBILE} jev token limit"
OTHER_LIMIT  = 1000000000                                   # a mobile limit that is not Lupin's, so reading the wrong key or ledger shows


def job_row( job, repo_root, repo=MOBILE ):
    """One registry row of the second repo."""
    return { "job": job, "title": job, "description": "A mobile job.", "owner": "cheech", "repo": repo, "repo_root": str( repo_root ),
             "schedule": [ { "cron": "30 10 * * *" } ] }


@pytest.fixture
def home( config, tmp_path, monkeypatch ):   # noqa: F811
    """A code home whose job registry names the mobile checkout; gives a writer of its rows."""
    checkout = tmp_path / "checkouts" / MOBILE
    ( checkout / "app" ).mkdir( parents=True )
    ( checkout / "app" / "settings.py" ).write_text( SOURCE, encoding="utf-8" )
    for name in ( "lupin", MOBILE ): ( tmp_path / "projects-data" / name ).mkdir( parents=True )
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "projects-data" ) )
    blank_mobile_index_keys( config )

    read = job_registry.load_registry

    def rows( *jobs ):
        write_registry( tmp_path / "home", list( jobs ), {} )
        monkeypatch.setattr( job_registry, "load_registry", lambda root: read( tmp_path / "home" ) )

    return checkout, rows, tmp_path / "projects-data"


def test_the_real_ini_holds_the_mobile_limit( config ):
    assert chs.jev_token_limit( config, MOBILE ) == 1428571428


def test_a_second_repos_host_path_comes_from_its_job_row_not_the_ini( config, home ):
    checkout, rows, data = home
    rows( job_row( "check-mobile", checkout ), job_row( "librarian-mobile", checkout ), job_row( "check-lupin", "/nowhere", repo="lupin" ) )
    assert config.get( f"external repo {MOBILE} path" ) == "/var/external-projects/lupin-mobile"
    assert sync_mod.repo_root( MOBILE ) == str( checkout )


@pytest.mark.parametrize( "roots", [ [], [ "/a/lupin-mobile", "/b/lupin-mobile" ], [ "" ] ] )
def test_a_second_repo_with_no_one_checkout_in_its_rows_is_refused_by_name( config, home, roots ):
    _, rows, _ = home
    rows( *[ job_row( f"job-{n}", root ) for n, root in enumerate( roots ) ] )
    with pytest.raises( chs.CodeHealthSettingError, match=MOBILE ): sync_mod.repo_root( MOBILE )


def test_the_sync_makes_the_mobile_ledger_in_the_mobile_data_folder( config, home ):
    checkout, rows, data = home
    rows( job_row( "check-mobile", checkout ) )
    assert sync_mod.main( [ "sync", "--repo", MOBILE ], config ) == sync_mod.EXIT_OK
    assert rl.AccountLedger( data / MOBILE / "jev-spend-ledger.jsonl" ).limit_tokens() == 1428571428
    assert not ( data / "lupin" / "jev-spend-ledger.jsonl" ).exists()


def kinds_of( path ):
    """The kind of each row of a ledger file, in order."""
    return [ json.loads( line )[ "kind" ] for line in path.read_text( encoding="utf-8" ).splitlines() ]


def run_one_lookup( checkout, monkeypatch ):
    """One packed full-sweep check_exists about the mobile repo, answered by a stand-in judge."""
    def post( url, headers, body, timeout ):
        asked   = json.loads( body )
        answers = { key: { "probabilities": UNREL[ "answers" ][ "fit" ][ "probabilities" ] } for key in asked[ "questions" ] }
        return 200, json.dumps( { "answers": answers, "model": asked[ "model" ], "usage": { "input_tokens": 100, "output_tokens": 20 } } )

    monkeypatch.setattr( jt, "_post", post )
    monkeypatch.setenv( jt.KEY_VARIABLE, "fake-key" )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_PACK_SIZE", "50" )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_TOKEN_CEILING", "71000000" )
    monkeypatch.delenv( "LUPIN_REUSE_JEV_RUN_NAME", raising=False )
    for name in ( "LUPIN_REUSE_LEDGER_PATH", "LUPIN_REUSE_DATA_DIR", "LUPIN_REUSE_OUT_DIR" ): monkeypatch.delenv( name, raising=False )
    monkeypatch.setattr( rt, "_candidate_stage", lambda top: None )                       # a full sweep: the shortlist is a server's work
    sx_build.build( checkout, default_out_dir( checkout ) )
    return rt.check_exists_impl( "read the settings of the app", rt.context_from_environment( checkout ), language="all" )


def test_one_mobile_lookup_adds_one_run_to_the_mobile_ledger_and_none_to_lupins( config, home, monkeypatch ):
    checkout, _, data = home
    mobile, lupin = data / MOBILE / "jev-spend-ledger.jsonl", data / "lupin" / "jev-spend-ledger.jsonl"
    config.set_config( MOBILE_KEY, OTHER_LIMIT )
    rl.AccountLedger.create( mobile, OTHER_LIMIT, "t", "stand-in" )
    rl.AccountLedger.create( lupin, 1428571428, "t", "stand-in" )
    before = lupin.read_bytes()
    answer = run_one_lookup( checkout, monkeypatch )
    assert answer[ "status" ] == "ok", answer
    assert kinds_of( mobile ) == [ "limit", "begin", "spend", "end" ]
    assert lupin.read_bytes() == before


def test_a_mobile_ledger_is_checked_against_the_mobile_key( config, home, monkeypatch ):
    checkout, _, data = home
    mobile = data / MOBILE / "jev-spend-ledger.jsonl"
    rl.AccountLedger.create( mobile, 1000, "t", "drifted" )
    with pytest.raises( rt.ReuseError, match=f"LEDGER_DRIFT.*external repo {MOBILE} jev token limit" ):
        run_one_lookup( checkout, monkeypatch )
    assert kinds_of( mobile ) == [ "limit" ]


def test_a_check_with_no_ledger_named_reads_the_second_repos_own_ledger( config, home ):
    checkout, rows, data = home
    rows( job_row( "check-mobile", checkout ) )
    config.set_config( MOBILE_KEY, OTHER_LIMIT )
    rl.AccountLedger.create( data / "lupin" / "jev-spend-ledger.jsonl", OTHER_LIMIT, "t", "agrees with the mobile key" )
    mobile = rl.AccountLedger.create( data / MOBILE / "jev-spend-ledger.jsonl", 1000, "t", "drifted" )
    assert sync_mod.main( [ "check", "--repo", MOBILE ], config ) == sync_mod.EXIT_DRIFT
    mobile.set_limit( OTHER_LIMIT, "t", "agree" )
    assert sync_mod.main( [ "check", "--repo", MOBILE ], config ) == sync_mod.EXIT_OK


def git( folder, *args ):
    """Run git in a throwaway test repo."""
    subprocess.run( [ "git", "-C", str( folder ), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args ], check=True, capture_output=True )


def test_a_lookup_from_a_worktree_of_the_mobile_repo_uses_the_mobile_key_and_ledger( config, home, monkeypatch ):
    checkout, _, data = home
    git( checkout, "init", "-q" )
    git( checkout, "add", "app" )
    git( checkout, "commit", "-q", "-m", "app" )
    worktree = checkout.parent / "a-seat-tree"
    git( checkout, "worktree", "add", "-q", "--detach", str( worktree ) )
    mobile = data / MOBILE / "jev-spend-ledger.jsonl"
    config.set_config( MOBILE_KEY, OTHER_LIMIT )
    rl.AccountLedger.create( mobile, OTHER_LIMIT, "t", "stand-in" )
    answer = run_one_lookup( worktree, monkeypatch )
    assert answer[ "status" ] == "ok", answer
    assert kinds_of( mobile ) == [ "limit", "begin", "spend", "end" ]


def test_a_repo_with_a_ledger_and_no_limit_key_is_refused_by_name( config, home, monkeypatch ):
    checkout, _, data = home
    stranger = checkout.parent / "stranger"
    stranger.mkdir()
    ( data / "stranger" ).mkdir()
    rl.AccountLedger.create( data / "stranger" / "jev-spend-ledger.jsonl", 1000, "t", "no key" )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_PACK_SIZE", "50" )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_TOKEN_CEILING", "1000" )
    monkeypatch.delenv( "LUPIN_REUSE_LEDGER_PATH", raising=False )
    with pytest.raises( rt.ReuseError, match="BAD_SPEND_LIMIT.*external repo stranger jev token limit" ):
        rt.context_from_environment( stranger )
