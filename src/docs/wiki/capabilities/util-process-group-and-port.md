---
capability: util-process-group-and-port
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.process_group.stop_process_group@591a1848c1
  - cosa.utils.local_port.port_is_free@e9c6a30a23
---
# Process groups and local ports

Two small helpers for code that starts a subprocess or a server on this host.

## What it does
- `stop_process_group( process )` stops a subprocess and every process in its group. The process must have been started with `start_new_session=True`.
- It sends SIGTERM to the group and waits 10 seconds by default. A process still running gets SIGKILL and one more wait.
- When the group cannot be signalled, it signals the process alone.
- The test-suite job, the VM ticket copier and the PEFT trainer's vLLM server stop a group this way.
- `port_is_free( port )` is False when a TCP connection to `127.0.0.1` succeeds within one second. Every failure counts as free.
- The reuse harness asks before it binds a port. The VM access helpers ask before and while they open a tunnel.

## Don't
- Don't use a plain `terminate()` on a script with children. A grandchild can outlive it and keep a pipe or a port.
- Don't read `port_is_free` as proof that a bind will succeed. A timeout also answers True.

## Invariants
- `stop_process_group` never raises, so it is safe while handling another failure.
