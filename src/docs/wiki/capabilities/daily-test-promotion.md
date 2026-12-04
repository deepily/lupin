---
capability: daily-test-promotion
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.daily_test_promotion.run_command@9e705ec3f1
  - lupin_mcp.daily_test_promotion.Vm@96bd869760
  - lupin_mcp.daily_test_promotion.app_zone@e031c76b17
  - lupin_mcp.daily_test_promotion.due@3f37e475b2
  - lupin_mcp.daily_test_promotion.row_payload@cf410502a3
  - lupin_mcp.daily_test_promotion.pick_sha@133bd46536
  - lupin_mcp.daily_test_promotion.with_ref@69ca916877
  - lupin_mcp.daily_test_promotion.holds_commit@8459d49b48
  - lupin_mcp.daily_test_promotion.deploy_and_smoke@b7375d926e
  - lupin_mcp.daily_test_promotion.behind_state@7a0a16ad66
  - lupin_mcp.daily_test_promotion.stale_due@5a11d4c356
  - lupin_mcp.daily_test_promotion.promote@d08ecd24d9
  - lupin_mcp.daily_test_promotion.settle@dddce7473b
  - lupin_mcp.daily_test_promotion.name_login@86491cb229
  - lupin_mcp.daily_test_promotion.decide@73bc23b532
  - lupin_mcp.daily_test_promotion.conclude@b736ace8f9
  - lupin_mcp.daily_test_promotion.run@675b82cbe9
  - lupin_mcp.daily_test_promotion.main@310cf6151b
  - lupin_mcp.daily_test_promotion.registry_owner@47fddd468a
---
# Daily test promotion

