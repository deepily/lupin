// Phase 3 unit tests — QueueTransport.
// Verifies the auth handshake (auth_request envelope shape, auth_success →
// transport_ready emission), envelope-mapping pass-through (Pass 1 finding
// #15), reconnect orchestration via the embedded ConnectionStateMachine,
// and stop() teardown.

import { test, before, after, afterEach } from "node:test";
import assert from "node:assert/strict";

import { createEventBusForTesting } from "../../../lupin_app/static/js/multiplexer/shared/EventBus";
import {
  createQueueTransport as createQueueTransportUntracked,
} from "../../../lupin_app/static/js/multiplexer/transport/QueueTransport";
import type {
  AuthStateChangePayload,
  ConnectionStateChangePayload,
  LupinEvent,
  TransportReadyPayload,
} from "../../../lupin_app/static/js/multiplexer/shared/types";
import type { AuthManager } from "../../../lupin_app/static/js/multiplexer/auth/AuthManager";

// ---------------------------------------------------------------------------
// Test infrastructure
// ---------------------------------------------------------------------------

// 🔴 THE BACKOFF DELAY IS `floor( random * min( 1000 * 2^attempt, 30000 ) )`, so an unpinned run
// arms a near-zero backoff timer about once in a few hundred draws; it fires backoff_expire and
// the state reads 'reconnecting' where these tests assert 'backoff'. Measured 2026-10-05: with
// Math.random forced to 0, the getToken-failure and the handshake-timeout tests both go red.
// The whole file therefore runs on a pinned draw that makes the delay long; the one test that
// wants the short delay sets its own draw and restores this one.
const PINNED_DRAW = 0.9;
const realRandom  = Math.random;
before( () => { Math.random = () => PINNED_DRAW; } );
after(  () => { Math.random = realRandom; } );

// Every transport a test starts arms a handshake timer, and a handshake that times out reconnects
// on a backoff timer, forever. Left running, those timers keep the process alive after the last
// assertion passes and the file never exits (row 0c695d2a). Track each one and stop it afterwards.
// stop() is safe to repeat, so a test that already stopped its transport is unaffected.
const startedTransports: Array<{ stop(): void }> = [];

function createQueueTransport(
  options: Parameters<typeof createQueueTransportUntracked>[0],
): ReturnType<typeof createQueueTransportUntracked> {
  const transport = createQueueTransportUntracked(options);
  startedTransports.push(transport);
  return transport;
}

afterEach( () => {
  for ( const transport of startedTransports.splice( 0 ) ) transport.stop();
} );

function makeCloseEvent(code: number, reason: string): CloseEvent {
  if (typeof CloseEvent !== "undefined") {
    return new CloseEvent("close", { code, reason });
  }
  return { type: "close", code, reason } as unknown as CloseEvent;
}

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN       = 1;
  static readonly CLOSING    = 2;
  static readonly CLOSED     = 3;

  url       : string;
  readyState : number = MockWebSocket.CONNECTING;
  onopen    : ((e: Event) => void) | null = null;
  onmessage : ((e: MessageEvent) => void) | null = null;
  onclose   : ((e: CloseEvent) => void) | null = null;
  onerror   : ((e: Event) => void) | null = null;
  sent      : string[] = [];
  closed    : boolean = false;

  static instances: MockWebSocket[] = [];

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string): void { this.sent.push(data); }
  close(code: number = 1000, reason: string = ""): void {
    if (this.closed) return;
    this.closed = true;
    this.readyState = MockWebSocket.CLOSED;
    if (this.onclose) this.onclose(makeCloseEvent(code, reason));
  }

  fireOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    if (this.onopen) this.onopen(new Event("open"));
  }
  fireClose(code: number = 1006, reason: string = ""): void {
    this.readyState = MockWebSocket.CLOSED;
    if (this.onclose) this.onclose(makeCloseEvent(code, reason));
  }
  receive(data: string): void {
    if (this.onmessage) this.onmessage(new MessageEvent("message", { data }));
  }
}

