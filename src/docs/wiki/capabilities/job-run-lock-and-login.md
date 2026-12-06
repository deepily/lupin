---
capability: job-run-lock-and-login
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.job_run.job_lock@cb4a8cf4ca
  - lupin_mcp.job_run.locked_run@1c4bcc8f29
  - lupin_mcp.job_run.record_skipped@8581cb27d3
  - lupin_mcp.job_run.catch_up_due@15a416d26e
  - lupin_mcp.job_run.auth_failure@d7c47c6aaa
  - lupin_mcp.job_run.file_login_row@35b90e3188
  - lupin_mcp.job_run.live_store@ae5a845336
  - lupin_mcp.job_run.mark_auth_failed@0d3e80b262
---
# Job run lock, catch-up and refused login

How the cron wrapper of [[job-run-wrapper]] handles a second run, a missed daily run and a refused model login.

## The run lock
- `job_lock` takes an exclusive, non-blocking lock on a file beside the job's summary, so each job has its own. It yields False when another process holds it.
- A lock file that cannot be opened prints one line and yields True, so the job still runs. Taking the lock sets the file's change time to now, so the jobs page can age the run.
- The system drops the lock when its holder ends, so a killed run leaves nothing behind. The file is never removed.
- `locked_run` is the run itself, done once the lock is held. `run_and_report` calls it.
- When another run holds the lock, the command never starts and the run returns 0. `record_skipped` writes a `skipped` attempt with the reason "another run holds the lock".
- `record_skipped` also adds a run line: the duplicate check's history shape for its rule, a job-summary line for any other job.

## Catch-up
- `catch_up_due` decides, as anacron does, whether a daily job runs at an hourly slot. It answers True when the summary is missing or unreadable, or has no success.
- It also answers True when the last success began at least the given hours ago. Otherwise it answers False.
- A catch-up run that finds the lock held writes nothing, because the run in flight is the catch-up.

## A refused login
- `auth_failure` returns the first output line carrying a login-refusal marker, or None. The markers are fixed strings, from `sdk_error_result.LOGIN_MARKERS` plus three of the wrapper's own.
- `locked_run` gives `auth_failure` to `stream_run` as the stop rule, so the command ends at the first refused-login line.
- Such a run exits 77 with outcome `auth_failed`. `file_login_row` files one row asking for a new login, under the key `epic:job-run-login-refused`.
- That key is shared by every job, so a second refusal files nothing. A store that cannot be reached answers `queued_for_retry`, and the run is still recorded.
- `live_store` builds the store `file_login_row` files through: the duplicate check's `LiveStore`.
- When the job wrote its own failed record, `mark_auth_failed` changes its outcome to `auth_failed` in place. That covers `last_attempt` and the matching `recent` entry, so no second failure is counted.
