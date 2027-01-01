---
capability: process-explainer-recording
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.mermaid.write_mermaid@1c919ca066
  - cosa.agents.process_explainer.record.check_browser@06f331a8ca
  - cosa.agents.process_explainer.record.write_stills@8485c8446b
  - cosa.agents.process_explainer.record.record_video@2896ee9a27
  - cosa.agents.process_explainer.record.descendants_of@1988f575fb
  - cosa.agents.process_explainer.record.process_alive@8b426698d6
---
# Process explainer: the silent video and the Mermaid text
`record_video( scenes, times, output_path, on_progress, should_stop )` (`src/cosa/agents/process_explainer/record.py`) draws every moment of the [[process-explainer-charts]] into a silent mp4. `write_mermaid( scenes )` (`mermaid.py`) gives the same charts as text.

## The silent video
- It is 1920 by 1080 at `compose.FRAME_RATE` and lasts until the last scene ends, to one frame. `compose()` takes it as its `video_path` ([[demo-video]]).
- The result is `{ "frames", "drawn" }`. A frame equal to the one before it is written again, not drawn again. Two runs give the same frames.
- `on_progress( scene, scene count, frame, frame count )` is called as each scene starts and once for each second of video. All four count from 1.
- `should_stop()` is asked before every frame and once at the end. A yes returns `None` and leaves no video.
- Run it in a thread, with `asyncio.to_thread` inside a job. Playwright refuses a thread whose event loop is running. Both callbacks are called in that thread.
- The output folder must exist. The video is made in a folder `.record-…` beside it, then moved into place in one step. An older video stays until then. Chromium, ffmpeg and that folder are gone on every path.
- Each frame, and closing the browser, has `FRAME_SECONDS` (60 s). A late one kills Chromium, its driver and ffmpeg, and raises `ComposeError` with the second it stopped at. So a frozen or dead program ends the run; `should_stop` is not asked while one is frozen.
- A killed run leaves its `.record-…` folder. The next run in that output folder removes it once it is `LEFT_SECONDS` (60 s) old and no live run holds its lock.
- `check_browser()` opens and closes a page as the recorder does, under the same deadline. It raises `ComposeError` when Chromium does not start, so a caller can check before buying speech.
- Each page waits for two animation frames before its first picture. A page that has not painted yet cannot be photographed, and that failed 3 of 25 runs of the test file before the wait.
- A faulty scene file raises `ScriptError` before anything starts. Every later fault raises `ComposeError`, which names the second it stopped at and gives ffmpeg's own words. What a callback raises passes through unchanged.
- It refuses the name `narrated.mp4`, because the gallery would list the video as narrated ([[demo-video-folder]]).
- On 17 December 2026 a 90-second video took 73 s in the server's image, with 2 processors and 4 GB. 454 of its 2250 frames were drawn.
- `write_stills( scenes, times, folder, lead )` draws one PNG per scene, for the judge.
- A light takes 0.15 s to come up or go out. Take a still at least 0.2 s before a scene ends.

## The Mermaid text
- It returns one flowchart per scene, of what the scene shows when it ends, and calls no model.
- A comment above each element gives its name, kind, place in the grid and size in cells. A comment above each arrow gives its name and any status. A `two_way` arrow is written `<-->`.
- An element has the same id, `e1` and up, in every scene. A group is a `subgraph` round what lies wholly inside it.
- Every mark that could mean something to Mermaid is written as a character code. So a quote, a bracket or the word "end" in a label is only text.
- Mermaid places the boxes itself, so its picture does not look like the video.

## Watching the encoder
- `process_alive( pid )` says whether a process still runs and has not ended as a zombie. `descendants_of( pid )` lists every process under a process at any depth, and is empty when the process is gone or has no children. At the end of a recording `process_alive` guards the browser close, so a helper that already ended is not closed again. When a frame passes its deadline, `descendants_of` finds the helper's child processes to stop with it.
