---
capability: reuse-run-harness-seat-fleet
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.seat_fleet.start@6b43ac9802
  - lupin_mcp.reuse_harness.seat_fleet.list_seats@abc98b862d
  - lupin_mcp.reuse_harness.seat_fleet.wake@420f8421cd
  - lupin_mcp.reuse_harness.seat_fleet.dismiss@e6efeda5a9
  - lupin_mcp.reuse_harness.seat_fleet.probe@394a914b0e
  - lupin_mcp.reuse_harness.seat_fleet.main@c8e1637f65
  - lupin_mcp.reuse_harness.seat_fleet.Refused@b8d2a43698
  - lupin_mcp.reuse_harness.seat_fleet.credentials_text@866bf2dfcd
  - lupin_mcp.reuse_harness.seat_fleet.write_private@4f8beea848
---
# Reuse run harness: starting seats as the seat account

A run's seats start as the separate account `lupin-seat`, through five verbs of [[reuse-run-harness-seat-wrapper]]. `seat_fleet` is the code behind them, run from the admin-owned checkout. The checks it makes are on [[reuse-run-harness-seat-fleet-checks]]. The harness's side is on [[reuse-run-harness-seat-fleet-client]].

## The verbs
- `start` takes the run's key, a fresh password for the run's throwaway account and the brief on stdin, never as arguments. It refuses when the disk is short or when the run already has a seat.
- `start` then writes the key with `write_private` and a credentials file from `credentials_text` for the hooks, in the run's folder. It spawns one manager seat with the run profile.
- `list_seats` prints the live records and how many claude processes the account runs.
- `wake` types the one fixed resume prompt into a live seat. `dismiss` ends one seat.
- `probe` runs a short session that tries one named surface, with hooks off.
- `main` takes the verb and its arguments. `Refused` is the error that carries a refusal back to the wrapper.

## Open
- The claude process count assumes the program's own name. It needs one check on the VM.
- The credentials file names the sections `lupin`, `tree` and `owner`, which assumes the hooks' project names.
