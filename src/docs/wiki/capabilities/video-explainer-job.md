---
capability: video-explainer-job
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.video_explainer.job.VideoExplainerJob@086fd031b4, cosa.agents.video_explainer.job.build_prompt@b24884c2a5, cosa.agents.video_explainer.job.limit_tools@cbb9ab76d3,
  cosa.agents.video_explainer.job.session_env@a82ab4c740, cosa.agents.video_explainer.job.read_result@25aeabd0f4, cosa.agents.video_explainer.job.session_running@bbbde8c086,
]
---
# Video explainer job

A topic becomes a scene file, and its silent preview is queued. One bounded Claude Code session on the server follows the process explainer video skill. The front door is [[v2-explainer-front-door]].

## What it does
- The command is `agent router go to video process explainer`, job type `video_explainer`, prefix `vx`.
- `do_all` runs the job. Only one session runs at a time: `session_running` says so, and a second job fails.
- `build_prompt` writes the whole instruction, with the topic between markers as a subject, not an order. It lists every registered repo.
- The session asks on cards, writes the explainer and scene file, commits nothing and buys no speech.
- It ends by writing `result.json` under `io/video-explainer/<job id>/`. `read_result` returns the scene file or why it stopped, and raises on neither.
- A named scene file queues the ordinary preview job ([[process-explainer-preview]]). No scene file queues nothing.

## Limits on the session
- `limit_tools` uses `dontAsk`, so only listed calls run. The one command is the explainer host command.
- Reads cover docs folders and top-level Markdown, the skills, the stills and the run folder. Writes cover docs explainer folders and the result file.
- Git commit and push spellings are disallowed, and so are reads of `.env` and `conf/keys`. No settings file or other tool server loads.
- `session_env` gives the command `LUPIN_ROOT`, `PYTHONPATH` and `LUPIN_EXTERNAL_PROJECTS`.
- Turns and time come from the INI keys `video explainer max turns` and `video explainer timeout seconds`.

## Don't
- Don't expect a cancel to stop a running session. It is checked before and after.
- Don't expect a restart to resume it. A running job is marked interrupted and a waiting one is queued again.
