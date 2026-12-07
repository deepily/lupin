---
capability: job-summary-green-days
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.job_summary.runs_folder@c30030b1ce
  - lupin_mcp.job_summary.unproved@2cd44f028a
  - lupin_mcp.job_summary.green_days@3d18e6a1ce
  - lupin_mcp.job_summary.main@8065aa02a7
---
# Job summary: green days

How many days a background job ran without a crash, read from its run lines. The record writer is in [[job-summary-record]].

- `python -m lupin_mcp.job_summary --job <id>` (`main`) prints the count, and why each other day with runs was not green.
- `runs_folder` finds the job's run lines and its `green_rule`. A job with no rule raises ValueError.
- `green_days` counts each calendar day with at least one passing run, in the `app timezone`. Days need not be consecutive.
- `unproved` says why a run does not count. A cron or boot run that finished counts, whatever it found. A hand, backfilled or not-due run does not.
