// Multiplexer parity P0 (2026-09-10) — the sender-card header controls, the
// per-date delete, and active-sender marking, in NotificationsListRenderer.
//
// Legacy behaviours ported (notifications.js): copySenderSessionId (S2a),
// deleteSenderConversation (S2d), softDeleteByDate (S3), group.isActive (S4).
// Companion to notifications_list_renderer.test.ts and
// notifications_list_accordion_collapse.test.ts.
//
// Run: npx tsx --test src/tests/unit/multiplexer/render/sender_card_header_controls.test.ts

import { test, before, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../../lupin_app/static/js/multiplexer/shared/EventBus";
import {
  createNotificationsListRenderer,
  type NotificationsListRenderer,
} from "../../../../lupin_app/static/js/multiplexer/render";
import type { Notification, SenderRecord } from "../../../../lupin_app/static/js/multiplexer/shared/types";

// Row 11793820 — NotificationsListRenderer renders once per turn, in a microtask
// queued by the store events. A microtask queued after them runs after that render.
const renderTurn = (): Promise<void> => new Promise<void>(resolve => queueMicrotask(resolve));


before(() => {
  if (typeof globalThis.document === "undefined") GlobalRegistrator.register();
});
beforeEach(() => {
  (globalThis as { marked?: { parse: (s: string) => string } }).marked = { parse: (s: string) => `<p>${s}</p>` };
  (globalThis as { DOMPurify?: { sanitize: (s: string) => string } }).DOMPurify = { sanitize: (s: string) => s };
});
afterEach(() => {
  document.body.replaceChildren();
});

const CC_ID    = "claude.code@lupin.deepily.ai#abe7d752";
const OTHER_ID = "claude.code@cosa.deepily.ai#0badf00d";
const EMAIL    = "rick@example.com";
const DAY1     = Date.UTC(2026, 8, 9, 14, 7);    // 2026-09-09
const DAY2     = Date.UTC(2026, 8, 10, 9, 30);   // 2026-09-10

function note(over: Partial<Notification> = {}): Notification {
  return { id_hash: "n1", ts: DAY2, sender_id: CC_ID, message: "hello", action_required: false, ...over };
}
function senderRec(over: Partial<SenderRecord> = {}): SenderRecord {
  return { sender_id: CC_ID, display_name: "Lupin", last_active_ts: DAY2, unread_count: 1, conversation_mode_active: false, ...over };
}

interface Deferred<T> { promise: Promise<T>; resolve: (v: T) => void; }
function deferred<T>(): Deferred<T> {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

interface ApiCall { method: "POST" | "DELETE"; path: string; body?: unknown; }

interface HarnessOptions {
  withApi?        : boolean;                                   // default true
  email?          : string | null;                             // default EMAIL; null → getUserEmail omitted
  confirm?        : boolean;                                   // default true
  postReply?      : (path: string, body: unknown) => Promise<unknown>;
  deleteReply?    : (path: string) => Promise<unknown>;
  clipboardWrite? : (text: string) => Promise<void>;
}

interface Harness {
  bus      : ReturnType<typeof createEventBusForTesting>;
  notifs   : Notification[];
  senders  : SenderRecord[];
  renderer : NotificationsListRenderer;
  root     : HTMLElement;
  cards    : HTMLElement;
  calls    : ApiCall[];
  removed  : string[][];
  confirms : string[];
  failures : string[];
  copied   : string[];
}

function setup(o: HarnessOptions = {}): Harness {
  const bus      = createEventBusForTesting();
  const notifs   : Notification[] = [];
  const senders  : SenderRecord[] = [];
  const calls    : ApiCall[] = [];
  const removed  : string[][] = [];
  const confirms : string[] = [];
  const failures : string[] = [];
  const copied   : string[] = [];
  const changed  = (type: string): void => bus.emit({ type, payload: { changeKind: "updated" }, source: "test", ts: 0 });

  const renderer = createNotificationsListRenderer({
    eventBus : bus,
    stores   : {
      // Fakes that behave like the real stores: mutate, then emit the change.
      notifications : {
        list             : () => notifs,
        removeByIdHashes : (ids) => {
          removed.push([ ...ids ]);
          const drop = new Set(ids);
          for (let i = notifs.length - 1; i >= 0; i--) {
            if (drop.has(notifs[i]!.id_hash)) notifs.splice(i, 1);
          }
          changed("store_notifications_changed");
        },
      },
      senders : { list : () => senders },
    },
    appTimezone    : "UTC",
    api            : o.withApi === false ? undefined : {
      post<T>(path: string, body: unknown): Promise<T> {
        calls.push({ method: "POST", path, body });
        return (o.postReply ? o.postReply(path, body) : Promise.resolve({ ok: true })) as Promise<T>;
      },
      delete<T>(path: string): Promise<T> {
        calls.push({ method: "DELETE", path });
        return (o.deleteReply ? o.deleteReply(path) : Promise.resolve({ ok: true })) as Promise<T>;
      },
    },
    getUserEmail   : o.email === null ? undefined : () => o.email ?? EMAIL,
    confirmFn      : (m) => { confirms.push(m); return o.confirm ?? true; },
    clipboardWrite : o.clipboardWrite ?? ((t) => { copied.push(t); return Promise.resolve(); }),
    reportFailure  : (m) => { failures.push(m); },
  });

  const root  = document.createElement("section");
  root.id     = "notifications-pane";
  const cards = document.createElement("div");
  cards.id    = "sender-cards-container";
  root.appendChild(cards);
  return { bus, notifs, senders, renderer, root, cards, calls, removed, confirms, failures, copied };
}

const flush = (): Promise<void> => new Promise<void>(r => setTimeout(r, 0));

function click(el: Element | null): void {
  assert.ok(el !== null, "click target exists");
  el.dispatchEvent(new Event("click", { bubbles: true }));
}
function cardFor(h: Harness, senderId: string): HTMLElement | null {
  return h.cards.querySelector<HTMLElement>(`.sender-card[data-sender-id="${senderId}"]`);
}
function inCard(h: Harness, senderId: string, sel: string): HTMLElement | null {
  return cardFor(h, senderId)?.querySelector<HTMLElement>(sel) ?? null;
}

// ===========================================================================
// S4 — exactly one active card: the most recently active sender
// ===========================================================================

test("S4: only the most recently active sender's card is active, and the mark moves when another sender becomes newer", async () => {
  const h = setup();
  h.notifs.push(note({ id_hash: "a1" }), note({ id_hash: "b1", sender_id: OTHER_ID }));
  h.senders.push(senderRec({ last_active_ts: DAY1 }), senderRec({ sender_id: OTHER_ID, last_active_ts: DAY2 }));
  h.renderer.mount(h.root);

  const activeIds = (): Array<string | undefined> =>
    Array.from(h.cards.querySelectorAll<HTMLElement>(".sender-card-active")).map(c => c.dataset["senderId"]);
  assert.deepEqual(activeIds(), [ OTHER_ID ]);
  assert.equal(inCard(h, OTHER_ID, ".sender-active-indicator")!.textContent, "●");
  assert.equal(inCard(h, CC_ID, ".sender-active-indicator")!.textContent, "○");

  h.senders[0]!.last_active_ts = DAY2 + 60_000;
  h.bus.emit({ type: "store_senders_changed", payload: { changeKind: "updated" }, source: "test", ts: 0 });
  await renderTurn();
  assert.deepEqual(activeIds(), [ CC_ID ]);
  assert.equal(inCard(h, OTHER_ID, ".sender-active-indicator")!.textContent, "○");
  h.renderer.unmount();
});

test("history bar: there is no gist button, and the session name is plain text that renames nothing", async () => {
  const h = setup();
  h.notifs.push(note());
  h.senders.push(senderRec({ session_name: "Announced topic" }));
  h.renderer.mount(h.root);

  const name = inCard(h, CC_ID, ".sender-session-name")!;
  assert.equal(name.textContent, "Announced topic");
  assert.equal(name.getAttribute("title"), null);
  assert.equal(name.getAttribute("role"), null);
  assert.equal(name.getAttribute("tabindex"), null);
  assert.ok(inCard(h, CC_ID, ".sender-gist-btn") === null, "no gist button");
  assert.doesNotMatch(cardFor(h, CC_ID)!.querySelector(".sender-card-header")!.textContent!, /✨/);

  click(name);
  await flush();
  assert.ok(document.getElementById("session-name-edit-modal") === null, "no rename modal");
  assert.deepEqual(h.calls, []);
  h.renderer.unmount();
});

test("S2 header: a click on the persona badge fires no card control and does not collapse the card", async () => {
  const h = setup();
  h.notifs.push(note());
  h.senders.push(senderRec({ voice_persona: { name: "María", voice_id: "v1", icon: "🦋", color: "#aa3366", borrowed: false } }));
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".sender-persona-badge .persona-badge-name"));
  await flush();

  assert.notEqual(cardFor(h, CC_ID)!.getAttribute("data-collapsed"), "true", "the badge click did not collapse the card");
  assert.deepEqual(h.confirms, []);
  assert.deepEqual(h.calls, []);
  h.renderer.unmount();
});

