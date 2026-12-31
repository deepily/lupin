# WebSocket Configuration Guide

**Source of truth**: `src/conf/lupin-app.ini`, `src/conf/lupin-app-splainer.ini`
**Status**: Active

## Configuration Location

All WebSocket configuration lives in `src/conf/lupin-app.ini` under the `[Lupin: Baseline]` section. Keys use space-separated names (not underscores).

---

## Configuration Keys

### `websocket enforce single session per user`

- **Type**: Boolean
- **Default**: `False`
- **Purpose**: When `True`, new connections automatically close any existing sessions for the same user. When `False`, multiple concurrent sessions per user are allowed.

### `websocket agy listener account email`

- **Type**: String (an email address)
- **Default**: empty
- **Purpose**: The account the AGY inbox listener (`cc-listener-agy-*`) signs in with. It has no session bridge, so this key names its owner. Another account is then refused the id, and the owner gets it back. Empty means the owner is not known, and any account may take the id while the listener is away.

### `websocket heartbeat enabled`

- **Type**: Boolean
- **Default**: `True`
- **Purpose**: When `True`, sends periodic `sys_ping` messages to detect dead connections. Dead connections are automatically disconnected.

### `websocket heartbeat interval seconds`

- **Type**: Integer (seconds)
- **Default**: `30`
- **Purpose**: Seconds between heartbeat ping messages. Lower values detect dead connections faster but increase traffic.

### `websocket cleanup enabled`

- **Type**: Boolean
- **Default**: `True`
- **Purpose**: When `True`, periodically removes sessions older than max age via `auto_cleanup()`.

### `websocket cleanup interval hours`

- **Type**: Integer (hours)
- **Default**: `1`
- **Purpose**: Hours between automatic cleanup runs.

### `websocket session max age hours`

- **Type**: Integer (hours)
- **Default**: `24`
- **Purpose**: Maximum age in hours before a session is considered stale and eligible for cleanup.

### `cc session worker default voice mode`

- **Type**: one of `quiet`, `speakerphone`, `inherit`
- **Default**: `quiet`, with no default in code: a missing, blank or unknown value refuses the spawn and names the key
- **Purpose**: how a session started by `spawn_sessions` begins its voice. `quiet` is speakerphone off with the ding kept. `speakerphone` turns it on. `inherit` takes the mode-aware default (solo off, chorus on). A manager always inherits, whatever role it was spawned with.
- **Read by**: `spawn_sessions`, through ConfigurationManager in the long-running MCP process, so a change needs an MCP restart.
- **Wire effect**: the server adds `worker_quiet: true` to the notification event of a quiet worker. This is a field on the existing `notification_queue_update` event, not a new event, so `websocket available events` does not change. The legacy client rewrites a quiet worker's `high` to `medium` and leaves `urgent` alone. The multiplexer does not speak a quiet worker's `high` and speaks its `urgent`.

### `websocket available events`

- **Type**: Comma-separated string
- **Default**: See [Event Catalog](websocket-events.md)
- **Purpose**: Defines the valid set of event types clients can subscribe to. Subscription requests for events not in this list are rejected. Clients use `"*"` to subscribe to all events.

**No copy of the value is kept here.**

This block used to list 18 names under the heading "Current value". The key held **25** when that was checked, and `websocket-events.md` separately claimed 22. A transcribed copy of a config value is a second source of truth that nothing keeps in step. Its being wrong is invisible: it looks the same as the right answer.

Read it through the reader the server itself uses:

```python
from cosa.config.configuration_manager import ConfigurationManager
names = ConfigurationManager().get( "websocket available events", return_type="list-string" )
```

Added: `task_store_changed`, the task panes' invalidation push. No other key is needed for it; the web client's `QueueTransport` carries it in its subscribed-events list. The legacy page's `_buildQueueAuthMessage` in `notifications.js` carries it as well.

Added: `cron_job_switch_changed`, sent after an administrator flips a scheduled job's switch. The legacy page's `_buildQueueAuthMessage` and the multiplexer's `QUEUE_SUBSCRIBED_EVENTS` subscribe to it, on the queue socket only.

