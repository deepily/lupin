// Multiplexer Phase 2 — shared TypeScript interfaces.
// Foundation types consumed by EventBus, StorageService, AuthManager, ApiClient, broadcast.
// Phase 3 appends transport_* / connection_* / lifecycle types.
// Phase 4 appends server frame types consumed by stores + store_* emission types
//        + Notification / Job / SenderRecord / ActionRequiredItem / AudioPlaybackState
//        + BootCompletePayload (per D-C ratification).

import { operatorMessageReceipt } from "../../shared/operator-message.js";

// ---------------------------------------------------------------------------
// LupinEventType — string-literal union (hybrid policy per Phase 2 OQ3).
// Phase 2 emissions + BroadcastChannel whitelist references.
// Phase 3+ phases append transport_* / connection_* / lifecycle types.
// Phase 4 appends server frame types (`notification_queue_update`,
// `notification_responded`, `notification_expired`, `job_state_transition`,
// `job_removed`, `sys_time_update`) + store emission types
// (`store_notifications_changed`, `store_jobs_changed`,
// `store_audio_state_change`, `store_audio_chunk_decoded`,
// `store_action_required_changed`, `store_senders_changed`) + boot signal
// (`boot_complete` per D-C ratification).
// Test code may cast: bus.emit({type: "fake_event" as LupinEventType, ...}).
// ---------------------------------------------------------------------------

/**
 * The name of every event on the bus, as a string union.
 *
 * The groups are auth, storage, connection and page lifecycle, server frames, and the `store_*` events
 * that the stores emit after they change.
 */
export type LupinEventType =
  // AuthManager (Phase 2)
  | "auth_state_change"
  | "refresh_started"
  | "refresh_completed"
  | "refresh_failed"
  // StorageService (Phase 2)
  | "storage_corrupt"
  // EventBus (Phase 2)
  | "listener_error"
  // P0 5ebd2aff — the list pane's Retry after a failed cold-load history
  // hydration; coldHistoryHydration.ts re-runs on it.
  | "notifications_history_retry_requested"
  // BroadcastChannel whitelist references (Phase 2 — emitted by Phase 3+
  // transport; declared here so the static whitelist set is type-checked).
  // `notification_received` retained as a compile-time literal for the
  // BROADCAST_WHITELIST set even though Phase 4 stores subscribe to the
  // server-canonical `notification_queue_update` instead. See execution log
  // Phase 4 § "Spec drifts re-audited at execute time" for the wire-vs-design
  // mismatch.
  | "notification_received"
  | "voice_persona_assigned"
  | "voice_persona_released"
  | "speakerphone_change"
  // ConnectionStateMachine (Phase 3)
  | "connection_state_change"
  | "connection_reconnecting"
  | "connection_offline"
  | "connection_online"
  // Transport wrappers (Phase 3)
  | "transport_ready"
  // boot.ts Lifecycle Emission Contract (Phase 3, per design § "boot.ts
  // Lifecycle Event Emission Contract")
  | "page_hidden"
  | "page_visible"
  | "network_online"
  | "network_offline"
  // Server-frame handshake signal (Phase 3 wrappers wait for this on first
  // text frame post socket_open). The wrapper emits this through unchanged
  // when the server sends it.
  | "auth_success"
  // Server frames consumed by Phase 4 stores (Phase 3 QueueTransport
  // pre-subscribes via QUEUE_SUBSCRIBED_EVENTS; Phase 4 stores subscribe via
  // EventBus.on). `notification_queue_update` is the server-canonical event
  // for new-notification arrival + queue-resync; the discriminator is the
  // presence of `payload.notification`.
  | "notification_queue_update"
  | "notification_responded"
  | "notification_expired"
  | "job_state_transition"
  | "job_removed"
  | "sys_time_update"
  // Row 27760534 (console tee, plan §3) — server → client frames for a watched seat's
  // transcript. SessionTranscriptStore consumes both. The verbs the client SENDS
  // (`cc_transcript_watch` / `cc_transcript_unwatch`) are not bus events and are
  // deliberately absent here.
  | "cc_transcript_append"
  | "cc_transcript_state"
  // Row 8796333b slice 1 — server invalidation push: a commit appended task-store events. No delta;
  // TaskListStore re-reads on it. The 60s poll stays as the safety net.
  | "task_store_changed"
  // Row 063fc1a8 — an administrator flipped a scheduled job's switch; the payload is the job's row.
  | "cron_job_switch_changed"
  // Phase 6 — the background Haiku forecast of a card finished; the payload is { notification_id, context_forecast }.
  | "prediction_hint_updated"
  // Fleet map — one seat's card as its answer arrives; the payload is { seat, refresh }.
  | "fleet_report_update"
  // R5 (2026-07-01) — session-name/topic control event. NotificationStore
  // intercepts a `session_topic` notification (raw notification_type), skips
  // carding it (legacy notifications.js:5862 "skip history card"), and re-emits
  // it on this bus event; SenderStore consumes it to set SenderRecord.session_name.
  | "session_topic"
  // The operator's typed message reached a seat. NotificationStore files it as an outgoing entry on
  // that seat's card. Payload: OperatorMessageSentPayload.
  | "operator_message_sent"
  // Row 4f320c27 M1 — a seat's acknowledgement of a user broadcast. Like
  // `session_topic` this is CONTROL METADATA, NOT A MESSAGE: the server sends it
  // with `message: ""` and the whole identity in `payload`, so NotificationStore
  // intercepts it BEFORE normalize() (which rejects an empty message and drops
  // raw-only fields) and re-emits it here. AckStore consumes it to fold a
  // per-broadcast tally. Loosening the normalizer instead would let every
  // genuinely-malformed message through to fix one type that should never have
  // reached it.
  | "commons_broadcast_ack"
  // AckStore's own emission after folding a live ack or a hydrate.
  | "store_broadcast_acks_changed"
  // 00c (Phase-6 TTS playback) — server end-of-utterance marker on /ws/audio
  // (`speech.py:818-822` OpenAI / `:1115-1119` ElevenLabs). AudioTransport
  // already subscribes (`AudioTransport.ts:24`) and re-emits it on the bus via
  // the inherited `BaseTransportImpl.onMessage`; AudioStore subscribes in P6-c
  // to set its stream-complete flag. Registered here (F-Krishna-B1) so the
  // subscribe is type-checked rather than an `as LupinEventType` cast.
  | "audio_streaming_complete"
  // Row cd6fe6d6 — the server's TTS failure frame on /ws/audio (speech.py:1301
  // on a quota, rate-limit or auth failure, then a trailing
  // audio_streaming_complete at :1318; the debug simulation at :1179 sends it
  // and returns with no complete frame). AudioTransport already subscribes
  // (AudioTransport.ts:25); AudioStore reads it as the end of a failed
  // utterance, as legacy handleTTSError does (notifications.js:4483-4504).
  | "tts_error"
  // Phase 4 store emissions — each store emits exactly one type per state
  // mutation; renderers subscribe by store. Payloads carry a `changeKind`
  // discriminator so renderers can fast-path-decide what to repaint.
  | "store_notifications_changed"
  | "store_jobs_changed"
  | "store_audio_state_change"
  | "store_audio_chunk_decoded"
  | "store_action_required_changed"
  | "store_senders_changed"
  // Row 11793820 — a RENDERER emission, not a store one. NotificationsListRenderer
  // coalesces its store events into one render per turn (a microtask) and emits
  // this after that render has put the sender cards in the DOM. Renderers that
  // decorate a card node (ConversationModePinRenderer, SenderCardRecorderRenderer)
  // reconcile on it: with the render deferred, `store_senders_changed` reaches them
  // BEFORE the card they decorate has been replaced. Payload: none.
  | "notifications_list_rendered"
  // WP2 (multiplexer parity bridge, 2026-06-10) — SessionStripStore emission.
  // The CC-session strip is a distinct subsystem from SenderStore: it reduces
  // the SAME `notification_queue_update` state-update branch but captures the
  // two fields SenderStore drops (`manager_persona` for the lineage badge,
  // `assigned_at` for chronological icon ordering) plus an `active` flag.
  // Multiple stores over one wire event is the established pattern (see
  // NotificationStore + SenderStore both consuming notification_queue_update).
  // See: src/rnd/v0.1.8/2026.06.10-notifications-ui-multiplexer-gap-bridge/02-bridging-work-plan.md (WP2)
  | "store_session_strip_changed"
  // WP4 (multiplexer-parity Reading Pane, 2026-06-10) — ReadingPaneStore emits
  // this on every pane-state mutation (open/close/back/layout-mode/ratio/AR-pane
  // enter+exit/hydrate). ReadingPaneRenderer subscribes and repaints the pane
  // DOM. Ports the legacy `notifications.js` master-detail behavior (commits
  // cd6cc99, 9211e5c, 97bfb8c, e1ed26a, 498e98e) into the store/renderer split.
  | "store_reading_pane_changed"
  // Lane D (commons activity panel — WP3, 2026-06-10): CommonsStore emits this
  // on every mutation (hydrate / live-prepend / filter-change). The renderer
  // subscribes and repaints the filtered entry list. Carries a `changeKind`
  // discriminator. Note there is NO top-level `commons_activity` event: the
  // server delivers commons rows INSIDE `notification_queue_update`
  // (`payload.notification.type === "commons_activity"`), so CommonsStore
  // subscribes to `notification_queue_update` exactly like NotificationStore.
  | "store_commons_changed"
  // boot.ts one-shot signal (Phase 4 per D-C ratification 2026-05-04 PM).
  // Emitted at end of bootMultiplexer() with the resolved binary handler
  // identity so AC9's Playwright check can verify the wiring without the
  // no-globals-violation `window.audioTransport.binaryHandler` access path.
  | "boot_complete"
  // Phase 6a (per design doc 08 § JobsPaneRenderer Pass 1 F3): emitted by a
  // renderer when its async hydrate path rejects. Carries `source` to
  // discriminate (e.g. `source: "jobs"` for JobsPaneRenderer's hydrateHistory
  // failure). Subscribers (deferred to 6b) can paint a "Could not load
  // history" retry affordance.
  | "hydration_failed"
  // Lane E full-parity sprint (2026-06-10) — self-contained quartet store
  // emissions. Each store emits exactly one type per state mutation; its
  // renderer subscribes by store.
  // WP15 (F7): MissedStore emits when the "N missed while away" count changes
  //   (auth_success surfacing OR Reset dismiss).
  | "store_missed_changed"
  // Row 27760534: SessionTranscriptStore emits when the watched seat, its buffer, or
  //   its stream state changes (append, repair, epoch clear, open, close).
  | "store_session_transcript_changed"
  // Row 27760534: SessionTranscriptRoster emits when a roster read lands, so the session
  //   strip can add or remove each chip's console affordance.
  | "store_session_transcript_roster_changed"
  // WP14 (F8): PredictionVoteStore emits when a vote is cast / cleared for a
  //   prediction-hint notification.
  | "store_prediction_vote_changed"
  // WP12 (F12): FleetStatusStore emits when a fleet-state poll resolves
  //   (success, unreachable, or error) or the live-only/offline toggle flips.
  | "store_fleet_status_changed"
  // Parity A-2 #5 (row 18d06df7): FleetStatusStore emits when the fleet-size-cap
  //   dial's numbers change: a GET resolves, or a PUT starts or finishes. Its OWN
  //   event, not the table's: the dial reads a different endpoint, and a shared
  //   signal would rebuild the table on every save.
  | "store_fleet_size_cap_changed"
  // Step 4 (task-list card): TaskListStore emits when a `/api/tasks` poll
  //   resolves (success, unreachable, or 401).
  | "store_task_list_changed"
  // Row 87812328 (holding-area card): HoldingAreaStore emits when a
  //   `status=not_approved` poll resolves (success, unreachable, or 401).
  //   A SEPARATE event from the task list's, deliberately: the two panes read
  //   different endpoints and a shared signal would repaint each on the other's
  //   fetch, so a holding-area poll would re-stamp the task list's "updated".
  | "store_holding_area_changed"
  // Parity A-2 #8 (row c1bb2be7): FlowRatioStore emits when the Holding Area's
  //   flow-ratio gate changes — a tick's reads, or a settings / manager-pull /
  //   reset write. Its OWN event: three endpoints the held-row poll never reads.
  | "store_flow_ratio_changed"
  // Row c9fafb9d — TaskRequestStore emits when a `/api/tasks/request-badges` poll
  //   resolves. Its OWN event: both boards carry a badge, and neither pane's rows
  //   changed because a count did.
  | "store_request_badges_changed"
  // Row 470b7509 — FinishedTasksStore. Its OWN event for the same reason the
  // holding area has one: this pane reads /api/tasks/events, a DIFFERENT door
  // from the task list's, so a shared signal would re-stamp one pane's
  // "updated" label on the other pane's fetch.
  | "store_finished_tasks_changed"
  // Section-toolbar + accordion-collapse parity (2026-06-23, Rachel): the
  // ViewStateStore emits this ONLY for the cross-renderer bulk intent
  // (collapse-all / expand-all). Per-section + per-accordion mutations persist
  // silently (the owning renderer applies the DOM directly), so they do NOT
  // emit — only the toolbar → NotificationsListRenderer bulk signal rides the
  // bus. NotificationsListRenderer subscribes and flips every accordion.
  | "store_view_state_changed"
  // ── F0 (00b) — TtsQueueStore cross-plan seams ──────────────────────────────
  // store_tts_queue_changed — F0's OWN event. TtsQueueStore emits it on every
  // notification-item-queue mutation (enqueue / advance / removeById / clear /
  // completion-driven self-advance / stop-clear). Declared canonically HERE by
  // F0, its architectural owner. CROSS-PLAN SEAM: Rio's B4 lane (01-D) landed an
  // early duplicate of this member so its NotificationsListRenderer could consume
  // the F0 seam (`TtsQueueStoreLike.current()`) before F0 existed; the serial-
  // merge deduped the two identical-semantic lines to this single canonical
  // declaration (manager-owned reconcile — Mr. Radio, 2026-06-29). See 00b §2 F0-c.
  | "store_tts_queue_changed"
  // store_notification_tts_intent — F0-d producer seam. NotificationStore emits
  // this ONCE per SPOKEN new-arrival (a high/urgent notification, dedup'd by the
  // byId.has re-arrival guard; live-only path so hydration never emits). It is a
  // DECOUPLING signal: NotificationStore does NOT reach into TtsQueueStore (two
  // stores must not couple — codebase idiom is stores-emit / boot-wires); instead
  // boot subscribes and calls `TtsQueueStore.enqueue()`. SPEC (Tiberius ruling
  // 2026-07-02, sustained on primary-artifact grounds — reviewed against legacy,
  // NOT memento): gate = priority ∈ {high, urgent} ONLY (legacy notifications.js
  // :5917 job-card + :5985 fire-and-forget both enqueue TTS for ALL high/urgent;
  // suppress_ding affects the ding + enqueue-delay only, NEVER speech). ttsText =
  // tts_raw === true ? message : formatTtsMessage(priority, message) — the
  // fire-and-forget default-contextualized derivation (legacy :5987-5989 +
  // formatter :4176-4187). Payload: StoreNotificationTtsIntentPayload.
  | "store_notification_tts_intent"
  // A finished podcast job's notification arrived live and its abstract carries a Play Here link: the page may start it
  // in the Play Here player (row 802c94d3). Payload: StorePodcastAutoplayIntentPayload.
  | "store_podcast_autoplay_intent"
  // store_audio_ended — 00c (Phase-6 playback engine) emits this signal-OUT-only
  // on NATURAL utterance completion. F0's TtsQueueStore SUBSCRIBES and self-
  // advances (COND-2 ownership boundary: P6 never calls advance() / touches the
  // active id). CROSS-PLAN SEAM: 00c introduces the event, but F0 lands FIRST in
  // the cascade (F0 → P6 → 01), so F0 declares the union member + its minimal
  // payload here and 00c CONSUMES it rather than re-declaring (manager-reconciled
  // at merge). See 00b §5 F0-f + 00c §3.
  | "store_audio_ended"
  // Parity A-2 #3e (row d51bc8f4) — the "TTS is playing" signal, TTS side of the
  // AR→TTS deferral coupling. TtsQueueStore emits it when the item holding the
  // TTS slot leaves it, for any reason: natural end (including the roll straight
  // to the next pending item), stop, skip-by-remove, clear, or focus entry. It is
  // the multiplexer's counterpart of legacy onTTSPlaybackComplete's release point
  // (notifications.js:22782-22786), where a deferred action-required prompt
  // activates. A-2 #2d (row dcaeb0fc) consumes it; the arrival-time read is
  // TtsQueueStore.isPlaying(). Payload: StoreTtsSlotReleasedPayload.
  | "store_tts_slot_released"
  // Row 431fa814 — the server refused the unsent text an expiry submitted. NotificationStore marks
  // that reply with the default that applied. Payload: { id_hash, text } of the ask and its refused text.
  | "store_typed_default_refused"
  // Row 0b384107 — wireTtsPlayback emits this when the speech request for the
  // active item fails. TtsQueueStore treats it as that item's completion, as
  // legacy's playTTS catch does (notifications.js:22394-22396). Without it the
  // failed item held the slot forever, and since A-2 #2d an arriving Action
  // Required card waited forever behind it. Payload: TtsRequestFailedPayload.
  | "tts_request_failed"
  // Row 26bfde78 — wireTtsPlayback emits this the instant it asks the server for
  // the active item's speech, BEFORE the POST resolves. AudioStore arms its stall
  // watchdog on it. It is the only signal that exists for a request whose stream
  // never produces a single chunk: nothing else reaches the audio layer at all,
  // so without it a silent stream holds the slot — and, since A-2 #2d, every
  // arriving Action Required card — forever. Payload: TtsRequestStartedPayload.
  | "tts_request_started"
  // Parity B-1 — the server's job-completion frame on /ws/queue. Legacy routes it
  // to handleJobCompletion (notifications.js:2929-2933), which writes the Q&A
  // response pane ("Job completed: …") and takes the TTT stamp. QueueTransport has
  // subscribed to it since Phase 3 (QUEUE_SUBSCRIBED_EVENTS) and re-emits it flat;
  // nothing consumed it until QaStore. Payload: TtsJobRequestPayload.
  | "tts_job_request"
  // Parity B-1 — QaStore emits this on every change a Q&A pane repaints from: the
  // agent list landing, the status line, a submit starting or finishing, the
  // response text, the interview question, and the metric stamps. One event, because
  // the pane repaints from the store rather than from the change.
  // Payload: StoreQaChangedPayload.
  | "store_qa_changed"
  // Parity B-1 (§6a ruling 3) — AudioStore.setTtsMode() emits this so every playback
  // path can react to the page-wide select. The mode is NOT persisted: legacy's
  // `#tts-mode` is markup-only (notifications.html:134-137). Payload:
  // StoreTtsModeChangedPayload.
  | "store_tts_mode_changed"
  // Parity B-2 — SubmitJobsStore emits this on every change the four submit cards
  // repaint from: a status line, an in-flight flag, the TFE candidate list, and the
  // auto-fix default arriving from the INI. Payload: StoreSubmitJobsChangedPayload.
  | "store_submit_jobs_changed";

