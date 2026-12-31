---
capability: notification-delivery
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.notifications.notify_user@58c4bac634
  - cosa.rest.routers.notifications.submit_notification_response@40e084277f
  - cosa.rest.notification_fifo_queue.NotificationFifoQueue.push@a403944495
  - cosa.rest.notify_rate_limiter.check_notify_allowed@e189f2ade6
  - cosa.rest.notification_expiry_sweeper.sweep_once@ea08e4dc58
  - cosa.rest.fcm_wake_service.FcmWakeService.maybe_send_wake@a0196dfc7f
  - cosa.rest.fcm_push_pause.PushPauseController.pause@59a7d6b7fe
---
# Notification delivery

How a notification is created, queued, answered, expired and pushed to a phone. The sender side of the voice tools is in [[cosa-voice-mcp-server]]; rows live in `NotificationRepository` and `FcmTokenRepository` ([[db-repositories]]).

## What it does
- `POST /api/notify` (`notify_user`) checks the per-sender rate limit, finds the target user and stores a row unless `persist` is false. With a live connection it pushes a `NotificationItem` onto the `NotificationFifoQueue`, which emits a WebSocket event. Without one, and with a `job_id` on the request, it tries that job's `cc-listener` session. Otherwise it answers `user_not_available` and queues nothing. `type` is one of task, progress, alert, custom or info (news that asks nothing of the reader), plus the internal types. A stored send's reply carries its row id as `notification_id` on every path. So a sender that shows its own message and a later history load show one entry.
- A `job_id` can name a listener: a seat's 8-hex hash, or an agy inbox tag. `_why_not_received` then checks the listener itself, because an open browser says nothing about the seat. The reply's `status` is `no_listener`, or `ignored_by_seat` when a seat skips that type. Both carry `delivered: false` and a reason in `message`. The saved row then stays `created`, which is what draws the not-delivered mark in the history. A sender whose own `#` suffix equals `job_id` is naming its own card, not addressing a seat. That check is skipped, and its listener is not used as a fallback when the user is offline.
- A notification can ask for a response; `POST /api/notify/response` (`submit_notification_response`) records the answer. It stores a text answer exactly as typed, with no tag stripping. An answer no ask is waiting for is a late answer. A late answer to a job's card, one with a `job_id`, is refused with a 400 once the card is past its expiry. The job already took its default, and nothing hands it a later answer. A seat's card carries no `job_id` and still takes one. An accepted late answer's `notification_responded` event carries a `job_id`, the question and the answered time. The `job_id` is the card's own, else the asking session's hash8, so the asking seat's listener gets it. A waiting ask has its own stream, so its event carries none of them. With `notification capture fields enabled` true, it also stores the request body's checked `input_route` beside the value.
- The same route takes `dismissed: true` with no `response_value`, sent by the ✕. The row is expired with no default, no `responded_at` and a stored `response_value` whose `source` is `dismissed`. A waiting asker gets an error frame whose message is `dismissed`, and `notification_expired` is broadcast with `dismissed: true`. No outcome is recorded and no extractor is queued.
- `notify_user` writes no forecast row for a review card, the principle learner's own question. With `prediction learner arm forecast ledger enabled` true it also stores the displayed arm's sibling row in the same commit. A card with no registered arm is written without its sibling.
- After the forecast row is written, `notify_user` can start background tasks on the same loop. Each sits behind its own switch and none adds time to the card. The three-way challenger stores its stance in `prediction_log.three_way_shadow` for a yes/no ask. The context forecast job runs the Haiku baseline and, with its display switch on, sends `prediction_hint_updated`. The principles call and the Opus twins run quietly. All of them skip a review card and a card with a hint override. A failure to start one is printed and never fails the notify.
- A yes posted with an API key on an approved-job card is refused with 403 and not stored. After an answer, `submit_notification_response` records the outcome, passing the answer source. For a review card it records the rulings instead. Then it queues the silent principle extractor behind an INI switch. A queue failure never loses the answer. An answered approved-job card then starts its job on its own thread ([[approved-job-start]]).
- It also settles a card that was answered with no baseline forecast row, storing the state `forecast_timed_out`. A failure there is printed and never loses the answer.
- `check_notify_allowed` is a sliding window per `sender_id`. The default is 60 sends per 10 seconds, read from `messaging backpressure *` keys and re-read when the INI file changes. Over the cap the route answers 429 with `Retry-After`.
- `notification_expiry_sweeper` closes response-required notifications whose asker walked away. The loop in `lupin_app/main.py` runs `sweep_once` every `notification expiry sweep interval seconds` (300 in the INI) on at most 200 rows.
- When a user-targeted notification is enqueued, before the queue checks whether emission is enabled, it calls `FcmWakeService.maybe_send_wake`. The wake is a content-free `ws_wake` push that tells the mobile app to fetch over the API. Device tokens are registered at `/api/fcm/register-token` and removed at `/api/fcm/unregister-token`.
- `/api/fcm/push-pause` (admin) turns wake pushes off in memory, optionally for a set number of minutes.

## Invariants
- `/api/notify/response` accepts an answer to a `delivered` row with no deadline, and to an `expired` row only until `notification grace period seconds` (300) after `expires_at`. After that it answers 400, and a row already `responded` answers 400. A dismissed row takes no later answer, and an expired row takes no dismissal; both answer 400.
- The sweeper waits that same grace key past `expires_at` before it marks a row expired. It reads one key and not a second delay, so the two cannot disagree. It never writes `response_default`, because nobody was waiting for it.
- A notification with no `user_id` never wakes a device. The wake policy runs in this order: enabled, paused, a live mobile WebSocket, debounce, at least one registered token, send. A push inside the debounce window (60 seconds in the INI) is deferred to one trailing wake and not dropped. A device that reconnected meanwhile is not woken.
- A pause lives only in memory. Restarting the server restores the boot value of `fcm wake push enabled`.
- A wake failure never reaches the notification path: the hook catches every exception.

## How to extend
- Put new wake rules in `FcmWakeService.maybe_send_wake` and keep the queue hook a one-liner.
- Tune limits through the INI keys; the code carries only fallback defaults, and the 24-hour cap on a wake pause is fixed.
