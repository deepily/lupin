# Demo video cards

A `cards.json` beside `narration.txt` adds a title card, a closing card and chapter captions to the narrated video.

## The file

`title` and `closing` each hold a `heading` and a list of `lines`. `chapters` is a list of `at` and `caption` pairs. Every part is optional.

## What the join does

- A chapter's `at` names the first recorded action whose target holds that text, after the previous chapter's action.
- Its caption shows at the top from that action until the next chapter's.
- A paragraph starting `[at title]` is voiced over the title card, and `[at closing]` over the closing card.
- Paragraphs with no mark stay with the mark before them. After `[at title]`, mark the first paragraph about the recording, or the title card lasts for the whole narration.
- A card lasts its setting or its voice, whichever is longer.
- A card whose setting is 0, or that the file lacks, is left out.
- A mark for a missing card stops the job before speech is bought.

## Settings

| INI key | default | meaning |
|---|---|---|
| `demo video title card seconds` | 4.0 | how long the title card shows, read when a video is narrated |
| `demo video closing card seconds` | 4.0 | how long the closing card shows, read when a video is narrated |
| `demo video click pause seconds` | 1.0 | the pause before each click while recording; 0 is none |

A changed card length does not rebuild a video that is already narrated. Save `cards.json` or `narration.txt` again, then press Narrate.

## Code

- `lupin_mcp.demo_video.cards`: reads and checks the file and does the card sums.
- `lupin_mcp.demo_video.compose`: draws the cards, shifts the voice and writes the mp4.
