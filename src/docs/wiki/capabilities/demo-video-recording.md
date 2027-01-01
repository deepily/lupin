# Demo video recording

A P0 or P1 UI fix gets a silent video of the E2E test that proves it, with a timeline of the browser actions. The fixing seat adds a narration file. Speech, captions and the join are a separate, on-request step.

## Folder

`io/demo-videos/<release>/<row8>/` in the main checkout, which git ignores. `<row8>` is the first eight characters of the row id.

| file | written by | content |
|---|---|---|
| `video.webm` | the test-suite job | Playwright's recording of the one proving test |
| `timeline.json` | the test-suite job | `version`, `row_id`, `priority`, `job_id`, `recorded_at`, `video`, `tail_seconds`, `test`, `last_action_seconds`, `actions` (each with `t`, `end`, `action`, `target`) |
| `narration.txt` | the fixing seat | one speaker, UTF-8 plain text; a blank line ends a sentence |
| `title.txt`, `cards.json` | the test-suite job | the row's short title, and a title card made from it unless the seat wrote its own cards |
| `narrated.mp4` | the narration step | the video with voice and captions |

Times are seconds from the moment the page opened. Typed values are never noted.

## Recording

`src/scripts/submit-test-suite.py --test-types e2e_a --pytest-args "-k <test name>" --demo-video-row <row id>`

The script sends the row id in `env_vars`, and `--env` refuses these demo names. The job reads the priority itself from the server named by `demo video task store url`, and ignores any priority a caller sends. If the store cannot be read, nothing is recorded and the run goes on. The job records only when all of these hold.

- `demo video record enabled` is true. It is on in Development and Testing and off in Testing-GCS and by default.
- The priority is P0 or P1.
- The suite passed and exactly one test was recorded.

Otherwise the job says why on a low-priority card. A later recording replaces the video, timeline and title, and leaves `narration.txt` and `cards.json` alone. `demo video release` names the release folder and `demo video tail seconds` sets the tail.

## Writing the narration

While recording, the picture is held before each click, double click and tap. The viewer then sees the state being changed. `demo video click pause seconds` sets the hold. The hold is not noted as an action. A function given as a target is named `function <name>`.

Read `timeline.json` and write what the viewer is seeing at each point. When the picture is built, it is cut `tail_seconds` after the last action. Speech that runs longer holds the last frame. With a mark on an action, the picture also waits before a click until the sentence ends ([[demo-video-timing]]). A paragraph may start with `[at <text>]`. Its first sentence then starts at an action whose `target` contains that text, in any case. The action is the first such one after the previous mark's. The mark is not voiced or shown. An early voice waits in silence. A late voice holds the frame before the action. A mark with no later action, or one after the cut, stops the job before speech is bought.

## Code

- The recording and its timeline: [[demo-video-recording-code]]. The join: [[demo-video]]. Cards: [[demo-video-cards]].
- The gallery and the Narrate button: [[demo-video-gallery-and-narration]].
