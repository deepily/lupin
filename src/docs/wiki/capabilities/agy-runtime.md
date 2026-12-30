---
capability: agy-runtime
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.orchestration.agy.runtime.run_agy@59d5f76e80, cosa.orchestration.agy.runtime.build_argv@d3c0856e3f, cosa.orchestration.agy.runtime.build_stdin@b3f14c6fa5, cosa.orchestration.agy.runtime.parse_result@4cf0b9da85,
  cosa.orchestration.agy.runtime.check_success_fields@117fc9e710, cosa.orchestration.agy.runtime.binary_fingerprint@cf6824ae86, cosa.orchestration.agy.runtime.agy_version@e95ea20cd0, cosa.orchestration.agy.runtime.agy_models@ff8cd918f5,
  cosa.orchestration.agy.runtime.AgyResult@3d9baf386d, cosa.orchestration.agy.runtime.AgyCallError@61dd254280, cosa.orchestration.agy.runtime.AgyUnavailable@9449e90231, cosa.orchestration.agy.runtime.AgyBinaryChanged@a400e6d663,
  cosa.orchestration.agy.runtime.read_picture@dfbd649ea1, cosa.orchestration.agy.runtime.copied_pictures@aa51f2c428, cosa.orchestration.agy.runtime.picture_settings@df98ac1f61, cosa.orchestration.agy.runtime.picture_prompt@c916b804a6,
  cosa.orchestration.agy.runtime.write_picture_agent@61712f52c6, cosa.orchestration.agy.runtime.check_pictures_read@5916322605 cosa.orchestration.agy.runtime.picture_read_infos@7f00c435d3, cosa.orchestration.agy.runtime.stream_events@279c526f68, cosa.orchestration.agy.runtime.remove_old_picture_folders@047ade2ddb, cosa.orchestration.agy.closed_call.ClosedCallError@8cc65b5d6d, cosa.orchestration.agy.closed_call.FolderChanged@b7ba80c94a, cosa.orchestration.agy.closed_call.ActionDenied@8024b57f6d, cosa.orchestration.agy.closed_call.run_closed_agy@5a2e99b582,
]
---
# Agy runtime

`run_agy` sends one prompt to a Gemini model through Google's `agy` command-line agent and returns the raw answer. The doc-lint harness uses it as a model transport, through `model_transport.configure_agy`.

## What it does
- `build_stdin` encodes the prompt as one stream-json line on standard input. The command line never carries it, so quotes, newlines and the kernel's argument cap do not matter.
- `build_argv` builds the print-mode command: an empty `-p=`, `--model`, a `--print-timeout` with a unit such as `300s`, `--new-project`, `--disable-slash-commands` and `--settings`. The settings are `LOCKDOWN_SETTINGS`, or the picture settings below. `--effort` and `--agent` appear only when given.
- `parse_result` returns the `result` of the last `result` event on standard output and skips lines that are not JSON objects. It refuses a run whose `init` event reports a permission mode the call did not ask for, and a successful run with no `init` event. `check_success_fields` then checks the five fields `AgyResult` is built from.
- `run_agy` returns an `AgyResult` only for exit 0, a `SUCCESS` status and a non-blank answer. The answer comes back unparsed.
- **Pictures**: pass `pictures=[ path, ... ]` with PNG, JPEG or WebP files. The prompt can call them picture 1, picture 2 and so on. `copied_pictures` copies them into a fresh folder under `/var/tmp`, removed after the call. `picture_prompt` tells the model where each copy is. The call runs as the agent `write_picture_agent` leaves in `workspace_dir`, whose one tool reads files. Pictures with an `agent` raise `ValueError`.
- **Why the mode differs**: `strict` refuses every file read, even one an allow rule names. So `picture_settings` asks for `request-review`, allows reading the picture folder and denies writes, commands, URLs and MCP. Print mode cannot ask, so it denies the rest. The temporary folder is open to agy with no rule. So a picture call sets `TMPDIR` to `/tmp` and denies reads there.
- `check_pictures_read` fails a picture call when agy denied an action, or a picture was never read. It also fails one with a step that is neither text nor a plain read of a copy, or that did not end in `DONE`. An event, step type or field that no real run has shown fails it too. `picture_read_infos` names the plain read it accepts, and adds `ImageOptions` with `MediaResolution` high for 1.6.1 only. It goes by agy's step events and `denied_actions`, never by the answer.
- A picture call first asks agy for its version and refuses any outside `PICTURE_AGY_VERSIONS`, which are 1.6.0 and 1.6.1. It is then pinned to that binary. `remove_old_picture_folders` clears copies that a killed call left more than a day ago.
- `binary_fingerprint` reads the binary's real path, size and modification time without starting it. `agy_version` does start agy, and returns the first line of `--version`. `agy_models` runs `agy models` and returns the listed model names in agy's order. The duplicate check's agy judge uses it to check its model name before any call. A failed start, a non-zero exit, a 60 second timeout or an empty list raises `AgyCallError`.
- The subprocess timeout is the call's limit plus 60 seconds, so agy reports its own timeout first.

