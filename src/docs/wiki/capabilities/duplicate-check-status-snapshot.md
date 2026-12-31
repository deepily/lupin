---
capability: duplicate-check-status-snapshot
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.duplicate_check_status.snapshot@e368aa732c
  - lupin_mcp.duplicate_check_status.job_summary@d14d2d7acb
  - lupin_mcp.duplicate_check_status.write_job_summary@40d6538c0f
  - lupin_mcp.duplicate_check_status.note_of@561caf72b8
  - lupin_mcp.duplicate_check_status.number@0044f93728
  - lupin_mcp.duplicate_check_status.render_html@1c1e984296
  - lupin_mcp.duplicate_check_status.folder_of@75dee1c79a
  - lupin_mcp.duplicate_check_status.subdir_of@9c74e74620
  - lupin_mcp.duplicate_check_status.zero_text@7699210898
---
# Duplicate check status: snapshot, summary and page
The second half of `lupin_mcp.duplicate_check_status`. The rate and health functions it uses are in [[duplicate-check-status-rates]]; the history is in [[duplicate-check-run-history]].

## What it does
- `snapshot( folder, now, crontab_text )` works out everything the page, the note and the accordion show. It returns the repo, named by the folder, and Lupin for a folder outside the fleet data layout. `cron_tag`, `job` and `own_mark` are the job row's, and default to Lupin's. It returns the job, the time and the backlog (left to judge, baseline remaining, their total left to judge, inflow a day). It also returns the clearing rate, the projected zero, the health and the schedule. The rest are the recent runs, the usage by day, the summary and the numbers of unreadable history lines.
- `schedule.verified` is False when no schedule could be read, so the page says the schedule is unknown instead of showing one that is not installed.
- The recent runs are the last 12 lines, newest first, each with its left-to-judge, backlog total and judged counts, calls and tokens. The page leads with left to judge and labels the other as the backlog total; a `carried` status is shown as "carried (left to judge)". Each also has calls an hour, the rate-limit flag and the branch it judged.
- `job_summary( lines, now, rows, subdir, job, own_mark )` builds the record in the fleet's `job-summary/1` format. It holds the last attempt, the last one that finished and the failures since. The record carries `job`, the job registry name, and `own_mark`, the key prefix of the rows the job files. It also holds the scan debt: the left-to-judge count, the baseline remainder, how many were drained and how many arrived.
- Its fix debt holds the rows queued for retry, the rows filed in the last finished run and the ledger's filed total. With `rows` (the store count of `live_rows_by_mark`) it adds the rows found and open by the filer's mark. It also adds the gap to the ledger's filed total. Without it those three are None, never a gap of 0.
- A ledger line is cited as `code-health/duplicate-check-daily/runs.jsonl:<n>`. A `boot` trigger is named so. The reader works out health; the record has no health field.
- `write_job_summary( folder, now, rows, own_mark )` writes `job-summary.json` beside the ledger by temporary file and rename. So a reader sees the old file or the new one. The record's job is `LUPIN_JOB_NAME` when the run set it, else Lupin's name, `duplicate-check-lupin`.
- `zero_text( snap )` is what the page and the note show for the projected zero. It returns the date when there is one, written as `2026.11.09`. It returns `stalled` when work is left and the clearing rate, drain less inflow with an unknown inflow taken as 0, is not above 0. Otherwise it returns `not at the present rates`, the case where the backlog or the rate is unknown.
- `note_of( line, snap )` is one sentence on a run, naming the repo: definitions judged, calls, the backlog left and the zero date. When `zero_text` says stalled, it reads `stalled, no zero at the present rates` instead of a date. It returns None for a quiet run that judged nothing, made no call and left no backlog.
- `render_html( snap )` makes one HTML page with no script and no outside file. Its title and heading name the repo. It shows the backlog, the projected zero (through `zero_text`), the recent runs, the tokens by day and the installed schedule. Every history value is escaped, and the day column is dotted.
- `number( value, spec )` formats a value or gives a dash for None. `folder_of( root )` is the run folder `duplicate-check-daily` under the code-health data folder of a project root. `subdir_of( folder )` names that code-health folder from the path, for the evidence label.
