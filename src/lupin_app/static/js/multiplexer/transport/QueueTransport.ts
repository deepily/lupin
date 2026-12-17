/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// Multiplexer Phase 3 — QueueTransport (and BaseTransportImpl).
// QueueTransport wraps a WSChannel for /ws/queue/{sessionId}. The
// `BaseTransportImpl` abstract class holds the shared orchestration
// (CSM wiring, auth handshake, lifecycle forwarding, backoff timer) so
// AudioTransport can extend it without copy-paste.
//
// Per design Pass 1 finding #11: each transport owns its own
// ConnectionStateMachine — a disconnect on one socket does NOT reset the
// others' backoff. Per Pass 1 finding #15 (REVISED — flat-frame fix): the live
// server sends FLAT frames `{type, timestamp, ...data}` (NOT a nested `data`
// key), so emissions map as `{type: env.type, payload: <env minus type+timestamp>,
// source, ts}`. See onMessage + types.ts ServerFrameEnvelope.
//
// The wrapper does NOT own DOM lifecycle (Claude analysis §2.2); boot.ts
// emits page_hidden / page_visible / network_online / network_offline on
// EventBus and the wrapper forwards them to the CSM.

import type { AuthManager } from "../auth/AuthManager";
import type { EventBus } from "../shared/EventBus";
import type {
  ConnectionState,
  LupinEventType,
  TransportReadyPayload,
} from "../shared/types";

import {
  backoffDelayMs,
  createConnectionStateMachine,
  type ConnectionStateMachine,
} from "./ConnectionStateMachine";
import { createWSChannel, type WSChannel } from "./ws-channel";

const DEFAULT_MAX_ATTEMPTS = 20;

// Permanent-auth WebSocket close codes (parity with legacy ws-channel.js
// PERMANENT_CLOSE_CODES, frozen in the WS reconnect-circuit-breaker design
// Q11). A close with one of these is a terminal auth rejection — the CSM goes
// straight to `failed` carrying the code, instead of consuming reconnect
// budget. The consumer routes 4001 → token-refresh, 4002 → session-displaced,
// 4003 → permission-denied.
const PERMANENT_CLOSE_CODES = new Set<number>([ 4001, 4002, 4003 ]);

// Another user holds this session id (row 9c47e766). The token is good, so the next attempt uses a
// new id. It keeps the ordinary backoff and budget, so a server that refuses every id ends in `failed`.
const SESSION_IN_USE_CLOSE_CODE = 4005;

// Auth-handshake watchdog (parity with legacy ws-channel.js HANDSHAKE_TIMEOUT_MS;
// audit 391781cd). After the reconnect-parity fix the CSM advances to `connected`
// ONLY on auth_success, so a server that completes the WS handshake (TCP open) but
// then never returns auth_success and never closes would park the CSM in
// `connecting` forever — no socket_close / backoff / failed / reconnect. This bound
// force-closes a still-unauthenticated socket so the hung handshake composes with
// the reconnect budget (→ socket_close → backoff → eventually max_attempts → failed).
const HANDSHAKE_TIMEOUT_MS = 10000;

/**
 * A WebSocket transport the stores talk to.
 *
 * `start( sessionId )` opens the socket and runs the auth handshake. `send` posts an envelope.
 * `state` is the connection state.
 */
export interface Transport {
  start(sessionId: string): void;
  stop(): void;
  /** Leave `failed` and open a fresh socket. A no-op in any other state. */
  restart(): void;
  send(envelope: unknown): void;
  readonly state: ConnectionState;
}

/**
 * What a transport is built from.
 *
 * It needs the auth manager, the bus and the base URL. `WebSocketCtor`, `graceMs` and `maxAttempts` are optional.
 * `replaceSessionId` returns the id to use once the server says another user holds the current one.
 */
export interface BaseTransportOptions {
  authManager   : AuthManager;
  bus           : EventBus;
  baseUrl       : string;
  WebSocketCtor?: typeof WebSocket;
  graceMs?      : number;
  maxAttempts?  : number;
  replaceSessionId? : () => string;
}

