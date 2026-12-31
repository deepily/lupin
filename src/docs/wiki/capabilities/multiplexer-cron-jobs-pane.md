---
capability: multiplexer-cron-jobs-pane
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.jobs.cronFormat.cronFlipPath@5e9b58965a
  - src.lupin_app.static.js.shared.job-format.cronStateText@2c5cc28851
  - src.lupin_app.static.js.shared.job-format.cronReadsText@d21e861e37
  - src.lupin_app.static.js.shared.job-format.cronInsideText@ef9a86ca55
  - src.lupin_app.static.js.multiplexer.jobs.cronFormat.cronChangedText@50355863da
  - src.lupin_app.static.js.shared.job-format.cronChangedText@9a1862a37e
  - src.lupin_app.static.js.multiplexer.jobs.cronFormat.refusalDetail@a62008f7e6
  - src.lupin_app.static.js.multiplexer.jobs.cronFormat.cronFlipFailureText@e66046b8ff
---
# Job switch text (the Scheduled Jobs pane, merged into the jobs list)

The words a job's on/off switch shows in the multiplexer's jobs list. The Scheduled Jobs pane was merged into the jobs list, so there is no pane of its own. The switch is on line 2 of the job's row ([[web-client-jobs-render]]), fetched and flipped by [[web-client-jobs-pane]]. The legacy client draws its own rows (static/js/cron-jobs.js). The two share no renderer or store (Rick's ruling), only the words in `shared/job-format.js`. The server side is in [[rest-cron-job-switches]].

## The text of a switch
- `cronFlipPath` is the flip door of one job.
- `cronStateText` is the word on, off or unknown.
- `cronReadsText` says when the job reads its switch, at each run or every tick.
- `cronInsideText` notes a job that runs inside another job's tick, when that other job is off.
- `cronChangedText` is who flipped the switch and when, in the app timezone, or `not reported`. The switch words live in `shared/job-format.js`, which both clients read.
- `cronFlipFailureText` turns a refused flip into one sentence for the row. It uses `refusalDetail` to take the server's `detail`. `refusalDetail` cuts the body out of the `ApiError` message and hands it to `apiErrorDetail` ([[web-client-auth-and-api]]). The Run now refusal text in [[web-client-jobs-pane]] uses it too.

## Turning a job off
- Turning off an alarm job takes a second, confirming click, and any redraw cancels a half-finished confirmation.
- A switch the server could not read shows as a red unreadable note.
