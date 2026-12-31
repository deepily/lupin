"""
A harness run's lookup records and spend ledger stay inside its own repository.

Real git folders and a real ledger; the INI limit is stood in. Venue: :7999 (unit).
"""
import subprocess

import pytest

from cosa.repo import code_health_settings as chs
from lupin_mcp import reuse_ledger
from lupin_mcp import reuse_tools
from lupin_mcp.reuse_harness import mcp_config


def repo_of( folder ):
    """Make a git repository with one commit."""
    folder.mkdir()
    for args in ( [ "init", "-q" ], [ "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "start" ] ):
        subprocess.run( [ "git", "-C", str( folder ), *args ], check=True )
    return folder


@pytest.fixture( autouse=True )
def settings( monkeypatch ):
    for name in ( "LUPIN_REUSE_DATA_DIR", reuse_tools.LEDGER_VARIABLE, reuse_tools.RUN_RECORDS_VARIABLE, reuse_tools.PACK_SIZE_VARIABLE ):
        monkeypatch.delenv( name, raising=False )
    monkeypatch.setattr( chs, "jev_token_limit", lambda config, name : 500 )
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", mcp_config.CONFIG_MGR_ARGS.format( block=mcp_config.DEFAULT_CONFIG_BLOCK ) )


def test_no_setting_and_no_repository_keep_the_usual_places( tmp_path, monkeypatch ):
    assert reuse_tools._run_records( repo_of( tmp_path / "tree" ) ) is None
    monkeypatch.setenv( reuse_tools.RUN_RECORDS_VARIABLE, "1" )
    monkeypatch.setattr( reuse_tools, "main_checkout_of", lambda top : None )
    assert reuse_tools._run_records( tmp_path ) is None


def test_every_folder_of_a_run_shares_one_records_folder_inside_its_git_folder( tmp_path, monkeypatch ):
    monkeypatch.setenv( reuse_tools.RUN_RECORDS_VARIABLE, "1" )
    tree = repo_of( tmp_path / "tree" )
    subprocess.run( [ "git", "-C", str( tree ), "worktree", "add", "-q", "--detach", str( tmp_path / "crew" ) ], check=True )
    wanted = tree / ".git" / reuse_tools.RUN_RECORDS_FOLDER
    assert reuse_tools._run_records( tree ) == wanted == reuse_tools._run_records( tmp_path / "crew" )
    assert reuse_tools.context_from_environment( tree ).data == wanted


def test_a_run_gets_its_own_ledger_at_the_configured_limit( tmp_path, monkeypatch ):
    monkeypatch.setenv( reuse_tools.RUN_RECORDS_VARIABLE, "1" )
    monkeypatch.setenv( reuse_tools.PACK_SIZE_VARIABLE, "4" )
    monkeypatch.setenv( reuse_tools.CEILING_VARIABLE, "100" )
    monkeypatch.setenv( reuse_tools.ONLY_FOLDER_VARIABLE, "src" )
    tree   = repo_of( tmp_path / "tree" )
    ledger = reuse_tools._packed_settings( tree )[ "ledger" ]
    assert ledger.path == tree / ".git" / reuse_tools.RUN_RECORDS_FOLDER / reuse_ledger.LEDGER_NAME and ledger.limit_tokens() == 500


def test_an_existing_ledger_is_left_and_one_made_meanwhile_is_taken( tmp_path, monkeypatch ):
    path = tmp_path / "ledger.jsonl"
    reuse_ledger.AccountLedger.create( path, 7, "t", "t" )
    reuse_tools._ensure_ledger( path, tmp_path )
    assert reuse_ledger.AccountLedger( path ).limit_tokens() == 7
    def raced( *args ): raise FileExistsError()
    monkeypatch.setattr( "lupin_mcp.reuse_ledger_sync.sync", raced )
    reuse_tools._ensure_ledger( tmp_path / "other.jsonl", tmp_path )


def test_a_blank_limit_is_refused( tmp_path, monkeypatch ):
    def blank( config, name ): raise chs.CodeHealthSettingError( "external repo lupin jev token limit is blank" )
    monkeypatch.setattr( chs, "jev_token_limit", blank )
    with pytest.raises( reuse_tools.ReuseError ) as caught: reuse_tools._ensure_ledger( tmp_path / "l.jsonl", tmp_path )
    assert str( caught.value ).startswith( "BAD_SPEND_LIMIT" ) and not ( tmp_path / "l.jsonl" ).exists()