function freshMockCtor(): typeof WebSocket {
  MockWebSocket.instances = [];
  return MockWebSocket as unknown as typeof WebSocket;
}

function makeMockAuth(accessToken: string = "test-access-token", shouldThrow: boolean = false): AuthManager {
  return {
    state    : "ready",
    invalidate: () => { /* no-op */ },
    getToken : async () => {
      if (shouldThrow) throw new Error("auth fetch failed");
      return {
        accessToken,
        refreshToken : "test-refresh-token",
        expiresAt    : Date.now() + 3_600_000,
      };
    },
  };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

test("start() opens WS to /ws/queue/{sessionId}; URL has encoded sessionId", () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t    = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "ws://localhost:7999",
    WebSocketCtor : Ctor,
  });

  t.start("wise penguin");  // includes a space — should be URL-encoded.
  assert.equal(MockWebSocket.instances.length, 1);
  assert.equal(MockWebSocket.instances[0]!.url, "ws://localhost:7999/ws/queue/wise%20penguin");
});

test("on socket open: sends correctly-shaped auth_request envelope", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t    = createQueueTransport({
    authManager   : makeMockAuth("test-token-abc"),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });

  t.start("wise_penguin");
  const ws = MockWebSocket.instances[0]!;
  ws.fireOpen();
  // Wait for the async getToken() + send chain.
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(ws.sent.length, 1);
  const env = JSON.parse(ws.sent[0]!);
  assert.equal(env.type, "auth_request");
  assert.equal(env.token, "test-token-abc");
  assert.equal(env.session_id, "wise_penguin");
  assert.ok(Array.isArray(env.subscribed_events));
  assert.ok(env.subscribed_events.includes("auth_success"));
  assert.ok(env.subscribed_events.includes("task_store_changed"), "row 8796333b: the task panes' push rides the queue socket");
});

test("on auth_success: emits transport_ready with payload.transport=QueueTransport", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const ready: LupinEvent<TransportReadyPayload>[] = [];
  bus.on<TransportReadyPayload>("transport_ready", (e) => ready.push(e));

  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  const ws = MockWebSocket.instances[0]!;
  ws.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  ws.receive(JSON.stringify({ type: "auth_success", data: {} }));

  assert.equal(ready.length, 1);
  assert.equal(ready[0]?.payload.transport, "QueueTransport");
  assert.equal(ready[0]?.source, "QueueTransport");
});

test("envelope mapping (finding #15 REVISED): FLAT server frame → EventBus payload = frame minus type+timestamp", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const seen: LupinEvent<unknown>[] = [];
  bus.on("notification_received", (e) => seen.push(e));

  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  const ws = MockWebSocket.instances[0]!;
  ws.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  // EXACTLY the shape websocket_manager.py emits: { type, timestamp, ...data }.
  // The data keys (id, title) are spread at the TOP level — NOT under `data`.
  ws.receive(JSON.stringify({
    type      : "notification_received",
    timestamp : "2026-06-10T12:00:00Z",
    id        : "notif-1",
    title     : "hello",
  }));

  assert.equal(seen.length, 1);
  assert.equal(seen[0]?.source, "QueueTransport");
  const payload = seen[0]?.payload as { id: string; title: string; type?: unknown; timestamp?: unknown };
  assert.equal(payload.id, "notif-1");
  assert.equal(payload.title, "hello");
  // Envelope keys are stripped — payload is the server `data` dict, nothing more.
  assert.equal(payload.type, undefined, "type must not leak into payload");
  assert.equal(payload.timestamp, undefined, "timestamp must not leak into payload");
});

test("flat-frame mapping: auth_success top-level keys (undelivered_count) reach the payload", async () => {
  // Server sends auth_success FLAT (websocket.py): no `data` wrapper, no
  // `timestamp`. WP15 reads payload.undelivered_count — prove it arrives. This
  // is the contract that lets Lane E drop its server-side `data`-mirror.
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const seen: LupinEvent<unknown>[] = [];
  bus.on("auth_success", (e) => seen.push(e));

  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  const ws = MockWebSocket.instances[0]!;
  ws.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  ws.receive(JSON.stringify({
    type              : "auth_success",
    user_id           : "u-123",
    session_id        : "wise_penguin",
    undelivered_count : 7,
  }));

  assert.equal(seen.length, 1);
  const payload = seen[0]?.payload as { user_id: string; undelivered_count: number };
  assert.equal(payload.undelivered_count, 7);
  assert.equal(payload.user_id, "u-123");
});

