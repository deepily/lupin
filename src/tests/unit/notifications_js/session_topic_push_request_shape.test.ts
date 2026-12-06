// The session-topic push sends /api/notify its parameters in the query string.
//
// The route reads every parameter from the query and requires `message` and `target_user`, so the
// old JSON body got a 422. The Python side is src/tests/unit/test_session_topic_push_request_shape.py.
//
// Run: npx tsx --test src/tests/unit/notifications_js/session_topic_push_request_shape.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( async () => {
  if ( typeof globalThis.document === "undefined" ) {
    GlobalRegistrator.register();
  }
  // Imported after the window exists, so the module publishes itself as it does on the page.
  await import( "../../../lupin_app/static/js/shared/operator-message.js" );
  const fullSource = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx    = fullSource.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext(
    fullSource.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;",
    { filename: NOTIFICATIONS_JS }
  );
} );

type CCUI = Record<string, unknown> & {
  pushSessionTopicNotification: ( sessionId: string, topic: string ) => Promise<void>;
};

function newUI(): CCUI {
  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: object };
  const ui = Object.create( Ctor.prototype ) as Record<string, unknown>;
  ui.debug                       = false;
  ui.log                         = (): void => {};
  ui.error                       = (): void => {};
  ui.currentUserEmail            = "rick@example.com";
  ui.getAuthHeader               = (): string => "Bearer test-token";
  ui.ensureValidToken            = async (): Promise<void> => {};
  ui.getLocalTimeDisplay         = (): string => "12:00 PM";
  ui.addNotificationToSenderGroup = (): void => {};
  return ui as CCUI;
}


function seat( hash: string, senderId: string ): void {
  document.body.replaceChildren();
  const voice = document.createElement( "div" );
  voice.className = "cc-voice-input";
  voice.setAttribute( "data-session-hash", hash );
  voice.setAttribute( "data-sender-id", senderId );
  document.body.append( voice );
}

type Seen = { url: string; init: Record<string, unknown> | undefined; calls: number };

async function withFetch( seen: Seen, ok: boolean, fn: () => Promise<void> ): Promise<void> {
  const orig = globalThis.fetch;
  globalThis.fetch = ( async ( url: string, init?: Record<string, unknown> ): Promise<unknown> => {
    seen.url = String( url ); seen.init = init; seen.calls++;
    return { ok, status : ok ? 200 : 422, json : async (): Promise<unknown> => ( {} ) };
  } ) as unknown as typeof fetch;
  try { await fn(); } finally { globalThis.fetch = orig; }
}

test( "the topic push sends its parameters in the query string and no body", async () => {
  seat( "abc12345", "listener@example.com#abc12345" );
  const seen: Seen = { url : "", init : undefined, calls : 0 };
  await withFetch( seen, true, async () => { await newUI().pushSessionTopicNotification( "abc12345", "Fix the login" ); } );

  assert.equal( new URL( seen.url, "http://x" ).pathname, "/api/notify" );
  assert.deepEqual( Object.fromEntries( new URL( seen.url, "http://x" ).searchParams ), {
    message : "Fix the login", type : "custom", title : "action:set_session_topic", job_id : "abc12345",
    priority : "low", suppress_ding : "true", target_user : "listener@example.com",
  } );
  assert.equal( seen.init?.method, "POST" );
  assert.equal( seen.init?.body, undefined, "a JSON body is what the route refused" );
} );

test( "a seat with no listener account is not pushed to", async () => {
  seat( "abc12345", "" );
  const seen: Seen = { url : "", init : undefined, calls : 0 };
  const logged: string[] = [];
  const ui = newUI(); ui.log = ( m: string ): void => { logged.push( m ); };
  await withFetch( seen, true, async () => { await ui.pushSessionTopicNotification( "abc12345", "x" ); } );
  assert.equal( seen.calls, 0 );
  assert.ok( logged.some( m => m.includes( "session topic not pushed" ) ) );
} );

test( "a refused push is logged, not thrown", async () => {
  seat( "abc12345", "listener@example.com#abc12345" );
  const seen: Seen = { url : "", init : undefined, calls : 0 };
  const logged: string[] = [];
  const ui = newUI(); ui.log = ( m: string ): void => { logged.push( m ); };
  await withFetch( seen, false, async () => { await ui.pushSessionTopicNotification( "abc12345", "x" ); } );
  assert.equal( seen.calls, 1 );
  assert.ok( logged.some( m => m.includes( "Failed to push session topic: HTTP 422" ) ) );
} );

test( "a session with no voice input on the page is not pushed to", async () => {
  document.body.replaceChildren();
  const seen: Seen = { url : "", init : undefined, calls : 0 };
  await withFetch( seen, true, async () => { await newUI().pushSessionTopicNotification( "abc12345", "x" ); } );
  assert.equal( seen.calls, 0 );
} );
