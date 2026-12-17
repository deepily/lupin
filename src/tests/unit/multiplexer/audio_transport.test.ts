// Phase 3 unit tests — AudioTransport.
// Verifies the binary-callback contract per Pass 1 finding #14:
//   - start(sessionId, binaryHandler?) signature accepts optional handler
//   - default handler is the debug-logger
//   - binary frames invoke the handler exactly once
//   - errors thrown by the handler are caught at the call site (transport
//     keeps running)
//   - text envelopes flow through the same payload-mapping rule as Queue.

import { test, afterEach, mock } from "node:test";
import assert from "node:assert/strict";

import { createEventBusForTesting } from "../../../lupin_app/static/js/multiplexer/shared/EventBus";
import {
  createAudioTransport as createAudioTransportUntracked,
} from "../../../lupin_app/static/js/multiplexer/transport/AudioTransport";
import {
  ChainMutexLockManager,
  createAuthManager,
  type AuthManager,
} from "../../../lupin_app/static/js/multiplexer/auth/AuthManager";
import { bounceToLoginOnDeadSession } from "../../../lupin_app/static/js/multiplexer/auth/authGuard";
import { createStorageServiceForTesting } from "../../../lupin_app/static/js/multiplexer/shared/StorageService";
import type { LupinEvent, TransportReadyPayload } from "../../../lupin_app/static/js/multiplexer/shared/types";

// ---------------------------------------------------------------------------
// Test infrastructure (mirrors queue_transport.test.ts shim).
// ---------------------------------------------------------------------------

// Every transport a test starts arms a handshake timer, and a handshake that times out reconnects
// on a backoff timer, forever. Left running, those timers keep the process alive after the last
// assertion passes and the file never exits (row 0c695d2a). Track each one and stop it afterwards.
const startedTransports: Array<{ stop(): void }> = [];

function createAudioTransport(
  options: Parameters<typeof createAudioTransportUntracked>[0],
): ReturnType<typeof createAudioTransportUntracked> {
  const transport = createAudioTransportUntracked(options);
  startedTransports.push(transport);
  return transport;
}

afterEach(() => {
  for (const transport of startedTransports.splice(0)) transport.stop();
});

function makeCloseEvent(code: number, reason: string): CloseEvent {
  if (typeof CloseEvent !== "undefined") return new CloseEvent("close", { code, reason });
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
  receive(data: string | Blob | ArrayBuffer): void {
    if (this.onmessage) this.onmessage(new MessageEvent("message", { data }));
  }
}

function freshMockCtor(): typeof WebSocket {
  MockWebSocket.instances = [];
  return MockWebSocket as unknown as typeof WebSocket;
}

