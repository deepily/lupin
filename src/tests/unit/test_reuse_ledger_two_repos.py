"""
Each repo's Jev spend ledger: where Lupin's is written, and a second repo's.

Lupin's path is a literal, written before the sync read a job row. Data folders are temporary.
"""
from lupin_mcp import reuse_ledger as rl
from lupin_mcp import reuse_ledger_sync as sync_mod
from tests.unit.test_reuse_ledger_sync import config, limit       # noqa: F401  (fixtures)


def test_lupins_ledger_is_written_in_lupins_data_folder( config, limit, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path ) )
    ( tmp_path / "lupin" ).mkdir()
    assert sync_mod.main( [ "sync" ], config ) == sync_mod.EXIT_OK
    assert rl.AccountLedger( tmp_path / "lupin" / "jev-spend-ledger.jsonl" ).limit_tokens() == limit
