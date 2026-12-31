---
capability: rest-job-registry
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.job_registry.load_registry@1a5035968f
  - cosa.rest.job_registry.reporting_on@b552249ccd
  - cosa.rest.job_registry.load_overrides@b208e13540
  - cosa.rest.job_registry.effective@4f47d2d9ff
  - cosa.rest.job_registry.crontab_schedule@6a9d842e9f
  - cosa.rest.job_registry.with_installed_schedule@11f2ffedb8
  - cosa.rest.job_registry.resolve_path@ac25cf83ea
  - cosa.rest.job_registry.row_of_run@5e0a1745ba
  - cosa.rest.job_registry.every_seconds_of@7064ab2f2e
  - cosa.rest.job_registry.unlisted_crontab_jobs@c14a363911
---
# Job registry and run-time overrides

`src/conf/job-registry.json` lists every background job and is changed only by a reviewed commit, because a dead job cannot rewrite its own promise. Health is judged in [[rest-job-health-rules]]; the service that reads this is [[rest-job-service-assessment]].

## Loading
- `load_registry` reads the file and checks it. The schema must be `job-registry/1`, and each job needs an id, a title, an owner and a plain-English description of at most three sentences. Ids are unique and the owner must be a lowercase seat name, not a role label.
- Each schedule entry holds exactly one of `cron`, `after_boot_seconds` or `every_seconds`. Reporting, when present, is `on` or `off`, and `off` needs a reason. Any breach raises `ValueError`.
- `every_seconds_of` returns a job's one `every_seconds` interval, and raises `ValueError` unless there is exactly one.
- `reporting_on` is false only for a job that says `off`. Switching reporting off hides the job from the list and the counts and does not stop it.

## Overrides
- `load_overrides` reads the small overrides file on every call, through `load_json_dict` ([[utils-atomic-json]]). It keeps only positive numbers for `grace_minutes` and `notify_interval_minutes`. A missing or broken file means no overrides, and one bad entry is dropped alone.
- `effective` resolves each of the two numbers by override, then the job, then the defaults, and returns a copy of the job.

## Installed schedule
- `crontab_schedule( text, tag )` reads the schedule off `crontab -l`. A five-field line ending in the tag becomes a cron entry. An `@reboot` line becomes a boot delay taken from its leading sleep, else 0. Commented-out lines are ignored, and so is a catch-up line carrying `--catch-up-hours`, which would make the job look due every hour.
- `with_installed_schedule` swaps in those lines for a job with a `cron_tag`. When the crontab is unreadable or has no tagged line, it keeps the registry schedule and marks it unverified.
- `unlisted_crontab_jobs` names the jobs `crontab -l` asks for that the registry lacks, each once. Former names count as listed, and `cron_generate` reports them.
- `resolve_path` fills a leading `{root}`, `{data}` or `{code_health}` in a registry path, and treats any other path as relative to the root. With a `target` checkout, `{code_health}` is that repo's folder instead of the root's; `{root}` and relative paths stay under the root.
- `row_of_run` finds the row a scheduled run belongs to: the one `LUPIN_JOB_NAME` names, else Lupin's own. With no name, a run whose root is another repo raises, as does an unknown name.
