---
capability: seat-teardown-and-liveness
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.shared.seat_teardown.main@47b8bf9ed8
  - cosa.agents.shared.seat_teardown.summarise_outcome@8be37bcfb4
  - cosa.agents.shared.seat_teardown.teardown_notice@6a91f637ac
  - cosa.agents.shared.worktree_reaper.seat_is_alive@e070303306
  - cosa.agents.shared.worktree_reaper.live_process_cwds@f237252ada
  - cosa.agents.shared.worktree_reaper.cwd_inside@f7f0efddaa
  - cosa.agents.shared.worktree_context.WorktreeCollisionError@0f0064309e
  - cosa.utils.main_checkout.main_checkout_of@a5013b0b01
  - cosa.utils.main_checkout.run_git@2753931b0f
- cosa.utils.main_checkout.git_in@b4ffedbef2
---
# Seat teardown and liveness

A seat removes its own worktree and merged branch when it ends. The janitor uses the same liveness test to decide whether a seat-locked tree is still in use. See [[worktree-lifecycle]].

## What it does
- `seat_teardown.main` is the command line door for the session-end hook. It takes `--path`, `--seat` and `--wait-seconds`.
- `main` prints the teardown result as one JSON line and exits 0 whatever the verdict. A kept tree is a report, not a failure.
- `summarise_outcome` cuts a teardown result's `ignored_blockers` and `errors` to a count and the first ten entries, and keeps every other key. A non-dict result is returned as it was.
- `teardown_notice` returns one sentence naming each seat whose tree was kept, with its reason and path.
- `teardown_notice` returns `None` when every tree was removed or was never a seat tree.
- `live_process_cwds` reads `/proc` once and returns the set of working directories of live processes.
- `cwd_inside` is true when any of those directories is the path itself or below it. A sibling with a similar name does not count.
- `seat_is_alive` is false only when tmux reports the session absent and `/proc` was readable. No process may stand inside the tree.
- `main_checkout_of` names the main checkout that owns a path, from the parent of git's common dir. It answers `None` when git cannot say or the runner raises. Teardown and seat provisioning both ask it.
- `run_git` runs one git command and captures its text output, with a ten second default limit. `main_checkout_of` uses it, and so do the stamp helpers of [[worktree-straggler-tickets]], which pass their own sixty. An optional `env` dict is laid over the inherited environment. Optional `encoding` and `errors` pass to `subprocess.run`. The reaper's `_default_run` and the spawner's `default_runner` call it too.
- `git_in` runs one git command in a repo and returns the exit code and stdout, with no time limit. The cron switch commit check uses it.
- `WorktreeCollisionError` is raised when the target worktree path already exists on entry.

## Invariants
- Liveness fails closed. Any error, or an unreadable `/proc`, reads as alive and the tree is kept.
- Teardown keeps a tree with uncommitted edits, ignored data files or commits the working branch lacks.
- It removes a clean, merged tree without `--force`, and deletes its branch with `git branch -d`.
