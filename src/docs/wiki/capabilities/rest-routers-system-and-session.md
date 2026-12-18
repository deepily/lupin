---
capability: rest-routers-system-and-session
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.system.SimilarityConfirmationRequest@0ebcb9efaa
  - cosa.rest.routers.system.SimilarityConfirmationResponse@a7adc21687
  - cosa.rest.routers.system.get_todo_queue@9bc801466a
  - cosa.rest.routers.system.health_check@00848fea5f
  - cosa.rest.routers.system.get_server_info@8f6aeba2d2
  - cosa.rest.routers.system.reset_prediction_engine@60666e7713
  - cosa.rest.routers.system.get_session_id@ac09280b89
  - cosa.rest.routers.system.auth_test@46733b121c
  - cosa.rest.routers.system.get_websocket_sessions@06da7340ae
  - cosa.rest.routers.system.cleanup_stale_sessions@020bf544f9
  - cosa.rest.routers.system.get_websocket_state@5b8d9efef0
  - cosa.rest.routers.system.get_client_config@85e3a7e915
  - cosa.rest.routers.system.get_similarity_confirmation@38529ebbf0
  - cosa.rest.routers.system.set_similarity_confirmation@7061cab6ed
  - cosa.rest.routers.system.BounceResponse@4bc17608c8
---
# System routes: health, sessions and runtime toggles

The server's own status routes in `routers/system.py`: health, build facts, WebSocket session views, client timing config and two runtime switches.

## What it does
- `health_check` (`GET /`) returns service, timestamp, version and `code_identity`. It takes no credential.
- `get_server_info` returns `config_block_id`, the database URL with its password replaced by `***`, and the lowercased `LUPIN_ENV` name, `development` when unset. No credential.
- `get_session_id` returns a fresh two-word `session_id` for WebSocket routing, made by the injected id generator. `get_todo_queue` is the dependency that hands out the todo queue.
- `auth_test` echoes the authenticated user, so a caller can prove a token works. With no token it answers 401.
- `get_websocket_sessions` returns session counts, unique users, users with more than one session and the single-session policy flag. A signed-in user gets their own sessions, and an admin gets every user's. `cleanup_stale_sessions` (POST) is admin only. It drops every user's sessions older than `max_age_hours`, default 24, and returns the count. An age of 0 drops all, and a negative age answers 422.
- `get_websocket_state` dumps the manager's mappings and diagnostics. It needs the admin role (401 anonymous, 403 otherwise); it is a debug door.
- `get_client_config` (`GET /api/config/client`) returns the web client's settings, read from the INI, mostly with defaults. `app_timezone` has none and raises when the key is absent. They are token refresh timing, heartbeat, `app_timezone`, TTS preview and mode, `tts_urgent_floor_fraction`, `podcast_auto_play_here_on_finish`, and a few feature flags. `tts_urgent_floor_fraction` is the fraction an urgent notification speaks at when the slider is at 0, default 0.1. `env_label` is `TEST` when `LUPIN_ENV` is `test` or `testing`, else `DEVELOPMENT`. It needs a valid token.
- `get_similarity_confirmation` and `set_similarity_confirmation` read and write `similarity confirmation enabled` in the todo queue's live config manager. The write is in memory only, and the INI file is not rewritten. Both need a signed-in user. The set reply carries `enabled` and `previous`. Bodies are `SimilarityConfirmationRequest` and `SimilarityConfirmationResponse`.
- `reset_prediction_engine` (POST) rebuilds the PredictionEngine singleton. It needs a credential. It clears decision rows only when `drop_table=true`; a failed clear still resets and answers `status: error`.
- `BounceResponse` names the fields (`status`, `reason`, `detail`, `timestamp`) of the `POST /api/system/bounce` reply, which needs a signed-in user. It answers 202 triggered, 409 a bounce is running, 503 the host watcher heartbeat is missing or stale. The handler returns a plain `JSONResponse`, not this model.

## Don't
- Don't send `get_client_config` without a token and expect defaults. It answers 401.
- Don't treat the `version` field in `health_check` as the running build. Read `code_identity`.
