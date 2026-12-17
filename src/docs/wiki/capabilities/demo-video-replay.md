---
capability: demo-video-replay
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.demo_video.demo_replay.guard_writes@477e29d575
  - lupin_mcp.demo_video.demo_replay.main@5a0d60ea9b
  - lupin_mcp.demo_video.demo_replay.make_login@483316b317
  - lupin_mcp.demo_video.demo_replay.record@b7390c828a
  - lupin_mcp.demo_video.demo_replay.record_in@3e31d0cbd8
  - lupin_mcp.demo_video.demo_replay.sign_in@71e64ae30d
  - lupin_mcp.demo_video.demo_script.denied_steps@3ef4593210
  - lupin_mcp.demo_video.demo_script.step_denial@374c5240a8
  - lupin_mcp.demo_video.demo_script.validate_script@b39c4af82a
---
# Demo script replay

A demo is a JSON script of named steps. `lupin_mcp.demo_video.demo_replay` replays it apart from pytest. It writes a silent video and a timeline whose actions carry the step names. A demo has its own id and folder, so it needs no row.

Run `python -m lupin_mcp.demo_video.demo_replay <script.json> [--venue 7999|8000] [--demo-id <id>] [--pause <seconds>]`. The pause before a click defaults to the INI key `demo video click pause seconds`. It returns 0 recorded, 1 could not run or failed, 3 a step was denied.

## The script
`validate_script` lists every problem at once. A step has a unique `name` and an action: `goto` (a path on the venue), `click`, `fill` or `wait_for`. A script may name its `venue`.

## Venues and logins
The flag wins, then the script, then the INI key `demo script default venue`. Addresses are the INI keys `demo script venue <venue> url`.
- 7999 is the dev server, run as the submitting user. The job mints a short-lived token in memory and passes it in `LUPIN_DEMO_TOKEN`. The runner refuses to start without it.
- 8000 is the test server and its seeded demo account, from `LUPIN_DEMO_EMAIL` and `LUPIN_DEMO_PASSWORD`.
`sign_in` logs in outside the recording and hands the state over in memory. No login reaches the video or the disk.

## Safety
- `step_denial` refuses a click or fill whose selector holds a denied word, and a `goto` that resolves into `/api/`. It does so before any browser opens. Long words such as approve or delete match anywhere. Short ones such as run or play match only on their own.
- `run_step` holds the picture, finds the element and moves the mouse onto it without pressing. It reads the element, the control around it and what lies under its centre, then clicks that same element. A denied word stops the replay, which keeps what it recorded. A page cannot read inside a closed shadow root or another site's frame, so a control there is not checked. With `--seeded`, a demo on the test server may write: see [[demo-seeded-recording]].
- `guard_writes` aborts every request that is not a read, to any address, and the two reads in `ACTING_READS`, which change the server. It also stops the browser from opening a page of any other server. Pages cannot start workers. Only the page's own `/ws/queue/` and `/ws/audio/` sockets reach the server, so no speech is bought. `report.json` lists what was turned away.
- The login's variables leave the environment before the browser starts. While a replay runs, its user counts as online. Service workers are blocked, because the guard cannot see their requests.

## The folder
`io/demo-videos/<release>/<demo id>/` holds `video.webm`, `timeline.json` and `report.json` (the outcome, denied steps, turned-away requests). A failed report names its step. A folder is never overwritten. With `--explore <new folder>` the files go there, with a still after each step and `outline.json`, the controls the page shows at the end ([[demo-builder-exploration]]). The runner reuses `timeline.ActionTimeline` and `recording_actions`.
