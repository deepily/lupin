# Demo builder

A plain-language brief becomes one clarification card, and the answers become a scene list. The job then tries the scenes out and writes a demo script ([[demo-builder-exploration]]). It buys no speech. The plan is `src/rnd/v0.2.6/2026.12.16-demo-builder-agent-plan.md`, slices 3 and 4.

## How it runs

`DemoBuilderJob` (`src/cosa/agents/demo_builder/job.py`, prefix `db`) runs in the agentic pool. It is submitted by name through `POST /api/v2/submit` with the command `agent router go to demo builder`, args `brief` and an optional `release`. Only an admin person's submit builds it, as for Narrate. It is not speakable and not on the router prompt.

| step | what happens |
|---|---|
| intake | a blank or over-long brief, a bad `release`, or a card setting with fewer than two entries fails before any model call |
| understand | one bounded Claude Code call, with the read-only tools Read, Grep and Glob, runs in the project root, reads the feature's code, wiki page and tests, and returns facets and extras as JSON |
| card | one `present_choices` card: facets to keep, extras (left out when there are none), audience, length, free text (left out of the last round). Both tick-any questions end with "None of these" |
| second round | only when something was written in, or other ideas were asked for. `demo builder max card rounds` is the limit. What was kept is offered again even if the model drops it (`carry_kept`) |
| result | `scenes.json` in a new `io/demo-videos/<release>/<demo id>/`, the replay runner's folder (`release` defaults to `demo video release`): kept facets then kept extras, numbered from 1 |

A card nobody answers, or that anyone but the operator answers, fails the job. So does nothing kept with no round left. A length may be written in, such as "90 seconds". One that cannot be read, or that has other words beside it, goes to the next round. In the last round it becomes the first length offered, and the notes name it. A cancel is seen after every model call and card. None of these leaves a folder.

## `scenes.json`

Top-level keys: `demo_id`, `brief`, `summary`, `audience`, `length_seconds`, `rounds`, `notes` and `scenes`. `notes` is the free text left over after the last round. Each scene has `number`, `name`, `shows` and `kind`, which is `facet` or `extra`.

## Settings

Eleven INI keys start with `demo builder`. For the model calls: `model` and `max turns`. For the card: `max facets`, `max extras`, `max brief characters`, `max card rounds`, `card timeout seconds`, `audiences` and `length targets seconds`. For trying scenes out: `max scene tries` and `replay timeout seconds`. Each has an explainer in `lupin-app-splainer.ini`. The model has no default in code.

## Not here yet

The script card and the recording are slice 5. The landing and Narrate by demo id are slice 7.
