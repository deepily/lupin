---
capability: process-explainer-recording
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.mermaid.write_mermaid@1526641a6a
  - cosa.agents.process_explainer.record.record_video@ff4ce6216a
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
- A faulty scene file raises `ScriptError` before anything starts. Every later fault raises `ComposeError`, which names the second it stopped at and gives ffmpeg's own words. What a callback raises passes through unchanged.
- It refuses the name `narrated.mp4`, because the gallery would list the video as narrated ([[demo-video-folder]]).
- On 17 December 2026 a 90-second video took 73 s in the server's image, with 2 processors and 4 GB. 454 of its 2250 frames were drawn.
- A light takes 0.15 s to come up or go out. Take a still at least 0.2 s before a scene ends.

## The Mermaid text
- It returns one flowchart per scene, of what the scene shows when it ends, and calls no model.
- A comment above each element gives its name, kind, place in the grid and size in cells. A comment above each arrow gives its name.
- An element has the same id, `e1` and up, in every scene. A group is a `subgraph` round what lies wholly inside it.
- Every mark that could mean something to Mermaid is written as a character code. So a quote, a bracket or the word "end" in a label is only text.
- Mermaid places the boxes itself, so its picture does not look like the video.
