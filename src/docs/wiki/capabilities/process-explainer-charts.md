---
capability: process-explainer-charts
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.draw.draw@f100ba82fb
  - cosa.agents.process_explainer.layout.find_frame@6775965470
  - cosa.agents.process_explainer.layout.meets@4e4ecd2f09
  - cosa.agents.process_explainer.layout.surround@b966178190
  - cosa.agents.process_explainer.layout.find_area@b3b23d67c6
  - cosa.agents.process_explainer.layout.find_middle@6b86b62fcd
  - cosa.agents.process_explainer.layout.lay_out@08f5e17200
  - cosa.agents.process_explainer.layout.note_middle@d0fa1a286a
  - cosa.agents.process_explainer.style.capital_height@d345be5c6b
  - cosa.agents.process_explainer.style.embed_font@26f31a8e3b
  - cosa.agents.process_explainer.style.measure_text@7b0fb764e4
  - cosa.agents.process_explainer.style.wrap_label@f6879fe4fd
---
# Process explainer: the charts
`draw( scenes, times, t )` (`src/cosa/agents/process_explainer/draw.py`) returns one moment of a [[process-explainer]] as SVG, 1920 by 1080 pixels. A grid `canvas` makes a larger drawing, and `find_frame` says which part fills the frame. The same arguments always give the same text. The bottom 216 pixels stay clear for the captions ([[demo-video]]).

- `times` has one entry per scene: `start` and `end` in seconds, and `lines`, the `start` and `end` of each of its lines.
- The first call lays the whole file out and takes about 40 ms, a later one about 1 ms. It raises `ScriptError` with every fault of every scene, whichever moment is asked for.
- The moment where two scenes meet belongs to the second one. To see how a scene ends, ask for a moment just before its end.

| Motion | What it shows |
|---|---|
| `build` | starts from the scene before it, or empty; what is gone fades, then each new element arrives in the first line that names it |
| `morph` | what is gone fades, what stays moves during the first line and then takes on a new label or kind, what is new arrives in its line |
| `trace` | its own elements throughout; the route lights one by one, with the arrow between two steps, in step with the lines that name them; such a line opens on an element it names |
| `still` | its own elements, the same throughout |

- A line's `on` lights an element that is already there, in any motion, and stays on through the next line that names it. An element that splits slides out of its source, and its arrow shows once it has landed.
- "Durations are not to scale" stands under a trace and under a scene whose `scale_note` is true.
- Refused: a label too wide or too high for its box, and a letter the font lacks. Also a box over a group's label, and an arrow's label with no clear place. A label breaks only at spaces. Leave an empty cell between two boxes when their arrow has a label.
- Take a one-line label in an element one row high. It fits in a grid of up to 6 rows for a `cell`, 9 for a `group` and 7 for the other kinds.
- `lay_out` (`layout.py`) scales the grid to the space above the captions. It leads each arrow between the boxes and never through one, except through a group. Two arrows run together only when they share an end.
- A `two_way` arrow has a head at each end. A scene's `view`, `dot` and `dim` frame, mark and fade parts ([[process-explainer]]). A scene's `key_point` fades in when its last line ends, over the dimmed chart, or on its own page with `key_point_page`.
- Each element is a group with `data-element`, each arrow one with `data-arrow`.

Colours, sizes, gaps and seconds are in `src/conf/process-explainer-style.json`; changing it changes the look with no code edited. The font is Inter SemiBold, `src/conf/fonts/`, with its licence beside it. Each SVG carries only the letters its file uses. `measure_text` (`style.py`) gives the width Chromium draws, because kerning and ligatures are off.