// ===========================================================================
// S3 — per-date × soft delete
// ===========================================================================

test("S3: the date × confirms, DELETEs that day for this sender and user, and drops only that day's rows", async () => {
  const h = setup();
  h.notifs.push(
    note({ id_hash: "d1a", ts: DAY1 }),
    note({ id_hash: "d1b", ts: DAY1 + 1000 }),
    note({ id_hash: "d2a", ts: DAY2 }),
    note({ id_hash: "x1",  ts: DAY1, sender_id: OTHER_ID }),
  );
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(inCard(h, CC_ID, '.date-accordion[data-date-key="2026-09-09"] .date-delete-btn'));
  await flush();

  assert.deepEqual(h.confirms, [ "Hide all notifications from 2026.09.09?" ]);
  assert.deepEqual(h.calls, [ {
    method : "DELETE",
    path   : `/api/notifications/date/${encodeURIComponent(CC_ID)}/${encodeURIComponent(EMAIL)}/2026-09-09`,
  } ]);
  assert.deepEqual(h.removed, [ [ "d1a", "d1b" ] ]);
  assert.ok(inCard(h, CC_ID, '.date-accordion[data-date-key="2026-09-09"]') === null, "that day's accordion is gone");
  assert.ok(inCard(h, CC_ID, '.date-accordion[data-date-key="2026-09-10"]') !== null, "the other day stays");
  assert.ok(inCard(h, OTHER_ID, '.date-accordion[data-date-key="2026-09-09"]') !== null, "another sender's same day stays");
  assert.deepEqual(h.failures, []);
  h.renderer.unmount();
});

