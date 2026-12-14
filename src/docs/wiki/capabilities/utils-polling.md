---
capability: utils-polling
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.polling.poll_until@40ba3c0807
  - cosa.utils.polling.wait_for_server@540a0f2a52
---
# Polling and the server wait
`cosa.utils.polling` waits for something that is not ready yet. The [[duplicate-check-daily-run]] and the librarian tick use `wait_for_server`.

## What it does
- `poll_until( probe, timeout_s, interval_s )` calls the probe until it answers truthy, and returns that answer. It returns None when the time runs out.
- The probe is called at least once, even with a timeout of 0. There is no sleep after the last attempt.
- `wait_for_server( url, timeout_s, interval_s )` runs that loop on a server's health address. It returns `( answered, waited )`, with `waited` in whole seconds.
- The defaults are `http://localhost:7999`, 300 seconds and a probe every 10 seconds.
- With no probe given, it asks `answers_health` of the reuse harness (`reuse_harness.commands`) for `<url>/health`.
- `sleep` and `clock` can be passed in, so a test waits for nothing.
