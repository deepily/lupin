---
capability: job-cron-generate
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.cron_generate.managed_jobs@381ae882d4
  - lupin_mcp.cron_generate.repo_parts@7236eea7b2
  - lupin_mcp.cron_generate.checkout_present@992f571b7b
  - lupin_mcp.cron_generate.absent_checkout@89876719ac
  - lupin_mcp.cron_generate.lines_for_job@94e6dd8c17
  - lupin_mcp.cron_generate.generate@340ca99595
  - lupin_mcp.cron_generate.make_log_folders@484230930c
  - lupin_mcp.cron_generate.main@c72271acf5
  - lupin_mcp.cron_generate.missing_jobs@4986d13603
  - lupin_mcp.cron_generate.catch_up_schedule@8e6a42e5fa
---
# Job cron generator

Writes the cron lines for the background jobs; see [[job-run-wrapper]] for what each line runs and [[job-host-snapshot]] for the crontab copy it reads.
## What it does
- Reads `src/conf/job-registry.json`. Jobs with `cron_managed` true get lines; the rest are left alone.
- `managed_jobs` raises ValueError for a managed job with no `cron_tag`, because its old lines could not be found again.
- It also raises for a job that is neither managed nor given a `cron_exclusion_reason`. This applies if the job runs, has a `cron_tag` or has a cron or after-boot schedule. No job is left out without a stated reason.
- `lines_for_job` returns one line per schedule entry with `cron` or `after_boot_seconds`. An `every_seconds` entry has no cron form and adds nothing.
- A cron line is `<schedule> <entry script> <job> cron >> <log> 2>&1 # <tag>`. A boot line starts `@reboot`, with `sleep <n> &&` when n is not 0, and ends in `boot`.
- A once-a-day cron entry, `<m> <h> * * *`, is followed by a catch-up line with the same command plus `--catch-up-hours 24`. `catch_up_schedule` gives its schedule: minute m in every hour but h. Any other cron shape gets no catch-up line. The wrapper runs a catch-up line only when the last success is over 24 hours old ([[job-run-lock-and-login]]).
- A job's `repo` key (default lupin) names its repo. For another repo `repo_parts` takes the checkout from the row's `repo_root`, and returns it with that checkout's data folder. The line gains `LUPIN_CONFIG_MGR_CLI_ARGS=<config>` before the script, where the config is the row's `run.env` value, else the registry default, and `--root <repo_root>` after the trigger. `managed_jobs` raises ValueError when `repo_root` is missing. Lupin's own lines do not change.
- A job of another repo whose checkout is absent on this host gets no lines and no log folder (`absent_checkout`, `checkout_present`). Its tag stays in the block's tags. `generate` hands one line per such job to `on_skip`, and `main` prints them on stderr.
- A job with `cron_enabled` false gets no lines, but its tag stays in the block's tags, so an install still removes its old lines.
- The log defaults to `io/jobs/<job>/cron.log`; the registry's `cron_log` overrides it.
- `generate( root, environ, only, on_skip )` returns the lines (header first), the tags the block owns and the legacy substrings from `cron_replaces`. With `only` set to a job name, the lines hold just that job's lines with no header. The tags and legacy names are that job's alone, so a merge touches no other line. It raises `ValueError` when `only` names no managed job.
- `make_log_folders` creates each log's parent folder, because the shell opens the log before the job starts.
## Modes of `main`
- `--only JOB` limits any mode to one job. The test VM uses it for `vector-refresh-lupin`. With `--status` it counts that job's installed lines. An unknown job name prints the reason and returns 1. `--backup-dir` prints the crontab backup folder, relative to the root, and does nothing else.
- `--print` (default) writes the block and changes nothing. `--missing` changes nothing and prints `none` (returns 0), `missing: <jobs>` (1), or `unknown: <why>` (2). `--unlisted` answers the same way, naming the crontab's jobs that the registry does not list. `missing_jobs` names each switched-on job with a cron or boot entry and its checkout here that has no live crontab line. A commented-out line counts as none. `--other-repos` limits it to repos other than lupin, since the registry does not say which Lupin jobs a host runs. Both preflights use it. `--diff` writes the unified diff an install would make. `--status` says how many block lines are installed.
- `--install` and `--uninstall` use the librarian's locked crontab editor, with a timestamped backup under `io/jobs/crontab-backups` first. No backup, no write. The backup file is created exclusively, so two installs in one second keep two backups: a taken name gets `_2`, `_3` and up. `--install` prints the path of the backup it wrote, which may carry such a suffix, and the diff it applied.
- A run that would change nothing writes no backup and no crontab, leaves the earlier backup as it was, and says so.
- It returns 0, or 1 with the reason when the install is refused or fails.
## Don't
- Don't install from a Claude seat. A person runs `--install` from the main checkout.
- Don't edit the generated lines. Edit the registry.
