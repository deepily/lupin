---
capability: worktree-lifecycle
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.seat_worktree.provision_seat_worktree@3fdaeca833
- cosa.utils.claude_trust.trust_tree@289024e0ea
  - cosa.utils.worktree_artifacts.provision_worktree_artifacts@fd62ae8430
  - cosa.agents.shared.worktree_context.WorktreeContext@9da0f9e58e
  - cosa.agents.shared.worktree_context.has_dangling_git_link@e5e3ce902c
  - cosa.agents.shared.seat_teardown.retire_seat_worktree@dd06d0a3d6
  - cosa.agents.shared.worktree_reaper.drain_then_remove@3d4638ca10
  - cosa.agents.shared.worktree_reaper.reconcile_worktrees@8dd1668d4b
  - cosa.agents.shared.worktree_reaper.sweep_merged_branches@02e1d8c83d
  - cosa.agents.shared.worktree_refusal_ledger.report_refusals@08e4b0b1dd
  - cosa.agents.shared.worktree_straggler_tickets.sync_straggler_tickets@197e32f45b
---
# Worktree lifecycle

Git worktrees are made for each spawned seat and for each BFE or TFE job. They are removed by the seat teardown, the reaper and the arbiter's janitor. Seat trees live under the main checkout's `.claude/worktrees`. The job sandbox root is an INI value that ships as `.claude/worktrees`. The fix pipelines that use them are [[fix-expediter-bfe]] and [[fix-expediter-tfe]]. The janitor runs inside the [[heartbeat-arbiter]].

## Making a tree
- `provision_seat_worktree` runs `provision-seat-worktree.sh`. That script adds `.claude/worktrees/seat-<slug>` with `git worktree add --detach` at the main checkout's HEAD and locks it as `lupin-seat:<seat name>`. With `base_tree`, a run's tree, the seat tree is cut from that tree's head. A run's tree may be its own repository. The spawner then passes `script_root`, so its own checkout's script runs. A tree already at the seat's path is not reused: the status is `leftover` and it is named in `leftover_tree`.
- It reuses a registered tree but answers `occupied` when a process has its working directory inside, or the tree is dirty with no newer memento. `spawn_sessions` then tries the next index.
- `claude_trust.trust_tree` marks one folder trusted in an account's `.claude.json`, keeping every other entry. The spawner and the reuse harness call it for run profile trees. If provisioning fails, the seat runs in the spawn's own work directory.
- `provision_worktree_artifacts` symlinks `node_modules`, `src/scripts/cloud-run.env` and the Terraform providers cache from the main checkout. Nothing else is linked, and a missing source is reported but does not fail the script.
- `WorktreeContext` is an async context manager that BFE and TFE use. It adds `<sandbox root>/<job id>` from the base ref, raises `WorktreeCollisionError` if that path exists, and then links the venv and artifacts. When `auto cleanup` is on and the reaper refuses the folder as `broken_or_not_a_worktree`, `has_dangling_git_link` decides what happens next. Only a folder whose `.git` file points at a missing git record is deleted. Any other folder is left in place. While the job runs, it locks the sandbox's git record with the reason `lupin-job:<job id>`. A host `git worktree prune` skips a locked record, and a tree made in the container would otherwise read as missing. A failed lock only logs a warning, and exit unlocks the record first.
- The INI ships `cosa worktree enabled` true and `auto cleanup` false. So these job trees stay after exit, and the exit never swallows the caller's exception.

## Retiring a seat's tree
- `retire_seat_worktree` keeps the tree if it is the main one or lacks this seat's lock. It also keeps it if the seat is still alive after the wait, 10 seconds by default and 120 from the SessionEnd hook. It keeps it with uncommitted work, an unmerged branch, or other ignored files. Build artifacts, mirrored mementos and the tree's own run output do not count: `tmp/`, `io/test-suite/`, `io/swe-team/`, `io/claude_code_hooks/`, `src/docs/index/`, `.claude-session.md`.
- Otherwise it unlocks and runs `git worktree remove` without force, re-locking on failure. A seat tree is detached, so usually there is no branch. A merged, unprotected branch is deleted with `git branch -d`. If the other door removed the tree during the wait, it returns `removed` true. A directory that is gone while git still registers it is kept as `tree_missing`. If `git worktree list` fails, it is kept as `worktree_list_failed`.
- The SessionEnd hook runs it detached for a seat under `.claude/worktrees/`, but not on clear or compact.
- `dismiss_sessions` calls it after a reap, through an adapter that puts the seat's directory first and its session name second.

## Reaper and janitor
- `drain_then_remove` puts a detached HEAD on a `wt-rescue/` branch and commits a dirty tree as a WIP commit. Before removal it stamps the branch with its manager when one can be found. The archive row then routes to that manager. It then runs `git worktree remove`, and refuses on ignored files unless given an evacuation root. The same three classes (artifacts, run output, mirrored mementos) are exempt there.
- `reconcile_worktrees` supplies that root, `io/worktree-evacuated`. It skips the main tree, trees outside the sandbox, live seats, trees a live process has as its cwd, and recently active trees. It also skips a lock that is neither a seat's nor a job's `lupin-job:` lock. A job lock counts as stale once its tree has been idle past the age threshold, because no liveness probe exists. The janitor unlocks that tree, drains it, and locks it again if it was not removed.
- An unmerged branch is archived under `refs/archive/<date>/`. Archive refs and evacuation folders older than 14 days are deleted.
- The janitor ships on, with a 6 hour age threshold and the repos `lupin`, `lupin-mobile` and `planning-is-prompting`. It runs each poll.
- `report_refusals` records refused trees in `io/worktree-janitor/refused.json`. `sync_straggler_tickets` opens a P3 task after 24 hours of refusal.