test("S3: clicking the date × never toggles the date accordion's collapse", async () => {
  const h = setup({ confirm: false });
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  const accordion = h.cards.querySelector(".date-accordion") as HTMLElement;
  click(accordion.querySelector(".date-delete-btn"));
  await flush();

  assert.equal(h.confirms.length, 1, "the click reached the delete handler");
  assert.equal(accordion.getAttribute("data-collapsed"), "false");
  assert.equal(accordion.querySelector(".date-toggle")!.textContent, "▼");
  h.renderer.unmount();
});

test("S3: declining the day-delete confirm sends nothing and removes nothing", async () => {
  const h = setup({ confirm: false });
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".date-delete-btn"));
  await flush();

  assert.equal(h.confirms.length, 1);
  assert.deepEqual(h.calls, []);
  assert.deepEqual(h.removed, []);
  h.renderer.unmount();
});

test("S3: a failed day delete keeps the rows and reports the failure", async () => {
  const h = setup({ deleteReply: () => Promise.reject(new Error("HTTP 500")) });
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".date-delete-btn"));
  await flush();

  assert.equal(h.calls.length, 1);
  assert.deepEqual(h.removed, []);
  assert.ok(h.cards.querySelector(".date-accordion") !== null);
  assert.equal(h.failures.length, 1);
  assert.match(h.failures[0]!, /2026\.09\.10.*HTTP 500/);
  h.renderer.unmount();
});

test("S3: with no signed-in email the day delete sends nothing and reports why", async () => {
  const h = setup({ email: null });
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".date-delete-btn"));
  await flush();

  assert.deepEqual(h.calls, []);
  assert.deepEqual(h.removed, []);
  assert.equal(h.failures.length, 1);
  assert.match(h.failures[0]!, /from \d{4}\.\d\d\.\d\d: no signed-in user email/);
  h.renderer.unmount();
});

test("S2d/S3: without an api client the × and date × controls ask nothing and send nothing", async () => {
  const h = setup({ withApi: false });
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".sender-delete-btn"));
  click(h.cards.querySelector(".date-delete-btn"));
  await flush();

  assert.deepEqual(h.confirms, []);
  assert.deepEqual(h.removed, []);
  assert.deepEqual(h.failures, []);
  h.renderer.unmount();
});

