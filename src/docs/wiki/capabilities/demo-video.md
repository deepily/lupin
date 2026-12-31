---
capability: demo-video
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.demo_video.compose.ComposeError@63557e9c44
  - lupin_mcp.demo_video.compose.build_ffmpeg_command@e7a57c1dca
  - lupin_mcp.demo_video.compose.build_srt@acc68d23a0
  - lupin_mcp.demo_video.compose.caption_text@de83ba6e50
  - lupin_mcp.demo_video.compose.compose@42b0d102b9
  - lupin_mcp.demo_video.compose.format_timestamp@ca77bf000a
  - lupin_mcp.demo_video.compose.main@799e618597
  - lupin_mcp.demo_video.compose.resolve_output_path@db147d90a1
  - lupin_mcp.demo_video.compose.split_sentences@317829d498
  - lupin_mcp.demo_video.compose.voice_sentences@fecbb66ef3
---
# Narrated demo video

`lupin_mcp.demo_video` joins a voiced, captioned narration to a Playwright recording and writes an mp4.

Run it as `python -m lupin_mcp.demo_video.compose video.webm narration.txt io/write-ups/demo.mp4`. It needs ffmpeg.

## What it does
- `split_sentences` cuts the narration into sentences. A blank line always ends one.
- `voice_sentences` voices each sentence on its own, so its caption shows for the measured length of its audio. `compose` uses `PodcastTTSClient` by default. `build_srt` lays the cues end to end, and `caption_text` strips markup the subtitle filter would read as commands.
- Without a timeline, the narration sets the length. A longer video is cut to it, and a shorter one holds its last frame (`build_ffmpeg_command`).
- With a `cards.json`, `compose` adds a title card, a closing card and chapter captions ([[demo-video-cards]]).
- A narration can be timed against the recording's actions ([[demo-video-timing]]).

## Rules
- The output must be an `.mp4` under `io/write-ups` or `io/demo-videos`, or `resolve_output_path` raises `ComposeError`.
- An existing output file is replaced only when the whole run succeeds.
- `main` returns 0 and prints the output path, or 1 and prints the error.