interface AuthRequestEnvelope {
  type              : "auth_request";
  token             : string;
  session_id        : string;
  subscribed_events : ReadonlyArray<string>;
}

/**
 * Shared orchestration for transport wrappers that perform an auth_request →
 * auth_success handshake against a per-session WebSocket endpoint. Concrete
 * subclasses provide:
 *   - transportName        — used as EventBus `source` for the wrapper's own
 *                            emissions (transport_ready) and as `payload.transport`
 *                            on CSM emissions
 *   - endpointPath         — e.g. "/ws/queue" (URL form: `{base}{endpointPath}/{sessionId}`)
 *   - subscribedEvents     — list passed in auth_request for server-side filtering
 *   - onBinaryMessage      — optional Blob/ArrayBuffer routing (AudioTransport)
 *
 * The ConnectionStateMachine is created lazily on first start() so subclass
 * field initialization (transportName) is observable when constructing it.
 */
export abstract class BaseTransportImpl implements Transport {
  protected readonly authManager  : AuthManager;
  protected readonly bus          : EventBus;
  protected readonly baseUrl      : string;
  protected readonly WSCtor?      : typeof WebSocket;
  protected readonly maxAttempts  : number;
  protected readonly graceMs?     : number;
  protected readonly replaceSessionId? : () => string;

  protected abstract readonly transportName    : string;
  protected abstract readonly endpointPath     : string;
  protected abstract readonly subscribedEvents : ReadonlyArray<string>;

  protected csm             : ConnectionStateMachine | null = null;
  protected sessionId       : string | null = null;
  protected wsChannel       : WSChannel | null = null;
  protected backoffTimer    : ReturnType<typeof setTimeout> | null = null;
  protected handshakeTimer  : ReturnType<typeof setTimeout> | null = null;
  protected authReady       : boolean = false;
  // True on a transport whose server leaves the socket open after `auth_error` (the audio one).
  // The queue server closes it with 4001 instead, which onSocketClose handles.
  protected readonly signsInAgain  : boolean = false;
  protected signInRetried   : boolean = false;
  protected lifecycleUnsubs : Array<() => void> = [];
  protected csmUnsub        : (() => void) | null = null;
  protected stopped         : boolean = false;

  /**
   * Stores the auth manager, event bus, WebSocket constructor and retry limits.
   *
   * Strips any trailing slash from the base URL.
   */
  constructor(opts: BaseTransportOptions) {
    this.authManager = opts.authManager;
    this.bus         = opts.bus;
    this.baseUrl     = stripTrailingSlash(opts.baseUrl);
    this.WSCtor      = opts.WebSocketCtor;
    this.maxAttempts = opts.maxAttempts ?? DEFAULT_MAX_ATTEMPTS;
    if (opts.graceMs !== undefined) this.graceMs = opts.graceMs;
    if (opts.replaceSessionId !== undefined) this.replaceSessionId = opts.replaceSessionId;
  }

  /**
   * Exposes the connection state, or connecting before the transport has started.
   */
  get state(): ConnectionState {
    // Pre-start: report initial CSM state.
    return this.csm?.state ?? "connecting";
  }

  /**
   * Begins the connection for a session ID and opens the WebSocket.
   *
   * Starting again with the same session does nothing. Throws if stopped or given a different session.
   */
  start(sessionId: string): void {
    if (this.stopped) {
      throw new Error(`${this.transportName}: cannot start a stopped transport`);
    }
    if (this.sessionId !== null) {
      if (this.sessionId === sessionId) return;
      throw new Error(`${this.transportName}: already started with a different session`);
    }
    this.sessionId = sessionId;

    // Lazy CSM construction — subclass `transportName` is set by now.
    this.csm = createConnectionStateMachine({
      bus           : this.bus,
      transportName : this.transportName,
      ...(this.graceMs !== undefined ? { graceMs: this.graceMs } : {}),
    });

    const csm = this.csm;  // capture for closures (TS narrowing)
    this.csmUnsub = csm.subscribe((state) => this.onStateChange(state));

    this.lifecycleUnsubs.push(
      this.bus.on("page_hidden",     () => csm.send({ type: "page_hidden" })),
      this.bus.on("page_visible",    () => csm.send({ type: "page_visible" })),
      this.bus.on("network_online",  () => csm.send({ type: "network_online" })),
      this.bus.on("network_offline", () => csm.send({ type: "network_offline" })),
    );

    this.openSocket();
  }

