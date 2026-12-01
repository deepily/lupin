// A notification of type `info` shows the information icon in the history list.
//
// Without its own entry in the icon table it would fall back to the task icon.
//
// Run via:
//   npx tsx --test src/tests/unit/notifications_js/an_info_notification_has_its_own_icon.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE             = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  const fullSource = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx    = fullSource.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext( fullSource.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;", { filename: NOTIFICATIONS_JS } );
} );

/** Render one history item of the given type and return its type label. */
function typeLabel( type: string ): string {
  const proto = ( globalThis as unknown as { NotificationsUI: { prototype: object } } ).NotificationsUI.prototype;
  const ui    = Object.create( proto ) as Record<string, any>;   // eslint-disable-line @typescript-eslint/no-explicit-any
  Object.assign( ui, {
    appTimezone: null,
    escapeHtml:           ( t: string ) => t,
    renderMarkdownInline: ( t: string ) => t,
  } );
  const host = document.createElement( "div" );
  host.innerHTML = ui.renderInteractionItem( { type, message: "the nightly index finished", timestamp: "2026-01-14T10:30:45Z" } );
  const label = host.querySelector( ".interaction-type" );
  assert.ok( label, "the item must carry a type label" );
  return label.textContent!.trim();
}

test( "an info item is labelled with the information icon", () => {
  assert.equal( typeLabel( "info" ), "ℹ️ info" );
} );

test( "a type with no entry still falls back to the task icon", () => {
  assert.equal( typeLabel( "not_a_type" ), "📋 not_a_type" );
} );