// ---------------------------------------------------------------------------
// LupinEvent envelope — the canonical pub/sub shape.
// ---------------------------------------------------------------------------

/**
 * The envelope of every bus event.
 *
 * It holds the `type`, the `payload`, the emitting module as `source`, and `ts` in milliseconds.
 */
export interface LupinEvent<T = unknown> {
  type    : LupinEventType;
  payload : T;
  source  : string;   // module name emitting the event ("AuthManager", "broadcast", etc.)
  ts      : number;   // ms epoch
}

// Wire shape of a server WebSocket frame on /ws/queue (and /ws/audio). The
// server (websocket_manager.py broadcast_event / emit_to_session) builds frames
// FLAT — `{ type, timestamp, ...data }` — spreading the event's `data` dict at
// the TOP level; there is NO nested `data` key. auth_success is likewise flat
// (`{ type, user_id, session_id, undelivered_count }`, no `timestamp`).
// QueueTransport.onMessage maps this to a LupinEvent by lifting `type` and
// dropping the envelope keys (`type` + `timestamp`); the remaining keys become
// the event `payload` (i.e. the server's `data` dict), which is what every store
// reads. This is the single client-side frame-shape contract (WP0 flat-frame
// fix) — no per-event server `data`-mirroring.
/**
 * A WebSocket frame as the server sends it, with its data keys at the top level.
 *
 * The transport removes `type` and `timestamp`. The remaining keys become the event payload.
 */
export interface ServerFrameEnvelope {
  type       : string;
  timestamp? : string;            // present on broadcast frames, absent on auth_success
  [dataKey: string]: unknown;     // spread `**data` — becomes the LupinEvent payload
}

// ---------------------------------------------------------------------------
// Auth types — token shape + state machine states.
// ---------------------------------------------------------------------------

/**
 * The access and refresh tokens.
 *
 * `expiresAt` is the access token's expiry in milliseconds since the epoch.
 */
export interface Token {
  accessToken  : string;
  refreshToken : string;
  expiresAt    : number;   // ms epoch
}

/**
 * The auth manager's states.
 *
 * `idle` holds no token yet and `ready` holds a valid one. `refreshing` has a refresh in flight.
 * `expired` follows `invalidate()` or a failed refresh.
 */
export type AuthState = "idle" | "ready" | "refreshing" | "expired";

/** Payload of `auth_state_change`: the state the auth manager has just entered. */
export interface AuthStateChangePayload {
  state : AuthState;
}

/**
 * Payload of `refresh_started`.
 *
 * `reason` is "invalidated" when the refresh starts from the expired state, which `invalidate()` and a failed refresh both enter.
 * Otherwise it is "expired".
 */
