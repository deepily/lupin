---
capability: process-explainer-preview
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.process_explainer.job.draw_stills@57e06a0c0c, cosa.agents.process_explainer.job.check_with_stills@76f1b677a8,
  cosa.agents.process_explainer.job.ProcessExplainerJob@b25a1fa519, cosa.agents.process_explainer.job.ClaimLost@f8dd80a6ab, cosa.agents.process_explainer.job.page_link@50d4ced0e8,
  cosa.agents.process_explainer.run_folder.RunNotFound@a01e863982, cosa.agents.process_explainer.run_folder.served_repos@4f64b5088b, cosa.agents.process_explainer.run_folder.find_run_folder@c7771945b5,
  cosa.agents.process_explainer.run_folder.start_run@ead6bfff79, cosa.agents.process_explainer.run_folder.update_run@fd64af27eb, cosa.agents.process_explainer.run_folder.record_claim_lost@3de509694f, cosa.agents.process_explainer.run_folder.narration_refusal@abe454d246,
  cosa.agents.process_explainer.run_folder.docs_file_address@26e3ecfa04, cosa.agents.process_explainer.run_folder.describe_run@d7bfd3b2c8, cosa.rest.routers.explainers.explainer_run@314a5e9f57,
  cosa.rest.routers.explainers.explainer_preview@03c7573289,
]
---
# Process explainer: the preview run
A queue job that turns an approved scene file ([[process-explainer]]) into a checked, silent preview. It buys no speech.

## Starting it
- The command is `agent router go to process explainer`, job type `process_explainer`, prefix `px`. Only an admin person's submit builds it.
- `scene_file` is `<repo>/<path>` ending in `.scenes.json`, or the request card's copy with `source` naming the original. `answers` names the run whose notes this one answers, and its `notes.json` records the new run id. `dry_run` is a yes or a no; any other word is refused.
- A Claude session asks with `request_job( kind="process_explainer", path=… )` ([[approved-job-door]]). A file in a worktree is refused. The command stays out of the voice router until Rick adds it.

## What it does
1. Reads the scene file, then makes a folder under `io/demo-videos/<release>/` and claims it in its own job id ([[demo-video-folder]]).
2. `start_run` writes `run.json`, with the source and its hash, then the exact bytes as `explainer.scenes.json`.
3. `check_with_stills` draws one still per scene (`draw_stills`), then runs `check_explainer` ([[process-explainer-checks]]) and the architecture check, in a thread. A refusal ends the job as done, with the faults on the card; nothing is drawn.
4. Draws with `make_video` ([[process-explainer-video]]) and a new `PacingVoice`. It writes `preview.mp4`, `scene-<n>.svg` and `scene-<n>.mmd`, never `video.webm`.
- The claim is renewed in every callback of the checks, the voicing and the drawing, and once just before the joining. A lost claim raises `ClaimLost`, and `record_claim_lost` notes it in `run.json` as `claim_lost`. The claim is released however the run ends.
- The card links `/app/explainers/preview?id=<run id>` (`page_link`) and says which part runs, at most every 20 seconds. The queue speaks the end.
- A dry run checks the quotes, has a stand-in judge pass every line in a scratch folder, and draws nothing. Its folder can never be narrated.

## The run folder
- `find_run_folder( run_id, repos )` gives `( directory, run, scenes )`; `served_repos()` gives the repos. Every bad id raises `RunNotFound` with one message, and no file changes.
- `run.json` holds `stage`: queued, checking, drawing, ready, refused, failed, cancelled or dry run. A running stage (queued, checking or drawing) with no live claim reads as interrupted. While work runs it also holds `progress` (steps of `progress.py`) and `work_started_at`. The job writes the step in the words of its card. The drawing counts scenes finished.
- `narration_refusal( directory, run, repos )` is `None` only for a real run whose checks pass now, with no notes sent and the same narrator.
- `GET /api/explainers/preview?id=` (admin only, through `explainer_run`) returns `describe_run`. Each scene has its pause, key point and that point's verdict, beside `default_pause` and `key_point_limit`. It also returns lines with verdicts, `accepted` and times, stage, `claim_lost`, `scenes_sha256`, the stills, the video and the notes. Files are addressed by `docs_file_address`. The page plays a current narrated video (`narrated` true). A button changes to the silent `preview.mp4`. An out-of-date narrated video is not played. Each line has `start` and `end` for the preview. It has `narrated_start` and `narrated_end` for the narrated video, which the narrate job records. A run narrated before that has none. The page then says the lit sentence can be about a second out.

## The viewer
- The page, Redraw and Accept are on [[process-explainer-viewer]].
## Don't
- Don't count on a restart: a running preview is marked interrupted and not run again. A waiting one is queued again.
- Don't read run folders by hand; use `find_run_folder`, so a bad id is refused the same way everywhere.
