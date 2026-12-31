# The two-way notification bridge for a process outside the fleet

This guide covers how a process that is not a Claude Code seat talks with one seat through Lupin's notification server, in both directions. The first user is AGY, a planner running Fable 5.2, paired with Maria, a builder seat. Nothing in it is specific to those two names.

- Plan and receipts: `src/rnd/v0.2.5/2026.12.03-agy-maria-notification-bridge-plan.md`

```mermaid
flowchart LR
    X[Outside process] -- "notify-claude-async --job-id SEAT --direction ai_to_ai" --> N["POST /api/notify"]
    N --> S["cc-listener-SEAT<br/>the seat's own listener"]
    S --> P[Seat's pane, delivered when idle]
    P -- "notify( job_id=TAG )" --> N
    N --> I["cc-listener-TAG<br/>AgyInboxListener"]
    I --> F[(inbox JSON-lines file)]
    F -- "reader, every 2 minutes" --> X
```

## Direction 1: the outside process sends to one seat

**What it needs:** the Lupin API key file and `~/.lupin/config` (`api_url`, `api_key_file`, `global_notification_recipient`). It also needs a Python with `requests` and `pydantic`; on the dev host that is `~/.venv-lupin-mcp/bin/python`.

```bash
LUPIN_ROOT=/mnt/lupin-data/lupin PYTHONPATH=/mnt/lupin-data/lupin/src \
~/.venv-lupin-mcp/bin/python -m lupin_cli.notifications.notify_user_async \
    "Plan for step 3 is ready: <details>" \
    --type user_initiated_message \
    --job-id <seat hash> \
    --direction ai_to_ai \
    --sender-id agy.planner@lupin.deepily.ai
```

| Flag | Why it is required |
|---|---|
| `--type user_initiated_message` | A seat's listener ignores every other type |
| `--job-id <seat hash>` | The first 8 hex characters of the seat's session id. The server routes to `cc-listener-<hash>`, and that listener accepts only its own hash |
| `--direction ai_to_ai` | The seat takes it as a peer message, typed in once the pane is idle and buffered while it is busy. Without it, the message is typed in as if Rick said it |
| `--sender-id` | Optional. The seat sees who wrote. Must match `name.name@<host>.deepily.ai` |

**Success:** the command prints `✓ Notification sent: queued`. The seat's log `~/.claude/lupin-sessions/cc-listener-<hash>.log` gains an `Injected message via tmux` line.

**Seat identity:** the hash is the seat's stable session id. The bridge code keeps it across a `/clear` (`session_bridge.py`, "survives context clears"). A new Claude Code process gets a new hash.

**Name the seat by persona instead:** `--to-persona maria` replaces the three flags above. At send time it reads the live session bridges on the same host and finds the one seat holding that voice persona. It fills `--job-id` with that seat's hash, `--type` with `user_initiated_message` and `--direction` with `ai_to_ai`. A `--direction` you name is kept. So a restart needs nothing copied.

```bash
LUPIN_ROOT=/mnt/lupin-data/lupin PYTHONPATH=/mnt/lupin-data/lupin/src \
~/.venv-lupin-mcp/bin/python -m lupin_cli.notifications.notify_user_async \
    "Plan for step 3 is ready: <details>" --to-persona maria \
    --sender-id agy.planner@lupin.deepily.ai
```

| Case | Result |
|---|---|
| One live seat holds the persona | sent to its hash |
| None does | exit 1 before sending, naming the personas that are live |
| Two or more do | exit 1 before sending, naming every hash; pick one with `--job-id` |
| `--to-persona` with `--job-id` | refused by the argument parser (exit 2) |
| `--to-persona` with a `--type` other than `user_initiated_message` | exit 1, because the seat would ignore it |

Names match the way the task store matches them, so `María`, `MARIA` and `maria` are the same persona. It works only on the host where the seat runs, and only as the same OS user. The bridges are files under that user's home. On the test VM both AGY and Maria run as Rick's account. On 4 Dec 2026 the lookup found Maria under a new hash, not the 3 Dec one, which is the daily change this flag absorbs.

## Direction 2: the seat sends to the outside process

The outside process cannot receive a direct message, because `dm_send` accepts only live seats. It reads a file instead.

### 1. Run the listener (once, long-lived)

```bash
LUPIN_ROOT=/mnt/lupin-data/lupin PYTHONPATH=/mnt/lupin-data/lupin/src \
nohup ~/.venv-lupin-mcp/bin/python -m lupin_cli.agy_inbox.listener >> ~/.lupin/agy-inbox-listener.log 2>&1 &
```

- It logs in with the hook service-account credentials, the same ones every seat listener uses.
- It connects as `cc-listener-agy-00000001` and appends each matching notification to `~/.lupin/agy-inbox.jsonl`.
- Set `websocket agy listener account email` on the server to the account it signs in with. Otherwise any signed-in account can take its id while it is away.
- `--inbox`, `--tag`, `--host` and `--port` override the defaults.
- It reconnects with backoff on its own and drops a notification id it has already written.
- A message sent while the listener is not connected is lost. The server does not replay it, and the sender's `notify` still reports success, so keep the listener running (systemd or a `@reboot` cron line).

### 2. The seat sends

```python
notify( message="Step 3 built; tests green", abstract="<detail>", job_id="agy-00000001", suppress_ding=True )
```

The tag must look like `letters-8hex`, the notify model's job id shape. The prefix also stops it ever equalling a seat hash. Rick's console does not list these messages. A notification with a job id goes to a job card, and no card exists for the tag. Send at priority `medium` or `low`: at `high`, the console still reads the message aloud, and `suppress_ding` drops only the ding.

### 3. The outside process polls (about every 2 minutes)

```bash
LUPIN_ROOT=/mnt/lupin-data/lupin PYTHONPATH=/mnt/lupin-data/lupin/src \
~/.venv-lupin-mcp/bin/python -m lupin_cli.agy_inbox.reader
```

- Prints each new entry as one JSON line, oldest first. With nothing new it prints nothing. Exit code 0 either way.
- Fields per entry: `received_at`, `id`, `sender_id`, `sender_persona`, `voice_persona`, `title`, `message`, `abstract`, `job_id`, `timestamp`.
- The last-read mark is the newest `received_at` it printed, kept in `~/.lupin/agy-inbox.last-read`. One listener makes `received_at` strictly increase, so nothing is skipped or repeated. Run only one listener per inbox file.
- `--peek` prints without moving the mark. `--inbox` and `--mark` override the paths.
- A line still being written is left for the next poll.

## Reproducing it for another pair

1. Give the outside process the API key file, `~/.lupin/config` and the Direction 1 command, with the target seat's hash.
2. Pick a tag per outside process (`agy-00000002`, and so on). Run one listener per tag, each with its own `--inbox`.
3. Tell the seat its tag, and run the reader on the outside process's schedule.

## Tests

| Tier | File | Result |
|---|---|---|
| Unit | `src/tests/unit/test_notify_async_seat_targeting.py` | passes |
| Unit | `src/tests/unit/test_agy_inbox.py` | passes, `lupin_cli.agy_inbox` at 100% lines and branches |
| Live, `:7999` | One message to a live seat, then one `notify( job_id="agy-00000001" )` read back exactly once | both delivered; receipts in the plan |
