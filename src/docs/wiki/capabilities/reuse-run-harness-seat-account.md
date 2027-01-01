---
capability: reuse-run-harness-seat-account
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.built_files.check_member@1c8d0f40b6
  - lupin_mcp.reuse_harness.built_files.refuse@a3a9e7fcae
  - lupin_mcp.reuse_harness.built_files.unpack_built@1849c66381
  - lupin_mcp.reuse_harness.seat_acceptance.SeatAcceptance@e746023caf
  - lupin_mcp.reuse_harness.seat_acceptance.run_seat_git@0437e33717
  - lupin_mcp.reuse_harness.seat_client.NotBuilt@43e0ce11a7
  - lupin_mcp.reuse_harness.seat_client.SeatClient@bfc3f73c28
  - scripts.lib.reuse_key_proxy.NoRedirect@2a71a2bd3f
  - scripts.lib.reuse_key_proxy.forward@65eb5b904a
  - scripts.lib.reuse_key_proxy.handler_for@26ae28c523
  - scripts.lib.reuse_key_proxy.write_answer@f81e878534
  - scripts.lib.reuse_key_proxy.main@7f9d8e526e
---
# Reuse run harness: testing as the seat account

The test VM has a separate account for a run's seats, `lupin-seat`. This page covers the harness's side: how it tests what they wrote without running any of it itself. The session port now starts seats as that account too: [[reuse-run-harness-seat-fleet]]. No real run has used it yet. The program at the other end is [[reuse-run-harness-seat-wrapper]].

## The test port
`SeatAcceptance` is the `tests` port of a run.
- `prepare` sends the start commit to the seat account as a git bundle, which makes the seat's tree. It first asks that the account is locked out, on [[reuse-seat-lockout]].
- `run` fetches the seat's commits, checks the bundle, and makes a tree the seat cannot write. The seat account builds the client on a copy, and that client folder replaces the one the run's server reads. The tests then run. Each call is one slice's verdict and a one-line summary for the seat, never holding the sender key. Its junit report is kept and hashed, and failed build output goes to `build-<n>.txt`. A link in the client folder is `TESTS_TAMPERED`. Git runs through `run_seat_git`, with no settings or hook.
- `stop_seats` returns only when no process of the account is left. It then waits up to 30 seconds for the account's runtime folder to go, and fails with `SEATS_NOT_STOPPED` if it stays. In an arm with the tools it then copies `.git/reuse-run` (records and spend ledger) to the reports. The account's copy is then removed. `SeatClient.records` and `drop_records` are the verbs behind this.
- `finish` tests the last commit once the seats are gone. Only this run can name a run's score, and its tree is kept.

## The client
- `SeatClient.call` runs one verb through `sudo` and counts only a clean exit. Output has a size limit and each verb a time limit. Past either, the account's processes are stopped.
- `put_start`, `commits`, `transcript`, `build`, `test` and `stop_all` are its verbs; `stop_all` takes the run id, which `stop_seats` passes. `NotBuilt` means the client did not install or build, which is a result and not a fault. `put_start` refuses while the seat can read a file in any `<repo>/reuse-review` folder of either projects-data folder.
- `usage` returns one session's token totals through `read_only`. A failed or slow read raises and never stops the account.

## Built files
- `unpack_built` writes the built client files into the fresh tree. The tar is made of seat output, so `check_member` checks every member before any is written. `refuse` raises `TESTS_TAMPERED` for a path outside the client folder, a link, or a tar that is too big.

## The key proxy
`src/scripts/lib/reuse_key_proxy.py` stands between a run's container and the model server, so the container holds no key.
- `forward` sends on only the calls in its route list and adds the key. Any other call answers 404. The caller's own headers are dropped, except its content type.
- `NoRedirect` follows no redirect, so the key never goes to another address. `handler_for` builds the handler, and forwarded answers go through `write_answer`. `main` takes a listen address, a port, the model server and a key file. It never listens on every address.
