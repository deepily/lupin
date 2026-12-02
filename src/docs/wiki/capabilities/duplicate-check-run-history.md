---
capability: duplicate-check-run-history
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.duplicate_check_history.failure_of@43157d9e67
  - lupin_mcp.duplicate_check_history.counts_of@7147132f71
  - lupin_mcp.duplicate_check_history.started_from_name@a7bba8bc4c
  - lupin_mcp.duplicate_check_history.line_of@4d5425fbc9
  - lupin_mcp.duplicate_check_history.append_line@deba898e1d
  - lupin_mcp.duplicate_check_history.read_lines@bd01db055b
  - lupin_mcp.duplicate_check_history.backfill@0454cced16
  - lupin_mcp.duplicate_check_history.rising_run@96e35c9a4a
  - lupin_mcp.duplicate_check_history.table@adf6469d04
  - lupin_mcp.duplicate_check_history.main@73ec1ad12c
  - lupin_mcp.duplicate_check_history.read_history@db2d71a345
  - lupin_mcp.duplicate_check_history.either@86afab3e55
  - lupin_mcp.duplicate_check_history.upgraded@413467640d
---
# Duplicate check run history
`lupin_mcp.duplicate_check_history` keeps `runs.jsonl` in the check's record folder (`duplicate-check-daily` under the code-health data folder, `<projects-data>/<repo>/code-health`): one JSON line per run, failed runs included. The run itself is in [[duplicate-check-daily-run]].

## What it does
- `line_of( doc, run_file )` flattens a result file to one line with `schema_version` 3. The keys are the same for every run. A number the run could not measure is `None`, never zero.
- A line holds `started_at`, `elapsed_seconds`, `trigger`, `mode` (`daily` or `baseline`), `status` and `failure`. It holds the window (`window_start`, `window_end`, `commits`) and `left_to_judge` (how many new definitions the run did not reach), `judged`, `cap`, `ceiling` and `judge_calls`.
- It also holds `findings`, `groups`, `group_sizes`, `findings_by_commit`, the four filing counts, `unreadable` and `backfilled`.
- `changed_files` and `changed_file_count` are the window's changed files, `None` when the run did not record them; an empty list is a recorded one.
- Further keys are copied when the run measured them, else `None`. They are `branch`, `judge_model`, `backlog_total` (every new definition the run was given) and `rate_limited`. They also hold `backoff_until`, the token counts and notional cost of the judge calls, and `calls_per_hour`. The last is the calls scaled to an hour (`None` with no call).
- `failure_of( doc )` gives `<stage or prerequisite>: <error, refusal or detail>` for a failed run, else `None`.
- `counts_of( filing )` turns the filer's lists into counts. A run with no filer, or a filer that raised, has `None` counts.
- `append_line( folder, line, name )` appends and keeps earlier lines. It writes `runs.jsonl`, or the file called `name`; the job summary writer uses that for its own ledger. `read_history( folder )` returns `{ lines, bad }`. The lines are upgraded, then sorted by `started_at`, so a backfill after newer runs still reads in time order. `bad` holds the numbers of lines that are not a JSON object with an ISO-8601 `started_at`; they are skipped, never fatal. `read_lines` returns the lines only.
- `backfill( folder )` adds a line for each result file the history lacks, oldest first, taking `started_at` from the file name. It skips files already listed, so a second call adds nothing. Each added line says `backfilled`.
- Before schema 3 the history wrote `left_to_judge` as `carried` and `backlog_total` as `owed`. `either( doc, new )` reads either name from a result file. `upgraded( line )` renames them on a history line, so `read_history` hands every reader the new names and old lines still parse.
- `rising_run( lines, runs )` returns the left-to-judge series when that count rose on each of the last `runs` measured daily runs. Failed and baseline runs are skipped. The guard of [[duplicate-check-daily-run]] uses it.
- `table( lines )` and `main` print the series: `python -m lupin_mcp.duplicate_check_history`. `--backfill` adds the missing lines and `--folder` reads another folder. `--root` reads the history of another repo's checkout, and cannot be given with `--folder`. The table is followed by the numbers of any skipped lines.
