---
capability: reuse-run-harness-worktree
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.worktree.Worktrees@5f5578fd0f
  - lupin_mcp.reuse_harness.worktree.Worktrees.create@cae788791c
  - lupin_mcp.reuse_harness.worktree.Worktrees.create_plain@430e6597fd
  - lupin_mcp.reuse_harness.worktree.Worktrees.remove@85ce534c12
  - lupin_mcp.reuse_harness.worktree.Worktrees.client_files@5272040b38
  - lupin_mcp.reuse_harness.worktree.Worktrees.exists@9bb45c96b6
  - cosa.utils.command_runner.run_command@a5842b2004
---
# Reuse run harness: the worktree

This page covers the tree each run builds in. See [[reuse-run-harness]] for the run.

## What a run is given
- `create` cuts a detached tree at the frozen sha under `.claude/worktrees/`. It commits the starting state as the start commit, `refs/worktree/start`, and locks the tree with `lupin-run:<run id>`.
- The starting state also applies the arm's removals and scrubs, and adds the clean build plan and the notes folder ([[reuse-run-harness-start-tree]]). A search word left outside its keep list is `START_LEAKS`, and nothing is committed. Any failure removes the tree.
- It runs the shared venv and artifact provisioners. A provisioner that does not answer `ok` removes the tree and refuses with `WORKTREE_NOT_READY`.
- It writes the ids of the start's `deselect` list whose file is in the tree to `src/start-state-deselected.txt`, one a line. It writes no file when none is. Then `src/conftest.py` leaves those tests out of the unit tier.
- `create_plain` cuts and provisions a detached tree at a commit and changes nothing else in it: no start commit, no lock, no removals. It is the plain tree the start-reds measure compares against ([[reuse-run-harness-start-reds]]). It refuses a taken path with `WORKTREE_EXISTS`, and removes the tree on any failure, as `create` does.
- It leaves only the host's files (`HOST_FILES`) in `src/lupin_app/static`, the client folder, then removes the arm's paths. The one change to the host files: the login page's fallback leads to `/app/notifications`.
- No arm keeps a test or a capability page about the current client. `REMOVED_REF` lists those removed by their content. The arm's removals also take the named fixtures that hold the client's names, and their tests.
- The wiki index loses each entry for a page the tree does not have. The table of counts by source file loses each entry for an absent file.
- A kept file that names a client module outside the host is `START_LEAKS`, unless it is a server test or in `CLIENT_KEEP`.
- It sets `cj flow persistence keep mock jobs = true` in the tree's settings file. Unless one line sets that key, to `false`, it refuses with `WORKTREE_NOT_READY`. It sets `prediction engine enabled = false` under the same rule.
- A picture, video, PDF or archive left in the start commit is `START_LEAKS`.
- The start commit has no parent, so a seat is sent no history. `refs/worktree/frozen` names the commit it was made from, and the tamper check reads it.
- A commit lacking a host file, or holding that fallback other than once, is `WORKTREE_NOT_READY`. A remove path that leaves the tree is refused. A remove path that is a symlink is deleted itself, and what it names is kept.
- The arm without the tools has no `.claude/skills/reuse-reviewer` folder, plugin or reuse wiki pages.

## What it keeps
- The tree stays after the run, because the scorer reads the client the run built; its lock keeps the janitor off it. `remove` drops it, locked or not, for a dry run and for the host check ([[reuse-run-harness-host-check]]).
- `client_files` lists every file in the client folder, which the run compares with the host.
- `run_command` is the shared command runner, `cosa.utils.command_runner.run_command`; `reuse_harness.commands` hands it on under its own name. It answers 127 for a command that cannot start or runs out of time. With `stdout_only` it returns standard output exactly as printed. With `split` it returns the code, standard output and standard error apart, both as printed, and `split` wins over `stdout_only`. Under `split` the 127 error line is on standard error.

## Don't
- Don't link `src/conf/keys` or `.env` into a run's tree. A key a run needs is given by environment.
