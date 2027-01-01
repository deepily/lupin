---
capability: process-explainer
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.scenes.check_scenes@23cf9e14a4
  - cosa.agents.process_explainer.scenes.find_explainer@0655f05521
  - cosa.agents.process_explainer.scenes.load_scenes@a10394dfb1
---
# Process explainer
A scene file, `<name>.scenes.json`, says what a narrated flow chart video shows and says. It sits beside its explainer, in any repo Lupin serves. `cosa.agents.process_explainer.scenes` reads it, and [[process-explainer-charts]] draws it. No times are in it.

- `load_scenes( path, repos )` reads and checks a file, and `check_scenes( data, repos )` checks data already read. The `process-explainer-video` skill writes a new one. Both return the data unchanged, or raise `ScriptError` with every problem, one per line. No text or name may hold a control character or half an emoji, but a tab or a line break is fine. `find_explainer( explainer, repos )` gives the explainer's path. It takes a `.md` file inside its repo, judged by where a link lands. It refuses a file the doc viewer would not serve, by its secrets list or the repo's folder list, and anything inside a `.git` folder.
- `repos` maps a repo's name to its `ScopeConfig`. The server passes what `build_scope_registry` returns. That is empty on the host, so a host caller passes the one repo the scene file is in, with the manifest `load_manifest_for_scope` reads. Without a manifest every folder is served ([[doc-viewer]]).

| Field | What it holds |
|---|---|
| `title`, `explainer`, `target_seconds` | the video's title; the explainer as `<repo>/<path>`; the length aimed for |
| `speaker` | optional, a name in `VOICE_TYPE_BY_SPEAKER` of [[podcast-audio-and-host-config]], in any case; the configured default narrator, Mr. Radio, when left out ([[process-explainer-voices]]) |
| `grid` | `columns` and `rows`, the chart's size in cells. Optional `canvas`: `width` and `height` of a drawing larger than the frame, and `captions`, false for a still |
| `title_card`, `closing_card`, `pins` | optional. A card is a `heading` and optional `lines` ([[demo-video-cards]]). A `topic` sentence on `title_card` gives a spoken opening (`opening.py`). `pins` gives each `code` name its pin |
| `misreadings`, `states` | a list of what the video must not imply; the names of one or two arrangements of the chart |
| `elements` | by name, then by each state it appears in: `column` and `row` from 1, `label`, `kind`. Optional: `width` and `height` in cells, 1 when left out, `splits_from`, another element whose place it starts from, `detail`, short lines under the label (not on a `group` or `person`), `status`, which needs a `source` that holds a `setting`, and `source` |
| `arrows` | by state, a list, which may be empty: `name`, `from`, `to`, optional `label`, `two_way` (true draws a head at each end, and a trace follows it either way), `status` (needing a `setting` in its `source`) and `source`. The two ends differ |
| `scenes` | in order: `name` (only letters, digits, spaces, dashes and underscores, because files are named after it), `motion`, `state` (the one it ends in), `shows` (what is on show when it ends, at least one element), one `quote` of three words or more from the explainer, `lines`. A trace also has a `route`, elements in order. `scale_note`, optional, is true or false. `view`, optional, lists the shown elements the camera frames. `dot`, optional, true sends a dot along each step of a trace. `dim`, optional, true fades what a line or step does not name. Optional too: `pause`, silent seconds after the last sentence, 0 to 10. `key_point`, one line of at most 60 characters, shown in that pause. `key_point_page`, true for a full page. `key_point_by`, who typed it. The pause lasts at least as long as the key point takes to read |
| `lines` | `text`, one sentence of at most 140 characters with no `[at ...]` mark, and optional `on`, the elements that arrive or light up with it, and optional `written_by`, who typed it in the viewer. Only the server writes the two `_by` fields. Optional `speaker`, exactly `Maria` or `Mr. Radio`, is who says this line; without it the file's narrator does. The name is never sent to the speech client, and it is no part of what the checks rule on. |

- A `kind` is `section`, `reviewer`, `cell`, `finding`, `card`, `person`, `group`, `blackbox`, `service`, `store`, `process` or `outside`. A `blackbox` is near black with white text, and stays black when a line names it. Only a `group` may overlap another element in a scene. A `source` holds at least one of `code`, as `repo:package.module.function`, `setting`, keys with text values, and `quote`; only their shape is read. A file with a `service`, `store`, `process` or `outside` is an architecture file, where every element but a `group` needs a `source`.
- A `motion` is `build`, `trace`, `morph` or `still`. A `morph` needs two states, and the scene before it in the other one. A `build` stays in the state of the scene before it. A first scene, a `trace` or a `still` may be in either.
- Every name in `shows` has a place in the scene's state. Every name in `route` and `on` is in `shows`. When a `build` brings in an element that splits, the source has a place in the same state. For a `morph`, it has one in the state being left.

```json
{
  "title": "How a snooze works", "explainer": "my-repo/docs/snooze.md", "target_seconds": 20, "title_card": { "heading": "How a snooze works", "topic": "Today we're talking about what a snooze does." },
  "grid": { "columns": 3, "rows": 1 }, "misreadings": [ "a snooze deletes the reminder" ], "states": [ "now" ],
  "elements": { "phone": { "now": { "column": 1, "row": 1, "label": "Phone", "kind": "person" } },
    "server": { "now": { "column": 3, "row": 1, "label": "Server", "kind": "section" } } },
  "arrows": { "now": [ { "name": "tap", "from": "phone", "to": "server", "label": "snooze" } ] },
  "scenes": [ { "name": "a-tap", "motion": "trace", "state": "now", "shows": [ "phone", "server" ], "route": [ "phone", "server" ],
    "quote": "the phone asks the server to wait", "key_point": "A snooze waits", "lines": [ { "speaker": "Maria", "text": "What does a tap do?" }, { "text": "It asks the server to wait.", "on": [ "server" ] } ] } ] }
```