`lupin_mcp.daily_test_promotion` moves the newest merged build to the cloud test VM and smokes it. A new landing on the working branch goes at the next promotion window, with a daily run as the backstop. It is the registry job `test-promotion`, run through `cron-job.sh` and `job_run`, and its switch `cron job test-promotion enabled` ships false.
## One run
- A run starts from the host watcher, from the 18:00 cron entry or from Run now. The watcher `bounce-watcher.sh` asks every 60 s for the branch tip (`--tip`), so merges, fast forwards and cherry-picks all count. A new tip first asks [[daily-test-promotion-landing-gate]], then starts `cron-job.sh test-promotion landing`. So the job summary tells it from a press of Run now. While `run.lock` is held it starts nothing, so landings made during a run collapse into one. The last tip started is in `watched-tip`. A run that failed or rolled back on the VM, or found no sha stamp, waits for the tip to move. A run deferred by a busy VM or a held lock names its sha in `deferred-tip` and is tried again after 5 minutes. A run that did not reach the VM is retried too, with `unreachable` after the sha. Its wait starts at 5 minutes and doubles, up to one hour. One tip is retried at most 24 times. `deferred-retries` holds the count. At the cap the watcher logs one line and removes `deferred-tip`, and the 18:00 entry is the backstop. A new tip starts the count again. It polls only where the crontab holds `# test-promotion` and the side-services switch is on. A changed watcher needs `systemctl --user restart lupin-bounce-watcher`. Inside a run, `run` takes a lock, then asks `due`. A cron, hand or landing entry is always due. A boot entry runs only when no attempt follows the latest 18:00 slot. A boot that finds the slot served writes a skipped attempt, mode `caught-up`, to the job summary. It leaves `state.json` alone, so the silence rule sees the boot ran. `job_cron.cron_last` finds it in the zone `app_zone` reads from the `app timezone` key.
- `pick_sha` takes the tip of the working branch. That is the branch the main checkout has out, `--branch current`. It is the default and the registry's argument, so a newer stray `wip-*` branch is never taken. It refuses `--branch auto`, a detached HEAD and a missing branch, with a message naming the case. The run then fails at stage `pick-branch` with no VM call. A stored `last_promoted_sha` equal to the tip ends the run with no VM call.
- Otherwise `decide` starts the VM if it is not running and reads the sha it runs. That is the first field of the first output line that starts with a 40-digit sha. The wrapper's own `[lupin-vm] + ...` echo line is skipped. An equal sha ends the run. The command is `cat` of the stamp followed by `|| true`, so a non-zero exit means the VM was not reached. A VM that answers with no sha is `vm-no-stamp`: nothing is deployed, the run fails and is not retried. A busy or unknown test server defers it. The VM goes back to its earlier power state.
## Deploy and rollback
- `promote` points one fixed ref, `refs/promote/test`, at the pick, runs `lupin-vm.sh deploy` on it, then smokes. `with_ref` leaves the ref there. It is outside `refs/heads`, so no branch is made and the branch guard has nothing to judge. On the VM the checkout is the branch `promote/test`. `deploy` hands `push-dist` the commit read from the code bundle. `push-dist` builds in a detached tree at it under `.claude/worktrees/`, stamps that commit and removes the tree, so a landing mid-run changes nothing. With no commit it ships this checkout's `static/dist`. A failed `npm run build` is tried once more, and both attempts reach the failure file. With no `npm` on `PATH`, as under cron, it uses the highest version under `~/.nvm`.
- The smoke is the VM's own post preflight plus a venue-idle read. The tester login is checked on the VM from its own secret files, so this job holds no credential.
- A failed deploy or smoke redeploys the sha the VM ran before the deploy, then smokes again. A previous sha this checkout lacks makes the rollback fail, and the row says so. `Vm.record` writes each failed wrapper call to a new file in `io/jobs/test-promotion/failures/`. Time, step and sha name it. It holds the exit code, command and both output streams. A rollback's steps carry a `rollback-` prefix. An unknown test server is a failed read and a busy one is not. Nothing rewrites or prunes the folder. A file that cannot be written is named in the result, and the rollback goes on. First, `redact_output` replaces this host's credential values and Jev key, values under credential names, and URL passwords. A bare unnamed secret from the VM stays. A `git` step that raises writes no file. A deploy that exits 0 after warning `push-dist FAILED` is saved the same way.
- A lapsed gcloud login: `Vm.record` marks it and `name_login` turns `vm-unreachable` and `deferred` into `gcloud-login-expired`, naming `gcloud auth login`, and [[gcloud-login-check]] starts that run again. `rollback-failed` keeps its name and only adds the lapse to its detail.
- Every deploy passes `--discard-vm-changes`, so the wrapper saves the VM's local changes as a patch and discards them. `Vm.deploy` collects each patch path printed after `VM_DIRTY_SAVED:`, and `settle` names them in the detail. A rollback's deploy adds its own patch without erasing the first. A deploy that prints `VM_DIRTY_REFUSED:` changed nothing, so it is `refused-vm-tree-dirty` with no rollback. Its detail says the wrapper did not take the flag. It asks a person to commit or discard the files on the VM.
## Rows
- `main` gets the failure-row owner from `registry_owner`, the registry's `test-promotion` owner as a store persona key, unless `--owner` is given. A registry with no such entry raises `ValueError`. A `--check` run files no row and needs no owner. `--landing-gate` prints the gate's answer and writes nothing.
- `conclude` writes the job summary and the state, and files at most one row through `row_payload`, at priority P5. A promoted result also stores `last_promoted_at`. The store lets a worker file only at P5, and a manager raises it. The key names the kind and the sha, so a repeat is one row. Kinds are failed, rollback-failed, vm-unreachable, vm-no-stamp, login-expired, vm-dirty and stale. The vm-no-stamp, login-expired and vm-dirty keys name the day the VM fell behind, not the sha, so later tips in that stretch add no row. `behind_state` and `stale_due` file stale once per stretch, after 3 days behind, counting deferrals. The result line, the summary evidence and a newly filed row name the failure files. A repeat of a fault files no second row, so only the summary and printed line name its new files.