export interface RefreshStartedPayload {
  reason : "expired" | "invalidated";
}

/** Payload of `refresh_completed`: the new access token's expiry in milliseconds. */
export interface RefreshCompletedPayload {
  expiresAt : number;
}

/**
 * Payload of `refresh_failed`.
 *
 * `sentRefresh` is the refresh token the failed attempt sent. A listener compares it with storage
 * to tell a dead token from one that another tab has replaced.
 */
export interface RefreshFailedPayload {
  error     : string;
  willRetry : boolean;
  // The refresh token the failed attempt last SENT (null when none was available).
  // Lets a listener tell "storage still holds the dead token" from "another tab has
  // since stored a live one" before it clears anything.
  sentRefresh : string | null;
}

// ---------------------------------------------------------------------------
// StorageService — typed JSON envelope.
// ---------------------------------------------------------------------------

/**
 * How a value is kept under a `lupin:` key.
 *
 * A read whose `schemaVersion` differs from the one expected is treated as corrupt and returns null.
 */
export interface StorageEnvelope<T> {
  schemaVersion : number;
  payload       : T;
  ts            : number;   // ms epoch
}

/**
 * The stored form of a session id.
 *
 * `generatedAt` is in milliseconds. The queue id and the audio socket's own id are each kept in one of these.
 */
export interface SessionIdEnvelope {
  sessionId   : string;     // server-generated "adjective noun" form per existing convention
  generatedAt : number;     // ms epoch
}

/** Payload of `storage_corrupt`: the full key that could not be read, and why. */
export interface StorageCorruptPayload {
  key   : string;
  error : string;
}

// ---------------------------------------------------------------------------
// EventBus — listener_error payload references the original event opaquely.
// ---------------------------------------------------------------------------

/**
 * Payload of `listener_error`.
 *
 * The bus emits it when a listener throws, and does not emit it again if a `listener_error` listener throws.
 */
export interface ListenerErrorPayload {
  originalEvent : LupinEvent<unknown>;
  error         : string;
}

// ---------------------------------------------------------------------------
// ConnectionStateMachine (Phase 3) — connection lifecycle states + payloads.
// ---------------------------------------------------------------------------

/**
 * A transport's connection states.
 *
 * `backoff` waits between attempts after a close.
 * `reconnecting` follows the end of a backoff, the page or network returning, or a close inside the grace window.
 * `offline` follows the network dropping. `failed` follows a permanent auth close or too many attempts.
 */
export type ConnectionState =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "backoff"
  | "offline"
  | "failed";

/**
 * Payload of `connection_state_change`.
 *
 * `transport` names which transport changed. `reason` and `code` appear only on a move to `failed` after a permanent auth close.
 */
export interface ConnectionStateChangePayload {
  state     : ConnectionState;
  prev      : ConnectionState;
  attempts  : number;
  // Per-transport identification — multiple CSMs share the
  // `source: "ConnectionStateMachine"` event source, so consumers filter
  // by `payload.transport` (e.g. "QueueTransport", "AudioTransport").
  transport : string;
  // Present ONLY on a transition into `failed` via a permanent-auth close
  // (server close code 4001/4002/4003). `reason` is "auth-permanent" and
  // `code` is the WebSocket close code, so the cutover consumer can route
  // 4001 → token-refresh, 4002 → session-displaced, 4003 → permission-denied
  // (parity with legacy ws-channel.js CIRCUIT_OPEN_EVENT.detail). Absent on
  // every other transition (incl. budget-exhausted `failed`). 4005 (another
  // user holds the session id) is not one of these: it goes to `backoff`.
  reason?   : string;
  code?     : number;
}

/**
 * Payload of `connection_reconnecting`.
 *
 * It is emitted just before the new socket opens.
 * `attempts` is the number of failed attempts since the last connected state.
 */
export interface ConnectionReconnectingPayload {
  attempts  : number;
  transport : string;
}

/**
 * Payload of `connection_offline` and `connection_online`.
 *
 * Offline is emitted on entering the offline state, and online on leaving it for a reconnect.
 */
export interface ConnectionLifecyclePayload {
  ts        : number;
  transport : string;
}

// ---------------------------------------------------------------------------
// Transport wrappers (Phase 3) — emitted after auth_success arrives.
// ---------------------------------------------------------------------------

/** Payload of `transport_ready`: the transport whose auth handshake has just succeeded. */
export interface TransportReadyPayload {
  // Transport name: "QueueTransport" / "AudioTransport".
  // Mirrors the LupinEvent.source field for the same emission so consumers
  // can subscribe to "transport_ready" and dispatch by `payload.transport`.
  transport : string;
}

// ---------------------------------------------------------------------------
// boot.ts Lifecycle Emission Contract payloads (Phase 3 design § contract).
// page_hidden / page_visible / network_online / network_offline all carry
// `{ ts }`. page_visible from a bfcache restore additionally carries
// `bfcache: true`.
// ---------------------------------------------------------------------------

/**
 * Payload of the four page and network events.
 *
 * They are `page_hidden`, `page_visible`, `network_online` and `network_offline`.
 *
 * `bfcache` is true on a `page_visible` that comes from a back-forward-cache restore.
 */
export interface LifecyclePayload {
  ts       : number;
  bfcache? : true;
}

// ---------------------------------------------------------------------------
// Phase 4 — Voice persona shape (per D-E ratification 2026-05-04 PM —
// matches legacy `senderPersonaMap` shape at `notifications.js:128`).
// Phase 6 TTS routing consumes `voice_id` (legacy `getVoiceIdForSender:9000`).
// ---------------------------------------------------------------------------

/**
 * A sender's voice persona.
 *
 * It holds the name, the ElevenLabs `voice_id`, an icon, a color and whether the persona is borrowed.
 */
export interface VoicePersona {
  name     : string;   // human-readable persona name (e.g., "Tiberius")
  voice_id : string;   // ElevenLabs voice_id — Phase 6 TTS routing input
  icon     : string;   // emoji or icon ID for sender card display
  color    : string;   // hex color for sender card badge / mic-monopoly pin
  borrowed : boolean;  // true if persona is borrowed from another sender
}

// ---------------------------------------------------------------------------
// Phase 4 — Notification interface (per design § NotificationStore).
//
// Field source: server-canonical via `notification_queue_update` (Phase 3
// QueueTransport receives, store normalizes). Per execution log spec drift:
// server emits `timestamp` (ISO string) → normalized to `ts` (ms epoch);
// server emits `response_requested` (boolean) → normalized to
// `action_required` (boolean). Server fields `priority`, `notification_type`,
// and `job_id` remain preserved-on-the-raw-envelope-only (renderer reaches
// back if needed).
//
// Phase 5 D-B (2026-05-05) extension: five additional optional fields below
// — `voice_persona`, `abstract`, `progress_group_id`, `was_expired`,
// `time_display` — promoted from raw-envelope to typed surface so the
// renderer can consume them through the store API rather than reaching into
// raw payload (per `92-phase5-review-findings.md` D-B). NotificationStore
// `normalize()` copies each through when present.
// ---------------------------------------------------------------------------

// WP14 (F8) — prediction-hint payload riding on a notification. The server
// stamps a hint (CBR/LLM prediction of how the user will answer) onto the
// notification frame; NotificationStore.normalize() copies it through, and the
// notification-item render path mounts the thumbs-vote controls when the hint's
// confidence clears PREDICTION_VOTE_MIN_PCT. `response_type` (the kind of
// answer predicted) already rides on Notification above. `predicted_value` is
// echoed back verbatim at vote-POST time (the server does not persist the hint,
// so the client supplies what was voted on — parity with legacy notifications.js
// `_predictionVoteContext`).
/** The four states of a forecast card; the server names the state. */
export type PredictionHintState = "ready" | "insufficient_evidence" | "below_threshold" | "unavailable";

/** The states of the background Haiku forecast a card may also carry. */
export type ContextForecastState = "forecasting" | "ready" | "unavailable" | "forecast_timed_out";

/**
 * The card's background Haiku forecast.
 *
 * It rides on the hint at first paint and is replaced by a `prediction_hint_updated` frame or by `GET /api/notify/prediction-hint/{id}`. `predicted_value` and `confidence` come only when the state is `ready`, and `reason` only when it is `unavailable`.
 */
export interface ContextForecastPayload {
  state            : ContextForecastState;
  retrieval_metric?: string;
  strategy?        : string;
  predicted_value? : unknown;
  confidence?      : number;
  reason?          : string;
}

/** The share of past yes/no answers that were yes: `yes` of `n`, as `rate` from 0 to 1. */
export interface AlwaysYesRate {
  yes  : number;
  n    : number;
  rate : number;
}

/**
 * The server's prediction of how the user will answer a prompt.
 *
 * The payload is always sent, in every state. `confidence` (0 to 1), `predicted_value` and `predicted_qualifier` come only when the state is `ready`. `always_yes_rate` comes only on a yes/no card that has a rate.
 */
export interface PredictionHint {
  state            : PredictionHintState;
  retrieval_metric : string;     // "dot" or "cosine"; the card says which beside the confidence
  confidence?      : number;     // 0.0–1.0; ×100 → percent for the gate + display
  predicted_value? : unknown;    // echoed back on vote (opaque to the renderer)
  predicted_qualifier? : string;
  always_yes_rate? : AlwaysYesRate;
  category         : string;     // training-signal bucket (echoed back on vote)
  // A-2 #2m — the human-readable strategy label legacy prints under the predicted
  // value (notifications.js:23592, `formatStrategyLabel`). Optional: the server omits
  // it on hints that carry no strategy, and the line is then not drawn.
  strategy?       : string;
  // Phase 6 — the card's background Haiku forecast; present only while its display switch is on.
  context_forecast?: ContextForecastPayload;
}

/**
 * One notification as the stores hold it.
 *
 * The store turns the server's ISO `timestamp` into `ts` in milliseconds, and `response_requested` into `action_required`.
 * `direction` is outgoing for the synthetic reply made from a responded notification.
 */
export interface Notification {
  id_hash         : string;
  ts              : number;          // ms epoch (normalized from server `timestamp` ISO string)
  sender_id       : string;
  message         : string;
  title?          : string;
  action_required : boolean;          // normalized from server `response_requested`
  expires_at?     : number;           // ms epoch — present for action-required prompts only
  responded?      : boolean;
  // Optional fields surfaced for action-required prompts (per Pass 1 F17).
  response_type?  : "yes_no" | "multiple_choice" | "open_ended" | "open_ended_batch";
  questions?      : ReadonlyArray<ActionRequiredQuestion>;   // multiple_choice / open_ended_batch, parsed from response_options.questions
  default_value?  : string;          // returned on local expiry without POST
  prediction_hint?: PredictionHint;  // WP14 (F8) — thumbs-vote training-signal source
  // Phase 5 D-B (2026-05-05) — renderer-surfaced fields.
  voice_persona?    : VoicePersona;   // per-sender persona for --persona-color CSS var
  abstract?         : string;         // detailed description; surfaced via 📋 indicator
  progress_group_id?: string;         // groups messages with history accordion (Q-G)
  was_expired?      : boolean;        // true → renders EXPIRED badge on sender-message
  expired_default?  : string;         // archived on expiry: the default that applied, or "none"
  time_display?     : string;         // backend-provided "HH:MM TZ" override
  // WS2 / C2-d (D3 — Rick 2026-06-20): chat-bubble direction. Absent/"incoming"
  // → inbound persona message (.sender-message.incoming); "outgoing" → the
  // user's response, rendered .sender-message.outgoing. Set by the responded-
  // split (load-time: NotificationStore.hydrateHistory; harness: toMuxModel),
  // which expands one responded notification into an incoming prompt + a
  // synthetic `{id}-response` outgoing reply (mirrors legacy notifications.js).
  direction?        : "incoming" | "outgoing";
  not_delivered?    : boolean;        // true: the user's own message shows a "not delivered" badge
}

