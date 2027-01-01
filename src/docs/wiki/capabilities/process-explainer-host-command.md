---
capability: process-explainer-host-command
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.process_explainer.host_command.copy_back@3377c6d02a
  - cosa.agents.process_explainer.host_command.host_repos@fbe115e3db
  - cosa.agents.process_explainer.host_command.main@45054a28b2
  - cosa.agents.process_explainer.host_command.pin_narrated@06e3974006
  - cosa.agents.process_explainer.host_command.preview_seconds@923f22d99f
  - cosa.agents.process_explainer.host_command.read_budget@98414a36e7
  - cosa.agents.process_explainer.host_command.run_checks@4062973417
  - cosa.agents.process_explainer.host_command.word_budget@508123ff3a
  - cosa.agents.process_explainer.run_folder.pin_approved@baca5f50dc
  - cosa.agents.process_explainer.run_folder.words_not_copied_back@6e44b92f09
---
# Process explainer: the host command
`python -m cosa.agents.process_explainer.host_command <command>` is what the skill's session runs on the host. A scene file passes the same checks as in [[process-explainer-preview]].

## Commands
- `check <scene file>` (`run_checks`) draws a still per scene, runs the checks and prints each result.
- `budget <length>` (`read_budget`) prints how many words a video of that length holds. `--scenes N` takes N default pauses off first. With `--speaker` it uses that voice's rate. Without, it blends the default pair: `process explainer default asking speaker` says `process explainer asking speaker share` of the words and the default speaker answers. `word_budget` does the sum, without the silent cards.
- `copy-back <run id>` (`copy_back`) puts a run's edited scene file beside the explainer in one move, keeping the file's permissions.
- `pin <run id>` (`pin_narrated`) pins the drawing of a narrated run made before the Narrate click wrote pins.
- `main` exits 0 for success, 1 for a failed check or refused copy, and 2 for a request it could not read.

## Rules
- `host_repos()` gives the served repos with the server's project folder moved to the host's. A repo not on this host is left out.
- `preview_seconds` adds the title card or the spoken opening, every line at its speaker's rate, the scene pauses, the breaths and the closing card.
- `pin_approved` writes pins into a run's scene copy and marks the run edited. It keeps the copy's file times, so a narrated video stays current.
- `words_not_copied_back` is true when a run was edited and the present copy was not copied back.

## Don't
- Don't copy a scene file by hand. `copy_back` refuses a busy run, a changed source, a path leaving its repo and an unedited run.