test("transport_ready emits ONCE even on multiple auth_success frames", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const ready: LupinEvent<TransportReadyPayload>[] = [];
  bus.on<TransportReadyPayload>("transport_ready", (e) => ready.push(e));

  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  const ws = MockWebSocket.instances[0]!;
  ws.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  ws.receive(JSON.stringify({ type: "auth_success", data: {} }));
  ws.receive(JSON.stringify({ type: "auth_success", data: {} }));

  assert.equal(ready.length, 1, "transport_ready emitted at most once per session");
});

test("socket_close after auth_success → reconnect via CSM", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const transitions: LupinEvent<ConnectionStateChangePayload>[] = [];
  bus.on<ConnectionStateChangePayload>("connection_state_change", (e) => transitions.push(e));

  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
    graceMs       : 5_000,  // big grace so close < 5s registers as fluke
    maxAttempts   : 5,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  // auth_success arrives — socket is now CONNECTED on the wire.
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));
  // Force-close — within grace window → reconnecting.
  MockWebSocket.instances[0]!.fireClose(1006);

  // CSM should have transitioned: connecting → connected → reconnecting → ...
  // a new socket should have opened (driven by the reconnecting state).
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(MockWebSocket.instances.length >= 2, `expected ≥2 sockets, got ${MockWebSocket.instances.length}`);
  // EventBus saw the reconnecting transition.
  const sawReconnecting = transitions.some((e) => e.payload.state === "reconnecting");
  assert.ok(sawReconnecting, "saw reconnecting transition");
});

test("auth getToken() failure → socket stops; CSM enters backoff (attempts incremented)", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const transitions: LupinEvent<ConnectionStateChangePayload>[] = [];
  bus.on<ConnectionStateChangePayload>("connection_state_change", (e) => transitions.push(e));

  const t = createQueueTransport({
    authManager   : makeMockAuth("ignored", /* shouldThrow */ true),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  // RECONNECT-PARITY FIX (4450995d): onSocketOpen no longer sends socket_open
  // on TCP open, so the CSM is in `connecting` when the auth getToken() failure
  // path stops the channel → socket_close fires from `connecting` → `backoff`
  // with an attempt increment (NO grace-fluke fast-path, which only applies
  // from `connected`). Auth failures therefore accumulate budget, exactly the
  // behavior the fix restores.
  const sawBackoff = transitions.some((e) => e.payload.state === "backoff");
  assert.ok(sawBackoff, `expected backoff after auth failure; saw ${transitions.map((e) => e.payload.state).join(",")}`);
  assert.equal(t.state, "backoff");
});

test("stop() releases everything; subsequent start() throws", () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  t.stop();
  // Mock socket should be closed.
  assert.equal(MockWebSocket.instances[0]!.closed, true);
  // Subsequent start throws.
  assert.throws(() => t.start("wise_penguin"), /cannot start a stopped transport/);
});

test("idempotent start: same sessionId is a no-op; different sessionId throws", () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  t.start("wise_penguin");  // same — no-op
  assert.equal(MockWebSocket.instances.length, 1);

  assert.throws(() => t.start("clever_dolphin"), /already started with a different session/);
});

test("send() before start() throws; after start() forwards to WSChannel", () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  assert.throws(() => t.send({ x: 1 }), /channel is not started/);

  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();

  t.send({ ping: 1 });
  // Sent twice: once auth_request (async), once ping (sync). Last entry is the ping.
  // Sequence is async, so let's just check it shows up eventually.
  assert.ok(MockWebSocket.instances[0]!.sent.some((s) => s.includes("ping")));
});

