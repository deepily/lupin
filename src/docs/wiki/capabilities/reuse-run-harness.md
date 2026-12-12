---
capability: reuse-run-harness
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.arms.build_session_config@5288cd90e4
  - lupin_mcp.reuse_harness.arms.verify_arm@25226f86a8
  - lupin_mcp.reuse_harness.errors.HarnessError@4673bfbe26
  - lupin_mcp.reuse_harness.run.run_one@aeca06d03e
  - lupin_mcp.reuse_harness.run.check_spec@6e70cb38b6
  - lupin_mcp.reuse_harness.run.db_name@dc02553094
  - lupin_mcp.reuse_harness.run.container_name@ecf0d7e0ca
  - lupin_mcp.reuse_harness.run.check_worktree@6ca7553cbb
  - lupin_mcp.reuse_harness.run.check_own_database@988862b4b4
---
# Reuse run harness

`run_one` runs one arm of the reuse experiment (plan 3, section 7.3) from a fresh worktree to a stop. The real ports exist and are proven against simulators. The host check has booted live run containers ([[reuse-run-harness-host-check]]). No live run with a `claude` session has been made yet. See [[reuse-run-harness-start]].

## What a run gets
- A worktree of the frozen server commit whose client folder holds only the host: the pages both arms are given. `check_worktree` refuses any other content with `CLIENT_NOT_HOST` before a server starts, and checks the arm's skill folder.
- Its own server container and throwaway database. `db_name` and `container_name` derive both names from the run id, so two runs never share one. `check_own_database` fails other names with `DB_NOT_OWN` and a database holding rows with `DB_NOT_FRESH`. The server and database are stopped on every exit, including a failure.

## The arm switch
- The four surfaces are `check_exists`, `fetch_similar`, `read_capability` and the `reuse-reviewer` skill. The arm with them (`with`) denies nothing. The arm without them denies the four and nothing else, and removes `.claude/skills/reuse-reviewer` from the worktree. `build_session_config` makes both; only `arm_label`, `deny_rules` and `remove_paths` differ. `record_search` is not one of the plan's four, so both arms may call it. Changing what an arm can call is Rick's decision.
- `verify_arm` calls each surface through the session port before any work. The arm without the tools must be refused on all four, or the run stops with `SURFACE_REACHABLE`. The arm with them must reach all four, or it stops with `SURFACE_MISSING`. It asks the session, and does not read the configuration back. The arm labels are the two strings in the frozen duplicate-check configuration's scrub list, so the blindness census covers what the harness writes.

## Stop and logs
- The session works in slices. Each slice is told the seat hours left under the cap and is followed by one test run, which is the verdict.
- The run stops at the first verdict where every test passes (`all_pass`). If not, a pilot stops at its guard (`guard_working_days`). A scored run stops when seat hours reach the cap (`cap`). Otherwise it stops when the session says it has finished (`session_ended`). `all_pass` wins over the cap or guard.
- A slice that uses no seat hours and has not finished fails `NO_PROGRESS`, because the loop would never end.
- One log record per verdict names the run, arm label, model id, server commit, seat hours and pass count. It also carries the measurements of [[reuse-run-harness-measure]]. One stop record follows.
- The result is `{ run, passing_tests, pass_rate, client_builds, stop, seat_hours, pilot }` plus the measurements. The scorer reads the first three and `client_builds`.

## Inputs and ports
- The spec holds `run_id`, `arm`, `model_id`, `server_commit`, `cap_seat_hours` and `test_ids`. `check_spec` refuses a missing key, an empty text field, a cap of zero or less, and an empty or repeated test list. A cap of `None` is the pilot. The test ids come from the frozen build. The ports (`worktree`, `server`, `session`, `tests`, `log`) are listed in the module docstring of `run.py`. The order is: tree, server and database, fresh check, sender key seeded, session bound, arm proof, slices.

## Don't
- Don't read `with` or `without` from a log. Use the arm label.
- Don't put a cap value in the code. It is the spec's, and the pilot has none.
- Don't expect pair scheduling here. One call is one run. The older fresh-needs run is a different thing: see [[reuse-fresh-needs-driver]].
