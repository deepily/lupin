# Demo builder

A plain-language brief becomes one clarification card, and the answers become a scene list. The job then tries the scenes out and writes a demo script ([[demo-builder-exploration]]). One more card shows the talk track, and a yes records the silent video. It buys no speech. The plan is `src/rnd/v0.2.6/2026.12.16-demo-builder-agent-plan.md`, slices 3 to 7.

## How it runs

`DemoBuilderJob` (`src/cosa/agents/demo_builder/job.py`, prefix `db`) runs in the agentic pool. It is submitted by name through `POST /api/v2/submit` with the command `agent router go to demo builder`, args `brief` and an optional `release`. Only the operator's own admin login may submit it, because nobody else may answer its cards. It is not speakable and not on the router prompt.

| step | what happens |
|---|---|
| intake | a blank or over-long brief, a bad `release`, or a card setting with fewer than two entries fails before any model call |
| understand | one bounded Claude Code call, with the read-only tools Read, Grep and Glob, runs in the project root, reads the feature's code, wiki page and tests, and returns facets and extras as JSON |
| card | one `present_choices` card: facets to keep, extras (left out when there are none), audience, length, free text (left out of the last round). Both tick-any questions end with "None of these" |
| second round | only when something was written in, or other ideas were asked for. `demo builder max card rounds` is the limit. What was kept is offered again even if the model drops it (`carry_kept`) |
| result | `scenes.json` in a new `io/demo-videos/<release>/<demo id>/`, the replay runner's folder (`release` defaults to `demo video release`): kept facets then kept extras, numbered from 1 |

A card nobody answers, or that anyone but the operator answers, fails the job. So does nothing kept with no round left. A length may be written in, such as "90 seconds". One that cannot be read, or that has other words beside it, goes to the next round. In the last round it becomes the first length offered, and the notes name it. A cancel is seen after every model call and card. None of these leaves a folder.

## The script card

`script_card.py` builds it and `edit_texts` sends it: one text box per spoken line, filled in, then a last box for yes or no. The abstract links each scene's stills and names what was left out or refused. A lone dash makes a line silent. Only a plain yes records. Any other answer, or a talk track over `demo narration max characters`, sends the card again with his edits and the reason.

An unanswered card, or one closed with the ✕, is sent again every `card timeout seconds`, `script card asks` times in all. After that the job fails and the script stays. A no saves his edits and records nothing. A comment beside a yes sends the card again, because the job cannot act on it. A yes replays `script.json` once more. `record_demo` moves `video.webm`, `timeline.json` and `title.txt` into the folder. The gallery then lists it as a feature demo ([[demo-video-gallery-and-narration]]). The card that follows has the video, the Narrate link and the scene list. Every ticket the brief names by its full id gets both links.

## `scenes.json`

Top-level keys: `demo_id`, `brief`, `summary`, `audience`, `length_seconds`, `rounds`, `notes` and `scenes`. `notes` is the free text left over after the last round. Each scene has `number`, `name`, `shows` and `kind`, which is `facet` or `extra`.

## Settings

Twelve INI keys start with `demo builder`. For the model calls: `model` and `max turns`. For the cards: `max facets`, `max extras`, `max brief characters`, `max card rounds`, `card timeout seconds`, `script card asks`, `audiences` and `length targets seconds`. For trying scenes out: `max scene tries` and `replay timeout seconds`. Each has an explainer in `lupin-app-splainer.ini`. The model has no default in code.

## Not here yet

The videos are not published outside this host yet.
