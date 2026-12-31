---
capability: job-summary-record
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.job_summary.iso_now@79805f657a
  - lupin_mcp.job_summary.read_summary@197f9caef9
  - lupin_mcp.job_summary.check_attempt@e674f456a4
  - lupin_mcp.job_summary.trigger_from_env@19ef499d42
  - lupin_mcp.job_summary.job_name_from_env@81b811c44b
  - lupin_mcp.job_summary.trimmed@6e4b8751ff
  - lupin_mcp.job_summary.scan_block@f8175446a8
  - lupin_mcp.job_summary.fix_block@6c6588c557
  - lupin_mcp.job_summary.build_summary@750c1cd25e
  - lupin_mcp.job_summary.write_summary@84db8d8f0b
  - lupin_mcp.job_summary.append_run@0a95cab347
---
# Job summary record

The shared writer of the `job-summary/1` file each background job leaves after a run. See [[job-summary-adapters]], [[job-run-wrapper]] and [[job-backfill]] for the callers.

## The record
- One small file per job, replaced whole by rename (`write_json_atomic` of [[utils-atomic-json]]), so a reader never sees half a file.
- It holds the last attempt, the last finished run, consecutive failures, a scan debt block, a fix debt block and the last 7 attempts.
- It has no health field. The reader works health out, because a dead job cannot write that it is dead. Null means not reported, never zero.
- `read_summary` returns None for a file that is missing, unreadable or of another schema.

## Attempts
- `check_attempt` fills every key; outcome must be clean, warned, carried, failed, auth_failed, skipped or disabled. Trigger must be cron, boot, hand or landing, and a start time is required. Otherwise ValueError.
- `trigger_from_env` returns the value of `LUPIN_JOB_TRIGGER` when it names a trigger (Run now sets hand), else the default.
- `iso_now` gives local time with an offset, to the second.

## Building the next record
- `build_summary` moves `last_finished` only on clean, warned or carried. Failures grow on failed and auth_failed, reset on those three and hold on skipped and disabled.
- `scan_block` and `fix_block` keep the previous block when the run gave none or did not finish. A finished run adds one point; `trimmed` keeps the newest 14.
- A failed or skipped run keeps the old scan block and time: stale, not zero. Fix debt points add the opened rows to the previous total.
- When a job's count fell, drained is the larger of its reported figure and the fall. 168 to 3 drains 165. 24 to 2 with a reported 10 drains 22. So arrived is never negative. The wiki librarian reports its own small figure. A reported figure above the fall is kept, and nothing stays nothing when the count did not fall. Arrivals are derived only when the job left them null and a previous count exists: count now minus count before plus drained.
## Writing
- `write_summary` returns the record, or None with a message when the file cannot be written. With `keep_failed`, a stored `last_attempt` that failed or was refused a login stays as `last_attempt`, and the new attempt still joins `recent`. So the job keeps reading failing and not silent. The daily test promotion passes it when a boot finds the slot already served. A write failure never fails the job. A malformed attempt still raises.
- `append_run` adds one line to a job's `runs.jsonl` through `append_line` ([[duplicate-check-run-history]]). It returns False on an I/O error.
- `job_name_from_env` returns `LUPIN_JOB_NAME` when set, else the caller's default. The green-day count over run lines is in [[job-summary-green-days]].
