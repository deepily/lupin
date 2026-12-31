---
capability: rest-data-repos-notifications
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.db.repositories.notification_repository.NotificationRepository@def83f8acd
  - cosa.rest.db.repositories.fcm_token_repository.FcmTokenRepository@396b382c23
  - cosa.rest.db.repositories.podcast_proxy_spent_repository.PodcastProxySpentRepository@85541c6c22
---
# Notification repositories

Three repositories hold what a notification needs after it is sent: the notification rows and the phone push tokens. The third is a record that a podcast card has already started its job. Delivery and routing are in [[notification-delivery]].

## What it does
- `NotificationRepository.create_notification` writes a row in state `created`. Reads cover a recipient's list, the peer-DM inbox (either order) and one DM thread, pending asks, and conversation windows by sender or by date.
- The "missed while away" family is `get_undelivered_for_recipient` (state `created` or `queued`, oldest first, not hidden), `count_undelivered_for_recipient` and `dismiss_undelivered_for_recipient`. Dismiss sets `is_hidden` and leaves the state alone.
- `get_answers_owed_for_persona` returns answered asks not yet handed back, oldest answer first. `mark_answer_delivered` stamps the hand-back.
- `update_state`, `update_response` and `mark_expired` change one row. `update_response` takes `expected_state`: when the committed row has left that state it writes nothing and returns `None`. `mark_expired` never writes the default over a dismissed row. `get_expired_notifications` lists delivered rows past their expiry.
- `find_answered_unpark_card( task_id, parked_since )` returns that row's un-park card answered last since the park, or None. A default answer and a hidden card both count. Whether its answer permits anything is the gate's call.
- `find_live_unpark_card` and `find_live_podcast_card` find the newest card still waiting for an answer. `find_live_podcast_card` requires a `job_kind` and matches it too. A card hidden by a clear is never live.
- `FcmTokenRepository.upsert_token` is one `INSERT .. ON CONFLICT (token) DO UPDATE`, so a re-registration refreshes the row. `get_tokens_for_user` returns every token string of a user, and `delete_token` returns whether a row went.
- `PodcastProxySpentRepository.claim` adds a row for a card id and returns `False` when one exists. `release` takes it back. `record_job` sets the job id on the row, `is_spent` and `get` read it.
- `NotificationRepository.delete_by_sender` removes every row from one sender to one recipient. Given `operator_email` and `session_recipient_id`, it also deletes the user's own messages to that session, which are filed the other way round. The sender list, the by-date window and the by-date delete take the same `operator_email`. So a session the user only sent to is listed, counted and cleared with its card. `delete_one_for_recipient( notification_id, recipient_id )` deletes one row only when it is addressed to that recipient. An approval card is hidden instead. It returns 1, or 0 when no row matched. `bulk_delete_by_user` removes a recipient's rows, optionally only the last N hours. Both hide approval cards rather than delete them. `soft_delete_by_date` hides one local day. The date queries now require a `timezone_name` keyword, the configured zone. An unknown name raises.

## Don't
- Don't pass `expected_state=None` to `mark_expired` where a human answer may be arriving. With a state it refuses to overwrite a row that moved on, and returns `None`.
- Don't use `apply_default=True` on the orphan-sweeper path. Nobody waited, so no default answer should be stamped.
- Don't call `delete_by_sender` without meaning every row for that pair. It does not look at state or age.
- Don't queue the job before committing the claim. The second start must see the first claim.

## Invariants
- No write commits. Most flush, but `PodcastProxySpentRepository.release` and `record_job` do not, so they reach the database at the caller's next flush or commit.
- `claim` runs in a nested transaction and catches the unique-key clash itself, so it returns `False` and nothing is raised.
- `claim_after_window` removes only a claim older than its cutoff, then claims; the primary key picks one winner.