test("baseUrl trailing slashes are stripped", () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "ws://localhost:7999///",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  assert.equal(MockWebSocket.instances[0]!.url, "ws://localhost:7999/ws/queue/wise_penguin");
});

test("non-string event types from server are ignored (defensive)", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  // auth_success drives the CSM to `connected` (post-fix: connected == authed).
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));

  // No crash on missing/numeric type.
  MockWebSocket.instances[0]!.receive(JSON.stringify({ data: "no type" }));
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: 42, data: "numeric type" }));

  assert.equal(t.state, "connected");
});

test("network_offline → CSM enters offline; wsChannel is stopped + cleared", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  // Send network_offline via EventBus → wrapper forwards to CSM → CSM
  // transitions to offline → wrapper's onStateChange should stop the
  // wsChannel.
  bus.emit({
    type    : "network_offline",
    payload : { ts: Date.now() },
    source  : "boot",
    ts      : Date.now(),
  });

  assert.equal(t.state, "offline");
  assert.equal(MockWebSocket.instances[0]!.closed, true);
});

test("transport.state before start() returns the pre-CSM default 'connecting'", () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "ws://localhost:7999",
    WebSocketCtor : Ctor,
  });
  // Before start(), `this.csm` is null — `state` getter falls back to
  // `?? "connecting"` (covers QueueTransport.ts line ~103).
  assert.equal(t.state, "connecting");
});

test("onMessage drops non-object/null envelopes silently (defensive)", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const events: { type: string }[] = [];
  bus.on<unknown>("connect", ( e ) => events.push({ type: e.type }));
  const t = createQueueTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  // auth_success drives the CSM to `connected` (post-fix: connected == authed).
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));

  // Wire-level: WSChannel only forwards parsed objects to onMessage, but the
  // BaseTransportImpl onMessage is itself defensive against null / non-object
  // envelopes. We exercise the guard by sending JSON literals that parse to
  // primitives — null, a number, a string. These reach onMessage as their
  // parsed form (null / number / string) and must NOT throw or emit.
  const before = events.length;
  MockWebSocket.instances[0]!.receive("null");          // parses to null
  MockWebSocket.instances[0]!.receive("42");            // parses to number
  MockWebSocket.instances[0]!.receive("\"hello\"");     // parses to string
  // None of those should produce any new emissions.
  assert.equal(events.length, before, "primitive envelopes were dropped without emission");
  assert.equal(t.state, "connected", "transport stayed alive");
});

test("backoff timer eventually fires reconnecting (mock.timers)", async () => {
  const { mock } = await import("node:test");
  mock.timers.enable({ apis: [ "setTimeout" ] });

  try {
    const Ctor = freshMockCtor();
    const bus  = createEventBusForTesting();
    const t = createQueueTransport({
      authManager   : makeMockAuth(),
      bus,
      baseUrl       : "",
      WebSocketCtor : Ctor,
      // Tight grace + plenty of attempts so socket_close after wait → backoff,
      // not reconnecting.
      graceMs       : 1,
      maxAttempts   : 10,
    });
    t.start("wise penguin");
    MockWebSocket.instances[0]!.fireOpen();

    // Allow async getToken to resolve — but mock.timers doesn't intercept
    // microtasks, so the await still works.
    // Drive past the grace window:
    mock.timers.tick(50);

    // Force socket_close → CSM connecting/connected → backoff (since beyond grace)
    MockWebSocket.instances[0]!.fireClose(1006, "test");

    // Backoff timer is scheduled. Advance well past the worst-case 30s cap.
    mock.timers.tick(35_000);

    // The timer should have fired backoff_expire → reconnecting → openSocket
    // creating instance #2.
    assert.ok(
      MockWebSocket.instances.length >= 2,
      `expected ≥2 sockets after backoff timer fires; got ${MockWebSocket.instances.length}`,
    );
  } finally {
    mock.timers.reset();
  }
});

// --- reconnect-parity fix (audit 4450995d) ----------------------------------