## Don't
- Don't point `workspace_dir` at a repository. agy runs unsandboxed with that directory as its working directory. No flag that grants edits is passed. `LOCKDOWN_SETTINGS` turns Auto mode off and sets the tool permission to `strict` for each call without pictures, overriding the test VM's `always-proceed` settings file.
- Don't rely on `denied_actions` alone. It leaves out an action a deny rule refused and a read that failed. Those show only as a step that ended in `ERROR`.
- Don't expect the call to retry. The caller owns the retry policy.
- Don't take the fingerprint before `agy_version`. Starting agy can trigger its updater, so ask for the version first. The explainer's judge does take it first, so that a program which updates itself then is refused. In the server image agy cannot update: root owns the program and its folder, and `AGY_CLI_DISABLE_AUTO_UPDATE` is `true`. No other value switches the updater off.
- Don't expect a model to always write text. With the default agent it may try a tool, and print mode refuses it, so the answer is blank. Name a custom agent whose front matter says `tools: []` and `excludeDefaultComponents: true`. For text and nothing else, call `closed_call.run_closed_agy`. It gives the call a new folder that holds only such an agent. It raises `ActionDenied` when agy tried a tool and `FolderChanged` when the folder came back different, both a `ClosedCallError`.

## Invariants
- A timeout, a non-zero exit, a missing or failed result and a blank answer all raise `AgyCallError`.
- A non-zero exit whose last 2,000 error characters carry `(code 503)` raises `AgyUnavailable`, a subclass. The match is on that text, not on the exit code.
- An agy that is not signed in exits 1 within a second, with `authentication required` on standard error. So `run_agy` raises `AgyCallError` with that text. `agy login --status` exits 1 too, and 0 when signed in.
- With `pinned_fingerprint`, a changed binary raises `AgyBinaryChanged` before the call, and again after it when the binary changed while it ran. `denied_actions` is always a list, empty when print mode refused nothing.
- The fingerprint hashes no content, so a replacement with the same path, size and modification time goes unseen. The message and result shapes were read from agy 1.2.17, and again, unchanged, from 1.5.25, 1.5.26, 1.5.27, 1.5.29, 1.5.30, 1.5.32, 1.6.0, 1.6.1 and 1.6.6. In 1.6.6 a denied step ends in `ERROR` and carries an `error` field; before, it said `DONE`. The `(code 503)` text was read from 1.2.17 only. `model_transport.configure_agy` refuses any version outside `KNOWN_AGY_VERSIONS`, which is 1.5.25, 1.5.26, 1.5.27, 1.5.29, 1.5.30, 1.5.32, 1.6.0, 1.6.1 and 1.6.6. On a host the binary replaces itself, so a new release stops every agy run there until its output is read and the version added.
