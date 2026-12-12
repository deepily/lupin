---
capability: rest-job-service-assessment
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.job_service.boot_time_from@b61bf5f184
  - cosa.rest.job_service.store_counts_from_rows@1c587a2e2f
  - cosa.rest.job_service.LiveDeps@b4ae8532d9
  - cosa.rest.job_service.assess_read@26920ead92
  - cosa.rest.job_service.assess_target@49c4e5aadf
  - cosa.rest.job_service.worst@7295d96237
  - cosa.rest.job_service.assess_job@3f0f3b8c6c
  - cosa.rest.job_service.build_response@489f642444
  - lupin_mcp.job_check.verdict@7857ca748d
  - lupin_mcp.job_check.live_deps@ca2f357668
  - lupin_mcp.job_check.main@d920e03bbd
---
# Jobs service: assessing every job

The service behind `GET /api/jobs/summary`. The registry is in [[rest-job-registry]], the rules in [[rest-job-health-rules]], the endpoints in [[rest-routers-job-summary-and-duplicate-check]], and Run now in [[rest-job-service-run-now]].

## Live inputs
- `boot_time_from` reads the `btime` line of `/proc/stat` and returns an aware local time. No such line raises `ValueError`.
- `store_counts_from_rows` counts a job's own rows. These are open now, opened in the window, closed in the window, and open at the window start. A row is closed when its status is one of `task_store_rules.TERMINAL_STATUSES` (done, dropped or wont_fix), as in the store.
- `LiveDeps` is the real input set. It reads boot time from `/proc/stat` and the installed crontab. It asks systemd for a unit state, then the host snapshot, then the service health address. `lock_since` reads when `job_run` took its lock, from the lock file's change time. The crontab and unit answers can come from the snapshot a host job writes when this process cannot ask.
- It names the host zone when the crontab came from the snapshot. It probes whether a run lock is held with a shared non-blocking lock, released at once. It opens the file read-only, so a read-only mount hides no held lock. It counts store rows by the key prefix of the job, in the project of the job row's repo. It answers `None`, never zero, when the store cannot be reached.
- It also says whether the server is in a container, and whether the host watcher is alive, for [[rest-job-service-run-now]].

## Assessing
- `assess_read` reads the summary under the checkout the job works on. Either `job_run`'s lock beside the summary or the entry's `lock_path`, held, makes the run live. The first is aged from `lock_since`, the second from the record's last start, and an entry's `lock_stale_seconds` overrides the default. It probes the lock only for a job that has reported, and the store only for a job with a mark that has reported. It then calls `job_health.assess`.
- `assess_target` assesses one job or one target. A target without its own summary path reads the same summary file name inside a folder named for the target. A record that is unreadable or of a foreign schema reads as unknown with its own reason.
- `worst` picks the worst state among entries, using `lowest` of the candidate scorer. `assess_job` gives a job with targets the worst state of its targets, with each reason prefixed by the target name.
- `build_response` returns the schema, time, the jobs worst first then by title, and the count of jobs with reporting switched off with a one-line note. It also passes on `run_now_off`, the sentence saying why this host has no Run now. Cron hours are read in the crontab's zone, and overrides are read on each call. An unreadable registry raises.

## One job from the command line
`python -m lupin_mcp.job_check --job <name>` is the after-deploy check. Run it on the host that runs the job. It reads only, and never runs the job.
- `verdict` assesses one registry job with `assess_job` and returns a state and a sentence. A job the registry does not name is `unknown`.
- `live_deps` puts the registry's run settings in the environment, then builds `LiveDeps`.
- `main` prints one line, `<state>: <why>`. It exits 0 for healthy, 2 for unknown (an unreadable registry or configuration included) and 1 for any other state.
