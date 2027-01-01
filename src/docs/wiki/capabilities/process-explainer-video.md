---
capability: process-explainer-video
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.timing.times_for@419c2092a7
  - cosa.agents.process_explainer.video.make_video@82358c902b
  - cosa.agents.process_explainer.video.list_sentences@3834ee6a0c
---
# Process explainer: the video
`make_video` (`src/cosa/agents/process_explainer/video.py`) turns a checked scene file ([[process-explainer]]) into a captioned video. A preview and a narrated video are the same call with another voice ([[process-explainer-voices]]) and another file name.

`make_video( scenes, voice, output_path, on_voiced, on_progress, should_stop )` does this, in order:

1. Check that the video's place is allowed and that the chart can be drawn. Make a working folder in the run folder, and write `narration.txt` and `cards.json` there from the scene file. Check that ffmpeg, ffprobe and Chromium are there. Nothing is bought before all that.
2. Voice every sentence of `list_sentences`, each line with single spaces, and stop at the first that fails. `on_voiced( sentence, sentence count )` follows each one.
3. Work out the times from the lengths of the speech, with `times_for`.
4. Draw the chart to those times with `record_video`, which calls `on_progress`.
5. Join everything in the working folder with `compose()` ([[demo-video]]). Then move the files in: `narration.txt` and `cards.json` only when their bytes changed, and the video last.

- `output_path` is `preview.mp4` (`PREVIEW_NAME`) or `narrated.mp4` in a run folder under `io/demo-videos`. The folder also gains `drawn.mp4`, the silent chart. It never gets `video.webm` or `timeline.json`.
- It returns `times`, `title_seconds`, `unconfirmed`, `frames` and `drawn`. Each line's voice is what `speakers_of( scenes )` says, with the pauses of `silences_of`. `unconfirmed` holds the numbers, from 1, of the sentences whose speech may be cut off. `SavedVoice.unconfirmed` counts them from 0.
- `should_stop` is asked before each sentence, each frame, and once the joining ends. `compose()` takes no stop, so a stop asked while it joins waits for it. After a yes it returns `None`, and the folder is as it was.
- A failed sentence, drawing or joining raises `ComposeError`, which names the sentence, the time or the cause. So does a run folder that takes no files, or a missing tool. The folder is then as it was too.
- A redraw with the same words and cards leaves `narration.txt` and `cards.json` untouched, so a narrated folder stays narrated (`is_narrated`).
- The cards last as long as `demo video title card seconds` and `demo video closing card seconds` say. A `title_card.topic` replaces the silent title card. `read_opening` then gives two drawn screens, spoken by Maria and Mr. Radio.

Each scene is also a video in `pieces/`, reused while its name holds. The name hashes its drawings without their font. It also covers the font file, browser and ffmpeg. Scenes start on whole frames. Missing pieces are drawn several at once, as many as `process explainer drawing workers` says and the free cores allow. Progress counts finished scenes.
When every sentence changed since the last passed check is one a person typed, the preview is drawn while the judge works. The view then says `checks_pending`, with stage `ready` while the run is still busy, and a refusal afterwards blocks narration.
`show_scene( scenes, name )` (`player.py`) gives one scene's drawings and captions, timed as a preview, for the page's player (`POST /api/explainers/frames`).

`times_for( scenes, durations )` (`timing.py`) takes one length per line, over all scenes, and returns the `times` of [[process-explainer-charts]]. The first line starts at 0, or after the spoken opening. Between two lines there is only the pause `silences_of` gives: after a scene, and where the speaker changes. The last scene ends when its pause has passed. A scene ends at the very number the next one starts at. A title card is not in it: `compose()` moves the picture and the captions by the same amount. It raises `ValueError` for a wrong number of lengths, and for one that is not above 0.

Measured once on 17 December 2026 in the server image, with 2 processors and 3 GB. An 87-second chart took 65 seconds to draw and 24 to join.

## Don't
- Don't call it where an event loop runs. Use `asyncio.to_thread`.
- Don't use one `SavedVoice` for two videos. Its `unconfirmed` would still hold sentences of the first.
- Don't edit `narration.txt` to change the words. Each run writes it again from the scene file.
