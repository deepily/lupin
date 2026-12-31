// Row 45b6c130 — multiplexer times in the app zone: the history fallback and boot.
//
// The three boot tests are source pins, as in boot_hands_the_renderer_the_app_timezone:
// boot.ts runs at import and exports nothing. Each renderer's own tests prove what it
// does with the zone; these only prove boot passes it.
//
// Run: npx tsx --test src/tests/unit/multiplexer/web_times_are_wired_to_the_app_zone.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createNotificationsListRenderer } from "../../../lupin_app/static/js/multiplexer/render";
import type { Notification, SenderRecord } from "../../../lupin_app/static/js/multiplexer/shared/types";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  ( globalThis as { marked?: unknown } ).marked       = { parse: ( s: string ) => `<p>${s}</p>` };
  ( globalThis as { DOMPurify?: unknown } ).DOMPurify = { sanitize: ( s: string ) => s };
} );

// Resolved from this file, not from LUPIN_ROOT, which names the main checkout.
const BOOT_CODE = readFileSync( resolve( dirname( fileURLToPath( import.meta.url ) ), "../../../lupin_app/static/js/multiplexer/boot.ts" ), "utf8" )
  .split( "\n" ).filter( ( line ) => !line.trimStart().startsWith( "//" ) ).join( "\n" );

test( "W7: a history entry with no server text shows the app zone's time", () => {
  const ts     = Date.UTC( 2026, 11, 31, 16, 20, 36 );
  const base   = { sender_id: "sess_42", action_required: false, progress_group_id: "pg_1" };
  const notifs = [ { ...base, id_hash: "n1", ts, message: "current" }, { ...base, id_hash: "n2", ts, message: "older" } ] as Notification[];
  const senders = [ { sender_id: "sess_42", display_name: "S", last_active_ts: ts, unread_count: 1, conversation_mode_active: false } ] as SenderRecord[];
  const renderer = createNotificationsListRenderer( {
    eventBus    : createEventBusForTesting(),
    stores      : { notifications: { list: () => notifs }, senders: { list: () => senders } },
    appTimezone : "America/New_York",
  } );
  const root = document.createElement( "section" );
  for ( const id of [ "action-required-section", "sender-cards-container" ] ) {
    const child = document.createElement( "div" );
    child.id = id;
    root.appendChild( child );
  }
  renderer.mount( root );
  ( root.querySelector( ".progress-group-toggle" ) as HTMLElement ).click();
  const stamp = root.querySelector( ".progress-history-entry .activity-timestamp" );
  assert.ok( stamp !== null, root.innerHTML.slice( 0, 800 ) );
  assert.equal( stamp!.textContent, "2026.12.31 at 11:20:36" );
  renderer.unmount();
} );

for ( const factory of [ "createNotificationsHeaderRenderer", "createSubmitJobsPaneRenderer", "createBackgroundJobsRenderer", "createJobsPaneRenderer" ] ) {
  test( `boot hands the app zone to ${factory}`, () => {
    const calls = [ ...BOOT_CODE.matchAll( new RegExp( `= ${factory}\\(\\{([\\s\\S]*?)\\}\\);`, "g" ) ) ];
    assert.equal( calls.length, 1, `expected one ${factory} call, found ${calls.length}` );
    assert.match( calls[ 0 ][ 1 ], /\bappTimezoneFn\b/ );
  } );
}

test( "boot draws the commons activity again once the zone has arrived", () => {
  assert.match( BOOT_CODE, /void clientConfigApplied\.then\(\s*\(\)\s*=>\s*commonsActivityRenderer\.repaint\(\)\s*\);/ );
} );
