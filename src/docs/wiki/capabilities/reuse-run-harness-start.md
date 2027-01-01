---
capability: reuse-run-harness-start
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.driver.image_of@292ecb1da0
  - lupin_mcp.reuse_harness.driver.run_dir_of@9fa8dc9b7c
  - lupin_mcp.reuse_harness.driver.make_key@28fd368a5d
  - lupin_mcp.reuse_harness.driver.build_ports@d2df0d2e91
  - lupin_mcp.reuse_harness.driver.execute@3390406653
  - lupin_mcp.reuse_harness.driver.dry_run@a3fec77fc6
  - lupin_mcp.reuse_harness.driver.parse@ea16b32c55
  - lupin_mcp.reuse_harness.driver.main@d60423823c
  - lupin_mcp.reuse_harness.log.RunLog@bed612fd92
  - lupin_mcp.reuse_harness.log.RunLog.write@d15f7ea029
---
# Reuse run harness: starting a run

This page covers the command and the files of a run. The run itself is described in [[reuse-run-harness]].

## The command
- `python -m lupin_mcp.reuse_harness` takes the repo, a data root, a run id, the arm, the model and the frozen sha. It also takes `--cap-working-days` or `--pilot`, never both. The cap counts working days of the clock, so a crew and a lone seat reach it at the same moment.
- `main` builds the spec from the frozen commit. It then runs the arm, or with `--dry-run` it only proves the arm. It exits 0 when done, 2 for a refusal and 3 when stopped by a signal ([[reuse-run-harness-stop]]).
- A run needs `--start-reds`, the list of unit tests the starting state reddens, measured at the frozen sha ([[reuse-run-harness-start-reds]]). `main` refuses a run without it, or with a list measured at another commit, with `NO_START_REDS`. It puts the list's ids in the spec as `deselect`. A dry run needs no list.
- `--pilot` is the unscored first pair: no cap, stopped by the 10-working-day guard. See [[reuse-run-harness-measure]].
- A dry run cuts the tree and its start commit, probes the four surfaces and removes the tree. When the probes can start a crew member, `dry_run` also answers for it. The key is `crew_lookup` with the tools and `crew` without them. It starts no server and no database. With seats of the seat account it makes that account's tree before the probes, then stops its processes and moves its leftovers aside. It removes the run profile the probes needed. When stopping fails, the refusal also says what the proof gave. A scored run needs its commit on `main`. A pilot or dry run needs it on `HEAD`.
- `build_ports` makes one fresh sender key per run. The server, the tests and the session share it. For an arm with the tools, the test port also keeps the run's lookup records.
- Its session port is `FleetSessions`, which starts the first seat through the launcher of the repo root and probes with headless sessions ([[reuse-run-harness-fleet]]). The run profile is written to `run-profile.json` in the run's folder, outside every tree.
- Further options are on [[reuse-run-harness-options]]. The seat account runs the tests that judge a run ([[reuse-run-harness-seat-account]]).
- The image comes from `image_of`, which reads the test service of `docker-compose.yml`.
- `--mcp-config` names the MCP servers for both arms. Without it `write_config` writes one in the data root, the same for either arm ([[reuse-run-harness-live-check]]).

## The files
- A run lives in `<data root>/<arm label>/<run id>/`, so no folder says which arm made it.
- It holds `log.jsonl`, the junit reports and `result.json`. The semantic scorer reads `result.json`.
- `execute` refuses a second `result.json` in one folder. `RunLog` refuses a record with a key called `arm`.
- The run id must not name the arm. `--status-dir` names a folder where a run keeps `<run id>.json`, saying how it is doing ([[reuse-run-harness-status]]).

## Don't
- Don't hand a run id that says `with` or `without`.
- Don't print the sender key. It lives in the environment of the processes that need it.