/**
 * The kinds of notification-store change.
 *
 * `filtered` is a change of filter mode, and `history_window` is a change by the history picker.
 * `hydration_state` is the cold-load history moving between idle, loading, done and failed.
 * `history_reset` drops the loaded history ahead of a window-change reload.
 */
export type NotificationChangeKind =
  | "added"
  | "updated"
  | "expired"
  | "removed"
  | "hydrated"
  | "filtered"    // B3 (01-C): setFilterMode changed the active filter — renderer re-renders from visibleEntries()
  | "hydration_state"    // P0 5ebd2aff: cold-load history moved idle/loading/done/failed — the pane re-paints its empty state
  | "history_window"     // P0 5ebd2aff ruling 1: the picker changed the history window — coldHistoryHydration reloads
  | "history_reset";     // P0 5ebd2aff ruling 1: loaded history dropped ahead of a window-change reload

// B3 (01-C, Rick OWN-ONLY ruling 67fc18f0/a767e1ae; axis ruling Mr. Radio 2026-06-29):
// the notification-list filter axis. The mux Notification payload carries NO
// owner/recipient discriminator (NotificationStore.ts:436-437), so the legacy
// multi-user "own vs others" is vacuous; the one client-available axis is
// `direction` (incoming/outgoing). own = inbound (direction !== "outgoing"),
// others = the user's own sent replies (direction === "outgoing"), all = pass.
// Default + only-wired mode is "own"; the toggle/badge/admin-gating UI is
// DEFERRED per Rick's scope, so a future real axis swaps in with zero rework.
/**
 * Which notifications the list shows.
 *
 * `own` is inbound ones, `others` is the user's own replies, and `all` passes everything.
 */
export type NotificationFilterMode = "own" | "others" | "all";

/**
 * Payload of `store_notifications_changed`.
 *
 * `id_hash` names the notification for a change to one. It is absent for `hydrated`, `filtered`, `hydration_state`,
 * `history_window` and `history_reset`, and for the single bulk `updated` of mark-all-read and the bulk `removed`.
 * `source` is `local-sweep` when the expiry sweep caused it.
 */
export interface StoreNotificationsChangedPayload {
  changeKind : NotificationChangeKind;
  id_hash?   : string;                // present for a change to one notification
  source?    : "local-sweep";          // present when local expiry sweep triggered the change
}

// ---------------------------------------------------------------------------
// Phase 4 — Job interface (per design § JobStore + cj-flow JobState in
// `running_fifo_queue.py:1024, :147`).
// ---------------------------------------------------------------------------

/**
 * The four queue states of a job.
 *
 * A job moves from todo to running, then ends as done or dead.
 */
export type JobStatus = "todo" | "running" | "done" | "dead";
/**
 * A job status, or `history`.
 *
 * `history` holds finished jobs that left the live lists, and jobs loaded from the server's history.
 */
export type JobBucket = JobStatus | "history";

/**
 * One queue job.
 *
 * It holds the id, the job type, the status, the creation time, the start and completion times when set, and free-form `meta`.
 */
export interface Job {
  id_hash      : string;
  job_type     : string;
  status       : JobStatus;
  created_at   : number;
  started_at?  : number;
  completed_at?: number;
  meta         : Record<string, unknown>;
}

/**
 * The kinds of job-store change.
 *
 * `transitioned` moves a job between buckets, and `hydrated` loads one bucket.
 * The payload names the buckets involved.
 */
export type JobChangeKind = "added" | "transitioned" | "removed" | "hydrated";

/**
 * Payload of `store_jobs_changed`.
 *
 * `from` and `to` are set on a transition. `bucket` is set on a hydration.
 */
export interface StoreJobsChangedPayload {
  changeKind : JobChangeKind;
  id_hash?   : string;
  from?      : JobBucket;     // present on "transitioned"
  to?        : JobBucket;     // present on "transitioned"
  bucket?    : JobBucket;     // present on "hydrated"
}

// ---------------------------------------------------------------------------
// Phase 4 — SenderRecord (per design § SenderStore + D-E ratification full
// 5-field voice_persona shape).
//
// Phase 6c Node D (Step D1 — 2026-05-19): added `conversation_mode_active`
// (boolean) per Q-D1 Path A ratification. Drives the conversation-mode pin
// renderer's `data-pinned-conv-mode` attribute on the sender card. The
// `mic_monopoly` field originally proposed alongside this one was DEFERRED
// per Path δ ratification (Rick, 2026-05-19) — see TODO.md "Phase 6c
// follow-on: mic-monopoly indicator" for the system-wide-semantic question
// that resolves before re-scoping.
// ---------------------------------------------------------------------------

/**
 * The data behind one sender card.
 *
 * It holds the id, display name, last activity, unread count and persona. `is_worker` is set for a managed worker.
 * `session_name` is the topic the session last announced.
 */
export interface SenderRecord {
  sender_id                : string;
  display_name             : string;
  last_active_ts           : number;
  unread_count             : number;
  conversation_mode_active : boolean;
  voice_persona?           : VoicePersona;
  // Lane A (2026-06-24): true when this sender is a MANAGED worker — i.e. its
  // voice_persona_assigned payload (or cold-load row) carries a manager_persona,
  // the same signal SessionStripStore reads. The render gate suppresses the
  // numeric .sender-new-count for workers (faint sign-of-life pulse kept via the
  // shared parity sheet's .sender-card[data-worker="true"] rule). Undefined ⇒ not a worker.
  is_worker?               : boolean;
  // R5 (2026-07-01): human-readable session name/topic, populated from
  // `session_topic` control notifications (legacy notifications.js:5856
  // saveSessionName + refreshSessionNameDisplay). Rendered into the card
  // header's `.sender-session-name` span. Client-persisted (localStorage
  // mirror in SenderStore) since the cold-load hydration does NOT carry it.
  session_name?            : string;
  // True while the server stamps `worker_quiet` on this sender's notifications: a spawned, non-manager
  // session whose speakerphone is off. It drives the quiet chip on the sender card. A speakerphone_changed
  // that turns the speakerphone on clears it. It is not `conversation_mode_active`, the pinned-conversation flag.
  worker_quiet?            : boolean;
}

// R5 (2026-07-01) — payload of the `session_topic` bus event (NotificationStore
// → SenderStore). Both fields required at the emit site (NotificationStore only
// emits when raw sender_id + session_name are present).
/**
 * The payload of `operator_message_sent`.
 */
export interface OperatorMessageSentPayload {
  /** The ids the seat's card may be filed under, the likelier one first; at least one. */
  sender_ids       : string[];
  message          : string;
  /** The stored row's id, when kept. A history load returns the row under it. */
  notification_id ?: string;
  /** `false` when the server kept the message but nobody received it. */
  delivered       ?: boolean;
}

/** The part of a send's response body that the history entry needs. */
export type SentReceipt = Pick<OperatorMessageSentPayload, "notification_id" | "delivered">;

/**
 * Reads the stored row's id and the delivery verdict out of a send's response body.
 *
 * Requires:
 *   - `body` is any parsed response body
 *
 * Ensures:
 *   - `notification_id` is present only when the body names one
 *   - `delivered` is present, and `false`, only when the body says nobody got the message
 */
export function sentReceipt(body: unknown): SentReceipt {
  return operatorMessageReceipt(body).receipt;
}

/**
 * Payload of `session_topic`.
 *
 * The notification store emits it for a queue update that carries a session topic with both a sender id and a name.
 * It drops one that lacks either. The sender store keeps the name.
 */
export interface SessionTopicPayload {
  sender_id    : string;
  session_name : string;
}

// ---------------------------------------------------------------------------
// Row 4f320c27 M1 — broadcast acks
// ---------------------------------------------------------------------------

// 🔴 THE ONE TYPESCRIPT SPELLING OF THE ACK TYPE. The same string is spelled in
// four places on the server (the repository constant, the migration's index
// predicate, the ORM Index, and the guard that compares them). This is the fifth,
// and it cannot import the Python one — so `test_broadcast_ack_type_spellings_agree.py`
// READS THIS LINE and fails if it drifts. Do not inline the literal anywhere else.
/**
 * The notification type that marks a broadcast acknowledgement.
 *
 * A unit test reads this line and fails if it differs from the server's spelling.
 */
export const COMMONS_BROADCAST_ACK_TYPE = "commons_broadcast_ack";

// The ack identity the server puts in `payload` (CommonsAckWatcher._ack_payload).
// Every field but broadcast_id can be null: a pre-S3 row, or a seat whose bridge
// carried no persona. The store keeps such an ack rather than dropping it —
// an unattributed acknowledgement is still an acknowledgement.
/**
 * One seat's acknowledgement of a broadcast, as the server puts it in the payload.
 *
 * Only `broadcast_id` is always set. The store keeps an ack whose persona fields are null.
 */
export interface BroadcastAckPayload {
  broadcast_id   : string;
  session_id    ?: string | null;
  persona_name  ?: string | null;
  persona_icon  ?: string | null;
  persona_color ?: string | null;
  status        ?: string | null;
  body_summary  ?: string | null;
}

/**
 * The kinds of ack-store change.
 *
 * `added` and `updated` come from a live ack, by whether its fold key was already present.
 * `hydrated` replaces a broadcast's acks with the server's answer, and `cleared` drops them.
 */
export type BroadcastAckChangeKind = "added" | "updated" | "hydrated" | "cleared";

/**
 * Payload of `store_broadcast_acks_changed`.
 *
 * `broadcast_id` is the broadcast whose acks changed. A listener reads the acks from the store.
 */
export interface StoreBroadcastAcksChangedPayload {
  changeKind   : BroadcastAckChangeKind;
  broadcast_id : string;
}

/**
 * The kinds of sender-store change.
 *
 * `hydrated` seeds every sender in one change and carries no sender id.
 * The other three name one sender.
 */
export type SenderChangeKind = "added" | "updated" | "removed" | "hydrated";

/**
 * Payload of `store_senders_changed`.
 *
 * `sender_id` is absent for a hydration, which seeds every sender at once.
 */
