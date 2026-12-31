// The notifications page uses the shared reply format (row ca7df53d).
//
// Run: npx tsx --test src/tests/unit/notifications_js/a_multiple_choice_reply_uses_the_shared_format.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { publishOnWindow } from "../../../lupin_app/static/js/shared/reply-format.js";

const HERE             = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  publishOnWindow( globalThis );
  const fullSource = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx    = fullSource.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext( fullSource.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;", { filename: NOTIFICATIONS_JS } );
} );

test( "the page's formatter answers as the shared one does", () => {
  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: { formatMultipleChoiceResponse( v: unknown ): unknown } };
  const format = Ctor.prototype.formatMultipleChoiceResponse;
  assert.equal( format( '{"answers": {"Tiers": ["unit", "e2e"], "Venue": "dev"}}' ), "unit, e2e • dev" );
  assert.equal( format( "not json" ), "not json" );
} );
