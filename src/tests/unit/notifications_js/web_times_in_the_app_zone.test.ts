// Row 45b6c130 — the classic client's times a person reads, W3, W4, W5 and W8.
//
// Each drives the method that paints the time and asserts the painted text, so it
// fails if that line goes back to the raw ISO string.
//
// Run: npx tsx --test src/tests/unit/notifications_js/web_times_in_the_app_zone.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { publishOnWindow as publishRowStamp } from "../../../lupin_app/static/js/shared/row-stamp.js";

const NOTIFICATIONS_JS = resolve( dirname( fileURLToPath( import.meta.url ) ), "../../../lupin_app/static/js/notifications.js" );
const RAW   = "2026-12-31T16:20:36.026157+00:00";
const SHOWN = "2026.12.31 at 11:20:36";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  const source  = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx = source.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  publishRowStamp( window );
  vm.runInThisContext( source.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;", { filename: NOTIFICATIONS_JS } );
} );

function makeUI( appTimezone: string | null = "America/New_York" ) {
  const ui = Object.create( ( globalThis as never as { NotificationsUI: { prototype: object } } ).NotificationsUI.prototype );
  ui.log             = () => {};
  ui.appTimezone     = appTimezone;
  ui.queueFilterMode = "own";
  return ui;
}

test( "W3: the scheduled badge's tooltip shows the app zone's time", () => {
  const html = makeUI().renderJobCard( { job_id: "j1", question_text: "q", timestamp: RAW, scheduled_at: RAW }, "todo" ) as string;
  assert.ok( html.includes( `title="Scheduled for ${SHOWN}"` ), html.slice( 0, 600 ) );
} );

test( "W4: a stalled resume candidate shows the app zone's time", () => {
  const container = document.createElement( "div" );
  makeUI()._renderTFEResumeCandidates( [ { job_id: "tfe-1", stalled_at: RAW } ], container );
  assert.ok( container.textContent!.includes( `stalled ${SHOWN}` ), container.textContent! );
} );

test( "W5: a finished task's tooltip shows the app zone's time", () => {
  const holder = document.createElement( "div" );
  holder.innerHTML = makeUI()._finishedTasksTable( [ { ts: RAW, title: "t", transition: "in_progress->done" } ] );
  assert.equal( holder.querySelector( "td.finished-when" )!.getAttribute( "title" ), SHOWN );
} );

test( "W8: a job time with no zone or no offset to read it by is shown as labelled UTC", () => {
  assert.equal( makeUI( null ).formatJobTimestamp( "2026-12-31T16:20:36" ), "2026.12.31 at 16:20:36 UTC" );
  assert.equal( makeUI( "Not/AZone" ).formatJobTimestamp( RAW ), "2026.12.31 at 16:20:36 UTC" );
} );
