---
capability: reuse-run-harness-options
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.hold.held@01d8a8cc8e
  - lupin_mcp.reuse_harness.run.workflow_sha@b271879e54
  - lupin_mcp.reuse_harness.sheet_config.load@1b292c9f5c
---
# Reuse run harness: further options

The options of the run command that are off unless given. The command itself is on [[reuse-run-harness-start]].

- With `--status-dir` the run keeps `<run-id>.json` there, saying how it is doing. A dry run writes none.
- `--hold-dir` keeps a hold file there while the run or dry run lasts (`hold.held`). `lupin-vm.sh` refuses to change or stop the VM while a file is in `/mnt/lupin-data/reuse-experiment/HOLD.d`. A run is refused while another run's file is there. With `--keep-hold-on-failure`, which `harness-run` always gives, a failed or stopped run leaves its file for the cleanup step ([[reuse-run-harness-stop]]).
- `--workflow-stamp` names the file `push-repo` wrote beside the workflow documents. `workflow_sha` reads its commit, and the run's records hold it. A stamp with no commit is refused.
- `--sheet-config` names the answer sheet settings both arms share. `sheet_config.load` checks them, and that the freeze point verifies. Anything else is refused with `BAD_SPEC`. `--sheet-freeze` replaces the freeze point the file names.
- `--model-route` is `max` or `vertex`. `vertex` is refused today, because a run has no key of its own yet.
- With `--require-metadata-blocked` a run starts only when a probe container could not reach the metadata server. A dry run prints that answer.
- `boot_tests` is the harness's own test port, for the host and live checks. The seat account runs the tests that judge a run ([[reuse-run-harness-seat-account]]).
