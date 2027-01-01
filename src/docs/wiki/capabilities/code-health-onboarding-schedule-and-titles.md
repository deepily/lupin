---
capability: code-health-onboarding-schedule-and-titles
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.code_health_onboard.busy_times@e2bb2f320f
  - lupin_mcp.code_health_onboard.move_to_free_time@b1d80a61e7
  - lupin_mcp.code_health_onboard.stale_set_title@0d1d3bb50b
  - lupin_mcp.code_health_onboard.read_title_list@264437d4ce
---
# Onboarding: the refresh time and the stale-set title

Two things [[code-health-onboarding]] works out for a new repo's rows and settings.

## A free start time
- `busy_times` lists every hour and minute at which a registry cron line fires, on any day, switched on or off. A line that fires every minute is left out.
- `move_to_free_time` moves the copied vector refresh row to the first time nobody uses, between 10:00 and 23:00. It refuses a row without one cron entry of one minute and one hour, and a day with no free minute.

## The stale-set title
- `stale_set_title` names the ticket the stale-vector check files for the repo. It must be on the self-closing title list, so that the ticket is minted queued.
- `read_title_list` returns that list, and says whether it continues on a second line. It refuses a key defined twice where neither definition is the one read.
- `plan` refuses a title with a comma, a missing list and a continued list, because the writer replaces one line. A title already listed is not added again.
