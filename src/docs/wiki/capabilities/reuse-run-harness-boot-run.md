---
capability: reuse-run-harness-boot-run
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.boot_run.boot_and_test@bb526d3600
---
# Reuse run harness: the shared boot sequence

The live check and the host check both boot a run's server and run the boot tests against it. This page covers the one routine they share. See [[reuse-run-harness-live-check]] and [[reuse-run-harness-host-check]] for the checks.

## What it does
- `boot_and_test` cuts the run's tree, starts the server, seeds it, runs the boot tests, stops the server and removes the tree.
- A check adds its own steps through three optional hooks. `check_tree( path, config )` runs once the tree is cut, before any server starts. `check_server( handle )` runs once the server is up, before the seed. `sample_seeded( handle )` runs after the seed, before the tests.
- It returns the server handle, the test outcome, and what `check_server` and `sample_seeded` returned. Each check builds its own report from those.
- The server is stopped and the tree removed on every exit, including when a hook or a port raises.

## Don't
- Don't put a check's report fields in this routine. A check keeps its own.
- Don't read the sequence in `driver.py` or `run.py` as this routine. They cut a tree for a session, which this does not.
