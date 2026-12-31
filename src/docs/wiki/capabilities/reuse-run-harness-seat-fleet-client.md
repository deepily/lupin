---
capability: reuse-run-harness-seat-fleet-client
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.seat_fleet_client.SeatFleet@565fb993fe
  - lupin_mcp.reuse_harness.seat_fleet_client.SeatProbes@1242f83a14
  - lupin_mcp.reuse_harness.mcp_config.main@ab054f599c
  - lupin_mcp.reuse_harness.driver.seat_sessions@287629ac3f
  - lupin_mcp.reuse_harness.driver.local_sessions@b65a668405
  - lupin_mcp.reuse_harness.driver.make_password@faa34f8b23
---
# Reuse run harness: the harness side of the seat verbs

`SeatFleet` and `SeatProbes` drive the verbs of [[reuse-run-harness-seat-fleet]] through [[reuse-run-harness-seat-wrapper]].

## What the harness keeps
- `SeatFleet` keeps the last answer of `seats`. `dismiss` and `stamp` look up a session id or a transcript time there.
- `wake` types the fixed resume prompt, with the test result after it, into the session id its caller gives. Text that does not start with the prompt is `SEAT_FAILED`.
- What `seats` returns is the seat's claim, so it never replaces the rights test.
- Transcripts come back as `seat:<session id>` tokens, which only the transcript verb turns into text. The harness never opens a path a seat chose.
- `SeatProbes` runs the probes through the `probe` verb and judges the stream it returns with `probe_verdict`. `probe_crew` asks the same verb for the crew member's answer.

- `seats` lets the seat account run more claude processes than it has records of for under 120 seconds. A surplus that lasts fails the run. It stops no process.

## The driver
- `seat_sessions` builds the session port for this path, and `make_password` makes the run's password. Both builders pass the status port on.
- With a status file, `seat_sessions` also reads each seat's tokens through the client's `usage` verb.
- `local_sessions` keeps the older same-account path. The command line flag `--local-seats` chooses it, for a machine with no seat account.
- `mcp_config.main` writes the MCP file the install reads: the checkout, then the folder to write into.
