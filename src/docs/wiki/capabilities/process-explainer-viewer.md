---
capability: process-explainer-viewer
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.demo_narration.video_folder.claim_holder@7df42671e2, cosa.agents.process_explainer.edits.EditsRefused@6cbc423163, cosa.agents.process_explainer.edits.apply_edits@75cbc842ff,
  cosa.agents.process_explainer.run_folder.save_words@ee258a0bf0, cosa.rest.routers.explainers.AcceptIn@6fef3cf271, cosa.rest.routers.explainers.RedrawIn@a24bb54d9f,
  cosa.rest.routers.explainers.SceneWords@577f50a91c, cosa.rest.routers.explainers.accept_explainer_line@187814ff8e, cosa.rest.routers.explainers.busy_refusal@c5110c6a18,
  cosa.rest.routers.explainers.redraw_explainer@855f4dc2de, cosa.rest.routers.pages.page_explainer_preview@2e7905d0b8, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.bindExplainerPreview@f302765fe0,
  src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.canAccept@d94d586984, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.lineAt@7aed523daa, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.refusalOf@500f1c67b1,
  src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.stageText@1196a9cdec, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.verdictText@db486da461, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.videoLoader@dc587978ff,
  src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.narrateWords@f2992a1bd1, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.notesText@534d8b149a, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.playingWords@5baa4db06f, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.spanOf@d1ae859c80, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.videoChoice@b5e31c3798,
  cosa.rest.routers.explainers.NotesIn@63c5c263eb, cosa.rest.routers.explainers.SceneNote@ee14d6b1e0, cosa.rest.routers.explainers.narrate_explainer@89676a472b, cosa.rest.routers.explainers.send_chart_notes@1f44dd17dc, src.lupin_app.static.js.multiplexer.explainerPreview.explainerPreview.loadTimeFormatter@34d64bbfa9,
]
---
# Process explainer: the preview viewer
The page where Rick reads a preview run ([[process-explainer-preview]]), edits its words, redraws it and accepts a judged line.

## The page
- `/app/explainers/preview?id=<run id>` (`page_explainer_preview`) shows the video beside one box per sentence. The logic is `explainerPreview.ts` (`bindExplainerPreview`); its bundle is built by `src/scripts/build-explainer-preview.sh`. Times show in the server's zone, or labelled UTC, never the browser's (`loadTimeFormatter`).
- A narrated run plays its narrated video, and a button switches to the silent preview (`videoChoice`). An out-of-date narrated video is not played. `playingWords` says which is playing.
- The sentence being shown is lit (`lineAt`), and a box's play button plays from its start, by the playing video's own times (`spanOf`). While a run works, the page looks again every 3 seconds and its boxes are read-only.
- `POST /api/explainers/redraw?id=` (`redraw_explainer`, admin only) takes `{ scenes_sha256, scenes: [ { name, boxes } ] }`. In order, it:
  1. refuses with 409 `busy` while any job holds the folder (`claim_holder`, `busy_refusal`), naming that job and the button to press again;
  2. refuses with 409 `changed` when the copy's hash is not the one the page read;
  3. turns boxes into lines with `apply_edits`. A bad box gets a `{ scene, box, message }` in `EditsRefused`, answered as 422 `words_refused`. Two sentences in one box become two lines with the same `on` list. An emptied box removes its line, but a scene cannot lose its last one;
  4. builds a `px` job with `redraw` and takes the claim in its `claim` name. The claim is set two hours ahead, so it outlives the wait in the queue. Then `save_words` writes the copy and marks the run queued, with no preview or narrated times. It marks the run `edited` once words change.
  Every refusal above changes no file. When the queue does not take the job, the run says failed and the claim is released (502 `queue_failed`). The page then reads the run again, so its next Redraw sends the new hash. `POST /api/explainers/submit?id=` (`submit_explainer`) also takes order, drops, settings and notes (`apply_submission`). With a note or an addition it queues nothing, and the skill's session answers. It records each typed sentence (`typed.py`). A check trusts `written_by` only from that record. A changed pause keeps the saved verdicts.
- The queued redraw job checks that the claim is still in its `owner` name (`_redraw_folder`), then checks and draws as a new run does. When the claim is gone, it notes `claim_lost` and draws nothing. When it is cancelled first, or its copy cannot be read, it gives the run back (`_give_back`).
- `POST /api/explainers/accept?id=` (`accept_explainer_line`, admin only) passes `{ scene, line, rests_on, fault, reason }` to `accept_line`, with the login's email as the person. A refusal is 409 `not_accepted`; a false quote can never be accepted.
- **Narrate** (`cosa/agents/process_explainer/narrate.py`). The button is offered when the server says the run may be narrated, no notes were sent and the boxes match the saved words. `narrateWords` gives the reason when the button is withheld. It asks once, yes or no, and only Yes posts to `/api/explainers/narrate` (`narrate_explainer`). That door refuses a non-admin, every bad id, a busy run, a run that may not be narrated now and a run already narrated. The click also pins a drawing of code; a failure is 409 `not_pinned`. Then it queues the narration job.
- **The narrator.** The preview job writes `narrator` in `run.json`, the voice the preview was timed for. A run may not be narrated when narrating now would use another voice; a new preview run is needed. A run with no `narrator` is narrated, and the page and the job's card say it was not recorded.
- The job takes the folder's claim and checks the hashes in `checks.json` again, so words changed since the click buy nothing. It voices the scene file's words, never `narration.txt`. It renews the claim after the checks, after each sentence, after the drawing and after the joining. A run whose claim another took stops before the next sentence and says so in `run.json`.
- The job card says which sentence is voiced, how many clips came from the saved ones, and then the drawing and the joining. When the words were edited in the viewer and not copied back, the finished card says so and gives the copy-back command.
- **Chart notes** (`cosa/agents/process_explainer/notes.py`). Each scene has a notes box (`explainer-note`). Send notes posts every box, as `NotesIn` of `SceneNote`, to `/api/explainers/notes` (`send_chart_notes`). It saves `notes.json` in the run folder and refuses a non-admin and every bad id. Once sent, the boxes are read-only. The run can no longer be narrated, because its chart is the one the person wanted changed.
- The skill's session waits with `python -m cosa.agents.process_explainer.notes <run folder>`, which refreshes a `waiting` file at every look and prints the notes. The viewer (`notesText`) says Claude is working on them when `waiting` is under a minute old. Otherwise it says to start the skill again.
- A new preview run names the run it answers. It writes its own id into the old `notes.json`, and the old viewer then links to it.

## Don't
- Don't draw inside the Redraw request. It queues a job, and the folder's claim makes a second Redraw, or a narration, wait its turn.
- Don't decide a sentence rule in the page. The server splits sentences and checks each with the scene file's own line rule.
