---
capability: reuse-shadow-audit-wiring
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_shadow.read_ceiling@f9a3749c69
  - lupin_mcp.reuse_shadow.read_lifetime_limit@e0a5bac976
  - lupin_mcp.reuse_shadow.read_weekly_cap@e3582909d5
  - lupin_mcp.reuse_shadow.read_budgets_enabled@4468582317
  - lupin_mcp.reuse_shadow.read_switched_on@ba94dc218a
  - lupin_mcp.reuse_shadow.check_lifetime_limit@398d8ce680
  - lupin_mcp.reuse_shadow.live_capacity@2f5d41e0db
  - lupin_mcp.reuse_shadow.audit_inputs@d02f6f2200
  - lupin_mcp.reuse_shadow.queue_lookup@3d662b9b07
  - lupin_mcp.reuse_shadow.sweep_of@d90e92afdd
  - lupin_mcp.reuse_shadow.drain@cf41c6dca6
  - lupin_mcp.reuse_shadow.cron_lines@590f5bc496
  - lupin_mcp.reuse_shadow.cron_tag@2c9ef413d8
  - lupin_mcp.reuse_shadow.main@114d976d02
---
# Reuse shadow audit wiring

`lupin_mcp.reuse_shadow` connects the shadow audit ([[repo-tools-candidate-shadow-audit-queue]]) to the live lookup and gives the drain a command line and a cron job. The audit is per repo. Each repo has its own five keys, `external repo <name> reuse shadow audit ...` (`code_health_settings.SHADOW_KINDS`). It also has its own queue, ledger, job row and cron tag. The repo comes from `reuse_ledger_sync.repo_name_of`: Lupin for the Lupin layout, else the checkout's data folder name. A repo's audit is off until its `… reuse shadow audit enabled` is true. `read_switched_on( repo )` reads it, and absent or blank is off. Each key is read fresh on every use, with no default and no Python constant. Lupin's five global `reuse shadow audit ...` keys stay, equal to its own, for processes started before 5 Dec 2026. They go after the next fleet re-spin. A missing, blank or garbled value refuses with a named error. It is never read as unlimited or as false.

## Queueing
- `check_exists_impl` offers each served lookup to `queue_lookup` with the checkout's repo name. So a repo's lookups queue exactly when its own switch is on. A queue failure goes to stderr without changing the answer ([[reuse-tools-question-entry-points]]).
- `queue_lookup( …, repo )` returns the queue id. It returns None when that repo's audit is off, the lookup is not sampled, or it is not a plain shortlist answer. Sweep-only, test-including, pair and excluded lookups are never queued. Neither is a lookup whose candidate stage failed.
- `audit_inputs( receipt )` reads the queue's fields from a stored receipt: need, language, generation, index sha and the live verdict with its candidate ids. It returns None for anything but a plain `check_exists` shortlist answer, which is how `queue_lookup` decides.
- The queued need is the receipt's query, which the redactor has already cleaned.
## Draining
- Each reader takes the repo. `read_ceiling` returns the token ceiling from `… reuse shadow audit max tokens per drain`. A missing, blank, non-numeric or zero value raises `AUDIT_CEILING_UNSET`. `read_lifetime_limit` (`… reuse shadow audit lifetime token limit`) and `read_weekly_cap` (`… reuse shadow audit weekly cap`) read the same way through `_read_positive`. They raise `AUDIT_LIFETIME_UNSET` and `AUDIT_WEEKLY_CAP_UNSET`.
- `read_budgets_enabled` reads `… reuse shadow audit budgets enabled`, exactly true or false. True applies the lifetime limit and the weekly cap. False reads and checks neither, the drain logs one line saying the budgets are off, and the per-drain ceiling still applies. Anything else raises `AUDIT_BUDGETS_SWITCH`.
- `check_lifetime_limit( ledger, limit, ceiling, repo )` runs before any sweep. It adds up the `shadow-audit-` runs in the repo's own Jev spend ledger with `held_by_prefix`. It raises `AUDIT_LIFETIME_REACHED` when that total plus the drain ceiling would pass the limit. A ledger it cannot read raises `AUDIT_LEDGER_UNREADABLE`. A refused drain spends nothing, leaves the queue alone and logs `drain refused`.
- `live_capacity( ledger )` runs `reuse_ledger.account_capacity` with the audit ceiling and weekly cap read from the drain's keys. The two cannot drift apart. `reuse_ledger` holds no audit constant.
- `sweep_of( ctx_factory, ask )` builds the sweep function. Each sweep gets a fresh packed context and its own run name. It returns the verdict, the shortlist ids in the sweep's order, and the tokens in plus out. An uncertain verdict also carries its cause and every cause. An error answer raises `AUDIT_SWEEP_REFUSED`.
- `drain` runs the queue through `run_pending` under that ceiling and returns its result with `spent_tokens` and `stopped_by`. An `on_failure` callback, when given, gets the item id and the exception of each failed item. It also stops at the weekly cap it is given. That is the INI value, or none when the budgets are off. The cap counts the last seven days, and `stopped_by` then reads `weekly_cap`. Known-miss items drain first, so a week with four known misses leaves no sample audits.
- The live drain needs the pack size variable, or it raises `AUDIT_NEEDS_PACKED`.
## Command and cron
- `cron_lines` builds a daily line at 11:37 and a reboot line. Both run `src/scripts/reuse-shadow-audit.sh` and end with the repo's tag, `cron_tag( repo )`. That is `# reuse-shadow-audit-lupin` for Lupin and `# reuse-shadow-audit-lupin-mobile` for the mobile app. Each equals its registry row's `cron_tag`. Crontab matching compares line endings, so neither repo's `--status` or `--uninstall` touches the other's lines.
- `main` names the repo from `--root` and reads only that repo's keys. Registry job `shadow-audit-lupin-mobile` runs it on the mobile checkout (`REUSE_SHADOW_AUDIT_ROOT`), switched off until a person installs its line. `main` drains once by default and logs the cause of each failed item. `--print-install` shows the lines. `--install` is retired and prints the `cron_generate` command; `--uninstall` and `--status` use the librarian's locked crontab editor.
- Exit 0 means the drain ran or an install worked. Exit 1 means an install was refused, or the drain audited nothing and at least one item failed. Exit 2 means a named error, such as a missing ceiling or a drain that would pass the lifetime limit. Exit 3 means the job is switched off.
