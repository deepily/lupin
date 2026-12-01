---
capability: gcloud-login-check
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.utils.gcloud_login.login_expired@9fd3b9a8fa
  - lupin_mcp.gcloud_login_check.check_login@9282df797e
  - lupin_mcp.gcloud_login_check.tell@0bffd180ba
  - lupin_mcp.gcloud_login_check.promotion_failed_on_login@97120473a3
  - lupin_mcp.gcloud_login_check.start_promotion@a5e94f002e
  - lupin_mcp.gcloud_login_check.rerun@1f105264bf
  - lupin_mcp.gcloud_login_check.on_lapsed@33c34092fe
  - lupin_mcp.gcloud_login_check.on_works@222d0aa9f4
  - lupin_mcp.gcloud_login_check.main@c31c0b4785
---
# gcloud login check

`lupin_mcp.gcloud_login_check` asks whether this host's gcloud login still works and tells Rick when it does not. It is the registry job `gcloud-login-check`, run through `cron-job.sh` and `job_run` ([[job-run-wrapper]]) at boot plus 300 s and every 30 minutes. Its switch is `cron job gcloud-login-check enabled`.

## One run
- `check_login` runs `gcloud auth print-access-token` and discards standard output, which holds the credential. Exit 0 means the login works.
- `login_expired` reads standard error and says whether the login has lapsed. A network failure during a refresh is not a lapse. The daily test promotion asks the same function ([[daily-test-promotion]]).
- Any other failure is "could not tell": nothing is sent, nothing is written and the run exits 1, so the job reads as failing.

## Telling Rick
- `on_lapsed` sends an urgent notification naming `gcloud auth login`. It repeats once the quiet window has passed, 0.75 hours by default, so about once an hour. `GCLOUD_LOGIN_RESEND_HOURS` changes it. A send that did not arrive is tried again on the next run.
- The quiet window is `hook_link_tick.decide` ([[hook-link-tick-reporting]]). `tell` sends through `duplicate_check_daily.live_notifier` ([[duplicate-check-branch-guard]]) under the sender job `gcloud-login-check`; `LUPIN_API_BASE` moves the server.
- `on_works` sends one all-clear when a lapse was announced. A failed all-clear keeps the lapse open.

## Starting the promotion again
- After a lapse closes, `rerun` starts the promotion only when `io/jobs/test-promotion/state.json` holds `gcloud-login-expired` and `cron job test-promotion enabled` reads true. With the switch off nothing is started and nothing stays owed.
- It starts it as Run now does (`job_service.run_now`). A held run lock or a refused start stays owed for the next run.

## Exit codes
0 login works, 1 could not tell, 2 lapsed and told, 3 a send or a start failed, 4 lapsed and inside the quiet window. The registry counts 0, 2 and 4 as clean.

## Don't
- The output of `print-access-token` is a credential: it is never printed or logged.
- Tests send no real notification; they pass fakes for `query`, `api_key` and `target_of`. A second sender is not wanted.