export interface StoreSendersChangedPayload {
  changeKind : SenderChangeKind;
  // Present for added/updated/removed; OMITTED for "hydrated" (cold-load bulk
  // seed emits a single change for the whole snapshot — consumers reconcile
  // from store.list() rather than a single id). Mirrors
  // StoreSessionStripChangedPayload's contract below.
  sender_id? : string;
}

// ---------------------------------------------------------------------------
// WP2 (multiplexer parity bridge, 2026-06-10) — CC-session strip types.
//
// The CC-session strip is the always-on horizontal row of per-session persona
// icons in the legacy `notifications.js` client (the `#cc-session-strip`
// surface). It is NET-NEW to the multiplexer — the existing FocusTrayRenderer
// is a separate, interim focus affordance. WP2 ports the strip as a dedicated
// SessionStripStore + SessionStripRenderer.
//
// `ManagerPersona` — the lineage badge data (WP9 / legacy F11). Stamped on the
// strip icon's top-left corner ("spawned by <manager>"). The renderer derives
// the displayed initial from `name` (one uppercase char), matching how the
// icon derives its own initial from the session persona name.
// ---------------------------------------------------------------------------

/**
 * The persona of the manager that spawned a session.
 *
 * It is shown as a badge on the session's strip icon.
 */
export interface ManagerPersona {
  name  : string;   // manager persona name (e.g., "Tiberius") — initial derived from this
  icon  : string;   // emoji or icon id
  color : string;   // hex color for the lineage badge background
}

// One CC-session strip icon's backing model. Keyed by `sender_id` in the
// store map. `voice_persona` is RETAINED after `voice_persona_released`
// (active flips false) so the icon stays visible-but-inactive, exactly like
// the legacy `senderPersonaMap`-membership inactivity model
// (`notifications.js:_isStripIconInactive`). `session_reaped` removes the
// record outright.
/**
 * One session icon in the session strip.
 *
 * `active` turns false when the persona is released, and the icon stays visible. A reaped session is removed.
 */
export interface StripSession {
  sender_id        : string;
  voice_persona    : VoicePersona;
  manager_persona? : ManagerPersona;
  assigned_at      : number;    // ms epoch — chronological anchor for icon ordering
  active           : boolean;   // false after voice_persona_released; hide-inactive filter targets !active
}

/**
 * The kinds of session-strip change.
 *
 * `hydrated` replaces the whole strip in one change and carries no sender id.
 * The other three name one sender.
 */
export type SessionStripChangeKind = "added" | "updated" | "removed" | "hydrated";

/**
 * Payload of `store_session_strip_changed`.
 *
 * `sender_id` is absent for a hydration.
 */
export interface StoreSessionStripChangedPayload {
  changeKind : SessionStripChangeKind;
  // Present for added/updated/removed; OMITTED for "hydrated" (WP9 cold-reload
  // bulk load emits a single change for a whole snapshot — the renderer
  // reconciles from store.list() rather than a single id).
  sender_id? : string;
}

// Phase 6c Node D Step D3 (per F-Arnold-D3 — sender-level signature, NOT
// entry-level): NotificationsListRenderer accepts an optional sort comparator
// at construction so consumers (boot.ts wires Phase 6c override here) can
// hoist conversation-mode-pinned senders above the activity-based default.
// Default behavior (no opts override): `(a, b) => b.last_active_ts -
// a.last_active_ts` — preserves Phase 5 sort order.
//
// Phase 6c override (injected at boot per Step D5):
//   `(a, b) => Number(b.conversation_mode_active) -
//              Number(a.conversation_mode_active)
//          || b.last_active_ts - a.last_active_ts`
//
// The signature is `(a, b) => number` exactly like `Array.prototype.sort`;
// callers don't need to know about entry-wrapping.
/**
 * A sort function over sender records, of the kind `Array.prototype.sort` takes.
 *
 * The list renderer defaults to most recently active first. Boot passes one that puts conversation-mode senders first.
 */
export type SenderSortComparator = ( a: SenderRecord, b: SenderRecord ) => number;

// ---------------------------------------------------------------------------
// Phase 4 — ActionRequiredItem (per design § ActionRequiredStore + Pass 1 F17
// `response_type` field). One actor per active prompt.
// ---------------------------------------------------------------------------

/**
 * The states of an action-required prompt.
 *
 * `submitting` is an awaited response in flight.
 * `failed` is a response the server rejected, which the user may retry.
 */
export type ActionRequiredState =
  | "pending"
  | "submitting"     // Phase 6b — non-optimistic respondAndAwait() in flight (per Pass 2 A1)
  | "responded"
  | "failed"         // Phase 6b — respondAndAwait() POST rejected; user may retry (per Pass 2 A1)
  | "expired"
  | "cancelled";

// P0 5ebd2aff step 2 — one question of a multiple_choice or open_ended_batch ask, read from
// `response_options.questions` by stores/responseQuestions.ts (the wire shape is documented there).
/** One choice of a multiple-choice question: its label and an optional description. */
export interface ActionRequiredOption {
  label        : string;
  description? : string;
}

/**
 * One question of a multiple-choice or batch prompt.
 *
 * `header` is the key its answer is sent under. `multiSelect` makes it checkboxes with a list answer.
 */
export interface ActionRequiredQuestion {
  question      : string;
  header        : string;                                // the key this question's answer is sent under
  multiSelect   : boolean;                               // wire `multi_select` → checkboxes, answer is string[]
  options       : ReadonlyArray<ActionRequiredOption>;   // empty for open_ended_batch
  defaultValue? : string;                                // open_ended_batch `default_value`, prefilled
}

// An answer, shaped as legacy sends it:
//   - string                  : yes_no and open_ended (submitResponse, notifications.js:24015)
//   - ActionRequiredAnswers   : multiple_choice and open_ended_batch — { answers: { <header>: value } },
//                               value a string[] when the question is multiSelect, else a string
//                               (notifications.js:23666, :23855, :23451)
// On the wire a string goes bare and the object goes as its JSON string (toWireResponseValue).
/**
 * The answers to a multiple-choice or batch prompt, keyed by question `header`.
 *
 * A value is a list when the question is multi-select, else a string.
 */
export interface ActionRequiredAnswers {
  answers : Readonly<Record<string, string | ReadonlyArray<string>>>;
}

/**
 * An answer to a prompt.
 *
 * It is a string for yes/no and open-ended prompts, or an answers object for the others.
 */
export type ActionRequiredResponse = string | ActionRequiredAnswers;

/** How one answer was given: a click on a listed option, typed text, a comment box, or voice. */
export type ActionRequiredInputRoute = "click" | "typed" | "comment" | "voice";

/** The route of a whole answer: one route, or one per question header. */
export type ActionRequiredRoute = ActionRequiredInputRoute | Readonly<Record<string, ActionRequiredInputRoute>>;

/**
 * One action-required prompt with its countdown.
 *
 * `expires_at` is null while the card waits in the queue. `paused_at` and `total_paused_ms` track the operator's pauses.
 * `step` holds the multiple-choice position.
 */
export interface ActionRequiredItem {
  id_hash       : string;
  prompt        : string;
  response_type : "yes_no" | "multiple_choice" | "open_ended" | "open_ended_batch";
  questions     : ReadonlyArray<ActionRequiredQuestion>;   // multiple_choice / open_ended_batch; [] otherwise
  default?      : string;
  // 360de81b — ms epoch, or null while the card waits in the queue: its countdown starts when it
  // reaches the active slot, as legacy's does (activateNextNotification, notifications.js:21467).
  expires_at    : number | null;
  timeout_seconds : number;          // the ask's full timeout; shown on a queued row
  // When the server's wait runs out: arrival + timeout_seconds, on the same clock as
  // `expires_at`. A queued card's countdown ends here, not a full timeout after it activates, as
  // legacy's does since 8830182ea (`serverDeadline`). Absent on a card saved by an older page.
  server_deadline? : number;
  state         : ActionRequiredState;
  response?     : ActionRequiredResponse;
  // Parity A-2 #2f — the operator's ⏸️. `paused_at` is the (server-offset) ms epoch the pause
  // began, or null/absent while the countdown runs; `total_paused_ms` accumulates every pause
  // (legacy `pausedAt` / `totalPausedDuration`), and each resume adds its span to `expires_at`.
  paused_at?       : number | null;
  total_paused_ms? : number;
  // Parity A-1c2 — the multiple_choice stepper's position, held by the store so it survives a
  // repaint AND a reload (legacy `currentQuestionIndex` / `collectedAnswers`). Absent = question 1.
  step?            : ActionRequiredStep;
  // Parity A-2 #2j — the asker's `display_qualifier_widget`: the yes_no comment row opens
  // expanded and its hint invites a comment (legacy notifications.js:23254-23257).
  display_qualifier_widget? : boolean;
  // Parity A-2 #2m — the card chrome legacy builds around the prompt
  // (notifications.js:23292-23330). Every one is absent-tolerant: the server omits
  // the field and the corresponding badge or block simply is not built.
  sender_id?       : string;          // → the [PROJECT] badge, via projectFromSenderId
  voice_persona?   : VoicePersona;    // → the persona badge in the timer-controls cluster
  abstract?        : string;          // → the inline abstract block AND the 📋 indicator
  prediction_hint? : PredictionHint;  // → the thumbs-vote hint under the controls
}

/** multiple_choice stepper position: the question on screen and every answer saved so far. */
export interface ActionRequiredStep {
  index   : number;
  answers : Readonly<Record<string, string | ReadonlyArray<string>>>;
}

/**
 * The kinds of prompt-store change.
 *
 * `tick` is the one-second countdown update. `responded-pending` and `failed` bracket an awaited response.
 * `paused` and `resumed` carry the remaining countdown in `countdownMs`.
 */
export type ActionRequiredChangeKind =
  | "added"
  | "tick"                  // countdown tick (1Hz UX update; UI repaints countdown)
  | "responded-pending"     // Phase 6b — respondAndAwait() POST in flight (per Pass 2 A1)
  | "responded"
  | "failed"                // Phase 6b — respondAndAwait() POST rejected (per Pass 2 A1)
  | "expired"
  | "cancelled"
  | "offline-frozen"
  | "offline-resumed"
  | "activated"             // 360de81b — the card reached the active slot; its countdown started
  | "removed"               // 360de81b — the card left the store (grace over, or queued and finished)
  | "paused"                // A-2 #2f — the operator paused the active card; countdownMs is the frozen remainder
  | "resumed"               // A-2 #2f — the operator resumed it; countdownMs is the remainder it resumes from
  | "context-forecast";     // Phase 6 — the card's Haiku forecast changed; the card repaints with the new text

/**
 * Payload of `store_action_required_changed`.
 *
 * `countdownMs` is the time left, set on tick, offline-frozen, paused and resumed. `response` and `error` ride the response and failure kinds.
 */
export interface StoreActionRequiredChangedPayload {
  changeKind   : ActionRequiredChangeKind;
  id_hash      : string;
  countdownMs? : number;                          // remaining ms; present on "tick", "offline-frozen", "paused", "resumed"
  response?    : ActionRequiredResponse;          // Phase 6b — present on "responded-pending" / "responded" (respondAndAwait path) / "failed"
  error?       : unknown;                         // Phase 6b — present on "failed"
}

