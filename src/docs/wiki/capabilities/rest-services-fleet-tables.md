---
capability: rest-services-fleet-tables
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.postgres_models.Notification@74eecfa097
  - cosa.rest.postgres_models.PredictionLog@7ffb077f49
  - cosa.rest.postgres_models.JobHistory@9040d3c885
  - cosa.rest.postgres_models.ServerLifecycle@dc6a76b380
  - cosa.rest.postgres_models.ApprovalSetting@ab38c60138
  - cosa.rest.postgres_models.PodcastProxySpentCard@92ce8d11ce
  - cosa.rest.postgres_models.TaskItem@34fa364e6d
  - cosa.rest.postgres_models.TaskEvent@db2b5a9cc5
  - cosa.rest.postgres_models.TaskPromotionTicket@cb0bf5b83e
  - cosa.rest.postgres_models.SeatReport@e3296cf304
---
# Notification, job and task-store tables

The models in `cosa.rest.postgres_models` behind notifications, CJ Flow persistence, seat reports and the unified task store. Read [[task-store]] for the rules that sit on top of `TaskItem`. The decision proxy's two tables were dropped in v0.2.5.

## What it does
- `Notification` is sender-aware: `sender_id`, `recipient_id` (a user UUID), `message`, and a `state` that defaults to `created`. Deleting the recipient cascades.
- `SeatReport` is the latest report one seat published about itself, one row per stable session id ([[fleet-report-routes]]).
- `PredictionLog` pairs one prediction with the human's later answer. `accuracy_match` stays null until the outcome is recorded. `draft_at_reveal` holds the answer controls' state when the fold first opened, or NULL. `field_forecasts` holds the per-header forecast of a multiple-choice card, or NULL when the per-field predictor made none. `three_way_shadow` holds the three-way challenger's stance for a yes/no ask, recorded beside the live forecast and never shown, or NULL when it did not run.
- `JobHistory` is the CJ Flow job record. Its primary key is the scoped `id_hash` string, not a UUID, and `user_id` is a string with no foreign key.
- `ServerLifecycle` is one row, key `singleton`. The heartbeat stamps `last_available_at`; startup reads it to catch up scheduled jobs inside the downtime.
- `ApprovalSetting` is one row per approval-policy key, plus a migration marker row, with who wrote it and when.
- `PodcastProxySpentCard` marks a podcast proxy card as having started its one job. The primary key makes two simultaneous starts impossible.
- `TaskItem` is one row per obligation. Its `origin_ref` names the row it was copied from, unique where set. Status defaults to `queued`, and a `CHECK` requires `next_chase_ts` when status is `blocked` and `blocked_by` names a persona. `TaskEvent` is its append-only audit trail, written in the same transaction as each change.
- `TaskPromotionTicket` records one promotion out of the holding area and how it resolved: `pending`, `approved`, `refused`, `superseded` or `stalled`.

## Don't
- Don't read a ticket's `to_status` from the notification; it lives on the ticket.
- Don't treat `JobHistory.id_hash` as a UUID.

## Invariants
- A non-`pending` ticket carries `resolved_at`, and a `refused` one carries its refusal text.
