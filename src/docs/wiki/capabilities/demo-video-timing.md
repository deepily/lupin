---
capability: demo-video-timing
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.demo_video.cards.card_length@19c4a281b0
  - lupin_mcp.demo_video.cards.finished_time@ca4cb0d0c1
  - lupin_mcp.demo_video.cards.group_sentences@8cb1683781
  - lupin_mcp.demo_video.cards.non_negative_seconds@519ff7ca5a
  - lupin_mcp.demo_video.cards.read_card@5727074bf4
  - lupin_mcp.demo_video.cards.read_cards@af7f92ba8f
  - lupin_mcp.demo_video.cards.read_chapters@01190f8789
  - lupin_mcp.demo_video.compose.build_cue_srt@db3ca3f4ec
  - lupin_mcp.demo_video.compose.chain_starts@aac0d0c0a9
  - lupin_mcp.demo_video.compose.find_anchor_times@c8104b1480
  - lupin_mcp.demo_video.compose.pad_speech@5d7af8a90f
  - lupin_mcp.demo_video.compose.place_sentences@a41b461a25
  - lupin_mcp.demo_video.compose.read_actions@505d6f7e6e
  - lupin_mcp.demo_video.compose.read_trim_seconds@dd8ee0d837
  - lupin_mcp.demo_video.compose.read_video_seconds@59b3819a42
  - lupin_mcp.demo_video.compose.read_video_size@8bf2e5c8d8
  - lupin_mcp.demo_video.compose.split_anchored@c599a1c704
---
# Demo video timing
How a narration and its cards are timed against the recording. The join itself is [[demo-video]] and the cards file is [[demo-video-cards]].
## Marks in the narration
- `split_anchored` takes the `[at <text>]` mark off the start of a paragraph and returns it as that sentence's anchor. A blank or misplaced mark is an error, so a mark is never voiced.
- `read_actions` reads `timeline.json`. `find_anchor_times` gives each anchor the start of the first later action whose step has that name, or else whose target contains it.
- `place_sentences` says when each sentence starts, and which frames are held for a late voice. `pad_speech` puts silence in front of an early one.
- `read_trim_seconds` is where the picture is cut: the last action plus the tail. `read_video_seconds` and `read_video_size` ask `ffprobe`.
## Pauses
- In a narration with at least one mark on an action, a click, double click, tap or key press waits for the sentence being spoken. `place_sentences` holds the frame before it until the sentence ends. One within a frame of a sentence's start, time 0 included, is not held and happens as it begins.
- This covers every sentence over the recording, marked or not. A `[at title]` or `[at closing]` mark alone turns nothing on, and an explainer has no timeline.
- A page load is never held. It shows what the sentence describes, so holding it leaves the old page on screen under those words.
- A narration with no mark is not paused. Each sentence would let one click through, and the words would drift from the picture.
- A hold never delays past the next marked action; that sentence takes over there.
## Cards
- `read_cards` checks the file, through `read_card` and `read_chapters`. An error names the file.
- `group_sentences` says which part each sentence is voiced in: title, main or closing. `chain_starts` times the sentences over one card, and `build_cue_srt` writes the cues.
- `card_length` is the longer of the setting and the voice, or 0 when the setting is 0. `non_negative_seconds` checks a duration.
- `finished_time` moves a recording time past the frames held before it, so a chapter starts where its action now falls.
