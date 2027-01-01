---
capability: process-explainer-architecture-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.process_explainer.architecture_check.is_architecture@021dc84bcd, cosa.agents.process_explainer.architecture_check.read_architecture@bf76268ca1,
  cosa.agents.process_explainer.architecture_check.check_architecture@d20226bd12, cosa.agents.process_explainer.architecture_check.pin_architecture@68e8217270
]
---
# Process explainer: the architecture check and the pins
One function checks the code and the settings of an architecture drawing, and a second writes its pins when Rick approves the stills. A drawing with no `code` or `setting` source is left alone.

- `architecture_check.check_architecture( scene_path, repos, folder, config=None )` runs [[process-explainer-code-check]] and the settings check, and adds an `architecture` record to the `checks.json` that `checks.check_explainer` wrote.
- The record holds the result and what the settings check found. It also holds what the code check found, with each repo's commit and whether its checkout was clean.
- The result is `refused` when a name is made up or a setting disagrees. It is `could not check` when a repo could not be read. A function changed since its pin is listed, and does not change the result.
- On `refused` or `could not check` it raises `ChecksFailed`, with each fault on a line. It returns `None` for a drawing with no architecture.
- `checks.may_be_narrated` says no to a `checks.json` whose architecture result is not `pass`. `check_explainer` ignores the record when it judges, so the architecture check runs after it, every time.
- `architecture_check.pin_architecture( scene_path, repos, folder, config=None )` writes `pins`, each `code` name with its pin, into the scene file. It refuses a drawing that does not pass, and writes nothing then.
- Pinning moves the scene file hash in `checks.json`, because a pin reaches no judged line, so the judge is not asked again.
- The job and the host command each add one call after `check_explainer` returns: `architecture_check.check_architecture( scene_path, repos, folder )`.
- Rick's Narrate click approves the drawing. `run_folder.pin_approved` then calls `pin_architecture` on the run's scene copy, and the pins are copied back with the words. For a run narrated before that: `host_command pin <run id>`, then `copy-back <run id>`.