test("reconnect-parity: stays `connecting` on TCP open; `connected` only after auth_success", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager : makeMockAuth(), bus, baseUrl : "", WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  // THE FIX: raw TCP open must NOT reach `connected` (that would reset the
  // reconnect budget before auth — the unbounded-loop bug).
  assert.equal(t.state, "connecting");
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));
  assert.equal(t.state, "connected");
});

test("reconnect-parity: permanent-auth close (4001) after auth → failed carrying reason/code", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const transitions: LupinEvent<ConnectionStateChangePayload>[] = [];
  bus.on<ConnectionStateChangePayload>("connection_state_change", (e) => transitions.push(e));
  const t = createQueueTransport({
    authManager : makeMockAuth(), bus, baseUrl : "", WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));  // → connected
  MockWebSocket.instances[0]!.fireClose(4001, "token expired");

  assert.equal(t.state, "failed");
  const failed = transitions.find((e) => e.payload.state === "failed");
  assert.equal(failed?.payload.reason, "auth-permanent");
  assert.equal(failed?.payload.code, 4001);
  // Terminal — NO reconnect socket opened.
  assert.equal(MockWebSocket.instances.length, 1);
});

test("reconnect-parity: permanent-auth close during auth phase (4002) → failed", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({
    authManager : makeMockAuth(), bus, baseUrl : "", WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  // Still `connecting` (no auth_success yet). A permanent close goes straight
  // to `failed` without spending reconnect budget.
  MockWebSocket.instances[0]!.fireClose(4002, "session displaced");
  assert.equal(t.state, "failed");
});

// --- auth-handshake-timeout watchdog (audit 391781cd, fix d9fc037b) ----------
//
// Parity with legacy ws-channel.js's HANDSHAKE_TIMEOUT_MS: bound the connect+auth
// window so a server that completes the WS handshake but never returns
// auth_success cannot park the CSM in `connecting` forever. The expiry LOGIC is
// split into onHandshakeTimeout() so it is covered by a direct call; the thin
// setTimeout wrapper is exercised via mock.timers (same pattern as the backoff
// timer). Author: Cheech (picked up during Rick's "14 items parked" broadcast).

test("handshake-timeout: timer is armed at openSocket() (covers the connect+auth window)", () => {
  const Ctor = freshMockCtor();
  const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: Ctor });
  t.start("wise penguin");
  // Armed synchronously in openSocket() — BEFORE auth_success, so a silent server
  // is still bounded.
  assert.notEqual((t as unknown as { handshakeTimer: unknown }).handshakeTimer, null);
});

test("handshake-timeout: expiry (mock.timers) force-closes the unauthed socket → backoff", async () => {
  const { mock } = await import("node:test");
  mock.timers.enable({ apis: [ "setTimeout" ] });
  try {
    const Ctor = freshMockCtor();
    const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: Ctor, maxAttempts: 10 });
    t.start("wise penguin");
    // No auth_success ever arrives. Advance past the 10s handshake bound.
    mock.timers.tick(10_000);
    // Force-closed → socket_close from `connecting` → backoff (attempt incremented),
    // composing with the reconnect budget exactly like any other failure.
    assert.equal(t.state, "backoff");
    assert.equal(MockWebSocket.instances[0]!.closed, true);
  } finally {
    mock.timers.reset();
  }
});

test("handshake-timeout: onHandshakeTimeout() force-closes + drives socket_close (direct, both guards present)", async () => {
  const Ctor = freshMockCtor();
  const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: Ctor, maxAttempts: 10 });
  t.start("wise penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));   // let getToken settle (still unauthed — no auth_success)
  // Calling onHandshakeTimeout() directly nulls the field but cannot clear the 10 s timer it never
  // owned, and stop() then finds nothing to cancel. Clear it here, or it holds the process open
  // for ten seconds after the file's last assertion (row 0c695d2a).
  const armed = (t as unknown as { handshakeTimer: ReturnType<typeof setTimeout> | null }).handshakeTimer;
  (t as unknown as { onHandshakeTimeout: () => void }).onHandshakeTimeout();
  if (armed !== null) clearTimeout(armed);
  assert.equal(MockWebSocket.instances[0]!.closed, true);   // wsChannel.stop() ran (true-arm)
  assert.equal(t.state, "backoff");                         // csm.send(socket_close) ran (true-arm)
  assert.equal((t as unknown as { handshakeTimer: unknown }).handshakeTimer, null);
});