// ---------------------------------------------------------------------------
// Phase 4 — Audio playback state (per design § AudioStore XState).
// ---------------------------------------------------------------------------

/**
 * The audio store's playback states.
 *
 * `decoding` begins when a chunk arrives and `playing` when it has decoded. `ended` follows the end of playback or a skip,
 * `idle` follows a stop, and `error` follows a failed decode.
 */
export type AudioPlaybackState = "idle" | "decoding" | "playing" | "paused" | "ended" | "error";

/**
 * Payload of `store_audio_state_change`.
 *
 * `reason` is set on a move to `error`, such as a decode failure or a blocked audio context.
 */
export interface StoreAudioStateChangePayload {
  state    : AudioPlaybackState;
  prev     : AudioPlaybackState;
  reason?  : string;     // e.g. "audiocontext-blocked" / "decode-failed" / "out-of-frames"
}

/**
 * Payload of `store_audio_chunk_decoded`.
 *
 * The decoded chunk's duration, sample rate and frame count.
 *
 * `firstInUtterance` is true for the first chunk of an utterance, where the time to first audio is stamped.
 */
export interface StoreAudioChunkDecodedPayload {
  // ms duration of the decoded chunk (informational; renderer may show it).
  durationMs : number;
  // sample rate the buffer was decoded at (24000 in production per D-A).
  sampleRate : number;
  // frame count in the decoded buffer.
  frameCount : number;
  /**
   * Parity B-1b — is this the FIRST decoded chunk of the current utterance? The
   * TTFA stamp is taken here, which is legacy's `isFirstChunk` branch
   * (notifications.js, the PCM schedule path).
   *
   * 🔴 IT IS NOT `burstLength() === 1`, AND THAT IS MEASURED, NOT ASSUMED.
   * `chunksInBurst` is reset by `skip()` and `stop()` ONLY — never by the natural
   * completion path (`maybeComplete`), so it ACCUMULATES across utterances. The
   * second utterance's first chunk therefore reads N+1, and a consumer keyed on
   * the counter would stamp TTFA for the first utterance of a page and silently
   * never again. AudioStore carries a dedicated per-utterance flag instead.
   */
  firstInUtterance : boolean;
}

// ---------------------------------------------------------------------------
// F0 (00b) — Notification-level TTS queue (TtsQueueStore).
//
// The notification-item TTS queue is distinct from AudioStore's PCM-chunk
// burst counter (`burstLength()`): this models the NOTIFICATIONS waiting to be
// spoken (one item per notification), not the raw audio frames of a single
// utterance. Ported from the legacy client-side `ttsQueue` item shape
// (`notifications.js:308` — `{id, type, notification, ttsText, addedAt}`) +
// the active-item field `this.activeTTSItem` (`:309`), which maps 1:1 to
// `TtsQueueStore.current()`.
// ---------------------------------------------------------------------------

// One queued TTS notification item. `id_hash` is the canonical key — it equals
// `Notification.id_hash` (the field Plan 01 B4 gates the active bubble on, and
// the value `current()` returns). The remaining fields are optional carry-
// through context for the renderer + the Phase-6 playback engine; F0's queue
// logic keys ONLY on `id_hash`.
/** The two TTS doors. Mirrors `AudioStore`'s own union (stores/AudioStore.ts). */
export type TtsMode = "instant" | "reliable";

/**
 * One notification waiting to be spoken, keyed by `id_hash`.
 *
 * `voice_id` and `tts_mode` apply to this utterance only. `user_initiated` marks a button press, which the 0 percent slider does not silence.
 */
export interface TtsQueueItem {
  id_hash       : string;
  notification ?: Notification;   // the source notification (renderer context)
  ttsText      ?: string;         // the text submitted to /ws/audio (legacy `ttsText`)
  addedAt      ?: number;         // ms epoch the item was enqueued (legacy `addedAt`)
  // 70cbff3e (A1 producer-seam, Tiberius 2026-07-02): whether the source
  // notification is action-required. TtsQueueStore reads it on store_audio_ended
  // to decide focus-mode ENTER (active AR item finished speaking → hold the roll).
  // Legacy keys on the item's OWN type (`justCompletedItem.type==='action-required'`,
  // notifications.js:17178), so the flag rides the item, not a store cross-ref.
  // Optional + absent → false (a fire-and-forget item never enters focus).
  action_required ?: boolean;
  // 766bb609 (producer-seam, Tiberius GO 2026-07-03): the source notification's
  // per-session persona voice_id (from voice_persona). wireTtsPlayback adds it to
  // the /api/get-speech-elevenlabs POST body so each CC session speaks in its own
  // voice. Optional + absent → omitted from the body = server default voice (Sam),
  // legacy's null-voice_id case (notifications.js:4262-4293) — unchanged.
  voice_id ?: string;
  // Parity B-7 (María 🌸's review of cfe8a348): the mode THIS utterance must be
  // spoken in, overriding the page-wide select for this item only.
  //
  // 🔴 WITHOUT IT, "Test Reliable TTS" SPEAKS IN WHATEVER THE SELECT SAYS.
  // Legacy's `testTTS( mode )` passes the mode down to `playTTS( text, mode )`,
  // which branches on the ARGUMENT and never consults `#tts-mode` — so its two
  // test buttons genuinely test their two doors. The multiplexer routes every
  // utterance through one wire that read only the page-wide mode, so pressing
  // Test Reliable on a default page posted to the INSTANT door and reported
  // success. The button tested the wrong thing, convincingly.
  //
  // Absent → the page-wide mode, which is every other caller. Same shape and
  // same reason as `voice_id` above: a per-utterance fact rides the item rather
  // than becoming a second place the door is chosen.
  tts_mode ?: TtsMode;
  // Row aa13fdd7 (Rick's ruling on af01bd4b, 2026-09-26: "the only thing that is
  // an issue is that playback occurs when it is NOT enabled"): this utterance was
  // asked for by a BUTTON PRESS, so the 0% slider does not silence it.
  //
  // 🔴 THE FLAG MARKS THE CALLER, NOT THE TEXT. TtsQueueStore.enqueue drops every
  // item when the live fraction is 0, which is what the slider's own label
  // promises ("0% = silent", notifications.html:491). Automatic speech — a
  // notification arrival, a job-completion answer — is exactly what that silences.
  // The Direct TTS pane's Speak Now / Test Instant / Test Reliable are not
  // automatic: the user pressed a key asking to hear something, and legacy honours
  // that too, because its gate lives in addToTTSQueue and its test buttons call
  // playTTS directly (notifications.js:4259, :4288) and never pass through it.
  //
  // Absent → false → gated. A NEW automatic speech path therefore arrives silent
  // at 0% without having to remember this flag, and only an explicit opt-out can
  // make it speak. Same shape as voice_id / tts_mode above: a per-utterance fact
  // rides the item rather than becoming a second place the rule is decided.
  user_initiated ?: boolean;
}

// store_tts_queue_changed payload (F0-c). Emitted by TtsQueueStore on every
// queue mutation. `activeNotificationId` is the id_hash of the notification
// whose TTS is currently being spoken (the F0-a active id) — null when nothing
// plays, never a stale id. `pending` is the FIFO tail of items waiting to be
// spoken (does NOT include the active head). Plan 01 B4 gates exactly one
// bubble on `activeNotificationId`; Plan 03 renders `pending`.
/**
 * Payload of `store_tts_queue_changed`.
 *
 * `activeNotificationId` is the one being spoken, or null. `pending` lists the items waiting behind it.
 */
export interface StoreTtsQueueChangedPayload {
  activeNotificationId : string | null;
  pending              : ReadonlyArray<TtsQueueItem>;
}

// store_tts_slot_released payload (Parity A-2 #3e). `releasedId` is the id_hash
// of the item that just left the TTS slot. The store has already applied the
// change when this fires, so isPlaying() / current() read the state AFTER it.
/**
 * Payload of `store_tts_slot_released`.
 *
 * The `id_hash` of the item that just left the TTS slot.
 */
export interface StoreTtsSlotReleasedPayload {
  releasedId : string;
}

// tts_request_failed payload (row 0b384107). `idHash` is the item whose speech
// request failed; the queue ignores it unless that item still holds the slot.
/**
 * Payload of `tts_request_failed`.
 *
 * It names the item whose speech request failed. The queue acts only if that item still holds the slot.
 */
export interface TtsRequestFailedPayload {
  idHash : string;
}

// tts_request_started payload (row 26bfde78). `idHash` is the item whose speech
// was just requested. AudioStore does not read it: the watchdog is per-utterance
// and TTS is strictly serial.
//
// `utteranceId` is the id this request sent to the server as
// `utterance_id`. The server echoes it on the stream's status, complete and error
// frames, and AudioStore drops a complete or error frame that names another one.
// It is unique per request, not per item: the same item can be requested twice.
// Optional so an emitter that sends no id keeps the behaviour from before.
/**
 * Payload of `tts_request_started`.
 *
 * `utteranceId` is the id sent as `utterance_id`. The server echoes it on its status, complete and error frames.
 */
export interface TtsRequestStartedPayload {
  idHash       : string;
  utteranceId? : string;
}

// What AudioStore reads off an audio_streaming_complete or tts_error frame.
// Absent when the request carried no id, or the server predates the echo.
/**
 * What the audio store reads from a completion or error frame.
 *
 * The echoed `utterance_id`, absent if none was sent.
 */
export interface UtteranceFramePayload {
  utterance_id? : unknown;
}

// tts_job_request payload (parity B-1). The server frame minus `type`/`timestamp`,
// as QueueTransport reconstructs it. Every field is optional because the frame is
// built by several producers; `text` is the completion text legacy reads at
// notifications.js:4035, and its absence is the "No text provided" case there.
/**
 * Payload of `tts_job_request`: the server frame without `type` and `timestamp`.
 *
 * Every field is optional because several producers build the frame. `text` is the completion text to speak.
 */
export interface TtsJobRequestPayload {
  text?       : string;
  id?         : string;
  job_id?     : string;
  sender_id?  : string;
  [k: string] : unknown;
}

// store_qa_changed payload (parity B-1). Carries nothing: the pane reads the store.
/** Payload of `store_qa_changed`, which carries nothing. The pane reads the store. */
export type StoreQaChangedPayload = Record<string, never>;

// store_tts_mode_changed payload (parity B-1, §6a ruling 3).
/** Payload of `store_tts_mode_changed`: the speech door now selected, instant or reliable. */
export interface StoreTtsModeChangedPayload {
  mode : "instant" | "reliable";
}

// store_submit_jobs_changed payload (parity B-2). Carries nothing: the pane reads
// the store, as the Q&A pane does.
/** Payload of `store_submit_jobs_changed`, which carries nothing. The pane reads the store. */
export type StoreSubmitJobsChangedPayload = Record<string, never>;

