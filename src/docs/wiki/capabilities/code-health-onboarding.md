---
capability: code-health-onboarding
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.code_health_onboard.OnboardRefused@f2f22eb5a6
  - lupin_mcp.code_health_onboard.main@b8547cd500
  - lupin_mcp.code_health_onboard.plan@1876d7c789
  - lupin_mcp.code_health_onboard.plan_host@7b926fa1ab
  - lupin_mcp.code_health_onboard.check_name@d24dda5d6d
  - lupin_mcp.code_health_onboard.check_values@a04663b5bb
  - lupin_mcp.code_health_onboard.planned_values@8de6e74a22
  - lupin_mcp.code_health_onboard.settings_checkout@a584b1c398
  - lupin_mcp.code_health_onboard.host_checks@74eb54b4c2
  - lupin_mcp.code_health_onboard.new_rows@a018674f2b
  - lupin_mcp.code_health_onboard.compose_edit@38bf49870c
  - lupin_mcp.code_health_onboard.last_key@c463ad8e70
  - lupin_mcp.code_health_onboard.apply@074bdcf766
  - lupin_mcp.code_health_onboard.apply_settings@1fb1d1f8db
  - lupin_mcp.code_health_onboard.apply_host@e81c412702
  - lupin_mcp.code_health_onboard.write_pairs@58a74bd886
  - lupin_mcp.code_health_onboard.write_atomically@6bb3ab1d4d
  - lupin_mcp.code_health_onboard.final_check@8a2754a2e9
  - lupin_mcp.code_health_onboard.host_command@9e29278f9a
  - lupin_mcp.code_health_onboard.checkout_notes@a2b2e804b0
  - lupin_mcp.code_health_onboard.missing_wiki@0a68ea59dd
  - lupin_mcp.code_health_onboard.voice_failure@e045206ccb
  - lupin_mcp.code_health_onboard.build_index_report@796a7ba660
  - lupin_mcp.code_health_onboard.build_dry_run_report@a509fa7810
---
# Onboarding a repo to code health
`python -m lupin_mcp.code_health_onboard <name> --owner --manager --jev-token-limit --ceiling` (`main`); also `--set`, `--checkout`, `--part all|settings|host`, `--hooks`, `--switches`, `--dry-run`. Jobs are written switched off and hooks are not installed unless asked. It installs no cron. Exits: 0 done, 1 refused before any write, 2 stopped partway. `python -m lupin_mcp.code_health_offboard <name>` undoes it: see [[code-health-offboarding]].
- Checks first: `plan` and `plan_host` write nothing and raise `OnboardRefused`. `check_name` refuses `lupin`, `lupin-mobile` and bad forms. `plan` refuses a repo that already has keys or rows, and a planned value that is more than one line. Before any write it also runs the planned registry through the registry loader and the cron generator. Both raise `ValueError` for a registry they refuse. Before any write it also refuses a key or anchor defined twice in a settings file, which the writer would refuse partway. `check_values` runs the real setting readers and builds the index spec by path.
- `host_checks` (`all`, `host`) needs `install-cosa-voice.sh --check-only` to pass (`voice_failure` names what failed), main checkouts and both chain scripts. `settings_checkout` (`settings`) checks only that the path is absolute and named for the repo.
- `planned_values` fills every per-repo key; shadow-audit budgets copy `lupin-mobile` and its switch is `false`. The splainer lines `plan` writes for the shadow audit state the switch value written. For each budget, they also state whether it was copied from `lupin-mobile` or set with `--set`. `new_rows` copies that repo's registry rows. `move_to_free_time` moves the vector refresh to a free time before 23:00, and `stale_set_title` names the title that mints queued. `compose_edit` copies its data mounts and search root into both servers.
- `apply` runs `apply_settings` (`all`, `settings`): keys and switches (`write_pairs`, placed by `last_key`), registry rows, and in `all` the compose file. The other host's server mounts are added by hand. The registry was already checked by `plan`, so it is written without a second check. `write_atomically` replaces a file whole.
- `apply` then runs `apply_host` (`all`, `host`): data folders, the Jev ledger and its drift check, then, with `--hooks`, the git hooks. A hooks folder the repo tracks is left alone and the action is printed.
- `final_check` reads everything back from disk; `settings` skips it and prints `host_command`, with placeholders for that host's variables.
- `plan_host` refuses until every key and row is there and the data root's parent folder exists. `plan` in `all` refuses a compose mount outside the data folder this host's jobs write.
- `checkout_notes` prints what the index reads, a missing wiki and a reuse gate with no `since` commit. `missing_wiki` finds a wiki with no capability page, for which `all` writes the librarian switch `false`; `--switches off`, the default, writes every switch `false`.
- A dry run prints `build_dry_run_report`: every key, value, switch, row and folder, then `build_index_report`'s definition and `test_*` file counts.