test("handshake-timeout: onHandshakeTimeout() on an unstarted transport is a silent no-op (both guard false-arms)", () => {
  const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: freshMockCtor() });
  // Never started → wsChannel === null AND csm === null. Both `if` guards take the
  // false arm; must not throw.
  assert.doesNotThrow(() => (t as unknown as { onHandshakeTimeout: () => void }).onHandshakeTimeout());
});

test("handshake-timeout: auth_success disarms the watchdog", async () => {
  const Ctor = freshMockCtor();
  const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: Ctor });
  t.start("wise penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));
  assert.equal(t.state, "connected");
  assert.equal((t as unknown as { handshakeTimer: unknown }).handshakeTimer, null);   // disarmed
});

test("handshake-timeout: a socket close disarms the watchdog", async () => {
  const Ctor = freshMockCtor();
  const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: Ctor, maxAttempts: 10 });
  t.start("wise penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  MockWebSocket.instances[0]!.fireClose(1006, "transient");
  assert.equal((t as unknown as { handshakeTimer: unknown }).handshakeTimer, null);   // disarmed on close
});

test("handshake-timeout: stop() disarms the watchdog", () => {
  const Ctor = freshMockCtor();
  const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: Ctor });
  t.start("wise penguin");
  t.stop();
  assert.equal((t as unknown as { handshakeTimer: unknown }).handshakeTimer, null);   // disarmed on teardown
});

test("handshake-timeout: network_offline disarms the watchdog (offline branch)", () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const t = createQueueTransport({ authManager: makeMockAuth(), bus, baseUrl: "", WebSocketCtor: Ctor });
  t.start("wise penguin");
  bus.emit({ type: "network_offline", payload: {}, source: "test", ts: 0 });
  assert.equal(t.state, "offline");
  assert.equal((t as unknown as { handshakeTimer: unknown }).handshakeTimer, null);   // disarmed in the offline/failed branch
});

test("handshake-timeout: cancelHandshakeTimer() is a no-op when nothing is armed (false-arm)", () => {
  const t = createQueueTransport({ authManager: makeMockAuth(), bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: freshMockCtor() });
  // Never started → handshakeTimer is null → the `!== null` guard takes the false arm.
  assert.doesNotThrow(() => (t as unknown as { cancelHandshakeTimer: () => void }).cancelHandshakeTimer());
});

// Defuse a noisy unused-import warning during type-cast; harmless to runtime.
void ({} as AuthStateChangePayload);

test("a backoff draw of 0 arms a zero-delay timer: the transport leaves backoff at once and opens a second socket", async () => {
  // Specifies the behavior the pinned draw hides: the delay is random, and the lowest draw makes
  // 'backoff' a state the transport passes through, not one it rests in.
  Math.random = () => 0;
  try {
    const Ctor = freshMockCtor();
    const bus  = createEventBusForTesting();
    const states: string[] = [];
    bus.on<ConnectionStateChangePayload>("connection_state_change", (e) => states.push(e.payload.state));
    // Wait on the transition itself, not on a wall-clock sleep: a zero-delay timer still waits for the
    // event loop, and a busy loop (a full test run) can hold it past any fixed sleep. The guard only
    // makes a transport that never reconnects fail loudly instead of hanging.
    const reconnecting = new Promise<void>((resolve) => {
      bus.on<ConnectionStateChangePayload>("connection_state_change", (e) => { if (e.payload.state === "reconnecting") resolve(); });
    });
    const t = createQueueTransport({ authManager: makeMockAuth("ignored", true), bus, baseUrl: "", WebSocketCtor: Ctor });
    t.start("wise_penguin");
    MockWebSocket.instances[0]!.fireOpen();
    let guard: ReturnType<typeof setTimeout> | undefined;
    const gaveUp = new Promise<never>((_, reject) => {
      guard = setTimeout(() => reject(new Error(`no reconnecting within 5 s; saw ${states.join(",")}`)), 5000);
    });
    try { await Promise.race([reconnecting, gaveUp]); } finally { clearTimeout(guard); }
    assert.ok(states.includes("backoff"), `backoff was never entered; saw ${states.join(",")}`);
    assert.ok(states.indexOf("reconnecting") > states.indexOf("backoff"), `no reconnecting after backoff; saw ${states.join(",")}`);
    assert.ok(MockWebSocket.instances.length >= 2, "reconnecting opened a new socket");
    t.stop();
  } finally {
    Math.random = () => PINNED_DRAW;
  }
});

