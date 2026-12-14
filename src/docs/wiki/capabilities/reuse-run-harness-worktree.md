---
capability: reuse-run-harness-worktree
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.worktree.Worktrees@54ae72431f
  - lupin_mcp.reuse_harness.worktree.Worktrees.create@1f8b63b0d8
  - lupin_mcp.reuse_harness.worktree.Worktrees.remove@0d83c693c1
  - lupin_mcp.reuse_harness.worktree.Worktrees.client_files@5272040b38
  - lupin_mcp.reuse_harness.worktree.Worktrees.exists@9bb45c96b6
  - cosa.utils.command_runner.run_command@a5842b2004
---
# Reuse run harness: the worktree

This page covers the tree each run builds in. See [[reuse-run-harness]] for the run.

## What a run is given
- `create` cuts a detached tree at the frozen sha under `.claude/worktrees/`.
- It runs the shared venv and artifact provisioners. A provisioner that does not answer `ok` removes the tree and refuses with `WORKTREE_NOT_READY`.
- It leaves only the host's files (`HOST_FILES`) in `src/lupin_app/static`, the client folder, then removes the arm's paths. The one change from the commit: the login page's fallback leads to `/app/notifications`.
- A commit lacking a host file, or holding that fallback other than once, is `WORKTREE_NOT_READY`. A remove path that leaves the tree is refused. A remove path that is a symlink is deleted itself, and what it names is kept.
- The arm without the tools has no `.claude/skills/reuse-reviewer` folder.

## What it keeps
- The tree stays after the run, because the scorer reads the client the run built. `remove` is for a dry run and for the host check ([[reuse-run-harness-host-check]]).
- `client_files` lists every file in the client folder, which the run compares with the host.
- `run_command` is the shared command runner, `cosa.utils.command_runner.run_command`; `reuse_harness.commands` hands it on under its own name. It answers 127 for a command that cannot start or runs out of time. With `stdout_only` it returns standard output exactly as printed. With `split` it returns the code, standard output and standard error apart, both as printed, and `split` wins over `stdout_only`. Under `split` the 127 error line is on standard error.

## Don't
- Don't link `src/conf/keys` or `.env` into a run's tree. A key a run needs is given by environment.