// ===========================================================================
// S2a — 📋 copy
// ===========================================================================

test("S2a: 📋 copies the session hex without '#', flashes ✅ for 1200 ms, and does not collapse the card", async (t) => {
  const h = setup();
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);
  t.mock.timers.enable({ apis: [ "setTimeout" ] });

  const btn = h.cards.querySelector(".sender-session-copy") as HTMLElement;
  click(btn);
  for (let i = 0; i < 5; i++) await Promise.resolve();

  assert.deepEqual(h.copied, [ "abe7d752" ]);
  assert.equal(btn.textContent, "✅");
  t.mock.timers.tick(1199);
  assert.equal(btn.textContent, "✅");
  t.mock.timers.tick(1);
  assert.equal(btn.textContent, "📋");
  assert.notEqual(cardFor(h, CC_ID)!.getAttribute("data-collapsed"), "true", "the copy click did not collapse the card");
  h.renderer.unmount();
});

test("S2a: a clipboard failure is reported and the button keeps its 📋", async () => {
  const h = setup({ clipboardWrite: () => Promise.reject(new Error("denied")) });
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".sender-session-copy"));
  await flush();

  assert.equal(h.failures.length, 1);
  assert.match(h.failures[0]!, /copy the session ID/);
  assert.equal(h.cards.querySelector(".sender-session-copy")!.textContent, "📋");
  h.renderer.unmount();
});

test("S2d: × confirms with the count and project, DELETEs the conversation for this user, and removes the sender's rows", async () => {
  const h = setup();
  h.notifs.push(note({ id_hash: "m1", ts: DAY1 }), note({ id_hash: "m2" }), note({ id_hash: "o1", sender_id: OTHER_ID }));
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(inCard(h, CC_ID, ".sender-delete-btn"));
  await flush();

  assert.deepEqual(h.confirms, [ "Delete all 2 messages from LUPIN? This cannot be undone." ]);
  assert.deepEqual(h.calls, [ {
    method : "DELETE",
    path   : `/api/notifications/conversation/${encodeURIComponent(CC_ID)}/${encodeURIComponent(EMAIL)}`,
  } ]);
  assert.deepEqual(h.removed, [ [ "m1", "m2" ] ]);
  assert.ok(cardFor(h, CC_ID) === null, "the card is gone");
  assert.ok(cardFor(h, OTHER_ID) !== null, "the other sender's card stays");
  assert.deepEqual(h.failures, []);
  h.renderer.unmount();
});

test("S2d: when the server delete fails the rows are still removed here AND the failure is reported", async () => {
  const h = setup({ deleteReply: () => Promise.reject(new Error("HTTP 500")) });
  h.notifs.push(note({ id_hash: "m1" }));
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".sender-delete-btn"));
  await flush();

  assert.deepEqual(h.confirms, [ "Delete all 1 message from LUPIN? This cannot be undone." ]);
  assert.equal(h.calls.length, 1);
  assert.deepEqual(h.removed, [ [ "m1" ] ], "legacy parity: removed locally even though the server failed");
  assert.equal(h.failures.length, 1);
  assert.match(h.failures[0]!, /server delete failed \(HTTP 500\)/);
  h.renderer.unmount();
});

test("S2d: declining the delete-all confirm sends nothing and removes nothing", async () => {
  const h = setup({ confirm: false });
  h.notifs.push(note());
  h.senders.push(senderRec());
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".sender-delete-btn"));
  await flush();

  assert.equal(h.confirms.length, 1);
  assert.deepEqual(h.calls, []);
  assert.deepEqual(h.removed, []);
  assert.ok(cardFor(h, CC_ID) !== null);
  h.renderer.unmount();
});

test("S2d: with no signed-in email nothing is sent, the rows are removed here, and the failure is reported", async () => {
  const h = setup({ email: null });
  h.notifs.push(note({ id_hash: "a1", sender_id: "lupin-arbiter-app-8001" }));
  h.renderer.mount(h.root);

  click(h.cards.querySelector(".sender-delete-btn"));
  await flush();

  assert.deepEqual(h.confirms, [ "Delete all 1 message from UNKNOWN? This cannot be undone." ]);
  assert.deepEqual(h.calls, []);
  assert.deepEqual(h.removed, [ [ "a1" ] ]);
  assert.equal(h.failures.length, 1);
  assert.match(h.failures[0]!, /no signed-in user email/);
  h.renderer.unmount();
});
