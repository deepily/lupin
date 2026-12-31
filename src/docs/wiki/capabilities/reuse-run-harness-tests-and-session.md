---
capability: reuse-run-harness-tests-and-session
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  lupin_mcp.reuse_harness.acceptance.Acceptance@86be329e96, lupin_mcp.reuse_harness.acceptance.Acceptance.run@54eb8e0275, lupin_mcp.reuse_harness.session.events_of@121a323880,
  lupin_mcp.reuse_harness.session.blocks_of@e8adeb7fdd, lupin_mcp.reuse_harness.session.init_of@2a5948dc75, lupin_mcp.reuse_harness.session.surface_listed@0ce85043be,
  lupin_mcp.reuse_harness.session.surface_answered@2072ae9a48, lupin_mcp.reuse_harness.session.Sessions@6d32810076, lupin_mcp.reuse_harness.session.Sessions.bind@8cb4a647b1,
  lupin_mcp.reuse_harness.session.Sessions.probe@abb1fed41e, lupin_mcp.reuse_harness.session.Sessions.work@9c1a1c2f78, lupin_mcp.reuse_harness.session.answer_failure@deabc60e16,
  lupin_mcp.reuse_harness.session.surface_worked@45a8dcbef6, lupin_mcp.reuse_harness.session.probe_verdict@90af65003d, lupin_mcp.reuse_harness.session.probe_prompt@8ad3e03779,
]
---
# Reuse run harness: the tests and the session

This page covers the acceptance test port and the headless session port, which now serves the probes. The fleet port that drives a run is on [[reuse-run-harness-fleet]].

Named gap: no real `claude` command has been started. The deny rules and the hooks-off setting are proven against a fake command until the pilot.

## The acceptance tests
- `Acceptance` is the harness's own test port. It runs the tests and does not build the client. A run's verdicts come from the seat account's port ([[reuse-run-harness-seat-account]]).
- `run` runs the frozen tests from the run's tree against the run's server. The URL and the sender key are in the environment.
- `run` and every session set `LUPIN_ROOT` and `PYTHONPATH` to the run's tree. Inherited values would point back at the tree the harness runs from, which the pytest guard refuses.
- Before each run it compares the whole tree with the start commit (`refs/worktree/start`): tracked, untracked and committed changes. Any change outside `src/lupin_app/static` and `notes/` is `TESTS_TAMPERED`.
- The start commit must exist and have no parent, and `refs/worktree/frozen` must name the frozen commit. It may delete only client files, the arm's removals and the files `refs/worktree/removed` lists.
- A file hidden from git by an assume-unchanged or skip-worktree flag is refused. Ignored files are not examined.
- A test passes only if every case of it passed. A skip, an error, a missing case or an unreadable report is not a pass.
- Pytest that did not finish is `TESTS_NOT_RUN`, never a set of failures.
- The brief tells the builder to keep everything it creates, `package.json` included, inside the client folder.
## The headless session
- A session is a headless `claude -p` process with project hooks off. Both arms get the same MCP config.
- `probe` starts a short session and asks it to call one surface. For `check_exists` it asks a fresh need (`probe_prompt`) and passes only when the Jev server answered, so a dead key proxy fails.
- `surface_answered` reads the init event's tool and skill lists first, so a model that declines the prompt proves nothing. A call that was not refused also counts. A denied tool leaves the tool list. A denied skill stays in the skill list (measured on claude 2.1.310). Only the folder removal hides the reviewer. A call of the reviewer that the Skill tool answers with an unknown-skill error counts as refused, for that surface only. That reading judges a surface the arm denies. `probe_verdict` judges a surface the arm offers by `surface_worked`: the tool must be called and one call must answer, as `answer_failure` reads it. A listed tool that answers with an error, `KEY_UNREADABLE`, `CALL_FAILED`, `INDEX_STALE`, `NOT_LUPIN_TREE` or `DEPENDENCY_MISSING` does not count. `LOW_CONFIDENCE` and `NO_MATCH` are answers. The reviewer skill makes no lookup, so it is judged by its listing.
- Output with no init event, or none with a tool list, is `PROBE_BLIND`. It is never read as a denial.
- `work` runs one slice. The first slice starts the session with the brief and later slices resume it.
- Seat hours are the wall time times the seats. The slice also reports `seats`, the seats plus the most subagent calls in one message. Two own stops in a row mean it has finished.
- The builder's permission mode defaults to `bypassPermissions`. That default awaits a ruling.
