---
capability: rest-routers-websocket-endpoints
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.websocket.get_websocket_manager@5c65f1b7d1
  - cosa.rest.routers.websocket.get_active_tasks@5d1e6982b5
  - cosa.rest.routers.websocket.get_app_debug@a612f9c35f
  - cosa.rest.routers.websocket.auth_test@6d84714cd3
  - cosa.rest.routers.websocket.websocket_audio_endpoint@757963310a
  - cosa.rest.routers.websocket.stop_cc_transcript_tailers_for_disconnect@668f039df1
  - cosa.rest.routers.websocket_admin.get_websocket_manager@5c65f1b7d1
  - cosa.rest.routers.websocket_admin.get_websocket_stats@62dc3f660a
  - cosa.rest.routers.websocket_admin.get_websocket_session@a1da3cda41
  - cosa.rest.routers.websocket_admin.disconnect_websocket_session@d653cf3228
  - cosa.rest.routers.websocket_admin.update_single_session_policy@63a21f4961
  - cosa.rest.routers.websocket_admin.get_available_events@4259fb8ba0
---
# WebSocket audio endpoint and session admin routes

The `/ws/audio/{session_id}` socket, its dependencies and the `/api` routes that inspect and manage live WebSocket sessions. The wider design is in [[rest-routers]].

## What it does
- `websocket_audio_endpoint` accepts a session id that is `adjective noun` or `prefix-hash`, and sends an `audio_streaming_status` frame. It registers the socket once an `auth_request` succeeds. It answers that with `auth_success` or `auth_error`, or closes with 4005 when another user is connected on the id, and `sys_ping` with `sys_pong`. An invalid id closes with code 1008 before accepting.
- On disconnect it cancels the session's active streaming task, unless the socket never signed in or was replaced.
- `get_websocket_manager`, `get_active_tasks` and `get_app_debug` read the manager, the task table and the debug flags from the main module. `websocket_admin` has its own `get_websocket_manager`.
- `auth_test` (`GET /api/auth-test`) is the version in `websocket.py`. `system.auth_test` has the same path and is included first, so it answers and this one is never reached.
- `stop_cc_transcript_tailers_for_disconnect` stops each tailer a leaving session was the last watcher of. The queue socket (`/ws/queue`) calls it on disconnect, not this one.
- `get_websocket_stats` (`/api/websocket-sessions/stats`) returns counts. `get_websocket_session` (`/api/websocket-sessions/{session_id}`) returns one session to its owner or to an admin, or 404.
- `GET /api/websocket-sessions` and `POST /api/websocket-sessions/cleanup` are in `system.py`, on [[rest-routers-system-and-session]].
- `disconnect_websocket_session` (`DELETE /api/websocket-sessions/{session_id}`) drops one session for its owner or for an admin, and answers 404 when it is not connected.
- `update_single_session_policy` (`PUT /api/websocket-sessions/single-session-policy`) is admin only. It takes `enabled` as a query value and applies it to new connections. `get_available_events` (`GET /api/websocket-events`) returns the sorted event names and a total.

## Don't
- Don't assume the admin routes need the admin role. The single-session policy does. Reading or disconnecting one session needs its owner or an admin. The statistics and the event list take any signed-in user.

## Invariants
- For a caller who is not an admin, another user's session, a session with no owner and an unknown id give the same 404.
- A replaced connection is not disconnected by the old socket's cleanup.
