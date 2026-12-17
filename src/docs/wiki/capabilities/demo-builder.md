# Demo builder

A plain-language brief becomes one clarification card, and the answers become a scene list. This is the first half of the demo builder: it records no video and buys no speech. The plan is `src/rnd/v0.2.6/2026.12.16-demo-builder-agent-plan.md`, slice 3.

## How it runs

`DemoBuilderJob` (`src/cosa/agents/demo_builder/job.py`, prefix `db`) runs in the agentic pool. It is submitted by name through `POST /api/v2/submit` with the command `agent router go to demo builder`, args `brief` and an optional `release`. Only an admin person's submit builds it, as for Narrate. It is not speakable and not on the router prompt.

| step | what happens |
|---|---|
| intake | a blank brief, or one over `demo builder max brief characters`, fails before any model call |
| folder | `io/demo-videos/<release>/demo-<8 hex>/` is created; `release` defaults to `demo video release` |
| understand | one bounded Claude Code call, with the read-only tools Read, Grep and Glob, reads the feature's code, wiki page and tests and returns facets and extras as JSON |
| card | one `present_choices` card: facets to keep, extras (left out when there are none), audience, length, free text |
| second round | only when the free text added something and `demo builder max card rounds` allows it; the model is told what was offered, kept and added |
| result | `scenes.json` in the demo's folder: kept facets then kept extras, numbered from 1 |

A card nobody answers fails the job; it never builds a demo from a default. Nothing kept, or a length the card did not offer, also fails it.

## `scenes.json`

Top-level keys: `demo_id`, `brief`, `summary`, `audience`, `length_seconds`, `rounds`, `notes` and `scenes`. `notes` is the free text left over after the last round. Each scene has `number`, `name`, `shows` and `kind`, which is `facet` or `extra`.

## Settings

Nine INI keys start with `demo builder`. Their endings are `model`, `max turns`, `max facets`, `max extras`, `max brief characters`, `max card rounds`, `card timeout seconds`, `audiences` and `length targets seconds`. Each has an explainer in `lupin-app-splainer.ini`. The model has no default in code.

## Not here yet

Live exploration, stills and the talk track are slice 4. The script card and the recording are slice 5. The landing and Narrate by demo id are slice 7. The demo folder helper is a stand-in until the replay runner's demo id (`src/lupin_mcp/demo_video/demo_replay.py`) merges. Then this job imports that one.
