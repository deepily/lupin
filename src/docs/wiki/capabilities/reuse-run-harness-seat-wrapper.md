---
capability: reuse-run-harness-seat-wrapper
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  lupin_mcp.reuse_harness.seat_wrapper.main@1350d93e36, lupin_mcp.reuse_harness.seat_wrapper.Refused@b8d2a43698,
  lupin_mcp.reuse_harness.seat_wrapper.NotBuilt@43e0ce11a7, lupin_mcp.reuse_harness.seat_wrapper.put_start@51c820e0a0,
  lupin_mcp.reuse_harness.seat_wrapper.commits@4b8632e962, lupin_mcp.reuse_harness.seat_wrapper.transcript@05dc1f2a31,
  lupin_mcp.reuse_harness.seat_wrapper.find_transcript@1c6c4b65cd, lupin_mcp.reuse_harness.seat_wrapper.total_usage@390656a5cf,
  lupin_mcp.reuse_harness.seat_wrapper.usage@7f23ec051c, lupin_mcp.reuse_harness.seat_wrapper.build@feac3ca78e,
  lupin_mcp.reuse_harness.seat_wrapper.test@b84e99bea5, lupin_mcp.reuse_harness.seat_wrapper.stop_all@3ae6001bea,
  lupin_mcp.reuse_harness.seat_wrapper.queued_jobs@8e653f02a5, lupin_mcp.reuse_harness.seat_wrapper.run_fleet@57a419a04a,
  lupin_mcp.reuse_harness.seat_wrapper.fleet_verb@dc8b01e83e, lupin_mcp.reuse_harness.seat_wrapper.check_seat_caller@632e55d816,
  lupin_mcp.reuse_harness.seat_wrapper.records@9a2b7631c3, lupin_mcp.reuse_harness.seat_wrapper.drop_records@6dab5c7e72
]
---
# Reuse run harness: the seat wrapper

`seat_wrapper.py` is the one program the harness may run as `lupin-seat`, through one sudoers line. It uses the standard library only, because an installed copy runs outside the repo. Its caller is [[reuse-run-harness-seat-account]].

## The rules
- `main` takes a fixed verb and checked ids, never a path, a prompt or a shell string. It refuses to run unless Python was started with `-I`. It returns 0 when it ran, 3 when the client did not build and 2 when it refused.
- `Refused` and `NotBuilt` are its two errors. The checks behind each verb are on [[reuse-run-harness-seat-wrapper-checks]].

## The verbs
- `put_start` makes the run's tree from a git bundle, and refuses when the run already has one. It also refuses when the account can read records of an earlier lookup (`check_no_records`). `commits` writes the run branch out as a bundle. `transcript` writes one session's transcript; `find_transcript` picks the file.
- `usage` writes one session's token totals, counted once per reply by `total_usage`. It ends itself after 60 seconds.
- `build` builds the client from its lockfile on a copy. It returns a tar of what changed, found by size and time. A failed step raises `NotBuilt` with the last 1500 bytes of its output.
- `test` runs the acceptance tests on a fresh copy, with an empty home folder and a cleared environment.
- `stop_all` takes the run id. It removes the account's crontab and queued jobs, then stops its processes, then moves what a run left in the home aside ([[reuse-run-harness-seat-wrapper-checks]]). A host without `atq` has no queued jobs (`queued_jobs` returns an empty text for it). A failure while clearing the crontab or queued jobs does not stop the kill: the processes are stopped first, then the call refuses. It answers only after a look finds none of them.

## The fleet verbs
- `start`, `seats`, `wake`, `dismiss` and `probe` start and drive a run's seats. Each is made by `fleet_verb`: every argument must whole-match its pattern, then `run_fleet` runs `seat_fleet` from the admin-owned checkout with a built environment. The logic is on [[reuse-run-harness-seat-fleet]].
- `check_seat_caller` refuses to run as root or as any account other than `lupin-seat`. The wrapper runs as the seat account, so nothing it does needs root. `records` sends a run's lookup records back as a tar, and `drop_records` removes them.
