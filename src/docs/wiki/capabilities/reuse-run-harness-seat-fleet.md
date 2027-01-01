---
capability: reuse-run-harness-seat-fleet
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.seat_fleet.start@3fbe959f66
  - lupin_mcp.reuse_harness.seat_fleet.list_seats@8254264b26
  - lupin_mcp.reuse_harness.seat_fleet.wake@83d261731e
  - lupin_mcp.reuse_harness.seat_fleet.dismiss@e6efeda5a9
  - lupin_mcp.reuse_harness.seat_fleet.probe@b89ebc9883
  - lupin_mcp.reuse_harness.seat_fleet.scoped_runner@b135d78b8c
  - lupin_mcp.reuse_harness.seat_fleet.check_slice@148991d2ae
  - lupin_mcp.reuse_harness.seat_fleet.main@c8e1637f65
  - lupin_mcp.reuse_harness.seat_fleet.Refused@b8d2a43698
  - lupin_mcp.reuse_harness.seat_fleet.credentials_text@866bf2dfcd
  - lupin_mcp.reuse_harness.seat_fleet.write_private@4f8beea848
  - lupin_mcp.reuse_harness.seat_fleet.trust_tree@ecd86f3e64
  - lupin_mcp.reuse_harness.seat_fleet.crew_lookup_answer@56ca4583ab
  - lupin_mcp.reuse_harness.seat_fleet.crew_probe@8171785d51
  - lupin_mcp.reuse_harness.seat_fleet.seat_settings@9265e9463d
---
# Reuse run harness: starting seats as the seat account

A run's seats start as the separate account `lupin-seat`, through five verbs of [[reuse-run-harness-seat-wrapper]]. `seat_fleet` is the code behind them, run from the admin-owned checkout. The checks it makes are on [[reuse-run-harness-seat-fleet-checks]]. The harness's side is on [[reuse-run-harness-seat-fleet-client]].

## The verbs
- `start` takes the run's key, a fresh password for the run's throwaway account and the brief on stdin, never as arguments. It refuses when the disk is short or when the run already has a seat.
- `start` then writes the key with `write_private` and a credentials file from `credentials_text` for the hooks, in the run's folder. Before the spawn, `trust_tree` marks the run's tree as trusted in the account's `.claude.json`, through `claude_trust` and refusing with `Refused`. It spawns one manager seat with the run profile. The seat's `PLANNING_IS_PROMPTING_ROOT`, which the plan review reads, comes from `seat_environment` ([[reuse-run-harness-plain-workflows]]).
- `scoped_runner` starts that seat in the account's own systemd user scope, because a program started through sudo stays in the caller's session. The account's limits do not bind it there. `check_slice` then reads the control group of the seat's panes, and stops and refuses a seat that is not under the account's slice.
- `list_seats` prints the live records and how many claude processes the account runs.
- `wake` types the fixed resume prompt into a live seat, then the harness's test result from stdin, stripped of control characters. `dismiss` ends one seat.
- `probe` runs a short session that tries one named surface, with hooks off. For the surface `crew` it calls `crew_probe`: one real crew member is spawned under the profile, then dismissed. `crew_lookup_answer` reads its lookup from its own transcripts. Where the profile denies every reuse surface, yes means the member's line held the workflow folder it was given and no lookup of it answered. For that spawn, `seat_settings` gives this process the MCP file's server variables, then restores them.
- `main` takes the verb and its arguments. `Refused` is the error that carries a refusal back to the wrapper.

## Install
- The install script takes the admin user, a claude program outside the seat's reach and that program's sha256. It copies the program to a root-owned file, checks the hash of the copy and installs the copy. It enables linger for the seat account and sets the slice limits.
- It needs `mcp.json`. The admin user writes it with `python -m lupin_mcp.reuse_harness.mcp_config <checkout> <folder>`, which needs the two lookup variables the cosa-voice server uses.

## Open
- The claude process count assumes the program's own name. It needs one check on the VM.
- The credentials file names the sections `lupin`, `tree` and `owner`, which assumes the hooks' project names.
