---
capability: workbench-sync
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.workbench_sync.update_command@29c70e27b3
  - lupin_mcp.workbench_sync.refresh_command@c05fffcc76
  - lupin_mcp.workbench_sync.call_wrapper@7551450b65
  - lupin_mcp.workbench_sync.push_and_update@c84811bdfc
  - lupin_mcp.workbench_sync.sync@931fc3612a
  - lupin_mcp.workbench_sync.decide@08c2e49f40
  - lupin_mcp.workbench_sync.run@11b523ab0a
  - lupin_mcp.workbench_sync.main@48fab91bbc
---
# Workbench sync
`lupin_mcp.workbench_sync` brings the test VM's workbench copy to the working tip and refreshes its search index. The workbench copy is a second Lupin checkout on the VM, beside the promoted platform copy. Kernel work happens there, and reuse search on the VM reads its index.
- The VM holds no git credentials, so commits travel as a git bundle. The job writes its own bundle, separate from a deploy's, and copies it with `lupin-vm.sh push-file` ([[vm-access-and-dm-daily-check]]).
- The job is off until the INI key `cron job workbench-sync enabled` is true. Nothing schedules it: it runs only when someone presses Run now on the background jobs page, or runs it by hand. `--trigger` also accepts `cron`, `boot` and `landing`.
- `decide` picks the head of the branch the main checkout has out. A stored synced sha equal to the pick ends the run before any VM call. A VM that is not running is skipped and never started, and a state that cannot be read is a failure.
- `sync` holds the job's run lock over the push, the fast-forward and the refresh. It reports `carried` when another run holds that lock or another index build holds the build lock.
- `push_and_update` points `refs/workbench/tip` at the sha, outside `refs/heads`, bundles it, copies it, and updates the workbench copy, stopping at the first failed call.
- `update_command` fast-forwards only, with git under sudo, and gives the workbench `.git` back to uid 1001 on every exit. It only reads the platform copy.
- That command exits 10 with no workbench checkout and 11 on uncommitted tracked edits. It exits 12 when HEAD is not an ancestor of the fetched tip and 13 when the platform copy's INI lacks the repo's keys. It exits 14 when the fast-forward fails. None of them moves the workbench HEAD.
- `refresh_command` runs the platform copy's `reuse-vector-refresh.sh` against the workbench copy with `--force`, which skips the once-a-day rule. It adds the paths and settings a non-interactive ssh shell lacks.
- `call_wrapper` makes one `lupin-vm.sh` call with a per-kind timeout and returns the last lines of each stream, credentials replaced. A call that cannot start or times out returns 127.
- `run` writes the job summary, and `state.json` only when a commit reached the workbench copy with a current index. `main` exits 0 for synced, up to date, skipped or put off, and 1 for any failure.
