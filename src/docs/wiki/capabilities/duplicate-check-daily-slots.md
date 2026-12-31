---
capability: duplicate-check-daily-slots
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.duplicate_check_daily.adaptive_run@634bdf1c1b
  - lupin_mcp.duplicate_check_daily.chunk_for@77597b14ca
  - lupin_mcp.duplicate_check_daily.announce@8a466496bd
  - lupin_mcp.duplicate_check_daily.backoff_until@934c9d09e7
  - lupin_mcp.duplicate_check_daily.usage_since@b98940389b
  - lupin_mcp.duplicate_check_daily.live_noter@616613f854
  - lupin_mcp.duplicate_check_daily.live_urgent@6453f12e3d
  - lupin_mcp.duplicate_check_daily.live_rows_by_mark@69ea7f6f79
  - lupin_mcp.duplicate_check_daily.finish@35c37689a9
  - lupin_mcp.duplicate_check_daily.run_lock@3d2197dd29
  - lupin_mcp.duplicate_check_daily.exit_code@5ef0282ce7
---
# Duplicate check daily: hourly slots, alerts and the run lock
The hourly mode of `lupin_mcp.duplicate_check_daily` (`--adaptive`), the alerts it sends and the lock that keeps two runs apart. The single run is in [[duplicate-check-daily-run]].

## Hourly slots
- `chunk_for( folder, ceiling )` sizes one slot's judge calls to fill 80 percent of an hour at the recent speed of a call. The speed is the median of the last five sizeable runs ([[duplicate-check-status-rates]]), or 3.5 seconds with none. The answer is at least 1 and at most the ceiling.
- `adaptive_run` runs a daily run with that chunk as its ceiling. A baseline run takes what is left only if all three hold. The daily run judged every new definition (`ok`). The baseline is not complete. At least 20 calls are left. A backed-off, failed or carried (definitions left to judge) daily run is not followed by a baseline run. A baseline run that raises does not take the daily record with it. It is recorded as its own failed run: stage `baseline`, the error text and its `error_type`, `judge_calls` None. The daily record and its last-success stand. `announce` and the job summary still happen, and `exit_code` reads 1.
- With no new definition the daily run ends in seconds with no judge call. The two result files get distinct names, one second apart. `announce` runs once after both.
- `backoff_until( folder, now )` looks at the newest run that was not itself skipped. It returns that run's `backoff_until` when it is later than now, else None. A run that hits a rate limit sets it 90 minutes ahead, and the next slots are recorded `skipped`.
- `usage_since( before, after, calls )` is the difference of two usage tallies, with the cost rounded to four places. It returns None when calls were made and the SDK reported none, because then the tokens are unknown, not zero.

## Alerts and the summary
- Every notice from `announce` names the folder's repo, and every link opens that repo's status page (`/app/duplicate-check?repo=<repo>`).
- `announce` sends an urgent alert for a failed run (a branch-guard refusal sent its own). It sends one for a rate limit, giving the back-off end in the app timezone, and one for 20 or more calls that judged nothing. It sends one more when the projected zero date moves later by more than a day. A run that did something or left a backlog gets one low-priority note.
- A run that failed on an exception speaks only the stage or prerequisite and the error type. Any other failure speaks its failure line without the judge errors. The whole error and the judge call errors go in its abstract, because the server drops a long spoken message whole.
- A hook that is missing sends nothing, and one that raises is ignored, so a broken notifier never changes what a run recorded.
- `live_urgent` and `live_noter` send through `live_notifier` ([[duplicate-check-branch-guard]]) as an urgent alert and as a low-priority progress note.
- `live_rows_by_mark( ..., project, prefix )` counts the store rows of that project whose key starts with that prefix, Lupin's by default. A row of another project is not counted even when its key matches. It returns `found`, held rows included, and `open`, those not done, dropped or wont_fix. It reads the held rows through `task_store_client.query_all_pages`. It returns None when the store cannot be read in full, never a short count.
- `finish` rewrites the job summary after a run, using that count when the hook gives one. It marks its own rows by the run's key prefix. A failed write is printed to stderr and never fails the job ([[duplicate-check-status-snapshot]]).

## Lock and exit code
- `run_lock( data_dir )` calls `job_run.job_lock` on `run.lock` in the check's folder. It yields True while held, or False at once when another live run holds it. The system drops the lock when its holder ends, so a killed run leaves nothing behind.
- A cron run already holds `job_run`'s own `job-run.lock` beside it. The check takes `run.lock` as well, because hand runs, the carry command and the self-consistency pass hold only that one.
- `exit_code( docs )` is 3 when any run was refused by a guard, else 1 when any run failed, else 0.