Added: `prediction_hint_updated`, sent when a card's background Haiku forecast job ends, whatever the outcome. The outcome is ready, unavailable or timed out, and an open fold replaces "still forecasting" with it. It is sent only while `prediction engine context display enabled` is on. A fold opened later reads the same payload from `GET /api/notify/prediction-hint/{notification_id}`.
The server sends it to each session of the card's user that subscribed to it or to `*`. The legacy page's `_buildQueueAuthMessage` and the multiplexer's `QUEUE_SUBSCRIBED_EVENTS` subscribe to it on the queue socket. Those are the two web clients that receive it today. A client that subscribes with `*` on another socket would receive it too.

Added: `fleet_report_update`, sent during a fleet map refresh when an asked seat answers or misses the reply limit.
The refresh reads three keys: `fleet map report stale seconds`, `fleet map refresh cooldown seconds` and `fleet map refresh reply timeout seconds`.

Warning: **That reader is a bare `value.split( ", " )` with no per-token strip.**

Every entry must be separated by a comma **and a space**. A comma alone produces one mangled token: the new name never validates *and neither does the one before it*. Nothing raises, because the list is still non-empty.

The catalogue of names, with payloads and directions, is in [`websocket-events.md`](websocket-events.md).

---

## INI File Example

```ini
[Lupin: Baseline]
# ... other keys ...

websocket enforce single session per user = False
websocket heartbeat enabled              = True
websocket heartbeat interval seconds     = 30
websocket cleanup enabled                = True
websocket cleanup interval hours         = 1
websocket session max age hours          = 24
websocket available events               = < the live list — read it from src/conf/lupin-app.ini, never from this sample >
```

---

## Configuration Profiles

### Development

```ini
websocket heartbeat interval seconds = 30
websocket session max age hours      = 24
websocket cleanup interval hours     = 1
```

Enable `app debug = true` for faster `sys_time_update` broadcasts (5s vs 60s).

### Production

```ini
websocket heartbeat interval seconds     = 30
websocket session max age hours          = 24
websocket cleanup interval hours         = 1
websocket enforce single session per user = True
```

### High-Performance / Many Clients

```ini
websocket heartbeat interval seconds = 60
websocket cleanup interval hours     = 2
websocket session max age hours      = 12
```

Increase heartbeat interval to reduce traffic. Shorten max age to reclaim resources faster.

---

## Runtime Management

### View Active Sessions

```
GET /api/websocket-sessions
Authorization: Bearer <jwt_token>
```

A plain user gets their own sessions, and an admin gets every user's.

### View Session Statistics

```
GET /api/websocket-sessions/stats
Authorization: Bearer <jwt_token>
```

### Toggle Single-Session Policy

```
PUT /api/websocket-sessions/single-session-policy?enabled=true
Authorization: Bearer <admin_jwt_token>
```

`enabled` is a query parameter; the route reads no body. Admin only.

### Force Cleanup

```
POST /api/websocket-sessions/cleanup?max_age_hours=12
Authorization: Bearer <admin_jwt_token>
```

Disconnects every user's sessions older than `max_age_hours`, which is 24 when left out. An age of 0 disconnects all of them, and a negative age answers 422. Admin only.

### View or Disconnect One Session

```http
GET    /api/websocket-sessions/{session_id}
DELETE /api/websocket-sessions/{session_id}
Authorization: Bearer <jwt_token>
```

A user reaches only their own sessions here, and an admin reaches any. Another user's session answers 404, the same as an unknown id.

The session list and the statistics take any signed-in user, not only an admin. The list and the cleanup are in `system.py`; the rest are in `websocket_admin.py`.

---

## Validation Behavior

- **Event subscription validation**: When a client subscribes to an event not in `websocket available events`, the subscription is rejected and the client is notified
- **Session ID validation**: Both WebSocket endpoints validate session ID format before accepting connections. Invalid formats receive close code `1008`
- **Missing config**: If `websocket available events` is missing from the INI, `WebSocketManager.__init__()` raises `ValueError` at startup

---

## Related Documentation

- [WebSocket Architecture](websocket-architecture.md) — System design and WebSocketManager API
- [WebSocket Events](websocket-events.md) — Complete event catalog with payload schemas
- [WebSocket Troubleshooting](websocket-troubleshooting.md) — Diagnostic procedures
