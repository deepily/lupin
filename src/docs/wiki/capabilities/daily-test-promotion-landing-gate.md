---
capability: daily-test-promotion-landing-gate
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.daily_test_promotion.is_docs_only@83a71171e5
  - lupin_mcp.daily_test_promotion.landing_gate@bdf1a8b696
---
# Daily test promotion landing gate

The rule "hourly, code changes only" for the landing runs of [[daily-test-promotion]] (Rick, 2 December 2026). The host watcher asks it before it starts a run for a new branch tip.

## What it does
- `is_docs_only( path )` is True for a repo-relative path under `src/docs/`, `src/rnd/`, `src/cosa/rnd/`, `io/`, `history/`, `todo-history/` or `src/cosa/history/`.
- It is also True for `history.md`, `TODO.md` and `src/cosa/history.md`. A markdown file anywhere else is code to it.
- `landing_gate( root, branch, state, now_epoch, min_gap )` returns `( verdict, sha, wait_seconds, detail )`. The verdict is `skip`, `wait` or `promote`.
- It answers `skip` when a promoted sha is stored, at least one path changed since it, and every changed path is docs-only.
- The changed paths come from `docs_only_diff.changed_files`. A diff that raises counts as code, so the gate answers `promote` or `wait`.
- It answers `wait` when `last_promoted_at` in the state is an integer under `min_gap` seconds ago (default 3600). `wait_seconds` is the time left.
- Skip is decided before wait, so a docs-only tip is set aside at once. Anything else, including no stored sha, answers `promote`.
- `main --landing-gate [--min-gap N] [--now EPOCH]` prints those four fields on one line and returns 0. It reads `state.json` and writes nothing.

## How the watcher uses it
- `bounce-watcher.sh` passes `BOUNCE_WATCHER_PROMOTE_MIN_GAP_SECS` (default 3600) and its own clock. On `skip` it writes the tip to `watched-tip` and starts nothing.
- On `wait` it starts nothing, and a later poll starts the newest tip once the hour is up. Any other answer is logged as an error and starts nothing.
- Retries of the same tip, Run now, boot and the 18:00 entry never ask the gate.

## Invariants
- The hour counts from the last real deploy by any trigger: `conclude` stores `last_promoted_at` on every promoted result. A run that deployed nothing starts no hour.
