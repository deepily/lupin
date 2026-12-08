---
capability: rest-job-service-run-now
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.job_service.expand@f3aec5a417
  - cosa.rest.job_service.home_and_pip@4fa2e3db51
  - cosa.rest.job_service.paths_of@6a2f351cb1
  - cosa.rest.job_service.run_command@91cacaadde
  - cosa.rest.job_service.bootstrap_env@2e2542fcf4
  - cosa.rest.job_service.run_now@e3e877f681
  - cosa.rest.job_service.send_to_host@2775171871
  - cosa.rest.job_service.target_folders@dada6c55d5
  - cosa.rest.job_service.on_host_block@c8d43f159e
---
# Jobs service: Run now and run commands

Starts a registry job outside its schedule. It is the only management action the operator allowed. The assessing half is in [[rest-job-service-assessment]]; the registry is in [[rest-job-registry]].

## Building the command
- `expand` fills `{root}`, `{data}`, `{home}`, `{pip}`, `{deepily_data}`, `{code_health}` and `{python}` in a string, and inside lists and dicts. `{code_health}` is the target checkout's folder when a target is given, else the root's; `{root}` is always Lupin's. `{python}` is the interpreter the caller passes, else Lupin's `.venv`; `job_run` passes its own, the one `cron-job.sh` chose.
- `home_and_pip` returns the home folder and the planning-is-prompting root from the environment, with defaults.
- `paths_of` returns the placeholder values for a run, adding the deepily data folder from the environment.
- `run_command` returns the argument list and the environment. The environment layers the base, the registry's default run settings, the job's own, then `LUPIN_JOB_TRIGGER` (cron, boot, hand or landing) and `LUPIN_JOB_NAME`. For another repo's job, or a named `target`, the argument list ends with `--root` and that checkout; a Lupin job's list is unchanged. Run now and the cron entry script both read the command from here.
- A host may name its own settings block in `LUPIN_HOST_CONFIG_BLOCK`. `on_host_block` then puts that block into the configuration arguments of `run_command` and `bootstrap_env`, over the registry's. The VM deploy writes it into the host's `cron.env`.
- `bootstrap_env` picks the default run settings that do not name the data folders. So the process can find its data folder with no copy of them in the shell.

## Starting a run
- A host with no Run now says why in the setting `job run now off reason`, set only in the test VM's block. There the panel shows the sentence in place of the button, and `run_now` answers 422 with it and starts nothing.
- `run_now` returns a status and body. Unknown job is 404, a job with no run command is 422, and a held run lock is 409. Run now never queues behind a live run.
- A server in a container cannot run a host job, so there `run_now` calls `send_to_host` and starts nothing itself.
- `send_to_host` writes `io/bounce/run-now.<job>.request`. The host watcher `src/scripts/bounce-watcher.sh` claims it and runs `cron-job.sh <job> hand` as a transient systemd unit. The reply is 200 with status `sent_to_host`. The watcher deletes a request more than 300 s old without running it.
- The same watcher also starts the test promotion after each landing, through the same start step; see [[daily-test-promotion]].
- The testing server shares that folder, so `send_to_host` refuses there.
- With no live watcher, or a request that cannot be written, it answers 422 and names the command to type on the host.
- Outside a container it starts the child in its own session with trigger `hand` and appends the output to the Run now log. It returns 200 with the process id and start time.
- A thread waits on the child so no zombie is left. The caller must already have proved the login is the operator's.
- `target_folders` says which checkout a job works on and where its reuse-review data is. A named target wins; another repo's job with no `repo_root` raises.