/** A finished podcast to play: the notification id, its Play Here URL and the title to show. */
export interface StorePodcastAutoplayIntentPayload {
  id_hash  : string;
  embedUrl : string;
  title    : string;
}

// store_notification_tts_intent payload (F0-d producer seam). Emitted by
// NotificationStore on every SPOKEN new-arrival (high/urgent). `id_hash` is the
// canonical notification key (equals Notification.id_hash / TtsQueueItem.id_hash
// — what the boot wire enqueues and TtsQueueStore.current() returns). `ttsText`
// is the already-derived text to speak (contextualized unless tts_raw). `priority`
// is carried through for the renderer/consumer (never re-gated downstream — the
// gate lives ONLY at the emit site). See the LupinEventType member comment for the
// full ratified SPEC + legacy line citations.
/**
 * Payload of `store_notification_tts_intent`, emitted for each spoken new arrival.
 *
 * `ttsText` is the text to speak. Only high and urgent notifications reach it. `voice_id` is the sender's persona voice, if any.
 */
export interface StoreNotificationTtsIntentPayload {
  id_hash  : string;
  ttsText  : string;
  priority : string;
  // 70cbff3e (A1 producer-seam): the normalized action-required flag, carried
  // through so wireTtsIntent can stamp it onto the enqueued TtsQueueItem. Gated
  // the same as the emit (high/urgent only), but action_required is orthogonal to
  // priority — an action-required prompt may be high/urgent OR not.
  action_required : boolean;
  // 766bb609 (producer-seam): the source notification's persona voice_id (from
  // voice_persona.voice_id), carried through so wireTtsIntent can stamp it onto
  // the enqueued TtsQueueItem. Optional — a notification without a voice_persona
  // omits it (→ server default voice downstream).
  voice_id ?: string;
}

// store_audio_ended payload (F0-f / 00c seam). 00c's Phase-6 playback engine
// emits this signal-OUT-only on natural utterance completion; F0's TtsQueueStore
// subscribes and self-advances. It is a SIGNAL — F0 reads NO fields from it
// (it just calls advance()), so the payload is a minimal marker. `reason` is an
// optional free-text emit-side annotation 00c may set; F0 ignores it.
/**
 * Payload of `store_audio_ended`, the signal that an utterance finished.
 *
 * The TTS queue advances on it and reads no fields. `reason` is an optional note.
 */
export interface StoreAudioEndedPayload {
  reason ?: string;
}

// ---------------------------------------------------------------------------
// Phase 4 — boot.ts boot_complete payload (D-C ratification 2026-05-04 PM).
//
// Emitted once at end of bootMultiplexer() with the resolved binary handler
// identity. AC9's Playwright check subscribes via `page.on("console", ...)`
// and asserts `payload.handlers.audioBinary === "audioStoreBinaryHandler"`
// (NOT the Phase 3 default-debug-logger name).
//
// `Function.name` source — the AudioStore exposes `binaryHandler` as a
// readonly bound function whose underlying definition is named
// `audioStoreBinaryHandler` per the design doc § AudioStore implementation
// snippet.
// ---------------------------------------------------------------------------

/**
 * Payload of `boot_complete`, emitted once at the end of boot.
 *
 * `handlers` names the audio binary handler and gives "mounted" for each renderer that was mounted.
 */
export interface BootCompletePayload {
  handlers : {
    audioBinary            : string;   // Function.name of the bound binary handler
    // Phase 5 RE-16 + F22 extension (2026-05-05): literal string "mounted"
    // emitted after `renderer.mount(mountEl)` completes. NOT a function-name
    // introspection — fixed contract surface for AC9's Playwright check
    // (`payload.handlers.notificationsRenderer === "mounted"`). Optional so
    // intermediate boot states (mount throws, future no-renderer surfaces)
    // remain typed correctly; production wiring populates it unconditionally.
    notificationsRenderer? : string;
    // Phase 6a F11+F12 extension (2026-05-06): literal string "mounted" emitted
    // after `jobsRenderer.mount(mountEl)` completes. Optional in TS interface
    // (forward/backward-compat per F12); runtime-unconditional in current
    // boot.ts (per F11) — if mount throws, `boot_complete` is never emitted.
    jobsRenderer?          : string;
    // Phase 6b F11+F12 extension (2026-05-12): literal string "mounted" emitted
    // after each new renderer's `mount(root)` completes. Optional per F12 +
    // runtime-unconditional per F11 — boot.ts populates both unconditionally
    // once the renderer mounts land in the boot sequence (Pass 2 A7/A8 order:
    // notifications → jobs → actionRequired → ttsChrome, transports LAST).
    // AC9 grep guard asserts the canonical 4-line console-mount order.
    actionRequiredRenderer? : string;
    ttsChromeRenderer?      : string;
    // Phase 6c Node D Step D5 (2026-05-19): literal string "mounted" emitted
    // after `conversationModePinRenderer.mount(root)` completes. Optional per
    // the Phase 6a F12 forward/backward-compat pattern + runtime-unconditional
    // per Phase 6a F11 — boot.ts populates unconditionally once Node D's
    // renderer mount lands in the boot sequence. AC-D11 boot handshake smoke
    // asserts the canonical 5-line console-mount order (with this 5th line
    // appended after ttsChromeRenderer).
    conversationModePinRenderer? : string;
    // The two accordion panes (2026-09-06, Clayton 😎's F3).
    //
    // ⚠️ THIS TYPE IS A THIRD HAND-LIST OF THE SAME POPULATION, and it is the
    // one nothing in the test tier watches — the guard added for F3 sweeps
    // boot.ts's construction calls against the PAYLOAD LITERAL, and both went
    // green while this interface still omitted these two. `tsc` caught it,
    // which is luck of the type system rather than a check somebody designed.
    // Adding a renderer means editing THREE places, and only two of them redden.
    holdingAreaRenderer?         : string;
    epicBoardRenderer?           : string;
    backgroundJobsRenderer?      : string;
    // Row 470b7509 — Finished Tasks, and it walked into the trap the comment
    // above predicts: the mount + the payload literal were both edited, both
    // guards stayed green, and `tsc` is what named this file. That is still
    // luck of the type system rather than a check, so this row also adds one —
    // `the_boot_payload_type_names_every_renderer.test.ts` sweeps THIS
    // interface against the payload literal, in both directions.
    finishedTasksRenderer?       : string;
    /** Parity B-4 — the Time Saved dashboard. No store and no poll. */
    timeSavedRenderer?           : string;
    /** Parity B-5 / B-5L — System Status, with the ungated Config reload. */
    systemStatusRenderer?        : string;
    /** Parity B-7 — Direct TTS Test; a cache hit plays without touching the server. */
    directTtsRenderer?           : string;
    // Parity B-1 — the Q&A Interface pane, the first of B-0's seven slots to be
    // filled. Five edits, and this is the one only a test watches:
    // `the_boot_payload_type_names_every_renderer.test.ts`.
    qaPaneRenderer?              : string;
    // Parity B-2 — the Submit Agentic Jobs pane, B-0's second slot filled.
    submitJobsPaneRenderer?      : string;
    /** Parity B-6 — the Debug Information panel; mounting it registers the debugSink. */
    debugPanelRenderer?          : string;
    // Phase 6c Node A Step A5 (2026-05-19): literal string "mounted" emitted
    // after `personaModalRenderer.mount(root)` completes. Seventh line in
    // the canonical boot handshake (...conversationModePin → focusTray →
    // personaModal); AC-A11 boot handshake smoke asserts this position.
    personaModalRenderer?        : string;
    // Phase 6c Node C Step C5 (2026-05-19): literal string "mounted" emitted
    // after `senderCardRecorderRenderer.mount(root)` completes. Eighth line
    // in the canonical boot handshake; AC-C11 boot handshake smoke asserts
    // this position.
    senderCardRecorderRenderer?  : string;
    // WP2 (parity bridge, 2026-06-10): literal string "mounted" emitted after
    // `sessionStripRenderer.mount(root)` completes. Appended at the NEW-LANE
    // MOUNT SLOT (after the Phase 5/6 mounts), so it follows
    // senderCardRecorderRenderer in the console handshake order.
    sessionStripRenderer?        : string;
    // WP4 (Lane C, 2026-06-10): literal "mounted" emitted after
    // `readingPaneRenderer.mount(.content-shell)` completes — appended at the
    // NEW-LANE MOUNT SLOT (after the Phase 5/6 mounts, before transports start).
    readingPaneRenderer?         : string;
    // Row 27760534 — the live CC console, mounted on #session-transcript-mount inside
    // the reading pane.
    sessionTranscriptRenderer?   : string;
    // Lane D (WP3, 2026-06-10): literal "mounted" emitted after the commons
    // activity renderer mounts at the NEW-LANE MOUNT SLOT. Optional per the
    // Phase 6a forward/backward-compat pattern.
    commonsActivityRenderer?     : string;
    // Lane E full-parity quartet (2026-06-10): literal "mounted" per renderer,
    // appended at the NEW-LANE MOUNT SLOT after the Phase 6c mounts. Optional
    // (Phase 6a F12 forward/backward-compat) + runtime-unconditional (F11).
    ttsPreviewSliderRenderer?    : string;
    missedBadgeRenderer?         : string;
    listenerErrorRenderer?       : string;
    fleetStatusRenderer?         : string;
    // Step 4 (store-canonical task mgmt, 2026-06-16): literal "mounted" emitted
    // after the task-list card mounts. Optional per the same forward/backward-
    // compat pattern + runtime-unconditional in boot.ts.
    taskListRenderer?            : string;
    // Section-toolbar + accordion-collapse parity (2026-06-23): literal
    // "mounted" emitted after the section-toolbar mounts at the NEW-LANE MOUNT
    // SLOT. Optional per the forward/backward-compat pattern.
    sectionToolbarRenderer?     : string;
    // Lane L4 (v0.1.9): literal "mounted" emitted after the top nav / logout
    // bar mounts at the NEW-LANE MOUNT SLOT. Optional per the same
    // forward/backward-compat pattern.
    navBarRenderer?             : string;
    // Row 4f320c27 M1: literal "mounted" emitted after the broadcast ack tally is
    // mounted. ⚠️ Boot CONSTRUCTS this one and BroadcastCardRenderer MOUNTS it, onto
    // the panel inside the card — so it is not at a mount slot of its own. It is named
    // here anyway: the contract is "every renderer boot reaches", and a renderer that
    // is mounted by a delegate is exactly the kind that goes missing from a hand list.
    // It was: this key was absent on 5b569053 and BOTH boot guards caught it.
    broadcastAckTallyRenderer?  : string;
    // Parity row B-3: literal "mounted" emitted after the Queue Filter Settings
    // pane mounts at its pre-allocated slot (B-0). Optional per the same
    // forward/backward-compat pattern.
    filterSettingsRenderer?     : string;
  };
}

// ---------------------------------------------------------------------------
// Phase 6a — hydration_failed payload (per design doc 08 § JobsPaneRenderer
// hydration error path; emitted by JobsPaneRenderer when hydrateHistory(api)
// rejects).
// ---------------------------------------------------------------------------

