---
capability: duplicate-check-daily-repo-parts
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.duplicate_check_daily.live_owner_notice@8949d3db23
  - lupin_mcp.duplicate_check_daily.settings_of@519b341b2a
---
# Duplicate check daily: notices and settings for a run
Two helpers of `lupin_mcp.duplicate_check_daily`. The live parts that use them are in [[duplicate-check-daily-run]].

## What it does
- For another repo, `live_owner_notice` sends the notice to that repo's triage owner as one direct message. With a priority, Rick gets an alert too.
- It returns False when anything was not delivered. A failed send to one does not stop the other, and it never raises.
- `settings_of( parts )` returns `parts[ "config" ]`, else the process's own configuration through `app_timezone.process_config_mgr`, with the loading banner sent to stderr.
