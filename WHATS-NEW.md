# What's New

The full narrative for the current release. The README carries a short summary and links here.

The narratives for earlier releases are archived at the end of [VERSION-HISTORY.md](VERSION-HISTORY.md), under "Full release narratives". For the older per-feature changelog, see [CHANGELOG.md](CHANGELOG.md).

---

## What's New in v0.2.6 — demo videos and process explainers that narrate themselves, and a reuse experiment that runs on its own

v0.2.6 ran from 6 to 31 December 2026: 1,387 commits (983 without merges) across 1,466 files. It taught Lupin to show its work. A P0 or P1 UI fix now ships with a recorded, narrated video, and a process can be turned into a short animated explainer. It also built the test harness for the reuse experiment and connected the seats on the two servers by message. The job queue's restarts and resets are fixed.

**Videos**

- **▶ [Your PR is a postmortem](https://drive.google.com/file/d/1k9y0h2Kk5tfaf6tbngPEAgzSPTBWsIXg/view?usp=drivesdk)**: human attention before and after Lupin AF, in 3 minutes 35 seconds. Lupin drew, checked and narrated it.
- **▶ [How a cascaded plan review works](https://drive.google.com/file/d/1jr66gDvEuAmYrWB8C8NwnEw0A2gMn51W/view?usp=drivesdk)**: the plan review from inside, in 79 seconds.
- **▶ [How the code reuse check works](https://drive.google.com/file/d/1_deSRF2EwT_ZnCAXR5Wr-w02yLWAo1xT/view?usp=drivesdk)**: a lookup, a gate and a background check, in 3 minutes 26 seconds. The [document behind it](src/docs/explainers/2026.12.31-how-the-code-reuse-check-works-explainer.md) names the limits.
- **Process explainers.** A scene file becomes a drawn, narrated video of a process or an architecture. An outside model checks its facts against the source, and a preview page shows it before anything is voiced. It can draw Lupin's own code. The capability page is [process-explainer.md](src/docs/wiki/capabilities/process-explainer.md), and the story of the build is in the [post-game](src/docs/post-games/v0.2.6/2026.12.30-process-explainer-build-post-game.md).
- **Demo videos of UI fixes.** The browser test that proves a fix is recorded, narrated with captions, and listed on a gallery page ([demo-video.md](src/docs/wiki/capabilities/demo-video.md)). A P0 or P1 UI fix now ships with one.
- **A demo builder** plans, clarifies, records and replays a demo from a short brief, on a tidy demo account ([demo-builder.md](src/docs/wiki/capabilities/demo-builder.md)).
- **Mr. Radio narrates by default.** The voice is a setting, and a scene file can name another.

**The reuse experiment**

- **The question.** Do agents that have the reuse tools write fewer duplicate functions than agents that do not?
- **The harness.** It gives a run its own seat account, code, server and database on the test VM, and scores it with tests. The first control build, without the tools, passed all 12 scored tests on its third attempt.
- **Runs from the queue.** A harness run can be started, followed and cancelled as a CJ Flow job, with token counts. The server's start routes accept only an admin login or a card Rick approves. Its live proof passed on 31 December, on a later version than this release.

**Two servers, one fleet**

- **Messages between hosts.** Seats on the dev server and the test VM can write to each other. A daily check of the path exists and is switched off. On one server, a notice to a seat with no listener is answered as not received.
- **Test VM deploys** install their own packages and warn the seats before a restart. They keep the switches Rick set by hand. The model server turns itself on for an index build and off again.
- **The kernel** gets its settings from Lupin. They cover the gate box and a gate reader that acts, and it denies by default when the gate cannot be reached.

**Fixes you would notice**

- **The queue.** Waiting demo jobs survive a restart, cleared jobs stay cleared, and a slow database no longer stalls the server while jobs are removed.
- **Settings.** A block's own value now overrides `[default]`, as anyone would expect.
- **Cards.** A queued card counts down to the server's deadline, and an answered card shows its prompt and reply. Login pages show their own form errors.
- **Models.** Workers run on Sonnet 5.6 and managers on Opus 5.6.
- **Dropped.** The principle learner was stopped on 17 December, on Rick's word.

**The full pyramid**

All 15 rows of the merge pyramid passed on 31 December. Unit gave 57,922 passed, cosa 11,337, TypeScript 7,412, e2e half A 648, half B 649 and integration 499, with coverage at 100%. After each late fix, the rows it touched were run again. One exception: half B was not rerun after a test file shared by both halves changed.
