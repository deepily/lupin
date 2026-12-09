---
capability: rest-routers-notification-sender-conversations
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.notifications.get_senders_with_activity@40749619a5
  - cosa.rest.routers.notifications.get_visible_senders@aa352ff76d
  - cosa.rest.routers.notifications.get_sender_conversation@db8fd99ea8
  - cosa.rest.routers.notifications.delete_sender_conversation@287951c922
  - cosa.rest.routers.notifications.get_sender_conversation_by_date@e3d89e01c2
  - cosa.rest.routers.notifications.get_sender_date_summaries@32cc8c0120
  - cosa.rest.routers.notifications.soft_delete_by_date@d9e8d00b76
  - cosa.rest.routers.notifications.get_active_conversation@33a12fa49e
  - cosa.rest.routers.notifications.get_project_sessions@ddc95465c6
  - cosa.rest.routers.notifications.generate_session_gist@8d19a7a2a1
---
# Notification sender conversations

The per-sender conversation doors of `routers/notifications.py`, under `/api/notifications`. All need an API key or a JWT. Those with `{user_email}` also need the caller to be that user, and any other email is 403, an unknown one included. See [[rest-routers-notification-user-inbox]].

## What it does
- `get_senders_with_activity` answers `GET /senders/{user_email}` with `sender_id`, `last_activity` and `count`, newest first. `hours` narrows it.
- `get_visible_senders` answers `GET /senders-visible/{user_email}`. It adds `new_count` (a message the user sent is never new), `voice_persona` and `manager_persona`, drops senders whose rows are all hidden unless `include_hidden`. Always left out: rows of non-conversation types and senders with a persisted `session_reaped` row. With `exclude_own_jobs` it also drops the user's own job rows and every row with no job id. It runs off the event loop.
- `get_sender_conversation` answers `GET /conversation/{sender_id}/{user_email}`: oldest first, within `hours` (default 24) of `anchor` or the sender's last activity. A malformed `anchor` is 400.
- `delete_sender_conversation` answers `DELETE` on the same path and removes every row from that sender to the user, and the user's own messages to that session. Once the database delete has succeeded, it also removes that sender's notifications to the user from the in-memory queue, which the list reads. It answers `deleted_count`, as the database counted it.
- `get_sender_conversation_by_date` answers `GET /conversation-by-date/...` with a map of `YYYY-MM-DD` to rows over `hours` (default 168). Hidden rows need `include_hidden`. The user's own messages to the session come back in time order on the same card. They are marked `operator_sent`, and `not_delivered` when the row never left state `created`.
- `get_sender_date_summaries` answers `GET /sender-dates/...` with `date`, `count` and `new_count`, newest date first.
- `soft_delete_by_date` answers `DELETE /date/{sender_id}/{user_email}/{date_string}`. It hides the rows, the user's own messages to that session included, and keeps them. A bad date is 400.
- `get_active_conversation` answers `GET /active-conversation/{user_email}` with `active_sender_id`, the newest sender id or null, and `user_email`.
- `get_project_sessions` answers `GET /project-sessions/{project}/{user_email}` with a row per session. `is_active` is true for the sender that is most recent across all projects, so it may be false on every row.
- `generate_session_gist` answers `POST /generate-gist` with a short title from the `Gister`, built from up to 5 abstracts then up to 5 messages. It needs only an API key or JWT. Empty input gives `Empty session`.

## Don't
- Don't use `delete_sender_conversation` to hide rows. It is permanent.

## Invariants
- Dates use the `app timezone` zone, so rows near midnight land on the local day. The two conversation reads share one anchor parser and one 19-field row shape.
