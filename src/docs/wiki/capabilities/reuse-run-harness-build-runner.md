---
capability: reuse-run-harness-build-runner
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.build_runner.Runner@38601ddca3
  - lupin_mcp.reuse_harness.build_runner.load_list@edee0ccfbf
  - lupin_mcp.reuse_harness.build_runner.main@4e96ac38f3
  - lupin_mcp.reuse_harness.build_runner.Stop@e72407e738
---
# Reuse build runner: a list of builds on the test VM

`build_runner.py` works through a written list of builds on the VM, one at a time. It needs neither the development computer nor a Google login. It starts runs the same way [[reuse-run-harness-start]] does.

## Using it
- Copy the file and the list to `$E/runner`. `Runner` refuses a list the seat lockout would not hide. Start it there:
```bash
E=/mnt/lupin-data/reuse-experiment
systemd-run --user --unit=reuse-runner --property=WorkingDirectory=$PWD --setenv=PYTHONPATH=$E/lupin/src \
    $E/lupin/.venv/bin/python -u $PWD/build_runner.py $PWD/list.json
```
- The list is JSON: `end_after`, `frozen_sha`, `harness_sha`, `model_id`, and `builds` with `run_id`, `arm` and `hours`. `load_list` refuses anything else.
- The login must linger, or `Runner` refuses: its units would stop with the connection.

## What one build does
- Lockout, trial start, its answers checked, lockout again. The arm is `nothing`, `crew` or `everything`.
- `crew` wants all four surfaces off and `"crew": "yes"`; `everything` wants them on and a crew lookup.
- A stop timer, the real start, the token watch, and a look after three minutes.
- A wait for the end, the end checks, then timer and token watch stopped and the seat account locked out.

## When it goes on
- A clean end means the end record says success with exit 0, cleanup `not_needed` and no problems.
- The VM must also hold no run, no seat process and no container of the run, and the run must have a `result.json`.
- A `stop` other than `all_pass` is still a result. Two in a row stop the list, after the second is closed.
- Anything else is a stop. It raises `Stop`, writes a `stopped` line and leaves everything as it is. The stop timer stays armed.

## Between builds
- A file named `<list>.pause` holds it before the next build. Removing the file lets it go on.
- Nothing starts at or after `end_after`, checked again after the trial start. A running build finishes.
- `<list>.status.jsonl` gets one line per step. A restart skips closed builds and refuses a half-built one; `main` returns 2 for a bad list.