function makeMockAuth(): AuthManager {
  return {
    state    : "ready",
    invalidate: () => { /* no-op */ },
    getToken : async () => ({
      accessToken  : "audio-token",
      refreshToken : "refresh",
      expiresAt    : Date.now() + 3_600_000,
    }),
  };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

test("URL points at /ws/audio/{sessionId}", () => {
  const Ctor = freshMockCtor();
  const t = createAudioTransport({
    authManager   : makeMockAuth(),
    bus           : createEventBusForTesting(),
    baseUrl       : "ws://localhost:7999",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  assert.equal(MockWebSocket.instances[0]!.url, "ws://localhost:7999/ws/audio/wise_penguin");
});

test("auth_request envelope carries audio-specific subscribed_events list", async () => {
  const Ctor = freshMockCtor();
  const t = createAudioTransport({
    authManager   : makeMockAuth(),
    bus           : createEventBusForTesting(),
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  const env = JSON.parse(MockWebSocket.instances[0]!.sent[0]!);
  assert.equal(env.type, "auth_request");
  assert.ok(Array.isArray(env.subscribed_events));
  // Audio-specific entries.
  assert.ok(env.subscribed_events.includes("audio_streaming_chunk"));
  assert.ok(env.subscribed_events.includes("audio_streaming_status"));
  assert.ok(env.subscribed_events.includes("audio_streaming_complete"));
  // Should NOT include queue-only entries.
  assert.ok(!env.subscribed_events.includes("job_state_transition"));
});

test("Pass 1 finding #14: binary handler receives Blob frames", async () => {
  const Ctor = freshMockCtor();
  const handled: Array<Blob | ArrayBuffer> = [];
  const t = createAudioTransport({
    authManager   : makeMockAuth(),
    bus           : createEventBusForTesting(),
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin", (data) => handled.push(data));
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  const blob = new Blob([new Uint8Array([1, 2, 3, 4])]);
  MockWebSocket.instances[0]!.receive(blob);

  assert.equal(handled.length, 1);
  assert.ok(handled[0] instanceof Blob);
});

test("Pass 1 finding #14: binary handler receives ArrayBuffer frames", async () => {
  const Ctor = freshMockCtor();
  const handled: Array<Blob | ArrayBuffer> = [];
  const t = createAudioTransport({
    authManager   : makeMockAuth(),
    bus           : createEventBusForTesting(),
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin", (data) => handled.push(data));
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  const buf = new ArrayBuffer(16);
  MockWebSocket.instances[0]!.receive(buf);

  assert.equal(handled.length, 1);
  assert.ok(handled[0] instanceof ArrayBuffer);
});

test("Pass 1 finding #14: errors thrown in handler are caught; transport survives", async () => {
  const Ctor = freshMockCtor();
  let invocations = 0;
  const t = createAudioTransport({
    authManager   : makeMockAuth(),
    bus           : createEventBusForTesting(),
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin", () => {
    invocations += 1;
    throw new Error("decode failed");
  });
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  // auth_success drives the CSM to `connected` (post-fix: connected == authed).
  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));

  // Send 3 binary frames — handler throws each time but transport keeps going.
  for (let i = 0; i < 3; i++) {
    MockWebSocket.instances[0]!.receive(new Blob([new Uint8Array([i])]));
  }

  assert.equal(invocations, 3, "all 3 frames invoked the handler");
  assert.equal(t.state, "connected");
});

test("default binary handler is invoked when none is passed", async () => {
  const Ctor = freshMockCtor();
  // Spy on console.debug to verify the default handler runs without
  // installing a custom one.
  const originalDebug = console.debug;
  const calls: unknown[][] = [];
  console.debug = (...args: unknown[]) => { calls.push(args); };

  try {
    const t = createAudioTransport({
      authManager   : makeMockAuth(),
      bus           : createEventBusForTesting(),
      baseUrl       : "",
      WebSocketCtor : Ctor,
    });
    t.start("wise_penguin");  // NO binaryHandler — uses default.
    MockWebSocket.instances[0]!.fireOpen();
    await new Promise((r) => setTimeout(r, 10));

    MockWebSocket.instances[0]!.receive(new Blob([new Uint8Array([0xAB])]));
    assert.ok(calls.some((c) => typeof c[0] === "string" && c[0].includes("Audio chunk")),
      `expected default handler debug log; saw: ${JSON.stringify(calls)}`);
  } finally {
    console.debug = originalDebug;
  }
});

test("text envelopes flow through to EventBus (Pass 1 finding #15 mapping)", async () => {
  const Ctor = freshMockCtor();
  const bus  = createEventBusForTesting();
  const ready: LupinEvent<TransportReadyPayload>[] = [];
  bus.on<TransportReadyPayload>("transport_ready", (e) => ready.push(e));

  const t = createAudioTransport({
    authManager   : makeMockAuth(),
    bus,
    baseUrl       : "",
    WebSocketCtor : Ctor,
  });
  t.start("wise_penguin");
  MockWebSocket.instances[0]!.fireOpen();
  await new Promise((r) => setTimeout(r, 10));

  MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_success", data: {} }));

  assert.equal(ready.length, 1);
  assert.equal(ready[0]?.payload.transport, "AudioTransport");
});

// ---------------------------------------------------------------------------
// A refused sign-in: the server answers auth_error and leaves the audio socket open
// ---------------------------------------------------------------------------

/** An auth manager whose cached token is refused until it is invalidated, then refreshed. */
function makeAuthWithRefusedToken(): AuthManager & { invalidations: number } {
  const auth = {
    ...makeMockAuth(),
    invalidations : 0,
    invalidate    : (): void => { auth.invalidations += 1; },
    getToken      : async () => ({
      ...(await makeMockAuth().getToken()),
      accessToken : `token-${auth.invalidations}`,
    }),
  };
  return auth as AuthManager & { invalidations: number };
}

async function openedTransport(authManager: AuthManager) {
  const bus  = createEventBusForTesting();
  const seen : string[] = [];
  bus.on("transport_ready", () => seen.push("ready"));
  const t = createAudioTransport({ authManager, bus, baseUrl: "", WebSocketCtor: freshMockCtor() });
  t.start("wise_penguin");
  const ws = MockWebSocket.instances[0]!;
  ws.fireOpen();
  await new Promise((r) => setTimeout(r, 10));
  const tokens = (): string[] => ws.sent.map((s) => JSON.parse(s).token);
  return { t, ws, tokens, seen };
}

test("a refused sign-in refreshes the token and signs the same socket in again at once", async () => {
  const { t, ws, tokens, seen } = await openedTransport(makeAuthWithRefusedToken());
  assert.deepEqual(tokens(), ["token-0"]);

  ws.receive(JSON.stringify({ type: "auth_error", message: "Token has expired" }));
  await new Promise((r) => setTimeout(r, 10));

  assert.deepEqual(tokens(), ["token-0", "token-1"]);
  assert.equal(MockWebSocket.instances.length, 1);
  assert.equal(ws.closed, false);

  ws.receive(JSON.stringify({ type: "auth_success" }));
  assert.equal(t.state, "connected");
  assert.deepEqual(seen, ["ready"]);
});

test("a second refusal on the same socket is left to the handshake timer, so it cannot loop", async () => {
  const auth = makeAuthWithRefusedToken();
  const { t, ws, tokens } = await openedTransport(auth);

  for (let i = 0; i < 3; i++) {
    ws.receive(JSON.stringify({ type: "auth_error", message: "no" }));
    await new Promise((r) => setTimeout(r, 10));
  }

  assert.deepEqual(tokens(), ["token-0", "token-1"]);
  assert.equal(auth.invalidations, 1);
  assert.equal(t.state, "connecting");
});

/** Let pending promises run without moving the clock. */
async function settle(): Promise<void> {
  for (let i = 0; i < 50; i++) await Promise.resolve();
}

test("the retry is per socket: after a reconnect the next refused sign-in is retried too", async () => {
  mock.timers.enable({ apis: [ "setTimeout" ] });
  try {
    const auth = makeAuthWithRefusedToken();
    const t    = createAudioTransport({ authManager: auth, bus: createEventBusForTesting(), baseUrl: "", WebSocketCtor: freshMockCtor() });
    t.start("wise_penguin");
    for (const [ i, tokens ] of [ [ "token-0", "token-1" ], [ "token-1", "token-2" ] ].entries()) {
      const ws = MockWebSocket.instances[i]!;
      ws.fireOpen();
      await settle();
      ws.receive(JSON.stringify({ type: "auth_error", message: "no" }));
      await settle();
      assert.deepEqual(ws.sent.map((sent) => JSON.parse(sent).token), tokens);
      ws.close(1006);
      assert.equal(t.state, "backoff");
      mock.timers.tick(35_000);
    }
    assert.equal(auth.invalidations, 2);
  } finally {
    mock.timers.reset();
  }
});

// Only a 401 says the refresh token is bad. The real AuthManager and the real login guard are used,
// so this is what the page does when a database outage refuses the sign-in and then the refresh.
const REFRESH_ANSWERS: Record<string, () => Promise<Response>> = {
  "a 503"         : async () => new Response("{}", { status: 503 }),
  "a 500"         : async () => new Response("{}", { status: 500 }),
  "a timeout"     : async () => { throw new DOMException("The operation timed out.", "TimeoutError"); },
  "no connection" : async () => { throw new TypeError("Failed to fetch"); },
  "a 401"         : async () => new Response("{}", { status: 401 }),
};

for (const [ name, answer ] of Object.entries(REFRESH_ANSWERS)) {
  const dead = name === "a 401";

  test(`a refused sign-in and ${name} to the refresh: ${dead ? "the login page" : "still signed in, and the socket backs off"}`, async () => {
    mock.timers.enable({ apis: [ "setTimeout" ] });
    try {
      const bus     = createEventBusForTesting();
      const storage = createStorageServiceForTesting(bus);
      const target  = { pathname: "/app/multiplexer", href: "/app/multiplexer" };
      const exp     = Math.floor(Date.now() / 1000) + 3600;
      const jwt     = `h.${Buffer.from(JSON.stringify({ exp })).toString("base64url")}.s`;
      let refreshes = 0;
      storage.setTokens(jwt, "r1");
      bounceToLoginOnDeadSession(bus, storage, target);
      const authManager = createAuthManager({
        refreshUrl : "/auth/refresh", defaultTimeoutMs : 5000, storage, bus, supersedeGraceMs : 0,
        locks      : new ChainMutexLockManager(),
        fetcher    : () => { refreshes += 1; return answer(); },
      });
      const t = createAudioTransport({ authManager, bus, baseUrl: "", WebSocketCtor: freshMockCtor() });
      t.start("wise_penguin");
      MockWebSocket.instances[0]!.fireOpen();
      await settle();

      MockWebSocket.instances[0]!.receive(JSON.stringify({ type: "auth_error", message: "User not found" }));
      await settle();
      if (dead) mock.timers.tick(0);   // the grace period before a 401 counts
      await settle();

      assert.equal(refreshes, 1);
      assert.equal(storage.getRefreshToken(), dead ? null : "r1");
      assert.equal(target.href, dead ? "/app/auth/login?redirect=%2Fapp%2Fmultiplexer" : "/app/multiplexer");
      assert.equal(t.state, "backoff");
      assert.equal(MockWebSocket.instances.length, 1, "nothing reconnects before the backoff has passed");

      mock.timers.tick(35_000);
      assert.equal(MockWebSocket.instances.length, 2);
    } finally {
      mock.timers.reset();
    }
  });
}