/** Payload of `hydration_failed`: which renderer's history load was rejected, and the error. */
export interface HydrationFailedPayload {
  /** Discriminator: which renderer's hydrate path rejected (e.g. "jobs"). */
  source : string;
  /** The Error that caused the rejection. */
  error  : Error;
}

// ---------------------------------------------------------------------------
// WP4 — Master-Detail Reading Pane (multiplexer parity, 2026-06-10).
//
// Ports the legacy `notifications.js` master-detail two-pane layout into the
// multiplexer's store/renderer split. ReadingPaneStore owns the pure logical
// state (layout mode, history stack, split ratio, action-required-in-pane
// flag); ReadingPaneRenderer owns all DOM (iframe embedding, scroll-anchor
// preservation, splitter drag, toolbar centering). Legacy source of truth:
// `notifications.js:10889-11496` + state init `:181-205`, `:295-300`.
// ---------------------------------------------------------------------------

/** Horizontal = master-detail two-pane; vertical = legacy single column. */
export type LayoutMode = "vertical" | "horizontal";

/**
 * A single Reading-Pane history entry.
 *   - "abstract" → `payload` is markdown text (rendered via renderMarkdown)
 *   - "doc"      → `payload` is a `/app/docs?path=…` href (embedded in iframe)
 */
export interface ContentPaneEntry {
  type    : "abstract" | "doc";
  payload : string;
  title   : string;
}

/**
 * The kinds of reading-pane change.
 *
 * `ar-enter` and `ar-exit` lift the action-required widget into the pane and put it back.
 * `console-opened` and `console-closed` switch the pane between a seat's live console and the reading stack.
 */
export type ReadingPaneChangeKind =
  | "opened"        // open(): pushed a new entry; pane now shows it
  | "closed"        // close(): history cleared, pane hidden
  | "back"          // back(): popped one entry, pane shows the prior one
  | "layout-mode"   // toggleLayoutMode(): vertical ⇄ horizontal
  | "ratio"         // setSplitRatio(): divider moved
  | "ar-enter"      // enterActionRequiredPane(): AR widget lifted into pane @50/50
  | "ar-exit"       // exitActionRequiredPane(): AR widget restored to home
  | "console-opened"  // showConsole(): the pane now shows a seat's live console (row 27760534)
  | "console-closed"; // showReading(): back to the reading stack, untouched

/**
 * What the reading pane is SHOWING — an axis independent of `LayoutMode`, which is an
 * orientation (plan §4, design (b)). The console is not a third `ContentPaneEntry` type: it is
 * a subscription with a lifetime, never on the history stack, and never persisted.
 */
export type PaneContent = "reading" | "console";

/**
 * Payload of `store_reading_pane_changed`.
 *
 * It names the kind of change only, and carries no pane state.
 */
export interface StoreReadingPaneChangedPayload {
  changeKind : ReadingPaneChangeKind;
}

// ---------------------------------------------------------------------------
// Section-toolbar + accordion-collapse parity (2026-06-23, Rachel 🕊️ / Mr.
// Radio lane). ViewStateStore owns two persisted maps (section visibility +
// accordion collapse). It emits `store_view_state_changed` ONLY for the
// cross-renderer bulk intent — collapse-all / expand-all driven from the
// section-toolbar, applied by NotificationsListRenderer to every accordion.
// Per-section + per-accordion toggles persist silently (owning renderer
// applies DOM directly), so the only `changeKind`s are the two bulk ones.
// ---------------------------------------------------------------------------

/**
 * The two bulk intents of the view-state store.
 *
 * Only the section toolbar's collapse-all and expand-all raise them.
 * A single accordion or section toggle is saved without an event.
 */
export type ViewStateChangeKind =
  | "collapse-all"   // requestBulkAccordionCollapse(true): collapse every accordion
  | "expand-all";    // requestBulkAccordionCollapse(false): expand every accordion

/** Payload of `store_view_state_changed`: whether all accordions are to collapse or expand. */
export interface StoreViewStateChangedPayload {
  changeKind : ViewStateChangeKind;
}

// ---------------------------------------------------------------------------
// Lane D — Commons "Recent Activity" panel (WP3, 2026-06-10).
//
// One projected commons entry. The shape is byte-identical between the REST
// aggregator (`execute_broadcast_history` → `_project_history_entry`,
// `src/cosa/rest/routers/commons.py:600`) and the live WS push
// (`_dispatch_activity_event`, `src/cosa/rest/commons_activity_watcher.py:313`),
// so one interface covers both the initial load and the live-prepend path.
//
// `ts` is an ISO-8601 string (UTC) as emitted server-side; the renderer
// formats it to local HH:MM. All persona fields are nullable because reserved
// topics / system rows may omit them.
// ---------------------------------------------------------------------------

/**
 * One commons entry.
 *
 * The shape is the same from the REST history call and the live WebSocket push. `ts` is an ISO string. The persona fields can be null for reserved topics and system rows.
 */
export interface CommonsActivityEntry {
  ts                ?: string | null;   // ISO-8601 (UTC); may be absent on malformed rows
  topic              : string;
  topic_kind         : "reserved" | "free-form";
  sender_session_id ?: string | null;
  persona_name      ?: string | null;
  persona_icon      ?: string | null;
  persona_color     ?: string | null;
  body              ?: string | null;
  metadata          ?: Record<string, unknown>;
}

// Time-window selector for the panel. "today" resolves client-side to
// hours-since-local-midnight; "all" applies no cutoff; numeric strings ("1",
// "6", "24", …) are passed through as an `hours` query param. Mirrors the
// legacy dropdown semantics (`notifications.js:10685-10697`).
/** The panel's time window: `today`, `all`, or a number of hours as a string. */
export type CommonsActivityWindow = string;

// 3-axis filter (per `2026.05.21-recent-activity-filter-and-focus-bar-...md`).
// Each axis at its default contributes no constraint.
/** Whether to show entries the persona sent or received, or null for both. */
export type CommonsActivityDirection = "sender" | "recipient" | null;
/**
 * The entry kinds the panel can show.
 *
 * `heartbeats` keeps heartbeat entries. `personas` keeps direct messages that are not heartbeats.
 * `broadcasts` keeps the broadcasts and broadcast-acks topics.
 */
export type CommonsActivityKind = "all" | "heartbeats" | "personas" | "broadcasts";

/**
 * The panel's three filter axes.
 *
 * An axis left at its default adds no constraint.
 */
export interface CommonsActivityFilter {
  direction : CommonsActivityDirection;
  kind      : CommonsActivityKind;
  persona   : string | null;   // lowercased persona name; null = "any"
}

/**
 * The kinds of commons-store change.
 *
 * They are a full reload, a live entry added at the head, and a filter change.
 */
export type CommonsChangeKind =
  | "hydrated"      // full reload from REST (window change / refresh / initial)
  | "prepended"     // single live WS entry added to the head
  | "filter-changed"; // filter axis mutated — re-render from cache, no fetch

/**
 * Payload of `store_commons_changed`.
 *
 * `matchesFilter` is set on a prepended entry: true when it passes the active filter.
 */
export interface StoreCommonsChangedPayload {
  changeKind : CommonsChangeKind;
  // Present on "prepended" — true when the live entry passes the active filter
  // (so the renderer can prepend a single row instead of a full re-render).
  matchesFilter? : boolean;
}

// ---------------------------------------------------------------------------
// Lane E full-parity sprint (2026-06-10) — quartet store payloads.
// ---------------------------------------------------------------------------

// WP15 (F7) — MissedStore. Surfaces the "N missed while away" count from
// auth_success.undelivered_count and the Reset (soft-dismiss) round-trip.
/**
 * Payload of `store_missed_changed`.
 *
 * The count of notifications missed while away. Zero hides the badge.
 */
export interface StoreMissedChangedPayload {
  count : number;   // non-negative integer; 0 hides the badge + Reset button
}

// WP14 (F8) — PredictionVoteStore. Thumbs up/down training signal on a
// prediction hint (up = reinforce, down = steer away). Emitted after a vote
// is recorded server-side so the controls highlight the cast direction.
/** The direction of a vote on a prediction hint: up to reinforce it, down to steer away. */
export type PredictionVoteDir = "up" | "down";

/**
 * Payload of `store_prediction_vote_changed`.
 *
 * The store emits it after a vote is recorded, and the notifications list renderer re-renders from it.
 */
export interface StorePredictionVoteChangedPayload {
  notificationId : string;
  vote           : PredictionVoteDir;
}

// WP12 (F12) — FleetStatusStore. Emitted when a poll resolves or the
// live-only/offline view toggle flips. `stampUpdated` distinguishes a real
// fetch (re-stamp the "updated HH:MM:SS" label) from a pure view re-render
// (the toggle — must NOT claim fresh data).
/**
 * Payload of `store_fleet_status_changed`.
 *
 * `stampUpdated` is true when a fetch resolved, and false for a view-only toggle.
 */
export interface StoreFleetStatusChangedPayload {
  stampUpdated : boolean;
}

// Parity A-2 #8 — the Holding Area's flow-ratio gate. No fields: every subscriber
// reads the store, because the readout and the controls need different parts of it.
/** Payload of `store_flow_ratio_changed`, which carries nothing. Subscribers read the store. */
export type StoreFlowRatioChangedPayload = Record<string, never>;

// Parity A-2 #5 — the fleet-size-cap dial. `saving` is true while a PUT is in
// flight, so a subscriber can tell the disable from the repaint without asking.
/**
 * Payload of `store_fleet_size_cap_changed`.
 *
 * `saving` is true while the save request is in flight.
 */
export interface StoreFleetSizeCapChangedPayload {
  saving : boolean;
}

// Step 4 (task-list card) — TaskListStore. Emitted when a `/api/tasks` poll
// resolves (success / unreachable / 401). `stampUpdated` re-stamps the
// "updated HH:MM:SS" label; always true here (this store has no view-only
// toggle), but the field mirrors the fleet-status payload shape for symmetry.
/** Payload of `store_task_list_changed`: `stampUpdated` is true when a poll resolved. */
export interface StoreTaskListChangedPayload {
  stampUpdated : boolean;
}

/** Row 87812328 — emitted by HoldingAreaStore on a resolved poll. */
export interface StoreHoldingAreaChangedPayload {
  stampUpdated : boolean;
}

/**
 * Row c9fafb9d — emitted by TaskRequestStore on a resolved badge poll.
 * `known` is false when the read failed, so a badge can tell "none" from "unknown".
 */
export interface StoreRequestBadgesChangedPayload {
  known : boolean;
}

/**
 * Row 470b7509 — emitted by FinishedTasksStore on a resolved poll.
 *
 * `stampUpdated` mirrors the fleet-status shape. It is always true here: a
 * pill toggle repaints from data already in hand WITHOUT going through the
 * store, so no view-only re-render reaches this event and none may ever claim
 * fresh data.
 */
export interface StoreFinishedTasksChangedPayload {
  stampUpdated : boolean;
}
