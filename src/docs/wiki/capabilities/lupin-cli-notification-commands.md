---
capability: lupin-cli-notification-commands
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_cli.notifications.notify_user_async.main@90015f067e
  - lupin_cli.notifications.notify_user_async.validate_environment@f16063d649
  - lupin_cli.notifications.notify_user_sync.consume_sse_stream@b81ac31040
  - lupin_cli.notifications.notify_user_sync.main@6ff159a8fc
  - lupin_cli.notifications.test_notifications.NotificationTestSuite@3deba911cc
  - lupin_cli.notifications.test_notifications.main@6026f47d3b
  - lupin_cli.notifications.notify_user_async.resolve_persona_seat_hash@5124d41a3c
---
# CLI notification commands

The command lines behind the two clients, the stream reader of the blocking one and the end-to-end test script. The client functions are in [[lupin-cli-notifications]].

## What it does
- `--type` takes task, progress, alert, custom or info in both scripts, with custom as the default. The async script also takes user_initiated_message.
- `notify_user_async.main` takes a message plus `--type`, `--priority`, `--target-user`, `--server`, `--timeout`, `--validate-env`, `--debug` and `--sender-id`. It builds an `AsyncNotificationRequest`, so a bad value prints each field error and exits 1. Otherwise the exit code follows `response.success`.
- It also takes `--direction`, and one of `--to-persona` or `--job-id`. `--job-id` names a job or a seat hash.
- A `no_listener` or `ignored_by_seat` answer prints "Not received" with the server's reason and exits 1.
- `--to-persona` sends to one live seat on this host. It sets the type to user_initiated_message and the direction to ai_to_ai. Another `--type` exits 1.
- `resolve_persona_seat_hash` looks the seat up at send time from the live session bridges. No match, or two or more, is an error, and no seat is guessed.
- `notify_user_sync.main` adds `--response-type`, `--response-default` and `--title`. The timeout defaults to 120. It prints the answer to stdout so a shell script can capture it, then exits with the response exit code. Every response it builds carries `notification_id`, the id from the ack frame. A card closed with the ✕ ends as status `dismissed`, exit code 1, with no answer and no default. The live stream reports it through the server's error event. A re-attach after a dead stream reports it from the stored answer.
- `validate_environment` in the async script just returns `validate_server_environment`, and `--validate-env` exits 0 or 1 on it.
- `consume_sse_stream` reads the answer stream and returns the first terminal event. A frame that is not valid JSON, or fails validation, is reported and skipped. It returns `None` on a timeout, a stream error, or a stream that ends with no result.
- It records the notification id from the opening `ack` frame and keeps reading. It skips an unknown status and a frame that fails validation.
- A timer cuts the stream five seconds after the timeout. A stream that sends bytes but never a full line would otherwise never return.
- `NotificationTestSuite` sends real notifications through `send_notification`. That builds an `AsyncNotificationRequest` and calls `notify_user_async`. An invalid request, such as an empty message, returns `False` without sending. The suite records pass or fail with timing. `main` in `test_notifications.py` runs the full or `--quick` suite, or only the environment check with `--validate-only`.

## Don't
- Don't run the test script in a unit test. It sends to a live server.

## Invariants
- No error leaves `consume_sse_stream`. A cut by the timer is flagged so it is not reported as a network death.
- The error scenario tests count as passed when the call does not crash.
