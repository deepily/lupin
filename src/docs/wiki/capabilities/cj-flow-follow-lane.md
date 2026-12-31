---
capability: cj-flow-follow-lane
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.job_persistence.is_reattachable_job_type@09ccdcf03f
  - cosa.rest.job_persistence.reattach_running_jobs@c200d10e25
  - cosa.agents.agentic_job_base.JobDetached@f69cfd2026
  - cosa.agents.agentic_job_base.AgenticJobBase.detach@f4b9b0ac1b
---
# CJ Flow follow lane

For a job that only follows work running outside the server, such as a systemd unit on the host. A restart ends the job and not the work, so the next server follows the work again. The other queues are on [[cj-flow-queue]].

## What it does
- One list decides everything: `REATTACHABLE_JOB_TYPES` in `job_persistence`. Its types are saved to `job_history` like the other agentic jobs.
- Such a job runs on an executor of its own with one worker, so it never holds a worker of the shared pool. `get_pool_status` names it in `follow_id` and leaves it out of `inflight_agentic_jobs`. It still counts in `run_queue_size` of `/api/busy`.
- A second one fails at once and names the first. It does not wait behind it.
- A monopolize job does not wait for it. While a monopolize job runs, a new or restored follower waits in the todo queue like any other job.
- At shutdown the queue calls `detach()`. The job raises `JobDetached`, and its row stays `running`.
- At startup `reattach_running_jobs` puts that row back to `pending`. The restore queues it before all other jobs, under its old id and with `reattached` set to true. So a waiting follower cannot take the lane from it.

## How to add one
- Add the type to `REATTACHABLE_JOB_TYPES`. Look at `_detach_requested` at least once a second, and raise `JobDetached` when it is set.
- When `reattached` is true, look for the work first and never start it a second time. The row says only that the job was running. It does not say that the start request went out.
- The builder must not refuse a restored job. A refusal marks the row failed while the work goes on.

## Don't
- Don't raise `JobDetached` for any other reason. Outside a shutdown it files the job as dead.
- Don't rely on `started_at` for the work. A restored job gets a new one.