test("a session id another user holds (4005): the next socket opens on the replacement, after the backoff", async () => {
  const Ctor    = freshMockCtor();
  const refused : string[] = [];
  Math.random = () => 0;                      // the short backoff; restored below
  try {
    const t = createQueueTransport({
      authManager : makeMockAuth(), bus: createEventBusForTesting(), baseUrl : "", WebSocketCtor : Ctor,
      replaceSessionId : () => { refused.push("asked"); return "bold tiger"; },
    });
    t.start("wise penguin");
    MockWebSocket.instances[0]!.fireOpen();
    MockWebSocket.instances[0]!.fireClose(4005, "session_id_in_use");
    assert.equal(t.state, "backoff");
    await new Promise((r) => setTimeout(r, 20));

    assert.deepEqual(MockWebSocket.instances.map((s) => s.url), ["/ws/queue/wise%20penguin", "/ws/queue/bold%20tiger"]);
    MockWebSocket.instances[1]!.fireOpen();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(JSON.parse(MockWebSocket.instances[1]!.sent[0]!).session_id, "bold tiger");
    MockWebSocket.instances[1]!.receive(JSON.stringify({ type: "auth_success" }));
    assert.equal(t.state, "connected");
    MockWebSocket.instances[1]!.fireClose(1006);
    assert.deepEqual(refused, ["asked"], "an ordinary close keeps the id");
  } finally { Math.random = () => PINNED_DRAW; }
});

for (const replaceSessionId of [undefined, () => "bold tiger"]) {
  test(`a server that refuses every id ends in failed, ${replaceSessionId ? "with" : "without"} a replacement`, async () => {
    const Ctor = freshMockCtor();
    Math.random = () => 0;
    try {
      const t = createQueueTransport({
        authManager : makeMockAuth(), bus: createEventBusForTesting(), baseUrl : "", WebSocketCtor : Ctor, maxAttempts : 3,
        ...(replaceSessionId ? { replaceSessionId } : {}),
      });
      t.start("wise penguin");
      for (let i = 0; i < 10; i++) {
        const socket = MockWebSocket.instances.at(-1)!;
        if (!socket.closed) { socket.closed = true; socket.fireClose(4005, "session_id_in_use"); }
        await new Promise((r) => setTimeout(r, 5));
      }
      assert.equal(t.state, "failed");
      assert.equal(MockWebSocket.instances.length, 3);
    } finally { Math.random = () => PINNED_DRAW; }
  });
}

test("a refused queue sign-in is not retried on the same socket: the server's 4001 close decides", async () => {
  MockWebSocket.instances = [];
  let invalidations = 0;
  let asked         = 0;
  const base        = makeMockAuth();
  const authManager = {
    ...base,
    invalidate : (): void => { invalidations += 1; },
    getToken   : () => { asked += 1; return base.getToken(); },
  } as AuthManager;
  const t = createQueueTransport({
    authManager, bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: MockWebSocket as unknown as typeof WebSocket,
  });
  t.start("wise_penguin");
  const ws = MockWebSocket.instances[0]!;
  ws.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  ws.receive(JSON.stringify({ type: "auth_error", message: "Token has expired" }));
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(ws.sent.length, 1, "one sign-in only");
  assert.deepEqual([ asked, invalidations ], [ 1, 0 ]);

  ws.close(4001, "Invalid token");
  assert.equal(t.state, "failed");
});
