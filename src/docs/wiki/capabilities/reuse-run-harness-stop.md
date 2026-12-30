---
capability: reuse-run-harness-stop
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.stopping.stops_once@8b2008360a
  - lupin_mcp.reuse_harness.cleanup.clean@ef867d3f33
  - lupin_mcp.reuse_harness.cleanup.stop_seats@03f4ec47d3
  - lupin_mcp.reuse_harness.cleanup.remove_server@0b17fb20b3
  - lupin_mcp.reuse_harness.cleanup.write_end@4b602d922f
  - lupin_mcp.reuse_harness.cleanup.main@4ae0b0b48d
  - lupin_mcp.reuse_harness.hold.others@d90da41429
  - lupin_mcp.reuse_harness.hold.holder_pid@d70185ed4e
  - lupin_mcp.reuse_harness.hold.runs_now@519db26f5f
---
# Reuse run harness: stopping a run and cleaning up

How a run on the test VM is stopped, and what removes its seats, container, database and hold file. Starting one is on [[reuse-run-harness-start]].

## Stopping by hand
- On the VM: `systemctl --user stop reuse-run-<run-id>`. It sends SIGINT to the harness alone, so the programs its cleanup is using stay alive.
- `stops_once` turns the first SIGINT or SIGTERM into `KeyboardInterrupt`, so every cleanup in `run_one` is reached. Later signals do nothing. The driver then exits 3 and prints `STOPPED by <signal>`.
- A stopped run has 900 seconds, then systemd kills it. The limit is one setting, `LUPIN_VM_STOP_SECONDS`, read by `lupin-vm.sh harness-run` when the run starts. The cleanup step after it gets as long again.

## The cleanup step
- `harness-run` has systemd start `python -m lupin_mcp.reuse_harness.cleanup` once the run's process is gone, however it ended.
- The hold file says whether there is work. A run that ended well removed it, and `clean` then touches nothing.
- Otherwise `clean` stops the seat account, removes the container and drops the database. It removes the hold file only when all of that worked. A failed step does not stop the next one.
- It touches nothing while the run's process is alive (`runs_now`). It leaves the seats alone while another run holds the VM, because all runs share the seat account.
- Logs, reports and trees are kept.
- `write_end` writes `<run-id>.end.json` in the status folder: systemd's result, exit code and status, then the cleanup's outcome and its problems.
- `lupin-vm.sh harness-cleanup <run-id>` does the same step by hand. Use it after a reboot of the VM, or when the outcome is `failed`.

## Don't
- Don't start a second run while one holds the VM. `harness-run` and `hold.held` both refuse it.
- Don't remove a hold file by hand. It is the only sign that something may be left.