  /**
   * Stops the transport for good: cancels timers, subscriptions and the WebSocket channel.
   */
  stop(): void {
    this.stopped = true;
    this.cancelBackoffTimer();
    this.cancelHandshakeTimer();
    for (const unsub of this.lifecycleUnsubs) unsub();
    this.lifecycleUnsubs = [];
    if (this.csmUnsub) {
      this.csmUnsub();
      this.csmUnsub = null;
    }
    if (this.wsChannel) {
      this.wsChannel.stop();
      this.wsChannel = null;
    }
    if (this.csm) {
      this.csm.stop();
      this.csm = null;
    }
    this.authReady = false;
  }

  /**
   * The operator's way out of `failed` (row 5a8bd0c6, Rick's ruling 2026-10-07): sends the
   * machine's `restart` event, whose move into `connecting` opens a fresh socket in
   * `onStateChange`. Only `failed` accepts the event, so a double click or a stale button
   * cannot disturb a socket that is already trying.
   */
  restart(): void {
    if (this.csm === null) return;
    this.csm.send({ type: "restart" });
  }

  /**
   * Sends an envelope over the open WebSocket channel.
   *
   * Throws if the transport has not been started.
   */
  send(envelope: unknown): void {
    if (!this.wsChannel) {
      throw new Error(`${this.transportName}: cannot send — channel is not started`);
    }
    this.wsChannel.send(envelope);
  }

  // -------------------------------------------------------------------------
  // Subclass hooks
  // -------------------------------------------------------------------------

  /**
   * Build the WebSocket URL for this transport. Default form:
   *   `{baseUrl}{endpointPath}/{encodedSessionId}`
   * AudioTransport / QueueTransport do not need to override; future per-task
   * transports may override to use a taskId in place of sessionId.
   */
  protected buildUrl(sessionId: string): string {
    return `${this.baseUrl}${this.endpointPath}/${encodeURIComponent(sessionId)}`;
  }

  /**
   * Optional binary-frame handler. Default: undefined (no binary routing).
   * AudioTransport overrides to forward Blob/ArrayBuffer to its caller-provided
   * handler per Pass 1 finding #14.
   */
  protected onBinaryMessage?: (data: Blob | ArrayBuffer) => void;

  // -------------------------------------------------------------------------
  // Internals
  // -------------------------------------------------------------------------

  protected openSocket(): void {
    /* c8 ignore next */ // defensive: openSocket is only called from start() (after sessionId is set on line 114) and from the "reconnecting" CSM transition (which can only fire after start() established the session); the null-sessionId arm is unreachable from the lifecycle. Belt-and-suspenders for any future caller that misuses the method.
    if (this.sessionId === null) return;
    if (this.wsChannel) {
      this.wsChannel.stop();
      this.wsChannel = null;
    }
    this.authReady     = false;
    this.signInRetried = false;

    const opts: Parameters<typeof createWSChannel>[0] = {
      url             : this.buildUrl(this.sessionId),
      onOpen          : () => this.onSocketOpen(),
      onMessage       : (env) => this.onMessage(env),
      onClose         : (e) => this.onSocketClose(e),
      generationToken : 0,
    };
    if (this.WSCtor) opts.WebSocketCtor = this.WSCtor;
    if (this.onBinaryMessage) {
      opts.onBinaryMessage = (data) => this.onBinaryMessage!(data);
    }
    this.wsChannel = createWSChannel(opts);
    this.wsChannel.start();
    // Bound the connect+auth window: if auth_success never arrives (and the
    // socket never closes), force-close at HANDSHAKE_TIMEOUT_MS (audit 391781cd).
    this.armHandshakeTimer();
  }

