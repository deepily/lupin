---
capability: rest-core-job-persistence-lifecycle
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.job_persistence.is_agentic_job_type@3739f826c4
  - cosa.rest.job_persistence.persist_job_created_from_metadata@6b5bab8d47
  - cosa.rest.job_persistence.persist_job_started_from_metadata@bab8c7c15c
  - cosa.rest.job_persistence.persist_job_stalled_from_metadata@b3eac8b3d4
  - cosa.rest.job_persistence.persist_job_failed_from_metadata@8dd7662712
  - cosa.rest.job_persistence.persist_job_cancelled@524632fded
  - cosa.rest.job_persistence.persist_job_paused_state@7f019a3215
  - cosa.rest.job_persistence.record_server_available@eca7376c32
  - cosa.rest.job_persistence.get_last_available@ef011522bb
  - cosa.rest.job_persistence.get_restorable_jobs@e3e0fc4170
  - cosa.rest.job_persistence.restore_pending_jobs@2a97e44ef8
---
# Job persistence: writing a job's life and restoring it

`job_persistence` keeps one `job_history` row per agentic job so a restart can restore it. The queues it mirrors are on [[cj-flow-queue]]. Every `persist_*` call logs and returns on failure; none raises into the queue. On PostgreSQL the create and cancel writes give up after two seconds. When `cj flow persistence enabled` is false the writes do nothing. The reads are not gated.

## Writes, in lifecycle order
- `is_agentic_job_type( job_type )` is true only for the types in `AGENTIC_JOB_TYPES`, which include `test_suite`, and false for `None`. A mock job counts only when `cj flow persistence keep mock jobs` is true.
- `persist_job_created_from_metadata` inserts a `pending` row, or does nothing when the row exists, as on a restore. A failed insert prints an error naming the job. `persist_job_started_from_metadata` sets `running` and `started_at`. `persist_job_completed_from_metadata` sets `completed`, the completion time and the metadata, plus the duration when `started_at` is set.
- `persist_job_stalled_from_metadata` sets `stalled` and merges the checkpoint, so the job stays resumable. `persist_job_failed_from_metadata` sets `failed` with the error.
- `persist_job_cancelled` sets the status `cancelled`. Without it a cancelled job stays `pending` and the next boot would run it. It returns `False` when the write failed, else `True`.
- `persist_job_paused_state( job_id, paused )` records the pause flag, so a paused job comes back held.

## Restart
- `record_server_available` stamps one lifecycle row from the clock heartbeat and at clean shutdown. `get_last_available` reads it, or `None` on a first boot or a failed read.
- `get_restorable_jobs` returns every `pending` row, or `[]` on a database failure. It leaves out mock jobs unless they are kept. Call it after `mark_interrupted_jobs`, which decides which rows stay pending.
- `restore_pending_jobs( restorable, job_factory, ask_flow )` rebuilds each job from its stored `original_args` and its old `id_hash`, and re-holds a paused one. A job that was following outside work comes back too ([[cj-flow-follow-lane]]). A row with no `routing_command`, whose factory returns `None`, or whose builder raises `SubmitRefused`, is skipped. A refused row is also marked failed with the reason, so the next boot does not retry it. It returns the count submitted. A refused submit still counts.

## Don't
- Don't build a restored job from the whole metadata. The submit args live under `original_args`.
