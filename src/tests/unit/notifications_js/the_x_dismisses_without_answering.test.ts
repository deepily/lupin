// The legacy card's ✕ dismisses without answering: no response value, no default.
//
// Until 27 Nov 2026 it submitted the card's default, which approved a default-"yes" approval card.
//
// Run via:
//   npx tsx --test src/tests/unit/notifications_js/the_x_dismisses_without_answering.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

let Ctor: { prototype: object };

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  const source = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const end    = source.indexOf( "// Initialize when DOM is ready" );
  assert.ok( end > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext( source.slice( 0, end ) + "\n;globalThis.NotificationsUI = NotificationsUI;" );
  Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: object };
} );

function page( ok = true, state: Record<string, unknown> = {} ) {
  const ui = Object.create( Ctor.prototype ) as Record<string, any>;
  const card = { notification: { id: "ar1", response_type: "yes_no", response_default: "yes" }, ...state };
  Object.assign( ui, {
    posts: [] as Array<{ path: string; body: unknown }>, alerts: [] as string[], timedOut: [] as string[], stopped: 0,
    log: () => {}, error: () => {}, actionRequiredNotifications: new Map( [ [ "ar1", card ] ] ),
    activeActionRequiredId: "ar1", focusModeNotificationId: null, activeTTSItem: null,
    stopCountdownTimer: () => {}, updateActionRequiredCount: () => {}, saveActionRequiredState: () => {},
    activateNextNotification: () => {}, exitTTSFocusMode: () => {},
    stopTTSAndAdvance() { this.stopped += 1; },
    handleLocalTimeout( id: string ) { this.timedOut.push( id ); },
    submitResponse: () => { throw new Error( "a dismissal must not submit an answer" ); },
    async authedFetch( path: string, init: { body: string } ) { this.posts.push( { path, body: JSON.parse( init.body ) } ); return { ok, status: ok ? 200 : 400 }; },
  } );
  ( globalThis as Record<string, unknown> ).alert = ( m: string ) => ui.alerts.push( m );
  document.body.innerHTML = '<div id="action-required-ar1"></div><div id="action-required-minimized-ar1"></div>';
  return { ui, card: card as Record<string, any> };
}

test( "the ✕ posts a dismissal with no answer, then removes the card", async () => {
  const { ui } = page( true, {} );
  ui.activeTTSItem = { id: "ar1" };
  await ui.cancelActionRequired( "ar1" );
  assert.deepEqual( ui.posts, [ { path: "/api/notify/response", body: { notification_id: "ar1", dismissed: true } } ] );
  assert.equal( ui.actionRequiredNotifications.size, 0 );
  assert.equal( document.body.children.length, 0 );
  assert.equal( ui.stopped, 1, "the card being read aloud is stopped" );
} );

test( "a refused dismissal keeps the card, answerable, and says so", async () => {
  const { ui, card } = page( false );
  await ui.cancelActionRequired( "ar1" );
  assert.equal( card.isResponded, false );
  assert.equal( ui.actionRequiredNotifications.size, 1 );
  assert.deepEqual( ui.alerts, [ "Failed to dismiss: HTTP 400" ] );
} );

test( "the server's dismissed expiry removes the card without showing a timeout", () => {
  const { ui } = page();
  ui.handleNotificationExpired( { notification_id: "ar1", dismissed: true } );
  assert.deepEqual( ui.timedOut, [] );
  assert.equal( ui.actionRequiredNotifications.size, 0 );
} );

test( "an ordinary server expiry still shows the timeout", () => {
  const { ui } = page();
  ui.handleNotificationExpired( { notification_id: "ar1" } );
  assert.deepEqual( ui.timedOut, [ "ar1" ] );
} );
