---
capability: daily-test-promotion-landing-gate
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.daily_test_promotion.is_docs_only@83a71171e5
  - lupin_mcp.daily_test_promotion.landing_gate@300edcd766
  - lupin_mcp.daily_test_promotion.parse_windows@0f760dcaaa
  - lupin_mcp.daily_test_promotion.window_bounds@e23c3873e0
  - lupin_mcp.daily_test_promotion.landed_at@7e46f7fd29
  - lupin_mcp.daily_test_promotion.clock@197bb20582
  - lupin_mcp.daily_test_promotion.config_manager@3361b0d699
  - lupin_mcp.daily_test_promotion.gate_line@d661420024
---
# Daily test promotion landing gate
The rule "at fixed windows, code changes only" for the landing runs of [[daily-test-promotion]]. Rick ruled on 2 December 2026 that a new tip goes at 10:00, 13:00, 16:00 and 19:00, not hourly. The host watcher asks the gate before it starts a run for a new branch tip.

## What it does
- `is_docs_only( path )` is True for a repo-relative path under `src/docs/`, `src/rnd/`, `src/cosa/rnd/`, `io/`, `history/`, `todo-history/` or `src/cosa/history/`.
- It is also True for `history.md`, `TODO.md` and `src/cosa/history.md`. A markdown file anywhere else is code to it.
- `landing_gate( root, branch, state, now_epoch, zone, windows )` returns `( verdict, sha, wait_seconds, detail )`. The verdict is `skip`, `wait` or `promote`.
- It answers `skip` when a promoted sha is stored, at least one path changed since it, and every changed path is docs-only.
- The changed paths come from `docs_only_diff.changed_files`. A diff that raises `RuntimeError` counts as code, so the gate answers `promote` or `wait`.
- The windows come from the INI key `test promotion windows`, read by `parse_windows`, in the zone of `app timezone`.
- `window_bounds` gives the latest window at or before now and the next one. Before 10:00 the latest is yesterday's 19:00.
- `landed_at` gives when the tip landed: the branch's newest reflog entry, or the commit date when the reflog is unreadable or names another commit.
- It answers `wait` when the tip landed after the latest window. `wait_seconds` runs to the next window, and `clock` writes the times in its detail as HH:MM.
- Skip is decided before wait, so a docs-only tip is set aside at once. Anything else, including no stored sha, answers `promote`.
- `main --landing-gate [--branch B] [--now EPOCH]` prints those four fields on one line through `gate_line` and returns 0. It reads `state.json` and the configuration, built by `config_manager`, and writes nothing. When `LUPIN_CONFIG_MGR_CLI_ARGS` is unset it first adds the job registry's bootstrap settings.
- When there is no branch to name, or a key is missing or unreadable, `gate_line` prints `refuse - 0 <why>`.

## How the watcher uses it
- `bounce-watcher.sh` passes its own clock. On `skip` it writes the tip to `watched-tip` and starts nothing.
- On `wait` it starts nothing and logs the tip once. The first poll at or after the next window starts the newest tip.
- On `refuse` it logs the reason once and starts nothing. Any other answer is logged as an error and starts nothing.
- A retry of the same tip ignores `skip` and `wait`, but `refuse` stops it too. Run now, boot and the daily cron entry never ask the gate.

## Invariants
- A tip landing at 10:30 goes at 13:00, and one landing at 12:59 goes at 13:00 too.
- A host that was off at a window promotes at its first poll after boot.
- `last_promoted_at` is still stored on every promoted result, but the gate no longer reads it.
