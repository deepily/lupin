---
capability: agy-inbox
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_cli.agy_inbox.listener.entry_from_event@193d8af3db
  - lupin_cli.agy_inbox.listener.append_entry@6d9cbd1692
  - lupin_cli.agy_inbox.listener.AgyInboxListener@2c2d92c64f
  - lupin_cli.agy_inbox.listener.build_parser@1454357631
  - lupin_cli.agy_inbox.listener.main@d027381c41
  - lupin_cli.agy_inbox.reader.read_mark@876d9b25b9
  - lupin_cli.agy_inbox.reader.write_mark@df119df228
  - lupin_cli.agy_inbox.reader.new_entries@e8e9497540
  - lupin_cli.agy_inbox.reader.main@b41ff72164
---
# AGY inbox

A polled mailbox for a planner process that is not a fleet seat. A seat sends to it with `notify( job_id="agy-00000001" )`. Setup is in `src/docs/agy-maria-notification-bridge.md`.

## What it does
- `AgyInboxListener` connects as the WebSocket session `cc-listener-<tag>` and subscribes to `notification_queue_update`.
- `entry_from_event` keeps only a notification whose `job_id` equals the tag.
- Each kept one gets a `received_at` time and goes to `~/.lupin/agy-inbox.jsonl` through `append_entry`, one JSON line per call.
- `received_at` strictly increases within one listener. A repeated notification id is dropped, and a failed write is logged without dropping the connection.
- `listener.main` signs in with the hook service-account credentials and runs until interrupted. `build_parser` gives `--inbox`, `--tag`, `--host`, `--port` and `--debug`.
- `reader.main` prints the entries newer than the saved mark, then moves the mark to the newest one printed. `--peek` leaves the mark alone.
- `new_entries` skips a last line with no newline, and reports a line that does not parse on stderr.
- `read_mark` and `write_mark` keep the mark in `~/.lupin/agy-inbox.last-read`. The write is atomic.

- A server that stays down does not stop the listener. It retries with the shared capped wait until the server is back. After ten refusals without a connect it logs one line and pauses 60 seconds.
- The server gives its id to the account in `websocket agy listener account email`. With the key empty, any account may take the id while the listener is away.

## Don't
- Don't use an 8-hex tag. The letter prefix keeps any seat's own listener from acting on it.
- Don't expect a replay. A message sent while the listener is down answers `no_listener` and is never fetched later, so send it again.
- Don't expect duplicate removal across a listener restart. The seen ids live in memory.
