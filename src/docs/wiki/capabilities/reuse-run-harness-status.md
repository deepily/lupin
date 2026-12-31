---
capability: reuse-run-harness-status
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.tokens.TokenLedger@64c236d8e1
  - lupin_mcp.reuse_harness.status.NoStatus@6fcb6c4334
  - lupin_mcp.reuse_harness.status.NoStatus.phase@afe68a3485
  - lupin_mcp.reuse_harness.status.NoStatus.start_clock@e80c0821aa
  - lupin_mcp.reuse_harness.status.NoStatus.update@f5eb8ae178
  - lupin_mcp.reuse_harness.status.RunStatus@694fbe982a
  - lupin_mcp.reuse_harness.status.RunStatus.phase@ecfcfb6c57
  - lupin_mcp.reuse_harness.status.RunStatus.start_clock@b979e63dbd
  - lupin_mcp.reuse_harness.status.RunStatus.update@3bf063bc73
---
# Reuse run harness: the status file

With `--status-dir`, a run keeps `<status dir>/<run id>.json`, which says how it is doing now. The folder must exist. A dry run writes none.

## What it holds
- The run id, the arm's blind label, the phase and when it began, and when the file was written.
- The slice number, live seats, seat hours, working days, last test counts, stop reason and error.
- `tokens` holds each seat session's figures with `stale` and `read_at`, and their `total`. A failed read keeps the last figures.
- `TokenLedger` keeps these figures. A dismissed seat stays in the total. Local seats have no token figures.

## When it is written
- `RunStatus` replaces the file in one rename, through `write_json_atomic`, at each change of phase and each new figure.
- The phases are `preparing`, `proving_arm`, `working`, `testing`, `final_testing`, `closing`, then `finished` or `failed`.
- The fleet port writes the live seats, seat hours and token figures at each poll ([[reuse-run-harness-fleet]]). Nothing is written during a test run.
- A run that fails ends `failed` with the harness error code, or the exception's type name.

## Don't
- Don't let a status write stop a run. A failed write goes to standard error only.
- Don't name the arm. Use `arm_label`.
- `NoStatus` is the port of a run without the flag. Every call does nothing.
