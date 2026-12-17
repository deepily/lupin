---
capability: process-explainer-checks
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.process_explainer.checks.ChecksFailed@84a0e7ad7d, cosa.agents.process_explainer.checks.read_checked_files@d12181e2bf, cosa.agents.process_explainer.checks.find_false_quotes@6dd67f0970, cosa.agents.process_explainer.checks.may_be_narrated@6eac71493e,
  cosa.agents.process_explainer.checks.accept_line@32b2119017, cosa.agents.process_explainer.checks.check_explainer@fc9c762026, cosa.agents.process_explainer.judge.CouldNotCheck@eeec2ca99c, cosa.agents.process_explainer.judge.JudgeConfig@bda3976166,
  cosa.agents.process_explainer.judge.pin_agy@881dd6e67a, cosa.agents.process_explainer.judge.build_prompt@114defafe2, cosa.agents.process_explainer.judge.parse_judgements@19b7fd3b6d, cosa.agents.process_explainer.judge.ask_judge@407b09c981,
]
---
# Process explainer checks
Two checks a process explainer passes before any voice is bought. Each scene's quote must be in the explainer, word for word. Then a Gemini model, through one closed agy call ([[agy-runtime]]), rules on every narration line. The scene file is described in [[process-explainer]].

- `checks.check_explainer( scene_path, repos, folder )` runs both and writes `checks.json` in `folder`, where the drafts are. It returns the file's content when the video may be narrated. Otherwise it raises `ChecksFailed`, whose `checks` attribute is that content and whose message gives one fault per line.
- `checks.may_be_narrated( checks )` is the one rule for going on to the voice. No quote is false, and every line passed or was accepted by a person. Ask it, never `result`, which keeps the judge's own finding.
- `checks.accept_line( scene_path, repos, folder, scene, line, person=... )` records a person's acceptance of a refused or unchecked line. Only a route that knows the signed-in user may call it. It refuses a false quote, a line that passed, and files changed since the check.
- `checks.read_checked_files( scene_path, repos )` gives the data, the explainer's text and both hashes. A caller holding an older `checks.json` compares the hashes with its `judged`.
- `checks.find_false_quotes( data, explainer )` lists each false quote with its scene and the nearest paragraph.

| In `checks.json` | What it holds |
|---|---|
| `result`, `cause`, `detail` | `pass`, `refused` or `could not check`. The last two are for `could not check` only |
| `quotes` | the false quotes. When there is one, the judge is not asked and `lines` is empty |
| `lines` | one per sentence: `scene`, `line`, `text`, `result`, `fault` (`adds` or `misleads`), `reason`, `acceptance` (`by`, `at`) and `rests_on`, the hash an acceptance is bound to |
| `judged` | the hashes of the scene file and the explainer, `stills` (null), the model, agy's version and the prompt's version |
| `agy_path`, `kept_calls` | the agy file that was run; the names of the kept raw outputs |

- A saved result is used again, with no call, only while all of `judged` is the same. An unchecked one is used again only when every line was accepted.
- An acceptance outlives a new judgement only while the judge's finding on that line and everything it rests on are the same. A false quote clears every acceptance.
- `judge.pin_agy()` picks `/usr/local/bin/agy` when it exists, as in the server's image, and otherwise the agy on `PATH`. `judge.JudgeConfig` reads the model, the time limit and the retry wait from `lupin-app.ini`.
- `judge.build_prompt` writes the prompt, `judge.ask_judge` makes the call and `judge.parse_judgements` reads the answer. A failure is `CouldNotCheck( cause, detail )`, and the module names the twelve causes. Only `unavailable` is tried again, once.
- Each call that could not be trusted is kept whole, as `agy-untrusted-<time>.json`. A request agy repeats by itself and then completes is not kept.
- The title and the cards are not judged. Nothing here locks the folder, so two callers must not check and accept at the same time.
