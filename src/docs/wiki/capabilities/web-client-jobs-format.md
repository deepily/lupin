---
capability: web-client-jobs-format
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.shared.job-format.formatWhen@1fa0e860ff
  - src.lupin_app.static.js.shared.job-format.formatCount@0f06de0c7a
  - src.lupin_app.static.js.shared.job-format.trendArrow@10cd6b6c71
  - src.lupin_app.static.js.multiplexer.jobs.jobsFormat.attemptTime@4777664e07
  - src.lupin_app.static.js.multiplexer.jobs.jobsFormat.defaultCompare@805dcce1a6
  - src.lupin_app.static.js.multiplexer.jobs.jobsFormat.nextSort@24a42c7258
  - src.lupin_app.static.js.multiplexer.jobs.jobsFormat.sortJobs@8367d37386
  - src.lupin_app.static.js.shared.job-format.headerLine@c877787ead
  - src.lupin_app.static.js.shared.job-format.badgeText@d20e899036
  - src.lupin_app.static.js.shared.job-format.lastRunText@239475381e
  - src.lupin_app.static.js.shared.job-format.lastFinishedText@803a64b31f
  - src.lupin_app.static.js.shared.job-format.scanText@ac4de2ac79
  - src.lupin_app.static.js.shared.job-format.freshnessText@1432710ad3
  - src.lupin_app.static.js.shared.job-format.fixText@f657406d20
  - src.lupin_app.static.js.shared.job-format.clearsText@754ad646f0
  - src.lupin_app.static.js.shared.job-format.notReportedNames@2f084a0fb7
  - src.lupin_app.static.js.shared.job-format.graceText@b20eb6c272
  - src.lupin_app.static.js.shared.job-format.notifyIntervalText@4c609a33e7
  - src.lupin_app.static.js.shared.job-format.isSafeHref@0f92ed1999
  - src.lupin_app.static.js.shared.job-format.publishOnWindow@92926cc84e
---
# Web client: jobs text rules

The pure text rules behind the Background Jobs pane. The DOM that uses them is [[web-client-jobs-render]]; the pane itself is [[web-client-jobs-pane]].

## What it does
- None of these functions touches the page or the clock. Times are read off the ISO text, so a page in another time zone shows the same wall time as the log. Both jobs lists use these rules from `shared/job-format.js`. `jobsFormat.ts` re-exports them and holds the sort orders. `publishOnWindow` puts them on `window.LUPIN_JOB_FORMAT` for `background-jobs.js`, whose script tag is deferred so that it runs after the module.
- `formatWhen` shows HH:MM for today and the form "2026.12.31 at 11:20:36" for any other day. A null gives "not reported"; text that is not a time comes back unchanged. `formatCount` adds thousands commas and also prints "not reported" for null. `trendArrow` gives ▲ grew, ▼ shrank, = held.
- With no pick `sortJobs` uses `defaultCompare`: service name A to Z, then target. The `name` entry of `SORT_ORDERS` is `defaultCompare` itself. A pick uses an entry of `SORT_ORDERS` (`name`, `health`, `last-run`), reversed for "desc".
- `health` runs by `HEALTH_URGENCY`: healthy, behind, silent, unknown, failing. `last-run` ascending is oldest first. `nextSort` gives the next click: ascend, descend, then default.
- `headerLine` reads like "5 jobs: 1 healthy, 3 failing" and leaves out empty states. `badgeText` joins the state with any other state a reason names.
- `lastRunText` explains the collapsed line. It shows unit up or down for a liveness job and "SILENT, due ..." for a silent one. Otherwise it shows the last attempt and its outcome. `lastFinishedText` adds the last finished time. No cell text repeats its column heading, so "19:31 failed" and "11-06 19:06" stand alone.
- `scanText`, `freshnessText`, `fixText` and `clearsText` fill the debt columns. Each is empty when that debt does not apply to the job, and says "not reported" for a null figure. `notReportedNames` lists every missing figure the panel must name. A debt that does not apply is skipped, not listed. `graceText` prefers seconds over minutes. `notifyIntervalText` prints "every 1 h", "every 10 min" or seconds. `isSafeHref` accepts only a path on this server.

## Don't
- Don't print a null figure as zero. Use "not reported".

