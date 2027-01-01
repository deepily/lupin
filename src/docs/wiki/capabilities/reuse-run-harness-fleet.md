---
capability: reuse-run-harness-fleet
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.session.FleetLauncher@baf32c6255
  - lupin_mcp.reuse_harness.session.FleetSessions@c1f83002d9
  - lupin_mcp.reuse_harness.session.tree_head@953248c324
  - lupin_mcp.reuse_harness.session.transcript_stamp@979d10efb1
  - lupin_mcp.reuse_harness.measure.CrewMeter@4178c6c505
  - lupin_mcp.reuse_harness.measure.run_seats@82ff713cb1
  - lupin_mcp.reuse_harness.measure.check_models@269a38930e
  - lupin_mcp.reuse_harness.measure.models_of@af667a66ad
---
# Reuse run harness: the fleet port

`session.FleetSessions` drives a run through real fleet seats (plan section 13.2). No real session has been started by it yet; it is proven against stand-ins. The probes it makes use the headless port ([[reuse-run-harness-tests-and-session]]).

## Starting and driving
- `bind` ties the probes to the run's tree and server. The run profile ([[run-profile]]) is written once, by the first probe or the first `work` slice, whichever comes first (`write_profile`; a later call writes nothing). It is mode 0644 whatever the umask, because the seat account refuses a file a group can write. `discard_profile` removes it. The first `work` slice starts one seat in the run's tree with the arm's brief.
- With an `answer_sheet`, the profile also holds it, with `start_commit` set to the tree's head before the first seat starts. It names the model route too.
- `FleetLauncher` is the fleet behind the port. `start` spawns one manager seat through `spawn_sessions` and `seats` lists live records. `wake` types into the seat's tmux window; `dismiss` kills a seat with no memento. A refusal is `SEAT_FAILED`.
- A slice ends at a new head commit whose message holds `READY-FOR-TEST` (read by `tree_head`). The slice after it wakes the seat once. The wake text ends with the last test result, kept by `note_result`. A slice also ends when the seats' work or its hours end. Once every test first passes, later wakes carry the arm's final review words until a test fails.
- A first seat whose transcript is unchanged for 900 seconds (`transcript_stamp`) is a quiet stop. The first is woken; a second in a row ends the run. `probe_crew` has one crew member make a lookup in its own folder, and answers `yes` or `no:` and why.
- A first seat with no record after 600 seconds, or gone though not dismissed, is `SEAT_FAILED`.
- `close` dismisses every seat, deepest first, the first seat last. A slice that runs to the end of the last remaining hours closes. A second call does nothing.
- The harness runs the acceptance tests, not the seats. `find_secret_calls` lists seat tool calls that name the run's key or password file. `find_route_reads` is on [[reuse-seat-lockout]].

## Measuring the crew
- Each poll of a slice tells the status port the live seats, seat hours and token figures ([[reuse-run-harness-status]]).
- `measure.run_seats` finds the run's seats by spawn lineage, so the live fleet is never counted.
- `CrewMeter.sample` adds time times seats to give `seat_hours`, and keeps the peak.
- `check_models` refuses a run where any reply came from another model (`MODEL_MISMATCH`); `models_of` reads the model of each reply.

## The briefs
- The run's own manager decides what the plan review asks (`REVIEW_DECISIONS`). The `crew` arm's brief and final review words name no lookup tool.

With `--local-seats` the driver keeps the older path above, for a machine that has no seat account. Without it, the seats start as the seat account: see [[reuse-run-harness-seat-fleet]].
