---
capability: host-run-follower
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.host_run_follower.job.HostRunFollowerJob@9e7f537e40, cosa.agents.host_run_follower.job.HostRunFollowerJob.do_all@287f3c0afa,
  cosa.agents.host_run_follower.job.HostRunFollowerJob.host@16bb5687a0, cosa.agents.host_run_follower.job.HostRunFollowerJob.last_question_asked@893c1a7cf6,
  cosa.agents.host_run_follower.job.HostRunFollowerJob.request_cancel@69dd103f98, cosa.agents.host_run_follower.job.HostRunFollowerJob.run_id@64a14146cc,
  cosa.agents.host_run_follower.job.progress_words@42e39a7ab5, cosa.agents.host_run_follower.job.token_words@2403a324df, cosa.agents.host_run_follower.host_port.HostRunFiles@8164812697,
  cosa.agents.host_run_follower.host_port.HostRunFiles.read@f61923e934, cosa.agents.host_run_follower.host_port.HostRunFiles.request_start@5fb2e1abbf,
  cosa.agents.host_run_follower.host_port.HostRunFiles.request_stop@0b13ae8e07, cosa.agents.host_run_follower.host_port.check_order@e879d0d3a7,
  cosa.agents.host_run_follower.host_port.read_order_file@cb13eccc55, cosa.rest.job_persistence.is_building_reattached_job@036fd487be, cosa.agents.host_run_follower.job.arm_words@bf27511181,
  cosa.agents.host_run_follower.job.local_words@60fc5cd797
]
---
# Host run follower

The queue job that starts one run on the VM host, follows it and cancels it. The run is a unit on the host, so a server restart does not end it. It runs on the [[cj-flow-follow-lane]].

## Starting one
- The command is `agent router go to host run follower`, with `order`: a JSON file with `arm`, `model_id`, `frozen_sha`, `start_reds`, and `pilot` true or `cap_working_days`.
- Only an admin person may: by submit, or by a yes on a `host_run` request card ([[approved-job-door]]). Silence starts nothing.
- A restore of a job that was running skips that check (`is_building_reattached_job`). A job that was only waiting is checked again.

## Following and cancelling
- The job's id is the run id. It reads `status/` and writes `requests/` in `host run follower folder`, mounted on the cloud VM only. A deploy creates them empty; until the watcher's installer runs, a job fails with `no watcher`.
- A restored job never asks for a start. A run that never appears fails after the request has expired.
- A run missing from the heartbeat for a minute, with no end record, is sent a stop so the host cleans up.
- Cancel writes a stop request at once. The job ends `cancelled` after a clean end record, a refused start, or `nothing_left`.
- The card is one line: blind arm label, phase, slice, seats, tests and four token figures.
- Every time a person reads from this job is in the app timezone, as `2026.12.31 at 11:20:36`. That covers the card line, end summary and error notes. The status files stay ISO. `local_words` rewrites the times, and `arm_words` names the arm once.

## Don't
- Don't read a silent watcher as a missing run.
- Don't add the four token figures into one.
