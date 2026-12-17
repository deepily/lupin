---
capability: process-explainer-video
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.timing.times_for@1c4bdff937
  - cosa.agents.process_explainer.video.make_video@569b366c22
---
# Process explainer: the video
`make_video` (`src/cosa/agents/process_explainer/video.py`) turns a checked scene file ([[process-explainer]]) into a captioned video. A preview and a narrated video are the same call with another voice ([[process-explainer-voices]]) and another file name.

`make_video( scenes, voice, output_path, on_voiced, on_progress, should_stop )` does this, in order:

1. Check that the video's place is allowed and that the chart can be drawn. Nothing is bought before that.
2. Voice every sentence, and stop at the first that fails. `on_voiced( sentence, sentence count )` follows each one.
3. Work out the times from the lengths of the speech, with `times_for`.
4. Draw the chart to those times with `record_video`, which calls `on_progress`.
5. Write `narration.txt` and `cards.json` from the scene file, and join everything with `compose()` ([[demo-video]]).

- `output_path` is `preview.mp4` (`PREVIEW_NAME`) or `narrated.mp4` in a run folder under `io/demo-videos`. The folder also gains `drawn.mp4`, the silent chart. It never gets `video.webm` or `timeline.json`.
- It returns `times`, `unconfirmed`, `frames` and `drawn`. `unconfirmed` holds the numbers, from 1, of the sentences whose speech may be cut off. `SavedVoice.unconfirmed` counts them from 0.
- `should_stop` is asked before each sentence and each frame. After a yes it returns `None`, and the folder is as it was.
- A failed sentence or drawing raises `ComposeError`, which names the sentence or the time. The folder is then as it was too. When the joining fails, `narration.txt` and `cards.json` are already new, and an older video stays.
- The cards last as long as `demo video title card seconds` and `demo video closing card seconds` say.

`times_for( scenes, durations )` (`timing.py`) takes one length per line, over all scenes, and returns the `times` of [[process-explainer-charts]]. The first line starts at 0 and nothing is between two lines. A scene ends at the very number the next one starts at. A title card is not in it: `compose()` moves the picture and the captions by the same amount. It raises `ValueError` for a wrong number of lengths, and for one that is not above 0.

Measured once on 17 December 2026 in the server image, with 2 processors and 3 GB. An 87-second chart took 65 seconds to draw and 24 to join.

## Don't
- Don't call it where an event loop runs. Use `asyncio.to_thread`.
- Don't use one `SavedVoice` for two videos. Its `unconfirmed` would still hold sentences of the first.
- Don't edit `narration.txt` to change the words. Each run writes it again from the scene file.