  // RECONNECT-PARITY FIX (audit 4450995d): we do NOT tell the CSM `socket_open`
  // on the raw TCP open. The CSM's `connected` entry runs `resetAttempts`, so
  // resetting on TCP-open would zero the reconnect budget BEFORE auth — a server
  // that completes the WS handshake but then rejects auth would loop forever
  // (the terminal `failed`/circuit-open is unreachable). Instead `socket_open`
  // is sent on `auth_success` (see onMessage), matching legacy ws-channel.js
  // (counter resets only on auth_success). Until then the CSM stays in
  // `connecting`/`reconnecting`, where a close → `backoff` (increment), so
  // auth failures accumulate and eventually trip `max_attempts_reached`.
  protected async onSocketOpen(): Promise<void> {
    /* c8 ignore next */ // defensive: onSocketOpen fires from the WSChannel `onOpen` callback, which is wired in openSocket() AFTER sessionId is non-null. The null-sessionId arm is unreachable from the wiring contract.
    if (this.sessionId === null) return;
    try {
      const token = await this.authManager.getToken();
      const req: AuthRequestEnvelope = {
        type              : "auth_request",
        token             : token.accessToken,
        session_id        : this.sessionId,
        subscribed_events : this.subscribedEvents,
      };
      if (this.wsChannel && this.wsChannel.state === "open") {
        this.wsChannel.send(req);
      }
    } catch {
      // Auth failed (token fetch, refresh failure, etc.). Stop the channel AND
      // notify the CSM. The CSM is still in `connecting`/`reconnecting` (we have
      // NOT sent socket_open — that waits for auth_success), so socket_close →
      // `backoff` with an attempt increment. Persistent auth failures thus
      // accumulate attempts and eventually trip max_attempts_reached → failed.
      if (this.wsChannel) this.wsChannel.stop();
      if (this.csm) this.csm.send({ type: "socket_close" });
    }
  }

  protected onMessage(envelope: unknown): void {
    if (typeof envelope !== "object" || envelope === null) return;
    const env = envelope as Record<string, unknown>;
    if (typeof env.type !== "string") return;

    const eventType = env.type;

    if (eventType === "auth_success" && !this.authReady) {
      this.authReady = true;
      // Auth completed inside the handshake window — disarm the watchdog.
      this.cancelHandshakeTimer();
      // RECONNECT-PARITY FIX (audit 4450995d): drive the CSM to `connected`
      // (which resets the reconnect budget) ONLY now — on application-level
      // auth success — never on the raw TCP open. See onSocketOpen.
      if (this.csm) this.csm.send({ type: "socket_open" });
      this.bus.emit<TransportReadyPayload>({
        type    : "transport_ready",
        payload : { transport: this.transportName },
        source  : this.transportName,
        ts      : Date.now(),
      });
    }

    // The server refuses speech for a socket that is not signed in. So refresh the token and sign the
    // same socket in again now, once. A second refusal waits for the handshake timer to reconnect.
    if (eventType === "auth_error" && this.signsInAgain && !this.signInRetried) {
      this.signInRetried = true;
      this.authManager.invalidate();
      void this.onSocketOpen();
    }

    // FLAT-FRAME mapping. The live server sends `{ type, timestamp, ...data }`
    // (websocket_manager.py broadcast_event / emit_to_session spread `**data`;
    // auth_success is sent flat too — undelivered_count etc. are top-level). The
    // EventBus payload is therefore the frame MINUS the envelope keys (`type` +
    // server `timestamp`) — i.e. the server's `data` dict reconstructed, which
    // is exactly what the stores read (payload.notification, payload.value,
    // payload.undelivered_count, ...). The pre-migration `payload: env.data`
    // read a key the server NEVER sends → every store got `undefined` and live
    // WS reactivity silently never worked. (Frame-shape contract: see types.ts
    // ServerFrameEnvelope.)
    const payload: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(env)) {
      if (key !== "type" && key !== "timestamp") payload[key] = value;
    }

