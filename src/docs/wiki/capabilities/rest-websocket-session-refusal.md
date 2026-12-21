---
capability: rest-websocket-session-refusal
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.shared.transportSessionIds.replaceTransportSessionId@7cf3fa6fa2
  - cosa.rest.websocket_manager.SessionHeldByAnotherUser@01558fc41a
---
# WebSocket: refusing a session id held by another user
`SessionHeldByAnotherUser` is raised when a socket asks for a session id that belongs to another user. See [[rest-routers-websocket-endpoints]] for the endpoints.

## When it is raised
- The id is connected under another user.
- Or it is a listener id whose owner is a different account.
- Check and registration are one step, so no race can slip through.

## What the client sees
- The text is `session_id_in_use`. It names neither the owner nor their sockets, so it is safe to send.
- Both the queue and the audio endpoints close the socket with code 4005 and that text.
- They send no `auth_error`. The token is good, and clients answer `auth_error` with a token refresh.
- The client picks a new id ([[web-client-transport-and-auth]]).
- `replaceTransportSessionId` does that. It draws an id that differs from both current ids, stores it and returns it.
- When it finds none, it keeps the old id and stores nothing.
