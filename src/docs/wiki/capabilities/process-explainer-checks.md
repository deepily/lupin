---
capability: process-explainer-checks
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.process_explainer.checks.ChecksFailed@84a0e7ad7d, cosa.agents.process_explainer.checks.read_checked_files@7df3a8bdb3, cosa.agents.process_explainer.checks.read_checks@eef299bf80, cosa.agents.process_explainer.checks.find_false_quotes@102ec42780, cosa.agents.process_explainer.checks.is_accepted@1eb15f7096, cosa.agents.process_explainer.checks.may_be_narrated@fbba8b305a,
  cosa.agents.process_explainer.checks.hash_stills@1bd8330007, cosa.agents.process_explainer.checks.accept_line@4543828f41, cosa.agents.process_explainer.checks.check_explainer@9f20ce17c5, cosa.agents.process_explainer.judge.CouldNotCheck@eeec2ca99c, cosa.agents.process_explainer.judge.JudgeConfig@bda3976166,
  cosa.agents.process_explainer.judge.pin_agy@b7b29424f1, cosa.agents.process_explainer.judge.build_prompt@ab857e69c4, cosa.agents.process_explainer.judge.parse_judgements@19b7fd3b6d, cosa.agents.process_explainer.judge.ask_judge@30ca540590,
]
---
# Process explainer checks
Two checks a process explainer passes before any voice is bought. Each scene's quote must have at least three words and be in the explainer, character for character. Then a Gemini model, through one closed agy call ([[agy-runtime]]), rules on every narration line. The scene file is described in [[process-explainer]].

- `checks.check_explainer( scene_path, repos, folder )` runs both and writes `checks.json` in `folder`, where the drafts are. It returns the file's content when the video may be narrated. The two files are read again after the judge answers. Otherwise it raises `ChecksFailed`, whose `checks` attribute is that content and whose message gives one fault per line. `on_step( step )` hears `STEP_JUDGE` before each question to the judge and `STEP_RETRY` before each wait; what it raises passes unchanged.
- `checks.read_checks( scene_path, repos, folder )` gives a saved result back, or `None`. `None` means that the file is missing or malformed, or that its lines are not the scene file's own. It also means that the scene file or the explainer changed since.
- `checks.may_be_narrated( checks )` is the one rule for going on to the voice. Give it what `read_checks` returned just now, `None` included. It says yes when no quote is false and every line passed or has an acceptance that `checks.is_accepted( line )` counts. A recorded architecture result must also be `pass`. Ask it, never `result`, which keeps the judge's own finding.
- `checks.accept_line( scene_path, repos, folder, scene, line, *, rests_on, fault, reason, person )` records a person's acceptance of a refused or unchecked line. The page sends back the line's `rests_on`, `fault` and `reason` as it showed them, and a difference is refused. Only a route that knows the signed-in user may call it. It also refuses a false quote, a line that passed, and files changed since the check. A `typed_by` line that was refused or not checked is advice (`is_advice`): it stops no preview or narration. It keeps its result.
- `checks.read_checked_files( scene_path, repos )` gives the data, the explainer's text, both hashes and the lines to check. It refuses an explainer from a repo with no list of served folders, and the message says where to add one ([[doc-viewer]]).
- `checks.find_false_quotes( data, explainer )` lists each false or short quote with its scene, its `fault` and the nearest paragraph.

| In `checks.json` | What it holds |
|---|---|
| `result`, `cause`, `detail` | `pass`, `refused` or `could not check`. The last two are for `could not check` only |
| `quotes` | the false or short quotes. When there is one, the judge is not asked and `lines` is empty |
| `lines` | one per sentence: `scene`, `line`, `text`, `result`, `fault` (`adds` or `misleads`), `reason`, `acceptance` (`by`, `at`, `rests_on`, `fault`) and `rests_on`, a hash of everything its acceptance rests on. `typed_by` is there only when the server's typed record holds the same text and person |
| `judged` | the hashes of the scene file's content and the explainer, `stills` (null without stills, otherwise a hash of every still in order), the model, agy's version and the prompt's version |
| `agy_path`, `kept_calls` | the agy file that was run; the names of the kept raw outputs |

- A saved result is used again, with no call, only while all of `judged` is the same. An unchecked one is used again only when every line was accepted. A run that could not check leaves such a result as it is, and still stops.
- An acceptance counts while its `rests_on` and fault are the line's own; a new wording of the reason keeps it. A run that could not check carries it, and a later judgement with another fault drops it. A false quote clears every acceptance. A scene's `pause` and `key_point_page` reach no hash, so changing them keeps verdicts and acceptances. A `key_point` is judged as the entry after its scene's lines; new words need a new check.
- `judge.pin_agy()` picks `/usr/local/bin/agy` when it exists, as in the server's image, and otherwise the agy on `PATH`. It takes the fingerprint before it asks for the version, so a program that updates itself then is never run. `judge.JudgeConfig` reads the model, the time limit and the retry wait from `lupin-app.ini`.
- `judge.build_prompt` writes the prompt, `judge.ask_judge` makes the call and `judge.parse_judgements` reads the answer. A failure is `CouldNotCheck( cause, detail )`, and the module names the thirteen causes. Only `unavailable` is tried again, once. A check can take 675 seconds, under the 15 minutes after which a narration job's claim counts as dead. A caller that holds the claim renews it right after the check.
- With two voices, each line says who speaks it, and the judge is told a host calling the other by name is no claim.
- **Stills.** `check_explainer( ..., stills=[ paths ] )` takes one PNG, JPEG or WebP per scene, in order, from `record.write_stills( scenes, times, folder, lead )`. The judge then runs as the agent that can only read files. It reads each scene's picture beside the chart's text. `judge.STILLS_NOTE` names the faults a picture can show, such as a cut-off label. Reading a still is not a denied action. A result saved without the stills, or with other ones, is not used again. `checks.hash_stills` hashes them in order. A still that changes or goes during the check is `changed file`.
- Each call that could not be trusted is kept whole, as `agy-untrusted-<time>.json`. A request agy repeats by itself and then completes is not kept.
- Names, labels and sentences reach the judge as JSON strings inside randomly tagged blocks. `src/tests/unit/fixtures/process_explainer/judge-faults.json` holds the planted faults and the planted order the judge is measured on.
- The title and the cards are not judged. Nothing here locks the folder, so two callers must not check and accept at the same time.