    this.bus.emit<unknown>({
      type    : eventType as LupinEventType,
      payload,
      source  : this.transportName,
      ts      : Date.now(),
    });
  }

  // RECONNECT-PARITY FIX (audit 4450995d) part 2: a permanent-auth close
  // (4001/4002/4003) drives the CSM straight to `failed` carrying reason/code
  // — no reconnect budget consumed — so the consumer can route token-refresh /
  // session-displaced / permission-denied. Any other close is a normal
  // socket_close (→ reconnecting / backoff).
  protected onSocketClose(e: CloseEvent): void {
    this.authReady = false;
    // The connect+auth window is over (the socket closed) — disarm the watchdog.
    this.cancelHandshakeTimer();
    /* c8 ignore next */ // post-stop callbacks: stop() unsubscribes + nulls csm; a straggler onClose firing after teardown finds csm=null and returns (same defensive pattern as onStateChange).
    if (!this.csm) return;
    if (e.code === SESSION_IN_USE_CLOSE_CODE && this.replaceSessionId) this.sessionId = this.replaceSessionId();
    if (PERMANENT_CLOSE_CODES.has(e.code)) {
      this.csm.send({ type: "permanent_failure", reason: "auth-permanent", code: e.code });
    } else {
      this.csm.send({ type: "socket_close" });
    }
  }

  protected onStateChange(state: ConnectionState): void {
    const csm = this.csm;
    /* c8 ignore next */ // defensive: csm is captured from this.csm before any mutation. stop() nulls this.csm AND tears down csmUnsub before returning, so no fresh callback can observe csm=null. Belt-and-suspenders for any straggling enqueued callback that survived unsubscribe (none expected).
    if (!csm) return;  // post-stop callbacks
    /* c8 ignore start */
    // The "backoff" branch + max-attempts → failed escalation + scheduleBackoff
    // invocation is exercised at the live :7999 layer (server-side WS smoke test
    // verifies reconnect under server-driven close) and via the mock-timer test
    // below (`backoff timer eventually fires reconnecting`). c8 + tsx + node:test
    // mock.timers source maps don't aggregate the in-callback coverage cleanly;
    // the ignore is honest about that instrumentation quirk rather than masking
    // real uncovered code. The c8-ignore now wraps the `if (state === "backoff")`
    // branch entry (line 271) AS WELL AS the body, since the branch decision
    // and body are inseparable for instrumentation purposes.
    if (state === "backoff") {
      if (csm.attempts >= this.maxAttempts) {
        csm.send({ type: "max_attempts_reached" });
        return;
      }
      this.scheduleBackoff();
      /* c8 ignore stop */
    } else if (state === "reconnecting") {
      this.cancelBackoffTimer();
      this.openSocket();
    } else if (state === "connecting") {
      // The initial `connecting` never reaches here (start() opens the first socket itself and the
      // machine emits no transition for it). The only way back into `connecting` is `restart`
      // from `failed`, whose entry stopped the socket, so a restart must open a fresh one.
      this.cancelBackoffTimer();
      this.openSocket();
    } else if (state === "offline" || state === "failed") {
      this.cancelBackoffTimer();
      this.cancelHandshakeTimer();
      if (this.wsChannel) {
        this.wsChannel.stop();
        this.wsChannel = null;
      }
    }
  }

  /* c8 ignore start */
  // See onStateChange c8-ignore rationale — the timer callback is exercised
  // live via the WS smoke + mock.timers unit test, but c8 + tsx + node:test
  // do not converge on attribution.
  protected scheduleBackoff(): void {
    if (!this.csm) return;
    this.cancelBackoffTimer();
    const delay = backoffDelayMs(this.csm.attempts);
    this.backoffTimer = setTimeout(() => {
      this.backoffTimer = null;
      if (this.csm) this.csm.send({ type: "backoff_expire" });
    }, delay);
  }

  protected cancelBackoffTimer(): void {
    if (this.backoffTimer !== null) {
      clearTimeout(this.backoffTimer);
      this.backoffTimer = null;
    }
  }
  /* c8 ignore stop */

  // Auth-handshake watchdog (audit 391781cd) — parity with legacy ws-channel.js.
  // The expiry LOGIC is split out into onHandshakeTimeout() so it is exercised by
  // a direct unit call; only the thin setTimeout wrapper carries the mock.timers
  // attribution quirk (same as scheduleBackoff above).
  protected armHandshakeTimer(): void {
    this.cancelHandshakeTimer();
    /* c8 ignore next */ // setTimeout callback attribution quirk (tsx + node:test mock.timers) — see scheduleBackoff; the firing path is covered by the mock.timers test + onHandshakeTimeout() is covered directly.
    this.handshakeTimer = setTimeout(() => this.onHandshakeTimeout(), HANDSHAKE_TIMEOUT_MS);
  }

  protected onHandshakeTimeout(): void {
    this.handshakeTimer = null;
    // Auth never completed within the window → force-close. wsChannel.stop() nulls
    // handlers (no onClose double-fire), then notify the CSM directly — identical
    // to the onSocketOpen auth-fail path. socket_close → backoff (increment) → a
    // persistently-hanging server eventually trips max_attempts_reached → failed.
    if (this.wsChannel) this.wsChannel.stop();
    if (this.csm) this.csm.send({ type: "socket_close" });
  }

  protected cancelHandshakeTimer(): void {
    if (this.handshakeTimer !== null) {
      clearTimeout(this.handshakeTimer);
      this.handshakeTimer = null;
    }
  }
}

