// A ticket body's amendment dividers show their time in the app timezone, and only there.
//
// The two divider forms are read out of task_repository.py, the code that writes them, so a
// change to either form turns this file red.
//
// Run: npx tsx --test src/tests/unit/lupin_app/amendment_stamps_show_in_app_time.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { formatAmendmentStamps, publishOnWindow, setConfiguredZone, expectConfiguredZone } from "../../../lupin_app/static/js/shared/row-stamp.js";
import { openTaskBodyOverlay, dismissTaskBodyOverlay } from "../../../lupin_app/static/js/multiplexer/render/taskBodyOverlay";

const HERE = dirname( fileURLToPath( import.meta.url ) );
const PAGE = resolve( HERE, "../../../lupin_app/static/html/task-view.html" );
const REPO = resolve( HERE, "../../../cosa/rest/db/repositories/task_repository.py" );
const ZONE = "America/New_York";
const ISO  = "2026-12-31T21:08:00.123456+00:00";

/** The divider the store writes, filled from the f-string in the writer. */
function written( opening: string ): string {
  const line = new RegExp( `f"(\\[${ opening } · [^"]*\\])\\\\n\\{note\\}"` ).exec( readFileSync( REPO, "utf8" ) );
  assert.ok( line !== null, `the writer no longer has a "${ opening }" divider` );
  return line[ 1 ]!.replace( "{actor}", "mr radio 43ff094e" ).replace( "{now.isoformat()}", ISO ).replace( "{item.status}", "wont_fix" );
}

const AMENDMENT = written( "amendment" );
const ADDENDUM  = written( "post-terminal addendum" );
const SHOWN     = "2026.12.31 at 16:08:00";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  publishOnWindow( window );
} );

test( "both divider forms show the time in the given zone, and nothing else changes", () => {
  const body = `Due 2026-12-31T21:08:00+00:00.\n\n${ AMENDMENT }\nsee ${ ISO }\n\n${ ADDENDUM }\ndone`;
  assert.equal( formatAmendmentStamps( body, ZONE ), body.replace( `· ${ ISO }]`, `· ${ SHOWN }]` ).replace( `· ${ ISO } · row was`, `· ${ SHOWN } · row was` ) );
} );

test( "a time outside the store's exact divider is left as stored", () => {
  for ( const text of [ `quoted: ${ AMENDMENT }`, `${ AMENDMENT } trailing`, `[amendment · a · ${ ISO } · extra]`, "[amendment · a · ts]", "[amendment]", `[note · a · ${ ISO }]` ] ) {
    assert.equal( formatAmendmentStamps( text, ZONE ), text );
  }
} );

test( "without a zone the time says UTC, and while the zone is pending it stays as stored", () => {
  setConfiguredZone( null );
  assert.match( formatAmendmentStamps( AMENDMENT, null ), /· 2026\.12\.31 at 21:08:00 UTC\]$/ );
  expectConfiguredZone();
  assert.equal( formatAmendmentStamps( AMENDMENT, null ), AMENDMENT );
  setConfiguredZone( null );
} );

test( "the multiplexer overlay shows the converted divider", () => {
  setConfiguredZone( ZONE );
  openTaskBodyOverlay( `${ AMENDMENT }\nnote`, "a3975cf4" );
  assert.equal( document.querySelector( ".task-body-overlay-body" )?.textContent, `${ AMENDMENT.replace( ISO, SHOWN ) }\nnote` );
  dismissTaskBodyOverlay();
  setConfiguredZone( null );
} );

/** Run the view page's script against a ticket and a config answer. */
async function viewPage( config: () => Promise<unknown>, readyState: string, onParsed = (): void => {} ): Promise<string> {
  const html = readFileSync( PAGE, "utf8" );
  document.body.innerHTML = html.slice( html.indexOf( "<main" ), html.indexOf( "</main>" ) + 7 );
  ( globalThis as unknown as { happyDOM: { setURL( u: string ): void } } ).happyDOM.setURL( "http://localhost/app/tasks/view?row=a3975cf4-c640-4659-9247-0a99fa8a5f4a" );
  const row = { title: "T", status: "done", body: ADDENDUM };
  ( globalThis as unknown as { fetch: unknown } ).fetch = async ( url: string ): Promise<unknown> =>
    url === "/api/config/client" ? config() : { ok: true, status: 200, json: async () => row };
  Object.defineProperty( document, "readyState", { configurable: true, get: () => readyState } );
  vm.runInThisContext( html.slice( html.indexOf( "<script>" ) + 8, html.indexOf( "</script>" ) ) );
  for ( let i = 0; i < 10; i++ ) await new Promise( ( r ) => setTimeout( r, 0 ) );
  if ( readyState !== "complete" ) {
    onParsed();
    window.dispatchEvent( new Event( "load" ) );
    for ( let i = 0; i < 10; i++ ) await new Promise( ( r ) => setTimeout( r, 0 ) );
  }
  delete ( document as unknown as { readyState?: string } ).readyState;
  return document.getElementById( "task-view-body" )?.textContent ?? "";
}

test( "the view page asks for the server zone and shows the converted divider", async () => {
  const config = async (): Promise<unknown> => ( { ok: true, json: async () => ( { app_timezone: ZONE } ) } );
  assert.equal( await viewPage( config, "complete" ), ADDENDUM.replace( ISO, SHOWN ) );
  const helper = window.LUPIN_ROW_STAMP;
  delete window.LUPIN_ROW_STAMP;
  assert.equal( await viewPage( config, "loading", () => { window.LUPIN_ROW_STAMP = helper; } ), ADDENDUM.replace( ISO, SHOWN ), "waits for the module" );
  delete window.LUPIN_ROW_STAMP;
  assert.equal( await viewPage( config, "interactive", () => { window.LUPIN_ROW_STAMP = helper; } ), ADDENDUM.replace( ISO, SHOWN ), "a parsed page whose module has not run yet waits too" );
} );

test( "the view page shows the stored text when the formatter never loaded", async () => {
  const helper = window.LUPIN_ROW_STAMP;
  delete window.LUPIN_ROW_STAMP;
  try {
    assert.equal( await viewPage( async () => ( { ok: false } ), "complete" ), ADDENDUM );
    assert.equal( await viewPage( async () => ( { ok: false } ), "loading" ), ADDENDUM );
  } finally {
    window.LUPIN_ROW_STAMP = helper;
  }
} );

test( "the view page shows UTC, labelled, when the config read is refused or fails", async () => {
  for ( const config of [ async () => ( { ok: false, status: 500 } ), async () => { throw new Error( "down" ); } ] ) {
    assert.match( await viewPage( config, "complete" ), /· 2026\.12\.31 at 21:08:00 UTC · row was 'wont_fix'/ );
  }
} );

test( "the view page loads the shared formatter", () => {
  assert.match( readFileSync( PAGE, "utf8" ), /<script type="module" src="\/static\/js\/shared\/row-stamp\.js"><\/script>/ );
} );
