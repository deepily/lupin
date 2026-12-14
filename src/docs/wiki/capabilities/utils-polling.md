---
capability: utils-polling
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.polling.poll_until@40ba3c0807
  - cosa.utils.polling.answers_health@b5582782ef
  - cosa.utils.polling.wait_for_server@39cb3300a9
---
# Polling and the server wait
`cosa.utils.polling` waits for something that is not ready yet. The [[duplicate-check-daily-run]] and the librarian tick use `wait_for_server`.

## What it does
- `poll_until( probe, timeout_s, interval_s )` calls the probe until it answers truthy, and returns that answer. It returns None when the time runs out.
- The probe is called at least once, even with a timeout of 0. There is no sleep after the last attempt.
- `wait_for_server( url, timeout_s, interval_s )` runs that loop on a server's health address. It returns `( answered, waited )`, with `waited` in whole seconds.
- The defaults are `http://localhost:7999`, 300 seconds and a probe every 10 seconds.
- `answers_health( url, path, timeout, opener )` asks `<url><path>` once, `/health` and 5 seconds by default. It is true only for an HTTP 200.
- With no probe given, `wait_for_server` asks `answers_health` for `<url>/health`.
- `lupin_mcp.reuse_harness.commands` hands `answers_health` on under its own name, for the harness and the host snapshot.
- `sleep` and `clock` can be passed in, so a test waits for nothing.
