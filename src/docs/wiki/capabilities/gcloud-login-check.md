---
capability: gcloud-login-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.gcloud_login.login_expired@65ce446b66
  - lupin_mcp.gcloud_login_check.check_login@1cf204a2f1
  - lupin_mcp.gcloud_login_check.tell@0bffd180ba
  - lupin_mcp.gcloud_login_check.promotion_failed_on_login@a42aa68b89
  - lupin_mcp.gcloud_login_check.start_promotion@a5e94f002e
  - lupin_mcp.gcloud_login_check.rerun@da8a4ab644
  - lupin_mcp.gcloud_login_check.on_lapsed@d1e1d0547a
  - lupin_mcp.gcloud_login_check.on_works@a9f2c59af4
  - lupin_mcp.gcloud_login_check.main@c31c0b4785
  - cosa.utils.gcloud_login.check_login@45592a49a5
---
# gcloud login check

`lupin_mcp.gcloud_login_check` asks whether this host's gcloud login still works and tells Rick when it does not. It is the registry job `gcloud-login-check`, run through `cron-job.sh` and `job_run` ([[job-run-wrapper]]) at boot plus 300 s and every 5 minutes. Its switch is `cron job gcloud-login-check enabled`.

## One run
- `check_login` asks `cosa.utils.gcloud_login.check_login`, which the daily test promotion also asks. That one takes a runner and returns works, lapsed or unknown with a one-line detail. It runs `gcloud auth print-access-token` and discards standard output, which holds the credential. Exit 0 means the login works.
- `login_expired` reads standard error and says whether the login has lapsed. Only a phrase that means a person must log in counts, so a network, server or certificate failure during a refresh is not a lapse. The daily test promotion asks the same function ([[daily-test-promotion]]).
- Any other failure is "could not tell": nothing is sent, nothing is written and the run exits 1, so the job reads as failing.

## Telling Rick
- `on_lapsed` sends an urgent notification naming `gcloud auth login`. It repeats once the quiet window has passed, 0.75 hours by default, so about once an hour. `GCLOUD_LOGIN_RESEND_HOURS` changes it. A send that did not arrive is tried again on the next run.
- The quiet window is `hook_link_tick.decide` ([[hook-link-tick-reporting]]). `tell` sends through `duplicate_check_daily.live_notifier` ([[duplicate-check-branch-guard]]) under the sender job `gcloud-login-check`; `LUPIN_API_BASE` moves the server.
- `on_works` sends one all-clear when a lapse was announced. A failed all-clear keeps the lapse open, and `rerun` is still asked.

## Starting the promotion again
- On every run with a working login, `rerun` reads `io/jobs/test-promotion/state.json`. It starts the promotion when that holds `waiting_for_login` or a last result of `gcloud-login-expired`, and `cron job test-promotion enabled` reads true. This job need not have seen the lapse. Each wait, and each failed run, is started once (`restarted_for`). A new lapse clears that, so it can start again. A run passed over with the switch off is kept in `switched_off_for`, which a lapse leaves alone. With the switch off nothing is started, then or later.
- It starts it as Run now does (`job_service.run_now`). A held run lock, a refused start or a start that raises is tried on the next run.

## Exit codes
0 login works, 1 could not tell, 2 lapsed and told, 3 a send or a start failed, 4 lapsed and inside the quiet window. The registry counts 0, 2 and 4 as clean.

## Don't
- The output of `print-access-token` is a credential: it is never printed or logged.
- Tests send no real notification; they pass fakes for `query`, `api_key` and `target_of`. A second sender is not wanted.
