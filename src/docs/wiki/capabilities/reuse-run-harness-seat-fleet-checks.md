---
capability: reuse-run-harness-seat-fleet-checks
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.seat_fleet.check_fixed_file@2fea61c9da
  - lupin_mcp.reuse_harness.seat_fleet.check_claude@d7b9347968
  - lupin_mcp.reuse_harness.seat_fleet.read_profile@6a811a1d78
  - lupin_mcp.reuse_harness.seat_fleet.seat_records@71aa2243c3
  - lupin_mcp.reuse_harness.seat_fleet.seat_of@45db66afae
  - lupin_mcp.reuse_harness.seat_fleet.claude_processes@d64946e2f2
  - lupin_mcp.reuse_harness.seat_fleet.process_alive@77afc7be28
  - lupin_mcp.reuse_harness.seat_fleet.clean_text@758cf647e8
  - lupin_mcp.reuse_harness.seat_fleet.check_manager@4579d18460
---
# Reuse run harness: what the seat verbs trust

These are the checks behind [[reuse-run-harness-seat-fleet]]. The seat account can write its own home, so anything there is a claim.

## Files
- `check_fixed_file` accepts a file only when its owner is the expected one and no part of its path is a link.
- It also refuses any folder above the file that the seat owns or that is open to writing.
- `check_claude` runs a root-owned copy of claude only while its hash matches the recorded one.
- `read_profile` reads the run's profile from the folder the seat can read and not write.

## Seats
- `seat_records` counts a record only when its bridge file names a living process of the seat's account. `process_alive` decides that from the process table.
- `claude_processes` counts claude by the process table, and the harness refuses when it finds more processes than records.
- A seat's `grep`, `find` and `rg` run the claude program as `ugrep`, `bfs` and `rg`.
- Such a process is not counted when it runs under a recorded seat's process.
- `seat_of` finds one live seat by its session id, and refuses an unknown one.
- `clean_text` turns a record's text into printable ASCII of bounded length, before it is shown.
- `check_manager` refuses a start unless the account's own systemd manager is running. The harness starts it before a run and stops it after `stop_all`, with two fixed commands, and checks that `/run/user/2001` is gone before and after.
- The kept folders `.local` and `.venvs` hold programs the seat can change, so no seat's search path includes them.
- Known limit: the seat can write `.claude.json`, which can carry project trust and MCP entries. `--strict-mcp-config` already ignores MCP servers named there.
- Known limits (review of 17 Dec): `.venvs` and `.cache` stay between runs, and the seat can write them. A later build or test can run what an earlier seat planted.
- The hidden-seat count matches the process name only.
- Before a scored run, the seat must not be able to load tree-level hooks, agents or skills.