// ---------------------------------------------------------------------------
// QueueTransport — concrete subclass for /ws/queue/{sessionId}.
// ---------------------------------------------------------------------------

// Subscribed-event filter sent in auth_request. Server filters outbound
// events against this list. Phase 3 hard-codes the comprehensive set the
// legacy notifications.js queue path subscribes to (`notifications.js:2287`).
// Phase 4+ stores can subscribe via EventBus.on(); the server-side filter
// stays comprehensive so the EventBus surface is complete.
const QUEUE_SUBSCRIBED_EVENTS: ReadonlyArray<string> = [
  "job_state_transition",
  "job_removed",
  "tts_job_request",
  "sys_time_update",
  "notification_play_sound",
  "notification_queue_update",
  "notification_responded",
  "notification_expired",
  // Row 27760534 (console tee). The QUEUE socket only: the audio socket must never
  // carry console traffic (B4.9, the legacy half asserts the same split).
  "cc_transcript_append",
  "cc_transcript_state",
  // Row 8796333b slice 1: task panes re-read when the store commits a change.
  "task_store_changed",
  // Row 063fc1a8: an administrator flipped a scheduled job's switch. Queue socket only.
  "cron_job_switch_changed",
  // Phase 6: the late Haiku forecast of a card. Queue socket only.
  "prediction_hint_updated",
  // Fleet map: one seat's card as its answer arrives. Queue socket only.
  "fleet_report_update",
  "auth_success",
  "auth_error",
  "connect",
  "sys_ping",
];

/**
 * The transport for `/ws/queue`.
 *
 * It adds only the endpoint path and its subscribe list. The list covers job state, notifications, TTS requests, the clock tick,
 * task-store changes and the console transcript, plus the handshake and ping events. The audio socket subscribes to a different list.
 */
export class QueueTransportImpl extends BaseTransportImpl {
  protected readonly transportName    : string                  = "QueueTransport";
  protected readonly endpointPath     : string                  = "/ws/queue";
  protected readonly subscribedEvents : ReadonlyArray<string>   = QUEUE_SUBSCRIBED_EVENTS;
}

/**
 * The options of a queue transport.
 *
 * `baseUrl` is the server origin. The socket opens at `<baseUrl>/ws/queue/<session id>`.
 */
export type QueueTransportOptions = BaseTransportOptions;

/** Build a queue transport for `/ws/queue`; no socket opens until `start` is called. */
export function createQueueTransport(opts: QueueTransportOptions): Transport {
  return new QueueTransportImpl(opts);
}

/**
 * Removes any trailing slashes from a URL.
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line.
function stripTrailingSlash(url: string): string {
  return url.replace(/\/+$/, "");
}
