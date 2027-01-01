---
capability: reuse-run-harness
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.arms.build_session_config@7733c6ac34
  - lupin_mcp.reuse_harness.arms.verify_arm@3dca83d31d
  - lupin_mcp.reuse_harness.errors.HarnessError@4673bfbe26
  - lupin_mcp.reuse_harness.run.run_one@3bae23b8a0
  - lupin_mcp.reuse_harness.run.check_spec@2b564f152f
  - lupin_mcp.reuse_harness.run.split_tests@7fdee4fa55
  - lupin_mcp.reuse_harness.run.db_name@dc02553094
  - lupin_mcp.reuse_harness.run.container_name@ecf0d7e0ca
  - lupin_mcp.reuse_harness.run.check_worktree@6ca7553cbb
  - lupin_mcp.reuse_harness.run.check_own_database@988862b4b4
  - lupin_mcp.reuse_harness.arms.check_arm@57b414b4de
  - lupin_mcp.reuse_harness.arms.deny_rules_of@64469427ea
  - lupin_mcp.reuse_harness.arms.start_of@fcda92f85d
---
# Reuse run harness

`run_one` runs one arm of the reuse experiment (plan 3, section 7.3) from a fresh worktree to a stop. The real ports exist and are proven against simulators. The host check has booted live run containers ([[reuse-run-harness-host-check]]). No live run with a `claude` session has been made yet. See [[reuse-run-harness-start]].
## What a run gets
- A worktree of the frozen server commit with a starting state committed on top ([[reuse-run-harness-start-tree]]). `run_one` passes the spec's `deselect` list, empty when absent, into the start. So the tree's unit tier leaves out the tests its starting state reddens ([[reuse-run-harness-start-reds]]). Its client folder holds only the host, the pages both arms are given. `check_worktree` refuses any other content with `CLIENT_NOT_HOST` before a server starts, and checks the arm's skill folder.
- Its own server container and throwaway database. `db_name` and `container_name` derive both names from the run id, so two runs never share one. `check_own_database` fails other names with `DB_NOT_OWN` and a database holding rows with `DB_NOT_FRESH`. The server and database are stopped on every exit, including a failure.
## The arm switch
- There are five arms: `everything`, `nothing`, `planning`, `team` and `crew`. `everything` has the plan review, the build team and the reuse tools; `nothing` has none. `planning` has the review and the tools, `team` the team and the tools. `crew` has the review and the team without the tools: the tree of `nothing`, and the brief of `everything` with no tool named. Its run label is kept in the harness, not in the frozen scoring settings, and the duplicate counter refuses a client that holds it. `check_arm` refuses any other name.
- `deny_rules_of` denies `Agent`, `Task` and `Workflow` in every arm, and the two ask tools the answer sheet cannot serve, `ask_open_ended_batch` and `AskUserQuestion`. An arm without tools is also denied the four surfaces (`check_exists`, `fetch_similar`, `read_capability`, the `reuse-reviewer` skill), `record_search` and `replay`. `nothing`, which has no crew, is also denied spawning and the review and team skills.
- `start_of` says what the arm's tree leaves out. `build_session_config` puts both together; `may_spawn` is false only for `nothing`. Only `everything` and `nothing` have a scoring label, so it refuses the other two with `BAD_ARM`.
- `verify_arm` calls each surface through the session port before any work. In an arm with the tools all four must work, so a listed tool that fails its call is `SURFACE_MISSING`. The arm without them must reach none (`SURFACE_REACHABLE`). It asks the session, and does not read the configuration back.
## Stop and logs
- The session works in slices ([[reuse-run-harness-fleet]]). Each slice is told the working hours left under the cap, or the pilot's guard, whatever the seats. One test run, the verdict, follows. A slice with no seat hours that has not finished fails `NO_PROGRESS`.
- The run stops at the first verdict where every test passes (`all_pass`). If not, a pilot stops at its guard (`guard_working_days`). A scored run stops when its working days reach the cap (`cap`). Seat hours are still logged, but do not move the cap. Otherwise it stops when the session says it has finished (`session_ended`). `all_pass` wins over the cap or guard. In an arm with the tools the first `all_pass` is saved as `before-final-review.bundle` and logged as `before_final_review`. The seat is then woken once to review its own code. After the stop the seats are closed and the last commit is tested once more. That final run gives the result's counts and writes a `final` record. An `all_pass` it does not repeat becomes `final_not_all_pass`. The server and database are stopped on every exit. Each change of phase goes to the status file ([[reuse-run-harness-status]]).
- Only `SCORED_FILES`, `test_notifications.py` and `test_queue.py`, are scored (Rick, 12 and 31 December 2026); `split_tests` splits ids by file. `all_pass` still needs every host test, and `run_one` refuses a spec with no scored test.
- A verdict record names the run, arm label, model id, server commit, seat hours, `passing_tests` of `total_tests` and `host_passing_tests` of `host_tests`. It carries the measurements of [[reuse-run-harness-measure]]; a stop record follows. The result adds `pass_rate`, `scored_tests`, `client_builds`, `stop` and `pilot`. Records also hold `workflow_sha` and `server_model_route` when the spec names them, and whether the server reached its memory limit.
## Inputs and ports
- The spec holds `run_id`, `arm`, `model_id`, `server_commit`, `cap_working_days` and `test_ids`. `check_spec` refuses a missing key, an empty text field, a cap of zero or less, and an empty or repeated test list. A cap of `None` is the pilot. The test ids come from the frozen build. The ports (`worktree`, `server`, `session`, `tests`, `log`, `meter`, `clock`) are listed in the module docstring of `run.py`. The order is: tree, server and database, fresh check, sender key seeded, seat's tree sent, session bound, arm proof, slices.
## Don't
- Don't read `with` or `without` from a log. Use the arm label.
- Don't put a cap value in the code. It is the spec's, and the pilot has none.
- Don't expect pair scheduling here. One call is one run. The older fresh-needs run is a different thing: see [[reuse-fresh-needs-driver]].
