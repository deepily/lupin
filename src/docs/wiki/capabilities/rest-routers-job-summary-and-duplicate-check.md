---
capability: rest-routers-job-summary-and-duplicate-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.job_summary.live_deps@af8fa149b3
  - cosa.rest.routers.job_summary.clock@f5fed70979
  - cosa.rest.routers.job_summary.jobs_summary@47202e6998
  - cosa.rest.routers.job_summary.run_job_now@50148ab5e4
  - cosa.rest.routers.job_summary.run_off_reason@c6da0f0b3f
  - cosa.rest.routers.duplicate_check_status.runs_folder@3f8453be3f
  - cosa.rest.routers.duplicate_check_status.installed_crontab@d42b4aa873
  - cosa.rest.routers.duplicate_check_status.snapshot_now@b199f35299
  - cosa.rest.routers.duplicate_check_status.get_status@1ecba63f6d
  - cosa.rest.routers.duplicate_check_status.get_job_summary@bab9a252e3
  - cosa.rest.routers.duplicate_check_status.get_page@39c641063f
  - cosa.rest.routers.duplicate_check_status.source_of@1e9d97b811
---
# Jobs and duplicate-check status endpoints

Two small routers over the job service in [[rest-job-service-assessment]] and [[rest-job-service-run-now]].

## Background jobs
- `live_deps` builds the root, the data folder (`data_root` of the reuse candidates router, an environment variable first) and the live inputs. `clock` returns the aware local time. Tests replace both.
- `jobs_summary`, `GET /api/jobs/summary`, needs an API key or login. It returns the service's answer plus `caller_is_operator`, true only for the operator login. An unusable registry is a 500 with the cause.
- `run_job_now`, `POST /api/jobs/{job}/run`, is 403 for anyone but the operator login, and an API-key caller has no login. It checks that before reading the registry. Otherwise it returns the status and body of `run_now`.
- Both routes pass `run_off_reason()` to the service, read on each request. It is the sentence under `job run now off reason` in this server's block, or None.

## Duplicate check
- The three routes read only the run history of the daily check, which holds counts, so they need no sign-in.
- Each of the three routes takes `?repo=<name>`. `source_of` accepts a registered repo with a duplicate-check job row and reads that repo's folder, cron tag, job name and mark. Any other name is a 404, and no name means Lupin.
- `runs_folder` is Lupin's history folder under the project root. The aware local time comes from the jobs router's `clock`, so a test replaces one function for both routers.
- `installed_crontab` gets the crontab text and its zone through the jobs router's live inputs. It returns nothing for both when neither source answers, and the page then says its schedule is unknown.
- `snapshot_now` builds the status snapshot with that schedule, with the time shifted into the crontab's zone.
- `get_status` serves `/api/duplicate-check/status`, `get_job_summary` serves `/api/duplicate-check/job-summary` as a job-summary/1 record, and `get_page` serves `/app/duplicate-check` as HTML that browsers revalidate on each load.
- `source_of( repo )` picks the runs folder and job values a request reads; an unregistered repo, or one with no duplicate-check row, is 404.
