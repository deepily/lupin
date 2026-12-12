---
capability: repo-tools-symindex-librarian-tick-run
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.symindex.librarian_tick.run_tick@62dab6e2ca
  - cosa.repo.symindex.librarian_tick.due@da2c1edfb5
  - cosa.repo.symindex.librarian_tick.read_state@8f4240d52b
  - cosa.repo.symindex.librarian_tick.write_state@4ba0748bb6
  - cosa.repo.symindex.librarian_tick.make_logger@2bd00293f7
  - cosa.repo.symindex.librarian_tick.LiveStore@85251f680b
  - cosa.repo.symindex.librarian_tick.notify_owner@07432ff37f
  - cosa.repo.symindex.librarian_tick.data_dir@1dc90370b7
  - cosa.repo.symindex.librarian_tick.main@198205c34e
  - cosa.repo.symindex.librarian_tick.manage_cron@c28609e96f
---
# Wiki librarian tick: one run

The daily job that lints the wiki, queues the findings and exports the reuse misses. Rows are made by [[repo-tools-symindex-librarian-queue]]; the switches and cron lines are in [[repo-tools-symindex-librarian-tick-config]].

## Running it
- `python -m cosa.repo.symindex.librarian_tick [--force] [--root R] [--misses-out P]`. The tick is off until the configuration key `wiki librarian tick enabled` is true, and an off tick exits 3 before building anything. `main` prints the run summary as JSON. It records the job summary for the background-jobs page on every outcome (ran, switched off or crashed). The job row `wiki-librarian-lupin-mobile` lints the lupin-mobile wiki, not this tick. It takes `--print-install`, `--install`, `--uninstall` and `--status` for the cron lines. The vector status check runs on every Lupin tick, whether or not the refresh switch is on.
- A run belongs to the job row `LUPIN_JOB_NAME` names, else Lupin's. A nameless run against another repo is refused. Project, owner, manager and wiki folder come from the repo context, and key and prefix from the row. Another repo's run exports its own misses into its own data folder and checks its own vector set. Its stale row takes the repo's title prefix.
- `main` takes an exclusive non-blocking lock on `run.lock` in the data folder before it runs. While another tick of the same repo holds it, `main` prints `{ "ran": false, "reason": "another tick is already running" }` and logs the refusal. It returns 0, syncs nothing and writes no job record, since the running tick writes it.
- Exit 0: nothing due, or the run finished and nothing is held. Exit 1: the run could not finish. Exit 2: it finished and some rows sit in the pending file. Exit 3: switched off.

## What `run_tick` does
- It is due when the local hour is 10 or later and the last finished run was on another day (`due`). `--force` skips that check, and so does a run started by hand (`LUPIN_JOB_TRIGGER` is `hand`, as Run now sets it).
- It refuses with exit 1 when the wiki has no capability page or the index holds no symbols. An empty lint read would clear every open rollup.
- Otherwise it ensures the index, lints, calls `librarian.sync` with the index header's `symbols_sha`, reads every row including done and dropped, and writes the misses file. The summary counts the capability pages linted under `pages`. The state file gets today's date only after the sync and the miss export both finished.
- A finished run's summary names the librarian's project under `repo`.
- A vector status check, if given, puts its stale flag and reasons in the summary. An `OSError` or `ValueError` from it is logged and does not fail the tick.

## Files and helpers
- `data_dir` is `<fleet data root>/reuse-review/librarian`. It holds `run.lock`, `tick-state.json`, `pending.jsonl`, `librarian.log` and `misses.jsonl`.
- `read_state` returns an empty dict for an absent or unreadable file, through `load_json_dict` of [[utils-atomic-json]]. `write_state` writes by temporary name and rename. `make_logger` appends stamped lines and drops one it cannot write.
- `LiveStore` is the adapter over the task-store client. Its reads follow pages of 500 through `query_all_pages`, size-cut pages included; `query` also reads held rows, `query_all` adds done and dropped ones. A create is filed by the row's manager persona with the tick in brackets (`cheech (wiki-librarian tick)`) under the standing authority. An amend carries the tick as its actor, and so does `drop`, which moves a row to `dropped` with a reason. It extends [[utils-task-store-adapter]].
- `notify_owner( persona, text, environ, project=…, sender=( id, persona, icon ) )` sends one direct message, from the librarian unless `sender` says otherwise. It returns True only on a 201. It never raises.
- `manage_cron( args, root, environ, now, out, err, cmd, backup_dir, tag, owner, expected, label, print_text )` is the per-job cron verb handler. The tick, the vector refresh, the host snapshot and the duplicate check share it. No flag means print: `print_text()` goes to `out`. `--install` sends `install_moved_text` ([[repo-tools-symindex-librarian-tick-config]]) to `err` and returns 1. `--status` reports through `status_text`. `--uninstall` goes through `edit_crontab` after a backup and says `uninstalled`. It returns 0, or 1 with `label: reason` on `err` when the install is refused or the crontab call fails.
