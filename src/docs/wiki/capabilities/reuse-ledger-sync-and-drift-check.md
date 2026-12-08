---
capability: reuse-ledger-sync-and-drift-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_ledger_sync.LedgerDrift@f10299888b
  - lupin_mcp.reuse_ledger_sync.check_drift@6e320e49ac
  - lupin_mcp.reuse_ledger_sync.sync@ce22b8ba5c
  - lupin_mcp.reuse_ledger_sync.repo_root@ff2a7101c4
  - lupin_mcp.reuse_ledger_sync.repo_name_of@4154d04193
  - lupin_mcp.reuse_ledger_sync.host_checkout@4bd5365d6a
  - lupin_mcp.reuse_ledger_sync.check_repo@af183071ca
  - lupin_mcp.reuse_ledger_sync.main@1e4cdc04da
---
# Jev ledger sync and drift check

`lupin_mcp.reuse_ledger_sync` makes the INI key `external repo <name> jev token limit` the single source of a repo's Jev limit. It writes the ledger's limit row from the key and fails loud when the two differ. It sends nothing. The ledger itself is in [[reuse-token-ceiling-and-spend-ledger]]; the key is read by [[repo-tools-code-health-settings]].

## Rules
- `sync` creates a missing ledger with the key's limit, appends a new limit row when the limit differs, and leaves a matching ledger untouched. Earlier limit rows stay in the file. Nobody edits a limit row by hand.
- `check_drift` compares the ledger's latest limit row with the key and raises `LedgerDrift` on any difference, even one token. The message names the key, both numbers and the sync command.
- `check_repo` reads the key through `code_health_settings` and runs the check on the repo's ledger. A blank key is refused with the key named; there is no code default.
- `repo_root` finds lupin's root from the project root and any other repo's through `host_checkout`. The INI path key is not used, because it holds a container path.
- `host_checkout` returns the one `repo_root` that the repo's job registry rows give. No checkout, or more than one, is refused with `CodeHealthSettingError`; pass `--ledger` then.
- `repo_name_of( root )` is the inverse: the registered repo a checkout or worktree belongs to. A tree with the Lupin source layout is `lupin`. Any other is named by `checkout_repo_name` against `external repos`, so a renamed clone is found by its origin remote. Its ledger stays in the data folder named after its own folder.
- `main` is `python -m lupin_mcp.reuse_ledger_sync sync|check --repo <name>`. Exit 0 done, 1 drift, 2 refused.
- A packed live run checks the ledger it will read first, in `reuse_tools._packed_settings`. That is the repo's own, or the one `LUPIN_REUSE_LEDGER_PATH` names.
- The key checked is Lupin's for a Lupin tree, else that of the repo `repo_name_of` gives. A blank or bad key refuses the run with `BAD_SPEND_LIMIT`.
- A drifted key refuses the run with `LEDGER_DRIFT` before the ledger admits it. A missing ledger is refused later by `begin_run`.
- The installer's onboarding check (step ph1-s7 onward) is not wired yet.
