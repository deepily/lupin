---
capability: web-client-transport-and-auth
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.boot.bootMultiplexer@b35a82c9b6
  - src.lupin_app.static.js.multiplexer.transport.QueueTransport.BaseTransportImpl@4dbdfcc502
  - src.lupin_app.static.js.multiplexer.transport.AudioTransport.AudioTransportImpl@d1b1059f08
  - src.lupin_app.static.js.multiplexer.transport.ConnectionStateMachine.ConnectionStateMachineImpl@87cd2fa536
  - src.lupin_app.static.js.multiplexer.auth.AuthManager.AuthManagerImpl.getToken@03b219faa7
  - src.lupin_app.static.js.multiplexer.auth.authGuard.bounceToLoginOnDeadSession@2062c3d504
  - src.lupin_app.static.js.multiplexer.shared.transportSessionIds.resolveTransportSessionIds@f730806063
---
# Web client: transport and auth

The multiplexer page opens two WebSockets, keeps a refreshable login token, and republishes every frame on one in-page event bus. `bootMultiplexer` wires it, and hands the server zone from `/api/config/client` to the renderers and stores. Without it, times show labelled UTC and the console logs an error. No clock is drawn while the config answer is awaited. Stores are in [[web-client-stores]]; the server side is [[websocket-events]] and [[auth-and-accounts]].

## What it does
- `bootMultiplexer` also mounts the Scheduled Jobs pane into `#cron-jobs-pane` and throws if that element is missing. It sends a visitor with no access token to `/app/auth/login`. Otherwise it builds the transports with `createTransports` and starts them last, queue first. It also asks `/api/notifications/awaiting-response` for response cards filed while the page was closed and adds them to the action-required store. It gives the action-required renderer the prediction vote store, which mounts the thumbs controls on a card's hint. It gives the reading pane the holding-area store as the sender behind one-click approve links ([[task-approve-link]]). The pane also gets a row reader built on the api client (`taskReaderFor`) and the abstract tooltip for the 📋 ticket link. It mounts the Background Jobs pane ([[web-client-jobs-pane]]) on `#background-jobs-pane` and throws if that element is missing. It passes `createContextForecastFetcher( apiClient, stores.actionRequired )` to the Action Required renderer, so a fold opened after the Haiku forecast finished reads it from the server. It mounts the fleet map ([[web-client-fleet-map]]) and repaints the task panes once the client config gives the app zone.
- The same `/api/config/client` answer sets `podcast_auto_play_here_on_finish` for the podcast auto-play. It stays off until the answer lands and when the fetch fails.
- Each transport extends `BaseTransportImpl`. It opens `/ws/queue/<id>` or `/ws/audio/<id>` and sends `auth_request` with the access token and its fixed event list.
- A JSON frame goes on the bus under its `type`, with the frame minus `type` and `timestamp` as payload. Binary frames go to the handler given to `AudioTransportImpl.start`.
- `ConnectionStateMachineImpl` gives each transport its own states: connecting, connected, reconnecting, backoff, offline, failed. Backoff is full jitter up to `min(1000 * 2^n, 30000)` ms, and 20 attempts end in failed.
- A close within 100 ms of `auth_success` retries at once. Close codes 4001, 4002 and 4003 go straight to failed. On 4005 another user holds the session id, so the next attempt uses the id from `replaceSessionId`, after the normal backoff. A `restart` from failed opens a fresh socket with a full retry budget and clears the old reason and code.
- `attachLifecycleListeners` emits `page_hidden`, `page_visible` (also on a bfcache restore), `network_online` and `network_offline`. Only `page_visible` and `network_online` cut a backoff short.
- `AuthManagerImpl` hydrates from storage. `getToken` returns the token unless it expires within 30 s. Otherwise it refreshes under the lock `lupin-token-refresh`, with a POST to `/auth/refresh` and a 10 s timeout.
- The client from `createApiClient` adds the bearer token, takes a 10 s default timeout from `bootMultiplexer` and returns `null` for a 204. A 401 marks the in-memory token expired and throws `ApiError`.
- `StorageServiceImpl` keeps JSON under `lupin:` keys and the two tokens raw. A bad payload emits `storage_corrupt` and reads as `null`. `resolveTransportSessionIds` stores a queue id and a different audio id. `replaceTransportSessionId` replaces a refused one. Everything in `bootMultiplexer` reads the ids when it uses them, because they can change.

## Don't
- Don't mark a socket connected on the raw open. Only `auth_success` resets the retry count, so a server that rejects auth still trips the limit.
- Don't share one session id between the sockets. The server keeps one socket and one subscription list per id.
- Don't log out with `AuthManager.invalidate`. `logout` must call `StorageService.clearTokens`, which removes the persisted tokens.
- Don't pass `Authorization` in `ApiCallOptions.headers`. The client sets its own header after the caller's, so it wins.
- Don't expect `failed` to recover on its own. Only the Retry-now button in the System Status pane sends the machine's `restart` event, for each transport in `failed`. Not run in a browser; filed as the bug "Multiplexer: a transport in `failed` never restarts, and nothing routes close codes 4001/4002/4003".

## Invariants
- A drop on one socket does not reset the other's backoff.
- A socket that opens but never sends `auth_success` is force-closed after 10 s and counts as a failed attempt. On `auth_error` the audio transport refreshes the token and signs the same socket in again, once per socket.
- `bounceToLoginOnDeadSession` acts only on "no refresh token available" or "refresh failed: HTTP 401", and clears tokens only if storage holds the failed one or none.
- After a 401 on refresh, `AuthManagerImpl` retries once with a successor token another tab stored, checked at once and after 1 s.
